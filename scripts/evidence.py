#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""证据台账校验：只证明可追溯与归属一致，不替代用户确认真实性。"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

import yaml

STATUSES = {"confirmed", "authorized", "provisional"}
OWNERSHIPS = {"personal", "team", "assisted", "demo"}
NUMBER = re.compile(r"\d+(?:[.:/]\d+)*%?")
INDEPENDENT = re.compile(r"独立|主导")
DEMO_WORD = re.compile(r"演示|示例|虚构")


def norm(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or "")))


def as_list(value):
    """只把列表当作列表；字典或字符串等非法类型按空列表处理，由调用方另行报错。"""
    return value if isinstance(value, list) else []


def iter_bullets(data):
    if not isinstance(data, dict):
        return
    for si, section in enumerate(as_list(data.get("sections"))):
        if not isinstance(section, dict):
            continue
        for bi, bullet in enumerate(as_list(section.get("bullets"))):
            yield f"sections[{si}].bullets[{bi}]", bullet
        for ii, item in enumerate(as_list(section.get("items"))):
            if not isinstance(item, dict):
                continue
            for bi, bullet in enumerate(as_list(item.get("bullets"))):
                yield f"sections[{si}].items[{ii}].bullets[{bi}]", bullet


def validate_resume(data):
    errors = []
    if not isinstance(data, dict):
        return ["YAML 根节点必须是对象（键值映射）"]
    facts = data.get("facts")
    if not isinstance(facts, list) or not facts:
        return ["facts: 至少一条事实台账"]
    fact_map = {}
    for index, fact in enumerate(facts):
        path = f"facts[{index}]"
        if not isinstance(fact, dict):
            errors.append(f"{path}: 必须是对象")
            continue
        fact_id = str(fact.get("id") or "").strip()
        if not fact_id:
            errors.append(f"{path}.id: 不能为空")
            continue
        if fact_id in fact_map:
            errors.append(f"{path}.id: 重复 {fact_id}")
        fact_map[fact_id] = fact
        if not str(fact.get("statement") or "").strip():
            errors.append(f"{path}.statement: 不能为空")
        status = fact.get("status")
        if not isinstance(status, str) or status not in STATUSES:
            errors.append(f"{path}.status: 非法状态 {status!r}")
        if not isinstance(fact.get("ownership"), str) or fact.get("ownership") not in OWNERSHIPS:
            errors.append(f"{path}.ownership: 非法归属 {fact.get('ownership')!r}")
        if not str(fact.get("source") or "").strip():
            errors.append(f"{path}.source: 必须记录来源")
        if not str(fact.get("note") or "").strip():
            errors.append(f"{path}.note: 必须记录可答辩说明或待核对点")

    sections = data.get("sections")
    if not isinstance(sections, list) or not sections:
        errors.append("sections: 至少一个含正文的章节")
    else:
        for index, section in enumerate(sections):
            path = f"sections[{index}]"
            if not isinstance(section, dict):
                errors.append(f"{path}: 必须是对象")
                continue
            if not str(section.get("title") or "").strip():
                errors.append(f"{path}.title: 不能为空")
            visible = bool(
                str(section.get("body") or "").strip()
                or (section.get("bullets") or [])
                or (section.get("items") or [])
            )
            if not visible:
                errors.append(f"{path}: 空章节不得进入终稿；请省略该章节")
            for key in ("bullets", "items"):
                if section.get(key) is not None and not isinstance(section.get(key), list):
                    errors.append(f"{path}.{key}: 必须是列表")
            for ii, item in enumerate(as_list(section.get("items"))):
                if not isinstance(item, dict):
                    errors.append(f"{path}.items[{ii}]: 必须是对象")
                elif item.get("bullets") is not None and not isinstance(item.get("bullets"), list):
                    errors.append(f"{path}.items[{ii}].bullets: 必须是列表")

    meta = data.get("meta")
    if meta is not None and not isinstance(meta, dict):
        errors.append("meta: 必须是对象")
        meta = {}
    links = (meta or {}).get("links")
    if links is None:
        links = []
    if not isinstance(links, list):
        errors.append("meta.links: 必须是列表；没有链接时省略此字段")
    else:
        for index, link in enumerate(links):
            url = (link.get("url") or link.get("u")) if isinstance(link, dict) else None
            if not str(url or "").strip():
                errors.append(f"meta.links[{index}].url: 已配置链接必须有真实 URL；没有链接时省略整个 links 字段")

    for path, bullet in iter_bullets(data):
        if not isinstance(bullet, dict) or not str(bullet.get("text") or "").strip():
            errors.append(f"{path}: 必须使用包含 text 与 facts 的对象")
            continue
        refs = bullet.get("facts")
        if not isinstance(refs, list) or not refs:
            errors.append(f"{path}.facts: 每条成果必须引用事实 ID")
            continue
        bad_refs = [ref for ref in refs if not isinstance(ref, str)]
        for ref in bad_refs:
            errors.append(f"{path}.facts: 事实 ID 必须是字符串 {ref!r}")
        refs = [ref for ref in refs if isinstance(ref, str)]
        unknown = [ref for ref in refs if ref not in fact_map]
        for ref in unknown:
            errors.append(f"{path}.facts: 未知事实 {ref}")
        linked = [fact_map[ref] for ref in refs if ref in fact_map]
        for fact in linked:
            if fact.get("status") == "provisional":
                errors.append(f"{path}: provisional 事实 {fact.get('id')} 不得进入终稿")
        if not linked:
            continue
        text = str(bullet["text"])
        statements = norm(" ".join(str(fact.get("statement") or "") for fact in linked))
        for number in NUMBER.findall(unicodedata.normalize("NFKC", text)):
            if norm(number) not in statements:
                errors.append(f"{path}: 数字 {number} 未在引用事实中出现")
        owners = {fact.get("ownership") for fact in linked if isinstance(fact.get("ownership"), str)}
        if INDEPENDENT.search(text) and "personal" not in owners and owners & {"assisted", "team"}:
            errors.append(f"{path}: ownership 为 {sorted(owners)} 的事实不得写成独立／主导")
        if owners == {"demo"} and not DEMO_WORD.search(text):
            errors.append(f"{path}: demo 事实必须保留演示／示例／虚构口径")

    jd = data.get("jd") or {}
    if not isinstance(jd, dict):
        errors.append("jd: 必须是对象")
        jd = {}
    requirements = jd.get("requirements") or []
    if not isinstance(requirements, list):
        errors.append("jd.requirements: 必须是列表")
        requirements = []
    for index, requirement in enumerate(requirements):
        path = f"jd.requirements[{index}]"
        if not isinstance(requirement, dict):
            errors.append(f"{path}: 必须是对象")
            continue
        refs = requirement.get("evidence") or []
        if not isinstance(refs, list):
            errors.append(f"{path}.evidence: 必须是事实 ID 列表")
            refs = []
        gap = requirement.get("gap") is True
        if not refs and not gap:
            errors.append(f"{path}: 无证据时必须明确 gap: true")
        for ref in refs:
            if not isinstance(ref, str):
                errors.append(f"{path}: 事实 ID 必须是字符串 {ref!r}")
            elif ref not in fact_map:
                errors.append(f"{path}: 未知事实 {ref}")
        if gap and refs:
            errors.append(f"{path}: gap 与 evidence 不能同时成立")
    return errors


def load_yaml_mapping(path):
    """读取 YAML 并保证根节点是对象；读取或解析失败时抛出带中文说明的 ValueError。"""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ValueError(f"文件不存在：{path}") from None
    except IsADirectoryError:
        raise ValueError(f"路径是目录，不是 YAML 文件：{path}") from None
    except UnicodeDecodeError:
        raise ValueError(f"文件不是有效的 UTF-8 文本：{path}") from None
    except OSError as exc:
        raise ValueError(f"无法读取文件：{path}（{exc.strerror or exc}）") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        detail = " ".join(str(exc).split())
        raise ValueError(f"YAML 无法解析：{path}（{detail}）") from None
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError(f"YAML 根节点必须是对象（键值映射）：{path}")
    return data


def main():
    parser = argparse.ArgumentParser(description="校验简历证据台账与 JD 映射")
    parser.add_argument("yaml", type=Path)
    parser.add_argument("--json", type=Path, help="可选：写入结构化校验结果")
    args = parser.parse_args()
    try:
        data = load_yaml_mapping(args.yaml)
    except ValueError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    errors = validate_resume(data)
    result = {"source": str(args.yaml), "status": "PASS" if not errors else "FAIL", "errors": errors}
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if errors:
        for error in errors:
            print(f"FAIL {error}", file=sys.stderr)
        return 1
    print(f"PASS {args.yaml}：{len(data.get('facts') or [])} 条事实可追溯")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

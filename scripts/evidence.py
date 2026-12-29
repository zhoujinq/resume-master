#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""证据台账校验：只证明可追溯与归属一致，不替代用户确认真实性。"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import unicodedata
from pathlib import Path

import yaml

_path_guard_spec = importlib.util.spec_from_file_location("resume_path_guard", Path(__file__).with_name("path_guard.py"))
_path_guard = importlib.util.module_from_spec(_path_guard_spec)
_path_guard_spec.loader.exec_module(_path_guard)
refuse_overwrite = _path_guard.refuse_overwrite

STATUSES = {"confirmed", "authorized", "provisional"}
OWNERSHIPS = {"personal", "team", "assisted", "demo"}
# 千分位数字作为一个整体，避免 1,200 被拆成 1 和 200。
NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:[.:/]\d+)*%?")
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


def _number_in_statements(token, statements):
    """兼容百分比等紧邻写法，但不从完整数字或千分位数字中间截取。"""
    normalized = unicodedata.normalize("NFKC", str(statements or ""))
    positions = [index for index, char in enumerate(normalized) if not re.match(r"\s", char)]
    compact = "".join(normalized[index] for index in positions)
    grouped = [m.span() for m in re.finditer(r"(?<!\d)\d{1,3}(?:,\d{3})+(?!\d)", normalized)]
    pattern = re.compile(r"(?<![\d.:/])" + re.escape(token) + r"(?![\d]|[.:/]\d)")
    for match in pattern.finditer(compact):
        start = positions[match.start()]
        end = positions[match.end() - 1] + 1
        if any(gs < start < ge or gs < end < ge for gs, ge in grouped):
            continue
        # 原文中用逗号和空白分开的数字，不能拼成一个千分位数字。
        if "," in token and normalized[start:end] != token:
            continue
        return True
    return False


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
        statements = unicodedata.normalize("NFKC", " ".join(str(fact.get("statement") or "") for fact in linked))
        statement_numbers = {norm(number) for number in NUMBER.findall(statements)}
        # 纯数字还允许紧跟在 % 之后等非数字边界出现；但不能只是更大数字的一部分（2 不等于 12，3.5 不等于 13.5）。
        for number in NUMBER.findall(unicodedata.normalize("NFKC", text)):
            token = norm(number)
            if token in statement_numbers:
                continue
            if not _number_in_statements(token, statements):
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



# 这些字段按 YAML 原生类型读取（布尔开关、数值尺寸与页数）；其余未加引号的标量若被解析成
# 数字、布尔、日期等，会悄悄改写用户写下的文字（如 2023.10 → 2023.1、0755 → 493、yes → True），
# 因此保留原文。
TYPED_SCALAR_KEYS = {"gap", "page_break_before", "logo_width", "pages"}
_SCALAR_CONSTRUCTORS = {
    tag: yaml.SafeLoader.yaml_constructors[tag]
    for tag in ("tag:yaml.org,2002:int", "tag:yaml.org,2002:float", "tag:yaml.org,2002:bool", "tag:yaml.org,2002:timestamp")
}


class DuplicateKeyError(yaml.YAMLError):
    """同一映射里出现重复键。"""


class ResumeLoader(yaml.SafeLoader):
    """保留文本字段的原始写法，并拒绝同一映射中的重复键。"""

    def __init__(self, stream):
        super().__init__(stream)
        self._key_stack = []

    def construct_object(self, node, deep=False):
        # 记录当前标量所属的映射键（序列元素沿用所属列表的键），供文本标量保留原文时判断字段类型。
        if isinstance(node, yaml.ScalarNode):
            return super().construct_object(node, deep=deep)
        if isinstance(node, yaml.SequenceNode):
            if node in self.constructed_objects:
                return self.constructed_objects[node]
            data = []
            self.constructed_objects[node] = data
            for child_node in node.value:
                data.append(self.construct_object(child_node, deep=deep))
            return data
        if not isinstance(node, yaml.MappingNode):
            return super().construct_object(node, deep=deep)
        if node in self.constructed_objects:
            return self.constructed_objects[node]
        data = {}
        self.constructed_objects[node] = data
        seen = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":
                continue
            try:
                key = self.construct_object(key_node, deep=deep)
                duplicate = key in seen
                seen.add(key)
            except TypeError:
                continue
            if duplicate:
                raise DuplicateKeyError(
                    f"重复键 {key!r}（第 {key_node.start_mark.line + 1} 行）；同一层级的键只能出现一次，否则后写的值会静默覆盖先写的值"
                )
        self.flatten_mapping(node)
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                hash(key)
            except TypeError:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping", node.start_mark, "found unhashable key", key_node.start_mark
                ) from None
            self._key_stack.append(key if isinstance(key, str) else None)
            try:
                value = self.construct_object(value_node, deep=deep)
            finally:
                self._key_stack.pop()
            data[key] = value
        return data

    def construct_preserved_scalar(self, node):
        key = self._key_stack[-1] if self._key_stack else None
        if node.style is None and key not in TYPED_SCALAR_KEYS:
            return self.construct_scalar(node)
        return _SCALAR_CONSTRUCTORS[node.tag](self, node)


for _tag in _SCALAR_CONSTRUCTORS:
    ResumeLoader.add_constructor(_tag, ResumeLoader.construct_preserved_scalar)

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
        data = yaml.load(text, Loader=ResumeLoader)
    except DuplicateKeyError as exc:
        raise ValueError(f"YAML 含重复键：{path}（{exc}）") from None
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
    if refuse_overwrite([args.yaml], [args.json]):
        return 1
    try:
        data = load_yaml_mapping(args.yaml)
    except ValueError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    errors = validate_resume(data)
    result = {"source": str(args.yaml), "status": "PASS" if not errors else "FAIL", "errors": errors}
    if args.json:
        try:
            args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            print(f"FAIL 无法写入 JSON 结果：{args.json}（{exc.strerror or exc}）", file=sys.stderr)
            return 1
    if errors:
        for error in errors:
            print(f"FAIL {error}", file=sys.stderr)
        return 1
    print(f"PASS {args.yaml}：{len(data.get('facts') or [])} 条事实可追溯")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

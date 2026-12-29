#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 master 派生一个新版本（master-first）。

用法:
    python fork.py _master/resume.yaml versions/target-2026-11.yaml --target "示例目标岗位"

行为:
  - 只复制，不改内容
  - 在文件头写派生三行注释（源于哪份 master、目标岗位、日期）
  - 已存在则拒绝覆盖（防止把定稿改掉）
"""
import argparse
import datetime
import importlib.util
import io
import os
import sys
from pathlib import Path

_path_guard_spec = importlib.util.spec_from_file_location("resume_path_guard", Path(__file__).with_name("path_guard.py"))
_path_guard = importlib.util.module_from_spec(_path_guard_spec)
_path_guard_spec.loader.exec_module(_path_guard)
same_file = _path_guard.same_file


def fail(message):
    print(f"FAIL {message}", file=sys.stderr)
    return 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("master")
    ap.add_argument("out")
    ap.add_argument("--target", default="", help="目标岗位 / 公司")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    master = Path(args.master)
    out = Path(args.out)
    if not master.exists():
        return fail(f"master 不存在: {args.master}")
    if not master.is_file():
        return fail(f"master 不是文件: {args.master}")
    if same_file(master, out):
        return fail(f"目标与 master 是同一文件，拒绝覆盖 master: {args.out}")
    if out.exists() and not args.force:
        return fail(f"目标已存在，拒绝覆盖: {args.out}（确需覆盖加 --force）")
    if out.is_dir():
        return fail(f"目标是目录，不能写入: {args.out}")

    try:
        body = io.open(master, encoding="utf-8-sig").read()
    except UnicodeDecodeError:
        return fail(f"master 不是有效的 UTF-8 文本: {args.master}")
    except OSError as exc:
        return fail(f"无法读取 master: {args.master}（{exc.strerror or exc}）")

    try:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    except OSError as exc:
        return fail(f"无法创建目标目录: {args.out}（{exc.strerror or exc}）")
    try:
        source_label = os.path.relpath(args.master)
    except ValueError:
        # Windows 跨盘符没有相对路径；保留绝对来源而不是让派生失败。
        source_label = os.path.abspath(args.master)
    target = " ".join((args.target or "未指定").splitlines()) or "未指定"
    head = (
        f"# fork: from={source_label}\n"
        f"# target: {target}\n"
        f"# date: {datetime.date.today().isoformat()}\n"
        "# 注意：这是岗位派生版；通用事实变更先形成新的 master，再重新派生，岗位定制只改这里。\n"
    )
    try:
        io.open(args.out, "w", encoding="utf-8").write(head + body)
    except OSError as exc:
        return fail(f"无法写入目标: {args.out}（{exc.strerror or exc}）")
    print(f"OK  {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

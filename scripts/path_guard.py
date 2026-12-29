# -*- coding: utf-8 -*-
"""防止输出文件覆盖输入文件。"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def same_file(first, second):
    first, second = Path(first), Path(second)
    try:
        if os.path.samefile(first, second):
            return True
    except (OSError, ValueError):
        pass
    try:
        a, b = first.resolve(), second.resolve()
    except (OSError, ValueError, RuntimeError):
        try:
            a = Path(os.path.abspath(first))
            b = Path(os.path.abspath(second))
        except (OSError, ValueError):
            return first == second
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def conflict_message(inputs, outputs):
    sources = [p for p in inputs if p is not None and os.fspath(p) != ""]
    targets = [p for p in outputs if p is not None and os.fspath(p) != ""]
    for target in targets:
        for source in sources:
            if same_file(source, target):
                return f"输出路径与输入文件是同一文件，拒绝覆盖：{target}（输入：{source}）；请指定其他输出路径"
    return None


def refuse_overwrite(inputs, outputs):
    message = conflict_message(inputs, outputs)
    if message:
        print(f"FAIL {message}", file=sys.stderr)
        return True
    return False

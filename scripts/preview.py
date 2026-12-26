#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 PDF 每页导出 PNG，供视觉复核（140 dpi）。"""
import sys
from pathlib import Path

import fitz


def fail(message):
    print(f"FAIL {message}", file=sys.stderr)
    return 1


def main():
    if len(sys.argv) < 2:
        print("用法: python preview.py out.pdf", file=sys.stderr)
        return 2
    pdf = sys.argv[1]
    if not Path(pdf).is_file():
        return fail(f"PDF 不存在或不是文件: {pdf}")
    try:
        doc = fitz.open(pdf)
        if not doc.is_pdf:
            doc.close()
            return fail(f"不是 PDF 文件: {pdf}")
    except Exception as exc:
        return fail(f"无法打开 PDF: {pdf}（{exc}）")
    try:
        for i, page in enumerate(doc):
            path = f"{pdf}.p{i + 1}.png"
            page.get_pixmap(dpi=140).save(path)
            print(path)
    except Exception as exc:
        return fail(f"导出 PNG 失败: {pdf}（{exc}）")
    finally:
        doc.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

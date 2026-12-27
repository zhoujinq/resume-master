import copy
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from v3_helpers import valid_data

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location("round9_" + name, SCRIPTS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


evidence = load("evidence")
renderer = load("render_docx")


def run_cli(*args):
    return subprocess.run(
        [sys.executable, *map(str, args)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )


def docx_paragraphs(path):
    from docx import Document
    return [p.text for p in Document(path).paragraphs]


class ImplicitScalarTest(unittest.TestCase):
    def render_with(self, tmp, old, new):
        text = (ROOT / "examples/sample.yaml").read_text(encoding="utf-8")
        self.assertIn(old, text)
        source = Path(tmp) / "resume.yaml"
        source.write_text(text.replace(old, new), encoding="utf-8")
        out = Path(tmp) / "out.docx"
        renderer.build_docx(evidence.load_yaml_mapping(source), out, (ROOT / "examples").resolve())
        return docx_paragraphs(out)

    def test_unquoted_month_dates_keep_written_digits(self):
        with tempfile.TemporaryDirectory() as tmp:
            texts = self.render_with(tmp, "date: 2021.07–2023.06", "date: 2023.10")
            self.assertTrue(any(t.endswith("\t2023.10") for t in texts), texts)
            self.assertFalse(any(t.endswith("\t2023.1") for t in texts), texts)
            texts = self.render_with(tmp, "date: 2024.10–2024.12", "date: 09.2017")
            self.assertTrue(any(t.endswith("09.2017") for t in texts), texts)

    def test_unquoted_leading_zero_and_boolean_words_keep_written_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            texts = self.render_with(tmp, "    - 深圳", "    - 0755")
            self.assertTrue(any(t.startswith("0755") for t in texts), texts[:4])
            texts = self.render_with(tmp, "role: 运营助理", "role: yes")
            self.assertTrue(any(" — yes\t" in t for t in texts), texts)
            self.assertFalse(any("True" in t for t in texts), texts)

    def test_typed_fields_keep_yaml_types(self):
        data = evidence.load_yaml_mapping(ROOT / "examples/sample.yaml")
        self.assertEqual(1, data["delivery"]["pages"])
        self.assertIsInstance(data["sections"][0]["items"][0]["logo_width"], float)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "flags.yaml"
            source.write_text(
                "jd:\n  requirements:\n    - {requirement: 示例, evidence: [], gap: yes}\n"
                "sections:\n  - title: 示例\n    page_break_before: true\n",
                encoding="utf-8",
            )
            flags = evidence.load_yaml_mapping(source)
            self.assertIs(True, flags["jd"]["requirements"][0]["gap"])
            self.assertIs(True, flags["sections"][0]["page_break_before"])
            quoted = Path(tmp) / "quoted.yaml"
            quoted.write_text('meta:\n  name: "0123"\n  role: \'no\'\n', encoding="utf-8")
            self.assertEqual({"name": "0123", "role": "no"}, evidence.load_yaml_mapping(quoted)["meta"])


class DuplicateKeyTest(unittest.TestCase):
    def test_duplicate_mapping_keys_are_rejected_with_readable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = (ROOT / "examples/sample.yaml").read_text(encoding="utf-8")
            source = Path(tmp) / "dup.yaml"
            source.write_text(text.replace("  role: AI 产品用户运营", "  role: AI 产品用户运营\n  role: 示例岗位"), encoding="utf-8")
            with self.assertRaises(ValueError) as caught:
                evidence.load_yaml_mapping(source)
            self.assertIn("重复", str(caught.exception))
            self.assertIn("role", str(caught.exception))
            for script in ("evidence.py", "content_audit.py", "qa.py"):
                with self.subTest(script=script):
                    result = run_cli(SCRIPTS / script, source)
                    self.assertEqual(1, result.returncode, result.stdout + result.stderr)
                    self.assertIn("重复", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            result = run_cli(SCRIPTS / "render_docx.py", source, "-o", Path(tmp) / "dup.docx")
            self.assertEqual(1, result.returncode)
            self.assertFalse((Path(tmp) / "dup.docx").exists())


    def test_merge_keys_and_unhashable_keys_keep_previous_behavior(self):
        with tempfile.TemporaryDirectory() as tmp:
            merged = Path(tmp) / "merge.yaml"
            merged.write_text(
                "base: &b\n  role: yes\n  date: 2023.10\nchild:\n  <<: *b\n  role: no\n",
                encoding="utf-8",
            )
            data = evidence.load_yaml_mapping(merged)
            self.assertEqual({"role": "no", "date": "2023.10"}, data["child"])
            nested = Path(tmp) / "nested.yaml"
            nested.write_text("a: &a {x: 0755}\nb: &b {<<: *a, y: 2}\nc:\n  <<: *b\n", encoding="utf-8")
            self.assertEqual({"x": "0755", "y": "2"}, evidence.load_yaml_mapping(nested)["c"])
            unhashable = Path(tmp) / "unhashable.yaml"
            unhashable.write_text("? [a, b]\n: 1\n", encoding="utf-8")
            result = run_cli(SCRIPTS / "evidence.py", unhashable)
            self.assertEqual(1, result.returncode)
            self.assertIn("YAML 无法解析", result.stderr)
            self.assertNotIn("Traceback", result.stderr)


class NumberEvidenceTest(unittest.TestCase):
    def test_number_inside_larger_number_is_not_evidence(self):
        data = valid_data()
        bullet = data["sections"][0]["items"][0]["bullets"][0]
        ref = bullet["facts"][0]
        fact = next(f for f in data["facts"] if f["id"] == ref)
        fact["statement"] = "独立设计 12 封新人引导邮件，示例激活率为 30%。"
        bullet["text"] = "独立设计 2 封新人引导邮件，示例激活率达到 30%。"
        errors = evidence.validate_resume(data)
        self.assertTrue(any("数字 2 " in e for e in errors), errors)
        bullet["text"] = "独立设计 12 封新人引导邮件，示例激活率达到 30%。"
        self.assertEqual([], evidence.validate_resume(data))
        bullet["text"] = "独立设计 12 封新人引导邮件，示例激活率达到 30%。"
        fact["statement"] = "独立设计 12 封新人引导邮件，示例激活率为 30%。"
        self.assertEqual([], evidence.validate_resume(valid_data()))

    def test_decimal_inside_longer_decimal_is_not_evidence(self):
        data = valid_data()
        bullet = data["sections"][0]["items"][0]["bullets"][0]
        fact = next(f for f in data["facts"] if f["id"] == bullet["facts"][0])
        fact["statement"] = "独立完成示例指标 13.5 分。"
        bullet["text"] = "独立完成示例指标 3.5 分。"
        errors = evidence.validate_resume(data)
        self.assertTrue(any("数字 3.5" in e for e in errors), errors)


class ForkHardLinkTest(unittest.TestCase):
    def test_fork_refuses_hard_link_to_master(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            master = tmp / "master.yaml"
            master.write_text("meta:\n  name: 示例\n", encoding="utf-8")
            link = tmp / "alias.yaml"
            try:
                os.link(master, link)
            except (OSError, NotImplementedError):
                self.skipTest("文件系统不支持硬链接")
            before = master.read_bytes()
            result = run_cli(SCRIPTS / "fork.py", master, link, "--force")
            self.assertEqual(1, result.returncode, result.stdout + result.stderr)
            self.assertIn("同一文件", result.stderr)
            self.assertEqual(before, master.read_bytes())


class ReportOutputPathTest(unittest.TestCase):
    def test_report_path_that_is_directory_fails_readably(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "reports"
            target.mkdir()
            calls = [
                (SCRIPTS / "evidence.py", ROOT / "examples/sample.yaml", "--json", target),
                (SCRIPTS / "content_audit.py", ROOT / "examples/sample.yaml", "--json", target),
                (SCRIPTS / "qa.py", ROOT / "examples/sample.yaml", "--report-json", target),
                (SCRIPTS / "qa.py", ROOT / "examples/sample.yaml", "--report-md", target),
            ]
            for call in calls:
                with self.subTest(call=call[0].name + " " + call[2]):
                    result = run_cli(*call)
                    self.assertEqual(1, result.returncode, result.stdout + result.stderr)
                    self.assertIn("FAIL", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            self.assertEqual([], list(target.iterdir()))


if __name__ == "__main__":
    unittest.main()

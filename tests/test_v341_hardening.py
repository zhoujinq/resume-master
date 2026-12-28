import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml
from lxml import etree

from v3_helpers import valid_data

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location("hardening_" + name, SCRIPTS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


evidence = load("evidence")
content_audit = load("content_audit")
renderer = load("render_docx")
qa = load("qa")
editor = load("editor")


def run_cli(*args):
    return subprocess.run(
        [sys.executable, *map(str, args)],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )


def document_xml(path):
    with zipfile.ZipFile(path) as archive:
        return archive.read("word/document.xml")


class EvidenceHardeningTest(unittest.TestCase):
    def test_malformed_structures_return_errors_instead_of_crashing(self):
        cases = {
            "meta 字符串": lambda d: d.__setitem__("meta", "x"),
            "status 列表": lambda d: d["facts"][0].__setitem__("status", ["confirmed"]),
            "ownership 字典": lambda d: d["facts"][0].__setitem__("ownership", {"a": 1}),
            "facts 引用嵌套列表": lambda d: d["sections"][0]["items"][0]["bullets"][0].__setitem__("facts", [["F001"]]),
            "jd 字符串": lambda d: d.__setitem__("jd", "x"),
            "requirement 字符串": lambda d: d.__setitem__("jd", {"requirements": ["x"]}),
            "evidence 嵌套字典": lambda d: d["jd"]["requirements"][0].__setitem__("evidence", [{"x": 1}]),
            "section 字符串": lambda d: d["sections"].append("x"),
            "items 字符串": lambda d: d["sections"][0].__setitem__("items", "x"),
            "items 元素字符串": lambda d: d["sections"][0].__setitem__("items", ["x"]),
        }
        for label, mutate in cases.items():
            with self.subTest(label):
                data = valid_data()
                mutate(data)
                errors = evidence.validate_resume(data)
                self.assertTrue(errors, label)
        self.assertEqual(["YAML 根节点必须是对象（键值映射）"], evidence.validate_resume(["x"]))
        self.assertEqual([], evidence.validate_resume(valid_data()))

    def test_cli_reports_unreadable_inputs_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bad = tmp / "bad.yaml"
            bad.write_text("a: [\n", encoding="utf-8")
            root_list = tmp / "list.yaml"
            root_list.write_text("- a\n", encoding="utf-8")
            latin = tmp / "latin.yaml"
            latin.write_bytes(b"\xff\xfe bad")
            bom = tmp / "bom.yaml"
            bom.write_bytes(b"\xef\xbb\xbf" + (ROOT / "examples/sample.yaml").read_bytes())
            for path, message in (
                (tmp / "missing.yaml", "文件不存在"),
                (bad, "YAML 无法解析"),
                (root_list, "根节点必须是对象"),
                (latin, "UTF-8"),
                (tmp, "目录"),
            ):
                for script in ("evidence.py", "content_audit.py", "qa.py"):
                    with self.subTest(script=script, path=path.name):
                        result = run_cli(SCRIPTS / script, path)
                        self.assertEqual(1, result.returncode, result.stderr)
                        self.assertIn(message, result.stderr)
                        self.assertNotIn("Traceback", result.stderr)
            result = run_cli(SCRIPTS / "evidence.py", bom)
            self.assertEqual(0, result.returncode, result.stderr)


class ContentAuditHardeningTest(unittest.TestCase):
    def test_malformed_structures_do_not_crash(self):
        for mutate in (
            lambda d: d.__setitem__("jd", "x"),
            lambda d: d.__setitem__("jd", {"requirements": ["x"]}),
            lambda d: d["sections"].append("x"),
            lambda d: d["sections"][0].__setitem__("items", ["x"]),
            lambda d: d["sections"][0].__setitem__("items", "x"),
        ):
            data = valid_data()
            mutate(data)
            self.assertIsInstance(content_audit.audit_content(data), list)
        self.assertEqual("FAIL", content_audit.audit_content(["x"])[0]["status"])
        checks = content_audit.audit_content(valid_data(), baseline=["x"])
        self.assertIn("BASELINE_INVALID", [check["code"] for check in checks])
        base = valid_data()
        base["sections"].append("x")
        self.assertIsInstance(content_audit.audit_content(valid_data(), baseline=base), list)


class RenderHardeningTest(unittest.TestCase):
    def test_illegal_xml_characters_are_removed(self):
        data = valid_data()
        data["meta"]["name"] = "林\x0b示\x01例"
        data["sections"][0]["items"][0]["bullets"][0]["text"] = "独立拓展 [[12 家]]虚构客户\x0c，确认回款 **30 万元**。"
        data["meta"]["links"][0]["url"] = "https://example.com/\x01work"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ctrl.docx"
            renderer.build_docx(data, out)
            xml = document_xml(out)
            etree.fromstring(xml)
            text = xml.decode("utf-8")
            self.assertIn("林示例", text)
            self.assertNotIn("\x0b", text)
            with zipfile.ZipFile(out) as archive:
                rels = archive.read("word/_rels/document.xml.rels").decode("utf-8")
            self.assertIn('Target="https://example.com/work"', rels)

    def test_contact_written_as_single_string_is_not_split_into_characters(self):
        data = valid_data()
        data["meta"]["contact"] = "深圳"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "contact.docx"
            renderer.build_docx(data, out)
            from docx import Document
            texts = [p.text for p in Document(out).paragraphs]
            self.assertIn("深圳", texts)
            self.assertNotIn("深 · 圳", texts)
        state = editor.state_from_data(data, Path("."), ROOT / "docs/assets/sample-v3.pdf")
        contact = [b["html"] for b in state["pages"][0] if b["kind"] == "contact"]
        self.assertEqual(['<span style="color:#5A6069">深圳</span>'], contact)

    def test_missing_or_broken_images_raise_readable_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            broken = tmp / "broken.png"
            broken.write_bytes(b"not an image")
            cases = [
                ("photo", lambda d: d["meta"].__setitem__("photo", str(tmp / "missing.png")), FileNotFoundError, "照片不存在"),
                ("photo-broken", lambda d: d["meta"].__setitem__("photo", str(broken)), ValueError, "照片不是可读取的图片"),
                ("icon", lambda d: d["meta"]["links"][0].__setitem__("icon", "missing-icon.png"), FileNotFoundError, "链接图标不存在"),
                ("logo", lambda d: d["sections"][0]["items"][0].__setitem__("logo", "missing-logo.png"), FileNotFoundError, "Logo 图片不存在"),
                ("logo-broken", lambda d: d["sections"][0]["items"][0].__setitem__("logo", str(broken)), ValueError, "Logo 图片不是可读取的图片"),
                ("logo-width", lambda d: d["sections"][0]["items"][0].update(logo=str(ROOT / "assets/sample-logo.png"), logo_width="wide"), ValueError, "logo_width"),
            ]
            for label, mutate, error, message in cases:
                with self.subTest(label):
                    data = valid_data()
                    mutate(data)
                    with self.assertRaises(error) as caught:
                        renderer.build_docx(data, tmp / (label + ".docx"), tmp)
                    self.assertIn(message, str(caught.exception))

    def test_cli_missing_image_exits_nonzero_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = yaml.safe_load((ROOT / "examples/sample.yaml").read_text(encoding="utf-8"))
            data["meta"]["photo"] = "missing-photo.png"
            source = Path(tmp) / "resume.yaml"
            source.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
            result = run_cli(SCRIPTS / "render_docx.py", source, "-o", Path(tmp) / "out.docx")
            self.assertEqual(1, result.returncode)
            self.assertIn("照片不存在", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_windows_powershell_module_path_uses_windows_separators_on_any_host(self):
        env = renderer.word_powershell_env({"SystemRoot": "C:\\Windows", "ProgramFiles": "C:\\Program Files"}, windows=True)
        self.assertEqual(
            "C:\\Program Files\\WindowsPowerShell\\Modules;C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\Modules",
            env["PSModulePath"],
        )


class QaHardeningTest(unittest.TestCase):
    def test_corrupt_docx_and_pdf_become_fail_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bad_docx = tmp / "bad.docx"
            bad_docx.write_bytes(b"not a zip")
            result = run_cli(SCRIPTS / "qa.py", ROOT / "examples/sample.yaml", "--docx", bad_docx)
            self.assertEqual(1, result.returncode)
            self.assertIn("DOCX 无法读取", result.stdout)
            self.assertNotIn("Traceback", result.stderr)
            bad_pdf = tmp / "bad.pdf"
            bad_pdf.write_text("not pdf", encoding="utf-8")
            result = run_cli(SCRIPTS / "qa.py", ROOT / "examples/sample.yaml", "--pdf", bad_pdf, "--docx", bad_docx)
            self.assertEqual(1, result.returncode)
            self.assertIn("PDF 无法读取", result.stdout)
            self.assertNotIn("Traceback", result.stderr)

    def test_content_atoms_tolerate_scalar_contact_and_bad_shapes(self):
        data = valid_data()
        data["meta"]["contact"] = "深圳"
        self.assertIn("深圳", qa.content_atoms(data))
        self.assertEqual([], qa.content_atoms(["x"]))
        data["meta"]["links"] = "x"
        data["sections"].append("x")
        self.assertIsInstance(qa.content_atoms(data), list)


class EditorHardeningTest(unittest.TestCase):
    def test_links_as_strings_and_bad_sections_do_not_crash_state(self):
        data = valid_data()
        data["meta"]["links"] = ["https://example.com"]
        data["sections"].append("x")
        data["delivery"] = "x"
        state = editor.state_from_data(data, Path("."), ROOT / "docs/assets/sample-v3.pdf")
        self.assertTrue(state["pages"])

    def test_cli_errors_are_readable(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_qa = Path(tmp) / "qa.json"
            bad_qa.write_text("not json", encoding="utf-8")
            result = run_cli(
                SCRIPTS / "editor.py", ROOT / "examples/sample.yaml", "--pdf", ROOT / "docs/assets/sample-v3.pdf",
                "--qa", bad_qa, "--output", Path(tmp) / "e.html",
            )
            self.assertEqual(1, result.returncode)
            self.assertIn("封板 QA 无法解析", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            result = run_cli(
                SCRIPTS / "editor.py", ROOT / "examples/sample.yaml", "--pdf", ROOT / "docs/assets/sample-v3.pdf",
                "--qa", Path(tmp) / "missing.json", "--output", Path(tmp) / "e.html",
            )
            self.assertEqual(1, result.returncode)
            self.assertIn("封板 QA 不存在", result.stderr)
            self.assertNotIn("Traceback", result.stderr)


class ForkAndPreviewHardeningTest(unittest.TestCase):
    def test_fork_strips_bom_and_refuses_to_overwrite_master_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            master = tmp / "master.yaml"
            master.write_bytes(b"\xef\xbb\xbfmeta: 1\n")
            target = tmp / "role.yaml"
            result = run_cli(SCRIPTS / "fork.py", master, target)
            self.assertEqual(0, result.returncode, result.stderr)
            derived = target.read_text(encoding="utf-8")
            self.assertNotIn("\ufeff", derived)
            self.assertEqual({"meta": 1}, yaml.safe_load(derived))
            before = master.read_bytes()
            result = run_cli(SCRIPTS / "fork.py", master, master, "--force")
            self.assertEqual(1, result.returncode)
            self.assertIn("同一文件", result.stderr)
            self.assertEqual(before, master.read_bytes())
            result = run_cli(SCRIPTS / "fork.py", tmp, tmp / "x.yaml")
            self.assertEqual(1, result.returncode)
            self.assertNotIn("Traceback", result.stderr)

    def test_preview_reports_bad_inputs_without_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "fake.pdf"
            fake.write_text("not pdf", encoding="utf-8")
            for path in (Path(tmp) / "missing.pdf", fake):
                result = run_cli(SCRIPTS / "preview.py", path)
                self.assertEqual(1, result.returncode)
                self.assertIn("FAIL", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        result = run_cli(SCRIPTS / "preview.py")
        self.assertEqual(2, result.returncode)


if __name__ == "__main__":
    unittest.main()

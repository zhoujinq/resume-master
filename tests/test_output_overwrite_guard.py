import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"


class OutputOverwriteGuardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name).resolve()
        (self.dir / "sub").mkdir()
        (self.dir / "assets").mkdir()
        for name in ("sample-photo.png", "sample-logo.png", "icon-github.png", "icon-gmail.png"):
            shutil.copyfile(ROOT / "assets" / name, self.dir / "assets" / name)
        # 保留 CRLF 和 BOM，确保失败时原始字节完全不变。
        sample = (ROOT / "examples/sample.yaml").read_bytes().replace(b"../assets/", b"assets/").replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        self.source = self.dir / "resume.yaml"
        self.source.write_bytes(b"\xef\xbb\xbf" + sample)
        self.baseline = self.dir / "baseline.yaml"
        self.baseline.write_bytes(self.source.read_bytes())
        self.pdf = self.dir / "resume.pdf"
        shutil.copyfile(ROOT / "docs/assets/sample-v3.pdf", self.pdf)
        self.docx = self.dir / "resume.docx"
        shutil.copyfile(ROOT / "docs/assets/sample-v3.docx", self.docx)
        self.qa = self.dir / "qa.json"
        self.qa.write_text(json.dumps({"overall": "PASS", "checks": [
            {"name": "PDF 导出", "category": "core", "status": "PASS"},
            {"name": "重复导出逐页像素", "category": "strict", "status": "PASS"},
        ]}), encoding="utf-8")

    def run_cli(self, script, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        return subprocess.run(
            [sys.executable, str(SCRIPTS / script), *map(str, args)],
            cwd=self.dir, capture_output=True, text=True, encoding="utf-8",
            env=env, timeout=60,
        )

    def snapshot(self):
        return {
            p.relative_to(self.dir).as_posix(): p.read_bytes()
            for p in self.dir.rglob("*") if p.is_file()
        }

    def assert_refused(self, script, *args):
        before = self.snapshot()
        result = self.run_cli(script, *args)
        self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("FAIL", result.stderr)
        self.assertIn("同一文件", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(before, self.snapshot())
        return result

    def yaml_commands(self, output):
        return [
            ("render_docx.py", [self.source, "-o", output]),
            ("render_docx.py", [self.source, "-o", self.dir / "new/out.docx", "--pdf", output, "--repeat-pdf", self.dir / "repeat.pdf"]),
            ("render_docx.py", [self.source, "-o", self.dir / "new/out.docx", "--pdf", self.dir / "new.pdf", "--repeat-pdf", output]),
            ("evidence.py", [self.source, "--json", output]),
            ("content_audit.py", [self.source, "--json", output]),
            ("qa.py", [self.source, "--report-json", output, "--report-md", self.dir / "report.md"]),
            ("qa.py", [self.source, "--report-json", self.dir / "report.json", "--report-md", output]),
            ("fork.py", [self.source, output, "--force"]),
            ("editor.py", [self.source, "--pdf", self.pdf, "--docx", self.docx, "--qa", self.qa, "--output", output]),
        ]

    def check_yaml_alias(self, output):
        for script, args in self.yaml_commands(output):
            with self.subTest(script=script, args=list(map(str, args))):
                self.assert_refused(script, *args)

    def symlink(self, link, target, directory=False):
        try:
            link.symlink_to(target, target_is_directory=directory)
        except (OSError, NotImplementedError):
            self.skipTest("文件系统或当前权限不支持符号链接")
        return link

    def hardlink(self, link, target):
        try:
            os.link(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("文件系统不支持硬链接")
        return link

    def test_direct_output_path_is_refused(self):
        self.check_yaml_alias(self.source)

    def test_relative_and_parent_output_paths_are_refused(self):
        self.check_yaml_alias("./resume.yaml")
        self.check_yaml_alias("sub/../resume.yaml")
        self.assert_refused(
            "evidence.py", "sub/../resume.yaml", "--json", self.source,
        )

    def test_symlink_output_and_input_are_refused(self):
        link = self.symlink(self.dir / "link.yaml", Path("resume.yaml"))
        self.check_yaml_alias(link)
        directory = self.symlink(self.dir / "dirlink", self.dir, directory=True)
        self.check_yaml_alias(directory / "resume.yaml")
        self.assert_refused("evidence.py", link, "--json", self.source)

    def test_hardlink_output_is_refused(self):
        self.check_yaml_alias(self.hardlink(self.dir / "hard.yaml", self.source))

    def test_other_input_files_are_protected(self):
        evidence = self.dir / "evidence.txt"
        evidence.write_text("证据", encoding="utf-8")
        cases = [
            ("content_audit.py", [self.source, "--baseline", self.baseline, "--json", self.baseline]),
            ("publish_qa.py", [self.qa, "sub/../qa.json"]),
            ("editor.py", [self.source, "--pdf", self.pdf, "--qa", self.qa, "--output", self.pdf]),
            ("editor.py", [self.source, "--pdf", self.pdf, "--qa", self.qa, "--output", self.qa]),
            ("editor.py", [self.source, "--pdf", self.pdf, "--qa", self.qa, "--output", self.docx]),
            ("editor.py", [self.source, "--pdf", self.pdf, "--docx", self.baseline, "--qa", self.qa, "--output", self.baseline]),
            ("editor.py", [self.source, "--pdf", self.pdf, "--qa", self.qa, "--output", self.dir / "assets/sample-photo.png"]),
            ("render_docx.py", [self.source, "-o", self.docx, "--pdf", self.docx, "--repeat-pdf", self.dir / "repeat.pdf"]),
        ]
        for image in ("sample-photo.png", "sample-logo.png", "icon-github.png"):
            cases.append(("render_docx.py", [self.source, "-o", self.dir / "assets" / image]))
        for flag, path in [
            ("--pdf", self.pdf), ("--docx", self.docx), ("--repeat-pdf", self.pdf),
            ("--word-export-log", self.qa), ("--edit-undo-evidence", evidence),
        ]:
            cases.append(("qa.py", [self.source, flag, path, "--report-md", path]))
        cases.append(("qa.py", [self.source, "--visual-evidence", self.pdf, "--visual-evidence", evidence, "--report-md", evidence]))
        for script, args in cases:
            with self.subTest(script=script, args=list(map(str, args))):
                self.assert_refused(script, *args)

    def test_derived_pdf_and_preview_outputs_are_protected(self):
        for name, pdf in [
            ("derived.word-export.json", "derived.pdf"),
            ("derived.subset.tmp.pdf", "derived.pdf"),
            ("repeat.subset.tmp.pdf", "derived.pdf"),
        ]:
            with self.subTest(name=name):
                source = self.dir / name
                source.write_bytes(self.source.read_bytes())
                self.assert_refused(
                    "render_docx.py", source, "-o", self.dir / "new.docx",
                    "--pdf", pdf, "--repeat-pdf", "repeat.pdf",
                )
        self.hardlink(self.dir / "resume.pdf.p1.png", self.pdf)
        self.assert_refused("preview.py", self.pdf)

    def test_normal_outputs_can_be_created_and_overwritten(self):
        checks = [
            ("evidence.py", lambda out: [self.source, "--json", out], "evidence.json", {0}),
            ("content_audit.py", lambda out: [self.source, "--baseline", self.baseline, "--json", out], "audit.json", {0}),
            ("qa.py", lambda out: [self.source, "--pdf", self.pdf, "--docx", self.docx, "--report-json", out], "qa-out.json", {0, 1, 2}),
            ("qa.py", lambda out: [self.source, "--pdf", self.pdf, "--docx", self.docx, "--report-md", out], "qa-out.md", {0, 1, 2}),
            ("publish_qa.py", lambda out: [self.qa, out], "public.md", {0}),
            ("editor.py", lambda out: [self.source, "--pdf", self.pdf, "--qa", self.qa, "--output", out], "editor.html", {0}),
        ]
        source_before = self.source.read_bytes()
        for script, args, name, codes in checks:
            with self.subTest(script=script, output=name):
                first = self.dir / name
                result = self.run_cli(script, *args(first))
                self.assertIn(result.returncode, codes, result.stdout + result.stderr)
                content = first.read_bytes()
                self.assertTrue(content)
                second = self.dir / ("second-" + name)
                second.write_bytes(b"old output")
                result2 = self.run_cli(script, *args(second.relative_to(self.dir)))
                self.assertEqual(result.returncode, result2.returncode, result2.stdout + result2.stderr)
                self.assertEqual(content, second.read_bytes())
                result3 = self.run_cli(script, *args(second))
                self.assertEqual(result.returncode, result3.returncode)
                self.assertEqual(content, second.read_bytes())

        first_docx = self.dir / "first.docx"
        second_docx = self.dir / "nested/second.docx"
        for output in (first_docx, second_docx):
            result = self.run_cli("render_docx.py", self.source, "--output", output)
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        with zipfile.ZipFile(first_docx) as a, zipfile.ZipFile(second_docx) as b:
            self.assertIsNone(a.testzip())
            self.assertEqual(a.namelist(), b.namelist())
            for name in a.namelist():
                if name != "docProps/core.xml":
                    self.assertEqual(a.read(name), b.read(name), name)

        fork = self.dir / "fork.yaml"
        result = self.run_cli("fork.py", self.source, fork)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(
            yaml.safe_load(source_before.decode("utf-8-sig")),
            yaml.safe_load(fork.read_text(encoding="utf-8")),
        )
        result = self.run_cli("fork.py", self.source, fork, "--force")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

        result = self.run_cli("preview.py", self.pdf)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertTrue((self.dir / "resume.pdf.p1.png").read_bytes().startswith(b"\x89PNG"))
        self.assertEqual(source_before, self.source.read_bytes())

    def test_output_symlink_to_separate_file_still_works(self):
        target = self.dir / "separate.json"
        target.write_text("old", encoding="utf-8")
        link = self.symlink(self.dir / "separate-link.json", target)
        result = self.run_cli("evidence.py", self.source, "--json", link)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("PASS", json.loads(target.read_text(encoding="utf-8"))["status"])
        self.assertTrue(link.is_symlink())

    def test_direct_editor_and_word_export_calls_refuse_overwrite(self):
        def load(name):
            spec = importlib.util.spec_from_file_location("guard_test_" + name, SCRIPTS / (name + ".py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module

        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "同一文件"):
            load("editor").build_editor(self.source, self.pdf, self.qa, self.source)
        with self.assertRaisesRegex(SystemExit, "同一文件"):
            load("render_docx").export_pdf_with_word(self.docx, self.docx)
        self.assertEqual(before, self.snapshot())

    @unittest.skipUnless(shutil.which("pwsh") or shutil.which("powershell"), "未安装 PowerShell")
    def test_powershell_scripts_refuse_overwrite(self):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        hard = self.hardlink(self.dir / "hard.docx", self.docx)
        aliases = [str(self.docx), "sub/../resume.docx", str(hard)]
        if os.name != "nt":
            aliases.append(str(self.symlink(self.dir / "link.docx", Path("resume.docx"))))
        before = self.docx.read_bytes()

        def run(script, *args):
            return subprocess.run(
                [shell, "-NoProfile", "-File", str(SCRIPTS / script), *map(str, args)],
                cwd=self.dir, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=60,
            )

        for alias in aliases:
            commands = [
                ("export_word.ps1", ["-Docx", self.docx, "-Pdf", alias, "-LogPath", self.dir / "safe-log.json"]),
                ("export_word.ps1", ["-Docx", self.docx, "-Pdf", self.dir / "new.pdf", "-RepeatPdf", alias]),
                ("export_word.ps1", ["-Docx", self.docx, "-Pdf", self.dir / "new.pdf", "-LogPath", alias]),
                ("verify_word_edit.ps1", ["-Docx", self.docx, "-FindText", "a", "-ReplaceWith", "b", "-EvidencePath", alias]),
            ]
            for script, args in commands:
                with self.subTest(script=script, args=list(map(str, args))):
                    result = run(script, *args)
                    output = "".join((result.stdout + result.stderr).replace("|", "").split())
                    self.assertNotEqual(0, result.returncode)
                    self.assertIn("refusingtooverwrite", output, result.stdout + result.stderr)
                    self.assertEqual(before, self.docx.read_bytes())
                    self.assertFalse((self.dir / "new.pdf").exists())

        # 正常输出路径应通过检查并继续执行；Linux 上随后因缺少 Word 而停止。
        if os.name != "nt":
            log = self.dir / "normal-log.json"
            result = run("export_word.ps1", "-Docx", self.docx, "-Pdf", self.dir / "normal.pdf", "-LogPath", log)
            self.assertNotEqual(0, result.returncode)
            self.assertTrue(log.is_file(), result.stdout + result.stderr)
            self.assertIn("ComObject", json.loads(log.read_text(encoding="utf-8-sig"))["error"])
            self.assertEqual(before, self.docx.read_bytes())


if __name__ == "__main__":
    unittest.main()

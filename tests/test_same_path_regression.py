"""各命令行脚本不得覆盖输入文件，包括不同写法或链接指向的同一文件。"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ALIASES = ("direct", "dot", "parent", "symlink", "directory_symlink", "hardlink", "input_symlink")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class SamePathRegressionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.dir = self.root / "data"
        self.dir.mkdir()
        (self.dir / "sub").mkdir()
        # 使用隔离副本，失败的测试也不会改动仓库中的内置输入文件。
        self.project = self.root / "project"
        for folder in ("scripts", "assets", "licenses"):
            shutil.copytree(ROOT / folder, self.project / folder,
                            ignore=shutil.ignore_patterns("__pycache__"))
        (self.dir / "assets").mkdir()
        for name in ("sample-photo.png", "sample-logo.png", "icon-github.png", "icon-gmail.png"):
            shutil.copyfile(ROOT / "assets" / name, self.dir / "assets" / name)
        sample = (ROOT / "examples/sample.yaml").read_bytes().replace(b"../assets/", b"assets/")
        sample = sample.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        self.yaml = self.dir / "resume.yaml"
        self.yaml.write_bytes(b"\xef\xbb\xbf" + sample)
        self.baseline = self.dir / "baseline.yaml"
        self.baseline.write_bytes(self.yaml.read_bytes())
        self.pdf = self.dir / "resume.pdf"
        self.docx = self.dir / "resume.docx"
        shutil.copyfile(ROOT / "docs/assets/sample-v3.pdf", self.pdf)
        shutil.copyfile(ROOT / "docs/assets/sample-v3.docx", self.docx)
        self.qa = self.dir / "qa.json"
        self.qa.write_text(json.dumps({"overall": "PASS", "checks": [
            {"name": "PDF 导出", "category": "core", "status": "PASS"},
        ]}, ensure_ascii=False), encoding="utf-8")

    def run_cli(self, script, args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONWARNINGS="ignore")
        return subprocess.run(
            [sys.executable, str(self.project / "scripts" / script), *map(str, args)],
            cwd=self.dir, capture_output=True, text=True, encoding="utf-8",
            env=env, timeout=60,
        )

    def snapshot(self):
        result = {}
        for path in sorted(self.root.rglob("*")):
            if "__pycache__" in path.parts:
                continue
            key = path.relative_to(self.root).as_posix()
            if path.is_symlink():
                result[key] = ("link", os.readlink(path), digest(path) if path.is_file() else None)
            elif path.is_file():
                result[key] = digest(path)
        return result

    def pair(self, source, kind, index=0):
        """返回指向同一文件的（输入参数，输出参数）。"""
        source = Path(source)
        relative = Path(os.path.relpath(source, self.dir)).as_posix()
        suffix = f"{index}"
        try:
            if kind == "direct":
                return str(source), str(source)
            if kind == "dot":
                return relative, "./" + relative
            if kind == "parent":
                return "./" + relative, "sub/../" + relative
            if kind == "symlink":
                link = self.dir / f"symbol-{suffix}"
                link.symlink_to(source)
                return relative, link.name
            if kind == "directory_symlink":
                link = self.dir / f"directory-{suffix}"
                link.symlink_to(source.parent, target_is_directory=True)
                return relative, f"{link.name}/{source.name}"
            if kind == "hardlink":
                link = self.dir / f"hard-{suffix}"
                os.link(source, link)
                return relative, link.name
            if kind == "input_symlink":
                link = self.dir / f"input-symbol-{suffix}.yaml"
                link.symlink_to(source)
                return link.name, str(source)
        except (OSError, NotImplementedError):
            self.skipTest("文件系统或当前权限不支持此类链接")
        raise ValueError(kind)

    def commands(self, name):
        """主输入和其他通过命令行指定的输入。"""
        d = self.dir
        return {
            "render_docx": [
                (self.yaml, lambda i, o: [i, "-o", o]),
            ],
            "evidence": [
                (self.yaml, lambda i, o: [i, "--json", o]),
            ],
            "content_audit": [
                (self.yaml, lambda i, o: [i, "--json", o]),
                (self.baseline, lambda i, o: [self.yaml, "--baseline", i, "--json", o]),
            ],
            "qa": [
                (self.yaml, lambda i, o: [i, "--report-json", o, "--report-md", d / "report.md"]),
                (self.yaml, lambda i, o: [i, "--report-json", d / "report.json", "--report-md", o]),
                (self.docx, lambda i, o: [self.yaml, "--docx", i, "--report-md", o]),
            ],
            "fork": [
                (self.yaml, lambda i, o: [i, o]),
                (self.yaml, lambda i, o: [i, o, "--force"]),
            ],
            "editor": [
                (self.yaml, lambda i, o: [i, "--pdf", self.pdf, "--docx", self.docx, "--qa", self.qa, "--output", o]),
                (self.pdf, lambda i, o: [self.yaml, "--pdf", i, "--docx", self.docx, "--qa", self.qa, "--output", o]),
                (self.docx, lambda i, o: [self.yaml, "--pdf", self.pdf, "--docx", i, "--qa", self.qa, "--output", o]),
                (self.qa, lambda i, o: [self.yaml, "--pdf", self.pdf, "--docx", self.docx, "--qa", i, "--output", o]),
            ],
            "publish_qa": [
                (self.qa, lambda i, o: [i, o]),
            ],
        }[name]

    def assert_refused(self, script, args, source):
        original = digest(source)
        before = self.snapshot()
        result = self.run_cli(script, args)
        output = result.stdout + result.stderr
        self.assertEqual(original, digest(source), output[-1500:])
        self.assertNotEqual(0, result.returncode, output[-1500:])
        self.assertIn("同一文件", result.stderr, output[-1500:])
        self.assertIn("拒绝", result.stderr, output[-1500:])
        self.assertNotIn("Traceback", result.stderr)
        after = self.snapshot()
        changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        self.assertEqual([], changed, "拒绝写入时不应创建或修改文件")

    def check_aliases(self, name, kind):
        # 每个子用例使用独立链接名。
        for index, (source, command) in enumerate(self.commands(name)):
            with self.subTest(script=name, alias=kind, case=index):
                incoming, outgoing = self.pair(source, kind, index)
                self.assert_refused(name + ".py", command(incoming, outgoing), source)

    def check_bundled(self, name, kind):
        source = self.project / "assets/banned-words.json"
        incoming, outgoing = self.pair(source, kind)
        if name == "content_audit":
            self.assert_refused("content_audit.py", [self.yaml, "--json", outgoing], source)
        else:
            with self.subTest(report="json"):
                self.assert_refused("qa.py", [self.yaml, "--report-json", outgoing,
                                             "--report-md", self.dir / "report.md"], source)
            with self.subTest(report="markdown"):
                self.assert_refused("qa.py", [self.yaml, "--report-json", self.dir / "report.json",
                                             "--report-md", outgoing], source)

    def normal_commands(self):
        def render(out):
            return [self.yaml, "-o", out]

        return {
            "render_docx": [("out.docx", render, {0})],
            "evidence": [("out.json", lambda o: [self.yaml, "--json", o], {0})],
            "content_audit": [("out.json", lambda o: [self.yaml, "--baseline", self.baseline, "--json", o], {0})],
            "qa": [
                ("out.json", lambda o: [self.yaml, "--pdf", self.pdf, "--docx", self.docx, "--report-json", o], {0, 2}),
                ("out.md", lambda o: [self.yaml, "--pdf", self.pdf, "--docx", self.docx, "--report-md", o], {0, 2}),
            ],
            "fork": [("out.yaml", lambda o: [self.yaml, o, "--force"], {0})],
            "editor": [("out.html", lambda o: [self.yaml, "--pdf", self.pdf, "--docx", self.docx,
                                               "--qa", self.qa, "--output", o], {0})],
            "publish_qa": [("out.md", lambda o: [self.qa, o], {0})],
        }

    def check_normal(self, name):
        before = self.snapshot()
        for filename, command, codes in self.normal_commands()[name]:
            for existing in (False, True):
                with self.subTest(script=name, filename=filename, existing=existing):
                    out = self.dir / ("old-" + filename if existing else filename)
                    if existing:
                        out.write_bytes(b"old output")
                    result = self.run_cli(name + ".py", command("./" + out.name))
                    message = (result.stdout + result.stderr)[-1500:]
                    self.assertIn(result.returncode, codes, message)
                    self.assertNotIn("同一文件", result.stderr)
                    self.assertTrue(out.is_file(), message)
                    content = out.read_bytes()
                    self.assertTrue(content)
                    self.assertNotEqual(b"old output", content)
                    if name == "render_docx":
                        with zipfile.ZipFile(out) as archive:
                            self.assertIsNone(archive.testzip())
                            self.assertIn("word/document.xml", archive.namelist())
                    elif filename.endswith(".json"):
                        self.assertIsInstance(json.loads(content), dict)
                    elif name == "fork":
                        self.assertEqual(
                            yaml.safe_load(self.yaml.read_text(encoding="utf-8-sig")),
                            yaml.safe_load(content.decode("utf-8")),
                        )
                    elif name == "editor":
                        self.assertIn(b"<html", content.lower())
        after = self.snapshot()
        for key, value in before.items():
            if key.startswith("data/old-"):
                continue
            self.assertEqual(value, after.get(key), key)

    def test_preview_derived_links_are_refused(self):
        for kind in ("symlink", "hardlink"):
            with self.subTest(alias=kind):
                target = Path(str(self.pdf) + ".p1.png")
                try:
                    if kind == "symlink":
                        target.symlink_to(self.pdf.name)
                    else:
                        os.link(self.pdf, target)
                except (OSError, NotImplementedError):
                    self.skipTest("文件系统或当前权限不支持此类链接")
                try:
                    for incoming in (str(self.pdf), "./resume.pdf", "sub/../resume.pdf"):
                        self.assert_refused("preview.py", [incoming], self.pdf)
                finally:
                    target.unlink()

    def test_preview_normal_output(self):
        before = digest(self.pdf)
        result = self.run_cli("preview.py", ["./resume.pdf"])
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertTrue((self.dir / "resume.pdf.p1.png").read_bytes().startswith(b"\x89PNG"))
        self.assertEqual(before, digest(self.pdf))

    def test_all_python_cli_writers_are_covered(self):
        found = set()
        for path in (ROOT / "scripts").glob("*.py"):
            text = path.read_text(encoding="utf-8")
            if re.search(r"\.add_argument\(|sys\.argv", text) and re.search(
                r"\.write_text\(|\.write_bytes\(|\.save\(|open\([^)]*[\"']w[\"']|build_docx\(", text
            ):
                found.add(path.stem)
        self.assertEqual(set(self.normal_commands()) | {"preview"}, found)


SCRIPTS = ("render_docx", "evidence", "content_audit", "qa", "fork", "editor", "publish_qa")


def _add_tests():
    def alias_test(name, kind):
        def test(self):
            self.check_aliases(name, kind)
        return test

    def bundled_test(name, kind):
        def test(self):
            self.check_bundled(name, kind)
        return test

    def normal_test(name):
        def test(self):
            self.check_normal(name)
        return test

    for name in SCRIPTS:
        for kind in ALIASES:
            setattr(SamePathRegressionTest, f"test_{name}_refuses_{kind}", alias_test(name, kind))
        setattr(SamePathRegressionTest, f"test_{name}_normal_output", normal_test(name))
    for name in ("content_audit", "qa"):
        for kind in ALIASES:
            if kind != "input_symlink":
                setattr(SamePathRegressionTest, f"test_{name}_protects_builtin_rules_{kind}",
                        bundled_test(name, kind))


_add_tests()

if __name__ == "__main__":
    unittest.main()

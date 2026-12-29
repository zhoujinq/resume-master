import importlib.util
import re
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V = r"(\d+\.\d+\.\d+)"


def read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


class VersionConsistencyTest(unittest.TestCase):
    maxDiff = None

    def test_all_active_version_sources_are_consistent(self):
        section = read("pyproject.toml").split("[project]", 1)[1]
        section = re.split(r"^\[[^\n]+\]\s*$", section, maxsplit=1, flags=re.M)[0]
        project = re.search(r'^version\s*=\s*["\']' + V + r'["\']', section, re.M)
        self.assertIsNotNone(project, "pyproject.toml version")
        expected = project.group(1)

        editor_sources = [
            ("assets/editor-template.html", r"<title>封板后微调工作台 · resume-master v" + V + r"</title>"),
            ("assets/editor-runtime.js", r"/\* resume-master v" + V + r" editor runtime"),
        ]
        sources = [
            ("README.md", r"^\*\*v" + V + r"\*\*"),
            ("README.md", r"## v" + V + r" 的八个核心机制"),
            ("SKILL.md", r"^# 简历工坊 Pro · v" + V + r"$"),
            ("lite/文件版skill.md", r"^# 简历工坊 Lite · v" + V + r"$"),
            ("scripts/editor.py", r"^VERSION\s*=\s*[\"']" + V + r"[\"']"),
            ("scripts/publish_qa.py", r"\"# Resume Master v" + V + r" 公开样例 QA\""),
            ("docs/index.html", r"<title>简历工坊 Pro v" + V),
            ("docs/index.html", r'<meta property="og:title" content="简历工坊 Pro v' + V + r'"'),
            ("docs/index.html", r'<span class="eyebrow">v' + V + r"</span>"),
            ("docs/index.html", r"简历工坊 Pro · <b>v" + V + r"</b>"),
            ("docs/editor.html", r'"schema"\s*:\s*"resume-editor-state/v1"\s*,\s*"revision"\s*:\s*"v' + V + r"-微调\.1\""),
        ]
        for tutorial in ("docs/tutorial.html", "简历工坊使用教程.html"):
            sources.extend([
                (tutorial, r"<title>.*v" + V + r".*</title>"),
                (tutorial, r'<meta name="description" content="简历工坊 Pro v' + V + r" "),
                (tutorial, r'<span class="eyebrow">v' + V + r" · 使用教程</span>"),
                (tutorial, r'<p class="lede">这是简历工坊 Pro v' + V + r" "),
                (tutorial, r"简历工坊 Pro · <b>v" + V + r"</b>"),
            ])
        editor_sources.extend([
            ("assets/editor-template.html", r"<span>resume-master v" + V + r" · 基于当前封板 PDF 派生</span>"),
            ("assets/editor-template.html", r'id="revision" type="text" value="v' + V + r'-微调\.1"'),
            ("assets/editor-runtime.js", r'source\.revision \|\| "v' + V + r'-微调\.1"'),
            ("assets/editor-runtime.js", r"<dc:creator>resume-master v" + V + r"</dc:creator>"),
            ("assets/editor-runtime.js", r"<cp:lastModifiedBy>resume-master v" + V + r"</cp:lastModifiedBy>"),
        ])
        sources.extend(editor_sources)
        sources.extend(("docs/editor.html", pattern) for _, pattern in editor_sources)

        mismatches = []
        for relative, pattern in sources:
            matches = re.findall(pattern, read(relative), re.M)
            if matches != [expected]:
                mismatches.append(f"{relative}: {pattern} -> {matches}")

        spec = importlib.util.spec_from_file_location("version_consistency_editor", ROOT / "scripts/editor.py")
        editor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(editor)
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "sample.pdf"
            pdf.write_bytes(b"version test")
            for data in ({}, {"delivery": {"pages": 1}}, {"delivery": {"version": ""}}):
                revision = editor.state_from_data(data, Path(tmp), pdf)["revision"]
                if revision != f"v{expected}-微调.1":
                    mismatches.append(f"scripts/editor.py default revision ({data!r}) -> {revision}")
            custom = editor.state_from_data({"delivery": {"version": "v3.3.0"}}, Path(tmp), pdf)["revision"]
            self.assertEqual("v3.3.0-微调.1", custom)

        # Scan active editor sources for additional stale project versions.
        for relative in ("assets/editor-template.html", "assets/editor-runtime.js", "scripts/editor.py"):
            for number, line in enumerate(read(relative).splitlines(), 1):
                for version in re.findall(r"(?<![\w.])v" + V, line):
                    if version != expected:
                        mismatches.append(f"{relative}:{number} -> v{version}")

        self.assertEqual([], mismatches, f"active versions must match v{expected}")


if __name__ == "__main__":
    unittest.main()

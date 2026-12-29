import json
import tempfile
import unittest
import zipfile
from argparse import Namespace
from copy import deepcopy
from pathlib import Path

import fitz
import yaml
from lxml import etree

from test_round42_contact import inspect, W_NS
from test_v341_hardening import evidence, content_audit
from test_v3_docx import renderer
from test_v3_qa import qa
from v3_helpers import minimal_data


class Round74LinkTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def data(self, contacts):
        data = minimal_data()
        data["meta"]["contact"] = contacts
        return data

    def build(self, data):
        out = self.dir / "resume.docx"
        renderer.build_docx(data, out)
        return out

    def plain_runs(self, out):
        with zipfile.ZipFile(out) as archive:
            root = etree.fromstring(archive.read("word/document.xml"))
        result = []
        for run in root.iter(f"{{{W_NS}}}r"):
            if run.getparent().tag == f"{{{W_NS}}}hyperlink":
                continue
            text = "".join(t.text or "" for t in run.iter(f"{{{W_NS}}}t"))
            result.append((text, run))
        return result

    def assert_all_plain(self, value, visible):
        data = self.data(["深圳", {"t": "联系标签", "u": value}])
        data["meta"]["links"] = [{"label": "作品", "url": value}]
        data["sections"][0]["items"][0]["url"] = value
        out = self.build(data)
        targets, links, plain = inspect(out)
        self.assertEqual({}, targets)
        self.assertEqual([], links)
        runs = self.plain_runs(out)
        texts = [text for text, _ in runs]
        for expected in ("联系标签", "作品 " + visible, visible):
            self.assertIn(expected, texts, plain)
            for text, run in runs:
                if text == expected:
                    self.assertIsNone(run.find(f".//{{{W_NS}}}u"))
        contact = next(run for text, run in runs if text == "联系标签")
        self.assertEqual("5A6069", contact.find(f".//{{{W_NS}}}color").get(f"{{{W_NS}}}val"))
        self.assertIsNone(contact.find(f".//{{{W_NS}}}b"))

    def test_non_string_links_are_plain_text_everywhere(self):
        cases = (
            (123, "123"),
            (1.5, "1.5"),
            (True, "True"),
            (["https://example.com"], "['https://example.com']"),
            ({"site": "example.com"}, "{'site': 'example.com'}"),
        )
        for value, visible in cases:
            with self.subTest(value=value):
                self.assert_all_plain(value, visible)
                out = self.build(self.data([{"u": value}]))
                targets, links, plain = inspect(out)
                self.assertEqual([], links)
                self.assertIn(visible, plain)

    def test_unsupported_protocols_are_plain_text_everywhere(self):
        values = (
            "javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,example",
            "file:///example", "vbscript:example", "ftp://example.com/file",
            "www.example.com", "//example.com",
        )
        for value in values:
            with self.subTest(value=value):
                self.assert_all_plain(value, value)
        out = self.build(self.data([{"u": "  javascript:alert(1)  "}]))
        self.assertEqual([], inspect(out)[1])
        out = self.build(self.data([{"t": "联系标签", "u": "java\tscript:alert(1)"}]))
        self.assertEqual([], inspect(out)[1])
        self.assertIn("联系标签", inspect(out)[2])

    def test_control_characters_and_empty_destinations_are_not_links(self):
        for value in ("\x01", "\x01 \x02", "https://", "mailto:", "tel:"):
            with self.subTest(value=value):
                out = self.build(self.data([{"t": "联系标签", "u": value}]))
                targets, links, plain = inspect(out)
                self.assertEqual({}, targets)
                self.assertEqual([], links)
                self.assertIn("联系标签", plain)

    def test_supported_links_remain_clickable_everywhere(self):
        for value in (
            "http://example.com/a", "https://example.com/?a=1&b=2",
            "mailto:example@example.com", "tel:0000",
            "HTTPS://example.com/upper", "  https://example.com/trim  ",
        ):
            with self.subTest(value=value):
                data = self.data([{"t": "联系标签", "url": value}])
                data["meta"]["links"] = [{"label": "作品", "u": value}]
                data["sections"][0]["items"][0]["url"] = value
                _, links, _ = inspect(self.build(data))
                self.assertEqual(3, len(links))
                self.assertEqual({value.strip()}, {target for _, target in links})

    def run_qa(self, data, extra_docx_link=None, drop_pdf_links=False):
        docx = self.build(data)
        targets, _, _ = inspect(docx)
        if extra_docx_link:
            with zipfile.ZipFile(docx) as archive:
                parts = {name: archive.read(name) for name in archive.namelist()}
            name = "word/_rels/document.xml.rels"
            rels = etree.fromstring(parts[name])
            namespace = etree.QName(rels).namespace
            etree.SubElement(rels, f"{{{namespace}}}Relationship", {
                "Id": "rIdExtra",
                "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
                "Target": extra_docx_link,
                "TargetMode": "External",
            })
            parts[name] = etree.tostring(rels)
            with zipfile.ZipFile(docx, "w") as archive:
                for part, content in parts.items():
                    archive.writestr(part, content)
        source = self.dir / "resume.yaml"
        source.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        pdf_path = self.dir / "resume.pdf"
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((50, 50), "sample")
            if not drop_pdf_links:
                for target in targets.values():
                    if target:
                        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(10, 10, 30, 30), "uri": target})
            pdf.save(pdf_path)
        report = self.dir / "qa.json"
        qa.run(Namespace(
            yaml=source, pdf=pdf_path, docx=docx, repeat_pdf=None, pages=1,
            visual_evidence=[], word_export_log=None, edit_undo_evidence=None,
            report_json=report, report_md=self.dir / "qa.md",
        ))
        return {c["name"]: c for c in json.loads(report.read_text(encoding="utf-8"))["checks"]}

    def test_qa_does_not_expect_links_for_plain_contacts(self):
        for contact in ({"t": "微信"}, {"t": "微信", "u": None}, {"t": "微信", "u": ""}, {"t": "微信", "url": "  "}):
            with self.subTest(contact=contact):
                checks = self.run_qa(self.data(["深圳", contact]))
                self.assertEqual("NOT_APPLICABLE", checks["PDF 真实链接"]["status"], checks["PDF 真实链接"])
                self.assertEqual("NOT_APPLICABLE", checks["DOCX 真实链接"]["status"], checks["DOCX 真实链接"])
        checks = self.run_qa(self.data([{"t": "微信"}, {"t": "主页", "u": "https://example.com"}]))
        self.assertEqual("PASS", checks["PDF 真实链接"]["status"])
        self.assertEqual("PASS", checks["DOCX 真实链接"]["status"])

    def test_qa_reads_supported_docx_links_correctly(self):
        for value in (
            "tel:0000", "https://example.com/?a=1&b=2",
            "  https://example.com/x  ", "HTTPS://example.com/x",
            "MailTo:example@example.com", "https://example.com/?a='1'&b=2",
        ):
            with self.subTest(value=value):
                checks = self.run_qa(self.data([{"t": "联系标签", "u": value}]))
                for name in ("PDF 真实链接", "DOCX 真实链接", "链接双端同步"):
                    self.assertEqual("PASS", checks[name]["status"], f"{name}: {checks[name]}")

    def test_qa_detects_unexpected_and_missing_links(self):
        data = self.data([{"t": "主页", "u": "https://example.com"}])
        checks = self.run_qa(data, extra_docx_link="javascript:alert(1)")
        self.assertEqual("FAIL", checks["DOCX 真实链接"]["status"], checks["DOCX 真实链接"])
        self.assertIn("javascript:alert(1)", checks["DOCX 真实链接"]["detail"])
        checks = self.run_qa(data, drop_pdf_links=True)
        self.assertEqual("FAIL", checks["PDF 真实链接"]["status"])
        self.assertEqual("FAIL", checks["链接双端同步"]["status"])

    def test_qa_rejects_explicitly_configured_invalid_links(self):
        for value in (123, "javascript:alert(1)", "www.example.com"):
            with self.subTest(value=value):
                checks = self.run_qa(self.data([{"t": "联系标签", "u": value}]))
                for name in ("PDF 真实链接", "DOCX 真实链接"):
                    self.assertEqual("FAIL", checks[name]["status"], checks[name])
                    self.assertIn("无效链接", checks[name]["detail"])

    def test_coverage_checks_displayed_short_link_text(self):
        data = self.data(["深圳", {"u": "https://example.com/contact"}])
        data["meta"]["links"] = [{"label": "作品", "short": "作品集", "url": "https://example.com/work"}]
        out = self.build(data)
        text = qa.docx_text(out)
        atoms = qa.content_atoms(data)
        self.assertEqual([], qa.coverage(atoms, text))
        self.assertIn("作品集", qa.coverage(atoms, text.replace("作品集", "")))
        self.assertIn("https://example.com/contact", qa.coverage(atoms, text.replace("https://example.com/contact", "")))
        checks = self.run_qa(data)
        self.assertEqual("PASS", checks["PDF 真实链接"]["status"])


class Round74NumberTest(unittest.TestCase):
    def check(self, fact, text, extra=None):
        data = minimal_data()
        data["facts"][0]["statement"] = fact
        refs = ["F001"]
        if extra is not None:
            data["facts"][1]["statement"] = extra
            refs.append("F002")
        data["sections"][0]["items"][0]["bullets"] = [{"text": text, "facts": refs}]
        baseline = deepcopy(data)
        baseline["sections"][0]["items"][0]["bullets"][0]["text"] = fact
        audit = content_audit.audit_content(data, baseline=baseline)
        return evidence.validate_resume(data), any(c["code"] == "NUMBER_CHANGED" for c in audit)

    def test_grouped_numbers_are_not_split_into_false_evidence(self):
        cases = (
            ("服务 120,300 家客户", "服务 300,120 家客户", None),
            ("服务 1,000 和 2,500 家客户", "服务 1,500 家客户", None),
            ("服务 2,000 家客户", "服务 5,000 家客户", "另有 5 家客户"),
            ("服务 12,200 家客户", "服务 200 家客户", None),
            ("营收 1,200.50 万元", "营收 200.50 万元", None),
            ("服务 12，200 家客户", "服务 12 家客户", None),
        )
        for fact, text, extra in cases:
            with self.subTest(fact=fact, text=text):
                errors, _ = self.check(fact, text, extra)
                self.assertTrue(errors, f"{fact!r} -> {text!r}")

    def test_polishing_audit_detects_rearranged_digit_groups(self):
        for before, after in (
            ("服务 120,300 家客户", "服务 300,120 家客户"),
            ("覆盖 1,200,300 人", "覆盖 1,300,200 人"),
        ):
            with self.subTest(before=before):
                _, changed = self.check(before, after)
                self.assertTrue(changed)

    def test_unchanged_grouped_numbers_and_separate_lists_still_pass(self):
        cases = (
            ("服务 1,200,300 家客户", "累计服务 1,200,300 家客户"),
            ("服务 12，200 家客户", "服务 12,200 家客户"),
            ("营收 1,200.50 万元", "营收 1,200.50 万元"),
            ("分别完成 3,5,8 项", "完成 5 项、3 项和 8 项"),
            ("完成 1, 200 家", "完成 200 家、1 家"),
            ("覆盖 2023,2024 年", "覆盖 2024 年和 2023 年"),
            ("激活率为 30%", "激活率为 30%"),
        )
        for fact, text in cases:
            with self.subTest(fact=fact, text=text):
                errors, changed = self.check(fact, text)
                self.assertEqual([], errors)
                self.assertFalse(changed)


if __name__ == "__main__":
    unittest.main()

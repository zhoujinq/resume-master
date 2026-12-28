import tempfile
import unittest
import zipfile
from pathlib import Path

from test_v3_docx import renderer
from v3_helpers import valid_data

REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def build(contact):
    tmp = tempfile.TemporaryDirectory()
    data = valid_data()
    data["meta"]["photo"] = None
    data["meta"]["contact"] = contact
    out = Path(tmp.name) / "resume.docx"
    renderer.build_docx(data, out)
    return tmp, out


def inspect(out):
    from lxml import etree

    with zipfile.ZipFile(out) as zf:
        rels = etree.fromstring(zf.read("word/_rels/document.xml.rels"))
        doc = etree.fromstring(zf.read("word/document.xml"))
    targets = {
        rel.get("Id"): rel.get("Target")
        for rel in rels
        if rel.get("Type", "").endswith("/hyperlink")
    }
    links = []
    for node in doc.iter(f"{{{W_NS}}}hyperlink"):
        text = "".join(t.text or "" for t in node.iter(f"{{{W_NS}}}t"))
        links.append((text, targets.get(node.get(f"{{{R_NS}}}id"))))
    plain = [
        "".join(t.text or "" for t in p.iter(f"{{{W_NS}}}t"))
        for p in doc.iter(f"{{{W_NS}}}p")
    ]
    return targets, links, plain


class Round42ContactLinkTest(unittest.TestCase):
    def assert_plain_contact(self, value):
        tmp, out = build(["深圳", value])
        try:
            targets, links, plain = inspect(out)
            self.assertNotIn("", targets.values(), f"出现空目标超链接：{targets}")
            self.assertFalse(
                any(not (target or "").strip() for _, target in links),
                f"联系方式被写成空目标超链接：{links}",
            )
            self.assertFalse(any("example@example.com" in text for text, _ in links))
            self.assertTrue(
                any("深圳 · example@example.com" in text for text in plain),
                f"联系方式文本丢失：{plain[:6]}",
            )
        finally:
            tmp.cleanup()

    def test_contact_dict_without_url_is_plain_text(self):
        self.assert_plain_contact({"t": "example@example.com"})

    def test_contact_dict_with_empty_url_is_plain_text(self):
        self.assert_plain_contact({"t": "example@example.com", "u": ""})

    def test_contact_dict_with_null_url_is_plain_text(self):
        self.assert_plain_contact({"t": "example@example.com", "u": None})

    def test_contact_dict_with_blank_url_is_plain_text(self):
        self.assert_plain_contact({"t": "example@example.com", "u": "   "})

    def test_contact_dict_with_real_url_stays_linked(self):
        tmp, out = build(["深圳", {"t": "example@example.com", "u": "mailto:example@example.com"}])
        try:
            _, links, _ = inspect(out)
            self.assertIn(("example@example.com", "mailto:example@example.com"), links)
        finally:
            tmp.cleanup()

    def test_contact_dict_with_only_url_uses_url_as_text(self):
        tmp, out = build([{"u": "https://example.com/me"}])
        try:
            _, links, _ = inspect(out)
            self.assertIn(("https://example.com/me", "https://example.com/me"), links)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()

import unittest

from bio_spider.text import clean_wikitext
from bio_spider.wiki import select_section


class WikiHelpersTest(unittest.TestCase):
    def test_select_section_exact_and_alias(self):
        sections = [
            {"index": "1", "line": "Medical uses"},
            {"index": "2", "line": "Adverse effects"},
            {"index": "3", "line": "Mechanism of action"},
        ]
        self.assertEqual(select_section(sections, ["uses"])["index"], "1")
        self.assertEqual(select_section(sections, ["mechanism"])["index"], "3")

    def test_clean_wikitext_removes_refs_templates_and_keeps_links(self):
        raw = """
== Medical uses ==
Rituximab treats [[non-Hodgkin lymphoma]]<ref>{{cite journal}}</ref>.
{{cleanup|date=2020}}
# [[chronic lymphocytic leukemia|CLL]]
"""
        text = clean_wikitext(raw)
        self.assertIn("Medical uses", text)
        self.assertIn("non-Hodgkin lymphoma", text)
        self.assertIn("CLL", text)
        self.assertNotIn("cite journal", text)
        self.assertNotIn("cleanup", text)


if __name__ == "__main__":
    unittest.main()

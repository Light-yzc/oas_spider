import tempfile
import unittest
from pathlib import Path

from bio_spider.pipeline import read_drug_names, run_pipeline
from bio_spider.targets import TargetResolver
from bio_spider.uniprot import UniProtLookupResult
from bio_spider.wiki import WikiResult, WikiSection


class FakeWikiClient:
    def fetch_sections(self, title, languages):
        result = WikiResult(requested_title=title, requested_languages=languages)
        if title.lower() == "mystery":
            return result
        result.sections["medical_uses"] = WikiSection(
            kind="medical_uses",
            language="en",
            page_title=title,
            page_id=1,
            section_title="Medical uses",
            section_index="1",
            url=f"https://en.wikipedia.org/wiki/{title}",
            wikitext="== Medical uses ==\nUsed in lymphoma.",
            text="Medical uses\nUsed in lymphoma.",
        )
        result.sections["mechanism"] = WikiSection(
            kind="mechanism",
            language="en",
            page_title=title,
            page_id=1,
            section_title="Mechanism of action",
            section_index="2",
            url=f"https://en.wikipedia.org/wiki/{title}",
            wikitext="== Mechanism ==\nTargeted against CD20.",
            text="Mechanism\nTargeted against CD20.",
        )
        return result


class FakeUniProtClient:
    def lookup_target(self, target):
        return UniProtLookupResult(
            status="ok",
            query="fake",
            entry={},
            parsed={
                "accession": "P11836",
                "uniprot_id": "CD20_HUMAN",
                "gene": "MS4A1",
                "protein_name": "B-lymphocyte antigen CD20",
                "function": "Function text.",
                "pharmaceutical": "Pharmaceutical text.",
                "subunit": "",
                "subcellular_location": "Cell membrane.",
                "structure_summary": "PDB: 8VGN",
                "pdb_ids": ["8VGN"],
                "alphafold_ids": ["P11836"],
            },
        )


class PipelineTest(unittest.TestCase):
    def test_read_txt_input_dedupes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "drugs.txt"
            path.write_text("Rituximab\n\nrituximab\n# comment\nTrastuzumab\n", encoding="utf-8")
            self.assertEqual(read_drug_names(path), ["Rituximab", "Trastuzumab"])

    def test_pipeline_writes_outputs_and_missing_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = run_pipeline(
                drug_names=["Rituximab", "Mystery"],
                output_dir=Path(tmp),
                languages=["en", "zh"],
                wiki_client=FakeWikiClient(),
                target_resolver=TargetResolver(),
                uniprot_client=FakeUniProtClient(),
            )
            self.assertEqual(summary.total, 2)
            self.assertEqual(summary.ok, 1)
            self.assertEqual(summary.needs_review, 1)
            self.assertTrue(summary.results_csv.exists())
            self.assertTrue(summary.results_jsonl.exists())
            self.assertTrue(summary.missing_targets_csv.exists())
            missing = summary.missing_targets_csv.read_text(encoding="utf-8")
            self.assertIn("Mystery", missing)
            self.assertIn("missing_target", missing)


if __name__ == "__main__":
    unittest.main()

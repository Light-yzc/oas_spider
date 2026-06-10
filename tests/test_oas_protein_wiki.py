import csv
import tempfile
import unittest
from pathlib import Path

from bio_spider.oas_protein_wiki import (
    WikiPageLookup,
    classify_wiki_match,
    collect_oas_protein_candidates,
    normalize_oas_gene_calls,
    run_oas_protein_wiki,
    select_wiki_search_title,
)


class FakeWikiPageLookupClient:
    def lookup(self, query, languages):
        return WikiPageLookup(
            query=query,
            status="ok",
            language=languages[0],
            title=query,
            url=f"https://en.wikipedia.org/wiki/{query}",
            extract=f"{query} is a Wikipedia extract.",
            match_type="exact",
        )


def write_oas(path: Path) -> None:
    fields = [
        "antibody_id",
        "v_call_heavy",
        "d_call_heavy",
        "j_call_heavy",
        "v_call_light",
        "j_call_light",
        "antibody_heavy_sequence",
        "antibody_light_sequence",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow(
            {
                "antibody_id": "oas::1",
                "v_call_heavy": "IGHV1-2*02",
                "d_call_heavy": "IGHD6-19*01",
                "j_call_heavy": "IGHJ6*02",
                "v_call_light": "IGKV1-39*01",
                "j_call_light": "IGKJ1*01",
                "antibody_heavy_sequence": "QVQLVQSGAEVKKPGASVKVSCKAS",
                "antibody_light_sequence": "QSVLTQPPSVSEAPRQRVTISCSGS",
            }
        )


class OASProteinWikiTest(unittest.TestCase):
    def test_normalize_oas_gene_calls_removes_alleles(self):
        self.assertEqual(normalize_oas_gene_calls("IGHV1-2*02,IGHV1-69*01"), ["IGHV1-2", "IGHV1-69"])

    def test_select_wiki_search_title_rejects_unrelated_results(self):
        self.assertEqual(select_wiki_search_title("IGHD2-4", [{"title": "Growth hormone 1"}]), "")
        self.assertEqual(select_wiki_search_title("IGHD2-4", [{"title": "IGH@"}]), "IGH@")

    def test_classify_wiki_match_marks_locus_pages(self):
        self.assertEqual(classify_wiki_match("IGHD2-4", "IGH@"), "locus")
        self.assertEqual(classify_wiki_match("IGHV1-2", "IGHV1-2"), "exact")

    def test_collect_oas_protein_candidates_reads_gene_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            write_oas(path)
            candidates = collect_oas_protein_candidates(path)
            self.assertIn("IGHV1-2", candidates)
            self.assertEqual(candidates["IGHV1-2"].source_fields, {"v_call_heavy"})

    def test_run_oas_protein_wiki_writes_wiki_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            out = Path(tmp) / "out"
            write_oas(path)
            manifest = run_oas_protein_wiki(
                input_path=path,
                output_dir=out,
                wiki_client=FakeWikiPageLookupClient(),
                languages=["en"],
            )
            self.assertEqual(manifest["wiki_ok"], 5)
            results = (out / "oas_protein_wiki.csv").read_text(encoding="utf-8")
            self.assertIn("IGHV1-2", results)
            self.assertIn("Wikipedia extract", results)
            self.assertIn("wiki_match_type", results)


if __name__ == "__main__":
    unittest.main()

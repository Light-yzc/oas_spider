import csv
import tempfile
import unittest
from pathlib import Path

from bio_spider.ncbi_gene import NCBIGeneLookup
from bio_spider.oas_knowledge import run_oas_knowledge
from bio_spider.oas_protein_uniprot import OASUniProtResult
from bio_spider.oas_protein_wiki import WikiPageLookup


class FakeOASUniProtClient:
    def lookup_gene(self, symbol, organism_id, reviewed="true", size=5):
        if symbol == "IGHV1-2":
            return OASUniProtResult(
                status="ok",
                query=f"(gene:{symbol}) AND (organism_id:{organism_id})",
                organism_id=organism_id,
                reviewed=reviewed,
                parsed={
                    "accession": "P23083",
                    "uniprot_id": "HV102_HUMAN",
                    "gene": "IGHV1-2",
                    "protein_name": "Immunoglobulin heavy variable 1-2",
                    "function": "Participates in antigen recognition.",
                    "subcellular_location": "",
                    "structure_summary": "AlphaFoldDB: P23083",
                    "pdb_ids": [],
                    "alphafold_ids": ["P23083"],
                },
            )
        return OASUniProtResult(
            status="not_found",
            query=f"(gene:{symbol}) AND (organism_id:{organism_id})",
            organism_id=organism_id,
            reviewed=reviewed,
            candidates=[{"accession": "A0A", "uniprot_id": "A0A_MOUSE", "gene": symbol, "protein_name": ""}],
            message="missing",
        )


class FakeWikiClient:
    def lookup(self, query, languages):
        match_type = "locus" if query == "IGHJ6" else "exact"
        return WikiPageLookup(
            query=query,
            status="ok",
            language="en",
            title=query,
            url=f"https://en.wikipedia.org/wiki/{query}",
            extract=f"{query} background text.",
            match_type=match_type,
        )


class FakeNCBIGeneClient:
    def lookup_gene(self, symbol, organism_id, size=5):
        if symbol == "IGHJ6":
            return NCBIGeneLookup(
                status="ok",
                query=f"{symbol}[Gene Name] AND txid{organism_id}[Organism:exp]",
                organism_id=organism_id,
                parsed={
                    "gene_id": "28475",
                    "symbol": "IGHJ6",
                    "description": "immunoglobulin heavy joining 6",
                    "summary": "Joining segment used in immunoglobulin heavy chain rearrangement.",
                    "chromosome": "14",
                    "map_location": "14q32.33",
                    "url": "https://www.ncbi.nlm.nih.gov/gene/28475",
                },
            )
        return NCBIGeneLookup(
            status="not_found",
            query=f"{symbol}[Gene Name] AND txid{organism_id}[Organism:exp]",
            organism_id=organism_id,
            message="missing",
        )


def write_oas(path: Path) -> None:
    fields = ["antibody_id", "species", "v_call_heavy", "j_call_heavy", "antibody_heavy_sequence", "antibody_light_sequence"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow(
            {
                "antibody_id": "oas::1",
                "species": "human",
                "v_call_heavy": "IGHV1-2*02",
                "j_call_heavy": "IGHJ6*02",
                "antibody_heavy_sequence": "QVQLVQSGAEVKKPGASVKVSCKAS",
                "antibody_light_sequence": "QSVLTQPPSVSEAPRQRVTISCSGS",
            }
        )


class OASKnowledgeTest(unittest.TestCase):
    def test_run_oas_knowledge_writes_combined_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            out = Path(tmp) / "out"
            write_oas(path)
            manifest = run_oas_knowledge(
                input_path=path,
                output_dir=out,
                uniprot_client=FakeOASUniProtClient(),
                ncbi_gene_client=FakeNCBIGeneClient(),
                wiki_client=FakeWikiClient(),
                languages=["en"],
                include_generated_text=True,
                workers=2,
            )
            self.assertEqual(manifest["workers"], 2)
            self.assertEqual(manifest["knowledge_ok"], 2)
            with (out / "oas_knowledge.csv").open("r", encoding="utf-8", newline="") as handle:
                rows = {row["query"]: row for row in csv.DictReader(handle)}
            row = rows["IGHV1-2"]
            self.assertEqual(row["uniprot_accession"], "P23083")
            self.assertIn("Participates in antigen recognition", row["knowledge_text_en"])
            self.assertIn("Wikipedia background", row["knowledge_text_en"])
            self.assertIn("UniProt 将该候选映射到", row["knowledge_text_zh"])
            fallback_row = rows["IGHJ6"]
            self.assertEqual(fallback_row["ncbi_gene_id"], "28475")
            self.assertEqual(fallback_row["wiki_match_type"], "locus")
            self.assertEqual(fallback_row["wiki_used_in_text"], "false")
            self.assertIn("NCBI Gene summary", fallback_row["knowledge_text_en"])
            self.assertNotIn("IGHJ6 background text", fallback_row["knowledge_text_en"])
            missing = (out / "oas_knowledge_missing.csv").read_text(encoding="utf-8")
            self.assertNotIn("IGHJ6", missing)

    def test_generated_text_is_disabled_by_default_but_wiki_extract_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            out = Path(tmp) / "out"
            write_oas(path)
            manifest = run_oas_knowledge(
                input_path=path,
                output_dir=out,
                uniprot_client=FakeOASUniProtClient(),
                ncbi_gene_client=FakeNCBIGeneClient(),
                wiki_client=FakeWikiClient(),
                languages=["en"],
            )
            self.assertFalse(manifest["include_generated_text"])
            with (out / "oas_knowledge.csv").open("r", encoding="utf-8", newline="") as handle:
                rows = {row["query"]: row for row in csv.DictReader(handle)}
            self.assertEqual(rows["IGHV1-2"]["knowledge_text_en"], "")
            self.assertEqual(rows["IGHV1-2"]["knowledge_text_zh"], "")
            self.assertEqual(rows["IGHJ6"]["wiki_match_type"], "locus")
            self.assertEqual(rows["IGHJ6"]["wiki_extract"], "IGHJ6 background text.")
            self.assertEqual(rows["IGHJ6"]["wiki_used_in_text"], "false")


if __name__ == "__main__":
    unittest.main()

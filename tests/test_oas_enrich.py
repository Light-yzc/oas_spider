import csv
import tempfile
import unittest
from pathlib import Path

from bio_spider.oas_enrich import load_oas_mapping, run_oas_enrichment
from bio_spider.targets import TargetResolver
from bio_spider.uniprot import UniProtLookupResult
from bio_spider.wiki import WikiResult, WikiSection


class FakeWikiClient:
    def fetch_sections(self, title, languages):
        result = WikiResult(requested_title=title, requested_languages=languages)
        result.sections["medical_uses"] = WikiSection(
            kind="medical_uses",
            language="en",
            page_title=title,
            page_id=1,
            section_title="Medical uses",
            section_index="1",
            url=f"https://en.wikipedia.org/wiki/{title}",
            wikitext="",
            text=f"{title} is used in B-cell lymphoma.",
        )
        result.sections["mechanism"] = WikiSection(
            kind="mechanism",
            language="en",
            page_title=title,
            page_id=1,
            section_title="Mechanism of action",
            section_index="2",
            url=f"https://en.wikipedia.org/wiki/{title}",
            wikitext="",
            text=f"{title} is targeted against CD20.",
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
                "pharmaceutical": "",
                "subunit": "",
                "subcellular_location": "Cell membrane.",
                "structure_summary": "PDB: 8VGN",
                "pdb_ids": ["8VGN"],
                "alphafold_ids": ["P11836"],
            },
        )


def write_oas(path: Path) -> None:
    fields = [
        "antibody_id",
        "antibody_sequence_hash",
        "species",
        "disease",
        "b_source",
        "b_type",
        "isotype_heavy",
        "isotype_light",
        "v_call_heavy",
        "j_call_heavy",
        "v_call_light",
        "j_call_light",
        "cdr3_heavy",
        "cdr3_light",
        "antibody_heavy_sequence",
        "antibody_light_sequence",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow(
            {
                "antibody_id": "oas::1",
                "antibody_sequence_hash": "hash1",
                "species": "human",
                "disease": "SARS-COV-2",
                "b_source": "PBMC",
                "b_type": "Naive-B-Cells",
                "isotype_heavy": "IGHM",
                "isotype_light": "IGL",
                "v_call_heavy": "IGHV1-2*02",
                "j_call_heavy": "IGHJ6*02",
                "v_call_light": "IGLV2-14*01",
                "j_call_light": "IGLJ2*01",
                "cdr3_heavy": "ARAGAVA",
                "cdr3_light": "AAWDDSL",
                "antibody_heavy_sequence": "QVQLVQSGAEVKKPGASVKVSCKAS",
                "antibody_light_sequence": "QSVLTQPPSVSEAPRQRVTISCSGS",
            }
        )


class OASEnrichTest(unittest.TestCase):
    def test_load_oas_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mapping.csv"
            path.write_text(
                "antibody_id,antibody_name,target_symbol,target_alias\noas::1,Rituximab,MS4A1,CD20\n",
                encoding="utf-8",
            )
            mapping = load_oas_mapping(path, "antibody_id")
            self.assertEqual(mapping["oas::1"].drug_name, "Rituximab")
            self.assertEqual(mapping["oas::1"].target_alias, "CD20")

    def test_run_oas_enrichment_writes_joined_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            oas_path = Path(tmp) / "oas.csv"
            mapping_path = Path(tmp) / "mapping.csv"
            out = Path(tmp) / "out"
            write_oas(oas_path)
            mapping_path.write_text(
                "antibody_id,antibody_name,target_symbol,target_alias\noas::1,Rituximab,MS4A1,CD20\n",
                encoding="utf-8",
            )
            manifest = run_oas_enrichment(
                input_path=oas_path,
                mapping_path=mapping_path,
                output_dir=out,
                join_key="antibody_id",
                languages=["en"],
                wiki_client=FakeWikiClient(),
                target_resolver=TargetResolver(),
                uniprot_client=FakeUniProtClient(),
            )
            self.assertEqual(manifest["exported_records"], 1)
            results = (out / "oas_enriched_results.csv").read_text(encoding="utf-8")
            self.assertIn("oas::1", results)
            self.assertIn("Rituximab", results)
            self.assertIn("P11836", results)


if __name__ == "__main__":
    unittest.main()

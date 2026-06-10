import csv
import tempfile
import unittest
from pathlib import Path

from bio_spider.oas_protein_uniprot import (
    OASUniProtResult,
    infer_primary_organism_id,
    organism_id_from_species,
    run_oas_protein_uniprot,
)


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
                    "function": "Function text.",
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


class OASProteinUniProtTest(unittest.TestCase):
    def test_organism_id_from_species(self):
        self.assertEqual(organism_id_from_species("human"), "9606")
        self.assertEqual(organism_id_from_species("mouse_C57BL/6"), "10090")

    def test_infer_primary_organism_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            write_oas(path)
            self.assertEqual(infer_primary_organism_id(path), "9606")

    def test_run_oas_protein_uniprot_writes_knowledge_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            out = Path(tmp) / "out"
            write_oas(path)
            manifest = run_oas_protein_uniprot(
                input_path=path,
                output_dir=out,
                uniprot_client=FakeOASUniProtClient(),
            )
            self.assertEqual(manifest["uniprot_ok"], 1)
            results = (out / "oas_protein_uniprot.csv").read_text(encoding="utf-8")
            self.assertIn("P23083", results)
            self.assertIn("Immunoglobulin heavy variable 1-2", results)
            missing = (out / "oas_protein_uniprot_missing.csv").read_text(encoding="utf-8")
            self.assertIn("IGHJ6", missing)


if __name__ == "__main__":
    unittest.main()

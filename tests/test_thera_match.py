import csv
import tempfile
import unittest
from pathlib import Path

from bio_spider.thera_match import parse_therapeutic_csv, run_oas_therapeutic_mapping


HEAVY = "QVQLVQSGAEVKKPGASVKVSCKASGYTFTGYYMHWVRQAPGQGLEWMGW"
LIGHT = "QSVLTQPPSVSEAPRQRVTISCSGSSSNIGNNAVNWYQQLPGKAPKLLIY"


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
                "antibody_id": "oas::thera",
                "antibody_sequence_hash": "hash-thera",
                "species": "human",
                "disease": "test",
                "b_source": "PBMC",
                "b_type": "B cells",
                "isotype_heavy": "IGHG1",
                "isotype_light": "IGK",
                "v_call_heavy": "IGHV1-2*02",
                "j_call_heavy": "IGHJ6*02",
                "v_call_light": "IGKV1-39*01",
                "j_call_light": "IGKJ1*01",
                "cdr3_heavy": "CARDRST",
                "cdr3_light": "CQQYNS",
                "antibody_heavy_sequence": HEAVY,
                "antibody_light_sequence": LIGHT,
            }
        )


def write_thera(path: Path) -> None:
    fields = [
        "Therapeutic",
        "Format",
        "Highest_Clin_Trial (Feb '25)",
        "Est. Status",
        "HeavySequence",
        "LightSequence",
        "HeavySequence(ifbispec)",
        "LightSequence(ifbispec)",
        "Year Proposed",
        "Target",
        "Alternative Therapeutic Names",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow(
            {
                "Therapeutic": "Examplemab",
                "Format": "Whole mAb",
                "Highest_Clin_Trial (Feb '25)": "Approved",
                "Est. Status": "Active",
                "HeavySequence": HEAVY,
                "LightSequence": LIGHT,
                "HeavySequence(ifbispec)": "na",
                "LightSequence(ifbispec)": "na",
                "Year Proposed": "2026",
                "Target": "ERBB2/CD340/HER2",
                "Alternative Therapeutic Names": "Example-mAb",
            }
        )


class TheraMatchTest(unittest.TestCase):
    def test_parse_therapeutic_csv_extracts_target_and_sequences(self):
        text = (
            "Therapeutic,Format,HeavySequence,LightSequence,HeavySequence(ifbispec),"
            "LightSequence(ifbispec),Target\n"
            f"Examplemab,Whole mAb,{HEAVY},{LIGHT},na,na,ERBB2/CD340/HER2\n"
        )
        records = parse_therapeutic_csv(text)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].therapeutic, "Examplemab")
        self.assertEqual(records[0].target_symbol, "ERBB2")
        self.assertEqual(records[0].target_alias, "ERBB2/CD340/HER2")

    def test_run_oas_therapeutic_mapping_writes_enrichment_mapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            oas_path = Path(tmp) / "oas.csv"
            thera_path = Path(tmp) / "thera.csv"
            out = Path(tmp) / "out"
            write_oas(oas_path)
            write_thera(thera_path)

            manifest = run_oas_therapeutic_mapping(
                input_path=oas_path,
                output_dir=out,
                thera_csv_path=thera_path,
            )

            self.assertEqual(manifest["accepted_mappings"], 1)
            mapping = (out / "oas_therapeutic_mapping.csv").read_text(encoding="utf-8")
            self.assertIn("oas::thera", mapping)
            self.assertIn("Examplemab", mapping)
            self.assertIn("ERBB2", mapping)
            matches = (out / "oas_therapeutic_matches.csv").read_text(encoding="utf-8")
            self.assertIn("exact_pair", matches)


if __name__ == "__main__":
    unittest.main()

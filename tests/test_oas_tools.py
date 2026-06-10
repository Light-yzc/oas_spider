import csv
import gzip
import json
import tempfile
import unittest
from pathlib import Path

from bio_spider.oas_tools import export_oas_docs, inspect_oas, iter_records


FIELDS = [
    "antibody_id",
    "source_dataset",
    "species",
    "b_source",
    "b_type",
    "disease",
    "isotype_heavy",
    "isotype_light",
    "antibody_heavy_sequence",
    "antibody_light_sequence",
    "antibody_sequence_hash",
    "productive_heavy",
    "productive_light",
    "v_call_heavy",
    "d_call_heavy",
    "j_call_heavy",
    "v_call_light",
    "j_call_light",
    "cdr1_heavy",
    "cdr2_heavy",
    "cdr3_heavy",
    "cdr1_light",
    "cdr2_light",
    "cdr3_light",
    "study_link",
    "study_author",
]


def write_sample(path: Path) -> None:
    rows = [
        {
            "antibody_id": "sample::0",
            "source_dataset": "oas_paired_new_human",
            "species": "human",
            "b_source": "PBMC",
            "b_type": "Naive-B-Cells",
            "disease": "SARS-COV-2",
            "isotype_heavy": "IGHM",
            "isotype_light": "IGL",
            "antibody_heavy_sequence": "QVQLVQSGAEVKKPGASVKVSCKAS",
            "antibody_light_sequence": "QSVLTQPPSVSEAPRQRVTISCSGS",
            "antibody_sequence_hash": "abc123",
            "productive_heavy": "T",
            "productive_light": "T",
            "v_call_heavy": "IGHV1-2*02",
            "d_call_heavy": "IGHD6-19*01",
            "j_call_heavy": "IGHJ6*02",
            "v_call_light": "IGLV2-14*01",
            "j_call_light": "IGLJ2*01",
            "cdr1_heavy": "GYTFTGYY",
            "cdr2_heavy": "INPNSGGT",
            "cdr3_heavy": "ARAGAVAASKGYYYYYYGMDV",
            "cdr1_light": "SSNIGNNA",
            "cdr2_light": "YDD",
            "cdr3_light": "AAWDDSLNVVV",
            "study_link": "https://doi.org/example",
            "study_author": "Example et al., 2026",
        }
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def write_raw_oas_gz(path: Path) -> None:
    metadata = {
        "Run": "SRR11528761",
        "Link": "https://doi.org/10.4049/jimmunol.2000583",
        "Author": "Alsoiussi et al., 2020",
        "Species": "mouse_C57BL/6",
        "BSource": "Lymph",
        "BType": "Plasmablast",
        "Disease": "SARS-COV-2",
        "Isotype": "All",
        "Chain": "Paired",
    }
    fields = [
        "sequence_id_heavy",
        "sequence_id_light",
        "productive_heavy",
        "productive_light",
        "v_call_heavy",
        "d_call_heavy",
        "j_call_heavy",
        "v_call_light",
        "j_call_light",
        "sequence_alignment_aa_heavy",
        "sequence_alignment_aa_light",
        "cdr1_aa_heavy",
        "cdr2_aa_heavy",
        "cdr3_aa_heavy",
        "cdr1_aa_light",
        "cdr2_aa_light",
        "cdr3_aa_light",
        "locus_light",
    ]
    with gzip.open(path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([json.dumps(metadata)])
        writer.writerow(fields)
        writer.writerow(
            [
                "heavy-1",
                "light-1",
                "T",
                "T",
                "IGHV9-3*01",
                "IGHD1-1*01",
                "IGHJ3*01",
                "IGKV1-117*01",
                "IGKJ1*01",
                "QIQLVQSGPELKKPGETVKISCKAS",
                "DVLMTQTPLSLPVSLGDQASISCRS",
                "GYTFTTY",
                "WINTYSGV",
                "APDYDEFAY",
                "RSSQSIVH",
                "KVS",
                "FQGSHLPWT",
                "K",
            ]
        )


class OASToolsTest(unittest.TestCase):
    def test_iter_records_reads_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            write_sample(path)
            rows = list(iter_records(path))
            self.assertEqual(rows[0]["antibody_id"], "sample::0")

    def test_iter_records_reads_raw_oas_csv_gz_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "raw_oas.csv.gz"
            write_raw_oas_gz(path)
            rows = list(iter_records(path))
            self.assertEqual(rows[0]["sequence_id_heavy"], "heavy-1")
            self.assertEqual(rows[0]["oas_metadata_Species"], "mouse_C57BL/6")

    def test_inspect_oas_writes_profile_and_key_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            out = Path(tmp) / "profile"
            write_sample(path)
            profile = inspect_oas(path, out)
            self.assertEqual(profile["rows_profiled"], 1)
            self.assertEqual(profile["completeness"]["has_heavy_and_light_sequence"], 1)
            self.assertTrue((out / "oas_profile.json").exists())
            key_candidates = (out / "oas_key_candidates.csv").read_text(encoding="utf-8")
            self.assertIn("antibody_id", key_candidates)
            self.assertIn("sequence_dedup_key", key_candidates)

    def test_export_oas_docs_writes_bilingual_text_and_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "oas.csv"
            out = Path(tmp) / "docs"
            write_sample(path)
            manifest = export_oas_docs(path, out, max_records=1)
            self.assertEqual(manifest["exported_records"], 1)
            text_row = json.loads((out / "oas_text_corpus.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertIn("text_en", text_row)
            self.assertIn("text_zh", text_row)
            self.assertEqual(text_row["labels"]["species"], "human")
            with (out / "oas_text_preview.csv").open("r", encoding="utf-8", newline="") as handle:
                preview_row = next(csv.DictReader(handle))
            self.assertIn("OAS paired antibody record", preview_row["text_en"])
            self.assertIn("OAS 配对抗体记录", preview_row["text_zh"])
            labels = (out / "oas_classification_labels.csv").read_text(encoding="utf-8")
            self.assertIn("heavy_v_family", labels)

    def test_export_oas_docs_reads_raw_oas_csv_gz(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "raw_oas.csv.gz"
            out = Path(tmp) / "docs"
            write_raw_oas_gz(path)
            manifest = export_oas_docs(path, out, max_records=1)
            self.assertEqual(manifest["exported_records"], 1)
            with (out / "oas_text_preview.csv").open("r", encoding="utf-8", newline="") as handle:
                preview_row = next(csv.DictReader(handle))
            self.assertEqual(preview_row["sample_id"], "heavy-1::light-1")
            self.assertIn("mouse_C57BL/6", preview_row["text_en"])
            self.assertIn("SARS-COV-2", preview_row["text_zh"])
            self.assertEqual(preview_row["cdr3_heavy"], "APDYDEFAY")


if __name__ == "__main__":
    unittest.main()

import unittest

from bio_spider.uniprot import parse_uniprot_entry


class UniProtParserTest(unittest.TestCase):
    def test_extracts_comments_features_and_structure_references(self):
        entry = {
            "entryType": "UniProtKB reviewed (Swiss-Prot)",
            "primaryAccession": "P11836",
            "uniProtkbId": "CD20_HUMAN",
            "organism": {"scientificName": "Homo sapiens"},
            "proteinDescription": {
                "recommendedName": {"fullName": {"value": "B-lymphocyte antigen CD20"}}
            },
            "genes": [{"geneName": {"value": "MS4A1"}, "synonyms": [{"value": "CD20"}]}],
            "comments": [
                {
                    "commentType": "FUNCTION",
                    "texts": [{"value": "B-lymphocyte-specific membrane protein."}],
                },
                {
                    "commentType": "PHARMACEUTICAL",
                    "texts": [{"value": "Monoclonal antibodies against CD20 are used to treat NHL."}],
                },
                {
                    "commentType": "SUBCELLULAR LOCATION",
                    "subcellularLocations": [
                        {
                            "location": {"value": "Cell membrane"},
                            "topology": {"value": "Multi-pass membrane protein"},
                        }
                    ],
                },
            ],
            "features": [
                {
                    "type": "Transmembrane",
                    "location": {"start": {"value": 57}, "end": {"value": 78}},
                    "description": "Helical",
                },
                {
                    "type": "Region",
                    "location": {"start": {"value": 168}, "end": {"value": 175}},
                    "description": "Epitope recognized by rituximab",
                },
            ],
            "uniProtKBCrossReferences": [
                {
                    "database": "PDB",
                    "id": "8VGN",
                    "properties": [
                        {"key": "Method", "value": "EM"},
                        {"key": "Resolution", "value": "2.50 A"},
                    ],
                },
                {"database": "AlphaFoldDB", "id": "P11836", "properties": []},
            ],
        }

        parsed = parse_uniprot_entry(entry, query="gene:MS4A1")
        self.assertEqual(parsed["accession"], "P11836")
        self.assertEqual(parsed["gene"], "MS4A1")
        self.assertIn("B-lymphocyte-specific", parsed["function"])
        self.assertIn("Monoclonal antibodies", parsed["pharmaceutical"])
        self.assertEqual(parsed["pdb_ids"], ["8VGN"])
        self.assertEqual(parsed["alphafold_ids"], ["P11836"])
        self.assertIn("Transmembrane 57-78 Helical", parsed["structure_summary"])


if __name__ == "__main__":
    unittest.main()

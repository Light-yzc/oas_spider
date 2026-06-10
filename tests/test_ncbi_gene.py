import unittest

from bio_spider.ncbi_gene import parse_ncbi_gene_entry, select_ncbi_gene_entry


class NCBIGeneHelpersTest(unittest.TestCase):
    def test_select_ncbi_gene_entry_prefers_informative_exact_match(self):
        sparse = {
            "uid": "100462697",
            "name": "Igkv14-111",
            "description": "immunoglobulin kappa variable 14-111",
            "chromosome": "6",
        }
        informative = {
            "uid": "545847",
            "name": "Igkv14-111",
            "description": "immunoglobulin kappa variable 14-111",
            "chromosome": "6",
            "summary": "Predicted to be involved in immune response.",
            "genomicinfo": [{"chraccver": "NC_000072.7"}],
        }
        selected = select_ncbi_gene_entry([sparse, informative], "IGKV14-111")
        self.assertEqual(selected["uid"], "545847")

    def test_parse_ncbi_gene_entry_adds_browser_url(self):
        parsed = parse_ncbi_gene_entry(
            {
                "uid": "780932",
                "name": "Ighv1-55",
                "description": "immunoglobulin heavy variable 1-55",
                "organism": {"scientificname": "Mus musculus", "taxid": 10090},
            }
        )
        self.assertEqual(parsed["gene_id"], "780932")
        self.assertEqual(parsed["url"], "https://www.ncbi.nlm.nih.gov/gene/780932")
        self.assertEqual(parsed["organism"], "Mus musculus")


if __name__ == "__main__":
    unittest.main()

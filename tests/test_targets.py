import unittest

from bio_spider.targets import TargetResolver


class TargetResolverTest(unittest.TestCase):
    def test_resolves_common_antibody_targets_from_wiki_text(self):
        resolver = TargetResolver()
        cases = {
            "rituximab": (
                "Rituximab is a chimeric monoclonal antibody targeted against CD20.",
                "MS4A1",
                "CD20",
            ),
            "trastuzumab": (
                "Trastuzumab is a monoclonal antibody targeting HER2.",
                "ERBB2",
                "HER2",
            ),
            "adalimumab": (
                "Adalimumab works by binding to and inhibiting Tumor necrosis factor (TNF).",
                "TNF",
                "TNF",
            ),
            "pembrolizumab": (
                "Pembrolizumab binds to PD-1 and blocks checkpoint signaling.",
                "PDCD1",
                "PD-1",
            ),
        }
        for drug_name, (text, expected_symbol, expected_alias) in cases.items():
            with self.subTest(drug_name=drug_name):
                target = resolver.resolve(drug_name, mechanism_text=text)
                self.assertIsNotNone(target)
                self.assertEqual(target.symbol, expected_symbol)
                self.assertEqual(target.alias, expected_alias)


if __name__ == "__main__":
    unittest.main()

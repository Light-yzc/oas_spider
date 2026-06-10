import unittest

from bio_spider.relevance import RelevanceFilter, parse_response_json
from bio_spider.scope import RelevanceFilterConfig


class RelevanceFilterTest(unittest.TestCase):
    def setUp(self):
        self.filter = RelevanceFilter(
            RelevanceFilterConfig(
                enabled=True,
                required_any=["antibody", "monoclonal antibody", "drug"],
                boost_any=["medical uses", "mechanism of action", "target", "CD20", "lymphoma"],
                exclude_title_exact=["Mouse", "Human"],
                min_score=3,
                always_keep_depth0=True,
            )
        )

    def test_keeps_relevant_antibody_page(self):
        decision = self.filter.evaluate(
            title="Rituximab - Wikipedia",
            text="Rituximab is a monoclonal antibody targeted against CD20 and used in lymphoma.",
            depth=1,
        )
        self.assertTrue(decision.relevant)
        self.assertGreaterEqual(decision.score, 3)
        self.assertIn("monoclonal antibody", decision.matched_required)

    def test_filters_broad_title_exact_page(self):
        decision = self.filter.evaluate(
            title="Mouse - Wikipedia",
            text="A mouse is a small mammal used in biology.",
            depth=1,
        )
        self.assertFalse(decision.relevant)
        self.assertIn("Mouse", decision.matched_exclude)

    def test_filters_missing_required_terms(self):
        decision = self.filter.evaluate(
            title="Random biology page",
            text="This page is about animals and history.",
            depth=1,
        )
        self.assertFalse(decision.relevant)
        self.assertEqual(decision.reason, "missing required semantic keyword")

    def test_seed_page_can_be_kept_for_audit(self):
        decision = self.filter.evaluate(
            title="Seed",
            text="Sparse seed text.",
            depth=0,
        )
        self.assertTrue(decision.relevant)
        self.assertEqual(decision.reason, "kept seed page after semantic scoring")

    def test_llm_fallback_without_api_key_uses_keywords(self):
        relevance_filter = RelevanceFilter(
            RelevanceFilterConfig(
                enabled=True,
                required_any=["antibody"],
                boost_any=["CD20"],
                min_score=2,
                llm_mode="fallback",
                llm_api_key_env="BIO_SPIDER_TEST_MISSING_KEY",
            )
        )
        decision = relevance_filter.evaluate(
            title="Rituximab",
            text="Rituximab is an antibody that targets CD20.",
            depth=1,
        )
        self.assertEqual(decision.method, "keywords")
        self.assertTrue(decision.relevant)

    def test_parse_response_json_from_output_text(self):
        payload = {
            "output_text": '{"relevant": true, "confidence": 0.91, "reason": "directly about antibodies"}'
        }
        parsed = parse_response_json(payload)
        self.assertEqual(parsed["confidence"], 0.91)
        self.assertTrue(parsed["relevant"])


if __name__ == "__main__":
    unittest.main()

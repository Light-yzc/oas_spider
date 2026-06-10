import unittest
from pathlib import Path

from bio_spider.scope import parse_scope


class ScopeTest(unittest.TestCase):
    def test_parse_scope_with_wiki_and_seed_url_sources(self):
        scope = parse_scope(
            {
                "name": "test_scope",
                "languages": ["en", "zh"],
                "manual_entities": ["Rituximab"],
                "entity_files": ["drugs.txt"],
                "wiki": {
                    "searches": [{"query": "therapeutic antibody", "max_results": 3}],
                    "categories": [{"title": "Category:Monoclonal antibodies", "max_pages": 2}],
                },
                "seed_urls": [
                    {
                        "url": "https://example.org/a",
                        "allowed_domains": ["example.org"],
                        "max_depth": 2,
                    }
                ],
                "relevance_filter": {
                    "enabled": True,
                    "required_any": ["antibody"],
                    "boost_any": ["CD20"],
                    "exclude_title_exact": ["Human"],
                    "min_score": 3,
                    "llm_mode": "never",
                },
                "similarity": {"threshold": 0.7, "min_tokens": 5},
                "max_entities": 10,
            },
            base_dir=Path("/tmp/scope"),
        )

        self.assertEqual(scope.name, "test_scope")
        self.assertEqual(scope.languages, ["en", "zh"])
        self.assertEqual(scope.manual_entities, ["Rituximab"])
        self.assertEqual(scope.entity_files, [Path("/tmp/scope/drugs.txt")])
        self.assertEqual(scope.wiki_searches[0].query, "therapeutic antibody")
        self.assertEqual(scope.wiki_searches[0].max_results, 3)
        self.assertEqual(scope.wiki_categories[0].max_pages, 2)
        self.assertEqual(scope.seed_urls[0].max_depth, 2)
        self.assertTrue(scope.relevance_filter.enabled)
        self.assertEqual(scope.relevance_filter.required_any, ["antibody"])
        self.assertEqual(scope.relevance_filter.boost_any, ["CD20"])
        self.assertEqual(scope.relevance_filter.exclude_title_exact, ["Human"])
        self.assertEqual(scope.relevance_filter.min_score, 3)
        self.assertEqual(scope.similarity.threshold, 0.7)
        self.assertEqual(scope.max_entities, 10)


if __name__ == "__main__":
    unittest.main()

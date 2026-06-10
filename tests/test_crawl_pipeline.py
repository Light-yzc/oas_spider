import json
import tempfile
import unittest
from pathlib import Path

from bio_spider.crawl_pipeline import run_crawl_pipeline
from bio_spider.discovery import EntitySeed
from bio_spider.scope import RelevanceFilterConfig, ScopeConfig, SimilarityConfig
from bio_spider.targets import TargetResolver
from bio_spider.uniprot import UniProtLookupResult
from bio_spider.web_crawler import WebDocument
from bio_spider.wiki import WikiResult, WikiSection


class FakeDiscovery:
    def search(self, source):
        return []

    def category_members(self, source):
        return []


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
            text="Rituximab is used in lymphoma treatment.",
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
            text="Rituximab targets CD20 on B cells in lymphoma treatment.",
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
                "function": "CD20 regulates B cell activation.",
                "pharmaceutical": "Anti-CD20 antibodies are used to treat lymphoma.",
                "subunit": "",
                "subcellular_location": "Cell membrane.",
                "structure_summary": "PDB: 8VGN",
                "pdb_ids": ["8VGN"],
                "alphafold_ids": ["P11836"],
            },
        )


class FakeUrlCrawler:
    def crawl_many(self, sources):
        return [
            WebDocument(
                url="https://example.org/rituximab",
                title="Rituximab page",
                text="Rituximab targets CD20 on B cells and is used in lymphoma treatment.",
                source="seed_url:https://example.org/rituximab",
                depth=0,
                entity="Rituximab",
            )
        ]


class CrawlPipelineTest(unittest.TestCase):
    def test_crawl_pipeline_writes_project_outputs(self):
        scope = ScopeConfig(
            name="test",
            languages=["en"],
            manual_entities=["Rituximab"],
            entity_files=[],
            wiki_categories=[],
            wiki_searches=[],
            seed_urls=[],
            similarity=SimilarityConfig(threshold=0.2, max_pairs=20, min_tokens=3),
            relevance_filter=RelevanceFilterConfig(enabled=False),
            max_entities=10,
        )
        with tempfile.TemporaryDirectory() as tmp:
            summary = run_crawl_pipeline(
                scope=scope,
                output_dir=Path(tmp),
                wiki_discovery=FakeDiscovery(),
                wiki_client=FakeWikiClient(),
                target_resolver=TargetResolver(),
                uniprot_client=FakeUniProtClient(),
                url_crawler=FakeUrlCrawler(),
            )
            self.assertEqual(summary.entities, 1)
            self.assertGreaterEqual(summary.text_documents, 4)
            for filename in [
                "discovered_entities.csv",
                "web_documents.jsonl",
                "documents.jsonl",
                "similarity_pairs.csv",
                "results.csv",
                "results.jsonl",
                "missing_targets.csv",
                "crawl_manifest.json",
            ]:
                self.assertTrue((Path(tmp) / filename).exists(), filename)
            manifest = json.loads((Path(tmp) / "crawl_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["counts"]["entities"], 1)


if __name__ == "__main__":
    unittest.main()

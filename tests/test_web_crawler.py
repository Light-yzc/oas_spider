import re
import unittest

from bio_spider.relevance import RelevanceFilter
from bio_spider.scope import RelevanceFilterConfig, SeedUrlSource
from bio_spider.web_crawler import UrlCrawler
from bio_spider.web_crawler import is_allowed_url


class FakeHttpClient:
    def __init__(self, pages):
        self.pages = pages

    def get_text(self, url):
        return self.pages[url]


class WebCrawlerTest(unittest.TestCase):
    def test_is_allowed_url_checks_domain_and_patterns(self):
        self.assertTrue(
            is_allowed_url(
                "https://en.wikipedia.org/wiki/Rituximab",
                ["wikipedia.org"],
                [],
                [],
            )
        )
        self.assertFalse(
            is_allowed_url(
                "https://evil.example/wiki/Rituximab",
                ["wikipedia.org"],
                [],
                [],
            )
        )
        self.assertFalse(
            is_allowed_url(
                "https://en.wikipedia.org/wiki/Category:Drugs",
                ["en.wikipedia.org"],
                [],
                [re.compile(":")],
            )
        )

    def test_crawler_does_not_expand_irrelevant_pages(self):
        pages = {
            "https://example.org/root": """
                <html><head><title>Rituximab</title></head>
                <body>
                  <p>Rituximab is a monoclonal antibody targeted against CD20.</p>
                  <a href="/mouse">Mouse</a>
                </body></html>
            """,
            "https://example.org/mouse": """
                <html><head><title>Mouse</title></head>
                <body>
                  <p>A mouse is a small mammal.</p>
                  <a href="/deep">Deep page</a>
                </body></html>
            """,
            "https://example.org/deep": """
                <html><head><title>Deep</title></head><body>Should not be fetched.</body></html>
            """,
        }
        crawler = UrlCrawler(
            FakeHttpClient(pages),
            relevance_filter=RelevanceFilter(
                RelevanceFilterConfig(
                    enabled=True,
                    required_any=["antibody"],
                    boost_any=["CD20"],
                    exclude_title_exact=["Mouse"],
                    min_score=2,
                )
            ),
        )
        docs = crawler.crawl(
            SeedUrlSource(
                url="https://example.org/root",
                allowed_domains=["example.org"],
                include_patterns=["/"],
                max_depth=2,
                max_pages=10,
            )
        )
        self.assertEqual([doc.url for doc in docs], ["https://example.org/root", "https://example.org/mouse"])
        self.assertTrue(docs[0].relevant)
        self.assertFalse(docs[1].relevant)


if __name__ == "__main__":
    unittest.main()

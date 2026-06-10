import unittest

from bio_spider.similarity import TextDocument, find_similar_pairs, tokenize


class SimilarityTest(unittest.TestCase):
    def test_tokenize_keeps_biomedical_tokens_and_chinese_chars(self):
        self.assertEqual(tokenize("Anti-CD20 抗体 targets PD-1."), ["anti-cd20", "抗", "体", "targets", "pd-1"])

    def test_find_similar_pairs(self):
        docs = [
            TextDocument(
                doc_id="a",
                source="wiki",
                kind="mechanism",
                entity="Rituximab",
                text="Rituximab targets CD20 on B cells and depletes B cells in lymphoma treatment.",
            ),
            TextDocument(
                doc_id="b",
                source="web",
                kind="page",
                entity="Rituximab",
                text="The antibody rituximab targets CD20 on B cells and is used in lymphoma treatment.",
            ),
            TextDocument(
                doc_id="c",
                source="wiki",
                kind="mechanism",
                entity="Trastuzumab",
                text="Trastuzumab targets HER2 signaling in breast cancer cells.",
            ),
        ]
        pairs = find_similar_pairs(docs, threshold=0.25, min_tokens=3)
        pair_ids = {(pair.doc_id_a, pair.doc_id_b) for pair in pairs}
        self.assertIn(("a", "b"), pair_ids)


if __name__ == "__main__":
    unittest.main()

import os
import shutil
import tempfile
import unittest

import numpy as np

from semsearch import search
from semsearch.embedder import DIMENSIONS
from semsearch.rules import CODE, DOCS
from semsearch.store import AUDIO, IMAGE, TEXT, Segment, Store

from .fakes import vector_for


class Parsing(unittest.TestCase):
    def test_code_prefix_and_filters(self):
        query = search.parse_query("code: retry with backoff ext:py,rs")
        self.assertTrue(query.code)
        self.assertEqual(query.collection, CODE)
        self.assertEqual(query.text, "retry with backoff")
        self.assertEqual(query.extensions, {"py", "rs"})
        query = search.parse_query('kind:pdf "thirty-six months" warranty in:finance')
        self.assertFalse(query.code)
        self.assertEqual(query.kinds, {"pdf"})
        self.assertEqual(query.phrases, ["thirty-six months"])
        self.assertEqual(query.folder, "finance")
        self.assertEqual(query.text, "thirty-six months warranty")

    def test_kinds_from_the_dropdown(self):
        self.assertEqual(search.parse_query("cats", ["image", "video", "bogus"]).kinds, {"image", "video"})
        self.assertTrue(search.parse_query("parser", ["code"]).code)
        self.assertIsNone(search.parse_query("cats").kinds)

    def test_typing_marks_the_last_word_as_a_prefix(self):
        self.assertTrue(search.parse_query("budg").prefix_last)
        self.assertFalse(search.parse_query("budget ").prefix_last)

    def test_terms_and_lookups(self):
        self.assertEqual(search.terms("Where is the Tokyo itinerary?"), ["tokyo", "itinerary"])
        self.assertTrue(search.is_lookup("INV-2026-0187"))
        self.assertTrue(search.is_lookup("4815162342"))
        self.assertFalse(search.is_lookup("laptop warranty"))
        self.assertEqual(search.identifier("retry_with_backoff"), "retry_with_backoff")
        self.assertEqual(search.identifier("Indexer.finishLongFiles"), "Indexer.finishLongFiles")
        self.assertIsNone(search.identifier("retry"))
        self.assertIsNone(search.identifier("retry with backoff"))


class Scoring(unittest.TestCase):
    def test_each_modality_is_centred_on_its_own_average(self):
        rng = np.random.default_rng(0)
        text = rng.normal(0.80, 0.02, 400).astype(np.float32)
        image = rng.normal(0.70, 0.02, 400).astype(np.float32)
        image[7] = 0.80                      # stands out among images, ordinary among text scores
        scores = np.concatenate([text, image])
        modality = np.array([TEXT] * 400 + [IMAGE] * 400, dtype=np.uint8)
        z = search.meaning_scores(scores, modality, np.ones(800, dtype=bool))
        self.assertEqual(int(np.argmax(z)), 407)
        self.assertGreater(z[407], 4)
        self.assertLess(abs(float(z[:400].mean())), 0.2)

    def test_long_files_do_not_set_the_scale(self):
        rng = np.random.default_rng(1)
        scores = np.concatenate([rng.normal(0.8, 0.02, 100), rng.normal(0.5, 0.02, 5000)]).astype(np.float32)
        scale = np.array([True] * 100 + [False] * 5000)
        z = search.meaning_scores(scores, np.full(5100, TEXT, dtype=np.uint8), scale)
        self.assertLess(abs(float(z[:100].mean())), 0.2)

    def test_excerpt_and_focus(self):
        text = "alpha " * 200 + "the needle is here " + "omega " * 200
        piece = search.excerpt(text, ["needle"])
        self.assertIn("needle", piece)
        self.assertLessEqual(len(piece), search.SNIPPET_CHARS + 2)
        code = "import os\n\nvalue = retry_once()\n\ndef retry_once():\n    return 1\n"
        self.assertEqual(search.focus_line(code, 10, "retry_once", []), 14)
        self.assertEqual(search.focus_line("def retry_once_more():\n    pass\nretry_once()", 1, "retry_once", []), 3)
        self.assertTrue(search.defines(code, "retry_once"))
        self.assertFalse(search.defines("value = retry_once()", "retry_once"))
        self.assertEqual(search.focus_line(code, 10, None, ["import"]), 10)


class Hybrid(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="semsearch-search-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.store = Store(os.path.join(self.folder, "index.sqlite"))
        self.addCleanup(self.store.close)
        self.searcher = search.Searcher(self.store)
        self.ids = {}
        rng = np.random.default_rng(3)
        # Background: enough unrelated files for the scale to mean something.
        for n in range(60):
            noise = rng.normal(0, 1, DIMENSIONS).astype(np.float32)
            self.add(f"/docs/filler/note-{n}.txt", "document", [Segment("passage", TEXT, f"filler text number {n}",
                                                                        vector=noise / np.linalg.norm(noise))])
        self.add("/docs/bread.txt", "document", [Segment("passage", TEXT, "Sourdough bread with strong flour",
                                                         vector=vector_for("bread"))])
        self.add("/docs/trip.pdf", "pdf", [
            Segment("page", TEXT, "Packing list and visa notes", 1, vector=vector_for("zzz packing")),
            Segment("page", TEXT, "Flight to Tokyo Haneda, order code TRX50", 2, vector=vector_for("tokyo")),
        ])
        self.add("/docs/IMG_1.jpg", "image", [Segment("image", IMAGE, vector=vector_for("circle"))])
        self.add("/docs/rec.wav", "audio", [Segment("audio", AUDIO, loc=25.0, loc_end=55.0, vector=vector_for("invoice"))])
        self.add("/code/retry.py", "code", [Segment("lines", TEXT, "import time\n\ndef retry_with_backoff(op):\n    pass",
                                                    10, 13, vector=vector_for("retry"))], collection=CODE)

    def add(self, path, kind, segments, collection=DOCS):
        root = "/docs" if collection == DOCS else "/code"
        file_id = self.store.add_file(collection, path, root, kind, 100, 1, None)
        self.store.save_segments(file_id, segments, {})
        self.ids[path] = file_id

    def run_query(self, text, vector_text=None, **options):
        query = search.parse_query(text, options.pop("kinds", None))
        query.prefix_last = False
        vector = vector_for(vector_text) if vector_text else None
        return self.searcher.search(query, vector, **options)["hits"]

    def test_meaning_finds_the_right_file_and_place(self):
        hits = self.run_query("japan journey", "tokyo")
        self.assertEqual(hits[0]["path"], "/docs/trip.pdf")
        self.assertEqual((hits[0]["segment"], hits[0]["loc"]), ("page", 2))
        self.assertTrue(hits[0]["semantic"])
        self.assertEqual(hits[0]["keyword"], 0)

    def test_pictures_and_sound_are_found_by_meaning(self):
        self.assertEqual(self.run_query("round shape", "circle")[0]["path"], "/docs/IMG_1.jpg")
        hit = self.run_query("spoken bill", "invoice")[0]
        self.assertEqual((hit["path"], hit["loc"], hit["loc_end"]), ("/docs/rec.wav", 25.0, 55.0))

    def test_words_alone_still_find_exact_text(self):
        hits = self.run_query("TRX50")
        self.assertEqual([hit["path"] for hit in hits], ["/docs/trip.pdf"])
        self.assertEqual(hits[0]["loc"], 2)
        self.assertFalse(hits[0]["semantic"])
        self.assertIn("TRX50", hits[0]["snippet"])

    def test_an_exact_code_beats_an_unrelated_meaning_match(self):
        hits = self.run_query("TRX50", "bread")
        self.assertEqual(hits[0]["path"], "/docs/trip.pdf")

    def test_words_that_are_nowhere_find_nothing(self):
        self.assertEqual(self.run_query("xyzzy plugh"), [])

    def test_file_names_are_searchable(self):
        self.assertEqual(self.run_query("IMG_1")[0]["path"], "/docs/IMG_1.jpg")

    def test_filters(self):
        self.assertEqual(self.run_query("tokyo", "tokyo", kinds=["image"]), [])
        self.assertEqual(self.run_query("tokyo ext:pdf", "tokyo")[0]["path"], "/docs/trip.pdf")
        self.assertEqual(self.run_query("tokyo ext:txt", "tokyo"), [])
        self.assertEqual(self.run_query('tokyo "order code"', "tokyo")[0]["path"], "/docs/trip.pdf")
        self.assertEqual(self.run_query('tokyo "order number"', "tokyo"), [])

    def test_code_is_a_separate_collection(self):
        self.assertEqual(self.run_query("retry", "retry"), [])
        hit = self.run_query("code: retry_with_backoff", "retry")[0]
        self.assertEqual((hit["path"], hit["line"]), ("/code/retry.py", 12))

    def test_vectors_follow_the_index(self):
        self.assertEqual(self.run_query("loaf", "bread")[0]["path"], "/docs/bread.txt")
        self.store.remove_files([self.ids["/docs/bread.txt"]])
        self.assertNotIn("/docs/bread.txt", [hit["path"] for hit in self.run_query("loaf", "bread")])
        self.add("/docs/new-bread.txt", "document", [Segment("passage", TEXT, "rye loaf", vector=vector_for("bread"))])
        self.assertEqual(self.run_query("loaf", "bread")[0]["path"], "/docs/new-bread.txt")
        self.searcher.release()
        self.assertEqual(self.searcher.loaded_vectors(), 0)
        self.assertEqual(self.run_query("loaf", "bread")[0]["path"], "/docs/new-bread.txt")


if __name__ == "__main__":
    unittest.main()

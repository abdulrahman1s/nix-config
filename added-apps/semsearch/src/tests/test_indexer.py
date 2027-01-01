import os
import shutil
import tempfile
import types
import unittest

from semsearch import search
from semsearch.embedder import EmbedderError
from semsearch.indexer import Indexer, fingerprint
from semsearch.store import Store

from .fakes import FakeServer, vector_for


class Incremental(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="semsearch-indexer-")
        self.addCleanup(self.cleanup)
        self.docs = os.path.join(self.folder, "docs")
        self.code = os.path.join(self.folder, "code")
        os.makedirs(self.docs)
        os.makedirs(self.code)
        self.config = types.SimpleNamespace(roots=[self.docs], code_roots=[self.code], git="git", index_workers=2,
                                            model_id="fake-model")
        self.store = Store(os.path.join(self.folder, "index.sqlite"))
        self.server = FakeServer()
        self.indexer = Indexer(self.config, self.store, self.server)
        self.searcher = search.Searcher(self.store)

    def cleanup(self):
        self.store.close()
        for folder, _, names in os.walk(self.folder):
            for name in names:
                os.chmod(os.path.join(folder, name), 0o644)
        shutil.rmtree(self.folder)

    def put(self, relative, text, root=None):
        path = os.path.join(root or self.docs, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as out:
            out.write(text)
        return path

    def run_pass(self, **options):
        self.indexer.run(**options)
        return self.indexer.state["last_scan"]

    def paths(self, text, topic):
        query = search.parse_query(text)
        return [hit["path"] for hit in self.searcher.search(query, vector_for(topic))["hits"]]

    def statuses(self):
        with self.store.read() as db:
            return dict(db.execute("SELECT path, status FROM files"))

    def test_add_change_delete(self):
        bread = self.put("note.txt", "bread: flour, water and salt")
        trip = self.put("plans.md", "tokyo flight plans")
        scan = self.run_pass()
        self.assertEqual((scan["added"], scan["changed"], scan["removed"]), (2, 0, 0))
        self.assertEqual(self.paths("bread", "bread"), [bread])
        self.assertEqual(self.server.started, 1)
        self.assertFalse(self.server.running())          # the model is released when the pass ends

        scan = self.run_pass()                            # nothing changed: nothing is embedded again
        self.assertEqual((scan["added"], scan["changed"], scan["removed"]), (0, 0, 0))
        self.assertEqual(self.server.started, 1)

        self.put("note.txt", "now an invoice for three chairs, much longer than before")
        os.remove(trip)
        scan = self.run_pass()
        self.assertEqual((scan["added"], scan["changed"], scan["removed"]), (0, 1, 1))
        self.assertEqual(self.paths("bread", "bread"), [])
        self.assertEqual(self.paths("chairs", "invoice"), [bread])
        self.assertEqual(self.paths("tokyo", "tokyo"), [])

    def test_a_moved_file_keeps_its_vectors(self):
        old = self.put("a/bread.txt", "bread: flour, water and salt")
        self.run_pass()
        embedded = len(self.server.inputs)
        new = os.path.join(self.docs, "b", "loaf-notes.txt")
        os.makedirs(os.path.dirname(new))
        os.rename(old, new)
        scan = self.run_pass()
        self.assertEqual((scan["moved"], scan["added"], scan["removed"]), (1, 0, 0))
        self.assertEqual(len(self.server.inputs), embedded)
        self.assertEqual(self.paths("bread", "bread"), [new])
        self.assertEqual(self.paths("loaf", "zzz"), [new])    # found by its new name too

    def test_an_unavailable_folder_keeps_its_index(self):
        bread = self.put("bread.txt", "bread: flour, water and salt")
        self.run_pass()
        away = self.docs + ".away"
        os.rename(self.docs, away)
        scan = self.run_pass()
        self.assertEqual((scan["removed"], scan["unavailable"]), (0, [self.docs]))
        hit = self.searcher.search(search.parse_query("bread"), vector_for("bread"))["hits"][0]
        self.assertEqual((hit["path"], hit["available"]), (bread, False))
        os.makedirs(self.docs)                            # a mount point left empty
        self.assertEqual(self.run_pass()["removed"], 0)
        os.rmdir(self.docs)
        os.rename(away, self.docs)
        scan = self.run_pass()
        self.assertEqual((scan["removed"], scan["unavailable"]), (0, []))

    def test_a_file_that_cannot_be_read_is_reported_and_retried(self):
        self.put("good.txt", "tokyo flight plans")
        locked = self.put("locked.txt", "bread recipe")
        os.chmod(locked, 0)
        self.run_pass()
        self.assertEqual(self.statuses()[locked], "failed" if os.getuid() else "indexed")
        if os.getuid():
            self.assertEqual(self.store.failures()[0]["error"], "permission denied")
            self.assertEqual(self.indexer.state["failed"], 1)
            os.chmod(locked, 0o644)
            self.run_pass()
            self.assertEqual(self.statuses()[locked], "indexed")
        self.assertEqual(len(self.paths("tokyo", "tokyo")), 1)

    def test_secrets_inside_text_are_skipped(self):
        key = self.put("notes.txt", "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n")
        self.run_pass()
        self.assertEqual(self.statuses()[key], "indexed")
        self.assertEqual(self.store.counts()["vectors"], 0)
        self.assertEqual(self.server.inputs, [])

    def test_a_model_that_will_not_start_is_an_error_not_a_silent_skip(self):
        waiting = self.put("bread.txt", "bread: flour, water and salt")
        self.server.fail = EmbedderError("llama-server exited with status 1")
        self.run_pass()
        self.assertIn("Embedding model unavailable", self.indexer.state["error"])
        self.assertEqual(self.statuses()[waiting], "pending")
        self.server.fail = None
        self.run_pass()
        self.assertIsNone(self.indexer.state["error"])
        self.assertEqual(self.statuses()[waiting], "indexed")

    def test_changed_settings_embed_everything_again(self):
        self.put("bread.txt", "bread: flour, water and salt")
        self.run_pass()
        embedded = len(self.server.inputs)
        self.config.model_id = "another-model"
        self.assertNotEqual(self.store.meta("fingerprint"), fingerprint("another-model"))
        self.server.fail = EmbedderError("not now")       # the old vectors are gone even before the new ones exist
        self.run_pass()
        self.assertEqual(self.store.counts()["vectors"], 0)
        self.assertEqual(self.paths("flour", "zzz"), [os.path.join(self.docs, "bread.txt")])   # words still work
        self.server.fail = None
        self.run_pass()
        self.assertEqual(len(self.server.inputs), embedded * 2)
        self.assertEqual(self.store.counts()["vectors"], embedded)

    def test_code_gets_line_numbers(self):
        source = "\n".join(f"def retry_{n}():\n    return {n}\n" for n in range(120))
        path = self.put("tool.py", source, root=self.code)
        self.run_pass()
        with self.store.read() as db:
            rows = db.execute("SELECT kind, loc, loc_end FROM segments WHERE kind != 'name' ORDER BY ord").fetchall()
        self.assertGreater(len(rows), 1)
        self.assertEqual(rows[0][:2], ("lines", 1.0))
        self.assertTrue(all(kind == "lines" and first <= last for kind, first, last in rows))
        hits = self.searcher.search(search.parse_query("code: retry_7"), vector_for("retry"))["hits"]
        self.assertEqual((hits[0]["path"], hits[0]["line"]), (path, source.split("\n").index("def retry_7():") + 1))


if __name__ == "__main__":
    unittest.main()

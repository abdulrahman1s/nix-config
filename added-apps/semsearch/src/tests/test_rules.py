import os
import shutil
import subprocess
import tempfile
import unittest

from semsearch import rules


class Classify(unittest.TestCase):
    def test_kinds(self):
        cases = {"a.pdf": rules.PDF, "a.DOCX": rules.DOCUMENT, "a.ods": rules.DOCUMENT, "a.odp": rules.DOCUMENT,
                 "song.mp3": rules.AUDIO, "clip.mkv": rules.VIDEO, "IMG.HEIC": rules.IMAGE, "notes.md": rules.DOCUMENT}
        for name, kind in cases.items():
            self.assertEqual(rules.classify(name, 10_000, rules.DOCS), kind, name)
        self.assertEqual(rules.classify("main.rs", 100, rules.CODE), rules.SOURCE)
        self.assertEqual(rules.classify("Makefile", 100, rules.CODE), rules.SOURCE)
        self.assertEqual(rules.classify("README.md", 100, rules.CODE), rules.SOURCE)

    def test_documents_roots_never_take_source(self):
        self.assertIsNone(rules.classify("main.rs", 100, rules.DOCS))
        self.assertIsNone(rules.classify("photo.jpg", 100_000, rules.CODE))

    def test_left_out(self):
        for name in (".hidden.txt", ".env", ".env.production", "id_ed25519", "server.pem", "vault.kdbx",
                     "passwords.txt", "My Passwords 2024.docx", "api-keys.md", "client_secret_123.json",
                     "recovery-codes.txt", "package-lock.json", "bundle.min.js", "app.js.map", "Cargo.lock"):
            self.assertIsNone(rules.classify(name, 5000, rules.DOCS), name)
            self.assertIsNone(rules.classify(name, 5000, rules.CODE), name)
        self.assertIsNone(rules.classify("empty.txt", 0, rules.DOCS))
        self.assertIsNone(rules.classify("icon.png", 500, rules.DOCS))
        self.assertIsNone(rules.classify("huge.py", rules.MAX_CODE_BYTES + 1, rules.CODE))

    def test_ordinary_names_are_not_secrets(self):
        for name in ("tokenizer.py", "keyboard.md", "seed.rs", "disaster recovery plan.pdf", "monkey.txt"):
            self.assertFalse(rules.looks_secret(name), name)

    def test_project_folders_keep_only_documents_and_recordings(self):
        self.assertIsNone(rules.classify("README.md", 100, rules.DOCS, in_project=True))
        self.assertIsNone(rules.classify("logo.png", 100_000, rules.DOCS, in_project=True))
        self.assertEqual(rules.classify("manual.pdf", 100, rules.DOCS, in_project=True), rules.PDF)
        self.assertEqual(rules.classify("spec.docx", 100, rules.DOCS, in_project=True), rules.DOCUMENT)
        self.assertEqual(rules.classify("demo.mp4", 100, rules.DOCS, in_project=True), rules.VIDEO)

    def test_content_checks(self):
        self.assertTrue(rules.has_private_key(b"x\n-----BEGIN OPENSSH PRIVATE KEY-----\n"))
        self.assertFalse(rules.has_private_key(b"-----BEGIN CERTIFICATE-----"))
        self.assertTrue(rules.looks_binary(b"ab\0cd"))
        self.assertTrue(rules.looks_minified("x=1;" * 5000))
        self.assertFalse(rules.looks_minified("x = 1\n" * 5000))


class Walk(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="semsearch-rules-")
        self.addCleanup(shutil.rmtree, self.root)

    def put(self, relative, text="hello world\n"):
        path = os.path.join(self.root, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as out:
            out.write(text)
        return path

    def found(self, collection):
        return sorted(os.path.relpath(item.path, self.root) for item in rules.walk(self.root, collection))

    def test_documents(self):
        self.put("a.txt")
        self.put("sub/b.md")
        self.put(".git-credentials")
        self.put(".cache/c.txt")
        self.put("node_modules/pkg/readme.md")
        self.put("cached/CACHEDIR.TAG")
        self.put("cached/d.txt")
        self.put("app/package.json", "{}")
        self.put("app/notes.md")
        self.put("app/docs/guide.pdf")
        self.put("vault/.git/config")
        self.put("vault/journal.md")
        self.put("secrets/plan.txt")
        os.symlink(os.path.join(self.root, "a.txt"), os.path.join(self.root, "link.txt"))
        os.symlink("/etc", os.path.join(self.root, "etc-link"))
        self.assertEqual(self.found(rules.DOCS), ["a.txt", "app/docs/guide.pdf", "sub/b.md", "vault/journal.md"])

    def test_a_root_is_never_a_project_itself(self):
        self.put("package.json", "{}")
        self.put("notes.md")
        self.assertEqual(self.found(rules.DOCS), ["notes.md"])

    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_code_honours_gitignore(self):
        self.put("repo/main.py")
        self.put("repo/.gitignore", "ignored/\n*.gen.py\n")
        self.put("repo/ignored/x.py")
        self.put("repo/schema.gen.py")
        self.put("repo/untracked.py")
        self.put("repo/node_modules/dep/index.js")
        self.put("loose/script.sh")
        subprocess.run(["git", "init", "-q", os.path.join(self.root, "repo")], check=True)
        subprocess.run(["git", "-C", os.path.join(self.root, "repo"), "add", "main.py", "node_modules"], check=True)
        self.assertEqual(self.found(rules.CODE), ["loose/script.sh", "repo/main.py", "repo/untracked.py"])


if __name__ == "__main__":
    unittest.main()

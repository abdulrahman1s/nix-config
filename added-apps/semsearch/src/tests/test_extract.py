import json
import os
import shutil
import tempfile
import unittest

from semsearch import extract, fixtures


class Passages(unittest.TestCase):
    def test_short_text_is_one_passage(self):
        self.assertEqual(extract.passages("One.\n\nTwo."), ["One.\n\nTwo."])
        self.assertEqual(extract.passages("  \n\n "), [])

    def test_long_text_is_cut_with_overlap(self):
        paragraphs = [f"Paragraph {n} " + "word " * 60 for n in range(30)]
        pieces = extract.passages("\n\n".join(paragraphs), limit=800, overlap=100)
        self.assertGreater(len(pieces), 5)
        self.assertTrue(all(len(piece) <= 800 for piece in pieces))
        for n in range(30):   # nothing is lost
            self.assertTrue(any(f"Paragraph {n} " in piece for piece in pieces), n)
        self.assertIn(pieces[0][-40:].split()[-1], pieces[1][:160])

    def test_one_enormous_paragraph(self):
        pieces = extract.passages("x" * 5000 + " " + "sentence. " * 400, limit=1000)
        self.assertTrue(all(len(piece) <= 1000 for piece in pieces))
        self.assertGreater(len(pieces), 5)


class Code(unittest.TestCase):
    def test_stretches_cover_every_line_once(self):
        source = "\n".join(f"def function_{n}():\n    return {n}\n" for n in range(200))
        stretches = extract.code_stretches(source, limit=400)
        self.assertGreater(len(stretches), 10)
        lines = source.split("\n")
        expected = 1
        for first, last, body in stretches:
            self.assertLessEqual(first, expected)   # only blank lines may fall between stretches
            self.assertEqual(body.split("\n"), lines[first - 1:last])
            self.assertLessEqual(len(body), 400)
            expected = last + 1
        self.assertGreaterEqual(expected, len([line for line in lines if line.strip()]))

    def test_breaks_at_definitions(self):
        source = "\n".join(f"def function_{n}():\n    value = {n}\n    return value\n" for n in range(40))
        for first, _, body in extract.code_stretches(source, limit=300):
            self.assertTrue(body.startswith("def function_"), body[:40])

    def test_long_line_is_cut_not_dropped(self):
        stretches = extract.code_stretches("a = 1\n" + "x" * 10000 + "\nb = 2\n", limit=500)
        self.assertEqual([first for first, _, _ in stretches], [1, 2, 3])
        self.assertEqual(len(stretches[1][2]), extract.LONGEST_LINE)


class Readers(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="semsearch-extract-")
        self.addCleanup(shutil.rmtree, self.folder)

    def path(self, name):
        return os.path.join(self.folder, name)

    def test_docx(self):
        fixtures.docx(self.path("a.docx"), ["First paragraph", "Second one"])
        document = extract.read_document(self.path("a.docx"))
        self.assertEqual(document.parts[0].text, "First paragraph\n\nSecond one")

    def test_pptx_slides(self):
        fixtures.pptx(self.path("a.pptx"), [["Title"], ["Second slide", "bullet"], ["Third"]])
        parts = extract.read_document(self.path("a.pptx")).parts
        self.assertEqual([(part.loc, part.label) for part in parts], [(1, "slide"), (2, "slide"), (3, "slide")])
        self.assertIn("bullet", parts[1].text)

    def test_xlsx_rows(self):
        fixtures.xlsx(self.path("a.xlsx"), [["Item", "Cost"], ["Travel", "4000"]])
        part = extract.read_document(self.path("a.xlsx")).parts[0]
        self.assertEqual((part.loc, part.label), (1, "sheet"))
        self.assertIn("Budget", part.text)
        self.assertIn("Travel | 4000", part.text)

    def test_opendocument(self):
        fixtures.odt(self.path("a.odt"), ["Lease summary", "Deposit is two months"])
        self.assertIn("Deposit is two months", extract.read_document(self.path("a.odt")).parts[0].text)
        fixtures.ods(self.path("a.ods"), [["Item", "Shelf"], ["Probe", "C1"]])
        sheet = extract.read_document(self.path("a.ods")).parts[0]
        self.assertEqual(sheet.label, "sheet")
        self.assertIn("Inventory", sheet.text)
        self.assertIn("Probe | C1", sheet.text)
        fixtures.odp(self.path("a.odp"), [["Night sky"], ["Jupiter moons"]])
        slides = extract.read_document(self.path("a.odp")).parts
        self.assertEqual([part.loc for part in slides], [1, 2])
        self.assertIn("Jupiter", slides[1].text)

    def test_epub(self):
        fixtures.epub(self.path("a.epub"), "The Title", ["Chapter one text", "Chapter two text"])
        document = extract.read_document(self.path("a.epub"))
        self.assertEqual(document.title, "The Title")
        self.assertIn("Chapter two text", document.parts[0].text)

    def test_html_drops_scripts_and_styles(self):
        with open(self.path("a.html"), "w") as out:
            out.write("<html><head><title>T</title><style>p{}</style></head><body><p>Seen &amp; kept</p>"
                      "<script>hidden()</script></body></html>")
        document = extract.read_document(self.path("a.html"))
        self.assertEqual(document.title, "T")
        self.assertIn("Seen & kept", document.parts[0].text)
        self.assertNotIn("hidden", document.parts[0].text)

    def test_rtf_and_csv(self):
        with open(self.path("a.rtf"), "w") as out:
            out.write(r"{\rtf1\ansi Parking permits \par renew in March}")
        self.assertIn("Parking permits", extract.read_document(self.path("a.rtf")).parts[0].text)
        with open(self.path("a.csv"), "w") as out:
            out.write("plant,watering\nBasil,daily\n")
        self.assertIn("Basil | daily", extract.read_document(self.path("a.csv")).parts[0].text)

    def test_damaged_office_file_is_an_error_not_a_crash(self):
        with open(self.path("a.docx"), "wb") as out:
            out.write(b"PK\x03\x04 not a zip")
        with self.assertRaises(extract.ExtractError):
            extract.read_document(self.path("a.docx"))

    def test_encodings(self):
        self.assertEqual(extract.decode("héllo".encode("utf-8")), "héllo")
        self.assertEqual(extract.decode("héllo".encode("utf-16")), "héllo")
        self.assertEqual(extract.decode("héllo".encode("cp1252")), "héllo")

    def test_notebook_keeps_sources_only(self):
        notebook = {"cells": [{"cell_type": "markdown", "source": ["# Title"]},
                              {"cell_type": "code", "source": "x = 1", "outputs": [{"text": "SECRET OUTPUT"}]}]}
        text = extract.read_notebook(json.dumps(notebook))
        self.assertIn("x = 1", text)
        self.assertNotIn("SECRET OUTPUT", text)


if __name__ == "__main__":
    unittest.main()

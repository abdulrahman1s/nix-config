"""A small, synthetic, non-sensitive tree of files covering every modality, for `semsearch selftest`.

`build(folder)` creates folder/docs (documents, PDFs, pictures, recordings, a video, and files that
must never be indexed) and folder/projects (a git repository). Media files have names that say
nothing about their content, so finding them proves the content was understood. Needs ffmpeg and
git on PATH; speech clips are made when espeak-ng is there too.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import zipfile

from PIL import Image, ImageDraw, ImageFont


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as out:
        out.write(text)


def run(*arguments: str) -> None:
    subprocess.run(arguments, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── a minimal text PDF ──────────────────────────────────────────────────────
def text_pdf(path: str, pages: list[list[str]]) -> None:
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids = []
    pages_id = len(objects) + 2 * len(pages) + 1
    for lines in pages:
        stream = ["BT /F1 11 Tf 56 780 Td 14 TL"]
        for line in lines:
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream.append(f"({escaped}) Tj T*")
        stream.append("ET")
        data = "\n".join(stream).encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream")
        page_ids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] /Contents %d 0 R "
                            b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (pages_id, content, font)))
    kids = b" ".join(b"%d 0 R" % page for page in page_ids)
    assert add(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(page_ids))) == pages_id
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, catalog, xref)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as target:
        target.write(out)


def wrap(text: str, width: int = 88) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    return lines + [current]


# ── office files ────────────────────────────────────────────────────────────
def zipped(path: str, members: dict[str, str]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in members.items():
            archive.writestr(name, body)


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
ODF = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
       'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
       'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
       'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"')


def docx(path: str, paragraphs: list[str]) -> None:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    zipped(path, {"word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"})


def pptx(path: str, slides: list[list[str]]) -> None:
    members = {}
    for number, lines in enumerate(slides, 1):
        body = "".join(f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in lines)
        members[f"ppt/slides/slide{number}.xml"] = f"<p:sld {A}><p:cSld><p:spTree>{body}</p:spTree></p:cSld></p:sld>"
    zipped(path, members)


def xlsx(path: str, rows: list[list[str]]) -> None:
    strings = [cell for row in rows for cell in row]
    shared = "".join(f"<si><t>{cell}</t></si>" for cell in strings)
    index = iter(range(len(strings)))
    sheet = "".join("<row>" + "".join(f'<c t="s"><v>{next(index)}</v></c>' for _ in row) + "</row>" for row in rows)
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    zipped(path, {"xl/sharedStrings.xml": f"<sst {ns}>{shared}</sst>",
                  "xl/workbook.xml": f'<workbook {ns}><sheets><sheet name="Budget" sheetId="1"/></sheets></workbook>',
                  "xl/worksheets/sheet1.xml": f"<worksheet {ns}><sheetData>{sheet}</sheetData></worksheet>"})


def odt(path: str, paragraphs: list[str]) -> None:
    body = "".join(f"<text:p>{p}</text:p>" for p in paragraphs)
    zipped(path, {"content.xml": f"<office:document-content {ODF}><office:body><office:text>{body}</office:text>"
                                 "</office:body></office:document-content>"})


def ods(path: str, rows: list[list[str]]) -> None:
    body = "".join("<table:table-row>" + "".join(
        f"<table:table-cell><text:p>{cell}</text:p></table:table-cell>" for cell in row) + "</table:table-row>"
        for row in rows)
    zipped(path, {"content.xml": f'<office:document-content {ODF}><office:body><office:spreadsheet>'
                                 f'<table:table table:name="Inventory">{body}</table:table>'
                                 "</office:spreadsheet></office:body></office:document-content>"})


def odp(path: str, slides: list[list[str]]) -> None:
    body = "".join("<draw:page><draw:frame><draw:text-box>" + "".join(f"<text:p>{line}</text:p>" for line in lines)
                   + "</draw:text-box></draw:frame></draw:page>" for lines in slides)
    zipped(path, {"content.xml": f"<office:document-content {ODF}><office:body><office:presentation>{body}"
                                 "</office:presentation></office:body></office:document-content>"})


def epub(path: str, title: str, chapters: list[str]) -> None:
    members = {"META-INF/container.xml": '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                                         '<rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>'}
    items = "".join(f'<item id="c{i}" href="c{i}.xhtml"/>' for i in range(len(chapters)))
    spine = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
    members["OEBPS/content.opf"] = (f'<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                                    f"<metadata><dc:title>{title}</dc:title></metadata><manifest>{items}</manifest>"
                                    f"<spine>{spine}</spine></package>")
    for i, chapter in enumerate(chapters):
        members[f"OEBPS/c{i}.xhtml"] = f"<html><body><h1>Chapter {i + 1}</h1><p>{chapter}</p></body></html>"
    zipped(path, members)


# ── pictures ────────────────────────────────────────────────────────────────
def font(size: int) -> ImageFont.ImageFont:
    for name in ("DejaVuSans.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    found = subprocess.run(["fc-match", "-f", "%{file}", "sans"], capture_output=True, text=True).stdout.strip()
    try:
        return ImageFont.truetype(found, size)
    except OSError:
        return ImageFont.load_default(size)


def landscape() -> Image.Image:
    image = Image.new("RGB", (1024, 768), (120, 175, 235))
    draw = ImageDraw.Draw(image)
    draw.ellipse((720, 110, 850, 240), fill=(255, 226, 120))
    draw.polygon([(0, 520), (260, 400), (520, 520), (780, 410), (1024, 500), (1024, 768), (0, 768)], fill=(80, 150, 80))
    draw.rectangle((190, 520, 206, 600), fill=(110, 80, 50))
    draw.polygon([(150, 540), (198, 420), (246, 540)], fill=(30, 100, 50))
    return image


def red_circle() -> Image.Image:
    image = Image.new("RGB", (800, 800), "white")
    ImageDraw.Draw(image).ellipse((180, 180, 620, 620), fill=(220, 30, 30))
    return image


def bar_chart() -> Image.Image:
    image = Image.new("RGB", (1000, 700), "white")
    draw = ImageDraw.Draw(image)
    draw.text((330, 30), "Monthly sales", fill="black", font=font(40))
    draw.line((120, 600, 920, 600), fill="black", width=4)
    draw.line((120, 120, 120, 600), fill="black", width=4)
    for index, (label, value) in enumerate([("Jan", 180), ("Feb", 260), ("Mar", 340), ("Apr", 420)]):
        left = 190 + index * 180
        draw.rectangle((left, 600 - value, left + 110, 600), fill=(60, 110, 200))
        draw.text((left + 25, 615), label, fill="black", font=font(30))
    return image


def error_screenshot() -> Image.Image:
    image = Image.new("RGB", (1280, 720), (245, 246, 248))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1280, 60), fill=(40, 44, 52))
    draw.text((20, 14), "Checkout - Northwind Store", fill="white", font=font(26))
    draw.rounded_rectangle((320, 200, 960, 520), radius=18, fill="white", outline=(210, 60, 60), width=4)
    draw.text((360, 235), "Payment failed", fill=(190, 30, 30), font=font(44))
    draw.text((360, 315), "Payment gateway timeout (error 504).", fill="black", font=font(28))
    draw.text((360, 360), "Your card was not charged. Please try again.", fill="black", font=font(28))
    draw.rounded_rectangle((360, 430, 560, 490), radius=10, fill=(40, 110, 220))
    draw.text((410, 444), "Retry", fill="white", font=font(30))
    return image


def receipt_scan() -> Image.Image:
    image = Image.new("RGB", (900, 1200), (250, 248, 240))
    draw = ImageDraw.Draw(image)
    lines = ["LUIGI'S TRATTORIA", "14 Harbour Street", "", "Table 7        2 guests", "", "Margherita pizza     14.00",
             "Seafood linguine     22.50", "Tiramisu              8.00", "Sparkling water       4.00", "",
             "TOTAL                48.50", "", "Thank you for dining with us"]
    for index, line in enumerate(lines):
        draw.text((90, 80 + index * 70), line, fill=(20, 20, 20), font=font(42))
    return image


def build(root: str) -> None:
    if os.path.exists(root):
        shutil.rmtree(root)
    docs, projects = os.path.join(root, "docs"), os.path.join(root, "projects")

    # Text documents
    write(f"{docs}/notes/tokyo-trip.md", "# Tokyo itinerary\n\nFlight to Tokyo Haneda on November 3. Then the train to "
          "Kamakura to see the Great Buddha, and back for dinner in Shibuya. Day two: Tsukiji outer market for "
          "breakfast sushi, then the teamLab museum.\n")
    write(f"{docs}/notes/sourdough.txt", "Sourdough bread\n\nMix 500 g of strong flour with 350 g of water and 100 g "
          "of active starter. Rest for an hour, add 10 g of salt, then fold the dough every thirty minutes for "
          "three hours. Shape, proof overnight in the fridge and bake in a hot Dutch oven.\n")
    write(f"{docs}/notes/router.html", "<html><head><title>Home network</title><style>p{color:red}</style></head><body>"
          "<h1>Router setup</h1><p>The Wi-Fi router admin page is at 192.168.50.1. The guest network is called "
          "Birchwood-Guest and the channel is fixed to 36 to avoid interference from the neighbours.</p>"
          "<script>var hidden = 'never indexed';</script></body></html>")
    write(f"{docs}/notes/memo.rtf", r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0\fs24 Parking permits for the Elm Street "
          r"garage must be renewed before the end of March. \par Contact the facilities desk for a new sticker.}")
    write(f"{docs}/data/plants.csv", "plant,watering,light\nMonstera,weekly,bright indirect\nSnake plant,monthly,low\n"
          "Basil,daily,full sun\n")

    # PDFs: text with distinct pages, and an image-only "scan"
    text_pdf(f"{docs}/finance/invoice-INV-2026-0187.pdf", [
        ["Acme Robotics Ltd.", "Invoice INV-2026-0187", "", *wrap(
            "Bill to: Northwind Traders, 221 Canal Street. One ThinkPad laptop with docking station and two "
            "external monitors, delivered on 12 May by courier. Amount due: 1,840.00 EUR within thirty days of "
            "the invoice date. Please quote the invoice number with your bank transfer so that we can match it.")],
        ["Terms and conditions", "", *wrap(
            "Warranty: the hardware is covered for thirty-six months against manufacturing defects. Batteries are "
            "consumables and are covered for twelve months only. Damage caused by liquids, drops or unauthorised "
            "repairs is excluded, and so is normal wear of keyboards and hinges.")],
        ["Returns", "", *wrap(
            "Goods may be returned within fourteen days in their original packaging. Refunds are issued to the "
            "original payment method after inspection at our Rotterdam warehouse. Opened software licences and "
            "custom engraved items cannot be returned unless they arrived faulty.")],
    ])
    os.makedirs(f"{docs}/scans", exist_ok=True)
    receipt_scan().save(f"{docs}/scans/dinner-scan.pdf", "PDF", resolution=110)

    # Office formats
    docx(f"{docs}/office/onboarding.docx", ["Employee onboarding handbook",
         "New engineers receive a laptop on their first day and pair with a mentor for two weeks.",
         "Annual leave is twenty-five days, and requests go through the people portal."])
    pptx(f"{docs}/office/roadmap.pptx", [["Product roadmap 2027", "Confidential draft"],
         ["Q1: offline mode for the mobile app", "Q2: end-to-end encrypted sync"],
         ["Risks", "The battery drain of background sync is not understood yet"]])
    xlsx(f"{docs}/office/budget.xlsx", [["Category", "Planned", "Actual"], ["Travel", "4000", "3650"],
         ["Conference tickets", "1200", "1500"], ["Team offsite catering", "900", "870"]])
    odt(f"{docs}/office/lease.odt", ["Apartment lease summary",
        "The tenant pays rent on the first of each month. The security deposit equals two months of rent and is "
        "returned within thirty days of moving out."])
    ods(f"{docs}/office/inventory.ods", [["Item", "Quantity", "Shelf"], ["Soldering iron", "3", "B2"],
        ["Oscilloscope probes", "12", "C1"], ["Heat shrink tubing", "40", "A4"]])
    odp(f"{docs}/office/astronomy.odp", [["Observing the night sky"],
        ["Jupiter's four Galilean moons are visible with ordinary binoculars"],
        ["Best viewing is away from city lights during a new moon"]])
    epub(f"{docs}/books/lighthouse.epub", "The Lighthouse Keeper", [
        "The keeper climbed the spiral stairs each evening to light the great lamp before the fishing boats returned.",
        "During the winter storm the lamp failed, and he rang the fog bell by hand until dawn."])

    # Pictures
    os.makedirs(f"{docs}/pictures", exist_ok=True)
    landscape().save(f"{docs}/pictures/IMG_2041.jpg", quality=90)
    red_circle().save(f"{docs}/pictures/IMG_2042.jpg", quality=90)
    bar_chart().save(f"{docs}/pictures/figure-3.png")
    error_screenshot().save(f"{docs}/pictures/Screenshot from 2026-05-02.png")
    Image.new("RGB", (48, 48), "blue").save(f"{docs}/pictures/icon.png")   # too small: recorded, not embedded

    # Sound: a tone, noise, and speech when a synthesizer is installed
    os.makedirs(f"{docs}/audio", exist_ok=True)
    run("ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=880:duration=6", "-ar", "16000", f"{docs}/audio/rec-001.wav")
    run("ffmpeg", "-y", "-f", "lavfi", "-i", "anoisesrc=color=white:duration=6:amplitude=0.3", "-ar", "16000",
        f"{docs}/audio/rec-002.flac")
    run("ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "5", f"{docs}/audio/rec-003-silence.wav")
    speech = shutil.which("espeak-ng")
    if speech:
        run(speech, "-s", "145", "-w", f"{docs}/audio/rec-004.wav",
            "The quarterly budget meeting has been moved to Friday afternoon at three o'clock in the main conference room.")
        run(speech, "-s", "145", "-w", f"{docs}/audio/long-voice.wav", " ".join(
            ["Welcome to the gardening hour. Today we talk about growing tomatoes on a balcony."] * 6
            + ["Now for something different. The recipe for today is lemon chicken with roasted potatoes."] * 6))

    # Video: two scenes, with speech (or a tone) as its soundtrack
    os.makedirs(f"{docs}/video", exist_ok=True)
    scenes = os.path.join(root, "scenes")
    os.makedirs(scenes)
    red_circle().resize((640, 640)).save(f"{scenes}/a.png")
    landscape().resize((640, 480)).crop((0, 0, 640, 480)).resize((640, 640)).save(f"{scenes}/b.png")
    track = f"{docs}/audio/rec-004.wav" if speech else f"{docs}/audio/rec-001.wav"
    run("ffmpeg", "-y", "-loop", "1", "-t", "8", "-i", f"{scenes}/a.png", "-loop", "1", "-t", "8", "-i", f"{scenes}/b.png",
        "-stream_loop", "-1", "-i", track, "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]",
        "-map", "[v]", "-map", "2:a", "-t", "16", "-r", "10", "-c:v", "libx264", "-c:a", "aac", f"{docs}/video/clip-0007.mp4")
    shutil.rmtree(scenes)

    # Never indexed: secrets, hidden folders, dependencies, caches, a project's own files
    write(f"{docs}/.env", "API_KEY=never-indexed-env\n")
    write(f"{docs}/notes/passwords.txt", "bank: never-indexed-password\n")
    write(f"{docs}/keys/server.pem", "-----BEGIN PRIVATE KEY-----\nnever-indexed-pem\n-----END PRIVATE KEY-----\n")
    write(f"{docs}/notes/deploy-notes.txt", "-----BEGIN OPENSSH PRIVATE KEY-----\nnever-indexed-inline-key\n")
    write(f"{docs}/.private/diary.md", "never-indexed-hidden-folder\n")
    write(f"{docs}/site/node_modules/left-pad/README.md", "never-indexed-dependency\n")
    write(f"{docs}/thumbs/CACHEDIR.TAG", "Signature: 8a477f597d28d172789f06886806bc55\n")
    write(f"{docs}/thumbs/cached.txt", "never-indexed-cache\n")
    write(f"{docs}/downloaded-app/package.json", "{}\n")
    write(f"{docs}/downloaded-app/README.md", "never-indexed-project-readme\n")
    write(f"{docs}/downloaded-app/src/main.js", "console.log('never-indexed-project-source')\n")
    text_pdf(f"{docs}/downloaded-app/manual.pdf", [["User manual", *wrap(
        "Hold the calibration button for five seconds until the status light blinks green. Place the sensor on a "
        "flat surface away from magnets and wait for two short beeps before moving it again. If the light turns "
        "amber, repeat the procedure after a full power cycle.")]])

    # A code repository
    write(f"{projects}/demo/README.md", "# demo\n\nSmall utilities used in the integration test.\n")
    write(f"{projects}/demo/src/retry.py", '''import random
import time


def retry_with_backoff(operation, attempts=5, base_delay=0.5):
    """Call `operation` again after a failure, waiting longer each time."""
    for attempt in range(attempts):
        try:
            return operation()
        except ConnectionError:
            if attempt == attempts - 1:
                raise
            time.sleep(base_delay * 2 ** attempt + random.random() * 0.1)


def parse_duration(text):
    units = {"s": 1, "m": 60, "h": 3600}
    return int(text[:-1]) * units[text[-1]]
''')
    write(f"{projects}/demo/src/geometry.rs", '''/// Area of a circle with the given radius.
pub fn circle_area(radius: f64) -> f64 {
    std::f64::consts::PI * radius * radius
}

pub struct BoundingBox {
    pub width: f64,
    pub height: f64,
}

impl BoundingBox {
    pub fn contains_point(&self, x: f64, y: f64) -> bool {
        x >= 0.0 && y >= 0.0 && x <= self.width && y <= self.height
    }
}
''')
    write(f"{projects}/demo/.gitignore", "generated/\n")
    write(f"{projects}/demo/generated/schema.py", "NEVER_INDEXED_GITIGNORED = 1\n")
    write(f"{projects}/demo/node_modules/dep/index.js", "module.exports = 'never-indexed-node-module'\n")
    write(f"{projects}/demo/.env", "TOKEN=never-indexed-code-env\n")
    write(f"{projects}/demo/static/app.min.js", "var a='never-indexed-minified';" * 400)
    run("git", "init", "-q", f"{projects}/demo")
    run("git", "-C", f"{projects}/demo", "add", "README.md", "src", ".gitignore")
    print(f"fixtures in {root}" + ("" if speech else " (no espeak-ng: speech clips left out)"))

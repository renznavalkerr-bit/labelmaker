"""
Labelmaker: back-of-bag labels for Freeze Dried Sweets Wholesale.

Save each product once (ingredients, nutrition, barcode number), then make a
print-ready A4 PDF of labels in one click. Barcodes and text are vector, so
they print sharp at any size.

Runs locally at http://127.0.0.1:8769 using only Python's standard library.
"""

import json
import os
import re
import sys
import threading
import uuid
import webbrowser
import zlib
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from metrics import WIDTHS  # noqa: E402

HOST = "127.0.0.1"
PORT = int(os.environ.get("LABELMAKER_PORT", "8769"))
BASE = Path(__file__).resolve().parent
WORK = Path(os.environ.get("LABELMAKER_DIR", BASE / "workspace"))
PDFS = WORK / "pdfs"
STATIC = BASE / "static"
DATA = WORK / "data.json"
LOGO = WORK / "logo.jpg"
DEFAULT_LOGO = BASE / "defaults" / "logo.jpg"
for d in (WORK, PDFS):
    d.mkdir(parents=True, exist_ok=True)

MM = 72 / 25.4  # points per millimetre

DEFAULT_COMPANY = {
    "name": "Freeze Dried Sweets LTD",
    "address": "Unit 9A Britannia Estate Luton LU3 1RJ",
    "website": "freezedriedsweets.co.uk",
    "allergenIntro": "For allergens please see ingredients listed in **BOLD**",
    "mayContain": "Produced in an environment which may handle nuts & other allergens.",
    "storage": "Store in a cool, dry place.",
}
# Measured from the PSD template: 3 x 4 labels, about 64 x 70.5 mm, centred on A4.
DEFAULT_LAYOUT = {"pageW": 210, "pageH": 297, "cols": 3, "rows": 4, "labelW": 64.0, "labelH": 70.5,
                  "gapX": 1.8, "gapY": 0, "marginLeft": 7.5, "marginTop": 7.4, "offsetX": 0, "offsetY": 0}
NUTRITION = [("energy", "Energy kj/kcal"), ("fat", "Fat"), ("saturates", "of which saturates"),
             ("carbs", "Carbohydrates"), ("sugars", "of which sugars"), ("fibre", "Fibre"),
             ("protein", "Protein"), ("salt", "Salt")]
LOCK = threading.Lock()


# ------------------------------------------------------------------ storage

def load():
    try:
        d = json.loads(DATA.read_text())
    except (FileNotFoundError, ValueError):
        d = {}
    d.setdefault("company", {})
    d["company"] = {**DEFAULT_COMPANY, **d["company"]}
    d["layout"] = {**DEFAULT_LAYOUT, **d.get("layout", {})}
    d.setdefault("products", [])
    return d


def store(d):
    tmp = DATA.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2))
    tmp.replace(DATA)


def logo_bytes():
    p = LOGO if LOGO.exists() else DEFAULT_LOGO
    return p.read_bytes() if p.exists() else None


# ------------------------------------------------------------------ barcodes

L_CODES = ["0001101", "0011001", "0010011", "0111101", "0100011", "0110001", "0101111", "0111011", "0110111", "0001011"]
G_CODES = ["0100111", "0110011", "0011011", "0100001", "0011101", "0111001", "0000101", "0010001", "0001001", "0010111"]
R_CODES = ["1110010", "1100110", "1101100", "1000010", "1011100", "1001110", "1010000", "1000100", "1001000", "1110100"]
PARITY = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG", "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"]


def check_digit(body):
    """GS1 check digit for any length (weights 3,1 from the right)."""
    total = sum(int(c) * (3 if i % 2 == 0 else 1) for i, c in enumerate(reversed(body)))
    return str((10 - total % 10) % 10)


def parse_barcode(raw):
    """Return (kind, digits, message). kind is 'upc', 'ean' or None."""
    s = re.sub(r"\s", "", raw or "")
    if not s:
        return None, "", ""
    if not s.isdigit():
        return None, s, "Barcode can only contain numbers"
    if len(s) == 11:
        return "upc", s + check_digit(s), f"Check digit {check_digit(s)} added"
    if len(s) == 12:
        if check_digit(s[:11]) == s[11]:
            return "upc", s, "Valid UPC-A"
        return None, s, f"Check digit should be {check_digit(s[:11])} for UPC-A. Check the number."
    if len(s) == 13:
        if check_digit(s[:12]) == s[12]:
            return "ean", s, "Valid EAN-13"
        return None, s, f"Check digit should be {check_digit(s[:12])} for EAN-13. Check the number."
    return None, s, "Use a 12-digit UPC or 13-digit EAN number"


def ean_modules(digits13):
    first, left, right = int(digits13[0]), digits13[1:7], digits13[7:]
    m = "101"
    for d, p in zip(left, PARITY[first]):
        m += (L_CODES if p == "L" else G_CODES)[int(d)]
    m += "01010"
    for d in right:
        m += R_CODES[int(d)]
    return m + "101"


# ------------------------------------------------------------------ text helpers

def enc(s):
    return s.encode("cp1252", "replace")


def width(s, font, size):
    w = WIDTHS[font]
    return sum(w[b - 32] if 32 <= b <= 255 else 500 for b in enc(s)) * size / 1000


def runs_from_markup(text):
    """'Sugar, **Milk**' -> [('Sugar, ', False), ('Milk', True)]"""
    out, bold = [], False
    for i, part in enumerate(re.split(r"\*\*", text or "")):
        if part:
            out.append((part, bold))
        bold = not bold
    return out


def wrap_runs(runs, maxw, size, regular="Times-Roman", heavy="Times-Bold"):
    """Word-wrap styled runs into lines of [(text, bold)]."""
    words = []  # (word, bold, space_after)
    for text, bold in runs:
        for m in re.finditer(r"(\S+)(\s*)", text):
            words.append((m.group(1), bold, bool(m.group(2))))
        if text[:1].isspace() and words:
            pass
    lines, cur, curw = [], [], 0.0
    space = width(" ", regular, size)
    for i, (w, bold, sp) in enumerate(words):
        ww = width(w, heavy if bold else regular, size)
        add = ww if not cur else ww + (space if cur[-1][2] else 0)
        if cur and curw + add > maxw:
            lines.append(cur)
            cur, curw = [], 0.0
            add = ww
        cur.append((w, bold, sp))
        curw += add
    if cur:
        lines.append(cur)
    out = []
    for ln in lines:
        segs = []
        for j, (w, bold, sp) in enumerate(ln):
            t = w + (" " if sp and j < len(ln) - 1 else "")
            if segs and segs[-1][1] == bold:
                segs[-1] = (segs[-1][0] + t, bold)
            else:
                segs.append((t, bold))
        out.append(segs)
    return out


def line_width(segs, size, regular="Times-Roman", heavy="Times-Bold"):
    return sum(width(t, heavy if b else regular, size) for t, b in segs)


# ------------------------------------------------------------------ drawing

class Canvas:
    """Collects PDF drawing operators. Coordinates in points, origin top-left of the page."""

    def __init__(self, page_h):
        self.h = page_h
        self.ops = []
        self.fonts = {"Times-Roman": "F1", "Times-Bold": "F2", "Helvetica": "F3", "Helvetica-Bold": "F4"}
        self.used_logo = False

    def text(self, x, y_base, s, font, size, gray=0):
        esc = enc(s).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        self.ops.append(b"BT /%s %.2f Tf %.3f g %.2f %.2f Td (" % (self.fonts[font].encode(), size, gray, x, self.h - y_base) + esc + b") Tj ET")

    def rect(self, x, y, w, h, gray=0):
        self.ops.append(b"%.3f g %.3f %.3f %.3f %.3f re f" % (gray, x, self.h - y - h, w, h))

    def line(self, x1, y1, x2, y2, lw, gray=0):
        self.ops.append(b"%.3f G %.3f w %.3f %.3f m %.3f %.3f l S" % (gray, lw, x1, self.h - y1, x2, self.h - y2))

    def round_rect(self, x, y, w, h, r, lw, gray=.6):
        k = .5523 * r
        Y = lambda v: self.h - v  # noqa: E731
        p = [b"%.3f G %.3f w" % (gray, lw),
             b"%.2f %.2f m" % (x + r, Y(y)), b"%.2f %.2f l" % (x + w - r, Y(y)),
             b"%.2f %.2f %.2f %.2f %.2f %.2f c" % (x + w - r + k, Y(y), x + w, Y(y + r - k), x + w, Y(y + r)),
             b"%.2f %.2f l" % (x + w, Y(y + h - r)),
             b"%.2f %.2f %.2f %.2f %.2f %.2f c" % (x + w, Y(y + h - r + k), x + w - r + k, Y(y + h), x + w - r, Y(y + h)),
             b"%.2f %.2f l" % (x + r, Y(y + h)),
             b"%.2f %.2f %.2f %.2f %.2f %.2f c" % (x + r - k, Y(y + h), x, Y(y + h - r + k), x, Y(y + h - r)),
             b"%.2f %.2f l" % (x, Y(y + r)),
             b"%.2f %.2f %.2f %.2f %.2f %.2f c S" % (x, Y(y + r - k), x + r - k, Y(y), x + r, Y(y))]
        self.ops.append(b" ".join(p))

    def image(self, x, y, w, h):
        self.used_logo = True
        self.ops.append(b"q %.3f 0 0 %.3f %.3f %.3f cm /Im1 Do Q" % (w, h, x, self.h - y - h))


def jpeg_size(data):
    i = 2
    while i < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            comps = data[i + 9]
            return w, h, comps
        i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    raise ValueError("Logo isn't a readable JPEG")


def draw_barcode(c, x, y, w, h, kind, digits):
    """Barcode with human-readable digits, fitted into the w x h box."""
    code13 = ("0" + digits) if kind == "upc" else digits
    mods = ean_modules(code13)
    quiet = 7 if kind == "upc" else 9   # room for the outside digits
    total = quiet + len(mods) + (7 if kind == "upc" else 2)
    mw = w / total
    fs = min(mw * 7 * 1.25, h * .2)
    bar_h = h - fs * .95
    guard_extra = fs * .55
    guards = set(range(0, 3)) | set(range(45, 50)) | set(range(92, 95))
    if kind == "upc":  # UPC-A: first and last digit's bars also run long
        guards |= set(range(3, 10)) | set(range(85, 92))
    bx = x + quiet * mw
    i = 0
    while i < len(mods):
        if mods[i] == "1":
            j = i
            while j < len(mods) and mods[j] == "1" and ((j in guards) == (i in guards)):
                j += 1
            long = i in guards
            c.rect(bx + i * mw, y, (j - i) * mw, bar_h - (0 if long else guard_extra))
            i = j
        else:
            i += 1
    base = y + bar_h - guard_extra + fs * .95
    font = "Helvetica"
    centre = lambda s, cx: c.text(cx - width(s, font, fs) / 2, base, s, font, fs)  # noqa: E731
    if kind == "upc":
        small = fs * .75
        c.text(x + quiet * mw - width(digits[0], font, small) - mw, base, digits[0], font, small)
        centre(digits[1:6], bx + (10 + 35 / 2 - 1.5) * mw)
        centre(digits[6:11], bx + (50 + 35 / 2 - 1.5) * mw)
        c.text(bx + len(mods) * mw + mw, base, digits[11], font, small)
    else:
        c.text(x + quiet * mw - width(digits[0], font, fs) - mw, base, digits[0], font, fs)
        centre(digits[1:7], bx + (3 + 21) * mw)
        centre(digits[7:], bx + (50 + 21) * mw)


def fmt(v, unit="g"):
    v = str(v or "").strip()
    if not v:
        return ""
    return v + unit if re.fullmatch(r"<?\s*\d+(\.\d+)?", v) else v


def energy_text(n):
    kj, kcal = str(n.get("energyKj") or "").strip(), str(n.get("energyKcal") or "").strip()
    if kj and kcal:
        return f"{fmt(kj, 'kj')}/{fmt(kcal, 'kcal')}"
    return fmt(kj, "kj") or fmt(kcal, "kcal")


def draw_label(c, X, Y, W, H, p, co, logo_wh):
    """Lay out one label in the W x H box at X, Y. Returns True if everything fitted."""
    pad = 2.1 * MM
    cw = W - 2 * pad
    for s in [1, .96, .92, .88, .84, .8, .76, .72, .68, .64]:
        ops_before = len(c.ops)
        ok = _layout(c, X, Y, W, H, pad, cw, s, p, co, logo_wh)
        if ok:
            return True
        del c.ops[ops_before:]
    _layout(c, X, Y, W, H, pad, cw, .64, p, co, logo_wh, force=True)
    return False


def _centred(c, X, cw, y, lines, size, lead):
    for segs in lines:
        lw = line_width(segs, size)
        x = X + (cw - lw) / 2
        for t, b in segs:
            f = "Times-Bold" if b else "Times-Roman"
            c.text(x, y + size * .8, t, f, size)
            x += width(t, f, size)
        y += size * lead
    return y


def _layout(c, X, Y, W, H, pad, cw, s, p, co, logo_wh, force=False):
    x0, y = X + pad, Y + pad * .8
    lead = 1.08
    # title
    tsz = 8.6 * s
    title = (p.get("name") or "Product name").strip()
    tl = wrap_runs([(title, True)], cw, tsz)
    for segs in tl:
        lw = line_width(segs, tsz)
        tx = x0 + (cw - lw) / 2
        c.text(tx, y + tsz * .8, segs[0][0], "Times-Bold", tsz)
        c.line(tx, y + tsz * .93, tx + lw, y + tsz * .93, .45)
        y += tsz * lead
    # allergen intro + ingredients + may contain
    bsz = 7.0 * s
    if co.get("allergenIntro"):
        y = _centred(c, x0, cw, y, wrap_runs(runs_from_markup(co["allergenIntro"]), cw, bsz), bsz, lead)
    ingr = (p.get("ingredients") or "").strip()
    if ingr:
        y = _centred(c, x0, cw, y, wrap_runs(runs_from_markup("Ingredients: " + ingr), cw, bsz), bsz, lead)
    may = p.get("mayContain", co.get("mayContain", ""))
    if may:
        y += bsz * .9
        y = _centred(c, x0, cw, y, wrap_runs(runs_from_markup(may), cw, bsz), bsz, lead)
    top_end = y

    # footer (bottom-anchored)
    fsz = 6.9 * s
    addr_lines = [(co.get("name") or "", False), (co.get("address") or "", False), (co.get("website") or "", True)]
    addr_lines = [a for a in addr_lines if a[0]]
    logo_w = cw * .40
    logo_h = logo_w * logo_wh[1] / logo_wh[0] if logo_wh else 0
    max_logo_h = 9.5 * MM * s
    if logo_h > max_logo_h:
        logo_w, logo_h = logo_w * max_logo_h / logo_h, max_logo_h
    text_h = len(addr_lines) * fsz * 1.12
    foot_h = max(logo_h, text_h)
    foot_y = Y + H - pad * .7 - foot_h

    # middle: barcode + storage (left), nutrition (right)
    left_w, gap = cw * .41, cw * .045
    right_x, right_w = x0 + left_w + gap, cw - left_w - gap
    nsz = 6.25 * s
    rows = [(lbl, energy_text(p.get("nutrition", {})) if k == "energy" else fmt(p.get("nutrition", {}).get(k)))
            for k, lbl in NUTRITION]
    rows = [r for r in rows if r[1] or r[0] in ("Energy kj/kcal", "Fat", "of which saturates", "Carbohydrates", "of which sugars", "Protein", "Salt")]
    hsz = 7.4 * s
    nut_h = hsz * 1.25 + 1.3 + nsz * 1.5 + 1.2 + len(rows) * nsz * 1.06 + 2 + 1.3
    kind, digits, _ = parse_barcode(p.get("barcode"))
    ssz = 6.7 * s
    store_lines = [x for x in [(co.get("storage") or "", False),
                               (("Best Before: " + p["bestBefore"]) if p.get("bestBefore") else "", True)] if x[0]]
    bc_h = 15 * MM * s if kind else 0
    left_h = bc_h + (3 * s if kind else 0) + len(store_lines) * ssz * 1.1
    mid_h = max(nut_h, left_h)
    space = foot_y - top_end
    if space < mid_h + 2 * s and not force:
        return False
    mid_y = top_end + max(1.5, (space - mid_h) * .45)

    # nutrition table
    ny = mid_y
    head = "Nutritional Declaration"
    c.text(right_x + (right_w - width(head, "Times-Roman", hsz)) / 2, ny + hsz * .8, head, "Times-Roman", hsz)
    ny += hsz * 1.25
    c.rect(right_x, ny, right_w, 1.3)
    ny += 1.3 + nsz * .2
    per = "Per " + (p.get("per") or "100g")
    c.text(right_x, ny + nsz * 1.05, "Nutrition", "Times-Roman", nsz * 1.08)
    c.text(right_x + right_w - width(per, "Times-Roman", nsz * 1.08), ny + nsz * 1.05, per, "Times-Roman", nsz * 1.08)
    ny += nsz * 1.3
    c.line(right_x, ny, right_x + right_w, ny, .35)
    ny += 1.2
    for lbl, val in rows:
        c.text(right_x, ny + nsz * .8, lbl, "Times-Roman", nsz)
        if val:
            c.text(right_x + right_w - width(val, "Times-Roman", nsz), ny + nsz * .8, val, "Times-Roman", nsz)
        ny += nsz * 1.06
        c.line(right_x, ny - .15, right_x + right_w, ny - .15, .3)
    ny += 2
    c.rect(right_x, ny, right_w, 1.3)

    # barcode + storage
    ly = mid_y + (mid_h - left_h) * .35
    if kind:
        draw_barcode(c, x0, ly, left_w, bc_h, kind, digits)
        ly += bc_h + 3 * s
    for t, b in store_lines:
        f = "Times-Bold" if b else "Times-Roman"
        sz = ssz
        while width(t, f, sz) > left_w and sz > 4:
            sz -= .2
        c.text(x0 + (left_w - width(t, f, sz)) / 2, ly + sz * .8, t, f, sz)
        ly += ssz * 1.1

    # footer
    if logo_wh:
        c.image(x0, foot_y + (foot_h - logo_h) / 2, logo_w, logo_h)
    ty = foot_y + (foot_h - text_h) / 2
    fx = x0 + left_w + gap * .6
    for t, b in addr_lines:
        f = "Times-Bold" if b else "Times-Roman"
        sz = fsz
        while width(t, f, sz) > (X + W - pad) - fx and sz > 4:
            sz -= .2
        c.text(fx, ty + sz * .82, t, f, sz)
        ty += fsz * 1.12
    return True


# ------------------------------------------------------------------ PDF

def build_pdf(pages, page_w, page_h, logo):
    """pages: list of Canvas. Returns PDF bytes."""
    objs = []

    def add(b):
        objs.append(b)
        return len(objs)

    font_ids = {name: add(b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % name.encode())
                for name in ("Times-Roman", "Times-Bold", "Helvetica", "Helvetica-Bold")}
    img_id = None
    if logo and any(pg.used_logo for pg in pages):
        w, h, comps = jpeg_size(logo)
        cs = b"/DeviceGray" if comps == 1 else b"/DeviceCMYK" if comps == 4 else b"/DeviceRGB"
        img_id = add(b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace %s /BitsPerComponent 8 /Filter /DCTDecode%s /Length %d >>\nstream\n"
                     % (w, h, cs, b" /Decode [1 0 1 0 1 0 1 0]" if comps == 4 else b"", len(logo)) + logo + b"\nendstream")
    page_ids = []
    content_ids = []
    for pg in pages:
        data = zlib.compress(b"\n".join(pg.ops))
        content_ids.append(add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream"))
    res = b"<< /Font << /F1 %d 0 R /F2 %d 0 R /F3 %d 0 R /F4 %d 0 R >>%s >>" % (
        font_ids["Times-Roman"], font_ids["Times-Bold"], font_ids["Helvetica"], font_ids["Helvetica-Bold"],
        (b" /XObject << /Im1 %d 0 R >>" % img_id) if img_id else b"")
    pages_id = len(objs) + len(pages) + 1
    for cid in content_ids:
        page_ids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %.2f %.2f] /Resources %s /Contents %d 0 R >>"
                            % (pages_id, page_w, page_h, res, cid)))
    add(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % i for i in page_ids), len(page_ids)))
    cat = add(b"<< /Type /Catalog /Pages %d 0 R /ViewerPreferences << /PrintScaling /None >> >>" % pages_id)
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, cat, xref)
    return bytes(out)


def make_sheet(products, data, start=1, outlines=False):
    """products: list of product dicts, one per label, in order."""
    L, co = data["layout"], data["company"]
    pw, ph = L["pageW"] * MM, L["pageH"] * MM
    per = L["cols"] * L["rows"]
    logo = logo_bytes()
    logo_wh = jpeg_size(logo)[:2] if logo else None
    pages, warnings = [], set()
    slot = max(1, min(per, int(start))) - 1
    queue = list(products)
    while queue or not pages:
        c = Canvas(ph)
        pages.append(c)
        for i in range(per):
            col, row = i % L["cols"], i // L["cols"]
            x = (L["marginLeft"] + L["offsetX"] + col * (L["labelW"] + L["gapX"])) * MM
            y = (L["marginTop"] + L["offsetY"] + row * (L["labelH"] + L["gapY"])) * MM
            w, h = L["labelW"] * MM, L["labelH"] * MM
            if outlines:
                c.round_rect(x, y, w, h, 3 * MM, .4)
            if i < slot or not queue:
                continue
            p = queue.pop(0)
            if not draw_label(c, x, y, w, h, p, co, logo_wh):
                warnings.add(p.get("name") or "A product")
        slot = 0
    return build_pdf(pages, pw, ph, logo), sorted(warnings)


def make_single(p, data):
    L, co = data["layout"], data["company"]
    w, h = L["labelW"] * MM, L["labelH"] * MM
    logo = logo_bytes()
    logo_wh = jpeg_size(logo)[:2] if logo else None
    c = Canvas(h)
    c.round_rect(.5, .5, w - 1, h - 1, 3 * MM, .4, .75)
    ok = draw_label(c, 0, 0, w, h, p, co, logo_wh)
    return build_pdf([c], w, h, logo), ok


# ------------------------------------------------------------------ web server

def clean_product(p):
    keys = ["id", "name", "ingredients", "mayContain", "barcode", "bestBefore", "per"]
    out = {k: str(p.get(k, ""))[:3000] for k in keys if k in p}
    out["nutrition"] = {k: str(v)[:30] for k, v in (p.get("nutrition") or {}).items()
                        if k in ("energyKj", "energyKcal", "fat", "saturates", "carbs", "sugars", "fibre", "protein", "salt")}
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype, code=200, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, data, code=200):
        self.send(json.dumps(data).encode(), "application/json", code)

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            return self.send((STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/state":
            d = load()
            d["hasCustomLogo"] = LOGO.exists()
            d["pdfDir"] = str(PDFS)
            return self.send_json(d)
        if path == "/logo.jpg":
            b = logo_bytes()
            return self.send(b, "image/jpeg") if b else self.send_json({"error": "No logo"}, 404)
        m = re.fullmatch(r"/pdfs/([\w\-]+\.pdf)", path)
        if m and (PDFS / m.group(1)).exists():
            return self.send((PDFS / m.group(1)).read_bytes(), "application/pdf")
        self.send_json({"error": "Not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        if n > 10_000_000:
            return self.send_json({"error": "Too large"}, 400)
        raw = self.rfile.read(n)
        try:
            if path == "/api/logo":
                if raw[:2] != b"\xff\xd8":
                    return self.send_json({"error": "Logo must be sent as JPEG"}, 400)
                jpeg_size(raw)
                LOGO.write_bytes(raw)
                return self.send_json({"ok": True})
            if path == "/api/logo/reset":
                LOGO.unlink(missing_ok=True)
                return self.send_json({"ok": True})
            body = json.loads(raw or b"{}")
            with LOCK:
                d = load()
                if path == "/api/company":
                    d["company"] = {k: str(body.get(k, d["company"].get(k, "")))[:500] for k in DEFAULT_COMPANY}
                    store(d)
                    return self.send_json(d["company"])
                if path == "/api/layout":
                    lay = {}
                    for k, v in DEFAULT_LAYOUT.items():
                        val = float(body.get(k, d["layout"][k]))
                        lay[k] = int(val) if k in ("cols", "rows") else round(val, 2)
                    if not (1 <= lay["cols"] <= 10 and 1 <= lay["rows"] <= 20 and lay["labelW"] > 10 and lay["labelH"] > 10):
                        return self.send_json({"error": "Those sheet sizes don't look right"}, 400)
                    d["layout"] = lay
                    store(d)
                    return self.send_json(lay)
                if path == "/api/products":
                    p = clean_product(body)
                    if not p.get("name", "").strip():
                        return self.send_json({"error": "Give the product a name"}, 400)
                    p["id"] = p.get("id") or uuid.uuid4().hex[:10]
                    p["updated"] = datetime.now().isoformat(timespec="seconds")
                    d["products"] = [x for x in d["products"] if x["id"] != p["id"]] + [p]
                    d["products"].sort(key=lambda x: x["name"].lower())
                    store(d)
                    return self.send_json(p)
                if path == "/api/products/delete":
                    d["products"] = [x for x in d["products"] if x["id"] != body.get("id")]
                    store(d)
                    return self.send_json({"ok": True})
            if path == "/api/barcode":
                kind, digits, msg = parse_barcode(body.get("barcode"))
                return self.send_json({"kind": kind, "digits": digits, "message": msg})
            if path == "/api/preview":
                pdf, ok = make_single(clean_product(body), load())
                return self.send(pdf, "application/pdf", headers={"X-Fits": "1" if ok else "0"})
            if path == "/api/sheet":
                d = load()
                byid = {p["id"]: p for p in d["products"]}
                queue = []
                for it in body.get("items", []):
                    p = byid.get(it.get("id"))
                    q = max(0, min(500, int(it.get("qty") or 0)))
                    if p:
                        if it.get("bestBefore"):
                            p = {**p, "bestBefore": str(it["bestBefore"])[:30]}
                        queue += [p] * q
                if not queue:
                    return self.send_json({"error": "Add at least one label to print"}, 400)
                pdf, warnings = make_sheet(queue, d, body.get("start", 1), bool(body.get("outlines")))
                name = "labels-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".pdf"
                (PDFS / name).write_bytes(pdf)
                per = d["layout"]["cols"] * d["layout"]["rows"]
                first = max(1, min(per, int(body.get("start", 1))))
                sheets = -(-(len(queue) + first - 1) // per)
                return self.send_json({"file": name, "url": "/pdfs/" + name, "labels": len(queue), "sheets": sheets,
                                       "warnings": warnings, "folder": str(PDFS)})
        except (ValueError, TypeError) as e:
            return self.send_json({"error": str(e)}, 400)
        self.send_json({"error": "Not found"}, 404)


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    print(f"Labelmaker is running at {url}  (Ctrl+C to stop)")
    print(f"PDFs are saved to: {PDFS}")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye!")


if __name__ == "__main__":
    main()

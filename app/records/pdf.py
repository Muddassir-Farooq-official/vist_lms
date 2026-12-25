"""Certificates and ID cards as PDFs. Every one carries a number and a QR code that opens the public check page.

ID cards show the institute's logo and full name, the person's photo (a neutral silhouette when there is none), their details
and the QR code. The logo is read from `settings.institute_logo_path` (default static/img/logo.png); until that file exists a
simple lettered badge is drawn instead, so cards still print.
"""
from __future__ import annotations

import io
from datetime import date
from pathlib import Path

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.core.config import settings

INK, MUTED, LINE = colors.HexColor("#0f1b3d"), colors.HexColor("#5b6785"), colors.HexColor("#c5cde0")
NAVY, TEAL = colors.HexColor("#14307a"), colors.HexColor("#0b6b5d")
TITLES = {"BONAFIDE": "BONAFIDE CERTIFICATE", "CHARACTER": "CHARACTER CERTIFICATE", "COMPLETION": "COMPLETION CERTIFICATE", "PROVISIONAL": "PROVISIONAL CERTIFICATE",
          "MIGRATION": "MIGRATION CERTIFICATE / NOC", "FEE_CLEARANCE": "FEE CLEARANCE LETTER", "EXPERIENCE": "EXPERIENCE CERTIFICATE"}
PHOTO_PX = (330, 420)            # 22 x 28 mm at about 380 dpi


def _qr(c: canvas.Canvas, url: str, x: float, y: float, size: float) -> None:
    widget = qr.QrCodeWidget(url)
    x0, y0, x1, y1 = widget.getBounds()
    d = Drawing(size, size, transform=[size / (x1 - x0), 0, 0, size / (y1 - y0), 0, 0])
    d.add(widget)
    renderPDF.draw(d, c, x, y)


def _wrap(c: canvas.Canvas, text: str, font: str, size: float, width: float) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if c.stringWidth(trial, font, size) <= width:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def _fit(c: canvas.Canvas, text: str, font: str, size: float, width: float) -> str:
    """Shorten `text` with an ellipsis so it fits `width`."""
    if c.stringWidth(text, font, size) <= width:
        return text
    while text and c.stringWidth(text + "\u2026", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "\u2026"


def _logo_reader() -> ImageReader | None:
    from app.core import brand

    path = brand.logo_path() or Path(settings.institute_logo_path)       # Settings -> Institute -> Logo
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    try:
        return ImageReader(str(path)) if path.is_file() else None
    except Exception:  # noqa: BLE001 - a bad logo file must not stop cards printing
        return None


def _draw_logo(c: canvas.Canvas, x: float, y: float, size: float, logo: ImageReader | None) -> None:
    """The logo, kept in proportion and centred in a `size` square. A lettered badge stands in until a logo file is added."""
    if logo is not None:
        iw, ih = logo.getSize()
        scale = min(size / iw, size / ih)
        w, h = iw * scale, ih * scale
        c.drawImage(logo, x + (size - w) / 2, y + (size - h) / 2, w, h, mask="auto", preserveAspectRatio=True)
        return
    from app.core import brand

    c.saveState()
    c.setFillColor(colors.HexColor(brand.color("#14307a")))
    c.circle(x + size / 2, y + size / 2, size / 2, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", size * 0.8)
    c.drawCentredString(x + size / 2, y + size * 0.3, brand.initials())
    c.restoreState()


def _photo_reader(storage_key: str | None) -> ImageReader | None:
    """The person's stored photo, cropped to the card's portrait shape. None when missing or unreadable."""
    if not storage_key:
        return None
    try:
        from PIL import Image, ImageOps

        from app.core.storage import get_file_path

        path = get_file_path(storage_key)
        if path is None:
            return None
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im = ImageOps.fit(im, PHOTO_PX, method=Image.LANCZOS, centering=(0.5, 0.35))     # keep the face: crop towards the top
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=88)
        buf.seek(0)
        return ImageReader(buf)
    except Exception:  # noqa: BLE001
        return None


def _draw_photo(c: canvas.Canvas, x: float, y: float, w: float, h: float, photo: ImageReader | None) -> None:
    if photo is not None:
        c.drawImage(photo, x, y, w, h)
    else:                                                                       # neutral silhouette
        c.saveState()
        c.setFillColor(colors.HexColor("#e6eaf3"))
        c.rect(x, y, w, h, stroke=0, fill=1)
        c.setFillColor(colors.HexColor("#b4bdd3"))
        c.circle(x + w / 2, y + h * 0.64, w * 0.2, stroke=0, fill=1)
        p = c.beginPath()
        p.moveTo(x + w * 0.14, y)
        p.curveTo(x + w * 0.14, y + h * 0.36, x + w * 0.86, y + h * 0.36, x + w * 0.86, y)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
        c.restoreState()
    c.setStrokeColor(LINE)
    c.setLineWidth(0.6)
    c.rect(x, y, w, h, stroke=1, fill=0)


GOLD = colors.HexColor("#f2b705")


def _words(text: str) -> list[list[tuple[str, bool]]]:
    """'plain **bold**, plain' -> words, each a list of (piece, bold). A comma right after a bold part stays on that word,
    with no space before it. Text without ** (older certificates) is all plain."""
    words: list[list[tuple[str, bool]]] = []
    cur: list[tuple[str, bool]] = []
    for i, part in enumerate(text.split("**")):
        bold = i % 2 == 1
        chunks = part.split(" ")
        for j, chunk in enumerate(chunks):
            if j > 0 and cur:
                words.append(cur)
                cur = []
            if chunk:
                cur.append((chunk, bold))
    if cur:
        words.append(cur)
    return words


def _rich_lines(c: canvas.Canvas, text: str, size: float, width: float, regular: str, bold: str) -> list[list[tuple[list, float]]]:
    lines, line, used = [], [], 0.0
    space = c.stringWidth(" ", regular, size)
    for word in _words(text):
        ww = sum(c.stringWidth(t, bold if b else regular, size) for t, b in word)
        if line and used + space + ww > width:
            lines.append(line)
            line, used = [], 0.0
        used += (space if line else 0) + ww
        line.append((word, ww))
    if line:
        lines.append(line)
    return lines


def _draw_rich(c: canvas.Canvas, lines, x: float, y: float, width: float, size: float, leading: float, regular: str, bold: str) -> float:
    """Justified, except each paragraph's last line. Returns the y below the paragraph."""
    space = c.stringWidth(" ", regular, size)
    for n, line in enumerate(lines):
        gaps = len(line) - 1
        words = sum(w for _, w in line)
        gap = (width - words) / gaps if gaps and n < len(lines) - 1 else space
        cx = x
        for word, ww in line:
            px_ = cx
            for t, b in word:
                font = bold if b else regular
                c.setFont(font, size)
                c.drawString(px_, y, t)
                px_ += c.stringWidth(t, font, size)
            cx += ww + gap
        y -= leading
    return y


def render_certificate_pdf(*, institute: str, kind: str, reference: str, code: str, verify_url: str, paragraphs: list[str], issued_on: date,
                           signatory: str = "Principal", photo_key: str | None = None, show_photo: bool = True) -> bytes:
    """The letterhead certificate (design chosen December 2026): letterhead with the crest, Ref. No. and date, the
    holder's photo at the top right, TO WHOM IT MAY CONCERN, the underlined title, the wording (**bold** parts filled in
    from the record), the QR code with its check code, the Principal's signature and a navy footer."""
    from app.core import brand

    px = 0.75                                     # the design was drawn at 794 x 1123 (A4 at 96 dpi)
    buf = io.BytesIO()
    w, h = A4
    c = canvas.Canvas(buf, pagesize=A4)
    title = TITLES.get(kind, kind)
    c.setTitle(f"{title} {reference}")
    navy = colors.HexColor(brand.color("#13255a"))
    grey, dark = colors.HexColor("#374151"), colors.HexColor("#111827")
    left, right = 56 * px, w - 56 * px
    inner = right - left

    # letterhead
    logo = _logo_reader()
    top = h - 36 * px
    _draw_logo(c, left, top - 96 * px, 96 * px, logo)
    name_up = (institute or brand.name()).upper()
    text_w = inner - 2 * (96 + 22) * px
    size = 18.75
    while size > 11 and c.stringWidth(name_up, "Helvetica-Bold", size) > text_w * 1.9:
        size -= 0.25
    name_lines = _wrap(c, name_up, "Helvetica-Bold", size, text_w)[:2]
    subs = [x for x in (settings.institute_registration_no, brand.address_line(), brand.contact_line()) if x]
    block = len(name_lines) * size * 1.15 + len(subs) * 13 * px * 1.45
    cy = top - 48 * px + block / 2
    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", size)
    for line in name_lines:
        cy -= size
        c.drawCentredString(w / 2, cy, line)
        cy -= size * 0.15
    c.setFillColor(grey)
    c.setFont("Helvetica", 9.75)
    for line in subs:
        cy -= 13 * px * 1.45
        c.drawCentredString(w / 2, cy + 2, _fit(c, line, "Helvetica", 9.75, text_w + 60))
    rule = min(top - 96 * px, cy) - 16 * px
    c.setFillColor(navy)
    c.rect(left, rule - 4 * px, inner, 4 * px, stroke=0, fill=1)
    c.setFillColor(GOLD)
    c.rect(left, rule - 9 * px, inner, 2 * px, stroke=0, fill=1)

    # Ref. No., date and photo
    y = rule - 9 * px - 22 * px
    c.setFillColor(grey)
    c.setFont("Helvetica", 10.5)
    c.drawString(left, y - 10, "Ref. No.")
    c.drawString(left, y - 28, "Dated:")
    c.setFillColor(dark)
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(left + c.stringWidth("Ref. No. ", "Helvetica", 10.5), y - 10, reference)
    c.drawString(left + c.stringWidth("Dated: ", "Helvetica", 10.5), y - 28, f"{issued_on.day} {issued_on:%B %Y}")
    pw, ph = 104 * px, 128 * px
    if show_photo:
        photo = _photo_reader(photo_key)
        c.setStrokeColor(colors.HexColor("#9ca3af"))
        c.setLineWidth(0.75)
        c.rect(right - pw, y - ph, pw, ph, stroke=1, fill=0)
        if photo is not None:
            c.drawImage(photo, right - pw + 3 * px, y - ph + 3 * px, pw - 6 * px, ph - 6 * px)
        else:
            c.setFillColor(colors.HexColor("#9ca3af"))
            c.setFont("Helvetica", 7.5)
            c.drawCentredString(right - pw / 2, y - ph / 2 + 4, "Affix photograph")
            c.drawCentredString(right - pw / 2, y - ph / 2 - 6, "(attested)")
    y -= ph + 6 * px

    # heading
    c.setFillColor(grey)
    c.setFont("Helvetica-Bold", 10.5)
    label = "TO WHOM IT MAY CONCERN"
    c.drawCentredString(w / 2, y - 12, label, charSpace=1.9)
    tsize = 22.5
    while tsize > 14 and c.stringWidth(title, "Times-Bold", tsize) > inner:
        tsize -= 0.5
    ty = y - 12 - 14 * px - tsize
    c.setFillColor(navy)
    c.setFont("Times-Bold", tsize)
    c.drawCentredString(w / 2, ty, title)
    tw = c.stringWidth(title, "Times-Bold", tsize)
    c.setStrokeColor(navy)
    c.setLineWidth(1.5)
    c.line(w / 2 - tw / 2, ty - 6, w / 2 + tw / 2, ty - 6)

    # wording: shrink a little when it is long, so it always ends above the signature
    body_top, body_floor = ty - 6 - 30 * px, 170 * px
    bsize = 13.5
    while True:
        leading = bsize * 1.9
        laid = [_rich_lines(c, p_, bsize, inner, "Times-Roman", "Times-Bold") for p_ in paragraphs]
        need = sum(len(x) for x in laid) * leading + (len(laid) - 1) * 14 * px
        if body_top - need >= body_floor or bsize <= 10:
            break
        bsize -= 0.5
    c.setFillColor(dark)
    by = body_top - bsize
    for lines in laid:
        by = _draw_rich(c, lines, left, by, inner, bsize, leading, "Times-Roman", "Times-Bold") - 14 * px

    # QR code and check code
    fy = 32 * px                                   # footer band height
    base = fy + 26 * px
    _qr(c, verify_url, left, base, 90 * px)
    c.setFont("Helvetica", 9)
    c.setFillColor(colors.HexColor("#4b5563"))
    tx = left + 90 * px + 12 * px
    c.drawString(tx, base + 40, "Check this certificate:")
    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", 9)
    short = verify_url.split("://", 1)[-1].rsplit("/", 1)[0]
    c.drawString(tx, base + 27, _fit(c, short, "Helvetica-Bold", 9, 170))
    c.setFillColor(colors.HexColor("#4b5563"))
    c.setFont("Helvetica", 9)
    c.drawString(tx, base + 14, "Code ")
    c.setFillColor(dark)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(tx + c.stringWidth("Code ", "Helvetica", 9), base + 14, code)

    # the Principal's signature
    sw = 230 * px
    sx = right - sw
    line_y = base + 50
    sp = brand.signature_path()
    if sp is not None:
        try:
            img = ImageReader(str(sp))
            iw, ih = img.getSize()
            sh = min(40.0, sw * ih / iw)
            c.drawImage(img, sx + (sw - sh * iw / ih) / 2, line_y + 2, sh * iw / ih, sh, mask="auto")
        except Exception:  # noqa: BLE001 - a bad signature file must not stop the certificate
            pass
    c.setStrokeColor(dark)
    c.setLineWidth(0.75)
    c.line(sx, line_y, right, line_y)
    c.setFillColor(dark)
    c.setFont("Helvetica-Bold", 11)
    who = settings.institute_signatory_name or ""
    if who:
        c.drawCentredString(sx + sw / 2, line_y - 14, _fit(c, who, "Helvetica-Bold", 11, sw))
    c.setFont("Helvetica", 9.75)
    c.setFillColor(colors.HexColor("#4b5563"))
    c.drawCentredString(sx + sw / 2, line_y - (28 if who else 14), settings.institute_signatory_title or signatory)
    c.setFont("Helvetica", 9)
    c.setFillColor(colors.HexColor("#6b7280"))
    c.drawCentredString(sx + sw / 2, line_y - (41 if who else 27), _fit(c, institute or brand.name(), "Helvetica", 9, sw))

    # footer band
    c.setFillColor(navy)
    c.rect(0, 0, w, fy, stroke=0, fill=1)
    c.setFillColor(colors.HexColor("#dbe3f5"))
    c.setFont("Helvetica", 9)
    c.drawString(left, fy / 2 - 3, settings.document_footer or "Not valid without the institute's seal and the Principal's signature.")
    site = settings.institute_website or short.split("/", 1)[0]
    if site:
        c.drawRightString(right, fy / 2 - 3, site)
    c.showPage()
    c.save()
    return buf.getvalue()


def _card_back(c: canvas.Canvas, x: float, y: float, cw: float, ch: float, back: dict, logo, sig, accent) -> None:
    """The back of a card: the institute's logo (faint, in the middle), numbered instructions, where to return a found
    card, and the signatory."""
    c.setStrokeColor(LINE)
    c.setFillColor(colors.white)
    c.roundRect(x, y, cw, ch, 3 * mm, stroke=1, fill=1)
    size, wy = 26 * mm, y + 19 * mm                                         # the logo, faint, behind the instructions
    _draw_logo(c, x + (cw - size) / 2, wy, size, logo)
    c.saveState()
    c.setFillColor(colors.white)
    c.setFillAlpha(0.86)
    c.rect(x + (cw - size) / 2 - 1, wy - 1, size + 2, size + 2, stroke=0, fill=1)
    c.restoreState()
    # title band
    c.saveState()
    clip = c.beginPath()
    clip.roundRect(x, y, cw, ch, 3 * mm)
    c.clipPath(clip, stroke=0, fill=0)
    c.setFillColor(accent)
    c.rect(x, y + ch - 6.5 * mm, cw, 6.5 * mm, stroke=0, fill=1)
    c.restoreState()
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 7)
    c.drawCentredString(x + cw / 2, y + ch - 4.4 * mm, "INSTRUCTIONS")
    # instructions, numbered, wrapped
    c.setFillColor(INK)
    top, floor = y + ch - 10 * mm, y + 18.5 * mm
    size = 6.6
    lines = []
    for i, text in enumerate(back.get("instructions") or [], 1):
        parts = _wrap(c, text, "Helvetica", size, cw - 10 * mm)
        lines += [(f"{i}.", parts[0])] + [("", p) for p in parts[1:]]
    if len(lines) * 3.2 * mm > top - floor:                                 # many lines: a little smaller
        size = 5.4
        lines = []
        for i, text in enumerate(back.get("instructions") or [], 1):
            parts = _wrap(c, text, "Helvetica", size, cw - 10 * mm)
            lines += [(f"{i}.", parts[0])] + [("", p) for p in parts[1:]]
    step = (3.2 if size > 6 else 2.5) * mm
    yy = top
    for num, text in lines:
        if yy < floor:
            break
        c.setFont("Helvetica-Bold", size)
        c.drawString(x + 3.5 * mm, yy, num)
        c.setFont("Helvetica", size)
        c.drawString(x + 6.5 * mm, yy, _fit(c, text, "Helvetica", size, cw - 10 * mm))
        yy -= step
    # return address + signature
    c.setStrokeColor(LINE)
    c.setLineWidth(0.4)
    c.line(x + 3.5 * mm, y + 16.5 * mm, x + cw - 3.5 * mm, y + 16.5 * mm)
    _draw_logo(c, x + 3.5 * mm, y + 4.5 * mm, 9 * mm, logo)            # the logo (or the lettered badge)
    tx = x + 14 * mm
    tw = cw - (tx - x) - 27 * mm
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 5.6)
    c.drawString(tx, y + 13.3 * mm, "If found, please return to:")
    c.setFillColor(INK)
    c.setFont("Helvetica-Bold", 6.2)
    c.drawString(tx, y + 10.5 * mm, _fit(c, back.get("institute") or "", "Helvetica-Bold", 6.2, tw))
    c.setFont("Helvetica", 5.6)
    row = 7.9
    for part in _wrap(c, back.get("address") or "", "Helvetica", 5.6, tw)[:2]:
        c.drawString(tx, y + row * mm, part)
        row -= 2.4
    contact = "  ".join(v for v in ((f"Ph: {back['phone']}" if back.get("phone") else ""), back.get("website") or "") if v)
    if contact:
        c.drawString(tx, y + row * mm, _fit(c, contact, "Helvetica", 5.6, tw))
    sx = x + cw - 25.5 * mm
    if sig is not None:
        try:
            c.drawImage(sig, sx + 1 * mm, y + 6.6 * mm, 20 * mm, 7 * mm, preserveAspectRatio=True, mask="auto")
        except Exception:  # noqa: BLE001 - a bad signature file must not stop the cards
            pass
    c.line(sx, y + 6 * mm, sx + 22 * mm, y + 6 * mm)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 5.6)
    c.drawCentredString(sx + 11 * mm, y + 3.6 * mm, _fit(c, back.get("signatory") or "Principal", "Helvetica", 5.6, 22 * mm))


def _signature_reader():
    from app.core import brand

    p = brand.signature_path()
    try:
        return ImageReader(str(p)) if p else None
    except Exception:  # noqa: BLE001
        return None


def render_id_cards_pdf(*, institute: str, cards: list[dict], back: dict | None = None) -> bytes:
    """Credit-card sized cards (85.6 x 54 mm), eight to an A4 page, with cut marks.

    Each card: logo + full institute name in the header, photo, name, details, QR code, number and validity.
    Students get a navy header, staff a green one.
    With `back`, every page of fronts is followed by a page of backs placed for double-sided printing (flip on the long
    edge): the back of the card on the left is on the right, so each back lands behind its own front.
    """
    buf = io.BytesIO()
    w, h = A4
    cw, ch = 85.6 * mm, 54 * mm
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle("ID cards")
    from app.core import brand

    logo = _logo_reader()
    words = institute.upper().split()
    half = (len(words) + 1) // 2
    head1, head2 = " ".join(words[:half]), " ".join(words[half:])           # "VERTEX INSTITUTE OF" / "SCIENCE & TECHNOLOGY"
    sig = _signature_reader() if back else None

    def backs(page_cards: list[dict]) -> None:
        c.showPage()
        for j, pc in enumerate(page_cards):
            bx = 14 * mm + (1 - j % 2) * (cw + 6 * mm)                     # mirrored: left front -> right back
            by = h - 14 * mm - ch - (j // 2) * (ch + 6 * mm)
            accent_b = TEAL if pc.get("kind") == "STAFF" else colors.HexColor(brand.color("#14307a"))
            _card_back(c, bx, by, cw, ch, back, logo, sig, accent_b)

    for i, card in enumerate(cards):
        pos = i % 8
        if i and pos == 0:
            if back:
                backs(cards[i - 8:i])
            c.showPage()
        x = 14 * mm + (pos % 2) * (cw + 6 * mm)
        y = h - 14 * mm - ch - (pos // 2) * (ch + 6 * mm)
        staff = card.get("kind") == "STAFF"
        accent = TEAL if staff else colors.HexColor(brand.color("#14307a"))

        c.setStrokeColor(LINE)
        c.setFillColor(colors.white)
        c.roundRect(x, y, cw, ch, 3 * mm, stroke=1, fill=1)

        # header band: logo on a white tile, full institute name
        c.saveState()
        clip = c.beginPath()
        clip.roundRect(x, y, cw, ch, 3 * mm)
        c.clipPath(clip, stroke=0, fill=0)
        c.setFillColor(accent)
        c.rect(x, y + ch - 14 * mm, cw, 14 * mm, stroke=0, fill=1)
        c.restoreState()
        c.setFillColor(colors.white)
        c.roundRect(x + 2.5 * mm, y + ch - 12.5 * mm, 11 * mm, 11 * mm, 1.6 * mm, stroke=0, fill=1)
        _draw_logo(c, x + 3 * mm, y + ch - 12 * mm, 10 * mm, logo)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 8.2)
        c.drawString(x + 16 * mm, y + ch - 6.2 * mm, _fit(c, head1, "Helvetica-Bold", 8.2, cw - 18 * mm))
        c.drawString(x + 16 * mm, y + ch - 10.4 * mm, _fit(c, head2, "Helvetica-Bold", 8.2, cw - 18 * mm))

        # photo
        _draw_photo(c, x + 3.5 * mm, y + 8.5 * mm, 21 * mm, 27 * mm, _photo_reader(card.get("photo_key")))

        # role tag, name, details
        tx, tw = x + 28 * mm, cw - 28 * mm - 20 * mm            # leave the right edge for the QR code
        c.setFillColor(accent)
        c.setFont("Helvetica-Bold", 6.5)
        c.drawString(tx, y + ch - 18 * mm, "FACULTY / STAFF" if staff else "STUDENT")
        c.setFillColor(INK)
        size = 10.5
        while size > 7 and c.stringWidth(card["name"], "Helvetica-Bold", size) > tw + 18 * mm:
            size -= 0.5
        c.setFont("Helvetica-Bold", size)
        c.drawString(tx, y + ch - 22.5 * mm, _fit(c, card["name"], "Helvetica-Bold", size, tw + 18 * mm))
        c.setFillColor(MUTED)
        # "Label : value" rows. Anything not on file prints as N/A, so a missing CNIC or phone is visible rather than a blank.
        offset = 26.6                                                         # mm from the top of the card
        fields = card.get("fields") or [("", ln) for ln in card.get("lines", [])]
        for label, value in fields[:5]:
            text = str(value).strip() if value not in (None, "") and str(value).strip() else "N/A"
            head = f"{label} : " if label else ""
            c.setFont("Helvetica-Bold", 6.8)
            hw = c.stringWidth(head, "Helvetica-Bold", 6.8)
            c.setFillColor(MUTED)
            c.drawString(tx, y + ch - offset * mm, head)
            c.setFillColor(INK)
            vsize = 7.0
            if c.stringWidth(text, "Helvetica", vsize) <= tw - hw:
                c.setFont("Helvetica", vsize)
                c.drawString(tx + hw, y + ch - offset * mm, text)
                offset += 3.9
                continue
            vsize = 6.4                                                       # too long for one line: up to two smaller lines
            parts = _wrap(c, text, "Helvetica", vsize, tw - hw)
            c.setFont("Helvetica", vsize)
            for part in parts[:2]:
                c.drawString(tx + hw, y + ch - offset * mm, _fit(c, part, "Helvetica", vsize, tw - hw))
                offset += 3.2
            offset += 0.7

        # QR + footer
        _qr(c, card["verify_url"], x + cw - 20.5 * mm, y + 8 * mm, 17.5 * mm)
        c.setStrokeColor(LINE)
        c.setLineWidth(0.4)
        c.line(x + 3.5 * mm, y + 6.4 * mm, x + cw - 3.5 * mm, y + 6.4 * mm)
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 6)
        c.drawString(x + 3.5 * mm, y + 3.2 * mm, f"{card['reference']}  \u00b7  " + (f"valid {card['valid_from']} to {card['valid_to']}" if card.get("valid_from") else f"valid to {card['valid_to']}"))
        c.drawRightString(x + cw - 3.5 * mm, y + 3.2 * mm, "Scan to verify")
    if back and cards:
        backs(cards[(len(cards) - 1) // 8 * 8:])
    c.showPage()
    c.save()
    return buf.getvalue()
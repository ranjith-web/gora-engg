"""Builds the quotation .docx on the Gora Engineering Works letterhead."""
import io
import itertools
import re
from decimal import Decimal
from pathlib import Path
from typing import List, Optional

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from app.config import COMPANY

from .schemas import Quotation

ASSETS = Path(__file__).resolve().parents[2] / "assets"
# The company letter pad heading (logo, name, address, contacts and the red band).
LETTERHEAD = ASSETS / "letterhead.jpg"
# The maroon "Website: www.goraengg.com" band at the foot of each page (full paper width).
FOOTER = ASSETS / "footer.png"
# Scanned signature (signature.png or signature.jpg); left blank if neither exists.
SIGNATURE = next((p for p in (ASSETS / "signature.png", ASSETS / "signature.jpg") if p.exists()), None)

BODY_FONT = "Tahoma"  # same font and sizes as the hand-made Word quotations
FONT_SIZE = 8
# Table rows as in the hand-made quotations: exact 8.2pt lines, rows at least 9.2pt tall.
TABLE_LINE_PT = 8.2
TABLE_ROW_PT = 9.2
TITLE_SIZE = 10
CONTENT_WIDTH = Cm(18)


# ---------- formatting helpers ----------

def inr(value: Decimal, grouped: bool = False) -> str:
    """20000 -> '20000.00'; grouped=True -> '1,39,780.00' (Indian grouping)."""
    s = f"{value:.2f}"
    if not grouped:
        return s
    whole, frac = s.split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        head = ",".join(re.findall(r"\d{1,2}", head[::-1]))[::-1]
        whole = f"{head},{tail}"
    return f"{whole}.{frac}"


def dmy(d) -> str:
    return d.strftime("%d-%m-%Y") if d else ""


def color(hex_: str) -> RGBColor:
    return RGBColor.from_string(hex_)


def run(p, text, *, bold=False, underline=False, size=None, font=None, hex_color=None):
    r = p.add_run(text)
    r.bold, r.underline = bold, underline
    if size:
        r.font.size = Pt(size)
    if font:
        r.font.name = font
        r._element.rPr.rFonts.set(qn("w:eastAsia"), font)
    if hex_color:
        r.font.color.rgb = color(hex_color)
    return r


def rich(p, text: str, **kw):
    """Add text where **segments** are bold."""
    for i, part in enumerate(re.split(r"\*\*", text)):
        if part:
            run(p, part, bold=kw.pop("bold", False) or i % 2 == 1, **kw)


def tight(p, before=0, after=0, align=None, indent=None):
    pf = p.paragraph_format
    pf.space_before, pf.space_after, pf.line_spacing = Pt(before), Pt(after), 1.0
    if align is not None:
        p.alignment = align
    if indent is not None:
        pf.left_indent = indent
    return p


def no_borders(table):
    borders = _set(table._tbl.tblPr, "w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _set(borders, f"w:{edge}", **{"w:val": "nil"})


# Child order required by the OOXML schema. Word tolerates any order, but Pages
# and LibreOffice silently ignore out-of-order properties (e.g. cell padding).
_ORDER = {
    "w:tblPr": ["w:tblStyle", "w:tblpPr", "w:tblOverlap", "w:bidiVisual", "w:tblStyleRowBandSize",
                "w:tblStyleColBandSize", "w:tblW", "w:jc", "w:tblCellSpacing", "w:tblInd",
                "w:tblBorders", "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook"],
    "w:tcPr": ["w:cnfStyle", "w:tcW", "w:gridSpan", "w:hMerge", "w:vMerge", "w:tcBorders", "w:shd",
               "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark"],
    "w:tblCellMar": ["w:top", "w:left", "w:start", "w:bottom", "w:right", "w:end"],
    "w:tblBorders": ["w:top", "w:left", "w:start", "w:bottom", "w:right", "w:end", "w:insideH", "w:insideV"],
}


def _set(parent, tag: str, **attrs):
    """Get or create a child element (in schema order) and set its attributes."""
    el = parent.find(qn(tag))
    if el is None:
        el = OxmlElement(tag)
        parent.append(el)
        order = next((o for k, o in _ORDER.items() if parent.tag == qn(k)), None)
        if order and tag in order:
            rank = {qn(t): i for i, t in enumerate(order)}
            for child in sorted(parent, key=lambda c: rank.get(c.tag, len(order))):
                parent.append(child)  # re-appending moves it, giving a stable sort
    for k, v in attrs.items():
        el.set(qn(k), str(v))
    return el


def set_widths(table, widths: List):
    """Fixed column widths that Word, LibreOffice, Pages and Google Docs all respect."""
    table.autofit = False
    tbl = table._tbl
    _set(tbl.tblPr, "w:tblW", **{"w:w": sum(w.twips for w in widths), "w:type": "dxa"})
    _set(tbl.tblPr, "w:tblLayout", **{"w:type": "fixed"})
    for col, w in zip(tbl.tblGrid.findall(qn("w:gridCol")), widths):
        col.set(qn("w:w"), str(w.twips))
    for row in table.rows:
        for cell, w in zip(row.cells, widths):
            cell.width = w


def cell_padding(table, top=0, bottom=0, left=0.12, right=0.12):
    """Cell margins in cm, written explicitly (Pages adds large defaults otherwise)."""
    mar = _set(table._tbl.tblPr, "w:tblCellMar")
    for edge, v in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        _set(mar, f"w:{edge}", **{"w:w": Cm(v).twips, "w:type": "dxa"})


def grid_borders(table, size_eighths: int = 8):
    borders = _set(table._tbl.tblPr, "w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _set(borders, f"w:{edge}", **{"w:val": "single", "w:sz": size_eighths, "w:space": 0, "w:color": "000000"})


def cell_text(cell, text="", *, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, size=None):
    p = cell.paragraphs[0]
    tight(p, align=align)
    p.paragraph_format.line_spacing = Pt(TABLE_LINE_PT)  # a length means "exactly"
    if text:
        run(p, text, bold=bold, size=size)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    return p


def grid_table(doc, rows: int, widths: List):
    t = doc.add_table(rows=rows, cols=len(widths))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_widths(t, widths)
    grid_borders(t, 10)
    cell_padding(t)
    for row in t.rows:
        row.height, row.height_rule = Pt(TABLE_ROW_PT), WD_ROW_HEIGHT_RULE.AT_LEAST
    return t


def paginate(table):
    """When a table runs onto the next page: repeat its heading row there,
    and never split a single row across two pages."""
    for i, row in enumerate(table.rows):
        trPr = row._tr.get_or_add_trPr()
        _set(trPr, "w:cantSplit")
        if i == 0:
            _set(trPr, "w:tblHeader")


# ---------- letterhead ----------

PAGE_TOP_CM = 0.5  # gap above the letterhead picture
LETTERHEAD_W, LETTERHEAD_H = 1826, 301  # pixels of assets/letterhead.jpg


def letterhead_paragraph(p, section, content_top_cm: float):
    """Fill `p` with the full-width letterhead picture, followed by enough space
    that the text below starts `content_top_cm` from the top of the paper.

    The paragraph reaches into the side margins with negative indents; the
    picture's own white space lines the logo up with the 1.5cm text margin.
    """
    full_width_paragraph(p, section)
    height_cm = 21 * LETTERHEAD_H / LETTERHEAD_W
    p.paragraph_format.space_after = Cm(max(0, content_top_cm - PAGE_TOP_CM - height_cm))
    p.add_run().add_picture(str(LETTERHEAD), width=section.page_width)
    return p


FOOTER_H_CM = 0.75  # height of assets/footer.png at full page width
FOOTER_BOTTOM_CM = 0.3  # gap between the band and the paper's bottom edge


def full_width_paragraph(p, section):
    """`p` reaching out to both paper edges (negative indents into the side margins)."""
    tight(p)
    fmt = p.paragraph_format
    fmt.left_indent, fmt.right_indent = -section.left_margin, -section.right_margin
    return p


_pinned_ids = itertools.count(1001)


def pin_picture(run_, path: Path, width, x, y):
    """Add a picture to the run, floating at (x, y) from the page's top-left corner,
    in front of the text. (python-docx only makes inline pictures, so the inline
    one is rebuilt as an anchored one.)"""
    run_.add_picture(str(path), width=width)
    drawing = run_._r.find(qn("w:drawing"))
    inline = drawing[0]
    parts = {child.tag.split("}")[1]: child for child in inline}
    anchor = OxmlElement("wp:anchor")
    for k, v in {"distT": 0, "distB": 0, "distL": 0, "distR": 0, "simplePos": 0, "relativeHeight": 2,
                 "behindDoc": 0, "locked": 1, "layoutInCell": 1, "allowOverlap": 1}.items():
        anchor.set(k, str(v))
    simple = OxmlElement("wp:simplePos")
    simple.set("x", "0")
    simple.set("y", "0")
    anchor.append(simple)
    for tag, offset in (("wp:positionH", x), ("wp:positionV", y)):
        pos = OxmlElement(tag)
        pos.set("relativeFrom", "page")
        off = OxmlElement("wp:posOffset")
        off.text = str(int(offset))
        pos.append(off)
        anchor.append(pos)
    anchor.append(parts["extent"])
    effect = parts.get("effectExtent")
    if effect is None:  # (an lxml element without children is falsy, so no `or` here)
        effect = OxmlElement("wp:effectExtent")
        for k in ("l", "t", "r", "b"):
            effect.set(k, "0")
    anchor.append(effect)
    anchor.append(OxmlElement("wp:wrapNone"))
    for name in ("docPr", "cNvGraphicFramePr", "graphic"):
        if name in parts:
            anchor.append(parts[name])
    parts["docPr"].set("id", str(next(_pinned_ids)))  # unique among the document's pictures
    drawing.replace(inline, anchor)


def letterhead(doc, section, content_top_cm: float):
    """The letter pad heading on every page and the website band at the foot,
    both across the full paper width.

    Word shows header and footer contents faded on screen, so on page 1 (the
    whole quotation, usually) both pictures are in the page body instead: the
    heading at the top of the text and the band pinned to the bottom of the
    page. Pages 2+ get the same pictures from their header and footer (the
    "different first page" setting); the header pushes their text down below it.
    """
    section.top_margin = Cm(PAGE_TOP_CM)
    section.header_distance = Cm(PAGE_TOP_CM)
    section.footer_distance = Cm(FOOTER_BOTTOM_CM)
    section.different_first_page_header_footer = True

    for part in (section.first_page_header, section.first_page_footer):  # page 1: in the body instead
        part.is_linked_to_previous = False
        tight(part.paragraphs[0]).paragraph_format.line_spacing = Pt(1)

    # Pages 2+: the letterhead as an inline picture in the header, which pushes the
    # text down below it in every app; the band pinned to the paper edges in the
    # footer (Apple Pages ignores the negative indents of a full-width footer paragraph).
    header = section.header
    header.is_linked_to_previous = False
    letterhead_paragraph(header.paragraphs[0], section, content_top_cm)

    footer = section.footer
    footer.is_linked_to_previous = False
    fp = tight(footer.paragraphs[0])
    fp.paragraph_format.line_spacing = Pt(1)
    band_top = section.page_height - Cm(FOOTER_BOTTOM_CM + FOOTER_H_CM)
    pin_picture(fp.add_run(), FOOTER, section.page_width, 0, band_top)

    top = letterhead_paragraph(doc.add_paragraph(), section, content_top_cm)
    pin_picture(top.add_run(), FOOTER, section.page_width, 0, band_top)


# ---------- terms + signature, right after the items ----------

def keep_together(table):
    """Keep the whole table on one page: no row splits, and every row stays with
    the next, so if it doesn't fit it moves to the next page as one block."""
    rows = table.rows
    for ri, row in enumerate(rows):
        _set(row._tr.get_or_add_trPr(), "w:cantSplit")
        if ri < len(rows) - 1:
            for cell in row.cells:
                for p in cell.paragraphs:
                    p.paragraph_format.keep_with_next = True


def closing_block(doc, q: Quotation, signature: Optional[Path]):
    """Terms & conditions, note and signature as one borderless 2-column table
    (merged rows for the full-width lines, no nesting), just below the items."""
    terms = [("Delivery", q.terms.delivery), ("Payment", q.terms.payment), ("GST", q.terms.gst)]
    t = doc.add_table(rows=len(terms) + 3, cols=2)
    no_borders(t)
    set_widths(t, [Cm(3.2), Cm(14.8)])
    cell_padding(t, left=0)

    title = t.cell(0, 0).merge(t.cell(0, 1))
    run(tight(title.paragraphs[0], before=10, after=2), "TERMS AND CONDITIONS:", bold=True)

    for i, (label, value) in enumerate(terms, 1):
        cell_text(t.cell(i, 0), label).paragraph_format.left_indent = Cm(0.4)
        rich(cell_text(t.cell(i, 1)), f": {value}")
        for c in (t.cell(i, 0), t.cell(i, 1)):
            c.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.TOP
            c.paragraphs[0].paragraph_format.space_after = Pt(2)

    note = t.cell(len(terms) + 1, 0).merge(t.cell(len(terms) + 1, 1))
    if q.note:
        run(tight(note.paragraphs[0], indent=Cm(2)), f"NOTE: {q.note}", bold=True)

    sign = t.cell(len(terms) + 2, 0).merge(t.cell(len(terms) + 2, 1))
    run(tight(sign.paragraphs[0], before=8), "Thanks & Regards,")
    run(tight(sign.add_paragraph()), COMPANY["name"], bold=True)
    sig = tight(sign.add_paragraph(), before=2, after=2)
    if signature and signature.exists():
        sig.add_run().add_picture(str(signature), height=Cm(1.2))
    else:
        sig.paragraph_format.space_before = Pt(30)
    run(tight(sign.add_paragraph()), COMPANY["signatory"], bold=True, underline=True)
    keep_together(t)


def end_paragraph(doc):
    """The paragraph Word needs after the last table, made 1pt tall and hidden,
    so it can never spill onto an empty extra page when the table ends at the
    bottom of a page."""
    p = tight(doc.add_paragraph())
    p.paragraph_format.line_spacing = Pt(1)  # a length means "exactly"
    rpr = OxmlElement("w:rPr")  # formatting of the paragraph mark (last in pPr)
    p._p.get_or_add_pPr().append(rpr)
    rpr.append(OxmlElement("w:vanish"))
    for tag in ("w:sz", "w:szCs"):
        el = OxmlElement(tag)
        el.set(qn("w:val"), "2")  # 1pt
        rpr.append(el)


# ---------- page layout ----------

TOP_MARGIN_CM = 4.5  # where the text starts on each page, below the letterhead
BOTTOM_MARGIN_CM = 1.2  # just clears the website band at the foot


# ---------- body ----------

def build_quotation_docx(q: Quotation, signature: Optional[Path] = SIGNATURE) -> bytes:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = BODY_FONT
    style.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    style.font.size = Pt(FONT_SIZE)

    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(1.5)
    sec.top_margin, sec.bottom_margin = Cm(TOP_MARGIN_CM), Cm(BOTTOM_MARGIN_CM)
    if q.letterhead:
        letterhead(doc, sec, TOP_MARGIN_CM)
    # Without it the same space stays blank, so the text lands below the heading
    # when printed on pre-printed letter pad paper.
    if not q.signature:
        signature = None  # leaves room to sign by hand

    indent = Cm(1)

    run(tight(doc.add_paragraph(), before=4, align=WD_ALIGN_PARAGRAPH.CENTER),
        "QUOTATION", bold=True, underline=True, size=TITLE_SIZE)
    run(tight(doc.add_paragraph(), after=2, align=WD_ALIGN_PARAGRAPH.RIGHT), dmy(q.date))

    run(tight(doc.add_paragraph()), "To")
    run(tight(doc.add_paragraph(), before=2, indent=indent), q.to.name, bold=True)
    if q.to.address:
        run(tight(doc.add_paragraph(), indent=indent), q.to.address)
    run(tight(doc.add_paragraph(), indent=indent), "Sir,", bold=True)
    run(tight(doc.add_paragraph(), before=2, after=2, indent=Cm(2.5)),
        f"SUB: {q.subject}", bold=True, underline=True)

    if q.drums:
        widths = [Cm(1.7), Cm(4.3), Cm(3.4), Cm(2.8), Cm(5.8)]
        t = grid_table(doc, 1 + len(q.drums), widths)
        for c, h in zip(t.rows[0].cells, ["SL.No", "DRUM CODE", "DRUM SIZE", "DRUM No.", "PO No. & DATE"]):
            cell_text(c, h, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
        for i, d in enumerate(q.drums, 1):
            po = "    &    ".join(x for x in [d.po_no, dmy(d.po_date)] if x)
            for c, v in zip(t.rows[i].cells, [str(i), d.code, d.size, d.number, po]):
                cell_text(c, v, align=WD_ALIGN_PARAGRAPH.CENTER)
                c.paragraphs[0].paragraph_format.space_before = Pt(4)

    if q.intro:
        run(tight(doc.add_paragraph(), before=2, after=4), q.intro)

    widths = [Cm(2.0), Cm(13.0), Cm(3.0)]
    for si, s in enumerate(q.sections):
        last = si == len(q.sections) - 1
        title = tight(doc.add_paragraph(), before=6 if si else 0, after=0)
        title.paragraph_format.keep_with_next = True
        run(title, s.title.upper(), bold=True, underline=si > 0)
        t = grid_table(doc, 1 + len(s.items) + (1 if last else 0), widths)
        paginate(t)
        for c, h in zip(t.rows[0].cells, ["SL.No.", "DESCRIPTION", "AMOUNT"]):
            cell_text(c, h, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)
        for i, item in enumerate(s.items, 1):
            r = t.rows[i].cells
            cell_text(r[0], str(i), align=WD_ALIGN_PARAGRAPH.CENTER)
            cell_text(r[1], item.description).paragraph_format.left_indent = Cm(0.15)
            cell_text(r[2], inr(item.amount), align=WD_ALIGN_PARAGRAPH.CENTER)
        if last:
            r = t.rows[-1].cells
            cell_text(r[0])
            cell_text(r[1], "TOTAL", bold=True, align=WD_ALIGN_PARAGRAPH.RIGHT)
            cell_text(r[2], inr(q.total, grouped=True), bold=True, align=WD_ALIGN_PARAGRAPH.CENTER)

    closing_block(doc, q, signature)
    end_paragraph(doc)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()

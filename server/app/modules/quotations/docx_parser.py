"""Read an existing quotation .docx back into quotation data, so it can be
edited and re-generated.

Works on quotations made by this app and on the older hand-made Word
quotations with the same layout. It is a best-effort reader: anything it
can't make sense of is reported in `warnings` instead of failing.
"""
import io
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

Block = Union[Paragraph, Table]

DATE_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})\b")
TERM_RE = re.compile(r"^\s*(delivery|payment|gst)\s*[:\t]\s*:?\s*(.*)$", re.I | re.S)


class NotAQuotation(ValueError):
    pass


# ---------- low-level helpers ----------

def _blocks(doc) -> Iterator[Block]:
    """Body paragraphs and tables in document order."""
    for el in doc.element.body.iterchildren():
        if el.tag.endswith("}p"):
            yield Paragraph(el, doc)
        elif el.tag.endswith("}tbl"):
            yield Table(el, doc)


def _row_cells(row) -> List:
    """Cells of a row with horizontally merged cells counted once."""
    out, prev = [], None
    for c in row.cells:
        if c._tc is not prev:
            out.append(c)
        prev = c._tc
    return out


def _clean(s: str) -> str:
    return re.sub(r"[ \t ]+", " ", s).strip()


def _rich(paragraph: Paragraph) -> str:
    """Paragraph text with bold runs wrapped in **…** (the format the generator reads)."""
    parts: List[Tuple[str, bool]] = []
    for r in paragraph.runs:
        if not r.text:
            continue
        bold = bool(r.bold)
        if parts and parts[-1][1] == bold:
            parts[-1] = (parts[-1][0] + r.text, bold)
        else:
            parts.append((r.text, bold))
    text = ""
    for t, bold in parts:
        if bold and t.strip():
            lead, core, trail = re.match(r"^(\s*)(.*?)(\s*)$", t, re.S).groups()
            text += f"{lead}**{core}**{trail}"
        else:
            text += t
    return _clean(text.replace("****", ""))


def _parse_date(s: str) -> Optional[date]:
    m = DATE_RE.search(s or "")
    if not m:
        return None
    d, mth, y = (int(x) for x in m.groups())
    if y < 100:
        y += 2000
    try:
        return date(y, mth, d)
    except ValueError:
        return None


def _amount(s: str) -> Optional[Decimal]:
    s = re.sub(r"[₹,\s]|rs\.?|/-", "", (s or "").lower())
    try:
        return Decimal(s) if s else None
    except InvalidOperation:
        return None


# ---------- document model ----------

class _Line:
    """A paragraph, or one row of a non-data table, as a line of text."""

    def __init__(self, text: str, rich: str):
        self.text, self.rich = _clean(text), rich

    def __repr__(self):
        return f"Line({self.text!r})"


def _header(table: Table) -> List[str]:
    return [_clean(c.text).upper() for c in _row_cells(table.rows[0])] if table.rows else []


def _kind(table: Table) -> str:
    h = " ".join(_header(table))
    if "DRUM CODE" in h or ("DRUM" in h and "PO" in h):
        return "drums"
    if "DESCRIPTION" in h and "AMOUNT" in h:
        return "items"
    return "other"


def _sequence(doc) -> List[Union[_Line, Tuple[str, Table]]]:
    seq: List[Union[_Line, Tuple[str, Table]]] = []
    for b in _blocks(doc):
        if isinstance(b, Paragraph):
            if b.text.strip():
                seq.append(_Line(b.text, _rich(b)))
            continue
        kind = _kind(b)
        if kind != "other":
            seq.append((kind, b))
            continue
        # Layout tables (e.g. terms & signature): read their text as lines.
        for row in b.rows:
            cells = _row_cells(row)
            paras = [p for c in cells for p in c.paragraphs]
            if len(cells) > 1 and all(len(c.paragraphs) == 1 for c in cells):
                text = "\t".join(c.text for c in cells)
                rich = "\t".join(_rich(c.paragraphs[0]) for c in cells)
                if text.strip():
                    seq.append(_Line(text, rich))
            else:
                seq.extend(_Line(p.text, _rich(p)) for p in paras if p.text.strip())
    return seq


# ---------- section readers ----------

def _read_drums(table: Table, warnings: List[str]) -> List[Dict[str, Any]]:
    drums = []
    for row in table.rows[1:]:
        cells = [_clean(c.text) for c in _row_cells(row)]
        if len(cells) < 5 or not any(cells[1:]):
            continue
        po_text = " ".join(cells[4:])  # PO no. and date may be one cell or two
        po_no, _, rest = po_text.partition("&")
        po_date = _parse_date(rest) or _parse_date(po_text)
        if not po_date and rest.strip():
            warnings.append(f"Could not read the PO date “{rest.strip()}”.")
        drums.append({
            "code": cells[1], "size": cells[2], "number": cells[3],
            "poNo": _clean(DATE_RE.sub("", po_no)) if not rest else _clean(po_no),
            "poDate": po_date.isoformat() if po_date else None,
        })
    return drums


def _grid_cells(row) -> List[Tuple[int, int, str]]:
    """(first grid column, last grid column, text) for each real cell in a row.

    Uses the table grid, so a column that is merged in the header row but split
    in a data row (or the other way round) still lines up correctly.
    """
    col = row._tr.grid_before
    out = []
    for tc in row._tr.tc_lst:
        span = tc.grid_span
        text = _clean(" ".join("".join(p.xpath(".//w:t/text()")) for p in tc.p_lst))
        out.append((col, col + span - 1, text))
        col += span
    return out


def _column_ranges(table: Table) -> Dict[str, Tuple[int, int]]:
    ranges = {}
    for first, last, text in _grid_cells(table.rows[0]):
        h = text.upper()
        if "DESCRIPTION" in h:
            ranges["desc"] = (first, last)
        elif "AMOUNT" in h or "RATE" in h:
            ranges["amount"] = (first, last)
        elif "SL" in h or "NO" in h:
            ranges["sl"] = (first, last)
    return ranges


def _in(rng: Tuple[int, int], first: int, last: int) -> bool:
    return first <= rng[1] and last >= rng[0]  # the cell overlaps the column range


def _read_items(table: Table, title: str, warnings: List[str]) -> Tuple[List[Dict[str, Any]], Optional[Decimal]]:
    """Items of one DESCRIPTION/AMOUNT table, plus the TOTAL printed in it (if any)."""
    ranges = _column_ranges(table)
    n_cols = len(table.columns)
    desc_rng = ranges.get("desc", (1, max(1, n_cols - 2)))
    amt_rng = ranges.get("amount", (n_cols - 1, n_cols - 1))
    sl_rng = ranges.get("sl", (0, 0))
    items, printed_total = [], None
    for row in table.rows[1:]:
        cells = _grid_cells(row)
        desc_parts: List[str] = []
        for first, last, text in cells:
            if text and _in(desc_rng, first, last) and not _in(amt_rng, first, last) and text not in desc_parts:
                desc_parts.append(text)
        desc = _clean(" ".join(desc_parts))
        amount = next((a for f, l, t in cells if _in(amt_rng, f, l) for a in [_amount(t)] if a is not None), None)
        if amount is None:
            # Fallback: the right-most number in the row that isn't the serial number.
            amount = next((a for f, l, t in reversed(cells) if not _in(sl_rng, f, l) for a in [_amount(t)] if a is not None), None)

        label = desc.upper().rstrip(":")
        if label in ("TOTAL", "GRAND TOTAL", "SUB TOTAL", "SUBTOTAL"):
            if label in ("TOTAL", "GRAND TOTAL"):
                printed_total = amount
            continue
        if not desc:
            continue  # blank spacer rows
        if amount is None:
            warnings.append(f"{title or 'Items'}: no amount for “{desc}” — please check it.")
        items.append({"description": desc, "amount": str(amount) if amount is not None else ""})
    return items, printed_total


# ---------- main entry ----------

def parse_quotation_docx(data: bytes) -> Dict[str, Any]:
    try:
        doc = Document(io.BytesIO(data))
    except Exception as e:  # not a .docx / corrupted
        raise NotAQuotation("This file could not be opened as a Word (.docx) document.") from e

    seq = _sequence(doc)
    warnings: List[str] = []
    q: Dict[str, Any] = {"to": {"name": "", "address": ""}, "subject": "", "drums": [], "sections": []}

    lines = [x for x in seq if isinstance(x, _Line)]
    texts = [x.text for x in lines]
    low = [t.lower().rstrip(",:") for t in texts]

    # Date: first date-looking line before "To".
    to_i = low.index("to") if "to" in low else None
    for t in texts[: to_i if to_i is not None else 5]:
        d = _parse_date(t)
        if d:
            q["date"] = d.isoformat()
            break

    # Recipient: lines between "To" and "Sir," (first line is the name).
    if to_i is not None:
        end = next((i for i in range(to_i + 1, len(low)) if low[i] in ("sir", "dear sir", "sirs", "madam") or low[i].startswith("sub")), len(low))
        block = texts[to_i + 1:end]
        if block:
            q["to"] = {"name": block[0], "address": " ".join(block[1:])}
    if not q["to"]["name"]:
        warnings.append("Could not find the customer (the “To” block).")

    # Subject.
    for t in texts:
        m = re.match(r"^\s*sub(?:ject)?\s*[:.-]\s*(.+)$", t, re.I)
        if m:
            q["subject"] = _clean(m.group(1))
            break

    # Walk the sequence for tables, section titles, intro, terms and note.
    terms: Dict[str, str] = {}
    intro: List[str] = []
    printed_total: Optional[Decimal] = None
    after_subject = False
    pending_title = ""
    for i, x in enumerate(seq):
        if isinstance(x, tuple):
            kind, table = x
            if kind == "drums":
                q["drums"] += _read_drums(table, warnings)
            else:
                items, total = _read_items(table, pending_title, warnings)
                if total is not None:
                    printed_total = total
                if items:
                    q["sections"].append({"title": pending_title or f"SECTION {len(q['sections']) + 1}", "items": items})
            pending_title = ""
            continue

        t = x.text
        m = TERM_RE.match(x.rich.replace("\t", " ")) or TERM_RE.match(t)
        if m:
            value = TERM_RE.match(x.rich.replace("\t", " "))
            terms[m.group(1).lower()] = _clean((value or m).group(2)).lstrip(": ").strip()
            continue
        if re.match(r"^\s*note\s*:", t, re.I):
            q["note"] = _clean(re.sub(r"^\s*note\s*:\s*", "", t, flags=re.I))
            continue
        if re.match(r"^\s*sub(?:ject)?\s*[:.-]", t, re.I):
            after_subject = True
            continue

        nxt = seq[i + 1] if i + 1 < len(seq) else None
        if isinstance(nxt, tuple) and nxt[0] == "items":
            pending_title = t.rstrip(":")
        elif after_subject and not q["sections"] and len(t) > 25:
            intro.append(t)

    if intro:
        q["intro"] = " ".join(intro)
    if terms:
        q["terms"] = terms

    if not q["sections"]:
        raise NotAQuotation(
            "No item tables were found. The file should have tables with “DESCRIPTION” and “AMOUNT” columns."
        )
    # Cross-check: the items we read should add up to the TOTAL printed in the file.
    read_total = sum((_amount(i["amount"]) or Decimal(0) for sec in q["sections"] for i in sec["items"]), Decimal(0))
    if printed_total is not None and read_total != printed_total:
        warnings.append(
            f"The items add up to {read_total:.2f}, but the file's TOTAL says {printed_total:.2f} — please check the amounts."
        )
    return {"quotation": q, "warnings": warnings}

import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response

from .docx_builder import build_quotation_docx
from .docx_parser import NotAQuotation, parse_quotation_docx
from .schemas import Quotation

router = APIRouter()
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOCX_RESPONSE = {200: {"content": {DOCX_MIME: {}}, "description": "The quotation as a Word file"}}


IST = timezone(timedelta(hours=5, minutes=30))  # the server's clock is UTC


def _filename_part(text: str, limit: int = 60) -> str:
    """Text made safe for a file name on Windows and Mac (and for an HTTP header).
    Inch marks become '' as in the hand-made file names: 20” -> 20''."""
    text = re.sub(r'[”“"]', "''", text or "").replace("’", "'").replace("‘", "'")
    text = re.sub(r"[\\/:*?<>|\x00-\x1f]", " ", text)
    text = text.encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text).strip(" .")[:limit].strip(" .")


def _customer_code(q: Quotation) -> str:
    """The customer's short name, e.g. MRF-TVT; else made from the name ("M/s. MRF LTD.," -> MRF)."""
    if q.customer_code:
        return q.customer_code
    words = re.sub(r"(?i)\bm/s\.?|\b(ltd|limited|pvt|private|co|company|inc)\b\.?|[.,]", " ", q.to.name).split()
    return " ".join(words)


def _filename(q: Quotation) -> str:
    """Named like the hand-made quotations:
    Gora 20''- Quotation MRF-TVT-574-15_ 2200097852-29-11-2026_19-05-with letter pad.docx
    (drum size, customer code, drum number, PO number from the first drum, then the
    date and time of download in Indian time; a file name can't contain ':')."""
    drum = q.drums[0] if q.drums else None
    size = _filename_part(drum.size if drum else "")
    ref = "-".join(p for p in (_filename_part(_customer_code(q)), _filename_part(drum.number if drum else "")) if p)
    po = _filename_part(drum.po_no if drum else "")
    if po:
        ref = f"{ref}_ {po}" if ref else po
    head = f"Gora {size}- Quotation" if size else "Gora - Quotation"
    stamp = datetime.now(IST).strftime("%d-%m-%Y_%H-%M")
    pad = "with letter pad" if q.letterhead else "without letter pad"
    return f"{head} {ref}-{stamp}-{pad}.docx" if ref else f"{head}-{stamp}-{pad}.docx"


def _docx_response(q: Quotation) -> Response:
    filename = _filename(q)
    return Response(
        content=build_quotation_docx(q),
        media_type=DOCX_MIME,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            # Lets the React app (a different origin in production) read the filename.
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.post("/docx", response_class=Response, responses=DOCX_RESPONSE)
def download_quotation_docx(q: Quotation):
    """Generate the quotation and download it as .docx.

    Set `letterhead` / `signature` to false to leave out the letterhead or the scanned
    signature, keeping their space blank for pre-printed letter pad paper and a hand signature.
    """
    return _docx_response(q)


@router.get("/docx/sample", response_class=Response, responses=DOCX_RESPONSE)
def download_sample_quotation_docx():
    """Open this URL in the browser to download a sample quotation (for checking the layout)."""
    return _docx_response(Quotation(**Quotation.model_config["json_schema_extra"]["example"]))


MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@router.post("/parse")
async def parse_existing_quotation(file: UploadFile = File(..., description="An existing quotation (.docx)")):
    """Read an existing quotation .docx and return its details, ready to edit.

    Returns `{"quotation": {...}, "warnings": [...]}`; `quotation` has the same
    fields as the body of `POST /docx`.
    """
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, "Please upload a Word .docx file. (For an old .doc file, open it in Word and Save As .docx.)")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is too large (max 10 MB).")
    try:
        return parse_quotation_docx(data)
    except NotAQuotation as e:
        raise HTTPException(422, str(e))

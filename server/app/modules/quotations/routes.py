import re

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response

from .docx_builder import build_quotation_docx
from .docx_parser import NotAQuotation, parse_quotation_docx
from .schemas import Quotation

router = APIRouter()
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOCX_RESPONSE = {200: {"content": {DOCX_MIME: {}}, "description": "The quotation as a Word file"}}


def _docx_response(q: Quotation) -> Response:
    customer = re.sub(r"[^A-Za-z0-9]+", "_", q.to.name).strip("_") or "Customer"
    filename = f"Quotation_{customer}_{q.date:%d-%m-%Y}.docx"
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

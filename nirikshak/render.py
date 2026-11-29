"""Evidence rendering.

An observation is only useful if the officer can see the thing it points at.
Given a SourceRef, this module returns the page image with the cited region
boxed, or -- when the reference is to a table cell -- a zoomed crop of that
cell with its row still visible for context.

Everything is deterministic: same reference, same pixels.
"""

from __future__ import annotations

import io
from typing import Optional

import pymupdf
from PIL import Image, ImageDraw

from .models import SourceRef
from .ingest.loader import DocumentSet, Document


HIGHLIGHT = (255, 214, 0)      # amber fill
BORDER = (200, 30, 30)         # red outline
DIM = (255, 255, 255, 110)     # wash over the rest of the page


def resolve_doc(ds: DocumentSet, ref: SourceRef) -> Optional[Document]:
    """Find the document a reference points into."""
    doc = ds.by_name(ref.doc_name)
    if doc is not None:
        return doc
    # fall back to doc_id when the display name has drifted
    for d in ds:
        if d.doc_id == ref.doc_id:
            return d
    return None


def _page_image(path: str, page_no: int, dpi: int) -> tuple[Image.Image, float]:
    pdf = pymupdf.open(path)
    try:
        page = pdf[page_no - 1]
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        pdf.close()
    return img, dpi / 72.0


_WORD = None


def _quote_bbox(path: str, page_no: int, quote: str):
    """Locate a verbatim quote on a page and return its rectangle.

    Table references carry a cell bbox from extraction. Text references (a
    clause, a cited code, a stated length) do not, so the quote is located
    here instead. Progressively shorter prefixes are tried because the quote
    may have been assembled across a line break.
    """
    if not quote:
        return None
    import re
    pdf = pymupdf.open(path)
    try:
        page = pdf[page_no - 1]
        text = quote.strip()
        candidates = []
        # whole quote, then shrinking word prefixes
        words = text.split()
        for n in (len(words), 12, 10, 8, 6, 4, 3):
            if 0 < n <= len(words):
                candidates.append(" ".join(words[:n]))
        # the most distinctive single token (usually the number or the code)
        tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9:.+\-]{3,}", text)
        if tokens:
            candidates.append(max(tokens, key=len))
        for cand in candidates:
            if len(cand) < 4:
                continue
            try:
                hits = page.search_for(cand)
            except Exception:
                hits = []
            if hits:
                r = hits[0]
                return (r.x0, r.y0, r.x1, r.y1)
        return None
    finally:
        pdf.close()


def _bbox_for(doc, ref: SourceRef):
    """Cell bbox if the reference has one, else locate its quote on the page."""
    if ref.bbox:
        return ref.bbox
    if ref.page and ref.quote:
        return _quote_bbox(doc.path, ref.page, ref.quote)
    return None


def page_with_highlight(
    ds: DocumentSet,
    ref: SourceRef,
    *,
    dpi: int = 150,
    pad: float = 4.0,
    dim: bool = True,
) -> Optional[Image.Image]:
    """Render ``ref.page`` with ``ref.bbox`` boxed.

    ``bbox`` is in PDF points; it is scaled by dpi/72 to pixels.
    """
    doc = resolve_doc(ds, ref)
    if doc is None or not ref.page:
        return None
    try:
        img, scale = _page_image(doc.path, ref.page, dpi)
    except Exception:
        return None

    if not ref.bbox:
        bbox = _bbox_for(doc, ref)
    else:
        bbox = ref.bbox

    if not bbox:
        return img

    x0, y0, x1, y1 = bbox
    box = (
        max(0, int((x0 - pad) * scale)),
        max(0, int((y0 - pad) * scale)),
        min(img.width, int((x1 + pad) * scale)),
        min(img.height, int((y1 + pad) * scale)),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        return img

    if dim:
        # wash the page so the cited region is the only thing that reads
        overlay = Image.new("RGB", img.size, (255, 255, 255))
        mask = Image.new("L", img.size, 150)
        mdraw = ImageDraw.Draw(mask)
        mdraw.rectangle(box, fill=0)
        img = Image.composite(overlay, img, mask)

    # translucent amber fill inside the box
    fill = Image.new("RGBA", img.size, (0, 0, 0, 0))
    fdraw = ImageDraw.Draw(fill)
    fdraw.rectangle(box, fill=HIGHLIGHT + (90,))
    img = Image.alpha_composite(img.convert("RGBA"), fill).convert("RGB")

    draw = ImageDraw.Draw(img)
    draw.rectangle(box, outline=BORDER, width=max(2, dpi // 55))
    return img


def crop_with_context(
    ds: DocumentSet,
    ref: SourceRef,
    *,
    dpi: int = 300,
    margin_x: float = 40.0,
    margin_y: float = 26.0,
) -> Optional[Image.Image]:
    """A zoomed crop around the cited region, keeping surrounding context."""
    doc = resolve_doc(ds, ref)
    if doc is None or not ref.page:
        return None
    bbox = _bbox_for(doc, ref)
    if not bbox:
        return None
    try:
        img, scale = _page_image(doc.path, ref.page, dpi)
    except Exception:
        return None

    x0, y0, x1, y1 = bbox
    box = (
        max(0, int((x0 - margin_x) * scale)),
        max(0, int((y0 - margin_y) * scale)),
        min(img.width, int((x1 + margin_x) * scale)),
        min(img.height, int((y1 + margin_y) * scale)),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        return None
    crop = img.crop(box).convert("RGBA")

    draw = ImageDraw.Draw(crop)
    inner = (
        int((x0 - box[0] / scale) * scale),
        int((y0 - box[1] / scale) * scale),
        int((x1 - box[0] / scale) * scale),
        int((y1 - box[1] / scale) * scale),
    )
    draw.rectangle(inner, outline=BORDER, width=max(3, dpi // 70))
    return crop.convert("RGB")


def png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()

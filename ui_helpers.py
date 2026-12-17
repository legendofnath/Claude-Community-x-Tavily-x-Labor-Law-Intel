"""Small UI helpers kept out of app.py so they can be tested without running Streamlit."""
import io


def first_page_png(data, scale=1.6):
    """PNG bytes of page 1 of a PDF, or None if this isn't a PDF or pypdfium2 isn't installed."""
    if not data or b"%PDF" not in data[:1024]:
        return None
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    try:
        pdf = pdfium.PdfDocument(data)
        if len(pdf) == 0:
            return None
        img = pdf[0].render(scale=scale).to_pil()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def map_pick(hit, current, last_hit, valid_codes):
    """New state code for a map click, or None. Only a fresh click on a different state changes the pick."""
    if not hit or hit not in valid_codes or hit == last_hit:
        return None
    new = "US-" + hit
    return new if new != current else None

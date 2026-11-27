"""T-049 (სალომე, 2026-11-27): QC კომენტარის ციტატის დამატებისას „გადახედვის“ ბლოკი აღარ ჩნდება.

უცვლელი რჩება: „ციტატა“ ღილაკი, მონიშვნა/მოხსნა („> “), შენახვა და ჩვენება (templating.qc_text → span.cq).
JS-ის ძრავა ტესტებში არ არის — ტესტი app.js-ის data-quote ბლოკის ტექსტს ამოწმებს. გამოგონილი მონაცემი.
"""
from pathlib import Path

from app.templating import qc_text

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "app/static/js/app.js").read_text(encoding="utf-8")
CSS = (ROOT / "app/static/css/app.css").read_text(encoding="utf-8")


def _quote_block() -> str:
    start = JS.index("textarea[data-quote]")
    return JS[start:JS.index("[data-mc-more]", start)]


def test_no_preview_element():
    block = _quote_block()
    assert "cq-preview" not in block
    assert "function preview" not in block
    assert "cq-preview" not in JS and "cq-preview" not in CSS


def test_quote_button_and_toggle_kept():
    block = _quote_block()
    assert "cq-btn" in block and "cq-bar" in block
    assert "setRangeText(out, a, z, 'select')" in block                # მონიშვნა → „> “ / ხელახლა → მოხსნა
    assert "P + l" in block and "l.slice(P.length)" in block
    assert "dispatchEvent(new Event('input'" in block                  # classify და სხვა მსმენელები უცვლელად


def test_saved_display_unchanged():
    assert str(qc_text("ტექსტი\n> ფრაზა")) == 'ტექსტი<span class="cq">ფრაზა</span>'

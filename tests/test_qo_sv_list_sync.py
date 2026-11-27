"""T-049 (Codex NO-GO 4565d37): ამზომველების სია (#qo-sv-list) ყოველთვის მიმდინარე არჩევანს ასახავს.

სცენარი: არჩევანის შეცვლა → OK (სია განახლდა, „შეუნახავი“) → ისევ გახსნა → შენახულ არჩევანზე დაბრუნება → OK.
ძველი კოდი სიას მხოლოდ changed=true-ზე ანახლებდა, ამიტომ ამ ბოლო ნაბიჯზე სია შეცვლილს აჩვენებდა, ნიშანი კი ქრებოდა.
JS-ის ძრავა ტესტებში არ არის — ტესტი sync()-ის ტექსტს ამოწმებს; ბრაუზერში იგივე სცენარი T-049 Preview-ის სქრინებშია.
"""
import re
from pathlib import Path

JS = (Path(__file__).resolve().parent.parent / "app/static/js/app.js").read_text(encoding="utf-8")


def _qo_block() -> str:
    start = JS.index("getElementById('qo-sv-list')")
    return JS[start:JS.index("form[data-qo-guard]", start)]


def _sync_body() -> str:
    block = _qo_block()
    s = block.index("function sync()")
    return block[s:block.index("document.querySelectorAll('[data-open-dialog", s)]


def test_list_not_gated_on_changed():
    body = _sync_body()
    assert not re.search(r"if\s*\(\s*changed\s*\)\s*\{\s*list\.textContent", body)
    assert "list.textContent = ''" in body


def test_restore_to_saved_shows_server_list():
    block, body = _qo_block(), _sync_body()
    assert "const savedView = Array.from(list.childNodes)" in block      # სერვერის სია ინახება init-ზე
    assert re.search(r"if\s*\(\s*!changed\s*\)\s*list\.replaceChildren\.apply\(list,\s*savedView", body)
    assert "mark.hidden = !changed" in body


def test_sync_runs_after_ok_and_cancel():
    block = _qo_block()
    close = block[block.index("dlg.addEventListener('close'"):]
    assert close.index("snap = null") < close.index("sync();")           # OK-ზეც და გაუქმებაზეც

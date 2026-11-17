# -*- coding: utf-8 -*-
"""
QC ოქმების დუბლიკატების აუდიტი — **მხოლოდ კითხვა** (2026-11-17). არაფერი იშლება და არ ერთიანდება.

    $env:QCP_PERF_DB_URL = "<აპლიკაციის URL — perf_indexes.py-ის ინსტრუქციით, ეკრანზე არ იბეჭდება>"
    python -I scripts\\qc_duplicates_audit.py "$env:USERPROFILE\\Desktop\\qc-duplicates.xlsx"

კავშირი — perf_indexes.py-ის წესით (default_transaction_read_only=on, timeout-ები). ერთი მოთხოვნა: ოქმის ვიწრო სვეტები
(id, ოქმი, კოდი, სახეობა, მდგომარეობა, ვერდიქტი, თარიღები, ისტორიული) — დაჯგუფება Python-ში. სახელი, პირადი ნომერი,
კომენტარი და ფურცლის სახელი (legacy_source) **არ** იკითხება.

კატეგორიები:
  A  ერთი ოქმის ნომერი რამდენიმე სტრიქონში — ჩვეულებრივ კანონიერია (ერთ ოქმში რამდენიმე საკადასტრო კოდი)
  B  ოქმი + საკადასტრო კოდი ემთხვევა **ნორმალიზაციის შემდეგ** (ჰარი, რეგისტრი, „.0“, წინა ნულები) — ზუსტ დუბლიკატს
     ბაზა კრძალავს (uq_item_protocol_cad), ეს კი შეტანის სხვაობით გაჩენილი რეალური კანდიდატია
  C  ერთი საკადასტრო კოდი სხვადასხვა ოქმში — **შეცდომად არ ითვლება** (შეიძლება კანონიერი განმეორებითი შემოწმება)
  C!  C-დან კანდიდატი: იგივე კოდი ≥ 2 **ღია** (არა დახურული) ოქმში ერთდროულად — შესაძლო ორმაგი განაწილება
გასვლის კოდი: 0. ეკრანზე — მხოლოდ რაოდენობები.
"""
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import perf_indexes as P  # noqa: E402  (კავშირი, UTF-8 გამოტანა)

COLS = ("id", "protocol_number", "cadcode", "kind", "state", "verdict", "is_legacy", "created_at", "first_sent_at",
        "legacy_row")
SQL = "SELECT " + ", ".join(COLS) + " FROM qc_items"


def norm_protocol(p):
    s = re.sub(r"\s+", "", str(p or ""))
    s = re.sub(r"\.0+$", "", s)
    return s.lstrip("0") or s


def norm_cad(c):
    return re.sub(r"\s+", "", str(c or "")).upper()


def load(url=None):
    if (url or os.environ.get("QCP_PERF_DB_URL", "")).startswith("sqlite:///"):     # ტესტი / ლოკალური დემო
        import sqlite3
        path = (url or os.environ["QCP_PERF_DB_URL"])[len("sqlite:///"):]
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return [dict(zip(COLS, r)) for r in con.execute(SQL)]
        finally:
            con.close()
    with P._connect() as conn, conn.cursor() as cur:
        cur.execute(SQL)
        rows = [dict(zip(COLS, r)) for r in cur.fetchall()]
        conn.rollback()
        return rows


def analyze(rows):
    by_proto, by_pair, by_cad = defaultdict(list), defaultdict(list), defaultdict(list)
    for r in rows:
        r["legacy"] = bool(r["is_legacy"])
        by_proto[r["protocol_number"]].append(r)
        by_pair[(norm_protocol(r["protocol_number"]), norm_cad(r["cadcode"]))].append(r)
        by_cad[norm_cad(r["cadcode"])].append(r)
    mix = lambda rs: ("ისტორიული + ახალი" if len({x["legacy"] for x in rs}) > 1 else
                      "ისტორიული" if rs[0]["legacy"] else "ახალი")
    a = {k: v for k, v in by_proto.items() if len(v) > 1}
    b = {k: v for k, v in by_pair.items() if len(v) > 1}
    c = {k: v for k, v in by_cad.items() if len({norm_protocol(x["protocol_number"]) for x in v}) > 1}
    c_open = {k: v for k, v in c.items() if sum(1 for x in v if x["state"] != "closed") >= 2}
    summary = {
        "ოქმები სულ": len(rows), "მათ შორის ისტორიული": sum(r["legacy"] for r in rows),
        "A — ოქმის ნომერი >1 სტრიქონში (ნომრები)": len(a), "A — სტრიქონები": sum(len(v) for v in a.values()),
        "B — ოქმი+კოდი ემთხვევა ნორმალიზაციით (ჯგუფები)": len(b), "B — სტრიქონები": sum(len(v) for v in b.values()),
        "C — კოდი სხვადასხვა ოქმში (კოდები)": len(c), "C — სტრიქონები": sum(len(v) for v in c.values()),
        "C! — კოდი ≥2 ღია ოქმში (კანდიდატი)": len(c_open),
    }
    for name, groups in (("A", a), ("B", b), ("C", c), ("C!", c_open)):
        for k, n in Counter(mix(v) for v in groups.values()).items():
            summary[f"{name} — {k}"] = n
    return summary, {"B": b, "C!": c_open, "C": c, "A": a}


def write_xlsx(path, summary, groups):
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "შეჯამება"
    ws.append(["კატეგორია", "რაოდენობა"])
    for k, v in summary.items():
        ws.append([k, v])
    ws.append([])
    ws.append(["A — ჩვეულებრივ კანონიერია (ერთ ოქმში რამდენიმე კოდი). C — შეცდომად არ ითვლება (განმეორებითი "
               "შემოწმება). რეალური კანდიდატები: B და C!. არაფერი წაშლილა და არ გაერთიანებულა."])
    head = ["ჯგუფი", "id", "ოქმი", "საკადასტრო კოდი", "ისტორიული", "სახეობა", "მდგომარეობა", "ვერდიქტი", "შექმნა",
            "პირველი გაგზავნა", "Excel სტრიქონი"]
    titles = {"B": "B კანდიდატები", "C!": "C! ღია ორმაგი", "C": "C კოდი სხვა ოქმში", "A": "A ოქმი რამდენიმე კოდით"}
    for key, title in titles.items():
        w = wb.create_sheet(title)
        w.append(head)
        for n, (_, rs) in enumerate(sorted(groups[key].items(), key=lambda kv: str(kv[0])), 1):
            for r in sorted(rs, key=lambda x: (x["protocol_number"], x["id"])):
                w.append([n, r["id"], r["protocol_number"], r["cadcode"], "კი" if r["legacy"] else "არა", r["kind"],
                          r["state"], r["verdict"], str(r["created_at"] or "")[:10], str(r["first_sent_at"] or "")[:10],
                          r["legacy_row"]])
    for sh in wb.worksheets:
        for cell in sh[1]:
            cell.font = Font(bold=True)
        sh.column_dimensions["A"].width = 46 if sh.title == "შეჯამება" else 8
        for col in "CD":
            sh.column_dimensions[col].width = 24
    wb.save(path)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.expanduser("~"), "Desktop", "qc-duplicates.xlsx")
    s, g = analyze(load())
    for k, v in s.items():
        print(f"  {k}: {v}")
    write_xlsx(out, s, g)
    print("Excel:", out)

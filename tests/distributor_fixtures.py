"""T-035 synthetic workbooks only; no binary fixture is committed."""
import datetime as dt
from pathlib import Path

from openpyxl import Workbook

HEADER = (
    "ნახაზის შეტანის დრო", "საკადასტრო", "ბლოკი", "პირველი ოქმის N",
    "ოქმების რაოდენობა", "ამზომველი", "მენეჯერი", "კონტროლის სპეციალისტი",
)
SHEET = "განაწილება"
OPERATORS = ("ოპერატორი ა", "ოპერატორი ბ", "ოპერატორი გ")
MANAGERS = ("მენეჯერი ა", "მენეჯერი ბ", "მენეჯერი გ")
SURVEYOR = "ამზომველი 01"


def excel_row(n=1, **changes):
    values = dict(drawing_at="30.10.2026 10:11:12",
                  cadcode=f"999.01.01.01.001.{n:03d}", block_key="",
                  protocol=9_000_000 + n, protocol_count=3,
                  surveyor=SURVEYOR, manager=MANAGERS[0], operator=OPERATORS[0])
    values.update(changes)
    return [values[k] for k in ("drawing_at", "cadcode", "block_key", "protocol",
                               "protocol_count", "surveyor", "manager", "operator")]


def make_xlsx(tmp_path, rows, sheet=SHEET, header=HEADER):
    path = Path(tmp_path) / "synthetic-distributor.xlsx"
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    ws = book.active
    ws.title = sheet
    ws.append(list(header))
    for row in rows:
        ws.append(list(row))
    book.save(path)
    book.close()
    return path


def case_rows(case):
    """F7/F8/F13 format variations are applied by make_case below."""
    if case == "F1":
        return [excel_row(n, operator=OPERATORS[(n-1) % 2],
                          manager=MANAGERS[((n-1)//2) % 2]) for n in range(1, 21)]
    if case == "F2":
        return [excel_row(i, protocol=p) for i, p in enumerate(
            [9_000_001, 9_000_002.0, "9000003", 9_000_004.4], 1)]
    if case == "F3":
        return [excel_row(1, manager=""), excel_row(2, operator="")]
    if case == "F4":
        return [excel_row(1, manager="უცნობი მენეჯერი"),
                excel_row(2, operator="უცნობი ოპერატორი"),
                excel_row(3, manager="  მენეჯერი   ა ", operator=" ოპერატორი   ა ")]
    if case == "F5":
        return [excel_row(1, operator=OPERATORS[2]), excel_row(2, manager=MANAGERS[2])]
    if case == "F6":
        return [excel_row(1), excel_row(1), excel_row(2), excel_row(2, operator=OPERATORS[1])]
    if case == "F9":
        return [excel_row(1), [None]*8, excel_row(2), [None]*8]
    if case == "F10":
        return [excel_row(1, protocol="ABC"), excel_row(2, cadcode="")]
    if case == "F11":
        return [excel_row(i) for i in range(1, 6)]
    if case == "F12":
        return [excel_row(n, cadcode=f"999.01.01.01.{n//1000:03d}.{n%1000:03d}")
                for n in range(1, 10_001)]
    return [excel_row()]


def make_case(tmp_path, case):
    if case == "F13":
        path = Path(tmp_path) / "damaged.xlsx"
        path.write_bytes(b"synthetic invalid workbook")
        return path
    return make_xlsx(tmp_path, case_rows(case),
                     sheet="Wrong sheet" if case == "F7" else SHEET,
                     header=HEADER[:-1] if case == "F8" else HEADER)


def normalized_row(n=1, **changes):
    """Documented read_file -> classify record contract, independent of Excel."""
    values = excel_row(n)
    record = dict(zip(("drawing_at", "cadcode", "block_key", "protocol", "protocol_count",
                       "surveyor", "manager", "operator"), values))
    record.update(row=n+1, protocol=str(record["protocol"]),
                  drawing_at=dt.datetime(2026, 10, 30, 10, 11, 12))
    record.update(changes)
    return record

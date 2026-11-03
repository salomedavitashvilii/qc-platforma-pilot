"""სინთეტიკური Pre-QC რუკა (`preqc.pilot.map.v1`) — UI-ის პროტოტიპისა და ტესტებისთვის.

🔐 რეალური GIS მონაცემი აქ არ არის: კოორდინატები გამოგონილი მართკუთხედებია, საკადასტრო კოდები — `000.00.00.00.000.00N`.

    python scripts\\preqc_map_fixture.py                      # complete რუკა → stdout
    python scripts\\preqc_map_fixture.py --status unavailable  # მიზეზით, გეომეტრიის გარეშე
    python scripts\\preqc_map_fixture.py --status core         # ფოლბექი: ნაკვეთი + ზედდება, პინების გარეშე
    python scripts\\preqc_map_fixture.py --out map.json
    python scripts\\preqc_map_fixture.py --summary             # `preqc_map` (გვერდის შეჯამება) ხუთივე მდგომარეობით
"""
import argparse
import json
import sys

VALIDATION_ID = "pqv1-4e26d932d1f091f386f0082ab69f73eef090a7cc"   # tests/preqc-example.json
LON, LAT = 44.800000, 41.700000
DX, DY = 0.00036, 0.00036                                         # ≈ 30 × 40 მ


def _rect(x0, y0, x1, y1):
    return {"type": "Polygon", "coordinates": [[[round(x, 6), round(y, 6)] for x, y in
                                                ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))]]}


def _point(x, y):
    return {"type": "Point", "coordinates": [round(x, 6), round(y, 6)]}


def build(validation_id=VALIDATION_ID, status="complete", reason=None):
    layers_off = {"parcel": {"status": "ok"}, "overlap": {"status": "ok", "count": 0}, "pin": {"status": "ok", "count": 0},
                  "neighbour": {"status": "not_sent"}, "building": {"status": "not_sent"},
                  "boundary": {"status": "not_sent"}, "windbreak": {"status": "not_sent"}}
    if status == "unavailable":
        return {"schema_version": "preqc.pilot.map.v1", "validation_id": validation_id, "status": "unavailable",
                "reason": reason or "not_found", "captured_at": "2026-11-03T10:20:00+04:00", "radius_m": 50,
                "bounds": None, "layers": dict(layers_off, parcel={"status": "not_found"}), "features": [], "links": []}
    # D1: `overlap` = the WHOLE neighbouring parcel (east of ours, ≈ 30 × 40 მ); `area` = only the intersection —
    #     a strip 0.000005° (≈ 0.42 მ) wide and 0.000308° (≈ 34.2 მ) high ≈ 14.2 მ². The intersection itself is not sent.
    features = [
        {"type": "Feature", "properties": {"role": "parcel", "cadcode": "000.00.00.00.000.001"},
         "geometry": _rect(LON, LAT, LON + DX, LAT + DY)},
        {"type": "Feature", "properties": {"role": "overlap", "cadcode": "000.00.00.00.000.002", "area": 14.2},
         "geometry": _rect(LON + DX - 0.000005, LAT + 0.000052, LON + 2 * DX, LAT + DY + 0.0001)},
        {"type": "Feature", "properties": {"role": "pin", "kind": "overlap", "cadcode": "000.00.00.00.000.002", "value": 14.2},
         "geometry": _point(LON + DX - 0.0000025, LAT + 0.0002)},                 # inside the strip
        {"type": "Feature", "properties": {"role": "pin", "kind": "gap", "cadcode": "000.00.00.00.000.003", "value": 35.0},
         "geometry": _point(LON + DX / 2, LAT - 0.000002)},                       # neighbour 003 itself is not sent (phase 1)
    ]
    links = [{"code": "GIS_OVERLAP", "role": "overlap", "ref": "000.00.00.00.000.002"},
             {"code": "GIS_OVERLAP", "role": "pin", "ref": "000.00.00.00.000.002"},
             {"code": "GIS_GAP", "role": "pin", "ref": "000.00.00.00.000.003"}]
    layers = dict(layers_off, overlap={"status": "ok", "count": 1}, pin={"status": "ok", "count": 2})
    if status == "core":
        # D10: degraded source (gis-geom fallback) — parcel and overlaps guaranteed, exact pins missing
        features = features[:2]
        links = links[:1]
        layers = dict(layers, pin={"status": "unavailable", "count": 0})
    return {"schema_version": "preqc.pilot.map.v1", "validation_id": validation_id, "status": status, "reason": None,
            "captured_at": "2026-11-03T10:20:00+04:00", "radius_m": 50,
            "bounds": [[LAT, LON], [round(LAT + DY, 6), round(LON + DX, 6)]],
            "layers": layers, "features": features, "links": links}


def summary_examples():
    """`preqc_map` — the page summary in all five states (M1.1), for the UI prototype. Synthetic ids."""
    base ={"reason": None, "captured_at": None, "received_at": None, "counts": None, "json_url": None}
    stored = {"captured_at": "2026-11-03T10:20:00+04:00", "received_at": "2026-11-03T06:21:05Z"}
    out = {}
    for n, (status, extra) in enumerate((
            ("complete", dict(stored, counts={"overlap": 1, "pin": 2})),
            ("core", dict(stored, counts={"overlap": 1, "pin": 0})),
            ("unavailable", dict(stored, reason="not_found", counts={"overlap": 0, "pin": 0})),
            ("pending", {}), ("absent", {})), start=1):
        v = "pqv1-" + format(n, "040x")
        doc = dict(base, status=status, **extra)
        if status in ("complete", "core", "unavailable"):
            doc["json_url"] = f"/preqc/received/{v}/map.json"
        out[v] = doc
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Synthetic preqc.pilot.map.v1 document")
    ap.add_argument("--validation-id", default=VALIDATION_ID)
    ap.add_argument("--status", choices=("complete", "core", "unavailable"), default="complete")
    ap.add_argument("--out")
    ap.add_argument("--summary", action="store_true", help="print the preqc_map page summary examples instead")
    a = ap.parse_args(argv)
    doc = summary_examples() if a.summary else build(a.validation_id, a.status)
    text = json.dumps(doc, ensure_ascii=False, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)


if __name__ == "__main__":
    main()

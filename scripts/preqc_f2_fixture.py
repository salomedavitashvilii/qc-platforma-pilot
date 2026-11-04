"""სინთეტიკური F2 დოკუმენტი (`preqc.pilot.f2.v1`) — UI-ის პროტოტიპისა და ტესტებისთვის.

🔐 მხოლოდ გამოგონილი ტექსტი: „ტესტ ტესტიშვილი", პირადი ნომერი 00000000000, ტელეფონი 000 00 00 00.
`build()` state-ს, სიგრძესა და SHA-256-ს ისე ითვლის, როგორც Sender-მა უნდა დათვალოს (ტექსტი არ იცვლება).

    python scripts\\preqc_f2_fixture.py                 # present → stdout
    python scripts\\preqc_f2_fixture.py --state empty
    python scripts\\preqc_f2_fixture.py --state absent
"""
import argparse
import hashlib
import json
import sys

VALIDATION_ID = "pqv1-4e26d932d1f091f386f0082ab69f73eef090a7cc"   # tests/preqc-example.json (f2.present = true)
SAMPLE = ("სინთეტიკური F2 შენიშვნა.\r\n"
          "მოსარგებლე: ტესტ ტესტიშვილი, პ/ნ 00000000000, ტელ. 000 00 00 00.\n"
          "\tნაკვეთი ზედდებაშია მეზობელთან 000.00.00.00.000.002 — მიზეზი: საზღვრის დაზუსტება.")


def build(validation_id=VALIDATION_ID, text=SAMPLE):
    """`text=None` → absent. სხვა შემთხვევაში ტექსტი იგზავნება **ზუსტად** ისე, როგორც მოცემულია."""
    if text is None:
        return {"schema_version": "preqc.pilot.f2.v1", "validation_id": validation_id, "state": "absent",
                "text": None, "char_count": 0, "text_sha256": None}
    return {"schema_version": "preqc.pilot.f2.v1", "validation_id": validation_id,
            "state": "present" if text.strip() else "empty", "text": text, "char_count": len(text),
            "text_sha256": hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Synthetic preqc.pilot.f2.v1 document")
    ap.add_argument("--validation-id", default=VALIDATION_ID)
    ap.add_argument("--state", choices=("present", "empty", "absent"), default="present")
    a = ap.parse_args(argv)
    text = {"present": SAMPLE, "empty": "", "absent": None}[a.state]
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(build(a.validation_id, text), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

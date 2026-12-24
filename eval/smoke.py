"""A quick end-to-end check of a running system, using only the standard library.

python3 eval/smoke.py http://localhost:8000 frontend/public/samples
"""

import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path

# File name -> (records, records that must be sent to review because a fault was planted in them)
EXPECTED = {
    "invoice-bundle.pdf": (13, 2),
    "purchase-register.xlsx": (12, 1),
    "scanned-invoice.pdf": (1, 0),
    "phone-photo.jpg": (1, 0),
}


def call(url: str, data: bytes | None = None, kind: str = "application/json"):
    request = urllib.request.Request(url, data, {"Content-Type": kind})  # noqa: S310
    with urllib.request.urlopen(request, timeout=30) as res:  # noqa: S310
        return json.load(res)


def upload(base: str, files: list[Path]) -> dict[str, str]:
    edge = uuid.uuid4().hex
    parts = [
        f'--{edge}\r\nContent-Disposition: form-data; name="files"; filename="{f.name}"\r\n\r\n'.encode()
        + f.read_bytes()
        + b"\r\n"
        for f in files
    ]
    body = b"".join(parts) + f"--{edge}--\r\n".encode()
    results = call(f"{base}/api/documents", body, f"multipart/form-data; boundary={edge}")["results"]
    return {r["filename"]: r["id"] for r in results}


def main(base: str, folder: Path) -> int:
    wrong = 0
    ids = upload(base, [folder / name for name in EXPECTED])
    deadline = time.monotonic() + 120
    for name, (records, review) in EXPECTED.items():
        doc = call(f"{base}/api/documents/{ids[name]}")
        while doc["status"] in ("queued", "processing") and time.monotonic() < deadline:
            time.sleep(0.5)
            doc = call(f"{base}/api/documents/{ids[name]}")
        ok = (doc["status"], doc["records"], doc["needs_review"]) == ("completed", records, review)
        wrong += not ok
        print(
            "ok  " if ok else "FAIL", name, doc["status"], f"{doc['records']} records, {doc['needs_review']} to review"
        )
    body = json.dumps({"left": [ids["invoice-bundle.pdf"]], "right": [ids["purchase-register.xlsx"]]}).encode()
    summary = call(f"{base}/api/reconciliations", body)["summary"]
    counts = tuple(summary[k] for k in ("match", "mismatch", "missing_right", "missing_left"))
    ok = counts == (8, 3, 2, 1)
    print("ok  " if ok else "FAIL", "cross-check", counts)
    return 1 if wrong or not ok else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1].rstrip("/"), Path(sys.argv[2])))

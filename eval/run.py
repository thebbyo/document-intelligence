"""Measures the running system through its HTTP API. Nothing here reaches into the application's code or database.

docker compose -f docker-compose.yml -f docker-compose.eval.yml -p docintel-eval run --build --rm eval
"""

import argparse
import io
import json
import os
import platform
import random
import statistics
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pyarrow.parquet as pq

import labels
import samples as S
import score

FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "currency",
    "subtotal",
    "tax",
    "total",
    "discount",
    "shipping",
)
HUB = "https://huggingface.co/datasets"
# Test splits only. The validation splits were used while the rules were being written.
PUBLIC = {
    "invoices": (
        "invoices_test.parquet",
        f"{HUB}/katanaml-org/invoices-donut-data-v1/resolve/d2cde298e79c94fb05bc320999deb4b7889b0464/data/test-00000-of-00001-56af6bd5ff7eb34d.parquet",
    ),
    "receipts": (
        "receipts_test.parquet",
        f"{HUB}/naver-clova-ix/cord-v2/resolve/7f0115a4b758a71d6473b8d085751692da2fef98/data/test-00000-of-00001-9c204eb3f4e11791.parquet",
    ),
}
# Seeds from 5000 are used nowhere else; tests and samples stay below 1000, OCR tuning used 3000 to 3999.
FIRST_SEED = 5000


class System:
    def __init__(self, url: str, key: str | None):
        self.http = httpx.Client(base_url=url, timeout=300, headers={"Authorization": f"Bearer {key}"} if key else {})

    def get(self, path: str, **params):
        res = self.http.get(f"/api{path}", params=params)
        if res.status_code == 429:
            time.sleep(5)
            return self.get(path, **params)
        res.raise_for_status()
        return res.json()

    def upload(self, files: list[tuple[str, bytes]]) -> list[dict]:
        out = []
        for n in range(0, len(files), 25):
            res = self.http.post("/api/documents", files=[("files", f) for f in files[n : n + 25]])
            res.raise_for_status()
            out += res.json()["results"]
        return out

    def wait(self, results: list[dict], on_tick=None) -> list[dict]:
        waiting = {r["id"] for r in results if r.get("id")}
        done: dict[str, dict] = {}
        while waiting:
            for doc in self.get("/documents", limit=200)["documents"]:
                if doc["id"] in waiting and doc["status"] not in ("queued", "processing"):
                    done[doc["id"]] = doc
                    waiting.discard(doc["id"])
            if on_tick:
                on_tick()
            if waiting:
                time.sleep(0.3)
        return [done.get(r.get("id")) or r for r in results]

    def records(self, document_id: str) -> list[dict]:
        rows, page = [], None
        while page is None or len(page) == 500:
            page = self.get("/records", document_id=document_id, limit=500, offset=len(rows))["records"]
            rows += page
        return rows

    def record(self, record_id: str) -> dict:
        return self.get(f"/records/{record_id}")


# --- truth -----------------------------------------------------------------


def want_from(t: S.Truth) -> dict:
    out = {f: getattr(t, f) for f in FIELDS}
    out["invoice_date"] = t.invoice_date.isoformat()
    out["items"] = [{k: i[k] for k in ("description", "quantity", "amount")} for i in t.items]
    return out


class Group:
    """Scores for one kind of document."""

    def __init__(self, name: str, about: str, fields=FIELDS, items: bool = True, same=score.same):
        self.name, self.about, self.fields, self.with_items, self.same = name, about, fields, items, same
        self.tally = {f: score.Tally() for f in fields}
        self.items = defaultdict(float)
        self.files = self.failed = self.want = self.found = self.flagged = 0
        self.bad_fields = self.silent = self.perfect = 0
        self.page_ms: list[int] = []
        self.wall = 0.0
        self.pages = 0
        self.misses: list = []
        self.ai = defaultdict(int)

    def add(self, want: dict, got: dict | None, ref: str) -> None:
        self.want += 1
        self.found += got is not None
        got = got or {}
        flagged = got.get("status") == "needs_review"
        self.flagged += flagged
        wrong = 0
        for f in self.fields:
            w, g = want.get(f), got.get(f)
            ok = w is not None and self.same(f, g, w)
            self.tally[f].add(ok, g, w, ref)
            if (w is not None and not ok) or (w is None and g is not None):
                wrong += 1
                self.misses.append([ref, f, None if g is None else str(g), None if w is None else str(w), flagged])
        self.bad_fields += wrong
        self.silent += 0 if flagged or not got else wrong
        self.perfect += not wrong
        if self.with_items:
            lines = [
                SimpleNamespace(
                    description=i["description"], quantity=_decimal(i["quantity"]), amount=_decimal(i["amount"])
                )
                for i in got.get("line_items", [])
            ]
            for k, v in score.match_items(lines, want["items"]).items():
                self.items[k] += v

    def report(self) -> dict:
        labelled = sum(t.labelled for t in self.tally.values())
        ms = sorted(self.page_ms)
        out = {
            "name": self.name,
            "about": self.about,
            "files": self.files,
            "pages": self.pages,
            "failed_files": self.failed,
            "records": self.want,
            "records_found": self.found,
            "fields_labelled": labelled,
            "field_accuracy": _ratio(sum(t.correct for t in self.tally.values()), labelled),
            "records_all_fields_right": _ratio(self.perfect, self.want),
            "invented": sum(t.invented for t in self.tally.values()),
            "flagged": self.flagged,
            "wrong_fields": self.bad_fields,
            "wrong_fields_not_flagged": self.silent,
            "fields": {
                f: {"n": t.labelled, "right": t.correct, "wrong": t.wrong, "missed": t.missed, "invented": t.invented}
                for f, t in self.tally.items()
                if t.labelled or t.invented
            },
            "seconds_wall": round(self.wall, 1),
            "page_ms_median": round(statistics.median(ms)) if ms else None,
            "page_ms_p95": ms[int(0.95 * (len(ms) - 1))] if ms else None,
            "misses": self.misses[:60],
        }
        if self.ai:
            out["ai"] = dict(self.ai)
        if self.with_items:
            i = self.items
            out["items"] = {
                "labelled": int(i["want"]),
                "read": int(i["got"]),
                "right_amount": int(i["amount"]),
                "recall": _ratio(i["amount"], i["want"]),
                "precision": _ratio(i["amount"], i["got"]),
                "quantity": _ratio(i["quantity"], i["quantity_n"]),
                "description_similarity": _ratio(i["description"], i["amount"]),
            }
        return out


def _decimal(v) -> Decimal | None:
    return None if v is None else Decimal(str(v))


def _ratio(a: float, b: float) -> float | None:
    return round(a / b, 4) if b else None


def run_group(sys_: System, group: Group, files: list[tuple[str, bytes, list[dict]]]) -> dict:
    """Each file comes with the records it should yield, matched in reading order or by number."""
    start = time.monotonic()
    docs = sys_.wait(sys_.upload([(name, data) for name, data, _ in files]))
    group.wall = time.monotonic() - start
    for doc, (name, _, wanted) in zip(docs, files):
        group.files += 1
        if doc.get("status") != "completed":
            group.failed += 1
        full = sys_.get(f"/documents/{doc['id']}")
        group.pages += full["page_count"]
        group.page_ms += [p["ms"] for p in full["pages"] if p["ms"]]
        rows = [sys_.record(r["id"]) for r in sys_.records(doc["id"])]
        for event in sys_.get(f"/documents/{doc['id']}/events")["events"]:
            if event["type"] == "ai_checked":
                group.ai["records_checked"] += 1
                for k, v in (event["data"].get("usage") or {}).items():
                    group.ai[k] += v
            elif event["type"] == "ai_unavailable":
                group.ai["records_skipped"] += 1
        by_number = {score.norm(r["invoice_number"]): r for r in rows if r["invoice_number"]}
        for n, want in enumerate(wanted):
            hit = by_number.get(score.norm(want.get("invoice_number") or "-")) if len(wanted) > 1 else None
            if hit is None and n < len(rows) and (len(wanted) == 1 or not rows[n]["invoice_number"]):
                hit = rows[n]
            group.add(want, hit, name)
    out = group.report()
    print(
        f"{group.name:34} files {out['files']:3}  records {out['records_found']}/{out['records']}"
        f"  fields {out['field_accuracy']:.1%}  {out['seconds_wall']} s",
        flush=True,
    )
    return out


# --- documents -------------------------------------------------------------


def _scan(job: tuple[int, int, int]) -> S.Image.Image:
    seed, dpi, level = job
    return S.degrade(S.pictures(S.pdf(S.make(seed)), dpi)[0], seed, level=level)


def generated(pool: ProcessPoolExecutor) -> list[tuple[Group, list]]:
    seeds = iter(range(FIRST_SEED, 10_000))

    def take(n: int, **kw) -> list[S.Truth]:
        return [S.make(next(seeds), **kw) for _ in range(n)]

    def pictures(n: int, dpi: int, level: int) -> tuple[list[S.Truth], list]:
        numbers = [next(seeds) for _ in range(n)]
        return [S.make(s) for s in numbers], list(pool.map(_scan, [(s, dpi, level) for s in numbers]))

    def each(truths: list[S.Truth], ext: str, build) -> list:
        return [(f"{ext}-{n}.{ext}", build(t), [want_from(t)]) for n, t in enumerate(truths)]

    out = [(Group("Digital PDF", "Text PDFs in four layouts"), each(take(60), "pdf", S.pdf))]
    long = take(8, lines=70)
    out.append((Group("Digital PDF, long", "70 lines over several pages"), each(long, "pdf", S.pdf)))
    bundle = take(120)
    out.append(
        (
            Group("Digital PDF, bundle", "120 invoices in one file, split automatically"),
            [("bundle.pdf", S.pdf(*bundle), [want_from(t) for t in bundle])],
        )
    )
    truths, scans = pictures(30, 200, 1)
    out.append(
        (
            Group("Scanned PDF", "Simulated office scan: slight tilt, blur, noise"),
            [(f"scan-{n}.pdf", S.scanned_pdf([im]), [want_from(t)]) for n, (t, im) in enumerate(zip(truths, scans))],
        )
    )
    truths, shots = pictures(30, 150, 2)
    out.append(
        (
            Group("Phone photo (JPG)", "Simulated poor photo: 2-4 degree tilt, blur, shadow, noise"),
            [
                (f"photo-{n}.jpg", S.image_bytes([im], "JPEG", quality=80), [want_from(t)])
                for n, (t, im) in enumerate(zip(truths, shots))
            ],
        )
    )
    truths, scans = pictures(16, 200, 1)
    out.append(
        (
            Group("PNG and multi-page TIFF", "8 single PNGs and 4 TIFFs holding 2 invoices each"),
            [
                *(
                    (f"s-{n}.png", S.image_bytes([im], "PNG"), [want_from(t)])
                    for n, (t, im) in enumerate(zip(truths[:8], scans))
                ),
                *(
                    (f"s-{n}.tiff", S.image_bytes(scans[n : n + 2], "TIFF"), [want_from(t) for t in truths[n : n + 2]])
                    for n in range(8, 16, 2)
                ),
            ],
        )
    )
    # A hand-made form has no discount or shipping row, so it uses layouts without them.
    forms = [S.make(next(seeds), style=n % 3) for n in range(24)]
    out.append((Group("XLSX, invoice form", "One invoice per workbook"), each(forms, "xlsx", S.form_xlsx)))
    lists = [take(20) for _ in range(5)]
    tables = [
        ("two-sheets.xlsx", S.register_xlsx(lists[0], second=lists[1]), lists[0] + lists[1]),
        ("register.xlsx", S.register_xlsx(lists[2]), lists[2]),
        ("register.xls", S.register_xls(lists[3]), lists[3]),
    ]
    out.append(
        (
            Group("XLSX and XLS, register", "One invoice per row, one file with two sheets", items=False),
            [(name, data, [want_from(t) for t in truths]) for name, data, truths in tables],
        )
    )
    comma, semi = lists[4], [S.make(next(seeds), style=1) for _ in range(20)]
    out.append(
        (
            Group("CSV, one row per line item", "Comma with 1,234.56 and semicolon with 1.234,56"),
            [
                ("lines.csv", S.lines_csv(comma), [want_from(t) for t in comma]),
                ("lines-eu.csv", S.lines_csv(semi, ";", 1), [want_from(t) for t in semi]),
            ],
        )
    )
    return out


def public(name: str, folder: Path, limit: int | None) -> list[tuple[str, bytes, list[dict]]]:
    file, url = PUBLIC[name]
    path = folder / file
    if not path.exists():
        print(f"Downloading {url}", flush=True)
        folder.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(url, path.with_suffix(".part"))
        path.with_suffix(".part").rename(path)
    read = labels.invoice if name == "invoices" else labels.receipt
    rows = pq.read_table(path).to_pylist()[:limit]
    return [
        (f"{name}-{n}.jpg", r["image"]["bytes"], [read(json.loads(r["ground_truth"])["gt_parse"])])
        for n, r in enumerate(rows)
    ]


def invoice_same(name: str, got, want) -> bool:
    # This dataset's labels hold the name and address as one string.
    return score.same_name_with_address(got, want) if name.endswith("_name") else score.same(name, got, want)


# --- checks ----------------------------------------------------------------


def faults(sys_: System) -> dict:
    """Plants one known fault per invoice and looks for the matching issue."""
    r = random.Random(5)
    kinds = {
        "Total does not add up": ("total_mismatch", lambda t: replace(t, total=t.total + r.randint(1, 900))),
        "Line amount is wrong": (
            "line_mismatch",
            lambda t: replace(t, items=[{**t.items[0], "amount": t.items[0]["amount"] + 10}, *t.items[1:]]),
        ),
        "Invoice number missing": ("missing_field", lambda t: replace(t, invoice_number="")),
        "Customer missing": ("missing_field", lambda t: replace(t, customer_name="")),
        "Date in the future": (
            "future_date",
            lambda t: replace(t, invoice_date=date.today() + timedelta(days=r.randint(40, 900))),
        ),
        "Same invoice in a second file": ("duplicate_invoice", None),
    }
    out = {}
    for n, (label, (code, change)) in enumerate(kinds.items()):
        clean = [S.make(8000 + 20 * n + i, style=i % 2, lines=3) for i in range(15)]
        files = [(f"fault-{n}-{i}.pdf", S.pdf(change(t) if change else t)) for i, t in enumerate(clean)]
        if change is None:
            sys_.wait(sys_.upload(files))
            files = [(f"again-{i}.pdf", S.pdf(t, S.make(8500 + i, style=0))) for i, t in enumerate(clean)]
        found = 0
        for doc in sys_.wait(sys_.upload(files)):
            issues = [i["code"] for row in sys_.records(doc["id"]) for i in sys_.record(row["id"])["issues"]]
            found += code in issues
        out[label] = {"planted": len(files), "caught": found}
    return out


def damaged(sys_: System) -> list[dict]:
    """Files that cannot be read properly. Each must end in a clear message, and the service must carry on."""
    import zipfile

    good = S.pdf(S.make(9001))
    photo = S.image_bytes(S.pictures(good, 100), "JPEG")
    sheet = S.register_xlsx([S.make(9002)])
    locked = io.BytesIO()
    c = S.Canvas(locked, encrypt="secret")
    c.drawString(50, 700, "Invoice")
    c.save()
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", b"0" * 400_000_000)
    blank = io.BytesIO()
    c = S.Canvas(blank)
    c.showPage()
    c.save()
    files = {
        "Empty file": ("empty.pdf", b""),
        "Program renamed to .pdf": ("program.pdf", b"MZ\x90\x00" + bytes(500)),
        "PDF header, then noise": ("noise.pdf", b"%PDF-1.7\n" + random.Random(1).randbytes(5000)),
        "PDF with a password": ("locked.pdf", locked.getvalue()),
        "JPG cut in half": ("cut.jpg", photo[: len(photo) // 2]),
        "XLSX cut in half": ("cut.xlsx", sheet[: len(sheet) // 2]),
        "XLSX zip bomb (400 MB)": ("bomb.xlsx", bomb.getvalue()),
        "Blank page": ("blank.pdf", blank.getvalue()),
    }
    out = []
    for (label, _), doc in zip(files.items(), sys_.wait(sys_.upload(list(files.values())))):
        message = doc.get("error")
        if doc["status"] == "completed":
            issues = [i["message"] for r in sys_.records(doc["id"]) for i in sys_.record(r["id"])["issues"]]
            message = issues[0] if issues else "No records"
        out.append({"file": label, "outcome": doc["status"], "message": message})
    healthy = sys_.wait(sys_.upload([("after.pdf", S.pdf(S.make(9003)))]))[0]
    out.append({"file": "Good file sent afterwards", "outcome": healthy["status"], "message": None})
    return out


def throughput(sys_: System, pool: ProcessPoolExecutor) -> list[dict]:
    out = []
    truths = [S.make(20_000 + n) for n in range(1000)]
    thousand = S.pdf(*truths)
    scans = list(pool.map(_scan, [(22_000 + n, 200, 1) for n in range(100)]))
    for label, data, count in (
        ("Digital PDF, 1,000 invoices", thousand, 1000),
        ("Scanned PDF, 100 pages (OCR)", S.scanned_pdf(scans), 100),
    ):
        start = time.monotonic()
        doc = sys_.upload([("large.pdf", data)])[0]
        sys_.wait([doc])
        wall = time.monotonic() - start
        full = sys_.get(f"/documents/{doc['id']}")
        pages = full["page_count"]
        out.append(
            {
                "file": label,
                "pages": pages,
                "mb": round(len(data) / 1e6, 1),
                "status": full["status"],
                "records": full["records"],
                "records_expected": count,
                "seconds": round(wall, 1),
                "pages_per_second": round(pages / wall, 1),
            }
        )
        print(out[-1], flush=True)
    return out


def cross_check(sys_: System) -> dict:
    truths = [S.make(12_000 + n) for n in range(100)]
    listed = [replace(t) for t in truths]
    for t in listed[:6]:
        t.total += 50
    for t in listed[6:10]:
        t.invoice_number = t.invoice_number[:-2] + t.invoice_number[-1] + t.invoice_number[-2]
    # Swapping two equal digits changes nothing, so only real changes are counted.
    typed = sum(a.invoice_number != b.invoice_number for a, b in zip(truths, listed))
    listed = [t for n, t in enumerate(listed) if n not in range(10, 15)] + [S.make(12_200 + n) for n in range(3)]
    docs = sys_.wait(sys_.upload([("ours.pdf", S.pdf(*truths)), ("theirs.xlsx", S.register_xlsx(listed))]))
    start = time.monotonic()
    run = sys_.http.post("/api/reconciliations", json={"left": [docs[0]["id"]], "right": [docs[1]["id"]]}).json()
    summary = run["summary"]
    return {
        "seconds": round(time.monotonic() - start, 2),
        "expected": {"mismatch": 6 + typed, "missing_right": 5, "missing_left": 3, "match": 95 - 6 - typed},
        "found": {k: summary[k] for k in ("mismatch", "missing_right", "missing_left", "match")},
    }


# Descriptions someone might type, none of which shares a word with the goods it should find.
QUESTIONS = {
    "stationery for the photocopier": "A4 copier paper 80gsm, box",
    "computer typing accessory": "Wireless keyboard, black",
    "regular servicing call": "Quarterly maintenance visit",
    "packaging containers": "Cardboard cartons 40x30x20",
    "protective handwear": "Safety gloves, nitrile L",
    "ceiling lights": "LED panel 600x600 40W",
    "online data storage subscription": "Cloud backup licence, annual",
    "apples and vegetables": "Fresh fruit delivery",
    "metal fasteners": "Stainless steel hex bolts M8",
    "parcel shipping": "Courier service, next day",
    "ink for the office machine": "Printer toner cartridge",
    "renting a meeting space": "Conference room hire, half day",
    "electrical wiring": "Copper cable 2.5mm, 100m",
    "disinfectant": "Hand sanitiser 5L",
    "comfortable office seating": "Ergonomic desk chair",
}


def search(sys_: System) -> dict:
    """Six one-line invoices for each kind of goods; how many of the first five results are the right goods?"""
    truths = []
    for n in range(90):
        t = S.make(13_000 + n, style=n % 3, lines=1)
        t.items[0]["description"] = S.GOODS[n % 15]
        truths.append(t)
    goods = {t.invoice_number: t.items[0]["description"] for t in truths}
    sys_.wait(sys_.upload([("goods.pdf", S.pdf(*truths))]))
    out = {}
    for mode in ("keyword", "semantic", "hybrid"):
        first, five, spent = 0, 0, []
        for question, want in QUESTIONS.items():
            start = time.monotonic()
            found = sys_.get("/search", q=question, mode=mode, limit=50)["records"]
            spent.append(time.monotonic() - start)
            hits = [goods[r["invoice_number"]] == want for r in found if r["invoice_number"] in goods][:5]
            first += bool(hits and hits[0])
            five += sum(hits)
        out[mode] = {
            "first_result_right": _ratio(first, len(QUESTIONS)),
            "right_in_first_five": _ratio(five, 5 * len(QUESTIONS)),
            "ms_median": round(1000 * statistics.median(spent)),
        }
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=os.environ.get("EVAL_URL", "http://api:8000"))
    p.add_argument("--key", default=os.environ.get("EVAL_KEY"))
    p.add_argument("--data", type=Path, default=Path(os.environ.get("EVAL_DATA", "/eval-data")))
    p.add_argument("--out", type=Path, default=Path("/out/results.json"))
    p.add_argument("--parts", default="generated,invoices,receipts,faults,damaged,cross,search,throughput")
    p.add_argument("--limit", type=int, help="use only the first N public images")
    p.add_argument("--label", default="Rules only, no AI model")
    a = p.parse_args()
    parts = set(a.parts.split(","))
    sys_ = System(a.url, a.key)
    ai = sys_.get("/stats")["ai"]
    out: dict = {
        "label": a.label,
        "date": date.today().isoformat(),
        "machine": f"{os.cpu_count()} CPU threads, {platform.machine()}, no GPU",
        "ai": ai,
        "groups": [],
    }
    # The scan is drawn before the clock starts, and generation never competes with the workers for the CPU.
    with ProcessPoolExecutor(6) as pool:
        groups = generated(pool) if "generated" in parts else []
        if "invoices" in parts:
            groups.append(
                (
                    Group(
                        "Public invoices (images)", "katanaml-org/invoices-donut-data-v1, test split", same=invoice_same
                    ),
                    public("invoices", a.data, a.limit),
                )
            )
        if "receipts" in parts:
            groups.append(
                (
                    Group(
                        "Public receipts (photos)",
                        "naver-clova-ix/cord-v2, test split: real till receipts",
                        fields=("subtotal", "tax", "total"),
                    ),
                    public("receipts", a.data, a.limit),
                )
            )
        for group, files in groups:
            out["groups"].append(run_group(sys_, group, files))
        for name, step in (("faults", faults), ("damaged", damaged), ("cross", cross_check), ("search", search)):
            if name in parts:
                out[name] = step(sys_)
                print(name, json.dumps(out[name]), flush=True)
        if "throughput" in parts:
            out["throughput"] = throughput(sys_, pool)
    a.out.write_text(json.dumps(out, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()

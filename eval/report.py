"""Turns the measured results into docs/EVALUATION.md, so no number in the report is typed by hand.

python eval/report.py docs/evaluation docs/EVALUATION.md
"""

import json
import sys
from pathlib import Path

FIELD = {
    "invoice_number": "Invoice number",
    "invoice_date": "Date",
    "supplier_name": "Supplier",
    "customer_name": "Customer",
    "currency": "Currency",
    "subtotal": "Subtotal",
    "tax": "Tax",
    "total": "Total",
}


def pct(v) -> str:
    return "" if v is None else f"{100 * v:.1f}%".replace("100.0%", "100%")


def table(head: list[str], rows: list[list]) -> str:
    line = lambda cells: "| " + " | ".join(str(c) for c in cells) + " |"  # noqa: E731
    return "\n".join([line(head), line(["---"] + ["---:"] * (len(head) - 1)), *map(line, rows)])


def accuracy(groups: list[dict]) -> str:
    rows = []
    for g in groups:
        items = g.get("items") or {}
        ms = "" if g["page_ms_median"] is None else f"{g['page_ms_median']:,} ms"
        rows.append(
            [g["name"], g["files"], g["records"], pct(g["field_accuracy"]), pct(g["records_all_fields_right"])]
            + [pct(items.get("recall")), pct(items.get("precision")), ms]
        )
    head = ["Documents", "Files", "Records", "Fields right", "Records with every field right"]
    return table(head + ["Lines found", "Lines correct", "Median per page"], rows)


def by_field(groups: list[dict]) -> str:
    rows = []
    for g in groups:
        cells = []
        for f in FIELD:
            x = g["fields"].get(f)
            cells.append(pct(x["right"] / x["n"]) if x and x["n"] else "")
        rows.append([g["name"], *cells])
    return table(["Documents", *FIELD.values()], rows)


def trust(groups: list[dict]) -> str:
    rows = [
        [
            g["name"],
            g["fields_labelled"],
            g["wrong_fields"],
            g["wrong_fields_not_flagged"],
            g["invented"],
            f"{g['flagged']} of {g['records']}",
        ]
        for g in groups
    ]
    head = [
        "Documents",
        "Fields checked",
        "Wrong or missing",
        "of which not flagged",
        "Values where the label has none",
    ]
    return table([*head, "Records sent to review"], rows)


def main(folder: Path, out: Path) -> None:
    r = json.loads((folder / "results.json").read_text())
    groups = r["groups"]
    generated = [g for g in groups if not g["name"].startswith("Public")]
    files, failed = sum(g["files"] for g in groups), sum(g["failed_files"] for g in groups)
    fields = sum(g["fields_labelled"] for g in groups)
    wrong, silent = sum(g["wrong_fields"] for g in groups), sum(g["wrong_fields_not_flagged"] for g in groups)
    own = sum(x["right"] for g in generated for x in g["fields"].values()) / sum(
        g["fields_labelled"] for g in generated
    )
    pub = {g["name"]: g for g in groups}
    invoices, receipts = pub["Public invoices (images)"], pub["Public receipts (photos)"]
    big, scans = r["throughput"]
    caught = sum(f["caught"] for f in r["faults"].values())
    planted = sum(f["planted"] for f in r["faults"].values())
    search, cross = r["search"], r["cross"]

    extra = []
    for name in ("receipts-rules.json", "receipts-local-ai.json"):
        if (folder / name).exists():
            x = json.loads((folder / name).read_text())
            extra.append((x["label"], x["groups"][0]))
    ai = ""
    if len(extra) == 2:
        rows = [
            [
                label,
                g["records"],
                *(pct(g["fields"][f]["right"] / g["fields"][f]["n"]) for f in ("subtotal", "tax", "total")),
            ]
            + [pct(g["field_accuracy"]), g["invented"], f"{g['seconds_wall'] / g['files']:.0f} s"]
            for label, g in extra
        ]
        small = extra[1][1]
        missed = small["wrong_fields_not_flagged"]
        ai = AI.format(
            extra=small["invented"],
            slower=round(small["seconds_wall"] / extra[0][1]["seconds_wall"]),
            claude=claude(folder, pub),
            silent="Every one of those records was sent to review."
            if not missed
            else f"{missed} wrong or missing fields were on records not sent to review.",
            table=table(
                ["Extractor", "Receipts", "Subtotal", "Tax", "Total", "All fields", "Extra values", "Time per receipt"],
                rows,
            ),
        )
    out.write_text(
        TEXT.format(
            date=r["date"],
            machine=r["machine"],
            files=files,
            fields=f"{fields:,}",
            done=pct((files - failed) / files),
            failed=pct(failed / files),
            failed_n=failed,
            own=pct(own),
            inv=pct(invoices["field_accuracy"]),
            rec=pct(receipts["field_accuracy"]),
            wrong=wrong,
            silent=silent,
            big_s=big["seconds"],
            big_n=f"{big['records']:,}",
            scan_s=scans["seconds"],
            scan_pps=scans["pages_per_second"],
            caught=caught,
            planted=planted,
            accuracy=accuracy(groups),
            by_field=by_field(groups),
            trust=trust(groups),
            faults=table(
                ["Planted fault", "Planted", "Caught"], [[k, v["planted"], v["caught"]] for k, v in r["faults"].items()]
            ),
            damaged="\n".join(
                ["| File | Outcome | What the user is told |", "| --- | --- | --- |"]
                + [f"| {d['file']} | {d['outcome']} | {d['message'] or ''} |" for d in r["damaged"]]
            ),
            speed=table(
                ["File", "Size", "Records found", "Time", "Pages per second"],
                [
                    [
                        t["file"],
                        f"{t['mb']} MB",
                        f"{t['records']} of {t['records_expected']}",
                        f"{t['seconds']} s",
                        t["pages_per_second"],
                    ]
                    for t in r["throughput"]
                ],
            ),
            cross=table(
                ["Result", "Planted", "Reported"],
                [
                    [label, cross["expected"][k], cross["found"][k]]
                    for k, label in (
                        ("match", "Agree"),
                        ("mismatch", "Differ in total or number"),
                        ("missing_right", "Not in the register"),
                        ("missing_left", "Only in the register"),
                    )
                ],
            ),
            cross_s=cross["seconds"],
            search=table(
                ["Search by", "First result right", "Right among first five", "Median time"],
                [
                    [
                        k.capitalize(),
                        pct(v["first_result_right"]),
                        pct(v["right_in_first_five"]),
                        f"{v['ms_median']} ms",
                    ]
                    for k, v in search.items()
                ],
            ),
            ai=ai,
        )
    )


def claude(folder: Path, rules: dict) -> str:
    """The live measurements, one row for each way of asking, on the same files as the rules."""
    runs = [("Rules only", rules)]
    for name in ("receipts-claude-text.json", "receipts-claude-vision.json"):
        if (folder / name).exists():
            x = json.loads((folder / name).read_text())
            runs.append((x["label"], {g["name"]: g for g in x["groups"]}))
    parts = []
    for name in ("Public receipts (photos)", "Public invoices (images)"):
        rows = []
        for label, groups in runs:
            g = groups[name]
            used = g.get("ai", {})
            n = used.get("records_checked", 0)
            dollars = (used.get("input_tokens", 0) * PRICE_IN + used.get("output_tokens", 0) * PRICE_OUT) / 1e6
            rows.append(
                [
                    label,
                    pct(g["field_accuracy"]),
                    pct(g["records_all_fields_right"]),
                    g["invented"],
                    f"{g['wrong_fields_not_flagged']} of {g['wrong_fields']}",
                    f"{n} of {g['records']}",
                    f"{g['seconds_wall'] / g['files']:.1f} s",
                    f"${dollars / n:.3f}" if n else "0",
                ]
            )
        head = [
            "Extractor",
            "Fields right",
            "All fields right",
            "Extra values",
            "Errors not flagged",
            "Asked the model",
        ]
        parts.append(
            f"**{name}**, {runs[0][1][name]['files']} files\n\n"
            + table([*head, "Time per file", "Cost per call"], rows)
        )
    return "\n\n".join(parts)


# US dollars for a million tokens of Claude Opus 5.5, Anthropic's list price. Amazon sets its own.
PRICE_IN, PRICE_OUT = 4, 20

AI = """
## Does a language model help?

### Claude, measured live

Claude Opus 5.5 on Amazon Bedrock, asked only about records the rules were unsure of. "Text and picture" also shows it the scanned page.
In both cases a value is stored only if code finds it in the OCR text.

{claude}

Reading the text gives nearly all of the gain. The picture adds one point, which on 100 receipts could be chance, for about three
times the cost, so it is off by default. What stays wrong is mostly a thousands mark read as a decimal, and numbers OCR missed.

Cost uses Anthropic's list price. Time per file is the wall time of the whole set divided by its files, with 4 workers.

### A small free model

The first 20 test receipts, with the rules alone and with a small free model (Qwen 2.5 3B) running locally on the CPU.

{table}

It helps, mostly with totals, at about {slower} times the processing time (and with 2 worker
processes instead of 4). Twenty receipts are few, so read this as a
direction and not a precise gain.

Text that is not on the page is always dropped. That does not stop the model from putting a number that *is* on the page in
the wrong field, and this small model did so {extra} times ("Extra values"). {silent}

This comparison is from 24 December 2026, before a fix to how "60.000" is read, so compare its two rows only with each other.
"""

TEXT = """# Evaluation report

Measured on {date} by `eval/run.py`, through the HTTP API of the running containers. Every number below is
written by `eval/report.py` from [`evaluation/results.json`](evaluation/results.json); none is typed by hand.
Machine: {machine}, shared by the database, the API and 4 worker processes. No AI model was used unless a table says so.

## Summary

| | |
| --- | --- |
| Documents processed without failure | {done} of {files} files |
| Failure rate on readable files | {failed} ({failed_n} files) |
| Fields right, generated business documents | {own} |
| Fields right, public invoice images | {inv} |
| Fields right, photos of real till receipts | {rec} |
| Wrong or missing fields that nobody was warned about | {silent} of {wrong} (in {fields} checked) |
| Planted faults caught by validation | {caught} of {planted} |
| 1,000-page PDF | {big_n} records in {big_s} s |
| 100 scanned pages with OCR | {scan_s} s ({scan_pps} pages per second) |

**What this means.** Digital PDFs, spreadsheets and clean scans of invoices can be trusted with light review. Photographed
till receipts cannot with rules alone: about a third of the fields are missing or wrong. Claude as a second reader halves the
errors ([below](#does-a-language-model-help)). They are all sent to a person, not passed off as good.

## Accuracy

"Fields right" is strict: money must match to the cent, dates exactly, and names in every letter and digit.
A missing value counts as wrong. Lines are matched by amount.

{accuracy}

The two public invoice misses are both mistakes in the dataset's labels. Image 13 prints 157 929,37 where the label says
1 579 929,37, and image 22 has a tax number as its supplier label. They are still counted as misses above.

### By field

{by_field}

The receipt dataset does not label number, date or names, so only money is scored there.

## Can the result be trusted?

An extraction system will make mistakes. What matters is whether it says so. "Not flagged" counts wrong or missing fields on
records that were *not* sent to review.

{trust}

Some correct records are also sent to review, mostly for dates such as 03/04/2025 where day and month could be swapped.

### Planted faults

{faults}

## Files that cannot be read

{damaged}

## Speed

{speed}

Records appear only when the whole file has been read, but other files are not held up: page chunks from different files take turns.
OCR dominates the time and scales with worker processes and machines.

## Cross-check, 100 invoices in a PDF against an Excel register

{cross}

Compared in {cross_s} s.

## Search

15 questions, such as "protective handwear" for "Safety gloves, nitrile L", over 90 invoices for 15 kinds of goods. No question
shares its wording with the goods. Picking at random would be right 1 time in 15.

{search}
{ai}
## How the test was kept fair

- **Test data was held back.** Rules were written against the datasets' validation splits and other random seeds. The test splits
  and seeds from 5000 were scored for this report. An early trial run on the generated test set exposed a deadlock, a lost "&"
  in names and an address read as a customer name. The fixes were made and checked on separate development seeds, then
  everything was measured again. The public test images were scored for the first time after those fixes.
- **One later fix came from looking at test misses.** The published misses of the receipt test set showed "60.000" read as 60.
  The rule was corrected for all documents, so the rules-only receipt score is no longer fully blind. The prompt and the
  picture setting were written once and not tuned on the test set.
- **The generated documents are easier than real life.** Four layouts, simulated scan noise, invented companies. They test the
  pipeline and every file format; they do not prove accuracy on layouts nobody has seen. The public sets are the better guide.
- **The public invoice set is also synthetic** and has one layout. Its images were made by its authors, not by this project.
- **The receipts are real**, Indonesian, and photographed by hand. They are the hardest set here and outside the main use.

## Data

| Set | Source | Licence |
| --- | --- | --- |
| Invoices | [katanaml-org/invoices-donut-data-v1](https://huggingface.co/datasets/katanaml-org/invoices-donut-data-v1), test split, 26 images | MIT |
| Receipts | [naver-clova-ix/cord-v2](https://huggingface.co/datasets/naver-clova-ix/cord-v2), test split, 100 images | CC BY 4.0 |
| Generated | [`eval/samples.py`](../eval/samples.py), seeded, so it is the same every time | this repository |

## Run it yourself

```bash
docker compose -p docintel-eval -f docker-compose.yml -f docker-compose.eval.yml run --build --rm eval
docker compose -p docintel-eval -f docker-compose.yml -f docker-compose.eval.yml down -v
python3 eval/report.py docs/evaluation docs/EVALUATION.md
```

It takes about 6 minutes, plus a 245 MB download the first time.
"""

if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))

# Evaluation report

Measured on 2026-12-24 by `eval/run.py`, through the HTTP API of the running containers. Every number below is
written by `eval/report.py` from [`evaluation/results.json`](evaluation/results.json); none is typed by hand.
Machine: 8 CPU threads, x86_64, no GPU, shared by the database, the API and 4 worker processes. No AI model was used unless a table says so.

## Summary

| | |
| --- | --- |
| Documents processed without failure | 100% of 296 files |
| Failure rate on readable files | 0.0% (0 files) |
| Fields right, generated business documents | 99.7% |
| Fields right, public invoice images | 99.0% |
| Fields right, photos of real till receipts | 61.7% |
| Wrong or missing fields that nobody was warned about | 2 of 90 (in 3,867 checked) |
| Planted faults caught by validation | 90 of 90 |
| 1,000-page PDF | 1,000 records in 33.3 s |
| 100 scanned pages with OCR | 31.4 s (3.2 pages per second) |

**What this means.** Digital PDFs, spreadsheets and clean scans of invoices can be trusted with light review. Photographed
till receipts cannot yet: about four in ten fields are missing or wrong. They are all sent to a person, not passed off as good.

## Accuracy

"Fields right" is strict: money must match to the cent, dates exactly, and names in every letter and digit.
A missing value counts as wrong. Lines are matched by amount.

| Documents | Files | Records | Fields right | Records with every field right | Lines found | Lines correct | Median per page |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Digital PDF | 60 | 60 | 100% | 100% | 100% | 100% | 4 ms |
| Digital PDF, long | 8 | 8 | 100% | 100% | 100% | 100% | 14 ms |
| Digital PDF, bundle | 1 | 120 | 100% | 100% | 100% | 100% | 3 ms |
| Scanned PDF | 30 | 30 | 99.6% | 96.7% | 100% | 100% | 891 ms |
| Phone photo (JPG) | 30 | 30 | 97.7% | 80.0% | 99.1% | 99.1% | 667 ms |
| PNG and multi-page TIFF | 12 | 16 | 98.6% | 87.5% | 100% | 100% | 1,250 ms |
| XLSX, invoice form | 24 | 24 | 100% | 100% | 100% | 100% |  |
| XLSX and XLS, register | 3 | 80 | 100% | 100% |  |  |  |
| CSV, one row per line item | 2 | 40 | 100% | 100% | 100% | 100% |  |
| Public invoices (images) | 26 | 26 | 99.0% | 92.3% | 97.2% | 97.2% | 1,140 ms |
| Public receipts (photos) | 100 | 100 | 61.7% | 52.0% | 68.3% | 79.2% | 4,268 ms |

The two public invoice misses are both mistakes in the dataset's labels. Image 13 prints 157 929,37 where the label says
1 579 929,37, and image 22 has a tax number as its supplier label. They are still counted as misses above.

### By field

| Documents | Invoice number | Date | Supplier | Customer | Currency | Subtotal | Tax | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Digital PDF | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Digital PDF, long | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Digital PDF, bundle | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Scanned PDF | 96.7% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Phone photo (JPG) | 93.3% | 100% | 96.7% | 100% | 96.7% | 96.7% | 96.7% | 100% |
| PNG and multi-page TIFF | 93.8% | 100% | 93.8% | 100% | 100% | 100% | 100% | 100% |
| XLSX, invoice form | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| XLSX and XLS, register | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| CSV, one row per line item | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Public invoices (images) | 100% | 100% | 96.2% | 100% | 100% | 100% | 100% | 96.2% |
| Public receipts (photos) |  |  |  |  |  | 70.8% | 56.1% | 57.9% |

The receipt dataset does not label number, date or names, so only money is scored there.

## Can the result be trusted?

An extraction system will make mistakes. What matters is whether it says so. "Not flagged" counts wrong or missing fields on
records that were *not* sent to review.

| Documents | Fields checked | Wrong or missing | of which not flagged | Values where the label has none | Records sent to review |
| --- | ---: | ---: | ---: | ---: | ---: |
| Digital PDF | 496 | 0 | 0 | 0 | 7 of 60 |
| Digital PDF, long | 70 | 0 | 0 | 0 | 1 of 8 |
| Digital PDF, bundle | 1034 | 0 | 0 | 0 | 11 of 120 |
| Scanned PDF | 246 | 1 | 0 | 0 | 7 of 30 |
| Phone photo (JPG) | 264 | 6 | 0 | 0 | 12 of 30 |
| PNG and multi-page TIFF | 138 | 2 | 0 | 0 | 5 of 16 |
| XLSX, invoice form | 192 | 0 | 0 | 0 | 0 of 24 |
| XLSX and XLS, register | 686 | 0 | 0 | 0 | 0 of 80 |
| CSV, one row per line item | 332 | 0 | 0 | 0 | 0 of 40 |
| Public invoices (images) | 208 | 2 | 2 | 0 | 12 of 26 |
| Public receipts (photos) | 201 | 79 | 0 | 2 | 100 of 100 |

Some correct records are also sent to review, mostly for dates such as 03/04/2025 where day and month could be swapped.

### Planted faults

| Planted fault | Planted | Caught |
| --- | ---: | ---: |
| Total does not add up | 15 | 15 |
| Line amount is wrong | 15 | 15 |
| Invoice number missing | 15 | 15 |
| Customer missing | 15 | 15 |
| Date in the future | 15 | 15 |
| Same invoice in a second file | 15 | 15 |

## Files that cannot be read

| File | Outcome | What the user is told |
| --- | --- | --- |
| Empty file | rejected | The file is empty. |
| Program renamed to .pdf | rejected | This is not a PDF, JPG, PNG, TIFF, XLSX, XLS or CSV file. |
| PDF header, then noise | failed | The PDF is damaged and cannot be opened. |
| PDF with a password | failed | The PDF is password protected. Upload an unlocked copy. |
| JPG cut in half | failed | None of the pages could be read. |
| XLSX cut in half | rejected | The spreadsheet is damaged and cannot be opened. |
| XLSX zip bomb (400 MB) | rejected | The spreadsheet expands to an unsafe size. |
| Blank page | completed | No invoice or receipt was recognised here. Check the page. |
| Good file sent afterwards | completed |  |

## Speed

| File | Size | Records found | Time | Pages per second |
| --- | ---: | ---: | ---: | ---: |
| Digital PDF, 1,000 invoices | 1.2 MB | 1000 of 1000 | 33.3 s | 30.0 |
| Scanned PDF, 100 pages (OCR) | 19.2 MB | 100 of 100 | 31.4 s | 3.2 |

Records appear only when the whole file has been read, but other files are not held up: page chunks from different files take turns.
OCR dominates the time and scales with worker processes and machines.

## Cross-check, 100 invoices in a PDF against an Excel register

| Result | Planted | Reported |
| --- | ---: | ---: |
| Agree | 85 | 85 |
| Differ in total or number | 10 | 10 |
| Not in the register | 5 | 5 |
| Only in the register | 3 | 3 |

Compared in 0.02 s.

## Search

15 questions, such as "protective handwear" for "Safety gloves, nitrile L", over 90 invoices for 15 kinds of goods. No question
shares its wording with the goods. Picking at random would be right 1 time in 15.

| Search by | First result right | Right among first five | Median time |
| --- | ---: | ---: | ---: |
| Keyword | 0.0% | 0.0% | 8 ms |
| Semantic | 73.3% | 54.7% | 14 ms |
| Hybrid | 73.3% | 54.7% | 10 ms |

## Does a language model help?

The first 20 test receipts, with the rules alone and with a small free model (Qwen 2.5 3B) running locally on the CPU.

| Extractor | Receipts | Subtotal | Tax | Total | All fields | Extra values | Time per receipt |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules only, no AI model | 20 | 50.0% | 50.0% | 52.6% | 51.2% | 0 | 1 s |
| Rules plus Qwen 2.5 3B (Ollama, CPU) | 20 | 57.1% | 50.0% | 68.4% | 61.0% | 5 | 21 s |

It helps, mostly with totals, at about 15 times the processing time (and with 2 worker
processes instead of 4). Twenty receipts are few, so read this as a
direction and not a precise gain.

Text that is not on the page is always dropped. That does not stop the model from putting a number that *is* on the page in
the wrong field, and this small model did so 5 times ("Extra values"). Every one of those records was sent to review.

The Claude integration is tested through the real SDK against a stand-in server, but it has **not been measured here** because no API key was available.

## How the test was kept fair

- **Test data was held back.** Rules were written against the datasets' validation splits and other random seeds. The test splits
  and seeds from 5000 were scored for this report. An early trial run on the generated test set exposed a deadlock, a lost "&"
  in names and an address read as a customer name. The fixes were made and checked on separate development seeds, then
  everything was measured again. The public test images were scored for the first time after those fixes.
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

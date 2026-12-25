# Evaluation report

Measured on 2026-12-25 by `eval/run.py`, through the HTTP API of the running containers. Every number below is
written by `eval/report.py` from [`evaluation/results.json`](evaluation/results.json); none is typed by hand.
Machine: 4 CPU threads, aarch64, no GPU, shared by the database, the API and 4 worker processes. No AI model was used unless a table says so.

## Summary

| | |
| --- | --- |
| Documents processed without failure | 100% of 296 files |
| Failure rate on readable files | 0.0% (0 files) |
| Fields right, generated business documents | 99.7% |
| Fields right, public invoice images | 99.0% |
| Fields right, photos of real till receipts | 64.7% |
| Wrong or missing fields that nobody was warned about | 2 of 85 (in 3,867 checked) |
| Planted faults caught by validation | 90 of 90 |
| 1,000-page PDF | 1,000 records in 13.6 s |
| 100 scanned pages with OCR | 24.5 s (4.1 pages per second) |

**What this means.** Digital PDFs, spreadsheets and clean scans of invoices can be trusted with light review. Photographed
till receipts cannot with rules alone: about a third of the fields are missing or wrong. Claude as a second reader halves the
errors ([below](#does-a-language-model-help)). They are all sent to a person, not passed off as good.

## Accuracy

"Fields right" is strict: money must match to the cent, dates exactly, and names in every letter and digit.
A missing value counts as wrong. Lines are matched by amount.

| Documents | Files | Records | Fields right | Records with every field right | Lines found | Lines correct | Median per page |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Digital PDF | 60 | 60 | 100% | 100% | 100% | 100% | 1 ms |
| Digital PDF, long | 8 | 8 | 100% | 100% | 100% | 100% | 2 ms |
| Digital PDF, bundle | 1 | 120 | 100% | 100% | 100% | 100% | 1 ms |
| Scanned PDF | 30 | 30 | 99.6% | 96.7% | 100% | 100% | 760 ms |
| Phone photo (JPG) | 30 | 30 | 97.7% | 80.0% | 98.3% | 98.3% | 454 ms |
| PNG and multi-page TIFF | 12 | 16 | 97.8% | 81.2% | 100% | 100% | 851 ms |
| XLSX, invoice form | 24 | 24 | 100% | 100% | 100% | 100% |  |
| XLSX and XLS, register | 3 | 80 | 100% | 100% |  |  |  |
| CSV, one row per line item | 2 | 40 | 100% | 100% | 100% | 100% |  |
| Public invoices (images) | 26 | 26 | 99.0% | 92.3% | 97.2% | 97.2% | 780 ms |
| Public receipts (photos) | 100 | 100 | 64.7% | 51.0% | 69.5% | 78.8% | 1,818 ms |

The two public invoice misses are both mistakes in the dataset's labels. Image 13 prints 157 929,37 where the label says
1 579 929,37, and image 22 has a tax number as its supplier label. They are still counted as misses above.

### By field

| Documents | Invoice number | Date | Supplier | Customer | Currency | Subtotal | Tax | Total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Digital PDF | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Digital PDF, long | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Digital PDF, bundle | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Scanned PDF | 96.7% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Phone photo (JPG) | 90.0% | 100% | 96.7% | 100% | 100% | 96.7% | 96.7% | 100% |
| PNG and multi-page TIFF | 93.8% | 100% | 87.5% | 100% | 100% | 100% | 100% | 100% |
| XLSX, invoice form | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| XLSX and XLS, register | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| CSV, one row per line item | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
| Public invoices (images) | 100% | 100% | 96.2% | 100% | 100% | 100% | 100% | 96.2% |
| Public receipts (photos) |  |  |  |  |  | 72.3% | 61.0% | 61.1% |

The receipt dataset does not label number, date or names, so only money is scored there.

## Can the result be trusted?

An extraction system will make mistakes. What matters is whether it says so. "Not flagged" counts wrong or missing fields on
records that were *not* sent to review.

| Documents | Fields checked | Wrong or missing | of which not flagged | Values where the label has none | Records sent to review |
| --- | ---: | ---: | ---: | ---: | ---: |
| Digital PDF | 496 | 0 | 0 | 0 | 7 of 60 |
| Digital PDF, long | 70 | 0 | 0 | 0 | 1 of 8 |
| Digital PDF, bundle | 1034 | 0 | 0 | 0 | 11 of 120 |
| Scanned PDF | 246 | 1 | 0 | 0 | 5 of 30 |
| Phone photo (JPG) | 264 | 6 | 0 | 0 | 11 of 30 |
| PNG and multi-page TIFF | 138 | 3 | 0 | 0 | 5 of 16 |
| XLSX, invoice form | 192 | 0 | 0 | 0 | 0 of 24 |
| XLSX and XLS, register | 686 | 0 | 0 | 0 | 0 of 80 |
| CSV, one row per line item | 332 | 0 | 0 | 0 | 0 of 40 |
| Public invoices (images) | 208 | 2 | 2 | 0 | 12 of 26 |
| Public receipts (photos) | 201 | 73 | 0 | 2 | 100 of 100 |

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
| Digital PDF, 1,000 invoices | 1.2 MB | 1000 of 1000 | 13.6 s | 73.6 |
| Scanned PDF, 100 pages (OCR) | 19.2 MB | 100 of 100 | 24.5 s | 4.1 |

Records appear only when the whole file has been read, but other files are not held up: page chunks from different files take turns.
OCR dominates the time and scales with worker processes and machines.

## Cross-check, 100 invoices in a PDF against an Excel register

| Result | Planted | Reported |
| --- | ---: | ---: |
| Agree | 85 | 85 |
| Differ in total or number | 10 | 10 |
| Not in the register | 5 | 5 |
| Only in the register | 3 | 3 |

Compared in 0.06 s.

## Search

15 questions, such as "protective handwear" for "Safety gloves, nitrile L", over 90 invoices for 15 kinds of goods. No question
shares its wording with the goods. Picking at random would be right 1 time in 15.

| Search by | First result right | Right among first five | Median time |
| --- | ---: | ---: | ---: |
| Keyword | 0.0% | 0.0% | 4 ms |
| Semantic | 73.3% | 54.7% | 8 ms |
| Hybrid | 73.3% | 54.7% | 4 ms |

## Does a language model help?

### Claude, measured live

Claude Opus 5.5 on Amazon Bedrock, asked only about records the rules were unsure of. "Text and picture" also shows it the scanned page.
In both cases a value is stored only if code finds it in the OCR text.

**Public receipts (photos)**, 100 files

| Extractor | Fields right | All fields right | Extra values | Errors not flagged | Asked the model | Time per file | Cost per call |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules only | 64.7% | 51.0% | 2 | 0 of 73 | 0 of 100 | 0.7 s | 0 |
| Rules plus Claude Opus 5.5, text only | 84.1% | 75.0% | 3 | 0 of 35 | 100 of 100 | 1.5 s | $0.004 |
| Rules plus Claude Opus 5.5, text and picture | 85.1% | 76.0% | 3 | 0 of 33 | 100 of 100 | 1.6 s | $0.014 |

**Public invoices (images)**, 26 files

| Extractor | Fields right | All fields right | Extra values | Errors not flagged | Asked the model | Time per file | Cost per call |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rules only | 99.0% | 92.3% | 0 | 2 of 2 | 0 of 26 | 0.2 s | 0 |
| Rules plus Claude Opus 5.5, text only | 99.0% | 92.3% | 0 | 2 of 2 | 12 of 26 | 0.9 s | $0.010 |
| Rules plus Claude Opus 5.5, text and picture | 99.0% | 92.3% | 0 | 2 of 2 | 12 of 26 | 1.1 s | $0.029 |

Reading the text gives nearly all of the gain. The picture adds one point, which on 100 receipts could be chance, for about three
times the cost, so it is off by default. What stays wrong is mostly a thousands mark read as a decimal, and numbers OCR missed.

Cost uses Anthropic's list price. Time per file is the wall time of the whole set divided by its files, with 4 workers.

### A small free model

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

This comparison is from 24 December 2026, before a fix to how "60.000" is read, so compare its two rows only with each other.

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

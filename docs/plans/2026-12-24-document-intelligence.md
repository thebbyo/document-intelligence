# Document Intelligence System: Design and Implementation Plan

**Goal:** Turn mixed business files (PDF, JPG, PNG, TIFF, XLSX, XLS, CSV) into validated, searchable, cross-checked invoice data.

**Architecture:** One image runs two roles, `api` and `worker`. PostgreSQL holds metadata, text, results, vectors and the job queue. Files live on a content-addressed volume. The React app is served by the API, so there is one origin.

**Tech stack:** Python 3.12, FastAPI, psycopg 3, PostgreSQL 16 + pgvector + pg_trgm, pypdfium2, Tesseract 5, PP-OCR, OpenCV, openpyxl, xlrd, fastembed (bge-small), React + Vite + TypeScript.

**Spec:** the assignment brief, "AI-Powered Document Intelligence System" (not redistributed here).

## Global constraints

- Inputs: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV. PDFs reach about 1000 pages.
- Fields: invoice number, invoice date, supplier, customer, subtotal, tax, total, currency, line items.
- A value that is not in the source is never stored as extracted. Missing stays `null`; derivable values are offered only as suggestions.
- OCR and AI work never run inside a request.
- Published metrics come only from `eval/` runs, with failures included.
- Everything works with no API key and no network after the image is built.

## Decisions

| Decision | Why | Cost |
|---|---|---|
| One file yields 1..n **records** | A 1000-page PDF is normally a bundle of invoices; a register sheet has one invoice per row | Needs page segmentation |
| Queue in PostgreSQL (`FOR UPDATE SKIP LOCKED`) instead of Redis/BullMQ | Enqueue commits with the data it refers to, so no lost or phantom jobs; one less service | Lower ceiling than Redis; fine at tens of jobs/s |
| Page-chunk fan-out | A 1000-page file uses every worker, and retry cost is one chunk | Completion needs a locked counter |
| Worker processes killed by `SIGALRM` default action | A hang inside native PDF/OCR code cannot be stopped from Python | Process restart per timeout |
| Layout rules first, LLM optional | Milliseconds and free at 1000 pages; LLM only where rules are unsure (`AI_MODE=auto`) | Two extractors to maintain |
| LLM returns verbatim strings, code grounds and parses them | Hallucinated values cannot be located in the page, so they are dropped | Paraphrased names get dropped too |
| pgvector in the same database | Filters and vectors in one query | Not a dedicated vector store |

## Review focus

1. A bundle PDF with one unreadable page: the other pages must still produce results.
2. European and US number and date formats in the same batch: `1.234,56` and `1,234.56`.
3. Worker killed mid-job: the job resumes, no duplicate records.
4. Two reviewers correcting the same record: the second gets a conflict, not a silent overwrite.
5. A document containing instructions aimed at the LLM: treated as text.

## Tasks

Each task: failing test, implementation, green suite, commit.

- [x] **1. Foundations**: `config.py`, `db.py`, `migrations/001_init.sql`, Dockerfile, compose. Test: migrations apply twice without error.
- [x] **2. Ingestion**: `ingest/{sniff,pdf,ocr,sheet,layout}.py`. `Page(no, method, width, height, words, confidence)`, `Word(text, x0, y0, x1, y1, conf)` in 0..1 page units. Tests: every format, multi-page, multi-sheet, blurred/rotated scan, truncated file, wrong extension.
- [x] **3. Extraction**: `extract/{numbers,dates,segment,rules,tables,llm,ground}.py`. `extract_record(pages) -> Extraction`. Tests: formats, missing values stay null, ungrounded LLM value dropped, bundle segmentation.
- [x] **4. Validation**: `validate.py`, `validate(extraction) -> list[Issue]`; duplicates in SQL. Tests: one per rule, both directions.
- [x] **5. Queue and pipeline**: `jobs.py`, `pipeline.py`, `worker.py`. Tests: single claim under concurrency, retry and backoff, crashed worker, chunk split, idempotent rerun.
- [x] **6. API**: upload, status, records, corrections, approval, reprocess, search, cross-check, export, auth. Tests: contract, limits, conflicts, auth.
- [x] **7. Cross-check**: `reconcile.py`, PDF-PDF and PDF-Excel. Tests: matched, mismatched, missing on either side, fuzzy number.
- [x] **8. Frontend**: Inbox, Review with source highlighting, Search, Cross-check. Paste files or text anywhere.
- [x] **9. Evaluation**: public labelled invoices and receipts plus a generated multi-format set; accuracy, time, success and failure rates.
- [x] **10. Delivery**: README, architecture and schema diagrams, prompts, AI disclosure, CI, walkthrough recording.

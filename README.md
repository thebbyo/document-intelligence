# Document desk

Turns a pile of business documents into checked, searchable invoice data. Drop in PDFs, scans, phone photos, Excel or CSV files.
It reads them, extracts the fields, checks the arithmetic, points out what looks wrong, and lets a person fix it with the
original page beside the form.

[![Walkthrough](docs/walkthrough/walkthrough.gif)](docs/walkthrough/walkthrough.mp4)

*[Watch the full walkthrough](docs/walkthrough/walkthrough.mp4)*

## Start it

You need Docker. No API key, account or internet connection is needed once the image is built.

```bash
docker compose up --build
```

Open **http://localhost:8000** and press **Try sample files**. The first build takes a few minutes.
The sample files contain planted mistakes, so there is something to find.

## What it does

| | |
| --- | --- |
| **Reads** | PDF (text or scanned), JPG, PNG, TIFF, XLSX, XLS, CSV. Many pages, many sheets, tilted scans, shadowed photos |
| **Splits** | One PDF holding 1,000 invoices becomes 1,000 records. So does a register with 1,000 rows |
| **Extracts** | Invoice number, date, supplier, customer, subtotal, discount, shipping, tax, total, currency, line items |
| **Shows its source** | Point at a field and its place on the page lights up, or its cell in the spreadsheet |
| **Checks** | Missing fields, unreadable numbers, totals and lines that do not add up, duplicates, unclear or future dates, weak OCR |
| **Cross-checks** | PDF against PDF, or PDF against Excel, down to single lines: what differs, what is missing, what was mistyped, what could not be compared |
| **Finds** | Exact words, filters, or meaning: "protective handwear" finds "Safety gloves, nitrile L" |
| **Recovers** | A crashed worker, a damaged page or a broken file costs that piece of work and nothing else |

It also accepts paste: press Ctrl+V anywhere with a screenshot, a file or the text of an email.

## Measured results

From the [evaluation report](docs/EVALUATION.md), which also covers what does not work well.

| | |
| --- | --- |
| Generated documents in every format, 408 records | 99.7% of fields right |
| Public invoice images, held-out test set | 99.0% of fields right |
| Photos of real till receipts, held-out test set | **64.7%** of fields right with rules alone, **84.1%** with Claude as second reader. Every one sent to review |
| Planted faults caught | 90 of 90 |
| 1,000-page PDF | 14 seconds on 4 worker processes, no GPU |

## The one idea behind it

**The system copies, it does not guess.** Every extracted value keeps the page, position and exact text it came from. If
something is missing, it stays empty. When the missing number can be worked out from the others, it is offered as a button for a
person to press, never filled in.

The same rule covers the optional language model. It may only copy text from the page. Code then looks for that text on the
page and drops whatever it cannot find, including a number whose decimal point or minus sign has moved.

Two values are interpreted, and the record says so when it happens. Tax printed in parts, such as CGST and SGST, is stored as
their sum. A bare "$" is stored as USD, with a note that it is an assumption.

## Add a language model (optional)

By default the system uses layout rules, which take milliseconds and cost nothing. A model can be asked for a second opinion on
the records the rules are unsure about. Copy `.env.example` to `.env` and choose one:

```bash
# Claude, with a key from https://platform.claude.com
AI_PROVIDER=anthropic
AI_MODEL=claude-opus-5-6
AI_API_KEY=...

# or Claude in your own AWS account, through Amazon Bedrock
AI_PROVIDER=bedrock
AI_MODEL=us.anthropic.claude-opus-5-5
AI_REGION=us-east-1

# or free and local, then start with: docker compose --profile ai up
AI_PROVIDER=openai
AI_MODEL=qwen2.5:3b
AI_BASE_URL=http://ollama:11434/v1
AI_TIMEOUT_S=280
```

Any server with the OpenAI chat format works through `AI_BASE_URL`. If you use a cloud model, page text is sent to that provider.
`AI_VISION=true` also sends Claude the picture of each scanned page; in our test that added little for its cost.
Without one, nothing leaves your machine. (Claude Opus 5.6 requires 30-day data retention at the provider.)

For Bedrock, AWS credentials stay out of every file: export `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` and, for temporary
ones, `AWS_SESSION_TOKEN` in the shell that runs `docker compose up`. Only the worker receives them.

## Tests

```bash
docker compose -f docker-compose.test.yml run --build --rm tests   # backend, against a real PostgreSQL
cd frontend && npm ci && npm test                                  # frontend, needs Node 22
python3 eval/smoke.py http://localhost:8000 frontend/public/samples  # a running system, end to end
```

The latest output is in [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md). [CI](.github/workflows/ci.yml) runs all three on every push.

## Before you put it on a network

It listens on localhost only, with no sign-in. To share it, set these in `.env` and put it behind HTTPS:

```bash
API_KEYS=dana:$(openssl rand -hex 24),sam:...   # one key per person; the name goes into the audit trail
POSTGRES_PASSWORD=...
COOKIE_SECURE=true
DOCINTEL_BIND=0.0.0.0
```

Write the generated key itself in the file: `.env` does not run commands.

PostgreSQL sets its password only when its volume is first created. If you have already started the app, change it there too,
then run `docker compose up -d` again:

```bash
docker compose exec db psql -U docintel -c "ALTER ROLE docintel PASSWORD 'the new password'"
```

Use letters and digits in that password: it becomes part of a connection address.

## Where things are

| Read this | For |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Diagrams, database schema, how a file travels, design decisions, scaling, security, limits |
| [docs/EVALUATION.md](docs/EVALUATION.md) | Accuracy, speed, failure rates, and how they were measured |
| [docs/AI_USAGE.md](docs/AI_USAGE.md) | Prompts used, and how AI helped write this project |
| http://localhost:8000/api/docs | API reference, while the app is running |

```
backend/app/ingest     files to positioned words: PDF, OCR, spreadsheets
backend/app/extract    words to fields: layout rules, optional model, grounding
backend/app/api        HTTP endpoints
backend/app/*.py       validation, job queue, pipeline, worker, search, cross-check
frontend/src           React app
eval                   labelled document generator, scoring, reports
```

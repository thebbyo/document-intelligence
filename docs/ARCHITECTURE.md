# Architecture

## The system

```mermaid
flowchart LR
  B["Browser<br/>React app"] -->|HTTP| A
  C["Scripts"] -->|"HTTP + key"| A
  subgraph one image, two roles
    A["API<br/>FastAPI"]
    W["Worker<br/>supervisor + N processes"]
  end
  A -->|"metadata and job,<br/>one transaction"| D[("PostgreSQL 16<br/>data · job queue<br/>full text · vectors")]
  A -->|original file| F[("File volume<br/>named by SHA-256")]
  W -->|claims jobs, saves results| D
  W -->|reads originals, writes previews| F
  W -.->|"optional, unsure records only"| M["Language model<br/>Claude (API or Bedrock),<br/>OpenAI format or Ollama"]
```

The API process never opens a document beyond checking its type. Parsing, OCR and AI work happen in worker processes. The one
thing drawn on request, the picture of a digital PDF page, is made in a small process of its own, so a hostile file can end that
process but not the API.

## What happens to a file

```mermaid
flowchart TD
  U["Upload<br/>type checked by content, stored once per hash"] --> P["prepare<br/>count pages"]
  P -->|"PDF or image: one job per 10 pages"| R1["pages 1-10"] & R2["pages 11-20"] & R3["..."]
  P -->|"XLSX, XLS, CSV, text"| E
  R1 & R2 & R3 -->|"last one to finish"| E["extract<br/>split into records, read fields,<br/>validate, look for duplicates"]
  E --> V["Visible in the app"]
  E --> X["embed<br/>vectors for search"]
  E -.->|"unsure, and a model is set"| L["ai<br/>second reading, merged"]
  L --> X
```

**One page.** If a PDF page has a usable text layer it is read directly, in about 3 ms. Otherwise it is rendered, evened out,
levelled and read with Tesseract. If Tesseract is less than 80% sure, PP-OCR reads it again and the surer result is kept.

**One record.** Words become lines and columns by position. Labels are matched, and the value beside or beneath each is a
candidate. For money, the combination of subtotal, tax, discount, shipping and total that adds up is chosen over the best
single guess.

**A bundle.** A new record starts where the invoice number changes, where "Page 1 of n" appears, or where a new heading
follows a finished total.

## Database

```mermaid
erDiagram
  documents ||--o{ pages : has
  documents ||--o{ records : yields
  documents ||--o{ events : logs
  documents ||--o{ jobs : needs
  records ||--o{ line_items : lists
  records ||--o{ issues : raises
  issues }o--o| records : "points at duplicate"
  documents {
    uuid id PK
    char sha256 UK "same file is stored once"
    text filename
    text status "queued, processing, completed, completed_with_errors, failed"
    int pages_done "live progress"
    bool is_copy "loaded only to compare against"
  }
  pages {
    uuid document_id PK,FK
    int page_no PK
    text method "digital, ocr, sheet, text, failed"
    text text
    jsonb words "every word with its box"
    real confidence
    tsvector tsv
  }
  records {
    uuid id PK
    uuid document_id FK
    text origin "document or register row"
    int page_from
    int page_to
    text invoice_number
    date invoice_date
    text supplier_name
    text customer_name
    numeric subtotal
    numeric tax
    numeric total
    text currency
    jsonb evidence "per field: page, box, text, confidence, source"
    text status "valid, needs_review, approved"
    int version "stops two editors overwriting each other"
    tsvector tsv
    vector embedding "384 dimensions"
  }
  line_items {
    uuid record_id PK,FK
    int line_no PK
    text description
    numeric quantity
    numeric unit_price
    numeric amount
  }
  issues {
    bigint id PK
    uuid record_id FK
    text code
    text severity "error, warning, info"
    text message
    text suggestion "offered, never applied"
    uuid related_record_id FK
  }
  events {
    bigint id PK
    uuid document_id FK
    text type
    text actor
    jsonb data "old and new values"
  }
  jobs {
    bigint id PK
    uuid document_id FK
    text kind
    text status
    int attempts
    int priority
    timestamptz lease_until
  }
  reconciliations {
    uuid id PK
    uuid_array left_ids
    uuid_array right_ids
    jsonb summary
    jsonb rows
  }
```

The schema is plain SQL in [`migrations/`](../backend/app/migrations/), applied in order at start. Money is `numeric`, never a float.

## Decisions

| Decision | Why | What it costs |
| --- | --- | --- |
| **PostgreSQL is also the job queue** (`FOR UPDATE SKIP LOCKED`), not Redis with Celery or BullMQ | A file and its job are saved in one transaction, so neither can exist without the other. One service fewer to run | Fewer jobs per second than Redis. Jobs here take 10 ms to 30 s, so the queue is not the limit |
| **PostgreSQL is also the vector store** (pgvector) | Filters and meaning in one query, one backup, no syncing | A dedicated store scales further, past some tens of millions of records |
| **Rules first, model second** | Free, instant, repeatable, and each value has a position. Asking a model about 1,000 pages is slow and costs money | Unusual layouts need the model or a person |
| **The model returns quotes, code decides** | An invented value cannot be found on the page, so it is dropped. The place found must also mean the same number or date. Numbers are parsed by tested code, not by the model | A correct value the model rephrased is dropped too |
| **The model reads text; pictures are optional** (`AI_VISION`) | Measured on 100 receipts: text gained 19 points, the picture one more for three times the cost. Either way a value must be found in the OCR text | A number both OCR engines missed stays missing, and is sent to a person |
| **Cross-check goes down to the lines** | A halved quantity at twice the price leaves every total equal. Lines are paired by what they describe, in any order | Lines worded very differently in two copies are listed as one-sided |
| **Two OCR engines** | Tesseract is quicker on clean scans. On 28 receipts from the development set PP-OCR found 98% of printed numbers and the best Tesseract mode 64% | A bigger image, and 5 to 14 s for a hard photo |
| **Worker processes, not threads** | PDF and OCR libraries are native code: they can hang or crash. The kernel can always end a process | About 300 MB of memory each |
| **Files split into 10-page jobs** | A large file uses every worker, and a failure repeats 10 pages, not 1,000 | The last job to finish has to notice that it is last, which needs a row lock |
| **Raw SQL, no ORM** | Queue, search and duplicate checks are SQL problems. Every value is a bound parameter | No generated migrations |
| **FastAPI serves the built React app** | One origin: no CORS, a strict cookie, one container to deploy | The two are released together |

## Reliability

| What goes wrong | What happens |
| --- | --- |
| A page crashes or hangs the parser | The process is ended. After three tries the 10 pages are retried one by one, and only the bad page is marked unreadable |
| A worker or its container dies | Its jobs go back in the queue at once if the supervisor lives or restarts, otherwise when the lease ends (5½ minutes) |
| A slow worker finishes after its job was given away | Its transaction is rolled back, so results are never saved twice |
| The AI provider is down | The rule results stay, and the history says the AI check was skipped |
| Two people edit one record | The second gets a conflict message and keeps what they typed |
| Someone edits a record while its file is being read again | Refused with an explanation, because the record is about to be replaced |
| A register with 199,000 rows is saved | 82 s. Meanwhile other people's edits waited 5 s at most |
| A record was approved or corrected, and someone presses "Run again" | Refused until they confirm that the manual work may be thrown away |

## Security

- **Requests are judged by their headers first.** A caller without a key, or a request over the size limit, is refused before its
  body is read. Uploads in progress are buffered on disk, not in memory.
- **Uploads are untrusted.** Type is decided by content, not name. There are limits on size, pages, pixels and rows. Zip bombs are
  refused before unpacking. XML entities are not expanded. Originals are only ever offered as downloads, so an uploaded file
  cannot run in the app's origin.
- **Access** is by personal keys, compared in constant time, or a signed, HTTP-only, same-site cookie. Removing a key ends its
  sessions. Wrong keys are limited to 10 a minute.
- **The browser** gets a content security policy that allows only this server's own scripts.
- **CSV exports** neutralise cells that a spreadsheet would run as a formula.
- **Containers** run as a normal user with a read-only file system and no Linux capabilities.
- **Instructions hidden in a document** cannot make the model store something that is not on the page. They could still make it
  choose the wrong text that *is* on the page.
- **Nothing leaves the machine** unless a cloud model is configured. Embeddings and OCR are local.

## Scaling

| Load | Change |
| --- | --- |
| Thousands of documents a day | Nothing. OCR runs at about 3 pages a second on 4 processes, or roughly 250,000 pages a day |
| More OCR | `docker compose up --scale worker=4`, or workers on more machines with shared file storage |
| Several API servers | Move rate limiting to the load balancer: it is counted in each process |
| Millions of pages | Partition `pages`, and move files to object storage by replacing `storage.py` |

## Limits

- Till receipts photographed by hand are read poorly. See the [evaluation](EVALUATION.md).
- Rules know English labels, plus common German, French, Spanish and Indonesian ones. OCR has only English data installed; set
  `OCR_LANGUAGES` and add the Tesseract language package for others. Handwriting is not supported.
- One shared workspace: every signed-in person sees every document. There are no roles or tenants.
- Merged cells and very free-form spreadsheets may need manual work.
- There is no virus scanner. Files are parsed but never executed.

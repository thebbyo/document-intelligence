CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- One uploaded file.
CREATE TABLE documents (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    sha256        char(64) NOT NULL UNIQUE,
    filename      text NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('pdf','image','xlsx','xls','csv','text')),
    size_bytes    bigint NOT NULL,
    -- A second set of the same invoices, loaded to compare against; it never counts as a duplicate.
    is_copy       boolean NOT NULL DEFAULT false,
    status        text NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued','processing','completed','completed_with_errors','failed')),
    stage         text NOT NULL DEFAULT 'queued',
    page_count    int NOT NULL DEFAULT 0,
    pages_done    int NOT NULL DEFAULT 0,
    pages_failed  int NOT NULL DEFAULT 0,
    error         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz
);
CREATE INDEX documents_created_idx ON documents (created_at DESC);

-- One PDF page, image frame or worksheet, with the text and where each word sits.
CREATE TABLE pages (
    document_id   uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    page_no       int NOT NULL,
    label         text,
    method        text NOT NULL CHECK (method IN ('digital','ocr','sheet','text','failed')),
    text          text NOT NULL DEFAULT '',
    words         jsonb NOT NULL DEFAULT '[]',
    width         real NOT NULL DEFAULT 0,
    height        real NOT NULL DEFAULT 0,
    confidence    real,
    ms            int NOT NULL DEFAULT 0,
    error         text,
    tsv           tsvector GENERATED ALWAYS AS (to_tsvector('simple', left(text, 250000))) STORED,
    PRIMARY KEY (document_id, page_no)
);
CREATE INDEX pages_tsv_idx ON pages USING gin (tsv);

-- One invoice or receipt found inside a document. A bundle has many.
CREATE TABLE records (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id       uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    seq               int NOT NULL,
    ord               bigint GENERATED ALWAYS AS IDENTITY,
    -- 'register' rows list invoices that exist elsewhere, so they are never duplicates of them.
    origin            text NOT NULL DEFAULT 'document' CHECK (origin IN ('document','register')),
    kind              text NOT NULL CHECK (kind IN ('invoice','receipt','credit_note','other')),
    page_from         int NOT NULL,
    page_to           int NOT NULL,
    invoice_number    text,
    invoice_key       text,
    invoice_date      date,
    supplier_name     text,
    supplier_key      text,
    customer_name     text,
    subtotal          numeric(18,4),
    tax               numeric(18,4),
    discount          numeric(18,4),
    shipping          numeric(18,4),
    total             numeric(18,4),
    currency          text CHECK (currency ~ '^[A-Z]{3}$'),
    -- Per field: confidence, source, page, box and the exact source text.
    evidence          jsonb NOT NULL DEFAULT '{}',
    status            text NOT NULL DEFAULT 'needs_review'
                      CHECK (status IN ('valid','needs_review','approved')),
    extractor         text NOT NULL DEFAULT 'rules',
    version           int NOT NULL DEFAULT 1,
    search_text       text NOT NULL DEFAULT '',
    tsv               tsvector GENERATED ALWAYS AS (to_tsvector('simple', search_text)) STORED,
    embedding         vector(384),
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, seq)
);
CREATE INDEX records_invoice_key_idx ON records (invoice_key) WHERE invoice_key IS NOT NULL;
CREATE INDEX records_same_sale_idx ON records (supplier_key, total, invoice_date);
CREATE INDEX records_status_idx ON records (status, created_at DESC);
CREATE INDEX records_date_idx ON records (invoice_date);
CREATE INDEX records_tsv_idx ON records USING gin (tsv);
CREATE INDEX records_trgm_idx ON records USING gin (search_text gin_trgm_ops);
CREATE INDEX records_embedding_idx ON records USING hnsw (embedding vector_cosine_ops);

CREATE TABLE line_items (
    record_id     uuid NOT NULL REFERENCES records ON DELETE CASCADE,
    line_no       int NOT NULL,
    description   text,
    quantity      numeric(18,4),
    unit_price    numeric(18,4),
    amount        numeric(18,4),
    PRIMARY KEY (record_id, line_no)
);

-- Open validation findings; replaced each time a record is validated.
CREATE TABLE issues (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id     uuid NOT NULL REFERENCES records ON DELETE CASCADE,
    code          text NOT NULL,
    severity      text NOT NULL CHECK (severity IN ('error','warning','info')),
    field         text,
    message       text NOT NULL,
    suggestion    text,
    related_record_id uuid REFERENCES records ON DELETE CASCADE
);
CREATE INDEX issues_record_idx ON issues (record_id);
CREATE INDEX issues_related_idx ON issues (related_record_id);
CREATE INDEX issues_code_idx ON issues (code);

-- Append-only processing history and audit trail, including every manual correction.
CREATE TABLE events (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id   uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    record_id     uuid,
    type          text NOT NULL,
    actor         text NOT NULL DEFAULT 'system',
    message       text NOT NULL,
    data          jsonb NOT NULL DEFAULT '{}',
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX events_document_idx ON events (document_id, id);

CREATE TABLE jobs (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    document_id   uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    kind          text NOT NULL CHECK (kind IN ('prepare','pages','extract','embed','ai')),
    payload       jsonb NOT NULL DEFAULT '{}',
    status        text NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued','running','done','failed')),
    attempts      int NOT NULL DEFAULT 0,
    -- Position within its document, so a small file is not stuck behind a 1000-page one.
    priority      int NOT NULL DEFAULT 0,
    run_after     timestamptz NOT NULL DEFAULT now(),
    lease_until   timestamptz,
    worker        text,
    error         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    finished_at   timestamptz
);
CREATE INDEX jobs_queue_idx ON jobs (priority, id) WHERE status = 'queued';
CREATE INDEX jobs_lease_idx ON jobs (lease_until) WHERE status = 'running';
CREATE INDEX jobs_document_idx ON jobs (document_id, status);

CREATE TABLE reconciliations (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    left_ids      uuid[] NOT NULL,
    right_ids     uuid[] NOT NULL,
    summary       jsonb NOT NULL,
    rows          jsonb NOT NULL,
    actor         text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);

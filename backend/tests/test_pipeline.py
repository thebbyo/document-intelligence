"""The queue and the document lifecycle, including the ways a worker can fail."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

import samples as S
from app import jobs, pipeline, store, worker
from app.db import migrate, tx
from app.errors import PermanentError
from app.extract import llm
from app.ingest.layout import Page, words_from_text


def new_document(conn, name="a.pdf"):
    return conn.execute(
        "INSERT INTO documents (sha256, filename, kind, size_bytes) VALUES (md5(%s) || md5(%s), %s, 'pdf', 1) RETURNING id",
        (name, name, name),
    ).fetchone()["id"]


def job_rows(**where):
    with tx() as conn:
        return conn.execute("SELECT * FROM jobs ORDER BY id").fetchall()


def test_migrations_run_once(db):
    assert migrate() == []


def test_a_job_is_claimed_by_exactly_one_worker(db):
    with tx() as conn:
        doc = new_document(conn)
        for _ in range(40):
            jobs.enqueue(conn, doc, "pages")
    taken, lock = [], threading.Lock()

    def take(name):
        while True:
            with tx() as conn:
                job = jobs.claim(conn, name)
            if job is None:
                return
            with lock:
                taken.append(job["id"])

    threads = [threading.Thread(target=take, args=(f"w{n}",)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(taken) == len(set(taken)) == 40


def test_a_small_file_does_not_wait_behind_a_large_one(db):
    with tx() as conn:
        big, small = new_document(conn, "big"), new_document(conn, "small")
        for n in range(100):
            jobs.enqueue(conn, big, "pages", {"n": n}, priority=n)
        jobs.enqueue(conn, small, "prepare")
        order = [jobs.claim(conn, "w")["document_id"] for _ in range(2)]
    assert order == [big, small]


def test_temporary_failure_is_retried_with_a_wait_then_given_up(send, client, drain, monkeypatch):
    calls = []

    def broken(job):
        calls.append(job["attempts"])
        raise RuntimeError("disk hiccup")

    monkeypatch.setitem(pipeline.STEPS, "prepare", broken)
    doc = send({"a.pdf": S.pdf(S.make(1))}, process=False)["a.pdf"]
    with tx() as conn:
        pipeline_job = jobs.claim(conn, "w")
    pipeline.run(pipeline_job)
    waiting = job_rows()[0]
    assert waiting["status"] == "queued" and waiting["run_after"] > waiting["created_at"] + timedelta(seconds=1)
    drain()
    doc = client.get(f"/api/documents/{doc['id']}").json()
    assert calls == [1, 2, 3]
    assert doc["status"] == "failed" and "RuntimeError" in doc["error"] and "disk hiccup" not in doc["error"]


def test_bad_input_is_not_retried(send):
    doc = send({"bad.pdf": b"%PDF-1.4 this is not really a pdf"})["bad.pdf"]
    assert doc["status"] == "failed" and "damaged" in doc["error"]
    assert [j["attempts"] for j in job_rows()] == [1]


def test_one_bad_page_costs_one_page(send, records, monkeypatch):
    real = pipeline._pdf_pages

    def fragile(path, sha, first, last):
        if first <= 3 <= last:
            raise RuntimeError("page 3 breaks the parser")
        return real(path, sha, first, last)

    monkeypatch.setattr(pipeline, "_pdf_pages", fragile)
    truths = [S.make(n, style=0, lines=2) for n in range(1, 9)]
    doc = send({"bundle.pdf": S.pdf(*truths)})["bundle.pdf"]
    assert doc["status"] == "completed_with_errors" and doc["pages_failed"] == 1
    assert [p["page_no"] for p in doc["pages"] if p["method"] == "failed"] == [3]
    assert [r["invoice_number"] for r in records(doc)] == [t.invoice_number for n, t in enumerate(truths, 1) if n != 3]


def test_work_of_a_dead_worker_is_returned_and_finished_once(send, drain, client):
    doc = send({"a.pdf": S.pdf(S.make(1))}, process=False)["a.pdf"]
    with tx() as conn:
        lost = jobs.claim(conn, "dead-worker")
    assert worker.recover("dead-worker") == 1
    drain()
    pipeline.run(lost)  # the "dead" worker wakes up and finishes late: its result must be thrown away
    doc = client.get(f"/api/documents/{doc['id']}").json()
    assert (doc["status"], doc["records"]) == ("completed", 1)
    assert sum(j["kind"] == "extract" for j in job_rows()) == 1


def test_expired_lease_is_recovered(db):
    with tx() as conn:
        jobs.enqueue(conn, new_document(conn), "pages", {"from": 1, "to": 1})
        jobs.claim(conn, "w")
        conn.execute("UPDATE jobs SET lease_until = now() - interval '1 second'")
    assert worker.recover() == 1
    assert job_rows()[0]["status"] == "queued"


def test_a_hung_native_call_is_killed_by_the_kernel():
    import multiprocessing as mp
    import signal

    proc = mp.get_context("spawn").Process(target=_hang)
    proc.start()
    proc.join(15)
    assert proc.exitcode == -signal.SIGALRM


def _hang():
    import signal

    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(1)
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    while True:
        pass


@pytest.mark.parametrize("vision, provider, count", [(True, "bedrock", 1), (False, "bedrock", 0), (True, "openai", 0)])
def test_only_scans_are_shown_to_a_model_that_can_see(send, config, vision, provider, count):
    scan = S.scanned_pdf(S.pictures(S.pdf(S.make(3)), 150))
    doc = send({"scan.pdf": scan})["scan.pdf"]
    config(ai_vision=vision, ai_provider=provider)
    assert len(pipeline._pictures(doc["id"], [Page(1, "ocr"), Page(2, "digital")])) == count


def test_large_bundle_end_to_end(send, records):
    truths = [S.make(n, lines=2) for n in range(1, 61)]
    doc = send({"bundle.pdf": S.pdf(*truths)})["bundle.pdf"]
    assert (doc["status"], doc["page_count"], doc["pages_done"], doc["records"]) == ("completed", 60, 60, 60)


# --- AI in the pipeline -----------------------------------------------------

UNSURE = b"Acme Ltd\nInvoice No: A-7\nWidget    2    5.00    10.00\nSubtotal: 10.00\nTotal: 12.00\n"


def test_ai_is_asked_only_about_records_the_rules_doubt(send, config, monkeypatch):
    asked = []
    monkeypatch.setattr(llm, "extract", lambda pages, x, *_: asked.append(x.get("invoice_number")) or x)
    config(ai_provider="openai")
    good = S.make(1, style=0)
    send({"good.pdf": S.pdf(good), "unsure.txt": UNSURE})
    assert asked == ["A-7"]
    config(ai_mode="always")
    send({"good2.pdf": S.pdf(S.make(2, style=0))})
    assert len(asked) == 2


def test_ai_outage_keeps_the_rule_result(send, records, client, config, monkeypatch):
    def down(*_):
        raise llm.ModelUnavailable("HTTP 503")

    monkeypatch.setattr(llm, "extract", down)
    config(ai_provider="openai")
    doc = send({"unsure.txt": UNSURE})["unsure.txt"]
    assert doc["status"] == "completed"
    assert records(doc)[0]["total"] == "12.0000"
    assert "ai_unavailable" in [e["type"] for e in client.get(f"/api/documents/{doc['id']}/events").json()["events"]]


def test_a_correction_made_while_the_ai_was_thinking_wins(send, records, client, config, monkeypatch):
    def slow(pages, x, *_):
        with tx() as conn:
            row = conn.execute("SELECT id, version FROM records").fetchone()
        assert (
            client.patch(
                f"/api/records/{row['id']}", json={"version": row["version"], "supplier_name": "Fixed by hand"}
            ).status_code
            == 200
        )
        x.values["supplier_name"] = "From the AI"
        return x

    monkeypatch.setattr(llm, "extract", slow)
    config(ai_provider="openai")
    doc = send({"unsure.txt": UNSURE})["unsure.txt"]
    assert records(doc)[0]["supplier_name"] == "Fixed by hand"


def test_bad_ai_credentials_are_not_retried(send, client, config, monkeypatch):
    calls = []

    def refused(*_):
        calls.append(1)
        raise PermanentError("The AI provider rejected the request (401).")

    monkeypatch.setattr(llm, "extract", refused)
    config(ai_provider="openai")
    send({"unsure.txt": UNSURE})
    assert len(calls) == 1


def test_many_workers_on_one_file_do_not_block_each_other(send, client, monkeypatch):
    """Chunks of one document finish at the same moment and all update its progress."""

    def quick(path, sha256, first, last):  # PDFium allows one thread per process; real workers are processes
        for no in range(first, last + 1):
            words, width, height = words_from_text(f"Acme Ltd\nInvoice No: Q-{no}\nTotal: GBP {no}.00")
            yield pipeline._timed(Page(no, "digital", width, height, words), time.monotonic())

    monkeypatch.setattr(pipeline, "_pdf_pages", quick)
    doc = send({"bundle.pdf": S.pdf(*[S.make(700 + n, lines=2) for n in range(160)])}, process=False)["bundle.pdf"]

    def worker(name):
        idle = 0
        while idle < 20:
            with tx() as conn:
                job = jobs.claim(conn, name)
            if job:
                pipeline.run(job)
            else:
                time.sleep(0.05)
            idle = 0 if job else idle + 1

    with ThreadPoolExecutor(8) as crew:
        list(crew.map(worker, [f"w{n}" for n in range(8)]))
    with tx() as conn:
        tried = conn.execute("SELECT max(attempts) AS n, array_agg(DISTINCT error) AS errors FROM jobs").fetchone()
    assert tried["n"] == 1, tried["errors"]
    got = client.get(f"/api/documents/{doc['id']}").json()
    assert (got["status"], got["pages_done"], got["records"]) == ("completed", 160, 160)


def test_two_files_that_finish_together_still_find_the_duplicate(send, records, monkeypatch):
    """The first file is numbered first but saved last, so it has to look at later records too."""
    truth = S.make(41, style=0)
    docs = send({"one.pdf": S.pdf(truth), "two.pdf": S.pdf(truth, S.make(42))}, process=False)
    waiting, go = threading.Event(), threading.Event()
    real = store.lock_records

    def lock(conn):
        if threading.current_thread().name == "first":
            waiting.set()
            go.wait(20)
        real(conn)

    def extract_all():
        while job := _claim():
            pipeline.run(job)

    def _claim():
        with tx() as conn:
            return jobs.claim(conn, threading.current_thread().name)

    steps = [j for _ in range(4) if (j := _claim())]  # both prepare jobs, then both page jobs
    for job in steps:
        pipeline.run(job)
    for job in [j for _ in range(4) if (j := _claim())]:
        pipeline.run(job)
    one, two = _claim(), _claim()
    assert (one["kind"], two["kind"]) == ("extract", "extract")
    monkeypatch.setattr(store, "lock_records", lock)
    first = threading.Thread(target=pipeline.run, args=(one,), name="first")
    first.start()
    waiting.wait(20)
    pipeline.run(two)
    go.set()
    first.join()
    extract_all()
    codes = [i["code"] for d in docs.values() for r in records(d) for i in r["issues"]]
    assert codes.count("duplicate_invoice") == 1


def test_only_the_dead_workers_jobs_are_returned(db):
    with tx() as conn:
        doc = new_document(conn)
        for _ in range(4):
            jobs.enqueue(conn, doc, "pages")
        for name in ("host-1-1", "host-1-10", "host-2-1", "other-1-1"):
            jobs.claim(conn, name)
        held = lambda w: {j["worker"] for j in jobs.abandoned(conn, w)}  # noqa: E731
        assert held("host-1-1") == {"host-1-1"}
        assert held("host-1-") == {"host-1-1", "host-1-10"}
        assert held(None) == set()


def test_supervisor_survives_a_failed_recovery(db, monkeypatch):
    with tx() as conn:
        jobs.enqueue(conn, new_document(conn), "pages")
        jobs.claim(conn, "dead")

    def broken(*_):
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(worker, "failed", broken)
    assert worker.recover("dead") == 0

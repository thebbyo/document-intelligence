"""A durable job queue in PostgreSQL."""

from datetime import timedelta

from psycopg import Connection
from psycopg.types.json import Jsonb

from .config import settings


def enqueue(conn: Connection, document_id, kind: str, payload: dict | None = None, priority: int = 0) -> None:
    conn.execute(
        "INSERT INTO jobs (document_id, kind, payload, priority) VALUES (%s,%s,%s,%s)",
        (document_id, kind, Jsonb(payload or {}), priority),
    )


def claim(conn: Connection, worker: str) -> dict | None:
    """SKIP LOCKED lets many workers ask at once without waiting or taking the same job."""
    return conn.execute(
        """UPDATE jobs SET status = 'running', attempts = attempts + 1, worker = %s, lease_until = now() + %s
           WHERE id = (SELECT id FROM jobs WHERE status = 'queued' AND run_after <= now()
                       ORDER BY priority, id FOR UPDATE SKIP LOCKED LIMIT 1)
           RETURNING *""",
        (worker, timedelta(seconds=settings().job_timeout_s + 30)),
    ).fetchone()


def finish(conn: Connection, job: dict) -> bool:
    """False when the lease was lost, in which case the caller must roll back."""
    return (
        conn.execute(
            "UPDATE jobs SET status = 'done', finished_at = now(), error = NULL "
            "WHERE id = %s AND status = 'running' AND attempts = %s",
            (job["id"], job["attempts"]),
        ).rowcount
        == 1
    )


def retry(conn: Connection, job: dict, error: str) -> None:
    wait = timedelta(seconds=min(2 ** job["attempts"], 60))
    conn.execute(
        "UPDATE jobs SET status = 'queued', run_after = now() + %s, error = %s WHERE id = %s AND status = 'running'",
        (wait, error[:500], job["id"]),
    )


def give_up(conn: Connection, job: dict, error: str) -> None:
    conn.execute(
        "UPDATE jobs SET status = 'failed', finished_at = now(), error = %s WHERE id = %s", (error[:500], job["id"])
    )


def abandoned(conn: Connection, worker: str | None = None) -> list[dict]:
    """Jobs whose worker died: those held by one worker, by a whole crew ("host-1-"), or any with an expired lease."""
    if worker is None:
        held = "lease_until < now()"
    elif worker.endswith("-"):
        held = "starts_with(worker, %(worker)s)"
    else:
        held = "worker = %(worker)s"
    return conn.execute(
        f"SELECT * FROM jobs WHERE status = 'running' AND {held} FOR UPDATE SKIP LOCKED", {"worker": worker}
    ).fetchall()


def active(conn: Connection, document_id) -> int:
    return conn.execute(
        "SELECT count(*) AS n FROM jobs WHERE document_id = %s AND status IN ('queued','running')", (document_id,)
    ).fetchone()["n"]

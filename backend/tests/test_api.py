"""The HTTP contract: uploads, review, search, cross-check, access."""

import csv
import io
from decimal import Decimal

import pytest

import samples as S

A, B = S.make(21, style=0), S.make(22, style=2)


def fetch(client, record_id):
    return client.get(f"/api/records/{record_id}").json()


def test_each_file_in_an_upload_gets_its_own_result(send, client):
    out = send({"a.pdf": S.pdf(A), "notes.exe": b"MZ\x00", "empty.csv": b"", "list.xlsx": S.register_xlsx([A, B])})
    assert out["a.pdf"]["status"] == out["list.xlsx"]["status"] == "completed"
    assert out["notes.exe"]["status"] == out["empty.csv"]["status"] == "rejected"
    assert client.get("/api/documents").json()["total"] == 2


def test_same_file_twice_is_not_processed_twice(send, client):
    first = send({"a.pdf": S.pdf(A)})["a.pdf"]
    res = client.post(
        "/api/documents", files=[("files", ("copy.pdf", client.get(f"/api/documents/{first['id']}/file").content))]
    )
    assert res.json()["results"][0] == {"filename": "copy.pdf", "status": "already_uploaded", "id": first["id"]}


def test_upload_limits(client, config):
    config(max_file_mb=0)
    assert (
        client.post("/api/documents", files=[("files", ("a.pdf", S.pdf(A)))]).json()["results"][0]["status"]
        == "rejected"
    )
    config(max_files_per_upload=1)
    assert client.post("/api/documents", files=[("files", ("a", b"1")), ("files", ("b", b"2"))]).status_code == 413


def test_file_names_cannot_carry_paths(send):
    assert "passwd.pdf" in send({"../../etc/passwd.pdf": S.pdf(A)}, process=False)


def test_pasted_text_is_processed(client, drain):
    res = client.post(
        "/api/documents/text", json={"text": "Acme Ltd\nInvoice No: P-1\nTotal: GBP 9.50\n", "name": "From email"}
    )
    drain()
    doc = client.get(f"/api/documents/{res.json()['results'][0]['id']}").json()
    assert (doc["filename"], doc["status"], doc["records"]) == ("From email.txt", "completed", 1)


def test_record_has_values_evidence_items_and_picture(send, records, client):
    doc = send({"a.pdf": S.pdf(A)})["a.pdf"]
    r = records(doc)[0]
    assert (r["invoice_number"], r["supplier_name"], Decimal(r["total"]), r["status"]) == (
        A.invoice_number,
        A.supplier_name,
        A.total,
        "valid",
    )
    assert len(r["line_items"]) == len(A.items) and r["evidence"]["total"]["box"]
    picture = client.get(f"/api/documents/{doc['id']}/pages/1/image")
    assert picture.headers["content-type"] == "image/jpeg" and len(picture.content) > 5000
    assert client.get(f"/api/documents/{doc['id']}/pages/9/image").status_code == 404


def test_correction_revalidates_and_is_audited(send, records, client):
    r = records(send({"a.pdf": S.pdf(A)})["a.pdf"])[0]
    wrong = client.patch(f"/api/records/{r['id']}", json={"version": r["version"], "total": "1.00"}).json()
    assert wrong["status"] == "needs_review" and "total_mismatch" in [i["code"] for i in wrong["issues"]]
    fixed = client.patch(f"/api/records/{r['id']}", json={"version": wrong["version"], "total": str(A.total)}).json()
    assert fixed["status"] == "valid" and fixed["evidence"]["total"]["source"] == "manual"
    assert [h["data"]["total"]["to"] for h in fixed["history"]] == [f"{A.total.normalize():f}", "1"]


def test_only_sent_fields_change_and_null_clears(send, records, client):
    r = records(send({"a.pdf": S.pdf(A)})["a.pdf"])[0]
    out = client.patch(f"/api/records/{r['id']}", json={"version": r["version"], "customer_name": None}).json()
    assert out["customer_name"] is None and out["supplier_name"] == r["supplier_name"]


def test_second_editor_gets_a_conflict(send, records, client):
    r = records(send({"a.pdf": S.pdf(A)})["a.pdf"])[0]
    assert (
        client.patch(f"/api/records/{r['id']}", json={"version": r["version"], "currency": "eur"}).json()["currency"]
        == "EUR"
    )
    late = client.patch(f"/api/records/{r['id']}", json={"version": r["version"], "currency": "USD"})
    assert late.status_code == 409
    assert fetch(client, r["id"])["currency"] == "EUR"


@pytest.mark.parametrize(
    "change",
    [{"total": "abc"}, {"invoice_date": "2025-02-31"}, {"currency": "POUNDS"}, {"unknown": 1}, {"total": "1e30"}],
)
def test_bad_corrections_are_refused(send, records, client, change):
    r = records(send({"a.pdf": S.pdf(A)})["a.pdf"])[0]
    assert client.patch(f"/api/records/{r['id']}", json={"version": r["version"], **change}).status_code == 422


def test_approval_survives_and_is_reopened_only_by_an_edit(send, records, client):
    r = records(send({"a.pdf": S.pdf(A)})["a.pdf"])[0]
    done = client.post(f"/api/records/{r['id']}/approve", json={"version": r["version"]}).json()
    assert done["status"] == "approved"
    edited = client.patch(f"/api/records/{r['id']}", json={"version": done["version"], "tax": "0.01"}).json()
    assert edited["status"] == "needs_review"


def test_duplicate_invoice_is_flagged_on_the_later_file_only(send, records, client):
    first = send({"a.pdf": S.pdf(A)})["a.pdf"]
    again = send({"scan.pdf": S.pdf(A, B)})["scan.pdf"]
    assert records(first)[0]["status"] == "valid"
    copy = records(again)[0]
    issue = next(i for i in copy["issues"] if i["code"] == "duplicate_invoice")
    assert issue["related_record_id"] == records(first)[0]["id"] and "a.pdf" in issue["message"]
    # Renumbering the copy clears it, but the same sale is still suspicious.
    out = client.patch(
        f"/api/records/{copy['id']}", json={"version": copy["version"], "invoice_number": "OTHER-1"}
    ).json()
    assert [i["code"] for i in out["issues"] if i["severity"] != "info"] == ["possible_duplicate"]
    client.delete(f"/api/documents/{first['id']}")
    assert not [i for i in fetch(client, copy["id"])["issues"] if "duplicate" in i["code"]]


def test_a_comparison_copy_is_not_a_duplicate(send, records, client):
    def codes(doc):
        return {i["code"] for r in records(doc) for i in fetch(client, r["id"])["issues"]}

    send({"ours.pdf": S.pdf(A)})
    doc = send({"theirs.pdf": S.pdf(A, B)})["theirs.pdf"]
    theirs = doc["id"]
    assert "duplicate_invoice" in codes(doc)
    changed = client.patch(f"/api/documents/{theirs}", json={"is_copy": True})
    assert changed.json()["is_copy"] is True and isinstance(changed.json()["seconds"], float)
    assert "duplicate_invoice" not in codes(doc)
    client.patch(f"/api/documents/{theirs}", json={"is_copy": False})
    assert "duplicate_invoice" in codes(doc)


def test_a_register_row_is_not_a_duplicate_of_its_invoice(send, records):
    docs = send({"a.pdf": S.pdf(A), "list.xlsx": S.register_xlsx([A, B])})
    assert all(r["status"] == "valid" for d in docs.values() for r in records(d))


def test_failed_document_can_be_reprocessed(send, client, drain, monkeypatch):
    from app import pipeline

    real = pipeline.STEPS["prepare"]
    monkeypatch.setitem(pipeline.STEPS, "prepare", lambda job: 1 / 0)
    doc = send({"a.pdf": S.pdf(A)})["a.pdf"]
    assert doc["status"] == "failed"
    monkeypatch.setitem(pipeline.STEPS, "prepare", real)
    assert client.post(f"/api/documents/{doc['id']}/reprocess").status_code == 202
    assert client.post(f"/api/documents/{doc['id']}/reprocess").status_code == 409  # already running
    drain()
    assert client.get(f"/api/documents/{doc['id']}").json()["status"] == "completed"


def test_reprocessing_does_not_silently_discard_corrections(send, records, client, drain):
    doc = send({"a.pdf": S.pdf(A)})["a.pdf"]
    r = records(doc)[0]
    client.patch(f"/api/records/{r['id']}", json={"version": r["version"], "customer_name": "Corrected"})
    assert client.post(f"/api/documents/{doc['id']}/reprocess").status_code == 409
    assert client.post(f"/api/documents/{doc['id']}/reprocess", json={"discard_corrections": True}).status_code == 202
    drain()
    assert records(doc)[0]["customer_name"] == A.customer_name


def numbers(res):
    return [r["invoice_number"] for r in res.json()["records"]]


def test_filters_and_keyword_search(send, client):
    send({"list.xlsx": S.register_xlsx([A, B]), "a.pdf": S.pdf(A)})
    assert numbers(
        client.get(
            "/api/records",
            params={
                "supplier": A.supplier_name[:6].lower(),
                "kind": "invoice",
                "min_total": str(A.total),
                "max_total": str(A.total),
            },
        )
    )
    assert numbers(client.get("/api/records", params={"date_from": "2030-01-01"})) == []
    assert set(numbers(client.get("/api/search", params={"q": B.invoice_number, "mode": "keyword"}))) == {
        B.invoice_number
    }
    assert client.get("/api/search", params={"q": "100%_\\", "mode": "keyword"}).json()["records"] == []
    assert client.get("/api/records", params={"status": "nonsense"}).status_code == 422


def test_semantic_search_finds_meaning_not_words(client, drain):
    for name, goods in (
        ("one", "Fresh salmon and prawns"),
        ("two", "Laptop computer and docking station"),
        ("three", "Garden soil and tulip bulbs"),
    ):
        client.post(
            "/api/documents/text",
            json={
                "name": name,
                "text": f"Shop {name}\nInvoice No: S-{name}1\nDescription   Qty   Price   Amount\n{goods}   1   10.00   10.00\nTotal   10.00\n",
            },
        )
    drain()
    top = client.get("/api/search", params={"q": "seafood", "mode": "semantic"}).json()["records"][0]
    assert top["filename"] == "one.txt"


def test_cross_check_pdf_against_excel(send, client):
    truths = [S.make(n, style=0) for n in range(30, 36)]
    listed = [S.make(n, style=0) for n in range(30, 35)] + [S.make(40, style=0)]
    listed[1].total += Decimal("100")
    listed[2].invoice_number = listed[2].invoice_number.replace("0", "O", 1)  # typed by hand
    docs = send({"bundle.pdf": S.pdf(*truths), "register.xlsx": S.register_xlsx(listed)})
    body = {"left": [docs["bundle.pdf"]["id"]], "right": [docs["register.xlsx"]["id"]]}
    run = client.post("/api/reconciliations", json=body)
    assert run.status_code == 201, run.text
    run = run.json()
    assert {k: run["summary"][k] for k in ("match", "mismatch", "missing_right", "missing_left")} == {
        "match": 3,
        "mismatch": 2,
        "missing_right": 1,
        "missing_left": 1,
    }
    wrong = next(r for r in run["rows"] if r["left"] and r["left"]["invoice_number"] == truths[1].invoice_number)
    assert [d["field"] for d in wrong["differences"]] == ["total"]
    typo = next(r for r in run["rows"] if r["left"] and r["left"]["invoice_number"] == truths[2].invoice_number)
    assert typo["how"] == "amount_date_supplier" and typo["differences"][0]["field"] == "invoice_number"
    # The second pair differs by 100, one invoice is only on each side, and currencies stay apart.
    for t in run["summary"]["totals"]:
        a, b = (sum(x.total for x in side if x.currency == t["currency"]) for side in (truths, listed))
        assert (Decimal(t["left"]), Decimal(t["right"]), Decimal(t["gap"])) == (a, b, a - b)
    assert len(run["summary"]["totals"]) == len({x.currency for x in truths + listed}) == 2
    rows = list(csv.reader(io.StringIO(client.get(f"/api/reconciliations/{run['id']}/export.csv").text)))
    assert len(rows) == 1 + len(run["rows"])


def test_cross_check_pdf_against_pdf(send, client):
    docs = send({"ours.pdf": S.pdf(A, B), "theirs.pdf": S.pdf(B)})
    run = client.post(
        "/api/reconciliations", json={"left": [docs["ours.pdf"]["id"]], "right": [docs["theirs.pdf"]["id"]]}
    ).json()
    assert (run["summary"]["match"], run["summary"]["missing_right"]) == (1, 1)
    same = {"left": [docs["ours.pdf"]["id"]], "right": [docs["ours.pdf"]["id"]]}
    assert client.post("/api/reconciliations", json=same).status_code == 422


def test_export_neutralises_spreadsheet_formulas(client, drain):
    client.post(
        "/api/documents/text",
        json={"text": 'Invoice No: X-1\nBill To: =HYPERLINK("http://evil","pay here")\nSupplier: Acme\nTotal: 5.00\n'},
    )
    drain()
    for row in csv.reader(io.StringIO(client.get("/api/records/export.csv").text)):
        assert not any(cell.startswith("=") for cell in row)


# --- access ---------------------------------------------------------------

KEYS = "maria:0123456789abcdef-maria,ci:0123456789abcdef-ci"


def test_every_route_needs_a_key_once_keys_are_set(client, config):
    config(api_keys=KEYS)
    # Read from the published schema, so a route added later is covered without editing this test.
    for path, methods in client.get("/api/openapi.json").json()["paths"].items():
        if path in ("/api/health", "/api/session"):
            continue
        url = path.replace("{document_id}", "0" * 8 + "-0000-0000-0000-" + "0" * 12).replace(
            "{record_id}", "0" * 8 + "-0000-0000-0000-" + "0" * 12
        )
        url = url.replace("{run_id}", "0" * 8 + "-0000-0000-0000-" + "0" * 12).replace("{page_no}", "1")
        for method in methods:
            assert client.request(method, url).status_code == 401, f"{method} {path}"


def test_bearer_key_and_browser_session(client, config):
    config(api_keys=KEYS)
    assert client.get("/api/stats", headers={"Authorization": "Bearer 0123456789abcdef-ci"}).status_code == 200
    assert client.get("/api/stats", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/api/session", json={"key": "wrong"}).status_code == 401
    res = client.post("/api/session", json={"key": "0123456789abcdef-maria"})
    assert "HttpOnly" in res.headers["set-cookie"] and "SameSite=strict" in res.headers["set-cookie"]
    assert client.get("/api/session").json() == {"name": "maria", "sign_in_required": True}
    client.cookies.set("docintel_session", client.cookies["docintel_session"].replace("maria", "ci"), path="/api")
    client.cookies.clear()
    config(api_keys="ci:0123456789abcdef-ci")
    assert client.get("/api/stats").status_code == 401


def test_forged_or_expired_sessions_are_refused(client, config):
    config(api_keys=KEYS)
    client.post("/api/session", json={"key": "0123456789abcdef-maria"})
    good = client.cookies["docintel_session"].strip('"')
    name, expires, signature = good.split("|")
    client.cookies.clear()
    for forged in (
        f"ci|{expires}|{signature}",
        f"{name}|{int(expires) + 9999}|{signature}",
        f"{name}|1|{signature}",
        "junk",
        "",
    ):
        assert client.get("/api/stats", headers={"Cookie": f'docintel_session="{forged}"'}).status_code == 401
    assert client.get("/api/stats", headers={"Cookie": f'docintel_session="{good}"'}).status_code == 200


def test_actor_name_reaches_the_audit_trail(send, client, config):
    config(api_keys=KEYS)
    client.headers["Authorization"] = "Bearer 0123456789abcdef-ci"
    doc = send({"a.pdf": S.pdf(A)})["a.pdf"]
    assert client.get(f"/api/documents/{doc['id']}/events").json()["events"][-1]["actor"] == "ci"


def test_key_guessing_is_slowed_down(client, config):
    config(api_keys=KEYS)
    codes = [client.post("/api/session", json={"key": "guess"}).status_code for _ in range(15)]
    assert codes[-1] == 429


def test_security_headers_and_safe_downloads(send, client):
    doc = send({"a.pdf": S.pdf(A)}, process=False)["a.pdf"]
    res = client.get(f"/api/documents/{doc['id']}/file")
    assert (
        res.headers["content-disposition"].startswith("attachment")
        and res.headers["x-content-type-options"] == "nosniff"
    )
    assert "frame-ancestors 'none'" in res.headers["content-security-policy"]

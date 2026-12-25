# Test results

**Latest local run, 25 December 2026**, on an Apple silicon Mac with Docker: **252 backend tests and 7 frontend tests passed**, lint and
types clean. It covers the Bedrock connection and the line-level cross-check (`test_reconcile.py`), which are newer than the CI run below.

## CI run of 24 December

From [run 51593707368](https://github.com/thebbyo/document-intelligence/actions/runs/51593707368) of the CI pipeline on 24 December 2026,
on a clean GitHub machine. The same three jobs run on every push. All passed.

| Job | Result |
| --- | --- |
| Backend: lint, format, tests against a real PostgreSQL | **235 passed**, 0 failed, 90% of lines covered |
| Frontend: types, tests, build, dependency audit | **6 passed**, 0 failed, no known vulnerabilities |
| Whole system: started from nothing, real files through the HTTP API | all files and the cross-check as expected |

How accurate the system is on labelled documents is a different question, answered in the [evaluation report](EVALUATION.md).

## What is tested

A test function may run with many inputs, so there are fewer functions than tests.

| File | Test functions | Covers |
| --- | --- | --- |
| `test_parsing.py` | 9 | Amounts, dates and currencies in many formats; text that must be refused |
| `test_ingest.py` | 23 | Every file type, rotated and tilted scans, damaged files, zip bombs, XML entities, encodings |
| `test_extract.py` | 24 | Fields on every layout, bundles, missing values, and that a model cannot add or alter a value |
| `test_register.py` | 6 | Spreadsheet headings people use, cells that do not fit, a long list saved quickly |
| `test_validate.py` | 12 | Each check, and that a consistent invoice raises none |
| `test_pipeline.py` | 18 | The job queue: one worker per job, retries, dead and hung workers, eight workers on one file |
| `test_api.py` | 36 | Uploads, corrections, duplicates, search, cross-check, sign-in, limits, crashes that must stay contained |
| `format.test.ts` | 6 | Numbers and edits in the interface, splitting an upload |

## Backend output

```
Name                         Stmts   Miss  Cover
------------------------------------------------
app/api/documents.py           149     17    89%
app/api/reconciliations.py      47      6    87%
app/api/records.py             126     10    92%
app/api/schemas.py              42      0   100%
app/config.py                   48      1    98%
app/db.py                       34      0   100%
app/embed.py                    15      0   100%
app/errors.py                    2      0   100%
app/extract/dates.py            53      1    98%
app/extract/find.py             49      1    98%
app/extract/ground.py           59      1    98%
app/extract/labels.py           22      0   100%
app/extract/llm.py             156     14    91%
app/extract/model.py            64      0   100%
app/extract/numbers.py          75      3    96%
app/extract/register.py        100      6    94%
app/extract/rules.py           318     37    88%
app/extract/segment.py          53      5    91%
app/extract/tables.py          194     12    94%
app/ingest/layout.py            90      1    99%
app/ingest/ocr.py              137     37    73%
app/ingest/pdf.py               85      7    92%
app/ingest/sheet.py            126     13    90%
app/ingest/sniff.py             39      3    92%
app/jobs.py                     24      0   100%
app/main.py                     67     16    76%
app/onnx.py                      4      0   100%
app/pipeline.py                236     24    90%
app/preview.py                  41      9    78%
app/reconcile.py                90      7    92%
app/security.py                 87      2    98%
app/storage.py                  39      3    92%
app/store.py                   114      1    99%
app/validate.py                130      5    96%
app/worker.py                   82     56    32%
------------------------------------------------
TOTAL                         2997    298    90%

============================= slowest 5 durations ==============================
7.12s call     tests/test_register.py::test_a_large_register_is_saved_quickly_and_its_duplicates_found
3.53s call     tests/test_api.py::test_a_page_that_kills_the_renderer_does_not_kill_the_api
3.28s call     tests/test_pipeline.py::test_many_workers_on_one_file_do_not_block_each_other
2.27s call     tests/test_api.py::test_many_page_pictures_at_once
2.26s call     tests/test_pipeline.py::test_large_bundle_end_to_end
235 passed, 1 warning in 49.07s
```

`worker.py` shows low coverage because its processes are started and killed from outside, where coverage is not recorded. The tests
that kill a hung worker and recover its jobs do run it.

## Frontend output

```
found 0 vulnerabilities
✓ src/format.test.ts (6 tests) 7ms
Test Files  1 passed (1)
Tests  6 passed (6)
✓ built in 153ms
found 0 vulnerabilities
```

## Whole system output

```
ok   invoice-bundle.pdf completed 13 records, 2 to review
ok   purchase-register.xlsx completed 12 records, 1 to review
ok   scanned-invoice.pdf completed 1 records, 0 to review
ok   phone-photo.jpg completed 1 records, 0 to review
ok   cross-check (8, 3, 2, 1)
```

## Not covered

- The automated tests reach Claude through the real SDK against a stand-in server. The live service was used for the
  [evaluation](EVALUATION.md#does-a-language-model-help), not in CI, which has no credentials.
- The interface has no automated browser tests. It was driven by script in Chrome before release, and the
  [walkthrough](walkthrough/record.mjs) is one such script.

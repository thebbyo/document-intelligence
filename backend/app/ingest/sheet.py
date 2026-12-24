"""XLSX, XLS and CSV to named grids of strings."""

import csv
import io
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import xlrd
from charset_normalizer import from_bytes
from openpyxl import load_workbook

from ..config import settings
from ..errors import PermanentError
from .layout import clean

MAX_COLS = 200


@dataclass
class Sheet:
    name: str
    rows: list[list[str]]
    # Typed cells already use "." for decimals; CSV text may use either.
    typed: bool = True
    warnings: list[str] = field(default_factory=list)


def cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time() else value.isoformat(" ", "seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        # 0.1 + 0.2 must read as 0.3, not 0.30000000000000004.
        text = format(Decimal(repr(round(value, 6))), "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return " ".join(clean(str(value)).split())


def read_sheets(path: Path, kind: str) -> list[Sheet]:
    reader = {"xlsx": _xlsx, "xls": _xls, "csv": _csv}[kind]
    sheets = [_trim(s) for s in reader(path)]
    sheets = [s for s in sheets if s.rows]
    if not sheets:
        raise PermanentError("The spreadsheet has no data.")
    return sheets


def _limit(count: int) -> None:
    if count > settings().max_sheet_rows:
        raise PermanentError(f"A sheet has more than {settings().max_sheet_rows:,} rows. Split it and try again.")


def _trim(sheet: Sheet) -> Sheet:
    while sheet.rows and not any(sheet.rows[-1]):
        sheet.rows.pop()
    width = max((i + 1 for r in sheet.rows for i, v in enumerate(r) if v), default=0)
    sheet.rows = [r[:width] for r in sheet.rows]
    return sheet


def _xlsx(path: Path) -> list[Sheet]:
    # Stored files have no extension and openpyxl insists on one, so it gets a stream.
    try:
        with path.open("rb") as f:
            book = load_workbook(f, read_only=True, data_only=True)
            sheets = [Sheet(ws.title, list(_xlsx_rows(ws))) for ws in book.worksheets if ws.sheet_state == "visible"]
        with path.open("rb") as f:
            _flag_unsaved_formulas(load_workbook(f, read_only=True), sheets)
    except PermanentError:
        raise
    except Exception as e:  # openpyxl surfaces damage as many unrelated exception types
        raise PermanentError("The spreadsheet is damaged and cannot be opened.") from e
    return sheets


def _xlsx_rows(ws) -> Iterator[list[str]]:
    ws.reset_dimensions()
    for n, row in enumerate(ws.iter_rows(max_col=MAX_COLS, values_only=True), 1):
        _limit(n)
        yield [cell_text(v) for v in row]


def _flag_unsaved_formulas(book, sheets: list[Sheet]) -> None:
    """A formula written by a script has no stored result. Say so instead of reading it as blank."""
    for sheet in sheets:
        if len(sheet.rows) > 5000:
            continue
        ws = book[sheet.name]
        ws.reset_dimensions()
        missing = sum(
            isinstance(v, str) and v.startswith("=") and not sheet.rows[r][c]
            for r, row in enumerate(ws.iter_rows(max_col=MAX_COLS, max_row=len(sheet.rows), values_only=True))
            for c, v in enumerate(row)
        )
        if missing:
            sheet.warnings.append(f"{missing} formula cells have no saved result. Open and save the file in Excel.")


def _xls(path: Path) -> list[Sheet]:
    try:
        book = xlrd.open_workbook(str(path), on_demand=True)
        sheets = []
        for ws in book.sheets():
            if ws.visibility:
                continue
            _limit(ws.nrows)
            rows = [[_xls_cell(c, book.datemode) for c in ws.row(r)[:MAX_COLS]] for r in range(ws.nrows)]
            sheets.append(Sheet(ws.name, rows))
        return sheets
    except PermanentError:
        raise
    except Exception as e:  # xlrd raises assertion, struct and index errors on damaged files
        raise PermanentError("The spreadsheet is damaged or password protected.") from e


def _xls_cell(cell, datemode: int) -> str:
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return cell_text(xlrd.xldate_as_datetime(cell.value, datemode))
        except (xlrd.XLDateError, OverflowError):
            return cell_text(cell.value)
    if cell.ctype in (xlrd.XL_CELL_ERROR, xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return ""
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return cell_text(bool(cell.value))
    return cell_text(cell.value)


def _csv(path: Path) -> list[Sheet]:
    text = decode(path.read_bytes())
    sample = "\n".join(text.splitlines()[:50])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = max(",;\t|", key=sample.count)
    rows = []
    csv.field_size_limit(1_000_000)
    try:
        for row in csv.reader(io.StringIO(text), delimiter=delimiter):
            rows.append([cell_text(v) for v in row[:MAX_COLS]])
            _limit(len(rows))
    except csv.Error as e:
        raise PermanentError("The CSV file is malformed.") from e
    return [Sheet("CSV", rows, typed=False)]


def decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    # Windows and Asian encodings only: left open, short files are taken for DOS code pages nobody exports today.
    guess = from_bytes(
        raw[:200_000], cp_isolation=["cp1252", "cp1251", "cp1256", "shift_jis", "gb18030", "big5", "euc_kr"]
    ).best()
    return raw.decode(guess.encoding if guess else "cp1252", errors="replace")

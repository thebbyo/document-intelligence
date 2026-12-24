"""Decides what a file is from its bytes. The extension is only a tie-breaker for text."""

import zipfile
from pathlib import Path

from ..errors import UnsupportedFile

ACCEPTED = "PDF, JPG, PNG, TIFF, XLSX, XLS or CSV"
MAX_UNZIPPED = 1_000_000_000
MAX_RATIO = 200

_MAGIC = [
    (b"\xff\xd8\xff", "image"),
    (b"\x89PNG\r\n\x1a\n", "image"),
    (b"II*\x00", "image"),
    (b"MM\x00*", "image"),
    (b"II+\x00", "image"),
    (b"MM\x00+", "image"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "xls"),
]


def sniff(path: Path, filename: str) -> str:
    with path.open("rb") as f:
        head = f.read(4096)
    if not head:
        raise UnsupportedFile("The file is empty.")
    # Some producers put junk before the header; readers accept it within the first 1 KB.
    if b"%PDF-" in head[:1024]:
        return "pdf"
    for magic, kind in _MAGIC:
        if head.startswith(magic):
            return kind
    if head.startswith(b"PK\x03\x04"):
        return _sniff_zip(path)
    ext = Path(filename).suffix.lower()
    if ext in {".csv", ".tsv", ".txt"} and _looks_like_text(head):
        return "text" if ext == ".txt" else "csv"
    raise UnsupportedFile(f"This is not a {ACCEPTED} file.")


def _sniff_zip(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
    except zipfile.BadZipFile:
        raise UnsupportedFile("The spreadsheet is damaged and cannot be opened.") from None
    if not any(i.filename == "xl/workbook.xml" for i in infos):
        raise UnsupportedFile(f"This is not a {ACCEPTED} file.")
    size = sum(i.file_size for i in infos)
    if size > MAX_UNZIPPED or size > MAX_RATIO * max(path.stat().st_size, 1):
        raise UnsupportedFile("The spreadsheet expands to an unsafe size.")
    return "xlsx"


def _looks_like_text(head: bytes) -> bool:
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    return b"\x00" not in head and sum(b < 9 for b in head) == 0

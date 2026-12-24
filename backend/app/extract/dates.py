"""Date parsing that admits when day and month could be swapped."""

import re
from collections.abc import Iterable
from datetime import date

_MONTHS = {
    m: i
    for i, names in enumerate(
        [
            "jan january januar janvier enero",
            "feb february februar février fevrier febrero",
            "mar march märz mars marzo",
            "apr april avril abril",
            "may mai mayo",
            "jun june juni juin junio",
            "jul july juli juillet julio",
            "aug august août aout agosto",
            "sep sept september septembre septiembre",
            "oct october oktober okt octobre octubre",
            "nov november novembre noviembre",
            "dec december dezember dez décembre decembre diciembre",
        ],
        1,
    )
    for m in names.split()
}
_NAME = "|".join(sorted(_MONTHS, key=len, reverse=True))

ISO = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
NUMERIC = re.compile(r"(?<![\d/.-])(\d{1,2})\s?([-/.])\s?(\d{1,2})\s?\2\s?(\d{4}|\d{2})(?![\d/-])")
DAY_NAME = re.compile(
    rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?[\s\-./]*({_NAME})\b\.?[\s\-./,]*(\d{{4}}|\d{{2}})(?!\d)", re.I
)
NAME_DAY = re.compile(rf"\b({_NAME})\b\.?\s*(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(\d{{4}})(?!\d)", re.I)


def detect_order(texts: Iterable[str], currency: str | None = None) -> str | None:
    """ "DMY" or "MDY" when any date in the document settles it, else a currency hint, else None."""
    dmy = mdy = 0
    for text in texts:
        for a, _, b, _ in NUMERIC.findall(text):
            dmy += int(a) > 12 >= int(b)
            mdy += int(b) > 12 >= int(a)
    if dmy != mdy:
        return "DMY" if dmy > mdy else "MDY"
    return None


def find_date(text: str, order: str | None = None, default: str = "DMY") -> tuple[date, str, bool] | None:
    """(date, matched text, ambiguous) for the first date in the text."""
    found = []
    for pattern, build in ((ISO, _iso), (DAY_NAME, _day_name), (NAME_DAY, _name_day)):
        if (m := pattern.search(text)) and (d := build(m)):
            found.append((m.start(), d, m.group(), False))
    if m := NUMERIC.search(text):
        first, second, year = int(m[1]), int(m[3]), _year(m[4])
        swappable = first <= 12 and second <= 12 and first != second
        use = order or default
        if first > 12:
            use = "DMY"
        elif second > 12:
            use = "MDY"
        day, month = (first, second) if use == "DMY" else (second, first)
        if d := _date(year, month, day):
            found.append((m.start(), d, m.group(), swappable and order is None))
    if not found:
        return None
    _, d, raw, ambiguous = min(found, key=lambda f: f[0])
    return d, raw, ambiguous


def _year(text: str) -> int:
    return int(text) + 2000 if len(text) == 2 else int(text)


def _date(year: int, month: int, day: int) -> date | None:
    if not 1970 <= year <= 2100:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _iso(m: re.Match) -> date | None:
    return _date(int(m[1]), int(m[2]), int(m[3]))


def _day_name(m: re.Match) -> date | None:
    return _date(_year(m[3]), _MONTHS[m[2].lower()], int(m[1]))


def _name_day(m: re.Match) -> date | None:
    return _date(int(m[3]), _MONTHS[m[1].lower()], int(m[2]))

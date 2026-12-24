"""Reading values that sit beside or beneath a label."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

from ..ingest.layout import Segment, Word
from .numbers import MONEY, parse_amount

Lines = list[list[Segment]]


@dataclass(slots=True)
class Money:
    value: Decimal
    raw: str
    page: int
    box: tuple[float, float, float, float]
    conf: float

    @property
    def mid(self) -> float:
        return (self.box[0] + self.box[2]) / 2


def words_in(seg: Segment, start: int, end: int) -> list[Word]:
    out, at = [], 0
    for w in seg.words:
        if at < end and at + len(w.text) > start:
            out.append(w)
        at += len(w.text) + 1
    return out


def box_of(words: list[Word]) -> tuple[float, float, float, float]:
    return min(w.x0 for w in words), min(w.y0 for w in words), max(w.x1 for w in words), max(w.y1 for w in words)


def conf_of(words: list[Word]) -> float:
    return min((w.conf for w in words), default=1.0)


def money_in(seg: Segment, decimal: str | None, start: int = 0) -> list[Money]:
    hits = []
    for m in MONEY.finditer(seg.text, start):
        value = parse_amount(m.group(), decimal)
        words = words_in(seg, m.start("digits"), m.end("digits"))
        if value is not None and words:
            hits.append(Money(value, m.group().strip(), seg.page, box_of(words), conf_of(words)))
    return hits


def below(lines: Lines, at: int, seg: Segment, right: float | None = None, reach: int = 3) -> Iterator[Segment]:
    """Segments under `seg` in the same column, nearest first."""
    right = right if right is not None else seg.x1 + 0.02
    for line in lines[at + 1 : at + 1 + reach]:
        if line[0].page != seg.page:
            return
        for s in line:
            if s.x0 < right and s.x1 > seg.x0 - 0.02:
                yield s
                break


def flat(line: list[Segment]) -> str:
    return "  ".join(s.text for s in line)


def tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" \t:;,|-_")

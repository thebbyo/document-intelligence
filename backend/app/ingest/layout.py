"""The shape every input is reduced to: pages of positioned words."""

import re
from dataclasses import dataclass, field

# Postgres text cannot hold NUL, and other control characters only confuse matching.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")


def clean(text: str) -> str:
    return _CONTROL.sub("", text)


@dataclass(slots=True)
class Word:
    """Box is in page units, 0..1 from the top left, so it survives any render size."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 1.0

    def dump(self) -> list:
        return [self.text, *(round(v, 4) for v in (self.x0, self.y0, self.x1, self.y1)), round(self.conf, 2)]


@dataclass(slots=True)
class Segment:
    """Words on one line with no column-sized gap between them."""

    words: list[Word]
    page: int
    line: int

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    @property
    def y0(self) -> float:
        return min(w.y0 for w in self.words)

    @property
    def y1(self) -> float:
        return max(w.y1 for w in self.words)


@dataclass
class Page:
    no: int
    method: str
    width: float = 0
    height: float = 0
    words: list[Word] = field(default_factory=list)
    text: str = ""
    label: str | None = None
    confidence: float | None = None
    ms: int = 0
    error: str | None = None

    def lines(self) -> list[list[Segment]]:
        return group_lines(self)


def group_lines(page: Page) -> list[list[Segment]]:
    """Rebuilds reading lines from positions; PDF and OCR word order is not reliable."""
    words = [w for w in page.words if w.text.strip()]
    if not words:
        return []
    words.sort(key=lambda w: ((w.y0 + w.y1) / 2, w.x0))
    heights = sorted(w.y1 - w.y0 for w in words)
    typical = heights[len(heights) // 2] or 0.01
    rows: list[list[Word]] = []
    centre = -1.0
    for w in words:
        mid = (w.y0 + w.y1) / 2
        if rows and abs(mid - centre) <= 0.6 * typical:
            rows[-1].append(w)
            centre += (mid - centre) / len(rows[-1])
        else:
            rows.append([w])
            centre = mid
    aspect = (page.width / page.height) if page.width and page.height else 0.75
    lines = []
    for n, row in enumerate(rows):
        row.sort(key=lambda w: w.x0)
        segments = [[row[0]]]
        for prev, cur in zip(row, row[1:]):
            tall = max(prev.y1 - prev.y0, cur.y1 - cur.y0, typical * 0.8)
            if (cur.x0 - prev.x1) * aspect > 1.15 * tall:
                segments.append([])
            segments[-1].append(cur)
        lines.append([Segment(s, page.no, n) for s in segments])
    return lines


def page_text(page: Page) -> str:
    return "\n".join("   ".join(s.text for s in line) for line in group_lines(page))


def words_from_text(text: str) -> tuple[list[Word], float, float]:
    """Lays plain text out as if printed in a fixed-width font."""
    rows = text.expandtabs(8).splitlines() or [""]
    cols = max(max(map(len, rows)), 1)
    n = len(rows)
    words = [
        Word(m.group(), m.start() / cols, (r + 0.1) / n, m.end() / cols, (r + 0.9) / n)
        for r, row in enumerate(rows)
        for m in re.finditer(r"\S+", row)
    ]
    # A character cell is about 0.6 wide by 1.25 tall; 0.8 of the row is the glyph.
    return words, cols * 0.6, n * 1.25


def words_from_grid(rows: list[list[str]]) -> tuple[list[Word], float, float]:
    """Lays a worksheet out so that each cell is its own column."""
    cols = max((len(r) for r in rows), default=1) or 1
    n = len(rows) or 1
    words = [
        Word(cell, (c + 0.02) / cols, (r + 0.15) / n, (c + 0.75) / cols, (r + 0.85) / n)
        for r, row in enumerate(rows)
        for c, cell in enumerate(row)
        if cell
    ]
    return words, cols * 10.0, n * 1.4

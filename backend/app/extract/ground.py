"""Finds a quoted value on the page. A value that cannot be found is not accepted."""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ..ingest.layout import Page, Word
from .find import box_of, conf_of


def _squash(text: str) -> str:
    return re.sub(r"[^\w]", "", text).lower()


@dataclass
class Place:
    page: int
    box: tuple[float, float, float, float]
    text: str
    confidence: float


class PageIndex:
    """All words of an invoice as one string without spaces or punctuation, mapped back to words."""

    def __init__(self, pages: Iterable[Page]):
        self.spans: list[tuple[int, int, int, Word]] = []
        parts, at = [], 0
        for page in pages:
            for line in page.lines():
                for seg in line:
                    for word in seg.words:
                        squashed = _squash(word.text)
                        if squashed:
                            self.spans.append((at, at + len(squashed), page.no, word))
                            parts.append(squashed)
                            at += len(squashed)
        self.text = "".join(parts)

    def find(self, quote: str) -> Place | None:
        needle = _squash(quote)
        if not needle:
            return None
        at = self.text.find(needle)
        while at >= 0:
            hit = [s for s in self.spans if s[0] < at + len(needle) and s[1] > at]
            # "12" must not be found inside "3125": short quotes have to cover whole words.
            whole = hit[0][0] == at and hit[-1][1] == at + len(needle)
            if whole or len(needle) >= 12:
                page = hit[0][2]
                words = [w for *_, p, w in hit if p == page]
                return Place(page, box_of(words), " ".join(w.text for w in words), conf_of(words))
            at = self.text.find(needle, at + 1)
        return None

"""Finds a quoted value on the page. A value that cannot be found is not accepted."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..ingest.layout import Page, Word
from .find import box_of, conf_of, tidy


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
        self.spans: list[tuple[int, int, int, Word, str]] = []
        parts, at = [], 0
        for page in pages:
            for line in page.lines():
                for seg in line:
                    minus = ""
                    for word in seg.words:
                        squashed = _squash(word.text)
                        if squashed:
                            self.spans.append((at, at + len(squashed), page.no, word, minus + word.text))
                            parts.append(squashed)
                            at += len(squashed)
                        # A minus printed apart from its number still belongs to it.
                        minus = "-" if word.text in ("-", "−", "–") else ""
        self.text = "".join(parts)

    def find(self, quote: str, means: Callable[[str], bool] = lambda printed: True) -> Place | None:
        """The first place that spells the quote and, as printed there, also means the same.

        Spelling ignores punctuation, so "125000" is found at "1,250.00". `means` is what tells them apart.
        """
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
                here = [s for s in hit if s[2] == page]
                text = " ".join(s[4] for s in here)
                if means(text):
                    words = [s[3] for s in here]
                    return Place(page, box_of(words), text, conf_of(words))
            at = self.text.find(needle, at + 1)
        return None

    def copy(self, quote: str) -> str | None:
        """The page's own spelling of a quoted text."""
        place = self.find(quote)
        if place is None:
            return None
        return tidy(place.text) if _squash(place.text) == _squash(quote) else quote.strip()

    def longest_start(self, quote: str) -> str | None:
        """As much of a longer text as is printed in one run, so an invented ending is cut off."""
        words = quote.split()
        fits = 0
        for n in range(len(words), 0, -1):
            if self.find(" ".join(words[:n])):
                fits = n
                break
        # One matching word out of many proves nothing.
        return self.copy(" ".join(words[:fits])) if fits and fits >= len(words) / 3 else None

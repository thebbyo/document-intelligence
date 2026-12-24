"""Splits a bundle PDF into the separate invoices inside it."""

from dataclasses import dataclass, field

from ..ingest.layout import Page, Segment
from . import labels as L
from .model import invoice_key


@dataclass
class PageFacts:
    page: Page
    lines: list[list[Segment]]
    number: str | None = None
    page_of: tuple[int, int] | None = None
    titled: bool = False
    has_total: bool = False


@dataclass
class Bundle:
    facts: list[PageFacts] = field(default_factory=list)

    @property
    def number(self) -> str | None:
        return next((f.number for f in self.facts if f.number), None)


def read_facts(page: Page) -> PageFacts:
    from .rules import find_number  # rules builds on these facts, so the import is late

    lines = page.lines()
    facts = PageFacts(page, lines)
    hit = find_number(lines)
    facts.number = invoice_key(hit[0]) if hit else None
    for n, line in enumerate(lines):
        text = "  ".join(s.text for s in line)
        if m := L.PAGE_OF.search(text):
            facts.page_of = (int(m[1]), int(m[2]))
        if n < max(6, len(lines) // 4) and any(len(s.words) <= 4 and L.TITLE.search(s.text) for s in line):
            facts.titled = True
        if any(L.TOTAL.match(s.text) and not L.NOT_TOTAL.search(s.text) for s in line) and any(
            c.isdigit() for c in text
        ):
            facts.has_total = True
    return facts


def split(pages: list[Page]) -> list[Bundle]:
    bundles: list[Bundle] = []
    for facts in map(read_facts, pages):
        if not bundles or _starts_new(bundles[-1], facts):
            bundles.append(Bundle())
        bundles[-1].facts.append(facts)
    return bundles


def _starts_new(current: Bundle, facts: PageFacts) -> bool:
    if not facts.lines:
        return False
    if facts.number and current.number:
        return facts.number != current.number
    # "Page 1 of 12" counts pages of the file when the file is one long document.
    if facts.page_of and facts.page_of[0] > 1:
        return False
    if facts.page_of and facts.page_of[0] == 1:
        return True
    if facts.number:
        return any(f.has_total for f in current.facts) or not any(f.titled for f in current.facts)
    done = any(f.has_total for f in current.facts)
    return done and facts.titled and facts.has_total

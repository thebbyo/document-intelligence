"""Field scoring. Strict on purpose: a value is right or it is not."""

import re
from dataclasses import dataclass, field
from decimal import Decimal

MONEY = {"subtotal", "tax", "discount", "shipping", "total"}
# What follows a company name in the invoice dataset, whose labels run name and address together.
_ADDRESS_START = re.compile(r"^\s*,?\s*(?:\d|PSC\b|Unit\b|US(?:S|NS|NV|CGC)\b|Box\b)")


def norm(text) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def same(name: str, got, want) -> bool:
    if got is None:
        return False
    if name in MONEY:
        return abs(Decimal(str(got)) - Decimal(str(want))) <= Decimal("0.01")
    if name == "invoice_date":
        return str(got) == str(want)
    return norm(got) == norm(want)


def same_name_with_address(got: str | None, want: str) -> bool:
    """`want` is "Name Address". Accepts only the full name: what is left over must start an address."""
    if not got:
        return False
    squeeze = lambda s: re.sub(r"\s+", " ", s).strip()  # noqa: E731
    got, want = squeeze(got), squeeze(want)
    if not want.lower().startswith(got.lower()):
        return norm(got) == norm(want)
    rest = want[len(got) :]
    return not rest or bool(_ADDRESS_START.match(rest))


@dataclass
class Tally:
    """correct / wrong / missed count labelled fields; invented counts values where the label says there is none."""

    correct: int = 0
    wrong: int = 0
    missed: int = 0
    invented: int = 0
    samples: list = field(default_factory=list)

    def add(self, ok: bool, got, want, ref="") -> None:
        if want is None:
            self.invented += got is not None
        elif ok:
            self.correct += 1
        elif got is None:
            self.missed += 1
        else:
            self.wrong += 1
        if want is not None and not ok or want is None and got is not None:
            self.samples.append((ref, str(got), str(want)))

    @property
    def labelled(self) -> int:
        return self.correct + self.wrong + self.missed

    @property
    def accuracy(self) -> float:
        return self.correct / self.labelled if self.labelled else 0.0

    @property
    def precision(self) -> float:
        given = self.correct + self.wrong + self.invented
        return self.correct / given if given else 0.0


def match_items(got: list, want: list[dict]) -> dict:
    """Pairs lines by amount, each used once, then checks the other columns of each pair."""
    left = list(got)
    out = {"want": len(want), "got": len(got), "amount": 0, "quantity": 0, "quantity_n": 0, "description": 0.0}
    from difflib import SequenceMatcher

    for w in want:
        same_amount = [
            g
            for g in left
            if g.amount is not None and w["amount"] is not None and abs(g.amount - w["amount"]) <= Decimal("0.01")
        ]
        if not same_amount:
            continue
        likeness = lambda g: SequenceMatcher(None, norm(g.description or ""), norm(w["description"])).ratio()  # noqa: B023, E731
        g = max(same_amount, key=likeness)
        left.remove(g)
        out["amount"] += 1
        out["description"] += likeness(g)
        if w.get("quantity") is not None:
            out["quantity_n"] += 1
            out["quantity"] += g.quantity == w["quantity"]
    return out

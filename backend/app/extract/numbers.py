"""Money parsing that respects both 1,234.56 and 1.234,56."""

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

CURRENCY_SIGNS = {
    "US$": "USD",
    "A$": "AUD",
    "AU$": "AUD",
    "C$": "CAD",
    "CA$": "CAD",
    "HK$": "HKD",
    "S$": "SGD",
    "NZ$": "NZD",
    "NT$": "TWD",
    "R$": "BRL",
    "MX$": "MXN",
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
    "₹": "INR",
    "₩": "KRW",
    "₺": "TRY",
    "₫": "VND",
    "฿": "THB",
    "₱": "PHP",
    "৳": "BDT",
    "₽": "RUB",
    "₦": "NGN",
    "zł": "PLN",
    "Rp": "IDR",
    "RM": "MYR",
}
AMBIGUOUS_SIGNS = {"$", "¥"}
LARGEST = Decimal(10) ** 14  # what the database column holds; anything longer is an account or card number
CURRENCY_CODES = set(
    "USD EUR GBP JPY INR CNY AUD CAD CHF SEK NOK DKK PLN CZK HUF RON BGN TRY RUB UAH ILS AED SAR QAR KWD BHD OMR EGP "
    "ZAR NGN KES GHS MAD BRL MXN ARS CLP COP PEN SGD HKD TWD KRW THB MYR IDR PHP VND BDT PKR LKR NPR NZD ISK".split()
)

_DOLLAR = r"(?:US|AU?|CA?|HK|S|NZ|NT|R|MX)\$"
_SIGN = rf"(?:{_DOLLAR}|[$€£¥₹₩₺₫฿₱৳₽₦]|zł|Rp\.?|RM|Rs\.?|[A-Z]{{3}}(?=\s?[\d(-]))"
MONEY = re.compile(
    rf"(?<![\w.,/-])(?P<open>\()?(?P<neg>[-−–]\s?)?(?P<sign>{_SIGN})?\s?(?P<neg2>[-−–])?"
    rf"(?P<digits>\d[\d.,']*(?:[ \u00a0]\d{{3}}(?!\d)[\d.,]*)*|[.,]\d{{2}})"
    rf"(?P<tail>\s?(?:€|£|zł|₫|(?:{'|'.join(sorted(CURRENCY_CODES))})\b)|-(?=\s|$)|(?=\)))?\)?(?!\s?%|[\w/]|[.,']\d)"
)


def detect_decimal(texts: Iterable[str]) -> str | None:
    """Votes on the document's decimal mark. Two digits after the last mark is the tell."""
    votes = {".": 0, ",": 0}
    for text in texts:
        for token in re.findall(r"\d[\d.,']*[.,]\d+", text):
            marks = re.findall(r"[.,]", token)
            last = token[max(token.rfind("."), token.rfind(",")) :]
            if len(set(marks)) == 2:
                votes[last[0]] += 3
            elif len(last) == 3 and len(marks) == 1:
                votes[last[0]] += 1
            elif len(marks) > 1:
                votes["," if last[0] == "." else "."] += 2
            elif re.fullmatch(r"[1-9]\d{0,2}[.,]\d{3}", token):
                # "60.000" is far more often sixty thousand than sixty with three decimals.
                votes["," if last[0] == "." else "."] += 1
    if votes["."] == votes[","]:
        return None
    return max(votes, key=votes.get)


def parse_amount(text: str, decimal: str | None = None) -> Decimal | None:
    """Returns None rather than guessing when the text is not one clean number."""
    raw = text.strip().rstrip(".,:")
    negative = raw.startswith("(") and raw.endswith(")") or bool(re.search(r"^\D*[-−–]\s?\D*\d|\d-$", raw))
    body = re.sub(rf"{_SIGN}|zł|[()\s\u00a0'−–-]", "", raw)
    body = re.sub(r"[A-Za-z€£₫]+\.?$", "", body).strip()
    if not re.fullmatch(r"[\d.,]*\d", body):
        return None
    if re.match(r"0\d", body):
        return None  # 000123 is a code, not an amount
    marks = re.findall(r"[.,]", body)
    if len(set(marks)) == 2:
        mark = marks[-1]
        groups = re.split(r"[.,]", body[: body.rindex(mark)])
        if marks.count(mark) > 1 or not (
            all(len(g) == 3 for g in groups[1:]) and len(groups[0]) <= 3 or _indian(groups)
        ):
            return None
        body = body.replace("," if mark == "." else ".", "").replace(mark, ".")
    elif marks:
        mark, groups = marks[0], re.split(r"[.,]", body)
        grouped = all(len(g) == 3 for g in groups[1:]) and 1 <= len(groups[0]) <= 3 and groups[0] != "0"
        if len(marks) > 1 and not (grouped or _indian(groups)):
            return None
        if len(marks) > 1 or grouped and mark != decimal:
            body = "".join(groups)
        else:
            body = f"{groups[0] or 0}.{groups[1]}"
    try:
        value = Decimal(body)
    except InvalidOperation:
        return None
    if value >= LARGEST:
        return None
    return -value if negative else value


def _indian(groups: list[str]) -> bool:
    return len(groups[-1]) == 3 and all(len(g) == 2 for g in groups[1:-1]) and len(groups[0]) <= 2


def find_currency(text: str) -> tuple[str, str, float] | None:
    """(code, matched text, confidence). A bare "$" names no country, so it scores low."""
    # A code counts only beside a number, in brackets or after "currency": receipts shout "TRY OUR ...".
    near = re.finditer(
        r"(?:(?i:currency|amounts? in|all prices in)\W{0,3}|\d\s?|\()([A-Z]{3})\b|\b([A-Z]{3})(?=\s{0,3}-?\d)", text
    )
    codes = [c for m in near if (c := m[1] or m[2]) in CURRENCY_CODES]
    if codes:
        code = max(set(codes), key=codes.count)
        return code, code, 0.95
    signs = [s for s in CURRENCY_SIGNS if re.search(_sign_pattern(s), text)]
    if not signs:
        return None
    sign = max(signs, key=lambda s: len(re.findall(_sign_pattern(s), text)))
    return CURRENCY_SIGNS[sign], sign, 0.65 if sign in AMBIGUOUS_SIGNS else 0.9


def _sign_pattern(sign: str) -> str:
    if sign == "$":
        return r"(?<!US)(?<!\bA)(?<!AU)(?<!\bC)(?<!CA)(?<!HK)(?<!\bS)(?<!NZ)(?<!NT)(?<!\bR)(?<!MX)\$"
    if sign.endswith("$"):
        return rf"\b{re.escape(sign)}"
    return rf"{re.escape(sign)}\.?\s?-?\d" if sign.isalpha() and sign != "zł" else re.escape(sign)

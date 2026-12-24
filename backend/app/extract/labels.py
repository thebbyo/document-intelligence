"""The words that introduce each field, in one place."""

import re

I = re.IGNORECASE
END = r"\s*(?:\([^)]{0,24}\))?\s*[:#.\-]*\s*"

NUMBER = re.compile(
    r"(?:(?:tax|vat|commercial|sales|proforma)\s+)?(?:invoice|inv|bill|receipt|credit\s*note|document|doc|factura|facture|rechnungs?)"
    r"[\s.\-]*(?:no|number|num|nr|nummer|id|ref|n[°o]|#)\b[\s.:#]*|(?:invoice|receipt|bill|credit\s*note|inv)\s*[#:№]\s*|rechnungsnummer[\s.:]*",
    I,
)
NUMBER_VALUE = re.compile(r"[#:]?\s*([A-Z]{0,6}[A-Z0-9]*[-/_. ]?[A-Z0-9][A-Z0-9\-/_.]{0,30})", I)

DATE = re.compile(
    r"(?:(?:invoice|bill(?:ing)?|receipt|issue|tax|document|credit\s*note)\s*(?:issue\s*)?date|date\s*of\s*(?:issue|invoice)"
    r"|date\s*issued|issued(?:\s*on)?|dated|rechnungsdatum|datum|fecha|date)" + END,
    I,
)
NOT_INVOICE_DATE = re.compile(
    r"\b(due|delivery|deliver|order|ship(?:ped|ping)?|payment|paid|expiry|valid|period|birth|print(?:ed)?|supply|po)\b",
    I,
)

SUBTOTAL = re.compile(
    r"(?:sub[\s\-.]*(?:total|ttl)|(?:total\s*)?net\s*(?:total|amount|worth|value)|total\s*net|taxable\s*(?:amount|value)"
    r"|(?:total|amount)\s*(?:before|excl(?:uding|\.)?)\s*(?:tax|vat|gst)|zwischensumme|nettobetrag|sous[\s\-]?total)"
    + END,
    I,
)
TAX = re.compile(
    r"(?:(?:total|sales|state|local|city|plus|add|output)\s*)?(?:vat|tax|gst|hst|pst|qst|cgst|sgst|igst|ppn|pajak(?:\s*resto)?|pb\s?[1il]|mwst|ust|tva|iva)"
    r"(?:\s*(?:amount|total|payable))?(?:\s*(?:@|at)?\s*\(?\s*\d{1,2}(?:[.,]\d{1,3})?\s*%\s*\)?)?(?:\s*\([^)]{0,24}\))?\s*[:.\-]*\s*",
    I,
)
NOT_TAX = re.compile(
    r"\b(?:tax|vat|gst)\s*(?:id|no|number|nr|reg|registration|invoice|code|point|date|exempt|summary|\[?%\]?$)|gstin|taxable|"
    r"\b(?:incl|including|before|excl|excluding|after)\b",
    I,
)
DISCOUNT = re.compile(
    r"(?:total\s*)?(?:discount|disc|rebate|rabatt|remise|diskon)(?:\s*\(?\d{1,2}(?:[.,]\d+)?\s*%\)?)?" + END, I
)
SHIPPING = re.compile(
    r"(?:shipping|freight|postage|delivery|carriage|handling|service)(?:\s*(?:&|and)\s*handling)?(?:\s*(?:charges?|fees?|cost))?"
    + END,
    I,
)
TOTAL = re.compile(
    r"(?:grand\s*total|(?:total|amount|balance)\s*(?:due|payable|to\s*pay)|(?:invoice|bill|gross|final|net\s*payable)\s*(?:total|amount|worth)"
    r"|total\s*(?:gross|invoice|sales?|amount|payable|price|\(?incl[^:]{0,20}\)?)?(?:\s*(?:amount|value|incl\.?\s*(?:tax|vat|gst)))?"
    r"|gesamtbetrag|gesamtsumme|montant\s*total|net\s*payable|amount)" + END,
    I,
)
NOT_TOTAL = re.compile(
    r"\btotal\s*(?:qty|quantity|items?|pcs|units?|weight|hours|discount|disc|savings?|tax|vat|gst|net|paid|pages?|ex)\b|\b(?:qty|items?)\s*total|"
    r"sub[\s\-.]*total|\bpaid\b|\bin\s*words\b",
    I,
)

SUPPLIER = re.compile(
    r"(?:seller|supplier|vendor|sold\s*by|issued\s*by|issuer|from|bill(?:ed)?\s*from|supplied\s*by|merchant|provider)"
    r"(?:\s*(?:name|details|information))?\s*[:.]*\s*",
    I,
)
CUSTOMER = re.compile(
    r"(?:bill(?:ed|ing)?\s*to|invoice(?:d)?\s*to|sold\s*to|customer|client|buyer|purchaser|billing\s*address|recipient|bill\s*for|to|attn|m/s)"
    r"(?:\s*(?:name|details|information))?\s*[:.]*\s*",
    I,
)
SHIP_TO = re.compile(r"(?:ship(?:ped)?\s*to|deliver(?:y|ed)?\s*(?:to|address)|consignee)\s*[:.]*\s*", I)

TITLE = re.compile(r"\b(tax\s*invoice|invoice|receipt|credit\s*(?:note|memo)|bill|rechnung|facture|factura)\b", I)
NOISE_NAME = re.compile(
    r"^(?:tax\s*)?(?:invoice|receipt|credit\s*(?:note|memo)|bill|original|copy|duplicate|page\b.*|statement|sheet\d*|date|no|"
    r"welcome.*|thank.*|cash|table.*|order.*|dine.*|take.*|www\..*|https?:.*|.*@.*|tel\b.*|phone\b.*|fax\b.*|gst.*|vat.*|abn.*|inc|llc|ltd|ag|gmbh|co|corp|plc)[\s:.#]*$",
    I,
)
PAGE_OF = re.compile(r"\b(?:page|pg\.?|seite)\s*[:#]?\s*(\d{1,4})\s*(?:of|/|von)\s*(\d{1,4})\b", I)
END_OF_ITEMS = re.compile(
    r"^\s*(?:summary|sub[\s\-.]*(?:total|ttl)|(?:grand\s*)?total\b|net\s*(?:total|amount)|(?:sales\s*)?(?:tax|vat|gst|ppn|pb1)\b|discount|"
    r"payment|bank|notes?\b|terms|thank|amount\s*(?:due|in)|balance|cash\b|change\b|tunai|kembali|service\s*charge)",
    I,
)

# Column headings of item tables. Order matters: longer phrases are claimed first.
COLUMNS: list[tuple[str, re.Pattern]] = [
    (
        "gross",
        re.compile(
            r"gross\s*(?:worth|amount|value|total|price)|(?:amount|total)\s*\(?incl[^)]*\)?|total\s*with\s*(?:tax|vat)",
            I,
        ),
    ),
    (
        "amount",
        re.compile(
            r"net\s*(?:worth|amount|value|total)|line\s*(?:total|amount)|ext(?:ended|\.)?\s*(?:price|amount)|total\s*(?:price|amount)|sub[\s-]?total",
            I,
        ),
    ),
    (
        "price",
        re.compile(
            r"(?:unit|net|list)\s*(?:price|cost|rate)|price\s*(?:/|per)\s*(?:unit|each)|(?:price|cost)\s*each", I
        ),
    ),
    ("tax", re.compile(r"\b(?:vat|tax|gst|cgst|sgst|igst)\b\s*(?:\[?\(?%\)?\]?|rate|amount|amt)?", I)),
    ("discount", re.compile(r"\b(?:discount|disc)\b\.?\s*%?", I)),
    ("qty", re.compile(r"\b(?:qty|quantity|hours|hrs|pcs|menge|units|quantit[eé])\b\.?", I)),
    ("um", re.compile(r"\b(?:um|uom|unit)\b", I)),
    (
        "description",
        re.compile(
            r"\b(?:item\s*(?:description|name)|description(?:\s*of\s*(?:goods|services))?|particulars|product(?:\s*name)?|"
            r"service|details|article|goods|items?|bezeichnung)\b",
            I,
        ),
    ),
    ("price", re.compile(r"\b(?:price|rate|cost|preis)\b", I)),
    ("amount", re.compile(r"\b(?:amount|total|value|betrag)\b", I)),
    ("index", re.compile(r"(?:\bno\b\.?|#|\bsl\b\.?|\bs\.?no\b\.?|\bpos\b\.?|\bcode\b|\bsku\b|\bhsn\b|\bref\b)", I)),
]

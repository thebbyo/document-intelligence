"""Language model extraction. The model only copies text; this code decides what to believe."""

import base64
import logging
from collections.abc import Sequence
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict, PrivateAttr, ValidationError

from ..config import settings
from ..errors import PermanentError
from ..ingest.layout import Page, page_text
from .dates import detect_order, find_date
from .ground import PageIndex
from .model import MONEY_FIELDS, Evidence, Extraction, Item
from .numbers import detect_decimal, find_currency, parse_amount

log = logging.getLogger(__name__)
PROMPT = (Path(__file__).parent.parent / "prompts" / "extract_invoice.md").read_text()


class Line(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str | None
    quantity: str | None
    unit_price: str | None
    amount: str | None


class Reply(BaseModel):
    """Every value is a string copied from the page, never a parsed number."""

    model_config = ConfigDict(extra="forbid")
    invoice_number: str | None
    invoice_date: str | None
    supplier_name: str | None
    customer_name: str | None
    subtotal: str | None
    tax: str | None
    total: str | None
    currency: str | None
    line_items: list[Line]
    _usage: dict[str, int] = PrivateAttr(default_factory=dict)


class ModelUnavailable(Exception):
    """Worth retrying: rate limit, timeout, outage or a malformed reply."""


def ask(document: str, pictures: Sequence[bytes] = ()) -> Reply:
    # The tag cannot be closed from inside, so page text stays data.
    safe = document.replace("</document>", "< /document>")
    text = f"<document>\n{safe}\n</document>"
    return _openai(text) if settings().ai_provider == "openai" else _claude(text, pictures)


@lru_cache(maxsize=1)
def _anthropic_client():
    import anthropic

    key = settings().ai_api_key.get_secret_value()
    return anthropic.Anthropic(api_key=key or None, timeout=settings().ai_timeout_s, max_retries=3)


@lru_cache(maxsize=1)
def _bedrock_client():
    """Claude in the customer's own AWS account. The SDK finds and signs with the standard AWS credentials."""
    import anthropic

    return anthropic.AnthropicBedrock(aws_region=settings().ai_region, timeout=settings().ai_timeout_s, max_retries=3)


def _claude(document: str, pictures: Sequence[bytes] = ()) -> Reply:
    import anthropic

    content: str | list = document
    if pictures:
        content = [
            {
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(p).decode()},
            }
            for p in pictures
        ] + [{"type": "text", "text": document}]

    bedrock = settings().ai_provider == "bedrock"
    client = _bedrock_client() if bedrock else _anthropic_client()
    try:
        reply = client.messages.create(
            model=settings().ai_model,
            max_tokens=16000,
            output_config={
                "effort": "low",
                "format": {"type": "json_schema", "schema": anthropic.transform_schema(Reply)},
            },
            system=[{"type": "text", "text": PROMPT, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": content}],
        )
    except (
        anthropic.AuthenticationError,
        anthropic.PermissionDeniedError,
        anthropic.NotFoundError,
        anthropic.BadRequestError,
    ) as e:
        check = "the AWS credentials, AI_REGION and AI_MODEL" if bedrock else "AI_API_KEY and AI_MODEL"
        raise PermanentError(f"The AI provider rejected the request ({e.status_code}). Check {check}.") from e
    except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
        raise ModelUnavailable(type(e).__name__) from e
    # Why it stopped comes first: a refusal or a reply cut short can hold half a JSON document.
    if reply.stop_reason == "refusal":
        raise PermanentError("The AI provider declined to read this document.")
    if reply.stop_reason != "end_turn":
        raise ModelUnavailable(f"The AI reply was incomplete ({reply.stop_reason}).")
    try:
        out = Reply.model_validate_json("".join(b.text for b in reply.content if b.type == "text"))
    except ValidationError as e:
        raise ModelUnavailable("The AI reply was malformed.") from e
    out._usage = {"input_tokens": reply.usage.input_tokens, "output_tokens": reply.usage.output_tokens}
    return out


def _openai(document: str) -> Reply:
    """Any server with the OpenAI chat format: OpenAI, Azure, Groq, vLLM, or Ollama on this machine."""
    cfg = settings()
    key = cfg.ai_api_key.get_secret_value()
    body = {
        "model": cfg.ai_model,
        "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": document}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "invoice", "strict": True, "schema": Reply.model_json_schema()},
        },
    }
    try:
        res = httpx.post(
            f"{cfg.ai_base_url.rstrip('/')}/chat/completions",
            json=body,
            timeout=cfg.ai_timeout_s,
            headers={"Authorization": f"Bearer {key}"} if key else {},
        )
    except httpx.HTTPError as e:
        raise ModelUnavailable(type(e).__name__) from e
    if res.status_code in (400, 401, 403, 404):
        raise PermanentError(
            f"The AI provider rejected the request ({res.status_code}). Check AI_API_KEY and AI_MODEL."
        )
    if res.status_code >= 300:
        raise ModelUnavailable(f"HTTP {res.status_code}")
    try:
        return Reply.model_validate_json(res.json()["choices"][0]["message"]["content"])
    except (ValidationError, KeyError, IndexError, TypeError, ValueError) as e:
        raise ModelUnavailable("The AI reply was malformed.") from e


def document_text(pages: list[Page]) -> str:
    text = "\n".join(f"--- page {p.no} ---\n{p.text or page_text(p)}" for p in pages)
    limit = settings().ai_max_chars
    if len(text) <= limit:
        return text
    # Headers sit at the start and totals at the end; say plainly that the middle is gone.
    return f"{text[: limit * 2 // 3]}\n[... middle of a long document left out ...]\n{text[-limit // 3 :]}"


def extract(pages: list[Page], rules: Extraction, pictures: Sequence[bytes] = ()) -> Extraction:
    reply = ask(document_text(pages), pictures)
    return merge(rules, read_reply(reply, pages, rules))


def read_reply(reply: Reply, pages: list[Page], rules: Extraction) -> Extraction:
    """Parses each copied string with our own code, after finding it on the page."""
    index = PageIndex(pages)
    texts = [p.text or page_text(p) for p in pages]
    decimal = detect_decimal(texts)
    out = Extraction(kind=rules.kind, page_from=rules.page_from, page_to=rules.page_to, extractor="ai")
    out.usage = reply._usage

    if reply.currency and (hit := find_currency(f"{reply.currency} 1")) and reply.currency in "\n".join(texts):
        out.put("currency", hit[0], Evidence(hit[2], reply.currency, source="ai"))
    order = detect_order(texts)
    default = "MDY" if (out.get("currency") or rules.get("currency")) == "USD" else "DMY"

    for name in ("invoice_number", "invoice_date", "supplier_name", "customer_name", *MONEY_FIELDS):
        quote = getattr(reply, name, None)
        if not quote or not quote.strip():
            continue
        note = None
        if name in MONEY_FIELDS:
            value = parse_amount(quote, decimal)
            place = _amount_at(index, value, quote, decimal, signed=name != "discount")
        elif name == "invoice_date":
            hit = find_date(quote, order, default)
            value = hit[0] if hit else None
            note = "Day and month could be swapped" if hit and hit[2] else None
            place = index.find(quote, lambda printed, want=hit: find_date(printed, order, default) == want)
        else:
            place, value = index.find(quote), index.copy(quote)
        if place is None or value is None:
            out.rejected[name] = quote
            continue
        confidence = 0.88 * (0.5 + place.confidence / 2) * (0.6 if note else 1)
        out.put(name, value, Evidence(confidence, place.text, place.page, place.box, "ai", note))

    def printed(quote: str | None) -> Decimal | None:
        value = parse_amount(quote, decimal) if quote else None
        return value if value is not None and _amount_at(index, value, quote, decimal) else None

    for line in reply.line_items[:2000]:
        description, amount = index.longest_start(line.description or ""), printed(line.amount)
        if description and amount is not None:
            out.items.append(Item(description, printed(line.quantity), printed(line.unit_price), amount))
    return out


def _amount_at(index: PageIndex, value: Decimal | None, quote: str, decimal: str | None, signed: bool = True):
    """Where this amount is printed. The same digits with another decimal point or sign are another amount."""

    def means(text: str) -> bool:
        there = parse_amount(text, decimal)
        return there is not None and (there == value if signed else abs(there) == abs(value))

    return index.find(quote, means) if value is not None else None


def merge(rules: Extraction, ai: Extraction) -> Extraction:
    """Agreement raises confidence. In a dispute, the side whose totals add up wins."""
    from ..validate import adds_up

    out = Extraction(
        kind=rules.kind,
        page_from=rules.page_from,
        page_to=rules.page_to,
        extractor="rules+ai",
        unreadable=dict(rules.unreadable),
        rejected=ai.rejected,
        usage=ai.usage,
    )
    money_from = ai if adds_up(ai) and not adds_up(rules) else rules
    for name in {*rules.values, *ai.values}:
        a, b = rules.get(name), ai.get(name)
        if a is None or b is None:
            source = rules if b is None else ai
            out.put(name, source.values[name], source.evidence[name])
        elif _agree(a, b):
            ev = rules.evidence[name]
            out.put(
                name,
                a,
                Evidence(
                    max(ev.confidence, 0.95) if not ev.note else ev.confidence,
                    ev.text,
                    ev.page,
                    ev.box,
                    "rules+ai",
                    ev.note,
                ),
            )
        else:
            source = money_from if name in MONEY_FIELDS else rules if rules.evidence[name].confidence >= 0.8 else ai
            other = b if source is rules else a
            ev = source.evidence[name]
            out.put(
                name,
                source.values[name],
                Evidence(
                    min(ev.confidence, 0.55), ev.text, ev.page, ev.box, ev.source, f"The other reader found {other}"
                ),
            )
        out.unreadable.pop(name, None)
    out.items = _better_items(rules, ai, out)
    if out.kind == "other" and out.get("total") is not None:
        out.kind = "invoice" if out.get("invoice_number") else "receipt"
    return out


def _agree(a, b) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return "".join(filter(str.isalnum, a.lower())) == "".join(filter(str.isalnum, b.lower()))
    return a == b


def _better_items(rules: Extraction, ai: Extraction, out: Extraction) -> list[Item]:
    def gap(items: list[Item]):
        targets = [out.get(k) for k in ("subtotal", "total") if out.get(k) is not None]
        if not items or not targets:
            return 10**12
        return min(abs(sum(i.amount or 0 for i in items) - t) for t in targets)

    return ai.items if gap(ai.items) < gap(rules.items) or not rules.items else rules.items

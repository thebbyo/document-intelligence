"""Sentence embeddings, computed locally so document text never leaves the machine."""

from functools import lru_cache

from .config import settings

MODEL = "BAAI/bge-small-en-v1.5"


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding

    from . import onnx  # noqa: F401  usage reporting off before a model loads

    return TextEmbedding(MODEL, cache_dir=str(settings().model_dir), threads=1, local_files_only=True)


def embed(texts: list[str]) -> list[str]:
    """pgvector literals, one per text."""
    return [_literal(v) for v in _model().embed(texts, batch_size=32)]


@lru_cache(maxsize=512)
def embed_query(text: str) -> str:
    return _literal(next(iter(_model().query_embed(text))))


def _literal(vector) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in vector) + "]"

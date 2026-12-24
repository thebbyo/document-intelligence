"""Content-addressed file store. Names come from the hash, never from the user."""

import hashlib
import os
import tempfile
from pathlib import Path
from typing import BinaryIO

from .config import settings


class TooLarge(Exception):
    pass


def path_for(sha256: str) -> Path:
    return settings().data_dir / "files" / sha256[:2] / sha256


def save(stream: BinaryIO, limit_bytes: int) -> tuple[str, int, Path]:
    """Streams to disk while hashing, so a large upload never sits in memory."""
    root = settings().data_dir / "files"
    root.mkdir(parents=True, exist_ok=True)
    digest, size = hashlib.sha256(), 0
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".upload-")
    try:
        with os.fdopen(fd, "wb") as out:
            while block := stream.read(1024 * 1024):
                size += len(block)
                if size > limit_bytes:
                    raise TooLarge
                digest.update(block)
                out.write(block)
        target = path_for(digest.hexdigest())
        target.parent.mkdir(exist_ok=True)
        os.replace(tmp, target)
        return digest.hexdigest(), size, target
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def preview_path(sha256: str, page_no: int) -> Path:
    return settings().data_dir / "previews" / sha256[:2] / sha256 / f"{page_no}.jpg"


def delete(sha256: str) -> None:
    path_for(sha256).unlink(missing_ok=True)
    folder = preview_path(sha256, 1).parent
    if folder.is_dir():
        for f in folder.iterdir():
            f.unlink(missing_ok=True)
        folder.rmdir()

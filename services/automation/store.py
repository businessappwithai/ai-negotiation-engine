"""Document storage for generated contracts.

Production: object storage with per-tenant envelope encryption. This local
version keeps the idempotency contract the workers rely on.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class StoredDocument:
    uri: str
    sha256: str


class LocalDocumentStore:
    def __init__(self, base_dir: Path) -> None:
        self._base = Path(base_dir)
        self._base.mkdir(parents=True, exist_ok=True)
        self._index: dict[tuple[str, str], StoredDocument] = {}

    def find(self, session_id: str, offer_hash: str) -> StoredDocument | None:
        return self._index.get((session_id, offer_hash))

    def put_text(self, session_id: str, offer_hash: str, name: str,
                 content: str) -> StoredDocument:
        digest = hashlib.sha256(content.encode()).hexdigest()
        path = self._base / f"{session_id}-{digest[:12]}-{name}"
        path.write_text(content)
        doc = StoredDocument(uri=path.as_uri(), sha256=digest)
        self._index[(session_id, offer_hash)] = doc
        return doc

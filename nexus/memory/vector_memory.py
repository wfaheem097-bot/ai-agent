"""Optional semantic memory using OpenAI embeddings stored in SQLite.

Cosine similarity is computed in pure Python, fine for thousands of entries.
For larger corpora swap in pgvector, Chroma, Qdrant, etc. behind this interface.
"""
from __future__ import annotations

import json
import logging
import math
from typing import Optional

from openai import AsyncOpenAI

from nexus.config.settings import get_settings
from nexus.database.db import Database

log = logging.getLogger(__name__)


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class VectorMemory:
    def __init__(self, db: Database, client: Optional[AsyncOpenAI] = None):
        self.db = db
        self.settings = get_settings()
        self._client = client

    @property
    def client(self) -> AsyncOpenAI:
        if self._client is None:
            self._client = AsyncOpenAI(api_key=self.settings.openai_api_key)
        return self._client

    async def _embed(self, text: str) -> list[float]:
        resp = await self.client.embeddings.create(model=self.settings.embedding_model, input=text[:8000])
        return list(resp.data[0].embedding)

    async def remember(self, text: str, session_id: Optional[str] = None, metadata: Optional[dict] = None) -> int:
        return self.db.add_memory(session_id, text, await self._embed(text), metadata)

    async def recall(self, query: str, k: int = 5, min_score: float = 0.25) -> list[dict]:
        q = await self._embed(query)
        scored = []
        for row in self.db.all_memories():
            score = _cosine(q, json.loads(row["embedding"]))
            if score >= min_score:
                scored.append({"id": row["id"], "score": round(score, 3), "text": row["text"], "ts": row["ts"]})
        scored.sort(key=lambda r: r["score"], reverse=True)
        return scored[:k]

"""Adaptadores de Embeddings: LocalHashEmbeddingAdapter (offline/CI) y GeminiEmbeddingAdapter."""

import hashlib
import logging
import math
import re
import unicodedata

import httpx

from recommendation_app.application.ports import EmbeddingPort

logger = logging.getLogger(__name__)
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


class LocalHashEmbeddingAdapter(EmbeddingPort):
    """Genera embeddings normalizados determinísticos locales sin llamadas externas (dev/CI/fallback)."""

    def __init__(self, dimensions: int = 64) -> None:
        self._dims = dimensions

    async def embed(self, text: str) -> tuple[float, ...]:
        tokens = _TOKEN_RE.findall(_normalize(text or ""))
        if not tokens:
            return tuple(0.0 for _ in range(self._dims))

        vec = [0.0] * self._dims
        features: list[str] = list(tokens)
        for tok in tokens:
            if len(tok) >= 4:
                for i in range(len(tok) - 2):
                    features.append(tok[i : i + 3])

        for feat in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self._dims
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign

        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            return tuple(0.0 for _ in range(self._dims))
        return tuple(round(v / norm, 6) for v in vec)


class GeminiEmbeddingAdapter(EmbeddingPort):
    """Genera embeddings con Gemini API (text-embedding-004) y cae al adaptador local si falla."""

    BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "text-embedding-004",
        timeout_s: float = 3.0,
        fallback: LocalHashEmbeddingAdapter | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._timeout_s = timeout_s
        self._fallback = fallback or LocalHashEmbeddingAdapter()

    async def embed(self, text: str) -> tuple[float, ...]:
        if not self._api_key or not (text or "").strip():
            return await self._fallback.embed(text)
        url = f"{self.BASE_URL}/{self._model}:embedContent"
        payload = {"content": {"parts": [{"text": text[:2000]}]}}
        try:
            async with httpx.AsyncClient(timeout=self._timeout_s) as client:
                resp = await client.post(url, headers={"x-goog-api-key": self._api_key}, json=payload)
                resp.raise_for_status()
                values = resp.json().get("embedding", {}).get("values") or []
                if values:
                    return tuple(float(v) for v in values)
        except Exception:
            logger.warning("GeminiEmbeddingAdapter falló; usando embedding local determinístico")
        return await self._fallback.embed(text)

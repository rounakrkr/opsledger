"""Policy KB section chunker + BM25 + Qwen3-Embedding-8B NumPy cosine + Reciprocal Rank Fusion."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import httpx
import numpy as np
from rank_bm25 import BM25Okapi

QUERY_INSTRUCTION = (
    "Given an e-commerce support operations question, retrieve the operational "
    "policy clauses that govern eligibility, fees, exceptions, or recovery"
)

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "to", "of", "in", "for",
    "on", "at", "by", "with", "about", "as", "into", "from", "and", "or", "if",
    "it", "this", "that", "my", "me", "i", "we", "you", "can", "do", "does",
    "please", "what", "how", "will", "would", "should", "could",
}


def tokenize(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9]+", text.lower())
    return [t for t in raw if t not in _STOPWORDS and len(t) > 1]


@dataclass(frozen=True)
class KBChunk:
    doc_id: str
    section: str
    section_id: str  # e.g. "POL-01 §2.1"
    title: str
    doc_title: str
    effective_date: str
    text: str
    content_hash: str


def parse_kb_documents(docs_dir: Path) -> list[KBChunk]:
    """Parse all Markdown documents in kb/documents/ into §-section chunks."""
    chunks: list[KBChunk] = []
    for md_path in sorted(docs_dir.glob("*.md")):
        raw = md_path.read_text(encoding="utf-8")
        meta: dict[str, str] = {}
        body = raw
        if raw.startswith("---"):
            parts = raw.split("---", 2)
            if len(parts) == 3:
                for line in parts[1].splitlines():
                    if ":" in line:
                        k, v = line.split(":", 1)
                        meta[k.strip()] = v.strip()
                body = parts[2]

        doc_id = meta.get("doc_id", md_path.stem)
        doc_title = meta.get("title", doc_id)
        eff_date = meta.get("effective_date", "2026-01-01")

        # Split by `## §X.Y — Heading`
        section_pattern = re.compile(r"^##\s+(§\d+\.\d+)\s*[—–-]\s*(.+)$", re.MULTILINE)
        matches = list(section_pattern.finditer(body))
        for i, m in enumerate(matches):
            sec = m.group(1).strip()
            heading = m.group(2).strip()
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
            sec_text = body[start:end].strip()
            section_id = f"{doc_id} {sec}"
            full_text = f"[{section_id}] {doc_title} — {heading}\n{sec_text}"
            h = hashlib.sha256(full_text.encode("utf-8")).hexdigest()[:16]
            chunks.append(
                KBChunk(
                    doc_id=doc_id,
                    section=sec,
                    section_id=section_id,
                    title=f"{doc_title}: {heading}",
                    doc_title=doc_title,
                    effective_date=eff_date,
                    text=sec_text,
                    content_hash=h,
                )
            )
    return chunks


class PolicyRetriever:
    """Section-level BM25 + optional precomputed NumPy cosine + RRF retriever."""

    def __init__(
        self,
        kb_dir: Path,
        *,
        embedding_base_url: str = "",
        embedding_api_key: str = "",
        embedding_model: str = "qwen/qwen3-embedding-8b",
        timeout_seconds: float = 15.0,
        reserve_call: Optional[Callable[[], None]] = None,
    ) -> None:
        self.kb_dir = kb_dir
        self.embedding_base_url = embedding_base_url.rstrip("/")
        self.embedding_api_key = embedding_api_key
        self.embedding_model = embedding_model
        self.reserve_call = reserve_call
        self.timeout_seconds = timeout_seconds

        self.chunks: list[KBChunk] = parse_kb_documents(kb_dir / "documents")
        self.by_section_id: dict[str, KBChunk] = {c.section_id: c for c in self.chunks}
        self._tokenized = [
            tokenize(f"{c.doc_id} {c.section} {c.title} {c.text}") for c in self.chunks
        ]
        self._bm25 = BM25Okapi(self._tokenized) if self._tokenized else None

        self.vectors: Optional[np.ndarray] = None
        self.manifest_valid: bool = False
        self.manifest_error: Optional[str] = None
        self._query_vec_cache: dict[str, np.ndarray] = {}
        self._load_and_validate_embeddings()

    def _load_and_validate_embeddings(self) -> None:
        emb_path = self.kb_dir / "embeddings.npy"
        man_path = self.kb_dir / "manifest.json"
        if not emb_path.exists() or not man_path.exists():
            self.manifest_error = "Precomputed embeddings not built yet (using BM25)."
            return
        try:
            manifest = json.loads(man_path.read_text(encoding="utf-8"))
            live_ids = [c.section_id for c in self.chunks]
            live_hashes = [c.content_hash for c in self.chunks]
            if manifest.get("section_ids") != live_ids or manifest.get("content_hashes") != live_hashes:
                self.manifest_error = "KB manifest hash mismatch; ignoring stale embeddings."
                return
            vecs = np.load(emb_path).astype(np.float32)
            if vecs.ndim != 2 or vecs.shape[0] != len(self.chunks):
                self.manifest_error = f"Invalid embeddings shape: {vecs.shape}"
                return
            norms = np.linalg.norm(vecs, axis=1, keepdims=True)
            norms = np.where(norms == 0, 1.0, norms)
            self.vectors = vecs / norms
            self.manifest_valid = True
            self.manifest_error = None
        except Exception as exc:
            self.manifest_error = f"Failed loading embeddings: {exc}"

    def _embed_query(self, query: str) -> Optional[np.ndarray]:
        q_clean = query.strip()
        if q_clean in self._query_vec_cache:
            return self._query_vec_cache[q_clean]
        if not (self.embedding_base_url and self.embedding_api_key and self.embedding_model):
            return None
        instructed = f"Instruct: {QUERY_INSTRUCTION}\nQuery: {q_clean}"
        if self.reserve_call:
            self.reserve_call()
        r = httpx.post(
            f"{self.embedding_base_url}/embeddings",
            headers={
                "Authorization": f"Bearer {self.embedding_api_key}",
                "Content-Type": "application/json",
            },
            json={"model": self.embedding_model, "input": [instructed]},
            timeout=self.timeout_seconds,
        )
        r.raise_for_status()
        vec = np.asarray(r.json()["data"][0]["embedding"], dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        if norm == 0.0:
            return None
        vec = vec / norm
        if len(self._query_vec_cache) >= 256:
            self._query_vec_cache.pop(next(iter(self._query_vec_cache)), None)
        self._query_vec_cache[q_clean] = vec
        return vec

    def search(
        self,
        query: str,
        *,
        mode: str = "hybrid",
        top_k: int = 5,
        rrf_k: int = 60,
    ) -> dict[str, Any]:
        """Return ranked KB chunks plus retrieval telemetry (scores, mode, fallback flag)."""
        if not self.chunks or self._bm25 is None:
            return {"hits": [], "effective_mode": "empty", "fallback_used": False, "top_bm25": 0.0, "top_cosine": 0.0}

        q_tokens = tokenize(query)
        bm25_scores = self._bm25.get_scores(q_tokens) if q_tokens else np.zeros(len(self.chunks))
        bm25_order = np.argsort(-bm25_scores)
        bm25_ranks = {int(idx): rank for rank, idx in enumerate(bm25_order, start=1) if bm25_scores[idx] > 0}

        dense_scores: Optional[np.ndarray] = None
        dense_ranks: dict[int, int] = {}
        effective_mode = "bm25"
        fallback_used = False
        fallback_reason: Optional[str] = None

        if mode == "hybrid":
            if self.manifest_valid and self.vectors is not None:
                try:
                    q_vec = self._embed_query(query)
                    if q_vec is not None and q_vec.shape[0] == self.vectors.shape[1]:
                        dense_scores = self.vectors @ q_vec
                        dense_order = np.argsort(-dense_scores)
                        dense_ranks = {int(idx): rank for rank, idx in enumerate(dense_order, start=1)}
                        effective_mode = "hybrid"
                    else:
                        fallback_used = True
                        fallback_reason = "Query embedding unavailable or dimension mismatch"
                except Exception as exc:
                    fallback_used = True
                    fallback_reason = f"Embedding API fallback: {type(exc).__name__}"
            else:
                fallback_used = True
                fallback_reason = self.manifest_error or "Embeddings not initialized"

        scored: list[dict[str, Any]] = []
        for idx, chunk in enumerate(self.chunks):
            b_score = float(bm25_scores[idx])
            d_score = float(dense_scores[idx]) if dense_scores is not None else None
            if effective_mode == "hybrid":
                rrf = 0.0
                if idx in bm25_ranks:
                    rrf += 1.0 / (rrf_k + bm25_ranks[idx])
                if idx in dense_ranks:
                    rrf += 1.0 / (rrf_k + dense_ranks[idx])
                combined = rrf
            else:
                combined = b_score

            scored.append(
                {
                    "doc_id": chunk.doc_id,
                    "section": chunk.section,
                    "section_id": chunk.section_id,
                    "title": chunk.title,
                    "text": chunk.text,
                    "bm25_score": round(b_score, 4),
                    "cosine_score": round(d_score, 4) if d_score is not None else None,
                    "score": round(combined, 6),
                }
            )

        scored.sort(key=lambda x: x["score"], reverse=True)
        top_hits = scored[:top_k]
        # Filter zero-score BM25-only noise when literally zero lexical terms matched
        if effective_mode == "bm25":
            top_hits = [h for h in top_hits if h["bm25_score"] > 0.0]

        return {
            "hits": top_hits,
            "effective_mode": effective_mode,
            "fallback_used": fallback_used,
            "fallback_reason": fallback_reason,
            "top_bm25": round(float(np.max(bm25_scores)), 4) if len(bm25_scores) else 0.0,
            "top_cosine": round(float(np.max(dense_scores)), 4) if dense_scores is not None else 0.0,
        }

    def get_sections(self, section_ids: list[str]) -> list[KBChunk]:
        found: list[KBChunk] = []
        seen: set[str] = set()
        for sid in section_ids:
            if sid in self.by_section_id and sid not in seen:
                found.append(self.by_section_id[sid])
                seen.add(sid)
        return found

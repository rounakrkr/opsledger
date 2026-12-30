"""Precompute Qwen3-Embedding-8B vectors + validated manifest for kb/documents/*.md."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.retrieval import parse_kb_documents


def build_index() -> None:
    settings = Settings.from_env()
    if not settings.embedding_api_key:
        raise RuntimeError("EMBEDDING_API_KEY / LLM_API_KEY missing in .env")

    chunks = parse_kb_documents(settings.kb_dir / "documents")
    print(f"Parsed {len(chunks)} policy sections across kb/documents/")

    texts = [f"[{c.section_id}] {c.title}\n{c.text}" for c in chunks]
    all_vecs: list[list[float]] = []
    batch_size = 16

    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        r = httpx.post(
            f"{settings.embedding_base_url}/embeddings",
            headers={
                "Authorization": f"Bearer {settings.embedding_api_key}",
                "Content-Type": "application/json",
            },
            json={"model": settings.embedding_model, "input": batch},
            timeout=60.0,
        )
        r.raise_for_status()
        data = sorted(r.json()["data"], key=lambda x: x["index"])
        all_vecs.extend(item["embedding"] for item in data)
        print(f"  Embedded batch {i // batch_size + 1}: {len(batch)} sections")

    arr = np.asarray(all_vecs, dtype=np.float32)
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    arr = arr / np.where(norms == 0, 1.0, norms)

    emb_path = settings.kb_dir / "embeddings.npy"
    man_path = settings.kb_dir / "manifest.json"
    np.save(emb_path, arr)
    manifest = {
        "index_version": "2026-12-v1",
        "embedding_model": settings.embedding_model,
        "embedding_dimension": int(arr.shape[1]),
        "num_sections": len(chunks),
        "section_ids": [c.section_id for c in chunks],
        "content_hashes": [c.content_hash for c in chunks],
    }
    man_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved {emb_path} ({arr.shape}, {emb_path.stat().st_size:,} bytes) + {man_path.name}")


if __name__ == "__main__":
    build_index()

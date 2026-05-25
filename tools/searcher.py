#!/usr/bin/env python3
"""Search a ChromaDB collection using semantic similarity.

CLI:
  --query <texto>        Search query in natural language
  --collection <nome>    ChromaDB collection to search
  --top-k <n>            Number of results to return (default: 5)

Output contract:
  Success: {"query":"...","collection":"...","results":[{...},...]}
  Error:   {"error":"...","step":"searcher"}

Embedding backend (set via EMBEDDING_BACKEND in .env):
  ollama      — uses nomic-embed-text via Ollama (matches ingestor)
  local_hash  — deterministic hash-based fallback
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "searcher"
EMBEDDING_DIM_HASH = 384


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log_stderr(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "chromadb_path": root / os.getenv("CHROMADB_PATH", "data/index"),
        "embedding_backend": os.getenv("EMBEDDING_BACKEND", "ollama"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_embed_model": os.getenv("OLLAMA_EMBED_MODEL", "qwen3-embedding:latest"),
        "distance_threshold": float(os.getenv("SEARCH_DISTANCE_THRESHOLD", "1.2")),
        # qwen3-embedding precisa de instruction prefix nas queries para retrieval assímetrico
        "embed_query_instruction": os.getenv(
            "EMBED_QUERY_INSTRUCTION",
            "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: ",
        ),
    }


# ---------------------------------------------------------------------------
# Embeddings (must match ingestor.py backend)
# ---------------------------------------------------------------------------

def _local_hash_embed(text: str) -> list[float]:
    digest = hashlib.sha256(text.encode()).digest()
    raw = (digest * (EMBEDDING_DIM_HASH // len(digest) + 1))[:EMBEDDING_DIM_HASH]
    return [(b / 127.5) - 1.0 for b in raw]


def _ollama_embed(text: str, model: str) -> list[float]:
    try:
        import ollama as ollama_sdk
    except ImportError:
        raise RuntimeError("ollama SDK não instalado: pip install ollama")
    resp = ollama_sdk.embeddings(model=model, prompt=text)
    return resp["embedding"]


def embed_query(query: str, cfg: dict[str, Any]) -> list[float]:
    backend = cfg["embedding_backend"]
    if backend == "ollama":
        try:
            model = cfg["ollama_embed_model"]
            # qwen3-embedding usa retrieval assímetrico: query precisa de instruction prefix
            instruction = cfg.get("embed_query_instruction", "")
            prompt = instruction + query if instruction else query
            log_stderr(f"embedding query com ollama ({model}) [{len(query)} chars]")
            vec = _ollama_embed(prompt, model)
            log_stderr(f"embedding dim={len(vec)}")
            return vec
        except Exception as exc:
            emit_error(
                f"Ollama indisponível para embeddings: {exc}. "
                "Verifique se o Ollama está instalado e rodando (ollama serve)."
            )
    return _local_hash_embed(query)


# ---------------------------------------------------------------------------
# ChromaDB
# ---------------------------------------------------------------------------

def get_collection(chromadb_path: Path, collection_name: str):
    try:
        import chromadb
    except ImportError:
        emit_error("chromadb não instalado: pip install chromadb")

    chromadb_path.mkdir(parents=True, exist_ok=True)
    try:
        client = chromadb.PersistentClient(path=str(chromadb_path))
    except Exception as exc:
        emit_error(f"Não foi possível inicializar ChromaDB: {exc}")

    try:
        col = client.get_or_create_collection(name="firekeeper_knowledge")
    except Exception:
        emit_error(f"Collection unificada 'firekeeper_knowledge' não pôde ser criada/acessada.")

    if col.count() == 0:
        log_stderr(f"Atenção: A base de conhecimento está vazia.")

    return col


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

def search(query: str, collection_name: str, top_k: int, cfg: dict[str, Any]) -> dict[str, Any]:
    if not query.strip():
        emit_error("Query não pode ser vazia.")

    embedding = embed_query(query, cfg)
    collection = get_collection(cfg["chromadb_path"], collection_name)

    actual_k = min(top_k, max(1, collection.count()))
    log_stderr(f"buscando top_k={actual_k} para persona '{collection_name}'")

    try:
        results = collection.query(
            query_embeddings=[embedding],
            n_results=actual_k,
            where={"persona": collection_name},
            include=["documents", "metadatas", "distances"],
        )
    except Exception as exc:
        emit_error(f"Falha na busca vetorial: {exc}")

    # Flatten results
    ids = results.get("ids", [[]])[0]
    documents = results.get("documents", [[]])[0]
    metadatas = results.get("metadatas", [[]])[0]
    distances = results.get("distances", [[]])[0]

    threshold = cfg.get("distance_threshold", 1.2)
    formatted: list[dict[str, Any]] = []
    for chunk_id, text, meta, distance in zip(ids, documents, metadatas, distances):
        # ChromaDB returns L2 distance; convert to a 0-1 similarity score
        score = round(1 / (1 + float(distance)), 4)
        if float(distance) > threshold:
            log_stderr(f"chunk descartado por threshold (dist={distance:.3f} > {threshold}): {meta.get('title','')[:40]}")
            continue
        formatted.append({
            "chunk_id": chunk_id,
            "doc_id": meta.get("doc_id", ""),
            "title": meta.get("title", ""),
            "source_url": meta.get("source_url", ""),
            "persona": meta.get("persona", ""),
            "tags": meta.get("tags", ""),
            "chunk_index": meta.get("chunk_index", 0),
            "score": score,
            "distance": round(float(distance), 4),
            "text": text,
        })

    # Sort by score descending
    formatted.sort(key=lambda x: x["score"], reverse=True)

    return {
        "query": query,
        "collection": collection_name,
        "top_k": top_k,
        "total_results": len(formatted),
        "embedding_backend": cfg["embedding_backend"],
        "results": formatted,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Busca semântica em uma collection ChromaDB",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python tools/searcher.py --query "caridade e mediunidade" --collection romano --top-k 3
  python tools/searcher.py --query "formação do médium" --collection romano
""",
    )
    parser.add_argument("--query", required=True, help="Texto de busca em linguagem natural")
    parser.add_argument("--collection", required=True, help="Nome da collection ChromaDB")
    parser.add_argument("--top-k", type=int, default=5, help="Número de resultados (padrão: 5)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    result = search(args.query, args.collection, args.top_k, cfg)
    emit(result)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

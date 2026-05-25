#!/usr/bin/env python3
"""Lobotomizer — apaga memória de uma persona (ChromaDB + arquivos .md).

CLI:
  --persona <nome>    Persona alvo (obrigatório)
  --query <texto>     Filtrar por assunto; sem query = apagar tudo
  --dry-run           Mostra o que seria apagado sem deletar (padrão implícito)
  --confirm           Executa a deleção efetiva

Output contract:
  Dry-run: {"status":"preview","persona":"...","scope":"all|partial","query":"...","docs":[...],"total_docs":N,"total_chunks":N}
  Done:    {"status":"done","persona":"...","scope":"all|partial","deleted_docs":N,"deleted_chunks":N}
  Error:   {"error":"...","step":"lobotomizer"}
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "lobotomizer"
ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Saída
# ---------------------------------------------------------------------------

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log_stderr(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    load_dotenv(ROOT / ".env", override=True)
    return {
        "chromadb_path": ROOT / os.getenv("CHROMADB_PATH", "data/index"),
        "markdown_dir": ROOT / os.getenv("MARKDOWN_DIR", "data/markdown"),
        "ollama_embed_model": os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text:latest"),
        "embedding_backend": os.getenv("EMBEDDING_BACKEND", "ollama"),
    }


# ---------------------------------------------------------------------------
# ChromaDB
# ---------------------------------------------------------------------------

def get_collection(chromadb_path: Path, persona: str):
    """Retorna a collection ChromaDB da persona. Lança SystemExit se não existir."""
    try:
        import chromadb
    except ImportError:
        emit_error("chromadb não instalado: pip install chromadb")

    chromadb_path.mkdir(parents=True, exist_ok=True)
    try:
        client = chromadb.PersistentClient(path=str(chromadb_path))
        return client.get_collection(name="firekeeper_knowledge")
    except Exception as exc:
        emit_error(f"Não foi possível acessar a collection '{persona}': {exc}")


def list_docs_in_collection(collection, persona: str) -> list[dict]:
    """Retorna lista de documentos únicos com título, source_url e contagem de chunks."""
    try:
        result = collection.get(where={"persona": persona}, include=["metadatas"])
    except Exception as exc:
        emit_error(f"Falha ao listar documentos: {exc}")

    metadatas = result.get("metadatas") or []
    seen: dict[str, dict] = {}
    for meta in metadatas:
        doc_id = meta.get("doc_id", "")
        if not doc_id:
            continue
        if doc_id not in seen:
            seen[doc_id] = {
                "doc_id": doc_id,
                "title": meta.get("title", "(sem título)"),
                "source_url": meta.get("source_url", ""),
                "batch_id": meta.get("batch_id", ""),
                "chunks": 0,
            }
        seen[doc_id]["chunks"] += 1
    return list(seen.values())


def find_docs_by_query(collection, query: str, cfg: dict, persona: str) -> list[dict]:
    """Busca docs semanticamente relacionados à query.

    Tenta embedding via Ollama; cai para correspondência textual nos metadados
    caso Ollama esteja indisponível.
    """
    # Tentar busca semântica
    vec = _embed_query(query, cfg)
    if vec is not None:
        try:
            n = max(1, min(20, collection.count()))
            result = collection.query(
                query_embeddings=[vec],
                n_results=n,
                where={"persona": persona},
                include=["metadatas"],
            )
            metadatas = (result.get("metadatas") or [[]])[0]
            seen: dict[str, dict] = {}
            for meta in metadatas:
                doc_id = meta.get("doc_id", "")
                if doc_id and doc_id not in seen:
                    seen[doc_id] = {
                        "doc_id": doc_id,
                        "title": meta.get("title", "(sem título)"),
                        "source_url": meta.get("source_url", ""),
                        "batch_id": meta.get("batch_id", ""),
                        "chunks": 0,
                    }
            # Enriquecer com contagem de chunks
            all_docs = list_docs_in_collection(collection, persona)
            chunk_map = {d["doc_id"]: d["chunks"] for d in all_docs}
            for doc in seen.values():
                doc["chunks"] = chunk_map.get(doc["doc_id"], 0)
            return list(seen.values())
        except Exception as exc:
            log_stderr(f"Busca semântica falhou, usando filtro textual: {exc}")

    # Fallback: correspondência textual no título / source_url
    all_docs = list_docs_in_collection(collection, persona)
    q_lower = query.lower()
    return [
        d for d in all_docs
        if q_lower in d["title"].lower() or q_lower in d["source_url"].lower()
    ]


def _embed_query(query: str, cfg: dict) -> list[float] | None:
    if cfg.get("embedding_backend") != "ollama":
        return None
    try:
        import ollama as ollama_sdk
        resp = ollama_sdk.embeddings(model=cfg["ollama_embed_model"], prompt=query)
        return resp["embedding"]
    except Exception:
        return None


def delete_doc_from_collection(collection, doc_id: str, persona: str) -> int:
    """Remove todos os chunks de um doc_id. Retorna quantidade de chunks removidos."""
    try:
        result = collection.get(where={"$and": [{"doc_id": doc_id}, {"persona": persona}]}, include=[])
        ids = result.get("ids", [])
        if ids:
            collection.delete(ids=ids)
        return len(ids)
    except Exception as exc:
        log_stderr(f"Falha ao deletar doc_id={doc_id}: {exc}")
        return 0


def delete_markdown_file(markdown_dir: Path, persona: str, doc_id: str) -> bool:
    """Remove o arquivo .md cujo frontmatter 'id' corresponde a doc_id."""
    md_dir = markdown_dir / persona
    if not md_dir.exists():
        return False
    try:
        import frontmatter
    except ImportError:
        return False

    for md_file in md_dir.glob("*.md"):
        try:
            post = frontmatter.load(str(md_file))
            if post.metadata.get("id") == doc_id:
                md_file.unlink()
                log_stderr(f"Removido arquivo markdown: {md_file.name}")
                return True
        except Exception:
            continue
    return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Apaga memória de uma persona (ChromaDB + arquivos .md)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python tools/lobotomizer.py --persona romano --dry-run
  python tools/lobotomizer.py --persona romano --confirm
  python tools/lobotomizer.py --persona romano --query "Ana Estela" --dry-run
  python tools/lobotomizer.py --persona romano --query "Ana Estela" --confirm
""",
    )
    parser.add_argument("--persona", required=True, help="Persona alvo")
    parser.add_argument("--query", default="", help="Filtrar por assunto (apaga docs relacionados)")
    parser.add_argument("--dry-run", action="store_true", default=False, help="Preview sem deletar")
    parser.add_argument("--confirm", action="store_true", default=False, help="Executa a deleção")
    args = parser.parse_args()

    cfg = load_config()
    persona = args.persona.strip()
    query = args.query.strip()

    # Sem --confirm → forçar dry-run
    is_dry_run = not args.confirm

    if not persona:
        emit_error("Persona não pode ser vazia")

    scope = "partial" if query else "all"

    collection = get_collection(cfg["chromadb_path"], persona)

    if collection.count() == 0:
        emit({
            "status": "preview" if is_dry_run else "done",
            "persona": persona,
            "scope": scope,
            "query": query,
            "docs": [],
            "total_docs": 0,
            "total_chunks": 0,
            "deleted_docs": 0,
            "deleted_chunks": 0,
        })

    # Encontrar docs a apagar
    if query:
        log_stderr(f"Buscando docs relacionados a '{query}'...")
        docs = find_docs_by_query(collection, query, cfg, persona)
    else:
        log_stderr("Listando todos os docs da collection...")
        docs = list_docs_in_collection(collection, persona)

    total_chunks = sum(d["chunks"] for d in docs)

    # Dry-run: apenas preview
    if is_dry_run:
        emit({
            "status": "preview",
            "persona": persona,
            "scope": scope,
            "query": query,
            "docs": docs,
            "total_docs": len(docs),
            "total_chunks": total_chunks,
        })

    # Deleção efetiva
    log_stderr(f"Deletando {len(docs)} doc(s), {total_chunks} chunk(s) da persona '{persona}'...")
    deleted_docs = 0
    deleted_chunks = 0
    markdown_dir = cfg["markdown_dir"]

    for doc in docs:
        n = delete_doc_from_collection(collection, doc["doc_id"], persona)
        if n > 0:
            delete_markdown_file(markdown_dir, persona, doc["doc_id"])
            deleted_docs += 1
            deleted_chunks += n

    emit({
        "status": "done",
        "persona": persona,
        "scope": scope,
        "query": query,
        "deleted_docs": deleted_docs,
        "deleted_chunks": deleted_chunks,
    })


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

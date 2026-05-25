#!/usr/bin/env python3
"""Ingest a canonical markdown file into ChromaDB.

CLI:
  --file <caminho.md>       Markdown file with YAML frontmatter
  --collection <nome>       Target ChromaDB collection (must exist)

Output contract:
  Success: {"status":"done","doc_id":"<uuid>","chunks_inserted":<n>,"collection":"<nome>"}
  Error:   {"error":"...","step":"ingestor"}

Embedding backend (set via EMBEDDING_BACKEND in .env):
  ollama      — uses nomic-embed-text via Ollama (default when model available)
  local_hash  — deterministic hash-based fallback (no external dependency)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

import frontmatter
from dotenv import load_dotenv

STEP_NAME = "ingestor"

TOOL_META = {
    "name": "ingestor",
    "description": "Chunka o .md canônico, gera embeddings e indexa no ChromaDB. Marca tasks chunk e embed como done no batch manifest.",
    "applicable_when": ["tasks.format=done"],
    "inputs": {"file": "caminho do .md", "collection": "nome da collection ChromaDB", "batch_id": "ID do batch", "item_index": "índice do item"},
    "outputs": {"chunks_inserted": "número de chunks indexados", "doc_id": "ID do documento"},
    "cli_template": "ingestor.py --file {md_file} --collection {persona} --batch-id {batch_id} --item-index {item_index}",
    "produces_task": "embed",
    "sandbox": False,
}

# batch_manager lives in the same tools/ directory
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from batch_manager import update_item_task_status, find_batch_item_for_audio, AppConfig as BatchConfig
    _BATCH_MANAGER_AVAILABLE = True
except ImportError:
    _BATCH_MANAGER_AVAILABLE = False
EMBEDDING_DIM_HASH = 384  # fixed dim for local_hash backend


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
        "chunk_size": int(os.getenv("CHUNK_SIZE", "800")),
        "chunk_overlap": int(os.getenv("CHUNK_OVERLAP", "120")),
        "audio_chunk_size": int(os.getenv("AUDIO_CHUNK_SIZE", "700")),
        "audio_chunk_overlap": int(os.getenv("AUDIO_CHUNK_OVERLAP", "150")),
    }


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def chunk_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    """Paragraph-aware chunking.

    Splits the text on double-newlines first (paragraph boundaries).  Short
    paragraphs are merged together until they approach chunk_size.  Long
    paragraphs that exceed chunk_size are split by characters with overlap.
    This keeps semantically related sentences together and avoids mid-sentence
    cuts as much as possible.
    """
    import re
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', text.strip()) if p.strip()]

    chunks: list[str] = []
    current_parts: list[str] = []
    current_len: int = 0

    def _flush_current() -> None:
        if current_parts:
            chunks.append("\n\n".join(current_parts))

    for para in paragraphs:
        # Very long single paragraph: split by characters
        if len(para) > chunk_size:
            _flush_current()
            current_parts = []
            current_len = 0
            start = 0
            while start < len(para):
                end = start + chunk_size
                chunk = para[start:end].strip()
                if chunk:
                    chunks.append(chunk)
                if end >= len(para):
                    break
                start = end - overlap
            continue

        sep = 2 if current_parts else 0  # "\n\n" costs 2 chars
        if current_len + sep + len(para) > chunk_size and current_parts:
            _flush_current()
            # Carry overlap: re-use the last paragraph as context seed if it fits
            seed = current_parts[-1] if len(current_parts[-1]) <= overlap else ""
            current_parts = [seed, para] if seed else [para]
            current_len = (len(seed) + 2 + len(para)) if seed else len(para)
        else:
            current_parts.append(para)
            current_len += sep + len(para)

    _flush_current()
    return chunks


def chunk_audio_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    """Chunking por tamanho fixo com overlap maior, ideal para transcrições de áudio.

    Transcrições do Whisper raramente contêm \\n\\n naturais, então o chunking
    por parágrafo seria ineficaz. Este modo divide por tamanho de caractere,
    respeitando fronteiras de frase (`.`, `!`, `?`) quando possível.
    """
    import re
    text = text.strip()
    if not text:
        return []
    # Tenta quebrar em sentenças
    sentences = re.split(r'(?<=[.!?])\s+', text)
    chunks: list[str] = []
    current = ""
    for sent in sentences:
        if len(current) + len(sent) + 1 > chunk_size and current:
            chunks.append(current.strip())
            # Overlap: usa final do chunk anterior como semente
            carry = current[-overlap:].strip() if overlap else ""
            current = (carry + " " + sent).strip() if carry else sent
        else:
            current = (current + " " + sent).strip() if current else sent
    if current:
        chunks.append(current.strip())
    return chunks


# ---------------------------------------------------------------------------
# Embeddings
# ---------------------------------------------------------------------------

def _local_hash_embed(texts: list[str]) -> list[list[float]]:
    """Deterministic hash-based embedding for testing without Ollama."""
    result: list[list[float]] = []
    for text in texts:
        digest = hashlib.sha256(text.encode()).digest()
        # Repeat digest to fill EMBEDDING_DIM_HASH floats in [-1, 1]
        raw = (digest * (EMBEDDING_DIM_HASH // len(digest) + 1))[:EMBEDDING_DIM_HASH]
        vec = [(b / 127.5) - 1.0 for b in raw]
        result.append(vec)
    return result


def _ollama_embed(texts: list[str], model: str, base_url: str) -> list[list[float]]:
    """Generate embeddings via Ollama nomic-embed-text."""
    try:
        import ollama as ollama_sdk
    except ImportError:
        raise RuntimeError("ollama SDK não instalado: pip install ollama")

    result: list[list[float]] = []
    for text in texts:
        resp = ollama_sdk.embeddings(model=model, prompt=text)
        result.append(resp["embedding"])
    return result


def embed_texts(texts: list[str], cfg: dict[str, Any]) -> list[list[float]]:
    backend = cfg["embedding_backend"]
    if backend == "ollama":
        try:
            log_stderr(f"gerando embeddings com ollama ({cfg['ollama_embed_model']})")
            return _ollama_embed(texts, cfg["ollama_embed_model"], cfg["ollama_base_url"])
        except Exception as exc:
            emit_error(
                f"Ollama indisponível para embeddings: {exc}. "
                "Verifique se o Ollama está instalado e rodando (ollama serve)."
            )
    return _local_hash_embed(texts)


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

    # Cria a collection se não existir (ex: após reset do índice)
    try:
        return client.get_or_create_collection(name="firekeeper_knowledge")
    except Exception as exc:
        emit_error(f"Não foi possível acessar/criar collection 'firekeeper_knowledge': {exc}")


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------

def ingest(file_path: Path, collection_name: str, cfg: dict[str, Any]) -> dict[str, Any]:
    if not file_path.exists():
        emit_error(f"Arquivo não encontrado: {file_path}")

    # Parse frontmatter + content
    try:
        post = frontmatter.load(str(file_path))
    except Exception as exc:
        emit_error(f"Falha ao parsear frontmatter do arquivo: {exc}")

    content: str = post.content.strip()
    if not content:
        emit_error("Arquivo não contém conteúdo após o frontmatter.")

    meta = dict(post.metadata)
    doc_id: str = str(meta.get("id", ""))
    if not doc_id:
        # Derive a stable ID from file path
        doc_id = hashlib.sha256(str(file_path).encode()).hexdigest()[:32]

    title = str(meta.get("title", file_path.stem))
    persona = str(meta.get("persona", ""))
    source_url = str(meta.get("source_url", ""))
    tags = meta.get("tags", [])
    tags_str = ",".join(tags) if isinstance(tags, list) else str(tags)
    # Two-date model: when the original content was published vs. when we indexed it
    date_published = str(meta.get("date_published") or "").strip()
    date_ingested = str(meta.get("date_ingested") or meta.get("created") or "").strip()

    # Chunk — usa modo áudio para transcrições, modo parágrafo para web/texto
    source_type = str(meta.get("source_type", "")).lower()
    is_audio_source = source_type in {"audio", "audio_file", "url"} or not source_type
    if is_audio_source:
        # Verifica se o conteúdo parece transcrição (poucas quebras de parágrafo)
        para_count = content.count("\n\n")
        if para_count < max(2, len(content) // 1000):
            log_stderr(f"modo audio-chunk ativado (source_type={source_type!r}, \\n\\n count={para_count})")
            chunks = chunk_audio_text(content, cfg["audio_chunk_size"], cfg["audio_chunk_overlap"])
        else:
            chunks = chunk_text(content, cfg["chunk_size"], cfg["chunk_overlap"])
    else:
        chunks = chunk_text(content, cfg["chunk_size"], cfg["chunk_overlap"])
    if not chunks:
        emit_error("Nenhum chunk gerado. Verifique o conteúdo do arquivo.")

    log_stderr(f"doc_id={doc_id} chunks={len(chunks)} backend={cfg['embedding_backend']}")

    # Embed com prefixo de título para melhorar retrieval (especialmente transcrições em 1ª pessoa).
    # O texto armazenado no ChromaDB é o chunk original (legível); o embedding inclui o título
    # para que queries com o nome do palestrante/tema encontrem os chunks mesmo sem menção explícita.
    embed_inputs = [f"{title}\n\n{chunk}" for chunk in chunks]
    embeddings = embed_texts(embed_inputs, cfg)

    # Prepare ChromaDB upsert
    collection = get_collection(cfg["chromadb_path"], collection_name)

    ids = [f"{doc_id}_chunk{i}" for i in range(len(chunks))]
    metadatas = [
        {
            "doc_id": doc_id,
            "persona": persona,
            "title": title,
            "tags": tags_str,
            "source_url": source_url,
            "chunk_index": i,
            "file_path": str(file_path),
            "date_published": date_published,
            "date_ingested": date_ingested,
        }
        for i in range(len(chunks))
    ]

    try:
        collection.upsert(
            ids=ids,
            documents=chunks,
            embeddings=embeddings,
            metadatas=metadatas,
        )
    except Exception as exc:
        emit_error(f"Falha ao inserir chunks no ChromaDB: {exc}")

    log_stderr(f"upsert concluído: {len(chunks)} chunks na collection '{collection_name}'")

    # Update batch tasks: chunk + embed → done
    batch_update = _update_batch_tasks(meta, persona, cfg)

    return {
        "status": "done",
        "doc_id": doc_id,
        "chunks_inserted": len(chunks),
        "collection": collection_name,
        "title": title,
        "embedding_backend": cfg["embedding_backend"],
        "batch_updated": batch_update,
    }


def _update_batch_tasks(meta: dict[str, Any], persona: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Mark chunk + embed tasks as done in the batch manifest, if resolvable."""
    if not _BATCH_MANAGER_AVAILABLE:
        log_stderr("batch_manager indisponível, pulando atualização de batch")
        return {"skipped": True, "reason": "batch_manager unavailable"}

    # Prioridade 1: batch_id e item_index explícitos passados pelo caller (sem heurística)
    batch_id: str = cfg.get("_forced_batch_id", "") or str(meta.get("series_id", "")).strip()
    item_index: int | None = cfg.get("_forced_item_index", None)

    if batch_id and item_index is None:
        # Prioridade 2: slug do item — mais preciso que source_url para PDFs multi-item
        source_url = str(meta.get("source_url", ""))
        doc_slug = str(meta.get("slug", "")).strip()
        try:
            batch_cfg = BatchConfig()
            from batch_manager import load_batch
            batch = load_batch(batch_id, persona, batch_cfg)
            for item in batch.get("items", []):
                if not isinstance(item, dict):
                    continue
                item_slug = str(item.get("slug", ""))
                item_url = str(item.get("url", ""))
                # Match por slug exato (mais confiável para PDFs com mesma URL)
                if doc_slug and item_slug and (doc_slug == item_slug or doc_slug in item_slug or item_slug in doc_slug):
                    item_index = int(item.get("index", 0))
                    break
                # Match por source_url apenas se não houver múltiplos itens com mesma URL
                urls = [str(i.get("url", "")) for i in batch.get("items", [])]
                if source_url and item_url == source_url and urls.count(source_url) == 1:
                    item_index = int(item.get("index", 0))
                    break
        except Exception as exc:
            log_stderr(f"batch lookup falhou: {exc}")

    # Prioridade 3: scan por file_path de áudio
    if batch_id and item_index is None:
        file_path_str = str(meta.get("file_path", ""))
        if file_path_str:
            try:
                batch_cfg = BatchConfig()
                audio_path = Path(file_path_str)
                match = find_batch_item_for_audio(persona, audio_path, batch_cfg)
                if match:
                    batch_id = match["batch_id"]
                    item_index = match["item_index"]
            except Exception as exc:
                log_stderr(f"find_batch_item_for_audio falhou: {exc}")

    if not batch_id or item_index is None:
        log_stderr("batch_id ou item_index não encontrado, pulando atualização de batch")
        return {"skipped": True, "reason": "batch item not resolved"}

    updated_tasks: list[str] = []
    try:
        batch_cfg = BatchConfig()
        for task in ("chunk", "embed"):
            update_item_task_status(
                batch_id=batch_id,
                persona=persona,
                item_index=item_index,
                task_name=task,
                new_status="done",
                cfg=batch_cfg,
            )
            updated_tasks.append(task)
        log_stderr(f"batch {batch_id} item {item_index}: tasks {updated_tasks} → done")
        return {"batch_id": batch_id, "item_index": item_index, "tasks_updated": updated_tasks}
    except Exception as exc:
        log_stderr(f"falha ao atualizar batch tasks: {exc}")
        return {"skipped": True, "reason": str(exc)}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingere um arquivo .md canônico no ChromaDB",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python tools/ingestor.py --file data/markdown/romano/reuniao_232.md --collection romano
  python tools/ingestor.py --file ... --collection romano --batch-id 20260428_152507 --item-index 3
""",
    )
    parser.add_argument("--file", required=True, help="Caminho para o arquivo .md com frontmatter")
    parser.add_argument("--collection", required=True, help="Nome da collection ChromaDB")
    parser.add_argument("--batch-id", default="", help="ID do batch (força atualização do manifest)")
    parser.add_argument("--item-index", type=int, default=-1, help="Índice do item no batch (0-based)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    file_path = Path(args.file)
    if not file_path.is_absolute():
        file_path = cfg["root"] / file_path
    # Injeta batch_id e item_index explícitos no cfg para override da heurística
    if args.batch_id:
        cfg["_forced_batch_id"] = args.batch_id
    if args.item_index >= 0:
        cfg["_forced_item_index"] = args.item_index
    result = ingest(file_path, args.collection, cfg)
    emit(result)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

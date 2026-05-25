#!/usr/bin/env python3
"""Keep persona markdown memory in sync with training outputs.

Responsibilities:
- Ensure personas/<persona>.md has a "## Memory" section.
- Append memory entries for new training artifacts (idempotent via memory_id marker).
- Reindex the persona markdown itself into ChromaDB collection.

CLI examples:
  python tools/persona_memory_sync.py --persona romano --file data/markdown/romano/doc.md --batch-id 20260430_120005 --item-index 0
  python tools/persona_memory_sync.py --persona romano --backfill
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import frontmatter
from dotenv import load_dotenv

STEP_NAME = "persona_memory_sync"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Atualiza o bloco Memory da persona com aprendizados de treino e reindexa o arquivo da persona no ChromaDB.",
    "applicable_when": ["apos formatter/interpreter durante pipeline de ingestao"],
    "inputs": {
        "persona": "nome da persona",
        "file": "markdown canonico treinado (opcional em --backfill)",
        "batch_id": "id do batch (opcional)",
        "item_index": "indice do item no batch (opcional)",
        "backfill": "reconstrui Memory usando data/markdown/<persona>/*.md",
    },
    "outputs": {
        "memory_entries_added": "quantidade de entradas adicionadas",
        "persona_file": "arquivo da persona atualizado",
        "persona_chunks": "chunks indexados do arquivo da persona",
    },
    "cli_template": "persona_memory_sync.py --persona {persona} --file {md_file} --batch-id {batch_id} --item-index {item_index}",
    "produces_task": "memory_sync",
    "sandbox": False,
}


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)


def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "personas_dir": root / os.getenv("PERSONAS_DIR", "personas"),
        "data_dir": root / os.getenv("DATA_DIR", "data"),
        "chromadb_path": root / os.getenv("CHROMADB_PATH", "data/index"),
        "embedding_backend": os.getenv("EMBEDDING_BACKEND", "ollama"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_embed_model": os.getenv("OLLAMA_EMBED_MODEL", "qwen3-embedding:latest"),
        "chunk_size": int(os.getenv("CHUNK_SIZE", "800")),
        "chunk_overlap": int(os.getenv("CHUNK_OVERLAP", "120")),
    }


def _ensure_memory_section(text: str) -> str:
    if "\n## Memory\n" in text or text.rstrip().endswith("## Memory"):
        return text

    idx = text.find("## System Prompt")
    if idx < 0:
        return text.rstrip() + "\n\n## Memory\n\n"

    after_sp = text.find("\n## ", idx + len("## System Prompt"))
    insert_block = "\n\n## Memory\n\n"
    if after_sp < 0:
        return text.rstrip() + insert_block
    return text[:after_sp].rstrip() + insert_block + text[after_sp:]


def _split_sections(text: str) -> tuple[str, str, str]:
    """Returns (before_memory, memory_block, after_memory)."""
    marker = "\n## Memory\n"
    idx = text.find(marker)
    if idx < 0:
        text = _ensure_memory_section(text)
        idx = text.find(marker)
        if idx < 0:
            # Defensive fallback
            return text.rstrip(), "\n## Memory\n\n", ""

    start = idx + 1
    next_h = text.find("\n## ", start + len("## Memory\n"))
    if next_h < 0:
        return text[:start], text[start:], ""
    return text[:start], text[start:next_h], text[next_h:]


def _extract_meta_from_md(md_file: Path) -> dict[str, Any]:
    post = frontmatter.load(str(md_file))
    metadata = dict(post.metadata)
    content = (post.content or "").strip()
    tags = metadata.get("tags")
    if tags is None:
        tags = []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    tags = [str(t).strip() for t in tags if str(t).strip()]

    title = str(metadata.get("title") or md_file.stem)
    summary = str(metadata.get("summary") or "").strip()
    source_url = str(metadata.get("source_url") or "").strip()
    date_ingested = str(metadata.get("date_ingested") or metadata.get("created") or "").strip()
    if not date_ingested:
        date_ingested = datetime.now().strftime("%Y-%m-%d")

    description = summary or (content[:220].replace("\n", " ").strip())
    reflection = (
        f"O treino ampliou o repertório de {title.lower()}"
        if title
        else "O treino ampliou o repertório da persona"
    )
    categories = tags[:6]

    seed = f"{md_file.resolve()}|{title}|{source_url}|{date_ingested}"
    memory_id = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]

    return {
        "memory_id": memory_id,
        "timestamp": date_ingested,
        "title": title,
        "source_url": source_url,
        "categories": categories,
        "description": description,
        "reflection": reflection,
        "reference": str(md_file),
    }


def _entry_to_markdown(entry: dict[str, Any]) -> str:
    categories = ", ".join(entry.get("categories", [])) or "geral"
    source_url = entry.get("source_url", "")
    source_part = source_url if source_url else "origem local"
    return (
        f"<!-- memory_id:{entry['memory_id']} -->\n"
        f"### {entry['timestamp']} | treinamento\n"
        f"- fonte: {source_part}\n"
        f"- categorias: {categories}\n"
        f"- descricao: {entry['description']}\n"
        f"- reflexao: {entry['reflection']}\n"
        f"- referencias: {entry['reference']}\n"
    )


def _append_memory_entries(persona_file: Path, entries: list[dict[str, Any]]) -> int:
    current = persona_file.read_text(encoding="utf-8")
    current = _ensure_memory_section(current)

    before, memory_block, after = _split_sections(current)
    existing_ids = set(re.findall(r"memory_id:([0-9a-f]{12})", memory_block))

    to_add = [e for e in entries if e.get("memory_id") not in existing_ids]
    if not to_add:
        return 0

    memory_out = memory_block.rstrip() + "\n\n" + "\n\n".join(_entry_to_markdown(e) for e in to_add) + "\n"
    updated = before.rstrip() + "\n" + memory_out + (after if after.startswith("\n") else "\n" + after)
    persona_file.write_text(updated, encoding="utf-8")
    return len(to_add)


def _chunk_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    if not text.strip():
        return []
    chunks: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        j = min(n, i + chunk_size)
        chunks.append(text[i:j].strip())
        if j >= n:
            break
        i = max(i + 1, j - overlap)
    return [c for c in chunks if c]


def _reindex_persona_file(persona_file: Path, persona: str, cfg: dict[str, Any]) -> dict[str, Any]:
    try:
        import chromadb
    except ImportError:
        emit_error("chromadb não instalado: pip install chromadb")

    from ingestor import embed_texts

    text = persona_file.read_text(encoding="utf-8")
    chunks = _chunk_text(text, cfg["chunk_size"], cfg["chunk_overlap"])
    if not chunks:
        return {"chunks": 0}

    doc_id = hashlib.sha256(str(persona_file.resolve()).encode("utf-8")).hexdigest()[:32]
    ids = [f"{doc_id}_chunk{i}" for i in range(len(chunks))]
    metadatas = [
        {
            "doc_id": doc_id,
            "persona": persona,
            "title": f"persona_memory::{persona}",
            "tags": "persona,memory",
            "source_url": "",
            "chunk_index": i,
            "file_path": str(persona_file),
            "source_type": "persona_memory",
            "date_ingested": datetime.now().strftime("%Y-%m-%d"),
        }
        for i in range(len(chunks))
    ]
    embeddings = embed_texts(chunks, cfg)

    client = chromadb.PersistentClient(path=str(cfg["chromadb_path"]))
    col = client.get_or_create_collection(name="firekeeper_knowledge")

    old_ids = col.get(where={"doc_id": doc_id}, include=[]).get("ids", [])
    if old_ids:
        col.delete(ids=old_ids)

    col.upsert(ids=ids, documents=chunks, embeddings=embeddings, metadatas=metadatas)
    return {"chunks": len(chunks), "doc_id": doc_id}


def _collect_backfill_entries(persona: str, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    md_dir = cfg["data_dir"] / "markdown" / persona
    if not md_dir.exists():
        return []
    entries: list[dict[str, Any]] = []
    for md in sorted(md_dir.glob("*.md")):
        try:
            entries.append(_extract_meta_from_md(md))
        except Exception as exc:
            log(f"backfill ignorou {md.name}: {exc}")
    return entries


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Sync persona Memory block and index")
    p.add_argument("--persona", required=True)
    p.add_argument("--file", default="")
    p.add_argument("--batch-id", default="")
    p.add_argument("--item-index", default="")
    p.add_argument("--backfill", action="store_true")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()

    persona_file = cfg["personas_dir"] / f"{args.persona}.md"
    if not persona_file.exists():
        emit_error(f"Persona não encontrada: {persona_file}")

    entries: list[dict[str, Any]] = []
    if args.backfill:
        entries.extend(_collect_backfill_entries(args.persona, cfg))
    elif args.file:
        md_file = Path(args.file)
        if not md_file.is_absolute():
            md_file = cfg["root"] / md_file
        if not md_file.exists():
            emit_error(f"Arquivo markdown não encontrado: {md_file}")
        entries.append(_extract_meta_from_md(md_file))
    else:
        emit_error("Use --file para sync unitário ou --backfill para histórico")

    added = _append_memory_entries(persona_file, entries)
    idx = _reindex_persona_file(persona_file, args.persona, cfg)

    emit(
        {
            "status": "done",
            "persona": args.persona,
            "persona_file": str(persona_file),
            "memory_entries_added": added,
            "persona_chunks": idx.get("chunks", 0),
            "doc_id": idx.get("doc_id", ""),
            "batch_id": args.batch_id,
            "item_index": args.item_index,
        }
    )


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

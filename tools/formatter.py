#!/usr/bin/env python3
"""Format a transcription + batch metadata into a canonical markdown file.

Reads metadata from the batch manifest (source of truth), reads the raw
transcription text, calls Ollama to extract tags/summary/tone, and writes
a .md file with complete YAML frontmatter ready for ingestor.py.

CLI:
  --batch-id <id>      Batch ID (e.g. 20260423_154546)
  --item-index <n>     Item index within the batch (default: 0)
  --persona <nome>     Persona name

Output contract:
  Success: {"status":"done","file":"<path>","id":"<uuid>","metadata_source":"llm|heuristic"}
  Error:   {"error":"...","step":"formatter"}

Notes:
  - Uses OLLAMA_METADATA_MODEL from .env for metadata extraction
  - Falls back to heuristic (title keywords) if Ollama unavailable
  - Follows the batch-as-index pattern: reads from batch, updates task 'format' to done
  - Avoids frontmatter.dumps() — uses manual YAML writing (known serialization issue)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "formatter"

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from batch_manager import (
        AppConfig as BatchConfig,
        load_batch,
        update_item_task_status,
    )
    _BATCH_MANAGER_AVAILABLE = True
except ImportError:
    _BATCH_MANAGER_AVAILABLE = False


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
    load_dotenv(root / ".env")
    return {
        "root": root,
        "data_dir": root / os.getenv("DATA_DIR", "data"),
        "personas_dir": root / os.getenv("PERSONAS_DIR", "personas"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_metadata_model": os.getenv("OLLAMA_METADATA_MODEL", "llama3.1:8b"),
    }


# ---------------------------------------------------------------------------
# Metadata extraction via LLM
# ---------------------------------------------------------------------------

_METADATA_SYSTEM_PROMPT = """Você é um assistente que analisa transcrições de áudio espiritual/religioso.
Dado um trecho de transcrição, extraia as seguintes informações em JSON válido:
- tags: lista de 3 a 7 palavras-chave em snake_case (ex: mediunidade, formacao_moral, caridade)
- summary: resumo em 1-2 frases em português descrevendo o tema principal
- speaker_tone: tom do palestrante (ex: didático, reflexivo, amoroso, incisivo)

Responda APENAS com JSON, sem texto adicional. Exemplo:
{"tags": ["mediunidade", "formacao_moral"], "summary": "Reunião sobre...", "speaker_tone": "didático"}"""


def _extract_metadata_llm(text_sample: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Extract tags/summary/tone using Ollama LLM."""
    try:
        import ollama as ollama_sdk
    except ImportError:
        raise RuntimeError("ollama SDK não instalado")

    # Use first ~3000 chars as sample (enough context, fast response)
    sample = text_sample[:3000].strip()

    log_stderr(f"chamando ollama ({cfg['ollama_metadata_model']}) para extração de metadata")
    resp = ollama_sdk.chat(
        model=cfg["ollama_metadata_model"],
        messages=[
            {"role": "system", "content": _METADATA_SYSTEM_PROMPT},
            {"role": "user", "content": f"Transcrição:\n{sample}"},
        ],
        format="json",
        options={"temperature": 0},
    )

    raw = resp["message"]["content"].strip()
    log_stderr(f"resposta raw: {raw[:200]}")

    data = json.loads(raw)

    # Normalize fields
    tags = data.get("tags", [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",")]
    tags = [str(t).strip().lower().replace(" ", "_") for t in tags if t]

    summary = str(data.get("summary", "")).strip()
    speaker_tone = str(data.get("speaker_tone", "")).strip()

    return {"tags": tags, "summary": summary, "speaker_tone": speaker_tone}


def _extract_metadata_heuristic(title: str, source_url: str) -> dict[str, Any]:
    """Simple heuristic fallback when Ollama is unavailable."""
    log_stderr("usando fallback heurístico para metadata")

    # Basic keyword list from title
    stopwords = {"de", "do", "da", "dos", "das", "e", "o", "a", "os", "as", "em", "um", "uma"}
    words = re.sub(r"[^a-záéíóúãõâêôüç\s]", " ", title.lower()).split()
    tags = [w for w in words if len(w) > 3 and w not in stopwords][:5]
    if not tags:
        tags = ["audio", "transcricao"]

    return {
        "tags": tags,
        "summary": f"Transcrição de: {title}",
        "speaker_tone": "não identificado",
    }


def extract_metadata(text: str, title: str, source_url: str, cfg: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Returns (metadata_dict, source) where source is 'llm' or 'heuristic'."""
    try:
        meta = _extract_metadata_llm(text, cfg)
        return meta, "llm"
    except Exception as exc:
        log_stderr(f"ollama metadata falhou ({exc}), usando heurística")
        return _extract_metadata_heuristic(title, source_url), "heuristic"


# ---------------------------------------------------------------------------
# Batch reading
# ---------------------------------------------------------------------------

def read_batch_item(batch_id: str, item_index: int, persona: str, cfg: dict[str, Any]) -> dict[str, Any]:
    if not _BATCH_MANAGER_AVAILABLE:
        emit_error("batch_manager indisponível. Verifique a instalação.")

    try:
        batch_cfg = BatchConfig()
        batch = load_batch(batch_id, persona, batch_cfg)
    except Exception as exc:
        emit_error(f"Não foi possível carregar batch '{batch_id}': {exc}")

    items = batch.get("items", [])
    if item_index < 0 or item_index >= len(items):
        emit_error(f"item_index {item_index} inválido (batch tem {len(items)} items)")

    item = items[item_index]
    outputs = item.get("tool_outputs", {})
    transcribe_out = outputs.get("transcribe", {})

    raw_file = transcribe_out.get("raw_file", "")
    if not raw_file:
        emit_error(f"Item {item_index} do batch '{batch_id}' não tem raw_file em tool_outputs.transcribe. Execute o transcriber primeiro.")

    return {
        "batch_id": batch_id,
        "item_index": item_index,
        "persona": persona,
        "title": item.get("title", ""),
        "slug": item.get("slug", ""),
        "url": item.get("url", ""),
        "created": batch.get("created", str(date.today())),
        "raw_file": Path(raw_file),
    }


# ---------------------------------------------------------------------------
# Markdown generation (manual YAML — avoids frontmatter.dumps() wrapping issue)
# ---------------------------------------------------------------------------

def _yaml_str(value: str) -> str:
    """Quote a YAML string value if it contains special chars."""
    if any(c in value for c in (':',  '#', '{', '}', '[', ']', ',', '&', '*', '?', '|', '>', "'", '"', '%', '@', '`')):
        return "'" + value.replace("'", "''") + "'"
    return value if value else "''"


def build_markdown(item_data: dict[str, Any], meta: dict[str, Any], content: str, doc_id: str) -> str:
    content_hash = hashlib.sha256(content.encode()).hexdigest()
    tags_yaml = "\n".join(f"  - {t}" for t in meta["tags"])

    lines = [
        "---",
        f"id: {doc_id}",
        f"persona: {item_data['persona']}",
        f"series_id: '{item_data['batch_id']}'",
        f"title: {_yaml_str(item_data['title'])}",
        f"source_url: {item_data['url']}",
        f"slug: {item_data['slug']}",
        f"created: '{item_data['created']}'",
        f"date: '{date.today()}'",
        "tags:",
        tags_yaml,
        f"summary: {_yaml_str(meta['summary'])}",
        f"speaker_tone: {_yaml_str(meta['speaker_tone'])}",
        f"hash: sha256:{content_hash}",
        "status: ready",
        "---",
        "",
        content,
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------

def format_document(batch_id: str, item_index: int, persona: str, cfg: dict[str, Any]) -> dict[str, Any]:
    # 1. Read batch item
    item_data = read_batch_item(batch_id, item_index, persona, cfg)

    raw_file = item_data["raw_file"]
    if not raw_file.is_absolute():
        raw_file = cfg["root"] / raw_file
    if not raw_file.exists():
        emit_error(f"Arquivo de transcrição não encontrado: {raw_file}")

    log_stderr(f"lendo transcrição: {raw_file}")
    content = raw_file.read_text(encoding="utf-8").strip()
    if not content:
        emit_error("Arquivo de transcrição está vazio.")

    # 2. Extract metadata via LLM
    meta, meta_source = extract_metadata(content, item_data["title"], item_data["url"], cfg)

    # 3. Generate doc_id (stable: based on batch+slug)
    doc_id = "doc_" + hashlib.sha256(f"{persona}_{batch_id}_{item_data['slug']}".encode()).hexdigest()[:24]

    # 4. Build markdown
    md_content = build_markdown(item_data, meta, content, doc_id)

    # 5. Write file
    out_dir = cfg["data_dir"] / "markdown" / persona
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = item_data["slug"] or re.sub(r"[^\w]", "_", item_data["title"].lower())[:50]
    out_file = out_dir / f"{slug}.md"

    out_file.write_text(md_content, encoding="utf-8")
    log_stderr(f"arquivo gerado: {out_file}")

    # 6. Update batch task 'format' → done
    if _BATCH_MANAGER_AVAILABLE:
        try:
            batch_cfg = BatchConfig()
            update_item_task_status(
                batch_id=batch_id,
                persona=persona,
                item_index=item_index,
                task_name="format",
                new_status="done",
                output_files={"markdown_file": str(out_file)},
                cfg=batch_cfg,
            )
            log_stderr(f"batch {batch_id} item {item_index}: task 'format' → done")
        except Exception as exc:
            log_stderr(f"aviso: falha ao atualizar batch task 'format': {exc}")

    return {
        "status": "done",
        "file": str(out_file),
        "id": doc_id,
        "title": item_data["title"],
        "tags": meta["tags"],
        "summary": meta["summary"],
        "metadata_source": meta_source,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Formata transcrição + batch em arquivo .md canônico",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python tools/formatter.py --batch-id 20260423_154546 --persona romano
  python tools/formatter.py --batch-id 20260423_154546 --item-index 0 --persona romano
""",
    )
    parser.add_argument("--batch-id", required=True, help="Batch ID (ex: 20260423_154546)")
    parser.add_argument("--item-index", type=int, default=0, help="Índice do item no batch (padrão: 0)")
    parser.add_argument("--persona", required=True, help="Nome da persona")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    result = format_document(args.batch_id, args.item_index, args.persona, cfg)
    emit(result)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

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

TOOL_META = {
    "name": "formatter",
    "description": "Formata transcrição bruta ou texto raw em markdown canônico com frontmatter YAML (metadados, tags, summary via LLM).",
    "applicable_when": ["tasks.transcribe=done", "tasks.transcribe=skipped", "source_type=pdf_file", "source_type=text_file", "source_type=website"],
    "inputs": {"batch_id": "ID do batch", "item_index": "índice do item", "persona": "nome da persona"},
    "outputs": {"file": "caminho do .md gerado", "id": "doc_id UUID"},
    "cli_template": "formatter.py --batch-id {batch_id} --item-index {item_index} --persona {persona}",
    "produces_task": "format",
    "sandbox": False,
}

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
    load_dotenv(root / ".env", override=True)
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

_METADATA_SYSTEM_PROMPT_AUDIO = """Você é um assistente que analisa transcrições de áudio/vídeo.
Dado um trecho de transcrição, extraia as seguintes informações em JSON válido:
- tags: lista de 5 a 12 palavras-chave em snake_case cobrindo TODOS os temas principais mencionados (ex: saude_digital, sus, prouni, politicas_publicas, transformacao_digital)
- summary: resumo em 2-3 frases em português descrevendo os PRINCIPAIS temas abordados (não apenas o início do trecho)
- speaker_tone: tom do palestrante (ex: didático, reflexivo, amoroso, incisivo, técnico, narrativo)

IMPORTANTE: as tags devem refletir TODOS os assuntos relevantes do trecho, não apenas o primeiro tema mencionado.
Responda APENAS com JSON, sem texto adicional. Exemplo:
{"tags": ["saude_digital", "sus", "prouni", "transformacao_digital"], "summary": "Palestrante discute X e Y...", "speaker_tone": "reflexivo"}"""

_METADATA_SYSTEM_PROMPT_TEXT = """Você é um assistente que analisa textos web, artigos e documentos.
Dado um trecho de texto, extraia as seguintes informações em JSON válido:
- tags: lista de 3 a 7 palavras-chave em snake_case (ex: saude_digital, sus, telemedicina)
- summary: resumo em 1-2 frases em português descrevendo o tema central do trecho
- speaker_tone: estilo do texto (ex: jornalístico, científico, informativo, doutrinário, narrativo)
- date_published: data de publicação/criação do conteúdo no formato YYYY-MM-DD. Use null se não encontrar.

Responda APENAS com JSON, sem texto adicional. Exemplo:
{"tags": ["saude_digital", "sus"], "summary": "Artigo sobre...", "speaker_tone": "jornalístico", "date_published": "2023-01-27"}"""


def _extract_date_from_url(url: str) -> str:
    """Try to extract a publication date embedded in the URL (e.g. /2023/01/27/)."""
    patterns = [
        r'(\d{4})[/\-](\d{2})[/\-](\d{2})',  # 2023/01/27 or 2023-01-27
        r'/(\d{4})(\d{2})(\d{2})/',            # /20230127/
    ]
    for p in patterns:
        m = re.search(p, url)
        if m:
            year, month, day = m.group(1), m.group(2), m.group(3)
            try:
                d = date(int(year), int(month), int(day))
                # Sanity check: year between 2000 and today
                if 2000 <= d.year <= date.today().year:
                    return str(d)
            except ValueError:
                continue
    return ""


def _extract_metadata_llm(text_sample: str, cfg: dict[str, Any], source_type: str = "audio") -> dict[str, Any]:
    """Extract tags/summary/tone using Ollama LLM."""
    try:
        import ollama as ollama_sdk
    except ImportError:
        raise RuntimeError("ollama SDK não instalado")

    # Amostra inteligente: início + meio + fim (cobre toda a extensão do conteúdo)
    max_sample = 7000
    n = len(text_sample)
    if n <= max_sample:
        sample = text_sample.strip()
    else:
        # Divide em 3 partes iguais e pega um terço de cada
        third = max_sample // 3
        start_part = text_sample[:third].strip()
        mid_start = n // 2 - third // 2
        mid_part = text_sample[mid_start: mid_start + third].strip()
        end_part = text_sample[-third:].strip()
        sample = f"{start_part}\n\n[...trecho do meio...]\n\n{mid_part}\n\n[...trecho final...]\n\n{end_part}"
    sample = sample[:max_sample]  # garantia de limite

    # Choose prompt based on content origin
    # website, text_file, pdf_file, image_file all use the text/document prompt
    is_text_doc = source_type in {"text_file", "pdf_file", "image_file", "website"}
    system_prompt = _METADATA_SYSTEM_PROMPT_TEXT if is_text_doc else _METADATA_SYSTEM_PROMPT_AUDIO
    user_label = "Texto" if is_text_doc else "Transcrição"

    log_stderr(f"chamando ollama ({cfg['ollama_metadata_model']}) para extração de metadata (source_type={source_type})")
    
    prompt_hint = cfg.get("prompt_hint", "")
    content_query = f"{user_label}:\n{sample}"
    if prompt_hint:
        content_query = f"HINT: {prompt_hint}\n\n" + content_query

    resp = ollama_sdk.chat(
        model=cfg["ollama_metadata_model"],
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": content_query},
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
    date_published = str(data.get("date_published") or "").strip()
    # Validate date format; discard if malformed
    if date_published:
        try:
            date.fromisoformat(date_published)
        except ValueError:
            date_published = ""

    return {"tags": tags, "summary": summary, "speaker_tone": speaker_tone, "date_published": date_published}


def _extract_metadata_heuristic(title: str, source_url: str) -> dict[str, Any]:
    """Simple heuristic fallback when Ollama is unavailable."""
    log_stderr("usando fallback heurístico para metadata")

    # Basic keyword list from title
    stopwords = {"de", "do", "da", "dos", "das", "e", "o", "a", "os", "as", "em", "um", "uma"}
    words = re.sub(r"[^a-záéíóúãõâêôüç\s]", " ", title.lower()).split()
    tags = [w for w in words if len(w) > 3 and w not in stopwords][:5]
    if not tags:
        tags = ["audio", "transcricao"]

    date_published = _extract_date_from_url(source_url)

    return {
        "tags": tags,
        "summary": f"Transcrição de: {title}",
        "speaker_tone": "não identificado",
        "date_published": date_published,
    }


def extract_metadata(text: str, title: str, source_url: str, cfg: dict[str, Any], source_type: str = "audio") -> tuple[dict[str, Any], str]:
    """Returns (metadata_dict, source) where source is 'llm' or 'heuristic'."""
    try:
        meta = _extract_metadata_llm(text, cfg, source_type=source_type)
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

    # Bypass direto: se o executor já sabe o caminho do arquivo de transcrição, usa diretamente
    raw_file_override = cfg.get("raw_file_override", "").strip()
    if raw_file_override:
        candidate = Path(raw_file_override)
        if not candidate.is_absolute():
            candidate = cfg["root"] / candidate
        if candidate.exists():
            log_stderr(f"raw_file via override direto: {raw_file_override}")
            item["title"] = item.get("title") or candidate.stem
            item["slug"] = item.get("slug") or candidate.stem
            item["url"] = item.get("url", "")
            return {
                "batch_id": batch_id,
                "item_index": item_index,
                "persona": persona,
                "title": item.get("title", candidate.stem),
                "slug": item.get("slug", candidate.stem),
                "url": item.get("url", ""),
                "source_type": item.get("source_type", "url"),
                "created": batch.get("created", str(date.today())),
                "raw_file": candidate,
            }
        log_stderr(f"raw_file_override '{raw_file_override}' não encontrado, continuando busca normal")

    # Heurística de resiliência: se não está no manifest ou a pasta do batch mudou ligeiramente
    if not raw_file:
        raw_persona_dir = cfg["root"] / cfg["data_dir"] / "raw" / persona
        slug = item.get("slug", "")
        
        # 1. Tenta o caminho direto se a pasta existir
        batch_dir = raw_persona_dir / batch_id
        if not batch_dir.exists():
            # 2. Se a pasta do batch_id não existe, busca a pasta MAIS RECENTE que contenha o arquivo do slug
            log_stderr(f"Pasta do batch {batch_id} não encontrada. Buscando alternativa para o slug '{slug}'...")
            possible_batches = sorted(raw_persona_dir.glob("202*"), key=lambda p: p.stat().st_mtime, reverse=True)
            for pb in possible_batches[:5]: # Verifica os 5 últimos batches
                candidates = list(pb.glob(f"{slug}*_raw.txt"))
                if candidates:
                    batch_dir = pb
                    log_stderr(f"Batch alternativo encontrado: {pb.name}")
                    break
        
        candidates = list(batch_dir.glob(f"{slug}*_raw.txt")) if batch_dir.exists() else []
        if candidates:
            raw_file = str(candidates[0].relative_to(cfg["root"]))
            log_stderr(f"raw_file localizado: {raw_file}")
        else:
            emit_error(f"Item {item_index} ('{slug}') não encontrado no batch {batch_id} ou arredores. Verifique se o transcriber gerou o arquivo.")

    return {
        "batch_id": batch_id,
        "item_index": item_index,
        "persona": persona,
        "title": item.get("title", ""),
        "slug": item.get("slug", ""),
        "url": item.get("url", ""),
        "source_type": item.get("source_type", "url"),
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


def build_markdown(item_data: dict[str, Any], meta: dict[str, Any], content: str, doc_id: str, notes: str = "") -> str:
    content_hash = hashlib.sha256(content.encode()).hexdigest()
    tags_yaml = "\n".join(f"  - {t}" for t in meta["tags"])
    date_published = meta.get("date_published") or ""
    date_ingested = str(date.today())

    lines = [
        "---",
        f"id: {doc_id}",
        f"persona: {item_data['persona']}",
        f"series_id: '{item_data['batch_id']}'",
        f"title: {_yaml_str(item_data['title'])}",
        f"source_url: {item_data['url']}",
        f"slug: {item_data['slug']}",
        f"created: '{item_data['created']}'",
        f"date_ingested: '{date_ingested}'",
        f"date_published: {_yaml_str(date_published) if date_published else 'null'}",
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
    if notes:
        lines += ["", "## Contexto do usuário", "", notes]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------

def format_document(batch_id: str, item_index: int, persona: str, cfg: dict[str, Any]) -> dict[str, Any]:
    # 1. Read batch item
    item_data = read_batch_item(batch_id, item_index, persona, cfg)

    # Apply CLI overrides (pre-flight confirmations from app.py)
    if cfg.get("title_override"):
        item_data["title"] = cfg["title_override"]

    raw_file = item_data["raw_file"]
    if not raw_file.is_absolute():
        raw_file = cfg["root"] / raw_file
    if not raw_file.exists():
        emit_error(f"Arquivo de transcrição não encontrado: {raw_file}")

    log_stderr(f"lendo transcrição: {raw_file}")
    content = raw_file.read_text(encoding="utf-8").strip()
    if not content:
        emit_error("Arquivo de transcrição está vazio.")

    # 2. Extract metadata via LLM (prompt varia por source_type)
    meta, meta_source = extract_metadata(
        content, item_data["title"], item_data["url"], cfg,
        source_type=item_data.get("source_type", "url"),
    )

    # Merge extra_tags from CLI into LLM tags (deduplicated)
    extra_tags = cfg.get("extra_tags", [])
    if extra_tags:
        existing = set(meta["tags"])
        meta["tags"] = meta["tags"] + [t for t in extra_tags if t not in existing]

    # 3. Generate doc_id (stable: based on batch+slug)
    doc_id = "doc_" + hashlib.sha256(f"{persona}_{batch_id}_{item_data['slug']}".encode()).hexdigest()[:24]

    # 4. Build markdown
    notes = cfg.get("notes", "")
    md_content = build_markdown(item_data, meta, content, doc_id, notes=notes)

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
    parser.add_argument("--title", default="", help="Sobrescreve o título extraído do batch (pre-flight override)")
    parser.add_argument("--notes", default="", help="Contexto extra do usuário, inserido como seção no markdown")
    parser.add_argument("--extra-tags", default="", help="Tags adicionais separadas por vírgula (complementam as da LLM)")
    parser.add_argument("--prompt-hint", default="", help="Dica de prompt sugerida pelo content_classifier")
    parser.add_argument("--raw-file", default="", help="Caminho direto do arquivo de transcrição (bypass da busca no batch)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    # Inject CLI overrides into cfg so format_document can use them
    cfg["title_override"] = args.title.strip()
    cfg["notes"] = args.notes.strip()
    cfg["extra_tags"] = [t.strip() for t in args.extra_tags.split(",") if t.strip()]
    cfg["prompt_hint"] = args.prompt_hint.strip()
    cfg["raw_file_override"] = args.raw_file.strip()
    result = format_document(args.batch_id, args.item_index, args.persona, cfg)
    emit(result)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

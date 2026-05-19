#!/usr/bin/env python3
"""
batch_manager.py — Gerenciador de Batch Manifests para Firekeeper.

Salva items no frontmatter YAML para simplicidade de parsing.
"""

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import yaml
from dotenv import load_dotenv
import os


# Carregar .env
load_dotenv(override=True)

DEFAULT_ITEM_TASKS = {
    "download": "pending",
    "transcribe": "pending",
    "format": "pending",
    "interpret": "pending",
    "chunk": "pending",
    "embed": "pending",
}


class AppConfig:
    """Configuração da aplicação."""
    def __init__(self):
        self.data_dir = Path(os.getenv("DATA_DIR", "data"))
        self.personas_dir = Path(os.getenv("PERSONAS_DIR", "personas"))
        self.chromadb_path = Path(os.getenv("CHROMADB_PATH", "data/index"))
        self.raw_data_dir = self.data_dir / "raw"
        self.markdown_dir = self.data_dir / "markdown"
        self.batches_dir = self.data_dir / "batches"
        self.logs_dir = self.data_dir / "logs"


def generate_batch_id() -> str:
    """Gera batch_id baseado em timestamp: YYYYMMDD_HHMMSS"""
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _save_batch_file(batch_file: Path, batch_data: Dict) -> None:
    """
    Salva batch em arquivo YAML+Markdown.
    Items vão no frontmatter como lista YAML.
    """
    frontmatter_dict = {
        "batch_id": batch_data.get("batch_id"),
        "persona": batch_data.get("persona"),
        "source_url": batch_data.get("source_url"),
        "created": batch_data.get("created"),
        "total_items": batch_data.get("total_items"),
        "status": batch_data.get("status"),
        "items": batch_data.get("items", []),
    }
    
    # Gerar YAML frontmatter (SafeDumper evita serializar objetos Python)
    frontmatter_yaml = yaml.dump(
        frontmatter_dict,
        Dumper=yaml.SafeDumper,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False
    )
    
    # Escrever arquivo
    full_content = f"---\n{frontmatter_yaml}---\n"
    batch_file.write_text(full_content, encoding="utf-8")


def _normalize_item_tasks(item: Dict[str, Any]) -> None:
    """Garante estrutura `tasks` em cada item para pipeline multi-tools."""
    tasks = item.get("tasks")
    if not isinstance(tasks, dict):
        tasks = {}

    normalized = dict(DEFAULT_ITEM_TASKS)
    for key, value in tasks.items():
        normalized[str(key)] = str(value)

    # Compatibilidade retroativa: item.status representa etapa de download.
    status = str(item.get("status", "pending"))
    if status in {"pending", "done", "error"}:
        normalized["download"] = status

    item["tasks"] = normalized


def _load_batch_file(batch_file: Path) -> Dict:
    """
    Carrega batch do arquivo YAML+Markdown.
    """
    if not batch_file.exists():
        raise Exception(f"Batch não encontrado: {batch_file}")
    
    content = batch_file.read_text(encoding="utf-8")
    
    # Parse manual: dividir em frontmatter e content
    if not content.startswith("---"):
        raise Exception("Arquivo de batch não tem frontmatter válido (não começa com ---)")
    
    # Encontrar os dois --- (início e fim do frontmatter)
    lines = content.split("\n")
    frontmatter_end = -1
    for i in range(1, len(lines)):
        if lines[i] == "---":
            frontmatter_end = i
            break
    
    if frontmatter_end == -1:
        raise Exception("Arquivo de batch não tem frontmatter válido (sem fechamento ---)")
    
    # Extrair e parse YAML
    frontmatter_text = "\n".join(lines[1:frontmatter_end])
    body_text = "\n".join(lines[frontmatter_end + 1:])
    meta = yaml.safe_load(frontmatter_text)
    
    if not meta:
        meta = {}

    # Compatibilidade retroativa:
    # batches antigos tinham `items` no body (fora do frontmatter).
    if not meta.get("items"):
        try:
            body_parsed = yaml.safe_load(body_text) or {}
            if isinstance(body_parsed, dict) and isinstance(body_parsed.get("items"), list):
                meta["items"] = body_parsed["items"]
        except Exception:
            # Fallback para formato legado com strings que quebram YAML
            meta["items"] = _parse_legacy_items_body(body_text)

    # Normalizar total_items caso esteja ausente/inconsistente.
    if meta.get("total_items") is None:
        meta["total_items"] = len(meta.get("items", []))

    for item in meta.get("items", []):
        if isinstance(item, dict):
            _normalize_item_tasks(item)
    
    return meta


def _parse_legacy_items_body(body_text: str) -> List[Dict]:
    """
    Parser tolerante para batches legados onde `items` está no body.
    Evita problemas com paths Windows em strings com barra invertida.
    """
    items: List[Dict] = []
    current: Optional[Dict] = None

    for raw_line in body_text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()

        if not stripped or stripped == "items:":
            continue

        if stripped.startswith("- "):
            if current is not None:
                items.append(current)
            current = {}
            kv = stripped[2:]
            if ":" in kv:
                key, value = kv.split(":", 1)
                current[key.strip()] = _coerce_legacy_value(value.strip())
            continue

        if current is None:
            continue

        if ":" in stripped:
            key, value = stripped.split(":", 1)
            current[key.strip()] = _coerce_legacy_value(value.strip())

    if current is not None:
        items.append(current)

    return items


def _coerce_legacy_value(value: str):
    if value.lower() == "null":
        return None
    if value.lower() == "true":
        return True
    if value.lower() == "false":
        return False

    # Remover aspas sem interpretar escapes
    if (value.startswith('"') and value.endswith('"')) or (value.startswith("'") and value.endswith("'")):
        return value[1:-1]

    # Inteiros simples
    if value.isdigit():
        try:
            return int(value)
        except Exception:
            return value

    return value


def create_batch(
    persona: str,
    source_url: str,
    items: List[Dict],
    cfg: Optional[AppConfig] = None,
    batch_id: Optional[str] = None
) -> str:
    """
    Cria novo batch manifest.
    
    Args:
        persona: nome da persona
        source_url: URL original
        items: lista de {'title', 'url', 'slug'}
        cfg: AppConfig
        batch_id: ID customizado do batch (opcional, gera um se omitido)
    
    Returns:
        batch_id
    """
    if cfg is None:
        cfg = AppConfig()
    
    if batch_id is None:
        batch_id = generate_batch_id()
    batch_dir = cfg.batches_dir / persona
    batch_dir.mkdir(parents=True, exist_ok=True)
    
    batch_file = batch_dir / f"batch_{batch_id}.md"
    
    # Preparar items
    items_with_metadata = []
    for idx, item in enumerate(items):
        items_with_metadata.append({
            "index": idx,
            "title": item.get("title", ""),
            "url": item.get("url", ""),
            "slug": item.get("slug", ""),
            "status": "pending",
            "downloaded_file": None,
            "error": None,
            "tasks": dict(DEFAULT_ITEM_TASKS),
        })
    
    # Montar batch data
    batch_data = {
        "batch_id": batch_id,
        "persona": persona,
        "source_url": source_url,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_items": len(items_with_metadata),
        "status": "processing",
        "items": items_with_metadata,
    }
    
    try:
        _save_batch_file(batch_file, batch_data)
    except Exception as e:
        raise Exception(f"Falha ao criar batch manifest: {str(e)}")
    
    return batch_id


def load_batch(batch_id: str, persona: str, cfg: Optional[AppConfig] = None) -> Dict:
    """
    Carrega batch manifest.
    
    Returns:
        {
            "batch_id": "...",
            "persona": "...",
            "source_url": "...",
            "created": "...",
            "total_items": N,
            "status": "processing",
            "items": [...]
        }
    """
    if cfg is None:
        cfg = AppConfig()
    
    batch_file = cfg.batches_dir / persona / f"batch_{batch_id}.md"
    
    try:
        meta = _load_batch_file(batch_file)
        return meta
    except Exception as e:
        raise Exception(f"Falha ao carregar batch {batch_id}: {str(e)}")


def update_item_status(
    batch_id: str,
    persona: str,
    item_index: int,
    new_status: str,
    downloaded_file: Optional[str] = None,
    error: Optional[str] = None,
    cfg: Optional[AppConfig] = None
) -> None:
    """
    Atualiza status de um item no batch.
    
    Args:
        batch_id: ID do batch
        persona: nome da persona
        item_index: índice do item (0-based)
        new_status: "pending", "done", "error"
        downloaded_file: caminho do arquivo (se done)
        error: mensagem de erro (se error)
        cfg: AppConfig
    """
    if cfg is None:
        cfg = AppConfig()
    
    # Carregar batch
    batch = load_batch(batch_id, persona, cfg)
    
    if item_index < 0 or item_index >= len(batch["items"]):
        raise Exception(f"Índice de item inválido: {item_index} (total: {len(batch['items'])})")
    
    # Atualizar item
    item = batch["items"][item_index]
    item["status"] = new_status
    _normalize_item_tasks(item)
    item["tasks"]["download"] = new_status
    if new_status == "done" and downloaded_file:
        item["downloaded_file"] = downloaded_file
    if new_status == "error" and error:
        item["error"] = error
    
    # Atualizar status do batch se todos for done
    all_done = all(it["status"] == "done" for it in batch["items"])
    if all_done:
        batch["status"] = "completed"
    
    # Salvar
    batch_file = cfg.batches_dir / persona / f"batch_{batch_id}.md"
    try:
        _save_batch_file(batch_file, batch)
    except Exception as e:
        raise Exception(f"Falha ao atualizar batch: {str(e)}")


def update_item_task_status(
    batch_id: str,
    persona: str,
    item_index: int,
    task_name: str,
    new_status: str,
    output_files: Optional[Dict[str, str]] = None,
    error: Optional[str] = None,
    cfg: Optional[AppConfig] = None,
) -> None:
    """Atualiza status de uma etapa (tool) específica em um item do batch."""
    if new_status not in {"pending", "done", "error", "processing", "skipped"}:
        raise Exception(f"Status de task inválido: {new_status}")

    if cfg is None:
        cfg = AppConfig()

    batch = load_batch(batch_id, persona, cfg)
    if item_index < 0 or item_index >= len(batch["items"]):
        raise Exception(f"Índice de item inválido: {item_index} (total: {len(batch['items'])})")

    item = batch["items"][item_index]
    _normalize_item_tasks(item)

    task_key = task_name.strip().lower()
    item["tasks"][task_key] = new_status

    outputs = item.get("tool_outputs")
    if not isinstance(outputs, dict):
        outputs = {}

    if output_files:
        outputs[task_key] = output_files
    if outputs:
        item["tool_outputs"] = outputs

    if error:
        errors = item.get("tool_errors")
        if not isinstance(errors, dict):
            errors = {}
        errors[task_key] = error
        item["tool_errors"] = errors

    batch_file = cfg.batches_dir / persona / f"batch_{batch_id}.md"
    try:
        _save_batch_file(batch_file, batch)
    except Exception as e:
        raise Exception(f"Falha ao atualizar task de item no batch: {str(e)}")


def _normalize_path_token(path_value: str) -> str:
    return path_value.replace("\\", "/").lower().strip()


def find_batch_item_for_audio(
    persona: str,
    audio_path: Path,
    cfg: Optional[AppConfig] = None,
) -> Optional[Dict[str, Any]]:
    """Localiza batch/item associado a um arquivo de áudio já baixado."""
    if cfg is None:
        cfg = AppConfig()

    target_abs = _normalize_path_token(str(audio_path.resolve()))
    target_name = _normalize_path_token(audio_path.name)
    batch_ids = list_batches(persona, cfg)

    for batch_id in batch_ids:
        batch = load_batch(batch_id, persona, cfg)
        for item in batch.get("items", []):
            if not isinstance(item, dict):
                continue
            downloaded_file = item.get("downloaded_file")
            if not downloaded_file:
                continue

            token = _normalize_path_token(str(downloaded_file))
            if token in target_abs or token.endswith(target_name):
                return {
                    "batch_id": batch_id,
                    "item_index": int(item.get("index", 0)),
                }

    return None


def get_pending_items(batch_id: str, persona: str, cfg: Optional[AppConfig] = None) -> List[Dict]:
    """Retorna items com status 'pending'."""
    if cfg is None:
        cfg = AppConfig()
    
    batch = load_batch(batch_id, persona, cfg)
    pending = [it for it in batch["items"] if it.get("status") == "pending"]
    return pending


def list_batches(persona: str, cfg: Optional[AppConfig] = None) -> List[str]:
    """Lista todos os batch_ids da persona."""
    if cfg is None:
        cfg = AppConfig()
    
    persona_batches_dir = cfg.batches_dir / persona
    
    if not persona_batches_dir.exists():
        return []
    
    batch_files = sorted(persona_batches_dir.glob("batch_*.md"), reverse=True)
    batch_ids = [f.stem.replace("batch_", "") for f in batch_files]
    
    return batch_ids


def get_batch_status(batch_id: str, persona: str, cfg: Optional[AppConfig] = None) -> Dict:
    """Retorna sumário de status do batch."""
    if cfg is None:
        cfg = AppConfig()
    
    batch = load_batch(batch_id, persona, cfg)
    
    done_count = sum(1 for it in batch["items"] if it["status"] == "done")
    pending_count = sum(1 for it in batch["items"] if it["status"] == "pending")
    error_count = sum(1 for it in batch["items"] if it["status"] == "error")
    
    return {
        "batch_id": batch_id,
        "total_items": batch["total_items"],
        "pending_count": pending_count,
        "done_count": done_count,
        "error_count": error_count,
        "status": batch["status"],
    }


def save_item_pipeline(
    batch_id: str,
    persona: str,
    item_index: int,
    pipeline: List[Dict[str, Any]],
    pipeline_source: str = "unknown",
    cfg: Optional[AppConfig] = None,
) -> None:
    """Salva o pipeline planejado (e sua fonte) em um item do batch.

    O pipeline é armazenado em item["pipeline"] como lista de steps.
    Isso permite rastrear qual pipeline foi executada (LLM vs fallback)
    e quais steps estão done/pending/error.

    Args:
        batch_id: ID do batch
        persona: nome da persona
        item_index: índice do item
        pipeline: lista de steps [{step, tool, cli_args, produces_task, status}]
        pipeline_source: "llm" | "fallback" | "manual"
        cfg: AppConfig
    """
    if cfg is None:
        cfg = AppConfig()

    batch = load_batch(batch_id, persona, cfg)
    if item_index < 0 or item_index >= len(batch["items"]):
        raise Exception(f"Índice de item inválido: {item_index}")

    item = batch["items"][item_index]
    item["pipeline"] = pipeline
    item["pipeline_source"] = pipeline_source

    # Sincroniza tasks dict com o pipeline (para backward compat com UI)
    _normalize_item_tasks(item)
    for step in pipeline:
        task = step.get("produces_task", "")
        step_status = step.get("status", "pending")
        if task and task in item["tasks"]:
            # Não faz downgrade: done não vira pending
            current = item["tasks"].get(task, "pending")
            if current != "done":
                item["tasks"][task] = step_status

    batch_file = cfg.batches_dir / persona / f"batch_{batch_id}.md"
    _save_batch_file(batch_file, batch)


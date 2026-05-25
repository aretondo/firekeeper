#!/usr/bin/env python3
"""Context bus persistente para execução de planos.

Salva e carrega o contexto acumulado entre execuções de um mesmo plano,
garantindo que batch_id, downloaded_file, raw_file, md_file etc.
sobrevivam a crashes e restarts.
"""

from __future__ import annotations

import json
import yaml
from datetime import datetime
from pathlib import Path
from typing import Any


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def context_file(plan_id: str, persona: str) -> Path:
    return _root() / "data" / "plans" / persona / f"{plan_id}_context.yaml"


def log_file(plan_id: str, persona: str) -> Path:
    return _root() / "data" / "plans" / persona / f"{plan_id}_log.jsonl"


def save_context(plan_id: str, persona: str, context: dict[str, Any]) -> None:
    """Salva contexto acumulado em disco (YAML)."""
    path = context_file(plan_id, persona)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Filtrar valores não-serializáveis (ex: classes, open files) para manter o dump YAML limpo e seguro
    safe = {
        k: v for k, v in context.items() 
        if isinstance(v, (str, int, float, bool, list, dict, type(None)))
    }
    path.write_text(yaml.dump(safe, allow_unicode=True, sort_keys=False), encoding="utf-8")


def load_context(plan_id: str, persona: str) -> dict[str, Any]:
    """Carrega contexto salvo ou retorna dict vazio."""
    path = context_file(plan_id, persona)
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def update_context(plan_id: str, persona: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Merge updates no contexto existente e salva."""
    ctx = load_context(plan_id, persona)
    ctx.update(updates)
    save_context(plan_id, persona, ctx)
    return ctx


def append_step_log(plan_id: str, persona: str, step: int, tool: str, status: str, context_snapshot: dict[str, Any]) -> None:
    """Gera um snapshot (log append-only em JSONL) após a conclusão de uma ferramenta."""
    path = log_file(plan_id, persona)
    path.parent.mkdir(parents=True, exist_ok=True)
    
    # Fazemos uma copia serializável, da mesma forma que salva o contexto
    safe_snapshot = {
        k: v for k, v in context_snapshot.items() 
        if isinstance(v, (str, int, float, bool, list, dict, type(None)))
    }
    
    log_entry = {
        "timestamp": datetime.now().isoformat(),
        "step": step,
        "tool": tool,
        "status": status,
        "context_snapshot": safe_snapshot
    }
    
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

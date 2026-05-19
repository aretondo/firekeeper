#!/usr/bin/env python3
"""Executor — executa um pipeline planejado pelo planner para um item do batch.

Recebe uma lista de steps [{step, tool, cli_args, produces_task}] e executa
cada ferramenta em ordem, substituindo template vars pelos outputs dos steps
anteriores. Atualiza o batch manifest após cada step.

O executor é o único ponto de entrada para execução de pipeline dinâmica.
A pipeline estática do app.py ainda pode ser usada como fallback.

CLI:
  python tools/executor.py --plan '<json>' --persona <name> [--dry-run]
  python tools/executor.py --batch-id <id> --item-index <n> --persona <name> [--dry-run]

Output contract:
  Success: {
    "status": "done",
    "batch_id": "<id>",
    "item_index": <n>,
    "steps_executed": <n>,
    "chunks_inserted": <n>,
    "pipeline_source": "llm|fallback",
    "steps": [{"step": 0, "tool": "...", "status": "done"|"error", "output": {...}}]
  }
  Error: {"error": "...", "step": "executor"}

Uso como módulo:
  from tools.executor import execute_plan, load_config
  cfg = load_config()
  result = execute_plan(plan, item_state, persona, cfg, progress_cb=lambda msg: ...)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

STEP_NAME = "executor"
LOCAL_TIMEOUT_MULTIPLIER = max(1, int(os.getenv("LOCAL_TIMEOUT_MULTIPLIER", "10")))

TOOLS_DIR = Path(__file__).resolve().parent

# Auto-remediação via coder está desabilitada: ferramentas geradas têm baixa
# robustez e requerem revisão manual antes de serem aprovadas para uso.
AUTO_REMEDIATE_ENABLED = False


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    _timeouts = {
        "transcriber": int(os.getenv("TRANSCRIBER_TIMEOUT", "600")),
        "formatter": int(os.getenv("FORMATTER_TIMEOUT", "120")),
        "interpreter": int(os.getenv("INTERPRETER_TIMEOUT", "600")),
        "ingestor": int(os.getenv("INGESTOR_TIMEOUT", "240")),
        "debate_builder": int(os.getenv("DEBATE_BUILDER_TIMEOUT", "900")),
        "downloader": int(os.getenv("DOWNLOADER_TIMEOUT", "900")),
        "site_analyzer": int(os.getenv("SITE_ANALYZER_TIMEOUT", "300")),
        "default": int(os.getenv("TOOL_DEFAULT_TIMEOUT", "300")),
    }
    _timeouts = {k: max(1, int(v) * LOCAL_TIMEOUT_MULTIPLIER) for k, v in _timeouts.items()}
    return {
        "root": root,
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        "tool_timeouts": {
            **_timeouts,
        },
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def _is_error(result: dict[str, Any]) -> bool:
    return "error" in result


def _subprocess_env() -> dict[str, str]:
    return {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def _has_placeholder(cli_args: dict[str, Any]) -> list[str]:
    """Retorna lista de chaves cujos valores ainda são placeholders (<...>)."""
    placeholders = []
    for k, v in cli_args.items():
        if not isinstance(v, str):
            continue
        if v.startswith("<") and v.endswith(">"):
            placeholders.append(f"{k}={v}")
            continue
        # Também bloqueia placeholders de template não resolvidos, ex: {doc_id}
        if re.fullmatch(r"\{[a-zA-Z_][a-zA-Z0-9_]*\}", v):
            placeholders.append(f"{k}={v}")
    return placeholders


# Args CLI válidos por tool — impede que reflect injete args inválidos
_TOOL_VALID_ARGS: dict[str, set[str]] = {
    "uploader":          {"file", "persona", "type", "pages_per_section", "chars_per_section"},
    "transcriber":       {"input", "persona", "model", "device", "no_vad", "force"},
    "formatter":         {"batch_id", "item_index", "persona", "title", "notes", "extra_tags", "raw_file"},
    "interpreter":       {"file", "batch_id", "item_index", "persona"},
    "ingestor":          {"file", "collection", "batch_id", "item_index"},
    "downloader":        {"url", "persona", "resume", "batch_id", "item_index"},
    "deduplicator":      {"url", "file", "persona"},
    "vision_extractor":  {"file", "persona"},
    "content_classifier": {"text", "file", "persona"},
    "semantic_validator": {"file", "collection", "doc_id", "batch_id", "item_index"},
    "source_classifier": {"files", "urls", "text"},
    "persona_memory_sync": {"persona", "file", "batch_id", "item_index", "backfill"},
    "memory_profile":    {"persona", "query"},
    "debate_builder":    {
        "mode", "plan_id", "topic", "question", "questions_json", "personas_json", "allow_web", "persona", "speaker", "angle",
        "other_persona", "previous_text", "output_key", "round_a_text", "round_b_text",
        "cross_a_text", "cross_b_text", "round_a_sources_count", "round_b_sources_count",
        "phase", "round_index", "topology", "reply_depth",
    },
}


def _sanitize_cli_args(tool_name: str, cli_args: dict[str, Any]) -> dict[str, Any]:
    """Remove args inválidos para a tool (evita erros 'unrecognized arguments')."""
    valid = _TOOL_VALID_ARGS.get(tool_name)
    if valid is None:
        return cli_args  # tool desconhecida — passa tudo
    return {k: v for k, v in cli_args.items() if k in valid}


def _normalize_tool_name(tool_name: str) -> str:
    """Normaliza nome de tool gerado pelo LLM (ex.: meta_planner.py -> meta_planner)."""
    t = (tool_name or "").strip()
    if t.endswith(".py"):
        t = t[:-3]
    return t


def _run_tool(tool_name: str, cli_args: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Executa uma ferramenta como subprocess e retorna o JSON de saída."""
    tool_name = _normalize_tool_name(tool_name)
    # Sanitiza args para evitar "unrecognized arguments" por inject do reflect
    cli_args = _sanitize_cli_args(tool_name, cli_args)

    # Resolve o arquivo da ferramenta
    tool_file = TOOLS_DIR / f"{tool_name}.py"
    if not tool_file.exists():
        # Tenta sandbox
        sandbox_file = TOOLS_DIR / "sandbox" / f"{tool_name}.py"
        if sandbox_file.exists():
            tool_file = sandbox_file
        else:
            return {"error": f"Ferramenta '{tool_name}' não encontrada", "step": STEP_NAME}

    # Verifica aprovação para sandbox tools
    if tool_file.parent.name == "sandbox":
        from tool_registry import _load_approvals
        approved = _load_approvals()
        if tool_name not in approved:
            return {
                "error": f"Sandbox tool '{tool_name}' não aprovada. Use approve_sandbox_tool('{tool_name}') para aprovar.",
                "step": STEP_NAME,
                "requires_approval": True,
                "tool_name": tool_name,
            }

    # Monta argumentos CLI
    cmd = [sys.executable, str(tool_file)]
    for key, value in cli_args.items():
        if value is None or value == "":
            continue
        cli_key = f"--{key.replace('_', '-')}"
        cmd.append(cli_key)
        cmd.append(str(value))

    timeout = cfg["tool_timeouts"].get(tool_name, cfg["tool_timeouts"]["default"])
    root = cfg["root"]

    log(f"Executando: {tool_name} {cli_args}")
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            cwd=str(root),
            env=_subprocess_env(),
        )
        if proc.stderr.strip():
            print(proc.stderr, file=sys.stderr, flush=True)
        stdout = proc.stdout.strip()
        if not stdout:
            return {"error": f"Sem saída. stderr: {proc.stderr.strip()[:300]}", "step": tool_name}
        start = stdout.find("{")
        if start < 0:
            return {"error": f"Nenhum JSON: {stdout[:200]}", "step": tool_name}
        return json.loads(stdout[start:])
    except subprocess.TimeoutExpired:
        return {"error": f"Timeout após {timeout}s", "step": tool_name}
    except Exception as exc:
        return {"error": str(exc), "step": tool_name}


def _substitute_template_vars(
    cli_args: dict[str, Any],
    context: dict[str, Any],
) -> dict[str, Any]:
    """Substitui {template_vars} nos cli_args com valores do contexto acumulado."""
    result = {}
    for key, val in cli_args.items():
        if isinstance(val, str) and "{" in val:
            try:
                val = val.format(**context)
            except KeyError:
                pass  # mantém o template se a chave não existir ainda
        result[key] = val
    return result


def _is_atelier_talk_goal_text(goal: str) -> bool:
    g = (goal or "").lower()
    has_talk = any(k in g for k in ["palestra", "aula", "plano de aula", "topicos", "tópicos", "3 tópicos", "3 topicos"])
    return has_talk


def _requires_final_reasoner_guard(plan: dict[str, Any]) -> bool:
    metadata = plan.get("metadata", {}) or {}
    room = str(metadata.get("room", ""))
    default_pipe = str(metadata.get("default_pipeline_name", ""))
    if room != "atelie":
        return False
    if default_pipe in {"atelier_talk_from_memory", "atelier_lesson_plan_from_memory"}:
        return True
    return _is_atelier_talk_goal_text(str(plan.get("goal", "")))


def _extract_lesson_days(goal: str, default: int = 7) -> int:
    m = re.search(r"\b(\d{1,2})\s*dias?\b", (goal or "").lower())
    if not m:
        return default
    return max(1, min(int(m.group(1)), 30))


def _extract_goal_subject(goal: str) -> str:
    g = (goal or "").strip()
    m = re.search(r"\bsobre\s+(.+)$", g, flags=re.IGNORECASE)
    if not m:
        return ""
    subject = m.group(1).strip().rstrip(".?!")
    return subject[:180]


def _build_next_pipeline_suggestions(plan: dict[str, Any], context: dict[str, Any]) -> list[dict[str, str]]:
    metadata = plan.get("metadata", {}) or {}
    room = str(metadata.get("room", ""))
    if room != "atelie":
        return []

    goal = str(plan.get("goal", "")).strip()
    subject = _extract_goal_subject(goal)
    days = _extract_lesson_days(goal, default=7)
    lesson_days = days if days != 7 else 7

    if subject:
        lesson_command = f"quero gerar um plano de aula de {lesson_days} dias sobre {subject}"
    else:
        lesson_command = f"quero gerar um plano de aula de {lesson_days} dias com base na memória"

    return [
        {
            "id": "lesson_plan",
            "label": f"Gerar plano de aula de {lesson_days} dias",
            "command": lesson_command,
            "type": "prompt",
        },
        {
            "id": "save_learning",
            "label": "Guardar como aprendizado",
            "command": "guardar como aprendizado",
            "type": "save_learning",
        },
    ]


def _has_final_reasoner_completed(all_steps: list[dict[str, Any]], steps_run: list[dict[str, Any]]) -> bool:
    non_context = [s for s in all_steps if _normalize_tool_name(str(s.get("tool", ""))) != "context_note"]
    if not non_context:
        return False

    last_tool = _normalize_tool_name(str(non_context[-1].get("tool", "")))
    if last_tool != "reasoner":
        return False

    reasoner_done_hist = any(
        _normalize_tool_name(str(s.get("tool", ""))) == "reasoner" and s.get("status") == "done"
        for s in all_steps
    )
    reasoner_done_run = any(
        _normalize_tool_name(str(s.get("tool", ""))) == "reasoner" and s.get("status") == "done"
        for s in steps_run
    )
    return reasoner_done_hist or reasoner_done_run


def _guard_reasoner_completion(
    plan_id: str,
    persona: str,
    plan: dict[str, Any],
    all_steps: list[dict[str, Any]],
    steps_run: list[dict[str, Any]],
    update_state_fn: Callable[..., dict[str, Any]],
) -> dict[str, Any] | None:
    if not _requires_final_reasoner_guard(plan):
        return None
    if _has_final_reasoner_completed(all_steps, steps_run):
        return None

    question = (
        "Plano de palestra no Atelier não pode concluir sem step final de reasoner. "
        "Revise a pipe para terminar em reasoner e retome o plano."
    )
    update_state_fn(plan_id, persona, "standby", pending_reason=question)
    return {
        "status": "standby",
        "plan_id": plan_id,
        "question": question,
    }


def _resolve_downloaded_file_from_batch(
    cfg: dict[str, Any],
    persona: str,
    batch_id: str,
    item_index: str | int | None = None,
) -> str:
    """Tenta descobrir downloaded_file no batch manifest.

    Prioriza o item_index quando fornecido (execução incremental por item).
    """
    if not cfg or not persona or not batch_id:
        return ""
    try:
        from batch_manager import AppConfig as _BatchCfg, load_batch as _load_batch

        batch = _load_batch(batch_id, persona, _BatchCfg())
        if item_index is not None and str(item_index).strip() != "":
            try:
                _idx = int(str(item_index).strip())
                if 0 <= _idx < len(batch.get("items", [])):
                    _item = batch["items"][_idx]
                    _downloaded = (_item.get("downloaded_file") or "").strip()
                    if _downloaded:
                        return _downloaded
            except Exception:
                pass

        for item in batch.get("items", []):
            downloaded = (item.get("downloaded_file") or "").strip()
            if downloaded:
                return downloaded
    except Exception as exc:
        log(f"não foi possível resolver downloaded_file via batch_manager: {exc}")
    return ""


def _resolve_downloaded_file_from_result(result: dict[str, Any], cfg: dict[str, Any], persona: str) -> str:
    """Resolve downloaded_file priorizando resultado da tool e depois o batch salvo."""
    direct = (result.get("downloaded_file") or "").strip()
    if direct:
        return direct

    file_top = (result.get("file") or "").strip()
    if file_top:
        return file_top

    for item in (result.get("processed_items") or []):
        file_item = (item.get("file") or "").strip()
        if file_item and item.get("status") == "done":
            return file_item

    batch_id = (result.get("batch_id") or "").strip()
    if batch_id:
        return _resolve_downloaded_file_from_batch(cfg, persona, batch_id)
    return ""


def _resolve_downloaded_file_by_url(cfg: dict[str, Any], persona: str, source_url: str) -> str:
    """Procura arquivo baixado para a URL em qualquer batch da persona."""
    if not cfg or not persona or not source_url:
        return ""
    try:
        from batch_manager import AppConfig as _BatchCfg, list_batches as _list_batches, load_batch as _load_batch

        for _bid in _list_batches(persona, _BatchCfg()):
            batch = _load_batch(_bid, persona, _BatchCfg())
            for item in batch.get("items", []):
                if str(item.get("url", "")).strip() != str(source_url).strip():
                    continue
                downloaded = str(item.get("downloaded_file", "") or "").strip()
                if downloaded:
                    return downloaded
    except Exception:
        return ""
    return ""


def _resolve_batch_item(cfg: dict[str, Any], persona: str, batch_id: str, item_index: str | int | None) -> dict[str, Any] | None:
    if not cfg or not persona or not batch_id or item_index is None or str(item_index).strip() == "":
        return None
    try:
        from batch_manager import AppConfig as _BatchCfg, load_batch as _load_batch

        batch = _load_batch(batch_id, persona, _BatchCfg())
        idx = int(str(item_index).strip())
        items = batch.get("items", [])
        if 0 <= idx < len(items):
            return items[idx]
    except Exception:
        return None
    return None


def _resolve_raw_file_from_batch(cfg: dict[str, Any], persona: str, batch_id: str, item_index: str | int | None) -> str:
    item = _resolve_batch_item(cfg, persona, batch_id, item_index)
    if not item:
        return ""
    outputs = item.get("tool_outputs", {}) if isinstance(item.get("tool_outputs"), dict) else {}
    transcribe = outputs.get("transcribe", {}) if isinstance(outputs.get("transcribe"), dict) else {}
    raw_file = str(transcribe.get("raw_file") or transcribe.get("file") or "").strip()
    return raw_file


def _resolve_md_file_from_batch(cfg: dict[str, Any], persona: str, batch_id: str, item_index: str | int | None) -> str:
    item = _resolve_batch_item(cfg, persona, batch_id, item_index)
    if not item:
        return ""
    outputs = item.get("tool_outputs", {}) if isinstance(item.get("tool_outputs"), dict) else {}
    interpret = outputs.get("interpret", {}) if isinstance(outputs.get("interpret"), dict) else {}
    fmt = outputs.get("format", {}) if isinstance(outputs.get("format"), dict) else {}
    md_file = str(interpret.get("file") or fmt.get("file") or "").strip()
    return md_file


def _resolve_doc_id_from_markdown(cfg: dict[str, Any], md_file: str) -> str:
    if not cfg or not md_file:
        return ""
    try:
        p = Path(md_file)
        if not p.is_absolute():
            p = cfg["root"] / p
        if not p.exists():
            return ""
        text = p.read_text(encoding="utf-8")
        # Procura id no frontmatter YAML
        m = re.search(r"^---\s*\n(.*?)\n---", text, flags=re.DOTALL | re.MULTILINE)
        if not m:
            return ""
        front = m.group(1)
        mid = re.search(r"^id:\s*['\"]?([^'\"\n]+)['\"]?\s*$", front, flags=re.MULTILINE)
        if not mid:
            return ""
        return mid.group(1).strip()
    except Exception:
        return ""


def _hydrate_context_for_step(
    context: dict[str, Any],
    tool_name: str,
    cli_args: dict[str, Any],
    persona: str,
    cfg: dict[str, Any],
    all_steps: list[dict[str, Any]] | None = None,
) -> None:
    """Rehidrata contexto entre chamadas incrementais (--limit 1).

    Sem isso, placeholders como {downloaded_file} ficam sem valor na próxima execução.
    """
    batch_id = str(cli_args.get("batch_id") or context.get("batch_id") or "").strip()
    item_index = cli_args.get("item_index", context.get("item_index", ""))

    if batch_id:
        context["batch_id"] = batch_id
    if item_index is not None and str(item_index).strip() != "":
        context["item_index"] = str(item_index)

    if batch_id and not context.get("downloaded_file"):
        _downloaded = _resolve_downloaded_file_from_batch(cfg, persona, batch_id, item_index)
        if _downloaded:
            context["downloaded_file"] = _downloaded

    if batch_id and not context.get("downloaded_file"):
        _item = _resolve_batch_item(cfg, persona, batch_id, item_index)
        _item_url = str((_item or {}).get("url", "")).strip()
        if _item_url:
            _downloaded = _resolve_downloaded_file_by_url(cfg, persona, _item_url)
            if _downloaded:
                context["downloaded_file"] = _downloaded

    if batch_id and tool_name in {"content_classifier", "formatter", "interpreter"} and not context.get("raw_file"):
        _raw = _resolve_raw_file_from_batch(cfg, persona, batch_id, item_index)
        if _raw:
            context["raw_file"] = _raw

    if batch_id and tool_name in {"interpreter", "persona_memory_sync", "ingestor", "semantic_validator"} and not context.get("md_file"):
        _md = _resolve_md_file_from_batch(cfg, persona, batch_id, item_index)
        if _md:
            context["md_file"] = _md

    if tool_name == "semantic_validator" and not context.get("doc_id"):
        _md_file = str(context.get("md_file") or cli_args.get("file") or "").strip()
        _doc_id = _resolve_doc_id_from_markdown(cfg, _md_file)
        if _doc_id:
            context["doc_id"] = _doc_id


def _extract_step_telemetry(tool_name: str, result: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any]:
    """Extrai metadados técnicos de execução para exibir no app."""
    tools_used: list[str] = []
    if tool_name:
        tools_used.append(tool_name)

    nested = result.get("tools_used") or []
    for t in nested:
        if isinstance(t, str) and t and t not in tools_used:
            tools_used.append(t)

    # Fallback útil para tools que hoje não retornam telemetria explícita.
    if tool_name == "reasoner":
        for t in ["searcher", "ollama_chat"]:
            if t not in tools_used:
                tools_used.append(t)

    model = (result.get("model") or "").strip()
    if not model and tool_name in {"reasoner", "debate_builder"}:
        model = str(cfg.get("ollama_model", "")).strip()

    engine = (result.get("engine") or "").strip()
    if not engine and tool_name in {"reasoner", "debate_builder"}:
        engine = "ollama"

    return {
        "tools_used": tools_used,
        "model": model,
        "engine": engine,
    }


# ---------------------------------------------------------------------------
# Core execution
# ---------------------------------------------------------------------------

def execute_plan(
    plan: dict[str, Any],
    item_state: dict[str, Any],
    persona: str,
    cfg: dict[str, Any],
    progress_cb: Callable[[str], None] | None = None,
    dry_run: bool = False,
    limit: int = 0,
) -> dict[str, Any]:
    """Executa os steps do plano em ordem.

    Args:
        plan: output do planner.plan() — contém "pipeline" list
        item_state: estado atual do item (batch_id, item_index, source_type, etc.)
        persona: nome da persona
        cfg: configuração carregada via load_config()
        progress_cb: callback(msg) chamado antes de cada step (para UI)
        dry_run: se True, simula sem executar
        limit: limite de steps a executar (0=sem limite)

    Returns:
        dict com status, steps executados e métricas
    """
    pipeline = plan.get("pipeline", [])
    batch_id = item_state.get("batch_id", "")
    item_index = item_state.get("item_index", 0)

    if not pipeline:
        return {
            "status": "skipped",
            "batch_id": batch_id,
            "item_index": item_index,
            "steps_executed": 0,
            "reason": "pipeline vazia",
        }

    # Contexto acumulado — começa com o item_state, vai sendo enriquecido
    context: dict[str, Any] = {
        "batch_id": batch_id,
        "item_index": item_index,
        "persona": persona,
        "downloaded_file": item_state.get("downloaded_file", ""),
        "source_type": item_state.get("source_type", ""),
        "md_file": item_state.get("md_file", ""),
        "memory_profile_text": "",
        "memory_categories": [],
        "reasoner_answer": "",
    }

    steps_results: list[dict[str, Any]] = []
    chunks_inserted = 0
    has_error = False
    
    # Executa até o limite se definido
    pipeline_to_run = pipeline if limit <= 0 else pipeline[:limit]

    for step_def in pipeline_to_run:
        tool_name = step_def.get("tool", "")
        produces_task = step_def.get("produces_task", "")
        raw_args = step_def.get("cli_args", {})
        step_num = step_def.get("step", len(steps_results))

        # Substitui template vars
        resolved_args = _substitute_template_vars(raw_args, context)

        progress_msg = f"[step {step_num}] {tool_name}"
        log(progress_msg)
        if progress_cb:
            progress_cb(progress_msg)

        if dry_run:
            result = {"status": "dry_run", "tool": tool_name, "would_run": resolved_args}
        else:
            result = _run_tool(tool_name, resolved_args, cfg)

        step_status = "error" if _is_error(result) else "done"
        steps_results.append({
            "step": step_num,
            "tool": tool_name,
            "produces_task": produces_task,
            "status": step_status,
            "output": result,
        })

        if _is_error(result):
            log(f"Step '{tool_name}' falhou: {result['error']}")
            # Erros em transcriber/interpreter não param a pipeline
            critical_tools = {"formatter", "ingestor"}
            if tool_name in critical_tools:
                has_error = True
                break
            log(f"Erro não crítico em '{tool_name}', continuando...")
        else:
            # Enriquece o contexto com outputs do step
            if tool_name == "formatter":
                context["md_file"] = result.get("file", context["md_file"])
            elif tool_name == "transcriber":
                context["raw_file"] = result.get("raw_file", "")
            elif tool_name == "ingestor":
                chunks_inserted += result.get("chunks_inserted", 0)
            log(f"Step '{tool_name}' concluído: {step_status}")
            
    # Verifica se ainda faltam passos
    remaining_steps = len(pipeline) - len(steps_results)
    final_status = "error" if has_error else ("running" if remaining_steps > 0 else "done")

    return {
        "status": final_status,
        "batch_id": batch_id,
        "item_index": item_index,
        "steps_executed": len(steps_results),
        "chunks_inserted": chunks_inserted,
        "pipeline_source": plan.get("source", "unknown"),
        "planning_reasoning": plan.get("reasoning", ""),
        "steps": steps_results,
    }


# ---------------------------------------------------------------------------
# Meta-plan execution (Plan-and-Solve+ + ReAct reflect loop)
# ---------------------------------------------------------------------------

def _enrich_meta_context(context: dict[str, Any], tool_name: str, result: dict[str, Any], cfg: dict[str, Any] | None = None) -> None:
    """Atualiza o contexto acumulado com outputs relevantes de cada tool."""
    if _is_error(result):
        return
    if tool_name in {"downloader", "uploader"}:
        if result.get("batch_id"):
            context["batch_id"] = result["batch_id"]
        if cfg:
            _persona = context.get("persona", "")
            _downloaded = _resolve_downloaded_file_from_result(result, cfg, _persona)
            if _downloaded:
                context["downloaded_file"] = _downloaded
                log(f"{tool_name} → downloaded_file={_downloaded[:120]}")
    elif tool_name == "transcriber":
        if result.get("batch_id"):
            context["batch_id"] = result["batch_id"]
        if result.get("raw_file"):
            context["raw_file"] = result["raw_file"]
    elif tool_name == "formatter":
        if result.get("file"):
            context["md_file"] = result["file"]
    elif tool_name == "interpreter":
        if result.get("markdown_file"):
            context["md_file"] = result["markdown_file"]
    elif tool_name == "ingestor":
        context["chunks_inserted"] = context.get("chunks_inserted", 0) + result.get("chunks_inserted", 0)
        _doc_id = str(result.get("doc_id", "")).strip()
        if _doc_id:
            context["doc_id"] = _doc_id
    elif tool_name == "source_classifier":
        sources = result.get("sources", [])
        if sources:
            context["classified_sources"] = sources
            # First non-context_note source → set as active source
            primary = next((s for s in sources if s.get("type") != "context_note"), None)
            if primary and primary.get("source"):
                context.setdefault("source", primary["source"])
    elif tool_name == "persona_memory_sync":
        context["memory_entries_added"] = context.get("memory_entries_added", 0) + int(result.get("memory_entries_added", 0) or 0)
        if result.get("persona_file"):
            context["persona_file"] = result.get("persona_file", "")
    elif tool_name == "memory_profile":
        if result.get("profile_text"):
            context["memory_profile_text"] = result.get("profile_text", "")
            context["memory_profile_prompt"] = result.get("profile_text", "")
        if result.get("categories"):
            context["memory_categories"] = result.get("categories", [])
    elif tool_name == "coder":
        if result.get("file"):
            context["generated_tool_file"] = result["file"]
            context["generated_tool_name"] = result.get("name", "")
    elif tool_name == "reasoner":
        # Extract answer and sources from reasoner (for Ateliê/memory queries)
        if result.get("answer"):
            context["reasoner_answer"] = result.get("answer", "")
        if result.get("sources"):
            context["reasoner_sources"] = result.get("sources", [])
    elif tool_name == "debate_builder":
        output_key = result.get("output_key", "")
        if output_key and result.get("text"):
            context[output_key] = result.get("text", "")
            context[f"{output_key}_sources_count"] = result.get("sources_count", 0)
            context[f"{output_key}_preview"] = result.get("text", "")[:400]
        if result.get("debate_file"):
            context["debate_file"] = result.get("debate_file", "")
        if result.get("summary"):
            context["debate_summary"] = result.get("summary", "")
    elif tool_name == "deduplicator":
        context["duplicate"] = result.get("duplicate", False)
        context["existing_doc_id"] = result.get("doc_id", "")
    elif tool_name == "vision_extractor":
        context["raw_text"] = result.get("description", "")
        context["raw_file"] = result.get("description", "") # formatador espera raw_file ou text
    elif tool_name == "content_classifier":
        context["content_type"] = result.get("content_type", "")
        context["use_interpreter"] = result.get("use_interpreter", True)
        context["suggested_formatter_prompt"] = result.get("suggested_formatter_prompt", "")
    elif tool_name == "semantic_validator":
        context["validation_passed"] = result.get("passed", False)
        context["validation_score"] = result.get("quality_score", 0)
        context["validation_feedback"] = result.get("feedback", "")


def execute_meta_plan(
    plan_id: str,
    persona: str,
    cfg: dict[str, Any],
    progress_cb: Callable[[str], None] | None = None,
    dry_run: bool = False,
    limit: int = 0,
) -> dict[str, Any]:
    """Executa um plano do meta_planner step-by-step com reflect loop ReAct.

    Fluxo por step:
      1. _run_tool(tool, cli_args) — executa a ferramenta
      2. _enrich_meta_context() — atualiza o contexto acumulado
      3. meta_planner.reflect() — decide: continue|inject|ask|done
         - continue: próximo step normalmente
         - inject: insere novos steps na fila
         - ask: muda estado para standby, retorna pergunta ao usuário
         - done: encerra antecipadamente

    Returns:
      {"status": "done"|"standby"|"error", "plan_id": ..., "steps_completed": ...,
       "chunks_inserted": ..., "question": ... (apenas se standby)}
    """
    root = cfg["root"]
    sys.path.insert(0, str(root / "tools"))

    # Lazy imports para evitar problemas de import circular
    from plan_store import load_plan, update_plan_state
    from meta_planner import reflect, load_config as mp_load_config

    mp_cfg = mp_load_config()

    try:
        plan = load_plan(plan_id, persona)
    except FileNotFoundError as exc:
        return {"error": str(exc), "step": STEP_NAME}

    goal = plan.get("goal", "")
    all_steps = plan.get("steps", [])
    next_pipeline_suggestions = _build_next_pipeline_suggestions(plan, context={})

    # Filtra steps ainda pendentes
    remaining = [s for s in all_steps if s.get("status") not in {"done", "skipped"}]
    if not remaining:
        guarded = _guard_reasoner_completion(plan_id, persona, plan, all_steps, steps_run=[], update_state_fn=update_plan_state)
        if guarded is not None:
            return {
                **guarded,
                "steps_completed": 0,
                "chunks_inserted": 0,
                "answer": "",
                "sources": [],
            }
        update_plan_state(plan_id, persona, "done")
        return {
            "status": "done",
            "plan_id": plan_id,
            "steps_completed": 0,
            "chunks_inserted": 0,
            "answer": "",
            "sources": [],
            "next_pipeline_suggestions": next_pipeline_suggestions,
        }

    # Marca plano como running
    update_plan_state(plan_id, persona, "running")

    # Contexto acumulado: começa com informações do plano
    context: dict[str, Any] = {"persona": persona, "plan_id": plan_id, "goal": goal}
    for src in plan.get("sources_received", []):
        if src.get("source"):
            context.setdefault("source", src["source"])
        if src.get("type") == "audio_file" and src.get("source"):
            context.setdefault("downloaded_file", src["source"])

    steps_completed = 0
    chunks_total = 0
    i = 0
    consecutive_errors = 0
    MAX_CONSECUTIVE_ERRORS = 3
    AUTO_REMEDIATE_MAX_TOTAL = 2
    AUTO_REMEDIATE_MAX_PER_STEP = 1
    auto_remediation_total = 0
    auto_remediation_per_step: dict[int, int] = {}
    auto_remediation_audit: list[dict[str, Any]] = []
    steps_run: list[dict[str, Any]] = []  # histórico para retorno ao app

    # Tools válidas — impede inject de tools imaginárias pelo reflect
    _VALID_TOOLS = {
        "uploader", "transcriber", "formatter", "interpreter", "ingestor",
        "persona_memory_sync", "memory_profile",
        "sandbox_manager", "downloader", "source_classifier", "coder", "plan_store",
        "reasoner", "searcher", "web_searcher", "qa", "site_analyzer", "debate_builder",
        "deduplicator", "content_classifier", "semantic_validator", "vision_extractor",
    }

    # Tools que aceitam --persona como argumento CLI
    _PERSONA_TOOLS = {"uploader", "transcriber", "formatter", "interpreter",
                      "source_classifier", "coder", "plan_store", "persona_memory_sync", "memory_profile",
                      "deduplicator", "content_classifier", "vision_extractor", "downloader", "site_analyzer"}
    _INTERNAL_ONLY_TOOLS = {"meta_planner", "planner", "intent_parser", "tool_registry"}

    executed_count = 0
    while i < len(remaining):
        # Verifica limite de passos
        if limit > 0 and executed_count >= limit:
            update_plan_state(plan_id, persona, "running")
            return {
                "status": "running",
                "plan_id": plan_id,
                "steps_completed": steps_completed,
                "chunks_inserted": chunks_total,
                "steps_run": steps_run,
            }

        step_def = remaining[i]
        tool_name = _normalize_tool_name(step_def.get("tool", ""))
        step_idx = step_def.get("step", i)
        raw_args = dict(step_def.get("cli_args", {}))

        # Injeta persona apenas nas tools que aceitam o argumento
        if tool_name in _PERSONA_TOOLS:
            raw_args.setdefault("persona", persona)

        cli_args = _substitute_template_vars(raw_args, context)
        _hydrate_context_for_step(context, tool_name, cli_args, persona, cfg, all_steps)

        # Injeção automática de batch_id do plano para o downloader (sincronização de IDs)
        if tool_name == "downloader" and not cli_args.get("batch_id") and not cli_args.get("resume"):
            if plan_id:
                cli_args["batch_id"] = plan_id
                log(f"  sincronizando batch_id com plan_id: {plan_id}")

        cli_args = _substitute_template_vars(raw_args, context)

        # Detecta placeholders não resolvidos (ex: file="<caminho_do_arquivo.mp3>")
        bad = _has_placeholder(cli_args)
        if bad:
            question = (
                f"Preciso dos valores reais para continuar o step '{tool_name}'. "
                f"Ainda são placeholders: {', '.join(bad)}. "
                f"Por favor, informe os arquivos/caminhos necessários."
            )
            log(f"Placeholder detectado em '{tool_name}': {bad} → pedindo ao usuário")
            update_plan_state(plan_id, persona, "standby", pending_reason=question)
            return {
                "status": "standby",
                "plan_id": plan_id,
                "question": question,
                "steps_completed": steps_completed,
                "chunks_inserted": chunks_total,
            }

        label = step_def.get("title") or tool_name
        progress_msg = f"[step {step_idx}] {label[:60]}"
        step_started_at = time.time()
        _dt_started = datetime.now().isoformat()
        log(f"{'='*60}")
        log(f"STEP {step_idx}: {label}")
        log(f"  tool     : {tool_name}")
        log(f"  cli_args : {json.dumps(cli_args, ensure_ascii=False)}")
        if progress_cb:
            progress_cb(progress_msg)

        # Ferramentas internas de planejamento não devem ser executadas como step
        if tool_name in _INTERNAL_ONLY_TOOLS:
            log(f"  tool interna detectada no plano ({tool_name}) — marcando como skipped")
            _elapsed = round(time.time() - step_started_at, 2)
            _dt_ended = datetime.now().isoformat()
            update_plan_state(plan_id, persona, "running",
                              step_index=step_idx, step_status="skipped",
                              step_fields={"elapsed_seconds": _elapsed, "started_at": _dt_started, "ended_at": _dt_ended})
            steps_run.append({"step": step_idx, "tool": tool_name, "title": label, "status": "skipped"})
            i += 1
            continue

        # context_note é um step interno (não há tool .py) — apenas registra no contexto e avança
        if tool_name == "context_note":
            text = cli_args.get("text", "")
            if text:
                context.setdefault("notes", [])
                context["notes"].append(text)
            log(f"  context_note: {text[:80]}")
            _elapsed = round(time.time() - step_started_at, 2)
            _dt_ended = datetime.now().isoformat()
            update_plan_state(plan_id, persona, "running",
                              step_index=step_idx, step_status="done",
                              step_fields={"elapsed_seconds": _elapsed, "started_at": _dt_started, "ended_at": _dt_ended})
            steps_run.append({"step": step_idx, "tool": tool_name, "title": label, "status": "done"})
            steps_completed += 1
            executed_count += 1
            i += 1
            continue

        # Lógica de pular interpreter se o content_classifier decidiu que não é necessário
        if tool_name == "interpreter" and context.get("use_interpreter") is False:
            log(f"  interpreter pulado: content_classifier recomendou não usar (tipo={context.get('content_type')})")
            _elapsed = round(time.time() - step_started_at, 2)
            _dt_ended = datetime.now().isoformat()
            update_plan_state(plan_id, persona, "running",
                              step_index=step_idx, step_status="skipped",
                              step_fields={"elapsed_seconds": _elapsed, "started_at": _dt_started, "ended_at": _dt_ended})
            steps_run.append({"step": step_idx, "tool": tool_name, "title": label, "status": "skipped"})
            i += 1
            continue

        if dry_run:
            result: dict[str, Any] = {"status": "dry_run", "tool": tool_name}
        else:
            result = _run_tool(tool_name, cli_args, cfg)

        step_status = "error" if _is_error(result) else "done"

        # Detecta erros críticos que não devem ir ao reflect (tool não existe / CLI errado)
        if _is_error(result):
            err_msg = result.get("error", "")
            is_tool_missing = "não encontrada" in err_msg or "not found" in err_msg.lower()
            is_cli_error = "required:" in err_msg or "usage:" in err_msg.lower()
            consecutive_errors += 1

            # Política de auto-remediação: tenta gerar correção no sandbox via coder
            # e reexecutar o step com orçamento de tentativas controlado.
            step_attempts = auto_remediation_per_step.get(step_idx, 0)
            can_auto_remediate = (
                AUTO_REMEDIATE_ENABLED
                and not dry_run
                and tool_name not in {"coder", "sandbox_manager", "plan_store", "meta_planner", "intent_parser"}
                and auto_remediation_total < AUTO_REMEDIATE_MAX_TOTAL
                and step_attempts < AUTO_REMEDIATE_MAX_PER_STEP
                and not result.get("requires_approval", False)
            )

            if can_auto_remediate:
                auto_remediation_total += 1
                auto_remediation_per_step[step_idx] = step_attempts + 1
                _tool_slug = "".join(ch if ch.isalnum() else "_" for ch in tool_name.lower())
                _fix_name = f"fix_{_tool_slug}_{step_idx}"
                _coder_args = {
                    "name": _fix_name,
                    "description": f"Auto-remediação para falha no step {tool_name}",
                    "inputs": "tool_name:nome da tool, error:mensagem de erro, cli_args:argumentos atuais",
                    "outputs": "status:resultado da proposta de correção, suggestion:ação recomendada",
                    "logic": (
                        f"Analisar erro da tool '{tool_name}' e sugerir correção segura sem side effects. "
                        f"Erro: {err_msg[:180]}. "
                        "Retornar diagnóstico e próximos passos curtos."
                    ),
                }
                _audit_entry: dict[str, Any] = {
                    "step": step_idx,
                    "tool": tool_name,
                    "error": err_msg[:240],
                    "attempt": auto_remediation_per_step[step_idx],
                    "coder_tool": _fix_name,
                }

                coder_result = _run_tool("coder", _coder_args, cfg)
                if _is_error(coder_result):
                    _audit_entry["coder_status"] = "error"
                    _audit_entry["coder_error"] = coder_result.get("error", "")[:240]
                    auto_remediation_audit.append(_audit_entry)
                    update_plan_state(
                        plan_id,
                        persona,
                        "running",
                        execution_entry={
                            "event": "auto_remediation",
                            "status": "error",
                            "output": str(_audit_entry)[:300],
                        },
                    )
                else:
                    _audit_entry["coder_status"] = "done"
                    _audit_entry["sandbox_file"] = coder_result.get("file", "")
                    _audit_entry["approved"] = bool(coder_result.get("approved", False))
                    # Retry do step original após geração da correção
                    retry_result = _run_tool(tool_name, cli_args, cfg)
                    if _is_error(retry_result):
                        _audit_entry["retry_status"] = "error"
                        _audit_entry["retry_error"] = retry_result.get("error", "")[:240]
                        auto_remediation_audit.append(_audit_entry)
                        update_plan_state(
                            plan_id,
                            persona,
                            "running",
                            execution_entry={
                                "event": "auto_remediation",
                                "status": "error",
                                "output": str(_audit_entry)[:300],
                            },
                        )
                    else:
                        _audit_entry["retry_status"] = "done"
                        auto_remediation_audit.append(_audit_entry)
                        update_plan_state(
                            plan_id,
                            persona,
                            "running",
                            execution_entry={
                                "event": "auto_remediation",
                                "status": "done",
                                "output": str(_audit_entry)[:300],
                            },
                        )
                        result = retry_result
                        err_msg = ""
                        is_tool_missing = False
                        is_cli_error = False
                        consecutive_errors = 0
                        step_status = "done"

            if is_tool_missing or is_cli_error or consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                reason = (
                    f"Erro no step '{tool_name}': {err_msg[:200]}. "
                    + ("Tool não encontrada no sistema. " if is_tool_missing else "")
                    + ("Argumentos CLI incorretos — verifique os inputs esperados pela tool. " if is_cli_error else "")
                    + ("Muitos erros consecutivos — o plano precisa ser revisado. " if consecutive_errors >= MAX_CONSECUTIVE_ERRORS else "")
                ).strip()
                log(f"Erro crítico em '{tool_name}' (missing={is_tool_missing}, cli={is_cli_error}, n={consecutive_errors}) → standby")
                update_plan_state(plan_id, persona, "standby", pending_reason=reason,
                                  step_index=step_idx, step_status="error",
                                  execution_entry={"event": f"step_{tool_name}", "status": "error", "output": err_msg[:300]})
                return {
                    "status": "standby",
                    "plan_id": plan_id,
                    "question": reason,
                    "steps_completed": steps_completed,
                    "chunks_inserted": chunks_total,
                    "steps_run": steps_run,
                    "debate_file": context.get("debate_file", ""),
                    "summary": context.get("debate_summary", ""),
                    "memory_profile_text": context.get("memory_profile_text", ""),
                    "memory_categories": context.get("memory_categories", []),
                    "auto_remediation_audit": auto_remediation_audit,
                }
        else:
            consecutive_errors = 0

        _preview = (
            result.get("text")
            or result.get("summary")
            or result.get("answer")
            or result.get("profile_text")
            or result.get("reasoning")
            or ""
        )[:900]
        _telemetry = _extract_step_telemetry(tool_name, result, cfg)
        _elapsed = round(time.time() - step_started_at, 2)
        _dt_ended = datetime.now().isoformat()
        _code_preview = ""
        if tool_name == "coder" and result.get("file"):
            try:
                _code_preview = Path(result["file"]).read_text(encoding="utf-8")[:1200]
            except Exception:
                pass
        log(f"  result   : status={step_status} {'error='+result.get('error','')[:120] if step_status=='error' else 'ok'}")
        _preview_line = (_preview or "").replace("\n", " ").strip()
        if _preview_line:
            log(f"  preview  : {_preview_line[:260]}")
        steps_run.append({
            "step": step_idx,
            "tool": tool_name,
            "title": label,
            "status": step_status,
            "elapsed_seconds": _elapsed,
            "started_at": _dt_started,
            "ended_at": _dt_ended,
            "preview": _preview,
            "code_preview": _code_preview,
            "tools_used": _telemetry["tools_used"],
            "model": _telemetry["model"],
            "engine": _telemetry["engine"],
        })

        _step_fields = {"elapsed_seconds": _elapsed, "started_at": _dt_started, "ended_at": _dt_ended}
        if tool_name == "downloader":
            _dl_file = _resolve_downloaded_file_from_result(result, cfg, persona)
            if _dl_file:
                _step_fields["downloaded_file"] = _dl_file

        update_plan_state(
            plan_id, persona, "running",
            step_index=step_idx, step_status=step_status,
            step_fields=_step_fields,
            execution_entry={
                "event": f"step_{tool_name}",
                "status": step_status,
                "output": str(result)[:2000],
            },
        )
        if 0 <= step_idx < len(all_steps):
            all_steps[step_idx]["status"] = step_status
            all_steps[step_idx]["elapsed_seconds"] = _elapsed
            all_steps[step_idx]["started_at"] = _dt_started
            all_steps[step_idx]["ended_at"] = _dt_ended
            if tool_name == "downloader":
                _dl_file = _resolve_downloaded_file_from_result(result, cfg, persona)
                if _dl_file:
                    all_steps[step_idx]["downloaded_file"] = _dl_file

        _enrich_meta_context(context, tool_name, result, cfg)

        # Expõe artefatos por chave `produces` para templates de steps seguintes.
        # Ex.: step `produces=selected_categories` permite usar {selected_categories} depois.
        _produces_key = str(step_def.get("produces", "")).strip()
        if _produces_key:
            _produced_value: Any = ""
            if tool_name == "reasoner":
                _produced_value = result.get("answer", "")
            elif tool_name == "memory_profile":
                _produced_value = result.get("profile_text", "")
            elif tool_name == "content_classifier":
                _produced_value = json.dumps(
                    {
                        "content_type": result.get("content_type", ""),
                        "use_interpreter": result.get("use_interpreter", True),
                        "reasoning": result.get("reasoning", ""),
                    },
                    ensure_ascii=False,
                )
            elif tool_name == "debate_builder":
                _produced_value = result.get("text") or result.get("summary") or ""
            elif tool_name == "downloader":
                _produced_value = _resolve_downloaded_file_from_result(result, cfg, persona)
            elif tool_name == "transcriber":
                _produced_value = result.get("raw_file") or result.get("file") or ""
            else:
                _produced_value = result.get("output") or result.get("file") or result.get("status", "")

            # Evita que status genérico ("done", "error") sobrescreva um valor especializado já presente no contexto
            if _produces_key in context and _produced_value in {"done", "error", "skipped"}:
                # Se já temos um path e o novo valor é só status, mantém o path
                _current = str(context.get(_produces_key, "")).strip()
                if _current and ("/" in _current or "\\" in _current or "." in _current):
                    log(f"  mantendo valor especializado em context['{_produces_key}'] (não sobrescrevendo com '{_produced_value}')")
                    _produced_value = _current

            if isinstance(_produced_value, str):
                if _produced_value.strip():
                    context[_produces_key] = _produced_value
            elif _produced_value:
                context[_produces_key] = _produced_value

        chunks_total += result.get("chunks_inserted", 0)
        steps_completed += 1
        executed_count += 1

        # Duplicata: em pipeline expandida por item, pula apenas o item atual.
        # Em pipeline simples (sem item_index), pode encerrar o plano.
        if tool_name == "deduplicator" and result.get("duplicate"):
            _item_idx = str(cli_args.get("item_index", "")).strip()
            _doc_id = result.get("doc_id")
            if _item_idx:
                log(f"  duplicata no item {_item_idx} (doc_id={_doc_id}) — pulando steps restantes desse item")
                k = i + 1
                while k < len(remaining):
                    _next = remaining[k]
                    _next_item_idx = str((_next.get("cli_args", {}) or {}).get("item_index", "")).strip()
                    if _next_item_idx != _item_idx:
                        break
                    _next_step_idx = _next.get("step", k)
                    _next_title = _next.get("title") or _next.get("tool", "?")
                    update_plan_state(
                        plan_id,
                        persona,
                        "running",
                        step_index=_next_step_idx,
                        step_status="skipped",
                        step_fields={"elapsed_seconds": 0.0},
                        execution_entry={
                            "event": f"step_{_next.get('tool','unknown')}",
                            "status": "skipped",
                            "output": f"Item {_item_idx} já indexado (doc_id={_doc_id}).",
                        },
                    )
                    steps_run.append({
                        "step": _next_step_idx,
                        "tool": _next.get("tool", ""),
                        "title": _next_title,
                        "status": "skipped",
                        "preview": f"item {_item_idx} duplicado (doc_id={_doc_id})",
                        "tools_used": [_next.get("tool", "")],
                        "model": "",
                        "engine": "",
                    })
                    steps_completed += 1
                    k += 1

                # Salta para o próximo item (ou fim do plano)
                i = k
                continue

            log(f"  interrompendo: fonte já indexada (doc_id={_doc_id})")
            update_plan_state(plan_id, persona, "done", pending_reason="Fonte já indexada (duplicata).")
            return {
                "status": "done",
                "plan_id": plan_id,
                "steps_completed": steps_completed,
                "chunks_inserted": 0,
                "steps_run": steps_run,
                "duplicate": True,
                "doc_id": _doc_id,
            }

        # --- Reflect loop ReAct ---
        next_steps = remaining[i + 1:]
        _reflect_ctx = {
            "goal": context.get("goal", goal),
            "memory_profile_text": context.get("memory_profile_text", ""),
            "memory_categories": context.get("memory_categories", []),
            "reasoner_answer_preview": str(context.get("reasoner_answer", ""))[:900],
            "produced_keys": sorted([
                str(k)
                for k, v in context.items()
                if isinstance(k, str)
                and k not in {"persona", "plan_id", "goal", "reasoner_sources", "memory_profile_text", "memory_categories", "reasoner_answer"}
                and isinstance(v, str)
                and v.strip()
            ])[:20],
        }
        try:
            reflect_out = reflect(
                result,
                next_steps,
                goal,
                mp_cfg,
                execution_context=_reflect_ctx,
                progress_cb=progress_cb,
            )
        except Exception as exc:
            log(f"reflect falhou ({exc}), continuando")
            reflect_out = {"action": "continue", "reasoning": str(exc), "new_steps": [], "question": ""}

        action = reflect_out.get("action", "continue")
        log(f"reflect → {action}: {reflect_out.get('reasoning', '')[:80]}")

        if action == "ask":
            question = reflect_out.get("question") or "Preciso de mais informações para continuar."
            update_plan_state(plan_id, persona, "standby", pending_reason=question)
            return {
                "status": "standby",
                "plan_id": plan_id,
                "question": question,
                "steps_completed": steps_completed,
                "chunks_inserted": chunks_total,
                "steps_run": steps_run,
                "debate_file": context.get("debate_file", ""),
                "summary": context.get("debate_summary", ""),
                "memory_profile_text": context.get("memory_profile_text", ""),
                "memory_categories": context.get("memory_categories", []),
                "auto_remediation_audit": auto_remediation_audit,
            }

        if action == "done":
            guarded = _guard_reasoner_completion(plan_id, persona, plan, all_steps, steps_run, update_state_fn=update_plan_state)
            if guarded is not None:
                return {
                    **guarded,
                    "steps_completed": steps_completed,
                    "chunks_inserted": chunks_total,
                    "steps_run": steps_run,
                    "debate_file": context.get("debate_file", ""),
                    "summary": context.get("debate_summary", ""),
                    "answer": context.get("reasoner_answer", ""),
                    "sources": context.get("reasoner_sources", []),
                    "memory_profile_text": context.get("memory_profile_text", ""),
                    "memory_categories": context.get("memory_categories", []),
                    "auto_remediation_audit": auto_remediation_audit,
                }
            update_plan_state(plan_id, persona, "done")
            return {
                "status": "done",
                "plan_id": plan_id,
                "steps_completed": steps_completed,
                "chunks_inserted": chunks_total,
                "steps_run": steps_run,
                "debate_file": context.get("debate_file", ""),
                "summary": context.get("debate_summary", ""),
                "answer": context.get("reasoner_answer", ""),
                "sources": context.get("reasoner_sources", []),
                "memory_profile_text": context.get("memory_profile_text", ""),
                "memory_categories": context.get("memory_categories", []),
                "auto_remediation_audit": auto_remediation_audit,
                "next_pipeline_suggestions": next_pipeline_suggestions,
            }

        if action == "inject":
            new_steps = reflect_out.get("new_steps", [])
            # Filtra steps com tools que não existem no catálogo
            valid_new = [s for s in new_steps if s.get("tool", "") in _VALID_TOOLS]
            invalid = [s.get("tool") for s in new_steps if s.get("tool", "") not in _VALID_TOOLS]
            if invalid:
                log(f"reflect inject ignorado: tools inválidas {invalid}")
            for j, ns in enumerate(valid_new):
                ns["step"] = step_idx + 1 + j
                ns.setdefault("status", "pending")
                ns.setdefault("cli_args", {})
            if valid_new:
                remaining = remaining[: i + 1] + valid_new + remaining[i + 1:]
                log(f"reflect inject: {len(valid_new)} novos step(s) adicionados")
            else:
                log(f"reflect inject: nenhum step válido injetado")

        # Se o resultado for de uma ferramenta de batch (downloader), verifica se precisa expandir o plano
        if tool_name == "downloader" and result.get("batch_processing") == "processing":
            batch_id = result.get("batch_id")
            total_items = result.get("total_items", 0)
            log(f"  downloader detectou playlist/batch {batch_id} com {total_items} itens")
            
            from batch_manager import load_batch, AppConfig as BatchConfig
            from pipeline_library import build_ingest_steps_for_pipeline
            
            try:
                batch = load_batch(batch_id, persona, BatchConfig())
                items = batch.get("items", [])
                
                # Injetar steps para CADA item da playlist
                expanded_steps = []
                current_step_idx = step_idx + 1
                
                for idx, item in enumerate(items):
                    # Criamos um mini-pipeline para cada item
                    item_url = item.get("url", "")
                    item_steps = build_ingest_steps_for_pipeline(
                        "media_url_ingest", item_url, persona, start_step=current_step_idx
                    )
                    
                    for s in item_steps:
                        s["title"] = f"[{idx+1}/{total_items}] {s['title']}"
                        # Compactação: removemos a descrição para o YAML não ficar imenso
                        s.pop("description", None)
                        
                        args = s.setdefault("cli_args", {})
                        args["batch_id"] = batch_id
                        args["item_index"] = str(idx)
                        
                        # Se for downloader, passamos a URL individual do item
                        if s["tool"] == "downloader":
                            args["url"] = item_url
                            args["resume"] = batch_id
                        
                        expanded_steps.append(s)
                        current_step_idx += 1
                
                if expanded_steps:
                    # SUBSTITUIÇÃO: removemos todos os passos originais que viriam depois
                    # e colocamos apenas a expansão detalhada.
                    # Importante: recarrega do disco para preservar status já atualizados
                    # (evita regressão de voltar step 0 para pending).
                    from plan_store import load_plan as _lp
                    _fresh_plan = _lp(plan_id, persona)
                    _fresh_steps = _fresh_plan.get("steps", []) or []
                    if len(_fresh_steps) > step_idx:
                        prefix_steps = _fresh_steps[:step_idx + 1]
                    else:
                        prefix_steps = all_steps[:step_idx + 1]

                    new_all_steps = prefix_steps + expanded_steps
                    
                    log(f"  plano expandido e limpo: {len(expanded_steps)} novos steps substituíram os originais")
                    
                    # Atualiza o plano no storage
                    from plan_store import save_plan
                    save_plan(
                        plan_id=plan_id,
                        persona=persona,
                        goal=_fresh_plan.get("goal", plan.get("goal", "")),
                        steps=new_all_steps,
                        state="running",
                        reasoning=f"Playlist expandida: {total_items} itens processados individualmente.",
                        sources_received=_fresh_plan.get("sources_received", plan.get("sources_received")),
                        metadata=_fresh_plan.get("metadata", plan.get("metadata"))
                    )
                    
                    # Atualizamos o estado local do loop para refletir a nova realidade.
                    # Importante: i deve voltar para 0. Se usar -1, Python acessa remaining[-1]
                    # no próximo ciclo e começa pelo último step (semantic_validator), quebrando o fluxo.
                    all_steps = new_all_steps
                    remaining = expanded_steps
                    i = 0
                    continue
                
            except Exception as e:
                log(f"  erro ao expandir playlist: {e}")

        # continue → próximo step
        i += 1

    guarded = _guard_reasoner_completion(plan_id, persona, plan, all_steps, steps_run, update_state_fn=update_plan_state)
    if guarded is not None:
        return {
            **guarded,
            "steps_completed": steps_completed,
            "chunks_inserted": chunks_total,
            "steps_run": steps_run,
            "debate_file": context.get("debate_file", ""),
            "summary": context.get("debate_summary", ""),
            "answer": context.get("reasoner_answer", ""),
            "sources": context.get("reasoner_sources", []),
            "memory_profile_text": context.get("memory_profile_text", ""),
            "memory_categories": context.get("memory_categories", []),
            "auto_remediation_audit": auto_remediation_audit,
        }

    update_plan_state(plan_id, persona, "done")
    log(f"{'='*60}")
    log(f"PLANO CONCLUÍDO: {plan_id} — {steps_completed} steps, {chunks_total} chunks")
    return {
        "status": "done",
        "plan_id": plan_id,
        "steps_completed": steps_completed,
        "chunks_inserted": chunks_total,
        "steps_run": steps_run,
        "debate_file": context.get("debate_file", ""),
        "summary": context.get("debate_summary", ""),
        "answer": context.get("reasoner_answer", ""),
        "sources": context.get("reasoner_sources", []),
        "memory_profile_text": context.get("memory_profile_text", ""),
        "memory_categories": context.get("memory_categories", []),
        "auto_remediation_audit": auto_remediation_audit,
        "next_pipeline_suggestions": next_pipeline_suggestions,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Executor: executa pipeline planejada")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan", help="JSON do plano (output do planner)")
    group.add_argument("--batch-id", help="Batch ID (planner será chamado automaticamente)")
    group.add_argument("--plan-id", help="ID de plano do meta_planner para execução com reflect loop")
    parser.add_argument("--item-index", type=int, default=0)
    parser.add_argument("--persona", required=True)
    parser.add_argument("--dry-run", action="store_true", help="Simula sem executar")
    parser.add_argument("--no-plan", action="store_true", help="Usa pipeline padrão sem chamar o planner")
    parser.add_argument("--limit", type=int, default=0, help="Limite de steps a executar (0=sem limite)")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()

    sys.path.insert(0, str(Path(__file__).resolve().parent))

    # ---- Modo meta_planner: executa plano por plan_id ----
    if args.plan_id:
        result = execute_meta_plan(
            plan_id=args.plan_id,
            persona=args.persona,
            cfg=cfg,
            dry_run=args.dry_run,
            limit=args.limit,
        )
        emit(result)
        return

    from tool_registry import get_catalog
    from planner import plan as do_plan, _default_pipeline

    if args.plan:
        try:
            planned = json.loads(args.plan)
        except Exception as exc:
            emit_error(f"JSON de plano inválido: {exc}")
        batch_id = ""
        item_state: dict[str, Any] = {"batch_id": "", "item_index": args.item_index, "persona": args.persona}
    else:
        # Carrega item do batch
        try:
            from batch_manager import AppConfig as BatchConfig, load_batch
            batch = load_batch(args.batch_id, args.persona, BatchConfig())
            items = batch.get("items", [])
            if args.item_index >= len(items):
                emit_error(f"item_index {args.item_index} fora do range")
            item = items[args.item_index]
            md_file = (item.get("tool_outputs", {}).get("format", {}) or {}).get("markdown_file", "")
            item_state = {
                "batch_id": args.batch_id,
                "item_index": args.item_index,
                "persona": args.persona,
                "title": item.get("title", ""),
                "source_type": item.get("source_type", ""),
                "downloaded_file": item.get("downloaded_file", ""),
                "md_file": md_file,
                "tasks": item.get("tasks", {}),
            }
            batch_id = args.batch_id
        except Exception as exc:
            emit_error(f"Falha ao carregar batch: {exc}")

        if args.no_plan:
            planned = _default_pipeline(item_state)
            planned["source"] = "fallback"
        else:
            catalog = get_catalog()
            planned = do_plan(item_state, args.persona, catalog, cfg)

    result = execute_plan(
        plan=planned,
        item_state=item_state,
        persona=args.persona,
        cfg=cfg,
        dry_run=args.dry_run,
        limit=args.limit,
    )
    emit(result)


if __name__ == "__main__":
    main()

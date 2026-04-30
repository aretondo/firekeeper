#!/usr/bin/env python3
"""Planner — LLM decide a pipeline dinâmica para um item do batch.

Dado o estado atual de um item (tasks, source_type, título) e o catálogo
de ferramentas disponíveis, o LLM raciocina e retorna uma pipeline ordenada
de steps a executar.

O raciocínio é aberto (temperatura moderada, mais tokens) — o modelo pode
pensar livremente antes de retornar o JSON de decisão.

CLI:
  python tools/planner.py --batch-id <id> --item-index <n> --persona <name>
  python tools/planner.py --item-state '<json>' --persona <name>

Output contract:
  Success: {
    "pipeline": [
      {"step": 0, "tool": "formatter", "cli_args": {...}, "produces_task": "format"},
      {"step": 1, "tool": "interpreter", "cli_args": {...}, "produces_task": "interpret"},
      {"step": 2, "tool": "ingestor", "cli_args": {...}, "produces_task": "embed"},
    ],
    "reasoning": "...",
    "skipped_tools": ["interpreter"],
    "skip_reasons": {"interpreter": "PDF técnico sem primeira pessoa"}
  }
  Error: {"error": "...", "step": "planner"}

Uso como módulo:
  from tools.planner import plan, load_config
  cfg = load_config()
  result = plan(item_state, persona, catalog, cfg)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "planner"
MAX_TOKENS = 2048

TOOL_META = {
    "name": STEP_NAME,
    "description": "Planeja pipeline de ingestão por item de batch com fallback determinístico.",
    "applicable_when": ["processamento de item de batch", "decisão de sequência de tools de ingestão"],
    "inputs": {"batch_id": "ID do batch", "item_index": "índice do item", "persona": "nome da persona", "item_state": "estado do item em JSON"},
    "outputs": {"pipeline": "steps planejados", "reasoning": "racional de planejamento", "skipped_tools": "tools puladas"},
    "cli_template": "planner.py --batch-id {batch_id} --item-index {item_index} --persona {persona}",
    "produces_task": "plan",
    "sandbox": False,
}


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": os.getenv("OLLAMA_PLANNER_MODEL") or os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        "planner_timeout": int(os.getenv("PLANNER_TIMEOUT", "120")),
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr)


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def _extract_json(text: str) -> dict[str, Any] | None:
    """Extrai o primeiro objeto JSON válido do texto LLM."""
    # Tenta blocos ```json ... ```
    block = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if block:
        try:
            return json.loads(block.group(1))
        except Exception:
            pass
    # Tenta primeiro { ... } do texto
    start = text.find("{")
    if start >= 0:
        depth = 0
        for i, ch in enumerate(text[start:], start):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start : i + 1])
                    except Exception:
                        break
    return None


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
Você é um orquestrador de pipelines de processamento de dados.
Sua tarefa é decidir QUAL sequência de ferramentas deve ser executada para processar
um item de um batch, com base no estado atual do item e no catálogo de ferramentas disponíveis.

Regras de raciocínio:
1. Analise o estado atual do item (quais tasks já estão "done" ou "skipped")
2. Identifique quais ferramentas ainda são necessárias para completar o processamento
3. Ordene as ferramentas respeitando as dependências (ex: format antes de ingest)
4. Considere o source_type para decidir se certas ferramentas são necessárias ou podem ser puladas
5. O interpreter é OPCIONAL — pule-o se o conteúdo for técnico/estruturado sem voz em 1ª pessoa
6. O transcriber só é necessário para source_type=audio_file com transcribe=pending
7. Sandbox tools podem ser incluídas se forem mais apropriadas que as core tools

Você pode raciocinar livremente. Ao final, retorne SOMENTE um JSON válido neste formato:
{
  "reasoning": "explicação concisa das decisões tomadas",
  "pipeline": [
    {"step": 0, "tool": "<nome>", "cli_args": {<chave: valor>}, "produces_task": "<task>"}
  ],
  "skipped_tools": ["<nome>", ...],
  "skip_reasons": {"<nome>": "<razão>"}
}

IMPORTANTE: cli_args deve conter os valores reais, preenchidos com base no item_state fornecido.
Campos disponíveis do item_state para usar nos cli_args:
  batch_id, item_index, persona, downloaded_file, source_type, md_file (se format já foi feito)
"""

_USER_TEMPLATE = """\
## Estado atual do item

{item_state_block}

## Ferramentas disponíveis

{tool_catalog_block}

## Tarefa

Monte a pipeline de processamento para este item. Considere o que já foi feito (tasks com status "done"/"skipped")
e o que ainda precisa ser executado. Raciocine e retorne o JSON da pipeline.
"""


# ---------------------------------------------------------------------------
# LLM call
# ---------------------------------------------------------------------------

def _call_llm(messages: list[dict[str, str]], cfg: dict[str, Any]) -> str:
    import urllib.request
    # Resolve model/url/timeout: prefer cfg keys (from planner.load_config),
    # then fall back to env vars so the function works even when called with
    # executor's lean cfg dict (which lacks these keys).
    model = (
        cfg.get("ollama_model")
        or os.getenv("OLLAMA_PLANNER_MODEL")
        or os.getenv("OLLAMA_MODEL", "llama3.1:8b")
    )
    base_url = cfg.get("ollama_base_url") or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    timeout = cfg.get("planner_timeout") or int(os.getenv("PLANNER_TIMEOUT", "120"))
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": 0.3,
            "num_predict": MAX_TOKENS,
        },
    }
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{base_url}/api/chat",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    import socket
    socket.setdefaulttimeout(timeout)
    try:
        with urllib.request.urlopen(req) as resp:
            result = json.loads(resp.read().decode())
            return result["message"]["content"]
    except Exception as exc:
        raise RuntimeError(f"Ollama inacessível: {exc}") from exc


# ---------------------------------------------------------------------------
# Fallback pipeline (se LLM falhar)
# ---------------------------------------------------------------------------

def _default_pipeline(item_state: dict[str, Any]) -> dict[str, Any]:
    """Gera a pipeline estática padrão baseada no estado do item."""
    tasks = item_state.get("tasks", {})
    source_type = str(item_state.get("source_type", "")).lower()
    batch_id = item_state.get("batch_id", "")
    item_index = item_state.get("item_index", 0)
    persona = item_state.get("persona", "")
    downloaded_file = item_state.get("downloaded_file", "")
    md_file = item_state.get("md_file", "")

    pipeline: list[dict[str, Any]] = []
    step = 0

    # Transcribe — só para áudio com transcribe pendente
    if source_type in {"audio_file", "audio"} and tasks.get("transcribe") not in {"done", "skipped"}:
        pipeline.append({
            "step": step, "tool": "transcriber",
            "cli_args": {"input": downloaded_file, "persona": persona},
            "produces_task": "transcribe",
        })
        step += 1

    # Format
    if tasks.get("format") not in {"done"}:
        pipeline.append({
            "step": step, "tool": "formatter",
            "cli_args": {"batch_id": batch_id, "item_index": item_index, "persona": persona},
            "produces_task": "format",
        })
        step += 1

    # Interpret (skip para PDFs técnicos? padrão: incluir)
    if tasks.get("interpret") not in {"done", "skipped"}:
        pipeline.append({
            "step": step, "tool": "interpreter",
            "cli_args": {
                "file": md_file or "{md_file}",
                "batch_id": batch_id, "item_index": item_index, "persona": persona,
            },
            "produces_task": "interpret",
        })
        step += 1

    # Ingest
    if tasks.get("embed") not in {"done"}:
        pipeline.append({
            "step": step, "tool": "ingestor",
            "cli_args": {
                "file": md_file or "{md_file}",
                "collection": persona,
                "batch_id": batch_id, "item_index": item_index,
            },
            "produces_task": "embed",
        })
        step += 1

    return {
        "pipeline": pipeline,
        "reasoning": "pipeline padrão (fallback)",
        "skipped_tools": [],
        "skip_reasons": {},
    }


# ---------------------------------------------------------------------------
# Core planning function
# ---------------------------------------------------------------------------

def plan(
    item_state: dict[str, Any],
    persona: str,
    catalog: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """Chama o LLM para planejar a pipeline. Fallback para pipeline padrão em caso de falha."""
    from tool_registry import catalog_as_prompt_block

    # Filtra tools não aprovadas
    executable_catalog = [t for t in catalog if t.get("approved", True)]

    item_state_block = json.dumps(item_state, ensure_ascii=False, indent=2)
    tool_catalog_block = catalog_as_prompt_block(executable_catalog)

    user_msg = _USER_TEMPLATE.format(
        item_state_block=item_state_block,
        tool_catalog_block=tool_catalog_block,
    )

    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]

    try:
        log(f"Planejando pipeline para item {item_state.get('item_index', '?')} "
            f"(source_type={item_state.get('source_type', '?')})...")
        raw = _call_llm(messages, cfg)
        log(f"LLM response: {raw[:300]}...")

        result = _extract_json(raw)
        if result is None:
            raise ValueError(f"JSON não encontrado na resposta: {raw[:200]}")

        # Valida estrutura mínima
        if "pipeline" not in result or not isinstance(result["pipeline"], list):
            raise ValueError(f"Campo 'pipeline' ausente ou inválido: {result}")

        result.setdefault("reasoning", "")
        result.setdefault("skipped_tools", [])
        result.setdefault("skip_reasons", {})
        result["source"] = "llm"
        log(f"Pipeline planejada: {[s['tool'] for s in result['pipeline']]}")
        return result

    except Exception as exc:
        log(f"Planner LLM falhou ({exc}), usando pipeline padrão")
        fallback = _default_pipeline(item_state)
        fallback["source"] = "fallback"
        fallback["fallback_reason"] = str(exc)
        return fallback


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Planner: LLM decide a pipeline do item")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--batch-id", help="Batch ID")
    group.add_argument("--item-state", help="JSON do estado do item (para teste)")
    parser.add_argument("--item-index", type=int, default=0)
    parser.add_argument("--persona", required=True)
    parser.add_argument("--fallback-only", action="store_true", help="Usa só pipeline padrão sem LLM")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from tool_registry import get_catalog

    catalog = get_catalog()

    if args.item_state:
        try:
            item_state = json.loads(args.item_state)
        except Exception as exc:
            emit_error(f"JSON de item_state inválido: {exc}")
    else:
        try:
            from batch_manager import AppConfig as BatchConfig, load_batch
            batch = load_batch(args.batch_id, args.persona, BatchConfig())
            items = batch.get("items", [])
            if args.item_index >= len(items):
                emit_error(f"item_index {args.item_index} fora do range ({len(items)} items)")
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
        except Exception as exc:
            emit_error(f"Falha ao carregar batch: {exc}")

    if args.fallback_only:
        result = _default_pipeline(item_state)
        result["source"] = "fallback"
    else:
        result = plan(item_state, args.persona, catalog, cfg)

    emit(result)


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Meta Planner -- orquestrador universal Plan-and-Solve+ com loop ReAct.

Diferente do planner.py (focado em ingestao de batches), o meta_planner
planeja qualquer objetivo: busca, geracao de conteudo, ingestao de fontes
heterogeneas, criacao de tools, etc.

Fluxo:
  1. initial_plan(goal, context, catalog, cfg) -> plano inicial com steps
  2. Por step: executor.execute_step() -> result
  3. reflect(step_result, remaining, goal, cfg) -> continue|inject|ask|done
  4. Se standby: plan_store salva estado; resume() retoma quando usuario fornece input

CLI:
  python tools/meta_planner.py --goal "criar aula sobre X" --persona romano
  python tools/meta_planner.py --resume --plan-id <id> --persona romano
      --sources-json '[{"type":"pdf","source":"file.pdf"}]'

Output:
  Success: {"status":"done","plan":{...},"plan_id":"..."}
  Error:   {"error":"...","step":"meta_planner"}

Uso como modulo:
  from tools.meta_planner import initial_plan, reflect, resume_plan, load_config
"""
from __future__ import annotations
import argparse, json, os, random, re, sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pipeline_library import (
    PIPELINE_COLLECTION,
    build_ingest_steps_for_pipeline,
    infer_pipeline_name_from_source,
    pipeline_collection_as_prompt_block,
)

STEP_NAME = "meta_planner"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Planeja qualquer objetivo via Plan-and-Solve+ com loop ReAct (reflect apos cada step).",
    "applicable_when": [
        "quando o usuario envia qualquer mensagem que requer multiplos steps",
        "busca, ingestao, geracao de conteudo, criacao de ferramentas",
    ],
    "inputs": {
        "goal": "objetivo em linguagem natural",
        "persona": "persona ativa",
        "context": "informacoes adicionais de contexto (memoria, historico)",
        "catalog": "catalogo de tools disponíveis",
    },
    "outputs": {
        "plan_id": "ID unico do plano criado",
        "plan": "dicionario completo do plano",
        "state": "planning|running|standby|done",
        "clarifications_needed": "lista de perguntas ao usuario (se houver)",
    },
    "cli_template": "meta_planner.py --goal <goal> --persona <persona>",
    "produces_task": "",
    "sandbox": False,
}

MAX_TOKENS_PLAN = 2048
MAX_TOKENS_REFLECT = 1536
LOCAL_TIMEOUT_MULTIPLIER = max(1, int(os.getenv("LOCAL_TIMEOUT_MULTIPLIER", "10")))


def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False)); raise SystemExit(exit_code)

def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_config() -> dict[str, Any]:
    root = _root()
    load_dotenv(root / ".env", override=True)
    _planner_timeout = int(os.getenv("PLANNER_TIMEOUT", "120")) * LOCAL_TIMEOUT_MULTIPLIER
    return {
        "root": root,
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": (os.getenv("OLLAMA_PLANNER_MODEL")
                         or os.getenv("OLLAMA_MODEL", "llama3.1:8b")),
        "planner_timeout": _planner_timeout,
    }


def _call_llm(messages: list[dict], cfg: dict[str, Any], max_tokens: int) -> str:
    import urllib.request, socket
    payload = {
        "model": cfg.get("ollama_model") or os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        "messages": messages,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.3, "num_predict": max_tokens},
    }
    data = json.dumps(payload).encode()
    base = cfg.get("ollama_base_url") or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    req = urllib.request.Request(
        f"{base}/api/chat", data=data,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    timeout = cfg.get("planner_timeout") or (int(os.getenv("PLANNER_TIMEOUT", "120")) * LOCAL_TIMEOUT_MULTIPLIER)
    socket.setdefaulttimeout(timeout)
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode())["message"]["content"]


def _extract_json(text: str) -> dict[str, Any] | None:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        try: return json.loads(m.group(1))
        except Exception: pass
    start = text.find("{")
    if start >= 0:
        depth = 0
        for i, ch in enumerate(text[start:], start):
            if ch == "{": depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try: return json.loads(text[start:i+1])
                    except Exception: break
    return None


def _shrink_for_reflect(value: Any, max_str: int = 900) -> Any:
    """Reduz payload para o reflect sem perder sinais decisivos.

    Evita estouro de contexto e respostas JSON truncadas do LLM.
    """
    if isinstance(value, str):
        s = value.strip()
        if len(s) <= max_str:
            return s
        return s[:max_str] + " ...[truncado]"
    if isinstance(value, list):
        return [_shrink_for_reflect(v, max_str=max_str) for v in value[:8]]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            _k = str(k)
            if _k in {"answer", "text", "summary", "profile_text", "error", "status", "step", "question", "title", "tool", "reasoning", "action"}:
                out[_k] = _shrink_for_reflect(v, max_str=max_str)
            elif _k in {"sources", "categories", "new_steps", "steps"}:
                out[_k] = _shrink_for_reflect(v, max_str=max_str)
        return out if out else {str(k): _shrink_for_reflect(v, max_str=max_str) for k, v in list(value.items())[:10]}
    return value


def _gen_plan_id() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _extract_debate_topic(goal: str) -> str:
    """Extrai tema principal de um goal de debate (fallback: goal inteiro)."""
    txt = (goal or "").strip()
    m = re.search(r"\bsobre\s*:\s*(.+)$", txt, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    m2 = re.search(r"\bsobre\s+(.+)$", txt, re.IGNORECASE)
    if m2:
        return m2.group(1).strip()
    return txt


def _parse_debate_questions(raw: str) -> list[str]:
    """Extrai perguntas do debate a partir de texto livre, uma por linha ou frase."""
    text = (raw or "").strip()
    if not text:
        return []

    lines = []
    for line in text.splitlines():
        cleaned = re.sub(r"^\s*(?:\d+[\).:-]?|[-*•])\s*", "", line).strip()
        if cleaned:
            lines.append(cleaned)

    if len(lines) <= 1:
        split_parts = [p.strip() for p in re.split(r"\?+|;+", text) if p.strip()]
        if len(split_parts) > 1:
            lines = split_parts

    result: list[str] = []
    seen: set[str] = set()
    for line in lines:
        q = line.strip()
        if not q:
            continue
        if not q.endswith("?"):
            q += "?"
        key = q.lower()
        if key not in seen:
            seen.add(key)
            result.append(q)
    return result


def _debate_pairs(personas: list[str], topology: str, round_index: int) -> list[tuple[str, str]]:
    """Define quem responde a quem em cada rodada."""
    if len(personas) <= 1:
        return []
    if topology == "random":
        ordered = list(personas)
        rng = random.Random(f"debate:{round_index}:{'|'.join(personas)}")
        rng.shuffle(ordered)
        if len(ordered) == 2:
            return [(ordered[0], ordered[1]), (ordered[1], ordered[0])]
        return [(ordered[i], ordered[(i + 1) % len(ordered)]) for i in range(len(ordered))]
    return [(speaker, target) for speaker in personas for target in personas if speaker != target]


def _debate_safe_key(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_]+", "_", text).strip("_") or "p"


def _build_debate_steps(
    plan_id: str,
    topic: str,
    personas: list[str],
    questions: list[str],
    topology: str,
    reply_depth: int,
    allow_web: str = "1",
) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    idx = 0
    open_keys: dict[tuple[int, str], str] = {}
    reply_keys: dict[tuple[int, int, str, str], str] = {}

    for round_idx, question in enumerate(questions):
        for speaker_idx, speaker in enumerate(personas):
            speaker_key = _debate_safe_key(speaker)
            output_key = f"debate_q{round_idx}_open_{speaker_key}"
            open_keys[(round_idx, speaker)] = output_key
            angle = "equilibrado" if speaker_idx == 0 else "complementar"
            steps.append({
                "step": idx,
                "title": f"Rodada {round_idx + 1}: posição inicial de {speaker}",
                "tool": "debate_builder",
                "description": f"Gera a posição inicial de {speaker} para a pergunta {round_idx + 1}",
                "cli_args": {
                    "mode": "position",
                    "plan_id": plan_id,
                    "topic": topic,
                    "question": question,
                    "round_index": str(round_idx),
                    "speaker": speaker,
                    "angle": angle,
                    "allow_web": allow_web,
                    "output_key": output_key,
                },
                "produces": output_key,
                "depends_on": [],
                "status": "pending",
            })
            idx += 1

        for depth in range(1, reply_depth + 1):
            phase = "replica" if depth == 1 else "treplica"
            for speaker, target in _debate_pairs(personas, topology, round_idx):
                speaker_key = _debate_safe_key(speaker)
                target_key = _debate_safe_key(target)
                if depth == 1:
                    previous_key = open_keys[(round_idx, target)]
                    depends_on = [s["step"] for s in steps if s["produces"] == previous_key]
                else:
                    previous_key = reply_keys[(round_idx, depth - 1, target, speaker)]
                    depends_on = [s["step"] for s in steps if s["produces"] == previous_key]

                output_key = f"debate_q{round_idx}_{phase}_{speaker_key}_to_{target_key}"
                reply_keys[(round_idx, depth, speaker, target)] = output_key
                steps.append({
                    "step": idx,
                    "title": f"Rodada {round_idx + 1}: {phase} de {speaker} para {target}",
                    "tool": "debate_builder",
                    "description": f"Gera {phase} de {speaker} respondendo a {target}",
                    "cli_args": {
                        "mode": "reflection",
                        "phase": phase,
                        "plan_id": plan_id,
                        "topic": topic,
                        "question": question,
                        "round_index": str(round_idx),
                        "speaker": speaker,
                        "other_persona": target,
                        "previous_text": "{" + previous_key + "}",
                        "output_key": output_key,
                    },
                    "produces": output_key,
                    "depends_on": depends_on,
                    "status": "pending",
                })
                idx += 1

    steps.append({
        "step": idx,
        "title": "Síntese final e salvamento em markdown",
        "tool": "debate_builder",
        "description": "Consolida todas as rodadas e salva o debate completo",
        "cli_args": {
            "mode": "save_multi",
            "plan_id": plan_id,
            "topic": topic,
            "personas_json": json.dumps(personas, ensure_ascii=False),
            "questions_json": json.dumps(questions, ensure_ascii=False),
            "topology": topology,
            "reply_depth": str(reply_depth),
        },
        "produces": "debate_markdown",
        "depends_on": [s["step"] for s in steps],
        "status": "pending",
    })
    return steps


def _normalize_tool_name(name: str) -> str:
    """Normaliza nome de tool gerado pelo LLM (remove sufixo .py e espaços)."""
    t = (name or "").strip()
    if t.endswith(".py"):
        t = t[:-3]
    return t


def _sanitize_planned_steps(
    steps: list[dict[str, Any]],
    allowed_tools: set[str],
    room: str,
    goal: str,
    persona: str,
) -> list[dict[str, Any]]:
    """Limpa steps inválidos do LLM para evitar erros no executor."""
    banned = {"meta_planner", "planner", "intent_parser", "tool_registry"}
    ingest_tools = {"uploader", "downloader", "transcriber", "formatter", "persona_memory_sync", "ingestor"}
    atelie_blocked = ingest_tools | {"playlist_extractor"}

    cleaned: list[dict[str, Any]] = []
    for s in steps or []:
        tool = _normalize_tool_name(str(s.get("tool", "")))
        if not tool or tool in banned:
            continue
        if tool not in allowed_tools and tool != "context_note":
            continue
        if room == "sala_de_debates" and tool in ingest_tools:
            continue
        if room == "atelie" and tool in atelie_blocked:
            continue
        s2 = dict(s)
        s2["tool"] = tool
        cleaned.append(s2)

    # Fallback seguro para debates sem step executável
    if not cleaned and room == "sala_de_debates":
        cleaned = [{
            "step": 0,
            "title": "Raciocinar e sintetizar o debate",
            "tool": "reasoner",
            "description": "Analisar tema do debate com base na memória e, se necessário, web",
            "cli_args": {"persona": persona, "question": goal},
            "produces": "debate_synthesis",
            "depends_on": [],
            "status": "pending",
        }]

    # Fallback seguro para ateliê sem step executável
    if not cleaned and room == "atelie":
        cleaned = [{
            "step": 0,
            "title": "Rascunhar conteúdo no Ateliê",
            "tool": "reasoner",
            "description": "Gerar conteúdo com base na memória da persona sem ingestão",
            "cli_args": {"persona": persona, "question": goal},
            "produces": "content_draft",
            "depends_on": [],
            "status": "pending",
        }]

    for i, s in enumerate(cleaned):
        s.setdefault("step", i)
        s.setdefault("status", "pending")
        s.setdefault("depends_on", [])

    return cleaned


def _extract_candidate_sources(goal: str, context: dict[str, Any]) -> list[str]:
    """Extrai possíveis fontes do goal/context para decidir pipeline default."""
    found: list[str] = []

    for s in (context.get("detected_sources") or []):
        if isinstance(s, str) and s.strip() and s not in found:
            found.append(s.strip())

    for key in ("url", "source", "file", "path"):
        val = (context.get(key) or "") if isinstance(context, dict) else ""
        if isinstance(val, str) and val.strip() and val.strip() not in found:
            found.append(val.strip())

    for u in re.findall(r"https?://\S+", goal or ""):
        u = u.strip().rstrip(").,;]\"")
        if u and u not in found:
            found.append(u)

    return found


def _merge_default_pipeline_with_planned(
    default_steps: list[dict[str, Any]],
    planned_steps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Mescla pipe default com customizações do planner sem perder o núcleo obrigatório."""
    if not default_steps:
        return planned_steps

    core_order = [s.get("tool", "") for s in default_steps]
    core_set = set(core_order)
    core_counts: dict[str, int] = {}
    for _t in core_order:
        core_counts[_t] = core_counts.get(_t, 0) + 1

    replacements: dict[str, list[dict[str, Any]]] = {}
    prefix_extra: list[dict[str, Any]] = []
    suffix_extra: list[dict[str, Any]] = []
    seen_core = False
    consumed_counts: dict[str, int] = {}

    for step in planned_steps or []:
        tool = step.get("tool", "")
        if tool in core_set and consumed_counts.get(tool, 0) < core_counts.get(tool, 0):
            replacements.setdefault(tool, []).append(step)
            consumed_counts[tool] = consumed_counts.get(tool, 0) + 1
            seen_core = True
        else:
            if seen_core:
                suffix_extra.append(step)
            else:
                prefix_extra.append(step)

    def _merge_value_keep_default_if_empty(default_val: Any, override_val: Any) -> Any:
        # Evita que o planner apague campos obrigatórios com strings vazias/None.
        if override_val is None:
            return default_val
        if isinstance(override_val, str) and not override_val.strip():
            return default_val
        if isinstance(override_val, list) and not override_val:
            return default_val
        if isinstance(override_val, dict) and not override_val:
            return default_val
        return override_val

    def _merge_step(default_step: dict[str, Any], planned_step: dict[str, Any] | None) -> dict[str, Any]:
        if not planned_step:
            return dict(default_step)

        merged_step = dict(default_step)
        for k, v in planned_step.items():
            if k == "cli_args":
                base_args = dict(default_step.get("cli_args", {}) or {})
                over_args = dict(v or {}) if isinstance(v, dict) else {}
                for arg_key, arg_val in over_args.items():
                    base_args[arg_key] = _merge_value_keep_default_if_empty(base_args.get(arg_key), arg_val)
                merged_step["cli_args"] = base_args
            else:
                merged_step[k] = _merge_value_keep_default_if_empty(merged_step.get(k), v)

        # Mantém dependências do default se o planner não trouxe dependências válidas.
        _deps = merged_step.get("depends_on")
        if not isinstance(_deps, list):
            merged_step["depends_on"] = list(default_step.get("depends_on", []))
        elif len(_deps) == 0 and default_step.get("depends_on"):
            merged_step["depends_on"] = list(default_step.get("depends_on", []))

        return merged_step

    merged: list[dict[str, Any]] = []
    merged.extend(prefix_extra)
    for default_step in default_steps:
        tool_name = default_step.get("tool", "")
        _queue = replacements.get(tool_name, [])
        _planned = _queue.pop(0) if _queue else None
        merged.append(_merge_step(default_step, _planned))
    merged.extend(suffix_extra)

    for i, step in enumerate(merged):
        step["step"] = i
        step.setdefault("status", "pending")
        step.setdefault("depends_on", [])

    return merged


def _is_atelier_generation_goal(goal: str) -> bool:
    g = (goal or "").lower()
    return any(k in g for k in [
        "palestra", "aula", "roteiro", "outline", "script", "post", "artigo",
        "resumo", "esboço", "esboco", "texto", "apresentação", "apresentacao",
        "plano de aula", "plano semanal", "plano de estudos",
        "gerar", "criar", "escrever", "refinar", "melhorar",
        "mudar", "mude", "ajustar", "ajuste", "inclua", "incluir", "acrescente", "continuar", "continue",
    ])


def _is_atelier_refinement_goal(goal: str) -> bool:
    g = (goal or "").lower()
    return any(k in g for k in [
        "mudar", "mude", "mais direto", "direto", "ajustar", "ajuste", "refinar", "refine",
        "melhorar", "melhore", "inclua", "incluir", "acrescente", "fale também", "fala também",
        "fale tambem", "fala tambem", "expanda", "encurte", "reescreva", "reescrever", "continue",
    ])


def _extract_lesson_days(goal: str, default: int = 7) -> int:
    g = (goal or "").lower()
    m = re.search(r"\b(\d{1,2})\s*dias?\b", g)
    if not m:
        return default
    days = int(m.group(1))
    return max(1, min(days, 30))


def _is_atelier_lesson_plan_goal(goal: str) -> bool:
    g = (goal or "").lower()
    has_plan = any(k in g for k in ["plano de aula", "plano semanal", "plano de estudos", "cronograma"])
    has_days = bool(re.search(r"\b\d{1,2}\s*dias?\b", g))
    has_memory = any(k in g for k in ["memória", "memoria", "na sua memória", "na memoria", "boa nova"])
    return has_plan and (has_days or has_memory)


def _is_atelier_talk_goal(goal: str) -> bool:
    g = (goal or "").lower()
    has_talk = any(k in g for k in ["palestra", "3 tópicos", "3 topicos", "tópicos", "topicos"])
    # No Atelier, a criação já é baseada na memória da persona por padrão.
    # Exigir a palavra "memória" no prompt fazia pedidos válidos de palestra
    # caírem na pipe genérica de 2 steps.
    return has_talk


def _extract_talk_minutes(goal: str, default: int = 30) -> int:
    g = (goal or "").lower()
    m = re.search(r"\b(\d{1,3})\s*(?:min|mins|minuto|minutos)\b", g)
    if not m:
        return default
    mins = int(m.group(1))
    return max(5, min(mins, 120))


def _is_memory_overview_goal(goal: str) -> bool:
    g = (goal or "").lower()
    has_memory = any(k in g for k in ["memória", "memoria", "o que sabe", "tudo que", "tudo o que"])
    has_summary = any(k in g for k in ["resumo", "resumir", "categorias", "panorama", "lista"])
    return has_memory and has_summary


def _build_atelier_default_steps(goal: str, persona: str) -> list[dict[str, Any]]:
    return [
        {
            "step": 0,
            "title": "Registrar objetivo criativo",
            "tool": "context_note",
            "description": "Armazena o briefing da criação para orientar a resposta",
            "cli_args": {"text": goal},
            "produces": "context_note",
            "depends_on": [],
            "status": "pending",
        },
        {
            "step": 1,
            "title": "Gerar conteúdo no Ateliê",
            "tool": "reasoner",
            "description": "Produz conteúdo baseado na memória da persona e no briefing",
            "cli_args": {"persona": persona, "question": goal},
            "produces": "content_draft",
            "depends_on": [0],
            "status": "pending",
        },
    ]


def _build_atelier_refinement_steps(goal: str, persona: str, draft_text: str = "", edit_mode: str = "hybrid") -> list[dict[str, Any]]:
    _draft = (draft_text or "").strip()
    if len(_draft) > 8000:
        _draft = _draft[:8000] + "\n\n...[rascunho truncado para planejamento]"
    if not _draft:
        _draft = "(rascunho atual indisponível)"
    _mode = (edit_mode or "hybrid").strip().lower()
    if _mode not in {"patch", "rewrite", "hybrid"}:
        _mode = "hybrid"

    _mode_instruction = {
        "patch": (
            "Modo PATCH: preserve ao máximo a estrutura e o texto existentes. "
            "Aplique apenas mudanças locais necessárias para cumprir as diretrizes."
        ),
        "rewrite": (
            "Modo REWRITE: reescreva integralmente o texto em nova versão, mantendo apenas ideias essenciais."
        ),
        "hybrid": (
            "Modo HYBRID: decida inteligentemente entre patch e rewrite. "
            "Use patch para ajustes localizados; use rewrite quando houver mudança ampla de tom, público ou estrutura."
        ),
    }[_mode]
    return [
        {
            "step": 0,
            "title": "Registrar direção de refinamento",
            "tool": "context_note",
            "description": "Registra a instrução de edição solicitada pelo usuário",
            "cli_args": {"text": goal},
            "produces": "context_note",
            "depends_on": [],
            "status": "pending",
        },
        {
            "step": 1,
            "title": "Reescrever rascunho atual com as novas diretrizes",
            "tool": "reasoner",
            "description": "Edita o markdown existente mantendo o conteúdo válido e aplicando os ajustes pedidos",
            "cli_args": {
                "persona": persona,
                "question": (
                    "Você está no Atelier em modo de refinamento contínuo. "
                    "Reescreva o rascunho completo em markdown incorporando as novas diretrizes do usuário. "
                    "Entregue a nova versão inteira (não só trecho). Preserve o que já está bom e ajuste apenas o necessário. "
                    + "\n" + _mode_instruction + "\n"
                    "\n\nRascunho atual:\n"
                    + _draft
                    + "\n\nDiretrizes novas do usuário:\n"
                    + goal
                ),
            },
            "produces": "content_draft",
            "depends_on": [0],
            "status": "pending",
        },
    ]


def _build_atelier_memory_overview_steps(goal: str, persona: str) -> list[dict[str, Any]]:
    q = ""
    g = (goal or "").lower()
    if "sobre " in g:
        q = (goal.split("sobre", 1)[1] or "").strip()
    return [
        {
            "step": 0,
            "title": "Mapear categorias da memória",
            "tool": "memory_profile",
            "description": "Levanta categorias, contagens e exemplos do que já foi treinado na persona",
            "cli_args": {"persona": persona, "query": q},
            "produces": "memory_profile",
            "depends_on": [],
            "status": "pending",
        },
        {
            "step": 1,
            "title": "Gerar resumo final da memória",
            "tool": "reasoner",
            "description": "Produz resposta final com categorias, contagem e exemplos com base no perfil da memória",
            "cli_args": {
                "persona": persona,
                "question": "Com base neste perfil da memória, gere uma lista de categorias com contagem e exemplos: {memory_profile_prompt}",
            },
            "produces": "content_draft",
            "depends_on": [0],
            "status": "pending",
        },
    ]


def _build_atelier_talk_steps(goal: str, persona: str) -> list[dict[str, Any]]:
    q = ""
    g = (goal or "").lower()
    if "sobre " in g:
        q = (goal.split("sobre", 1)[1] or "").strip()
    minutes = _extract_talk_minutes(goal, default=30)
    return [
        {
            "step": 0,
            "title": "Mapear memória relevante para a palestra",
            "tool": "memory_profile",
            "description": "Levanta categorias e exemplos para fundamentar a fala da persona",
            "cli_args": {"persona": persona, "query": q},
            "produces": "memory_profile",
            "depends_on": [],
            "status": "pending",
        },
        {
            "step": 1,
            "title": "Selecionar categorias prioritárias da memória",
            "tool": "reasoner",
            "description": "Escolhe categorias mais adequadas para o objetivo e define foco temático",
            "cli_args": {
                "persona": persona,
                "question": (
                    "Analise o perfil de memória abaixo e selecione de 4 a 6 categorias prioritárias para uma palestra. "
                    "Para cada categoria, explique por que ela é adequada ao objetivo e sugira 2 termos de busca curtos. "
                    "Retorne em markdown com seções claras. Perfil: {memory_profile_prompt}. Pedido do usuário: " + goal
                ),
            },
            "produces": "selected_categories",
            "depends_on": [0],
            "status": "pending",
        },
        {
            "step": 2,
            "title": "Aprofundar pesquisa na memória com base nas categorias",
            "tool": "reasoner",
            "description": "Executa buscas adicionais orientadas pelas categorias selecionadas e coleta evidências",
            "cli_args": {
                "persona": persona,
                "question": (
                    "Usando as categorias priorizadas abaixo, faça buscas iterativas na memória e monte um dossiê em markdown "
                    "com evidências por categoria (trechos, ideias centrais, conexões). "
                    "Inclua lacunas e possíveis pontes entre temas. Categorias: {selected_categories}. Pedido: " + goal
                ),
            },
            "produces": "category_research_notes",
            "depends_on": [1],
            "status": "pending",
        },
        {
            "step": 3,
            "title": "Montar estrutura detalhada da palestra",
            "tool": "reasoner",
            "description": "Gera roteiro completo com tempo por bloco, transições e objetivos de cada seção",
            "cli_args": {
                "persona": persona,
                "question": (
                    f"Com base nas notas de pesquisa a seguir, monte a arquitetura de uma palestra de {minutes} minutos: "
                    "abertura, desenvolvimento em blocos, aplicações práticas, fechamento e chamada à ação. "
                    "Distribua tempo por seção e justifique os blocos com base na memória. "
                    "Evite formato de plano de evento/logística (não incluir orçamento, equipe, data/local ou produção). "
                    "Notas: {category_research_notes}. Pedido: " + goal
                ),
            },
            "produces": "talk_outline",
            "depends_on": [2],
            "status": "pending",
        },
        {
            "step": 4,
            "title": "Escrever versão completa da palestra em markdown",
            "tool": "reasoner",
            "description": "Redige a palestra final, integrada e pronta para uso, usando outline e evidências",
            "cli_args": {
                "persona": persona,
                "question": (
                    f"Escreva a palestra completa em markdown para aproximadamente {minutes} minutos, "
                    "em tom da persona, usando o roteiro e as evidências abaixo. "
                    "Requisitos: conteúdo contínuo (não lista de opções), títulos e subtítulos, "
                    "transições naturais, exemplos concretos, conclusão forte e aplicação prática final. "
                    "Não escreva plano de produção/evento; escreva texto de fala para apresentação. "
                    "Roteiro: {talk_outline}. Evidências: {category_research_notes}. Pedido: " + goal
                ),
            },
            "produces": "content_draft",
            "depends_on": [3],
            "status": "pending",
        },
    ]


def _build_atelier_lesson_plan_steps(goal: str, persona: str) -> list[dict[str, Any]]:
    q = ""
    g = (goal or "").lower()
    if "sobre " in g:
        q = (goal.split("sobre", 1)[1] or "").strip()
    days = _extract_lesson_days(goal, default=7)
    return [
        {
            "step": 0,
            "title": f"Mapear memória para plano de {days} dia(s)",
            "tool": "memory_profile",
            "description": "Levanta categorias e exemplos para estruturar o plano de aula em dias",
            "cli_args": {"persona": persona, "query": q},
            "produces": "memory_profile",
            "depends_on": [],
            "status": "pending",
        },
        {
            "step": 1,
            "title": f"Gerar plano de aula de {days} dia(s)",
            "tool": "reasoner",
            "description": "Cria um plano diário com objetivos, conteúdo e prática para cada dia",
            "cli_args": {
                "persona": persona,
                "question": (
                    f"Com base no perfil da memória abaixo, gere um plano de aula de {days} dias, "
                    "com objetivo do dia, conteúdo-chave, atividade prática e oração/aplicação por dia: "
                    "{memory_profile_prompt}. Pedido do usuário: " + goal
                ),
            },
            "produces": "content_draft",
            "depends_on": [0],
            "status": "pending",
        },
    ]


def _build_steps_for_named_pipeline(pipeline_name: str, goal: str, persona: str, edit_mode: str = "hybrid") -> list[dict[str, Any]]:
    """Build non-ingest steps from a known pipeline name."""
    if pipeline_name == "atelier_talk_from_memory":
        return _build_atelier_talk_steps(goal, persona)
    if pipeline_name == "atelier_lesson_plan_from_memory":
        return _build_atelier_lesson_plan_steps(goal, persona)
    if pipeline_name == "atelier_memory_overview":
        return _build_atelier_memory_overview_steps(goal, persona)
    if pipeline_name == "atelier_content_refinement":
        return _build_atelier_refinement_steps(goal, persona, edit_mode=edit_mode)
    if pipeline_name == "atelier_content_generation":
        return _build_atelier_default_steps(goal, persona)
    return []


def _pipeline_options_for_room(room: str, goal: str) -> list[dict[str, str]]:
    """Return likely pipeline options for human selection when planner is uncertain."""
    options: list[str]
    if room == "atelie":
        if _is_atelier_refinement_goal(goal):
            options = ["atelier_content_refinement", "atelier_content_generation", "atelier_talk_from_memory", "atelier_lesson_plan_from_memory", "atelier_memory_overview"]
        elif _is_atelier_lesson_plan_goal(goal):
            options = ["atelier_lesson_plan_from_memory", "atelier_talk_from_memory", "atelier_content_generation", "atelier_memory_overview"]
        elif _is_atelier_talk_goal(goal):
            options = ["atelier_talk_from_memory", "atelier_lesson_plan_from_memory", "atelier_content_generation", "atelier_memory_overview"]
        elif _is_memory_overview_goal(goal):
            options = ["atelier_memory_overview", "atelier_content_generation", "atelier_talk_from_memory", "atelier_lesson_plan_from_memory"]
        else:
            options = ["atelier_content_generation", "atelier_lesson_plan_from_memory", "atelier_talk_from_memory", "atelier_memory_overview"]
    elif room == "sala_de_aula":
        options = ["local_media_ingest", "media_url_ingest", "local_document_ingest", "webpage_ingest"]
    else:
        options = []

    out: list[dict[str, str]] = []
    for name in options:
        p = PIPELINE_COLLECTION.get(name)
        if not p:
            continue
        out.append({
            "name": name,
            "label": str(p.get("label", name)),
            "description": str(p.get("description", "")),
        })
    return out


def _resolve_pipeline_choice(text: str, options: list[str]) -> str | None:
    """Resolve pipeline selection from free text: by name or ordinal number."""
    msg = (text or "").strip().lower()
    if not msg or not options:
        return None

    for name in options:
        if name.lower() in msg:
            return name

    m = re.search(r"\b(\d{1,2})\b", msg)
    if m:
        idx = int(m.group(1)) - 1
        if 0 <= idx < len(options):
            return options[idx]
    return None


def _estimate_planning_confidence(
    goal: str,
    room: str,
    default_pipeline_name: str,
    steps: list[dict[str, Any]],
    clarifications_needed: list[str],
) -> tuple[str, str]:
    """Estimate confidence for routing/plan quality using deterministic rules."""
    if default_pipeline_name in {"atelier_talk_from_memory", "atelier_lesson_plan_from_memory", "atelier_memory_overview", "atelier_content_refinement"} and len(steps) >= 2:
        return "high", "canonical_pipeline_match"

    if not steps:
        return "low", "empty_plan"

    if clarifications_needed:
        return "low", "needs_clarification"

    if room == "atelie" and _is_atelier_generation_goal(goal) and len(steps) >= 1:
        return "medium", "creative_goal_with_steps"

    return "medium", "default"


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

_PLAN_SYSTEM = """\
Voce e um agente de planejamento avancado que usa a metodologia Plan-and-Solve+.

Seu trabalho:
1. Entender completamente o objetivo do usuario
2. Verificar quais informacoes estao disponiveis (memoria, fontes, context)
3. Identificar o que falta e se deve perguntar ao usuario
4. Montar um plano detalhado com steps ordenados e dependencias claras
5. NUNCA criar uma tool com coder se ja existe uma tool equivalente no catalogo

REGRAS DE SELECAO DE TOOLS:
- Arquivos locais (mp3, wav, pdf, txt) sem URL → SEMPRE use "uploader" primeiro, depois "transcriber" (para audio) ou "formatter" (para texto/pdf)
- URLs (YouTube, SoundCloud, web) → use "downloader" primeiro
- Para transcrever qualquer audio (mp3, wav, m4a, ogg) → use "transcriber" (ja existe, NAO use coder para isso)
- Para formatar texto bruto em markdown → use "formatter"
- Para indexar no ChromaDB → use "ingestor"
- Use "coder" APENAS se nenhuma tool do catalogo resolve o problema
- Pipeline tipico para audio local: uploader → transcriber → formatter → interpreter → ingestor
- Pipeline tipico para URL de audio: downloader → transcriber → formatter → interpreter → ingestor
- Se o context trouxer uma pipeline default/base, trate-a como esqueleto obrigatorio: voce pode complementar ou editar detalhes dos steps, mas nao deve remover steps essenciais de ingestao sem motivo tecnico claro

Colecao de pipelines canonicas do sistema:
{pipeline_collection}

Retorne SOMENTE um JSON valido neste formato:
{
  "reasoning": "raciocinio detalhado passo a passo",
  "clarifications_needed": ["pergunta 1", "pergunta 2"],
  "state": "planning | standby | running",
  "steps": [
    {
      "step": 0,
      "title": "Titulo legivel para o usuario",
      "tool": "nome_da_tool",
      "description": "o que este step faz",
      "cli_args": {"chave": "valor"},
      "produces": "o que este step produz",
      "depends_on": [],
      "status": "pending"
    }
  ]
}

- Se precisar de informacao do usuario antes de comecar (ex: nao sabe os arquivos): state="standby", clarifications_needed nao vazio
- Se puder comecar imediatamente: state="running", clarifications_needed=[]
- Use tool="coder" SOMENTE se a tool necessaria realmente nao existir no catalogo
- SEJA ESPECIFICO nos cli_args. Se o usuario deu uma URL, ela DEVE aparecer nos cli_args da tool correspondente (ex: --url no downloader ou source_classifier).
- NUNCA deixe cli_args vazios para ferramentas que exigem entrada (downloader, source_classifier, uploader, transcriber).
- Arquivos locais enviados pelo usuario ficam em: data/uploads/<persona>/<nome_do_arquivo>
- Se o caminho real do arquivo for conhecido no context, use-o em cli_args (nao use <placeholders>)
- Se o caminho nao for conhecido ainda, use state="standby" para aguardar o usuario enviar o arquivo
- Fontes detectadas pelo sistema aparecem no Contexto. Use-as!

REGRAS POR AMBIENTE (context.room):
- sala_de_aula: SOMENTE tools de ingestao (uploader, transcriber, formatter, interpreter, ingestor, downloader, source_classifier). NAO use coder, search, chat.
- atelie: NUNCA use uploader/ingestor/transcriber/formatter/persona_memory_sync para ingestao. Use reasoner, memory_profile, coder, interpreter, source_classifier para criacao e assistencia.
- sala_de_debates: Crie planos de debate com multiplas personas. Pode usar qualquer tool de consulta mas NAO ingestao.
- Se context.room nao estiver definido, siga o comportamento padrao.
"""


_REFLECT_SYSTEM = """\
Voce e um agente ReAct (Reason-Act-Observe). Apos a execucao de um step,
decida o que fazer a seguir.

Retorne SOMENTE um JSON:
{
  "action": "continue | inject | ask | done",
  "reasoning": "por que esta acao",
  "new_steps": [],
  "question": ""
}

- continue: prosseguir para o proximo step normalmente
- inject: inserir novos steps antes dos restantes (new_steps preenchido com steps validos do catalogo)
- ask: pausar e perguntar algo ao usuario (question preenchido)
- done: objetivo atingido, nao ha mais steps necessarios

REGRAS CRITICAS:
1. Se o resultado tiver "error" com "nao encontrada" ou "not found" → retorne ask com a descricao do problema. NUNCA injete tools que nao existem.
2. Se o resultado tiver CLI usage/args error ("error: the following arguments are required") → retorne ask explicando que os argumentos estao incorretos.
3. NAO invente ferramentas como debugger, dev_env_checker, dependency_installer — elas NAO existem.
4. Injete novos steps SOMENTE com tools reais: uploader, transcriber, formatter, interpreter, persona_memory_sync, ingestor, downloader, source_classifier, memory_profile, reasoner, coder.
5. Erros em steps anteriores NAO devem ser corrigidos injetando mais steps — use ask para informar o usuario.
6. Se os steps restantes ja cobrem o pipeline necessario (ex: transcriber, formatter, interpreter, ingestor ja existem), retorne continue. NAO injete steps redundantes.
7. Prefira sempre continue. Injete SOMENTE se realmente falta um step critico que nao existe nos steps restantes.
"""


# ---------------------------------------------------------------------------
# API publica
# ---------------------------------------------------------------------------

def initial_plan(
    goal: str,
    persona: str,
    context: dict[str, Any],
    catalog: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """Gera o plano inicial para um objetivo.

    Retorna o plano completo com plan_id, steps e estado inicial.
    Se clarifications_needed, estado sera 'standby'.
    """
    sys.path.insert(0, str(_root() / "tools"))
    from tool_registry import catalog_as_prompt_block

    catalog_block = catalog_as_prompt_block(catalog) if catalog else "(nenhuma tool disponivel)"
    pipeline_block = pipeline_collection_as_prompt_block()
    catalog_tools = {_normalize_tool_name(str(t.get("name", ""))) for t in catalog}
    room = str(context.get("room", ""))
    context_block = json.dumps(context, ensure_ascii=False, indent=2)
    default_steps: list[dict[str, Any]] = []
    default_pipeline_name = ""

    # Debate: gera fluxo estruturado e pergunta pelas questões no início se faltarem.
    if room == "sala_de_debates":
        plan_id = _gen_plan_id()
        debate_personas = [p for p in (context.get("debate_personas") or []) if isinstance(p, str) and p.strip()][:3]
        if persona and persona not in debate_personas:
            debate_personas.append(persona)
        if len(debate_personas) < 2:
            debate_personas = [persona, "proadi-susi"] if persona != "proadi-susi" else [persona, "romano"]

        topic = _extract_debate_topic(goal)
        topology = str(context.get("debate_topology") or "all_to_all")
        rounds = max(1, min(int(context.get("debate_rounds") or 3), 10))
        reply_depth = max(0, int(context.get("debate_reply_depth") or 1))
        if len(debate_personas) >= 3:
            reply_depth = min(reply_depth, 1)
        else:
            reply_depth = min(reply_depth, 2)

        questions = _parse_debate_questions(str(context.get("debate_questions_text") or ""))
        metadata = {
            "room": "sala_de_debates",
            "topic": topic,
            "debate_personas": debate_personas,
            "debate_topology": topology,
            "debate_rounds": rounds,
            "debate_reply_depth": reply_depth,
            "debate_questions": questions,
        }

        if len(questions) < rounds:
            missing = rounds - len(questions)
            questions_hint = "Informe uma pergunta por linha."
            clarifs = [
                f"Defina as {rounds} perguntas iniciais do debate ({missing} ainda faltando). {questions_hint}",
            ]
            return {
                "plan_id": plan_id,
                "goal": goal,
                "persona": persona,
                "state": "standby",
                "reasoning": "Debate precisa das perguntas iniciais para montar as rodadas.",
                "clarifications_needed": clarifs,
                "steps": [],
                "metadata": metadata,
                "created": datetime.now().isoformat(),
            }

        questions = questions[:rounds]
        metadata["debate_questions"] = questions
        steps = _build_debate_steps(plan_id, topic, debate_personas, questions, topology, reply_depth, allow_web="1")
        log(f"plano de debate dinamico: {plan_id} personas={debate_personas} rounds={len(questions)}")
        return {
            "plan_id": plan_id,
            "goal": goal,
            "persona": persona,
            "state": "running",
            "reasoning": "Fluxo de debate estruturado com etapas explícitas por rodada.",
            "clarifications_needed": [],
            "steps": steps,
            "metadata": metadata,
            "created": datetime.now().isoformat(),
        }

    # Guard rail universal: para pedido de panorama geral da memória,
    # aplica pipe padrão de perfil de categorias + síntese (independente da sala atual).
    if _is_memory_overview_goal(goal):
        default_steps = _build_atelier_memory_overview_steps(goal, persona)
        default_pipeline_name = "atelier_memory_overview"
        context = dict(context)
        context["default_pipeline"] = default_steps
        context["default_pipeline_name"] = default_pipeline_name
        context["default_pipeline_reason"] = (
            "Pedido de resumo geral da memória; usar pipe-base de perfil de categorias + síntese final."
        )
        context_block = json.dumps(context, ensure_ascii=False, indent=2)
        log("pipe-base de panorama geral de memória aplicada")

    # Guard rail: no Ateliê, para refinamento contínuo do markdown atual,
    # usa o rascunho ativo como contexto de edição.
    elif room == "atelie" and _is_atelier_refinement_goal(goal) and str(context.get("atelier_draft_excerpt", "")).strip():
        _draft = str(context.get("atelier_draft_excerpt", ""))
        _edit_mode = str(context.get("atelier_edit_mode", "hybrid"))
        default_steps = _build_atelier_refinement_steps(goal, persona, draft_text=_draft, edit_mode=_edit_mode)
        default_pipeline_name = "atelier_content_refinement"
        context = dict(context)
        context["default_pipeline"] = default_steps
        context["default_pipeline_name"] = default_pipeline_name
        context["default_pipeline_reason"] = (
            "Pedido de refinamento no Ateliê com rascunho ativo; usar pipe-base de edição contínua."
        )
        context["atelier_edit_mode"] = _edit_mode
        context_block = json.dumps(context, ensure_ascii=False, indent=2)
        log("pipe-base de refinamento contínuo no ateliê aplicada")

    # Guard rail: no Ateliê, para palestras/aulas baseadas em memória,
    # aplica pipe específica com perfil + síntese em tom da persona.
    elif room == "atelie" and _is_atelier_talk_goal(goal):
        default_steps = _build_atelier_talk_steps(goal, persona)
        default_pipeline_name = "atelier_talk_from_memory"
        context = dict(context)
        context["default_pipeline"] = default_steps
        context["default_pipeline_name"] = default_pipeline_name
        context["default_pipeline_reason"] = (
            "Pedido de palestra/aula no Ateliê; usar pipe-base de perfil de memória + reasoner."
        )
        context_block = json.dumps(context, ensure_ascii=False, indent=2)
        log("pipe-base de palestra no ateliê aplicada")

    # Guard rail: no Ateliê, para pedido de plano de aula em N dias,
    # aplica pipe específica de perfil + reasoner com estrutura dia a dia.
    elif room == "atelie" and _is_atelier_lesson_plan_goal(goal):
        default_steps = _build_atelier_lesson_plan_steps(goal, persona)
        default_pipeline_name = "atelier_lesson_plan_from_memory"
        context = dict(context)
        context["default_pipeline"] = default_steps
        context["default_pipeline_name"] = default_pipeline_name
        context["default_pipeline_reason"] = (
            "Pedido de plano de aula no Ateliê; usar pipe-base de perfil de memória + reasoner com cronograma diário."
        )
        context_block = json.dumps(context, ensure_ascii=False, indent=2)
        log("pipe-base de plano de aula no ateliê aplicada")

    # Guard rail: no Ateliê, para pedidos de criação/refino de conteúdo,
    # aplica pipe padrão sem ingestão (pode ser complementada pelo planner).
    elif room == "atelie" and _is_atelier_generation_goal(goal):
        default_steps = _build_atelier_default_steps(goal, persona)
        default_pipeline_name = "atelier_content_generation"
        context = dict(context)
        context["default_pipeline"] = default_steps
        context["default_pipeline_name"] = default_pipeline_name
        context["default_pipeline_reason"] = (
            "Pedido criativo no Ateliê; usar pipe-base de geração sem ingestão."
        )
        context_block = json.dumps(context, ensure_ascii=False, indent=2)
        log("pipe-base do ateliê aplicada para geração de conteúdo")

    # Guard rail: em Sala de Aula, para URL de mídia ou arquivo de áudio/vídeo,
    # forçamos pipeline default completo para evitar planos incompletos.
    if room == "sala_de_aula":
        candidates = _extract_candidate_sources(goal, context)
        media_sources = [s for s in candidates if infer_pipeline_name_from_source(s) in {"media_url_ingest", "local_media_ingest"}]
        if media_sources:
            src = media_sources[0]
            pipeline_name = infer_pipeline_name_from_source(src)
            if pipeline_name:
                default_steps = build_ingest_steps_for_pipeline(pipeline_name, src, persona, start_step=0)
                default_pipeline_name = pipeline_name
            context = dict(context)
            context["default_pipeline"] = default_steps
            context["default_pipeline_name"] = pipeline_name
            context["default_pipeline_reason"] = (
                "Fonte de mídia detectada em Sala de Aula; usar pipe-base de ingestão completa."
            )
            context_block = json.dumps(context, ensure_ascii=False, indent=2)
            log(f"pipe-base de ingestao aplicada para fonte de mídia: {src[:120]}")

    user_msg = (
        f"## Objetivo\n{goal}\n\n"
        f"## Persona ativa\n{persona}\n\n"
        f"## Contexto disponivel\n{context_block}\n\n"
        f"## Colecao de pipelines canonicas\n{pipeline_block}\n\n"
        f"## Ferramentas disponiveis\n{catalog_block}\n\n"
        "Monte o plano de execucao. Raciocine antes de decidir."
    )

    log(f"planejando: '{goal[:80]}' (persona={persona})")
    _use_reasoning = "gemma" in str(cfg.get("ollama_planner_model", "")).lower() or "gemma" in str(cfg.get("ollama_model", "")).lower()
    _reasoning_success = False
    
    if _use_reasoning:
        try:
            from reasoning_planner import multi_round_plan
            parsed = multi_round_plan(
                goal=goal, persona=persona, context=context,
                catalog=catalog, pipeline_collection=PIPELINE_COLLECTION,
                cfg=cfg, progress_cb=lambda msg: log(msg)
            )
            _reasoning_success = True
        except Exception as exc:
            log(f"reasoning_planner falhou ({exc}), caindo no planner simples")
            _reasoning_success = False

    if not _reasoning_success:
        try:
            raw = _call_llm([
                {"role": "system", "content": _PLAN_SYSTEM},
                {"role": "user", "content": user_msg},
            ], cfg, MAX_TOKENS_PLAN)
            parsed = _extract_json(raw)
            if not parsed:
                log(f"JSON invalido do LLM (initial_plan). Raw response:\n{raw[:2000]}")
                raise ValueError("LLM nao retornou JSON valido")
    except Exception as exc:
        log(f"LLM falhou ({exc}), usando plano minimo")
        parsed = {
            "reasoning": f"Fallback: {exc}",
            "clarifications_needed": [],
            "state": "running",
            "steps": [],
        }

    plan_id = _gen_plan_id()
    candidates = _extract_candidate_sources(goal, context)
    
    steps = _sanitize_planned_steps(
        parsed.get("steps", []),
        allowed_tools=catalog_tools,
        room=room,
        goal=goal,
        persona=persona,
    )

    # Injeção automática de fontes se o LLM falhar em preencher cli_args em steps críticos
    if candidates:
        for s in steps:
            t = s.get("tool", "")
            args = s.get("cli_args", {})
            if t == "source_classifier" and not args.get("urls") and not args.get("files"):
                urls = [c for c in candidates if c.startswith("http")]
                files = [c for c in candidates if not c.startswith("http")]
                if urls: s.setdefault("cli_args", {})["urls"] = urls
                if files: s.setdefault("cli_args", {})["files"] = files
                log(f"injeção manual de fontes no step {t}")
            elif t == "downloader" and not args.get("url"):
                urls = [c for c in candidates if c.startswith("http")]
                if urls: s.setdefault("cli_args", {})["url"] = urls[0]
                log(f"injeção manual de fonte no step {t}")

    _atelier_canonical = {"atelier_talk_from_memory", "atelier_lesson_plan_from_memory", "atelier_memory_overview", "atelier_content_refinement"}
    if default_steps:
        if default_pipeline_name in _atelier_canonical:
            # No Ateliê canônico, preserva a pipe detalhada definida pelo sistema.
            # O LLM atua criativamente na execução (reasoner), não sobrescrevendo os prompts dos steps.
            steps = [dict(s) for s in default_steps]
            for _i, _s in enumerate(steps):
                _s["step"] = _i
                _s.setdefault("status", "pending")
                _deps = _s.get("depends_on", [])
                if isinstance(_deps, list):
                    _s["depends_on"] = [d for d in _deps if isinstance(d, int) and d < _i]
                else:
                    _s["depends_on"] = []
            log(f"pipe-base canônica do ateliê preservada: {len(steps)} step(s)")
        else:
            steps = _merge_default_pipeline_with_planned(default_steps, steps)
            log(f"pipe-base mesclada com planner: {len(default_steps)} step(s) base, {len(steps)} no total")

    # Para pipes canônicas do Ateliê, evita "vazamento" de tools extras injetadas pelo LLM
    # que não fazem parte do núcleo criativo (ex.: source_classifier sem args úteis).
    if default_pipeline_name in _atelier_canonical:
        _allowed_core = {"memory_profile", "reasoner", "context_note"}
        _before = len(steps)
        steps = [s for s in steps if _normalize_tool_name(str(s.get("tool", ""))) in _allowed_core]
        if len(steps) != _before:
            log(f"pipes extras removidas na canonical do ateliê: {_before - len(steps)} step(s)")
        for _i, _s in enumerate(steps):
            _s["step"] = _i
            _s.setdefault("status", "pending")
            _deps = _s.get("depends_on", [])
            if isinstance(_deps, list):
                _s["depends_on"] = [d for d in _deps if isinstance(d, int) and d < _i]
            else:
                _s["depends_on"] = []

    _state = parsed.get("state", "running")
    _clarifs = parsed.get("clarifications_needed", [])

    # Quando já temos pipe canônica forte para o objetivo, não pausar por clarificação genérica.
    if default_pipeline_name in _atelier_canonical and steps and _clarifs:
        log("clarificações ignoradas: pipe canônica forte disponível")
        _clarifs = []

    confidence_level, confidence_reason = _estimate_planning_confidence(
        goal=goal,
        room=room,
        default_pipeline_name=default_pipeline_name,
        steps=steps,
        clarifications_needed=_clarifs,
    )

    suggested_pipeline = default_pipeline_name
    if not suggested_pipeline and steps:
        first_tool = str(steps[0].get("tool", ""))
        if first_tool in {"memory_profile", "reasoner"}:
            suggested_pipeline = "atelier_content_generation"
        elif first_tool in {"uploader", "downloader"}:
            suggested_pipeline = "media_url_ingest"

    options = _pipeline_options_for_room(room, goal)
    option_names = [o["name"] for o in options]

    metadata: dict[str, Any] = {
        "room": room,
        "default_pipeline_name": default_pipeline_name,
        "atelier_edit_mode": str(context.get("atelier_edit_mode", "")) if room == "atelie" else "",
        "confidence": confidence_level,
        "confidence_reason": confidence_reason,
        "suggested_pipeline": suggested_pipeline,
        "pipeline_options": option_names,
    }

    # Human-in-the-middle: só abre seleção quando confiança for baixa.
    if confidence_level == "low" and option_names:
        if (not steps) or (_clarifs and not default_pipeline_name):
            selection_help = [
                "Não ficou claro qual pipe usar. Escolha uma opção e responda: `usar pipe <nome>` ou `opção <número>`."
            ]
            for i, opt in enumerate(options, start=1):
                selection_help.append(f"{i}. {opt['name']} — {opt['description']}")
            _clarifs = selection_help
            _state = "standby"

    # Se houver perguntas pendentes, o estado precisa ser standby.
    # Sem pendências e com steps executáveis, evita permanecer em standby indevidamente.
    if _clarifs:
        _state = "standby"
    elif steps and _state == "standby":
        _state = "running"
    log(f"plano gerado: {plan_id} state={_state} steps={len(steps)} clarifications={len(_clarifs)}")
    for i, s in enumerate(steps):
        log(f"  step[{i}] tool={s.get('tool','?')} title={s.get('title','')[:50]}")
    if _clarifs:
        for q in _clarifs:
            log(f"  clarification: {q[:100]}")

    return {
        "plan_id": plan_id,
        "goal": goal,
        "persona": persona,
        "state": _state,
        "reasoning": parsed.get("reasoning", "") or context.get("default_pipeline_reason", ""),
        "clarifications_needed": _clarifs,
        "steps": steps,
        "metadata": metadata,
        "sources_received": [{"source": c, "type": "auto"} for c in (candidates if 'candidates' in locals() else [])],
        "created": datetime.now().isoformat(),
    }


def reflect(
    step_result: dict[str, Any],
    remaining_steps: list[dict[str, Any]],
    goal: str,
    cfg: dict[str, Any],
    execution_context: dict[str, Any] | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Loop ReAct: decide o que fazer apos cada step.

    Retorna: {action: continue|inject|ask|done, new_steps, question, reasoning}
    """
    _step_result_compact = _shrink_for_reflect(step_result)
    _remaining_compact = [
        {
            "step": s.get("step"),
            "title": s.get("title", ""),
            "tool": s.get("tool", ""),
            "status": s.get("status", "pending"),
            "depends_on": s.get("depends_on", []),
        }
        for s in (remaining_steps or [])[:6]
    ]
    user_msg = (
        f"## Objetivo original\n{goal}\n\n"
        f"## Resultado do ultimo step\n{json.dumps(_step_result_compact, ensure_ascii=False, indent=2)}\n\n"
        f"## Steps restantes ({len(remaining_steps)})\n"
        f"{json.dumps(_remaining_compact, ensure_ascii=False, indent=2)}\n\n"
        "Decida: continuar, injetar novos steps, perguntar ao usuario, ou finalizar."
    )
    if execution_context:
        _exec_ctx_compact = _shrink_for_reflect(execution_context)
        user_msg += (
            "\n\n## Contexto de execução acumulado\n"
            + json.dumps(_exec_ctx_compact, ensure_ascii=False, indent=2)
        )
    try:
        raw = _call_llm([
            {"role": "system", "content": _REFLECT_SYSTEM},
            {"role": "user", "content": user_msg},
        ], cfg, MAX_TOKENS_REFLECT)
        parsed = _extract_json(raw)
        if not parsed:
            # Tenta recuperar action/reasoning de JSON truncado
            import re as _re
            _action_m = _re.search(r'"action"\s*:\s*"(\w+)"', raw)
            _reason_m = _re.search(r'"reasoning"\s*:\s*"([^"]{0,300})', raw)
            if _action_m:
                _action = _action_m.group(1)
                # inject truncado → tratar como continue (new_steps incompleto)
                if _action == "inject":
                    log(f"reflect: JSON truncado (inject), convertendo em continue para evitar steps incompletos")
                    _action = "continue"
                parsed = {
                    "action": _action,
                    "reasoning": _reason_m.group(1) if _reason_m else "JSON truncado",
                    "new_steps": [], "question": "",
                }
                log(f"reflect: JSON truncado mas recuperado: action={_action}")
            else:
                log(f"JSON invalido do LLM (reflect). Raw response:\n{raw[:1000]}")
                raise ValueError("JSON invalido")
    except Exception as exc:
        log(f"reflect LLM falhou ({exc}), continuando")
        parsed = {"action": "continue", "reasoning": str(exc), "new_steps": [], "question": ""}

    if progress_cb:
        progress_cb(f"[reflect] {parsed.get('action','?')}: {parsed.get('reasoning','')[:80]}")
    return parsed


def resume_plan(
    plan_id: str,
    persona: str,
    sources: list[dict[str, Any]],
    context_note: str,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """Retoma um plano em standby injetando steps de ingestao para as novas fontes."""
    sys.path.insert(0, str(_root() / "tools"))
    from plan_store import load_plan, update_plan_state

    plan = load_plan(plan_id, persona)
    if plan.get("state") not in {"standby", "planning"}:
        raise ValueError(f"Plano nao esta em standby: state={plan.get('state')}")

    metadata = plan.get("metadata", {}) or {}
    if metadata.get("room") == "sala_de_debates":
        existing_questions = list(metadata.get("debate_questions") or [])
        if context_note:
            for q in _parse_debate_questions(context_note):
                if q not in existing_questions:
                    existing_questions.append(q)
        rounds = max(1, min(int(metadata.get("debate_rounds") or 3), 10))
        if len(existing_questions) < rounds:
            missing = rounds - len(existing_questions)
            question = f"Ainda faltam {missing} pergunta(s) para iniciar o debate. Informe uma por linha."
            updated = update_plan_state(plan_id, persona, "standby", pending_reason=question, sources_received=sources)
            import yaml
            plan_file = _root() / "data" / "plans" / persona / f"{plan_id}.yaml"
            updated_data = yaml.safe_load(plan_file.read_text(encoding="utf-8")) or {}
            updated_data.setdefault("metadata", {})["debate_questions"] = existing_questions
            plan_file.write_text(
                yaml.dump(updated_data, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            return updated_data

        metadata["debate_questions"] = existing_questions[:rounds]
        steps = _build_debate_steps(
            plan_id,
            str(metadata.get("topic") or plan.get("goal") or "Debate"),
            list(metadata.get("debate_personas") or [persona]),
            metadata["debate_questions"],
            str(metadata.get("debate_topology") or "all_to_all"),
            int(metadata.get("debate_reply_depth") or 1),
            allow_web="1",
        )
        updated = update_plan_state(plan_id, persona, "resuming", sources_received=sources)
        import yaml
        plan_file = _root() / "data" / "plans" / persona / f"{plan_id}.yaml"
        updated_data = yaml.safe_load(plan_file.read_text(encoding="utf-8")) or {}
        updated_data["steps"] = steps
        updated_data["state"] = "resuming"
        updated_data["sources_received"] = sources
        updated_data["pending_reason"] = ""
        updated_data["metadata"] = metadata
        plan_file.write_text(
            yaml.dump(updated_data, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        log(f"plano de debate retomado: {plan_id}, steps={len(steps)}")
        return updated_data

    # Human-in-the-middle: seleção de pipe quando plano ficou em standby por incerteza.
    pipeline_options = [str(x) for x in (metadata.get("pipeline_options") or []) if str(x).strip()]
    if pipeline_options and not sources and context_note:
        selected = _resolve_pipeline_choice(context_note, pipeline_options)
        if not selected:
            # No Ateliê, texto livre de refinamento deve replanejar automaticamente
            # usando a pipe canônica sugerida, sem bloquear por seleção manual.
            if metadata.get("room") == "atelie":
                selected = str(
                    metadata.get("selected_pipeline")
                    or metadata.get("suggested_pipeline")
                    or metadata.get("default_pipeline_name")
                    or ""
                ).strip()
            else:
                options_text = "\n".join(f"{i}. {name}" for i, name in enumerate(pipeline_options, start=1))
                question = (
                    "Escolha a pipe para continuar. Responda com `usar pipe <nome>` ou `opção <número>`:\n"
                    + options_text
                )
                updated = update_plan_state(plan_id, persona, "standby", pending_reason=question, sources_received=sources)
                import yaml
                plan_file = _root() / "data" / "plans" / persona / f"{plan_id}.yaml"
                updated_data = yaml.safe_load(plan_file.read_text(encoding="utf-8")) or {}
                updated_data["pending_reason"] = question
                plan_file.write_text(
                    yaml.dump(updated_data, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
                    encoding="utf-8",
                )
                return updated_data

        _base_goal = str(plan.get("goal") or "")
        _goal_for_steps = _base_goal
        if metadata.get("room") == "atelie" and context_note:
            _goal_for_steps = (_base_goal + "\n\nDiretrizes adicionais do usuário: " + context_note).strip()

        selected_steps = _build_steps_for_named_pipeline(
            selected,
            _goal_for_steps,
            persona,
            edit_mode=str(metadata.get("atelier_edit_mode", "hybrid")),
        )
        if selected_steps:
            updated = update_plan_state(plan_id, persona, "resuming", sources_received=sources)
            import yaml
            plan_file = _root() / "data" / "plans" / persona / f"{plan_id}.yaml"
            updated_data = yaml.safe_load(plan_file.read_text(encoding="utf-8")) or {}
            if _goal_for_steps != _base_goal:
                updated_data["goal"] = _goal_for_steps
            updated_data["steps"] = selected_steps
            updated_data["state"] = "resuming"
            updated_data["sources_received"] = sources
            updated_data["pending_reason"] = ""
            updated_data.setdefault("metadata", {})["selected_pipeline"] = selected
            if context_note:
                updated_data.setdefault("metadata", {})["last_resume_note"] = context_note
            updated_data.setdefault("metadata", {})["pipeline_options"] = []
            plan_file.write_text(
                yaml.dump(updated_data, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            log(f"plano retomado por seleção humana de pipe: {plan_id}, pipeline={selected}")
            return updated_data

    # Só tratamos como "nova fonte" quando não é context_note e há source real.
    real_sources = [
        s for s in (sources or [])
        if str((s or {}).get("type", "")).strip() != "context_note"
        and str((s or {}).get("source", "")).strip()
    ]

    # Retomada textual no Ateliê: aplica refinamento no objetivo e recompõe a pipe criativa
    # para incorporar as novas instruções do usuário (categorias, buscas extras, etc.).
    if not real_sources and metadata.get("room") == "atelie" and context_note:
        selected = str(metadata.get("selected_pipeline") or metadata.get("suggested_pipeline") or metadata.get("default_pipeline_name") or "atelier_content_generation")
        base_goal = str(plan.get("goal") or "")
        refined_goal = (base_goal + "\n\nDiretrizes adicionais do usuário: " + context_note).strip()
        selected_steps = _build_steps_for_named_pipeline(
            selected,
            refined_goal,
            persona,
            edit_mode=str(metadata.get("atelier_edit_mode", "hybrid")),
        )
        if not selected_steps and _is_atelier_talk_goal(refined_goal):
            selected_steps = _build_atelier_talk_steps(refined_goal, persona)
            selected = "atelier_talk_from_memory"
        if selected_steps:
            updated = update_plan_state(
                plan_id,
                persona,
                "resuming",
                pending_reason="",
                sources_received=sources,
            )
            import yaml
            plan_file = _root() / "data" / "plans" / persona / f"{plan_id}.yaml"
            updated_data = yaml.safe_load(plan_file.read_text(encoding="utf-8")) or {}
            updated_data["goal"] = refined_goal
            updated_data["steps"] = selected_steps
            updated_data["state"] = "resuming"
            updated_data["pending_reason"] = ""
            updated_data["sources_received"] = sources
            _meta = updated_data.setdefault("metadata", {})
            _meta["selected_pipeline"] = selected
            _meta["last_resume_note"] = context_note
            plan_file.write_text(
                yaml.dump(updated_data, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            log(f"plano retomado no ateliê com refinamento textual: {plan_id}, pipeline={selected}, steps={len(selected_steps)}")
            return updated_data

    # Retomada textual (ex.: "tenta novamente") fora do fluxo acima não deve reescrever a fila.
    # Apenas limpa pending_reason e volta para resuming, preservando o plano atual.
    if not real_sources:
        updated = update_plan_state(
            plan_id,
            persona,
            "resuming",
            pending_reason="",
            sources_received=sources,
        )
        import yaml
        plan_file = _root() / "data" / "plans" / persona / f"{plan_id}.yaml"
        updated_data = yaml.safe_load(plan_file.read_text(encoding="utf-8")) or {}
        updated_data["state"] = "resuming"
        updated_data["pending_reason"] = ""
        updated_data["sources_received"] = sources
        if context_note:
            updated_data.setdefault("metadata", {})["last_resume_note"] = context_note
        plan_file.write_text(
            yaml.dump(updated_data, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        log(f"plano retomado sem novas fontes: {plan_id}, mantendo {len(updated_data.get('steps', []))} step(s)")
        return updated_data

    # cli_args corretos para cada tool do pipeline de ingestao
    def _tool_cli_args(tool_name: str, source_path: str, persona: str) -> dict[str, Any]:
        """Retorna cli_args corretos para cada tool do pipeline."""
        m: dict[str, dict[str, Any]] = {
            "uploader":          {"file": source_path, "persona": persona, "type": "auto"},
            "transcriber":       {"input": "{downloaded_file}", "persona": persona},
            "formatter":         {"batch_id": "{batch_id}", "item_index": "0", "persona": persona},
            "interpreter":       {"file": "{md_file}", "batch_id": "{batch_id}", "item_index": "0", "persona": persona},
            "persona_memory_sync": {"persona": persona, "file": "{md_file}", "batch_id": "{batch_id}", "item_index": "0"},
            "ingestor":          {"file": "{md_file}", "collection": persona, "batch_id": "{batch_id}"},
            "downloader":        {"url": source_path, "persona": persona},
            "source_classifier": {"text": source_path},
        }
        return m.get(tool_name, {"source": source_path, "persona": persona})

    # Injeta steps de ingestao para cada fonte
    ingest_steps: list[dict[str, Any]] = []
    step_offset = 0
    _TOOL_LABELS: dict[str, str] = {
        "uploader": "Upload", "downloader": "Download",
        "transcriber": "Transcrever", "formatter": "Formatar",
        "interpreter": "Interpretar", "persona_memory_sync": "Memória da Persona", "ingestor": "Indexar",
        "source_classifier": "Classificar",
    }

    for src in real_sources:
        src_type = src.get("type", "")
        pipeline_hint = src.get("pipeline_hint", [])
        source_path = src.get("source", "")
        _fname = Path(source_path).name if source_path else "?"
        for tool_name in pipeline_hint:
            if tool_name.startswith("__"):
                continue  # placeholder de reclassificacao
            ingest_steps.append({
                "step": step_offset,
                "title": f"{_TOOL_LABELS.get(tool_name, tool_name)}: {_fname}",
                "tool": tool_name,
                "description": f"Processar fonte {src_type}",
                "cli_args": _tool_cli_args(tool_name, source_path, persona),
                "produces": "ingestao",
                "depends_on": [],
                "status": "pending",
                "source_ref": src,
            })
            step_offset += 1

    if context_note:
        ingest_steps.append({
            "step": step_offset,
            "title": "Registrar nota de contexto",
            "tool": "context_note",
            "description": "Adicionar nota do usuario ao contexto do plano",
            "cli_args": {"text": context_note},
            "produces": "context",
            "depends_on": [],
            "status": "pending",
        })

    # Tools que compõem o pipeline de ingestão — sempre substituídas pelos ingest_steps
    _PIPELINE_TOOLS = {
        "uploader", "downloader", "deduplicator", "vision_extractor", "transcriber",
        "content_classifier", "formatter", "interpreter", "persona_memory_sync",
        "ingestor", "semantic_validator", "context_note",
    }
    _INVALID_META_TOOLS = {"meta_planner", "meta_planner.py", "planner", "planner.py", "intent_parser", "tool_registry"}

    # Remove steps pendentes que fazem parte do pipeline de ingestão (são substituídos
    # pelos ingest_steps recém-injetados) e steps com placeholders não resolvidos
    import re as _re
    def _step_is_stale(s: dict) -> bool:
        if _normalize_tool_name(str(s.get("tool", ""))) in _INVALID_META_TOOLS:
            return True
        if s.get("tool") in _PIPELINE_TOOLS:
            return True
        # Mantém placeholders de contexto em {chave} para resolução no executor
        # (ex.: {memory_profile_prompt}); descarta apenas placeholders literais em <...>.
        return any(
            isinstance(v, str) and bool(_re.search(r"<[^>]+>", v))
            for v in s.get("cli_args", {}).values()
        )
    existing_steps = plan.get("steps", [])
    remaining = [
        s for s in existing_steps
        if s.get("status") == "done" or not _step_is_stale(s)
    ]
    remaining = [s for s in remaining if s.get("status") != "done"]  # só pending
    dropped = len([s for s in existing_steps if s.get("status") != "done"]) - len(remaining)
    if dropped:
        log(f"  descartados {dropped} step(s) de pipeline (substituidos pelos ingest_steps injetados)")
    for i, s in enumerate(remaining):
        s["step"] = step_offset + i

    new_steps = ingest_steps + remaining
    updated = update_plan_state(
        plan_id, persona, "resuming",
        sources_received=sources,
    )
    updated["steps"] = new_steps
    # Salva steps atualizados
    import yaml
    plan_file = _root() / "data" / "plans" / persona / f"{plan_id}.yaml"
    updated_data = yaml.safe_load(plan_file.read_text(encoding="utf-8")) or {}
    updated_data["steps"] = new_steps
    updated_data["state"] = "resuming"
    updated_data["sources_received"] = sources
    plan_file.write_text(
        yaml.dump(updated_data, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    log(f"plano retomado: {plan_id}, {len(ingest_steps)} steps de ingestao injetados, {len(remaining)} steps existentes remanescentes")
    for i, s in enumerate(new_steps):
        log(f"  step[{i}] tool={s.get('tool','?')} title={s.get('title','')[:50]}")
    return updated_data


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Meta Planner universal")
    p.add_argument("--goal", default="")
    p.add_argument("--persona", required=True)
    p.add_argument("--context-json", default="{}")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--plan-id", default="")
    p.add_argument("--sources-json", default="[]")
    p.add_argument("--context-note", default="")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()

    try:
        if args.resume:
            if not args.plan_id:
                emit_error("--plan-id obrigatorio com --resume")
            sources = json.loads(args.sources_json)
            result = resume_plan(args.plan_id, args.persona, sources, args.context_note, cfg)
            emit({"status": "done", "plan": result, "plan_id": args.plan_id})
        else:
            if not args.goal:
                emit_error("--goal obrigatorio")
            sys.path.insert(0, str(_root() / "tools"))
            from tool_registry import get_catalog
            catalog = get_catalog()
            context = json.loads(args.context_json)
            plan = initial_plan(args.goal, args.persona, context, catalog, cfg)
            if not args.dry_run:
                from plan_store import save_plan
                save_plan(
                    plan["plan_id"], args.persona, args.goal,
                    plan["steps"], state=plan["state"],
                    reasoning=plan.get("reasoning", ""),
                    pending_reason="; ".join(plan.get("clarifications_needed", [])),
                    metadata=plan.get("metadata", {}),
                )
            emit({"status": "done", "plan": plan, "plan_id": plan["plan_id"]})
    except Exception as exc:
        emit_error(str(exc))


if __name__ == "__main__":
    main()

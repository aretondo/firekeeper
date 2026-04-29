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
import argparse, json, os, re, sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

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
MAX_TOKENS_REFLECT = 1024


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
    return {
        "root": root,
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": (os.getenv("OLLAMA_PLANNER_MODEL")
                         or os.getenv("OLLAMA_MODEL", "llama3.1:8b")),
        "planner_timeout": int(os.getenv("PLANNER_TIMEOUT", "120")),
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
    timeout = cfg.get("planner_timeout") or int(os.getenv("PLANNER_TIMEOUT", "120"))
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


def _gen_plan_id() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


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
- Seja especifico nos cli_args usando os campos disponiveis no context
- Arquivos locais enviados pelo usuario ficam em: data/uploads/<persona>/<nome_do_arquivo>
- Se o caminho real do arquivo for conhecido no context, use-o em cli_args (nao use <placeholders>)
- Se o caminho nao for conhecido ainda, use state="standby" para aguardar o usuario enviar o arquivo

REGRAS POR AMBIENTE (context.room):
- sala_de_aula: SOMENTE tools de ingestao (uploader, transcriber, formatter, interpreter, ingestor, downloader, source_classifier). NAO use coder, search, chat.
- atelie: NUNCA use uploader/ingestor/transcriber para ingestao. Use coder, interpreter, source_classifier para criacao e assistencia.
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
4. Injete novos steps SOMENTE com tools reais: uploader, transcriber, formatter, interpreter, ingestor, downloader, source_classifier.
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
    context_block = json.dumps(context, ensure_ascii=False, indent=2)

    user_msg = (
        f"## Objetivo\n{goal}\n\n"
        f"## Persona ativa\n{persona}\n\n"
        f"## Contexto disponivel\n{context_block}\n\n"
        f"## Ferramentas disponiveis\n{catalog_block}\n\n"
        "Monte o plano de execucao. Raciocine antes de decidir."
    )

    log(f"planejando: '{goal[:80]}' (persona={persona})")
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
    steps = parsed.get("steps", [])
    # Garante campo status em cada step
    for i, s in enumerate(steps):
        s.setdefault("step", i)
        s.setdefault("status", "pending")
        s.setdefault("depends_on", [])

    _state = parsed.get("state", "running")
    _clarifs = parsed.get("clarifications_needed", [])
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
        "reasoning": parsed.get("reasoning", ""),
        "clarifications_needed": _clarifs,
        "steps": steps,
        "created": datetime.now().isoformat(),
    }


def reflect(
    step_result: dict[str, Any],
    remaining_steps: list[dict[str, Any]],
    goal: str,
    cfg: dict[str, Any],
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Loop ReAct: decide o que fazer apos cada step.

    Retorna: {action: continue|inject|ask|done, new_steps, question, reasoning}
    """
    user_msg = (
        f"## Objetivo original\n{goal}\n\n"
        f"## Resultado do ultimo step\n{json.dumps(step_result, ensure_ascii=False, indent=2)}\n\n"
        f"## Steps restantes ({len(remaining_steps)})\n"
        f"{json.dumps(remaining_steps, ensure_ascii=False, indent=2)}\n\n"
        "Decida: continuar, injetar novos steps, perguntar ao usuario, ou finalizar."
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

    # cli_args corretos para cada tool do pipeline de ingestao
    def _tool_cli_args(tool_name: str, source_path: str, persona: str) -> dict[str, Any]:
        """Retorna cli_args corretos para cada tool do pipeline."""
        m: dict[str, dict[str, Any]] = {
            "uploader":          {"file": source_path, "persona": persona, "type": "auto"},
            "transcriber":       {"input": "{downloaded_file}", "persona": persona},
            "formatter":         {"batch_id": "{batch_id}", "item_index": "0", "persona": persona},
            "interpreter":       {"file": "{md_file}", "batch_id": "{batch_id}", "item_index": "0", "persona": persona},
            "ingestor":          {"file": "{md_file}", "collection": persona, "batch_id": "{batch_id}"},
            "downloader":        {"url": source_path, "persona": persona},
            "source_classifier": {"source": source_path, "persona": persona},
        }
        return m.get(tool_name, {"source": source_path, "persona": persona})

    # Injeta steps de ingestao para cada fonte
    ingest_steps: list[dict[str, Any]] = []
    step_offset = 0
    _TOOL_LABELS: dict[str, str] = {
        "uploader": "Upload", "downloader": "Download",
        "transcriber": "Transcrever", "formatter": "Formatar",
        "interpreter": "Interpretar", "ingestor": "Indexar",
        "source_classifier": "Classificar",
    }

    for src in sources:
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
    _PIPELINE_TOOLS = {"uploader", "transcriber", "formatter", "interpreter", "ingestor", "context_note"}

    # Remove steps pendentes que fazem parte do pipeline de ingestão (são substituídos
    # pelos ingest_steps recém-injetados) e steps com placeholders não resolvidos
    import re as _re
    def _step_is_stale(s: dict) -> bool:
        if s.get("tool") in _PIPELINE_TOOLS:
            return True
        return any(
            isinstance(v, str) and bool(_re.search(r"[<{][^>}]+[>}]", v))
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
                )
            emit({"status": "done", "plan": plan, "plan_id": plan["plan_id"]})
    except Exception as exc:
        emit_error(str(exc))


if __name__ == "__main__":
    main()

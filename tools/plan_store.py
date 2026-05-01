#!/usr/bin/env python3
"""Plan Store -- CRUD de planos de execucao persistidos em YAML.

Planos ficam em data/plans/<persona>/<plan_id>.yaml
Estados: planning | running | standby | resuming | done | error

CLI:
  python tools/plan_store.py --action save   --plan-id <id> --persona <p> --goal "..." --steps-json "[...]"
  python tools/plan_store.py --action load   --plan-id <id> --persona <p>
  python tools/plan_store.py --action list   --persona <p>
  python tools/plan_store.py --action update --plan-id <id> --persona <p> --state standby --pending-reason "..."
  python tools/plan_store.py --action delete --plan-id <id> --persona <p>
  python tools/plan_store.py --action history --plan-id <id> --persona <p>

Output:
  Success: {"status":"done", ...}
  Error:   {"error":"...", "step":"plan_store"}

Uso como modulo:
  from tools.plan_store import save_plan, load_plan, list_plans, update_plan_state
"""
from __future__ import annotations
import argparse, json, os, sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

STEP_NAME = "plan_store"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Salva, carrega, lista e atualiza planos de execucao persistidos em YAML.",
    "applicable_when": ["quando o meta_planner precisa persistir ou recuperar um plano"],
    "inputs": {
        "action": "save|load|list|update|delete|history",
        "plan_id": "identificador unico do plano",
        "persona": "persona associada ao plano",
        "goal": "objetivo do plano em linguagem natural",
        "steps_json": "lista JSON de steps",
        "state": "planning|running|standby|resuming|done|error",
        "pending_reason": "motivo pelo qual o plano esta em standby",
    },
    "outputs": {"plan": "dicionario com todos os campos do plano", "plans": "lista de planos"},
    "cli_template": "plan_store.py --action <action> --plan-id <id> --persona <p>",
    "produces_task": "",
    "sandbox": False,
}

VALID_STATES = {"planning", "running", "standby", "resuming", "done", "error", "cancelled"}


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def _plans_dir(persona: str) -> Path:
    root = _root()
    load_dotenv(root / ".env", override=True)
    data_dir = root / os.getenv("DATA_DIR", "data")
    d = data_dir / "plans" / persona
    d.mkdir(parents=True, exist_ok=True)
    return d


def _plan_file(plan_id: str, persona: str) -> Path:
    return _plans_dir(persona) / f"{plan_id}.yaml"


def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False)); raise SystemExit(exit_code)

def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)

def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

def _dump(data: Any) -> str:
    return yaml.dump(data, Dumper=yaml.SafeDumper, allow_unicode=True,
                     default_flow_style=False, sort_keys=False)


# ---------------------------------------------------------------------------
# API publica
# ---------------------------------------------------------------------------

def save_plan(
    plan_id: str,
    persona: str,
    goal: str,
    steps: list[dict[str, Any]],
    state: str = "planning",
    reasoning: str = "",
    pending_reason: str = "",
    sources_received: list[Any] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Cria ou sobrescreve um plano."""
    plan = {
        "plan_id": plan_id,
        "persona": persona,
        "goal": goal,
        "state": state,
        "created": _now(),
        "updated": _now(),
        "reasoning": reasoning,
        "pending_reason": pending_reason,
        "sources_received": sources_received or [],
        "metadata": metadata or {},
        "steps": steps,
        "execution_history": [],
    }
    _plan_file(plan_id, persona).write_text(_dump(plan), encoding="utf-8")
    log(f"plano salvo: {plan_id} ({persona}) state={state}")
    return plan


def load_plan(plan_id: str, persona: str) -> dict[str, Any]:
    """Carrega um plano pelo ID."""
    f = _plan_file(plan_id, persona)
    if not f.exists():
        raise FileNotFoundError(f"Plano nao encontrado: {plan_id} ({persona})")
    return yaml.safe_load(f.read_text(encoding="utf-8")) or {}


def list_plans(persona: str, state: str | None = None) -> list[dict[str, Any]]:
    """Lista planos de uma persona, opcionalmente filtrados por estado."""
    plans = []
    d = _plans_dir(persona)
    for f in sorted(d.glob("*.yaml")):
        try:
            plan = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            if state and plan.get("state") != state:
                continue
            # Retorna resumo (sem steps completos)
            plans.append({
                "plan_id": plan.get("plan_id", f.stem),
                "goal": plan.get("goal", ""),
                "state": plan.get("state", "unknown"),
                "created": plan.get("created", ""),
                "updated": plan.get("updated", ""),
                "pending_reason": plan.get("pending_reason", ""),
                "step_count": len(plan.get("steps", [])),
            })
        except Exception:
            continue
    return plans


def update_plan_state(
    plan_id: str,
    persona: str,
    state: str,
    pending_reason: str = "",
    step_index: int | None = None,
    step_status: str = "",
    step_fields: dict[str, Any] | None = None,
    execution_entry: dict[str, Any] | None = None,
    sources_received: list[Any] | None = None,
) -> dict[str, Any]:
    """Atualiza estado (e opcionalmente um step) do plano."""
    if state not in VALID_STATES:
        raise ValueError(f"Estado invalido: {state}")
    plan = load_plan(plan_id, persona)
    plan["state"] = state
    plan["updated"] = _now()
    if pending_reason:
        plan["pending_reason"] = pending_reason
    if sources_received is not None:
        plan["sources_received"] = sources_received
    if step_index is not None and (step_status or step_fields):
        steps = plan.get("steps", [])
        if 0 <= step_index < len(steps):
            if step_status:
                steps[step_index]["status"] = step_status
            if step_fields:
                for k, v in step_fields.items():
                    steps[step_index][k] = v
            plan["steps"] = steps
    if execution_entry:
        hist = plan.get("execution_history", [])
        hist.append({**execution_entry, "ts": _now()})
        plan["execution_history"] = hist
    _plan_file(plan_id, persona).write_text(_dump(plan), encoding="utf-8")
    log(f"plano atualizado: {plan_id} state={state}")
    return plan


def delete_plan(plan_id: str, persona: str) -> None:
    f = _plan_file(plan_id, persona)
    if f.exists():
        f.unlink()
        log(f"plano deletado: {plan_id}")


def get_plan_history(plan_id: str, persona: str) -> list[dict[str, Any]]:
    return load_plan(plan_id, persona).get("execution_history", [])


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="CRUD de planos de execucao")
    p.add_argument("--action", required=True,
                   choices=["save", "load", "list", "update", "delete", "history"])
    p.add_argument("--plan-id", default="")
    p.add_argument("--persona", required=True)
    p.add_argument("--goal", default="")
    p.add_argument("--steps-json", default="[]")
    p.add_argument("--state", default="planning")
    p.add_argument("--pending-reason", default="")
    p.add_argument("--reasoning", default="")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    try:
        if args.action == "save":
            steps = json.loads(args.steps_json)
            plan = save_plan(args.plan_id, args.persona, args.goal, steps,
                             state=args.state, reasoning=args.reasoning,
                             pending_reason=args.pending_reason)
            emit({"status": "done", "plan": plan})
        elif args.action == "load":
            emit({"status": "done", "plan": load_plan(args.plan_id, args.persona)})
        elif args.action == "list":
            emit({"status": "done", "plans": list_plans(args.persona)})
        elif args.action == "update":
            plan = update_plan_state(args.plan_id, args.persona, args.state,
                                     pending_reason=args.pending_reason)
            emit({"status": "done", "plan": plan})
        elif args.action == "delete":
            delete_plan(args.plan_id, args.persona)
            emit({"status": "done", "deleted": args.plan_id})
        elif args.action == "history":
            emit({"status": "done", "history": get_plan_history(args.plan_id, args.persona)})
    except FileNotFoundError as exc:
        emit_error(str(exc))
    except Exception as exc:
        emit_error(str(exc))


if __name__ == "__main__":
    main()

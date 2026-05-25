"""
app.py — Firekeeper: Interface chat tipo WhatsApp.

Toda a interação acontece via chat natural.
O intent_parser classifica a intenção e o app pede confirmação
antes de executar ações irreversíveis (format → chunk → embed).

Execução:
    streamlit run app.py
    ou use run.bat
"""

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

# Garante UTF-8 no stdout/stderr do próprio processo Streamlit (Windows cp1252 fix)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ---------------------------------------------------------------------------
# Caminhos
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT / "tools"
DATA_DIR = ROOT / "data"

sys.path.insert(0, str(TOOLS_DIR))

from app_themes import THEMES, DEFAULT_THEME, apply_theme  # noqa: E402

# ---------------------------------------------------------------------------
# Configuração de página
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Firekeeper 🔥",
    page_icon="🔥",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Estado de sessão
# ---------------------------------------------------------------------------

_DEFAULTS: dict = {
    "theme": DEFAULT_THEME,
    "chat_history": [],
    "pending_action": None,
    "_pending_ingest": None,
    "_pending_lobotomize": None,
    "active_persona": "",
    "pipeline_running": False,
    # Contexto da última ação (teach/search_web) para uso em perguntas de acompanhamento
    "memory_context": {},
    # Sinaliza que o usuário quer interromper a próxima operação
    "stop_requested": False,
    # Modais
    "show_memories_modal": False,
    "show_batches_modal": False,
    "show_debate_modal": False,
    "active_debate_file": "",
    # Reprocess action disparado pelo modal de batches
    "_batch_reprocess": None,
    # ---- Agentic pipeline (meta_planner) ----
    "use_planner": True,          # liga/desliga meta_planner
    "active_plan_id": None,       # plan_id atualmente selecionado
    "open_plans": {},             # {plan_id: {name, state, persona, steps}}
    "execution_panel_steps": [],  # steps para o painel direito
    "last_tools_trace": [],       # rastro das tools executadas (última execução)
    "last_tools_trace_plan_id": "",
    "last_generated_answer": "",
    "last_generated_goal": "",
    "post_pipeline_suggestions": [],
    "_quick_input": "",
    "standby_uploads": [],        # arquivos enviados enquanto plano em standby
    # ---- Histórico de chat por plano ----
    "plan_chat_histories": {},      # {plan_id: [msg, ...]} — salvo ao trocar de plano
    # ---- Ambiente ativo ----
    "active_room": "sala_de_aula",  # sala_de_aula | atelie | sala_de_debates
    "atelier_edit_mode": "hybrid",   # patch | rewrite | hybrid
    "debate_personas": [],          # personas selecionadas para debate
    "debate_topology": "all_to_all",
    "debate_rounds": 3,
    "debate_reply_depth": 1,
    "debate_questions_text": "",
}

_ROOMS_UI = {
    "sala_de_aula": {
        "label": "🎓 Sala de Aula",
        "title": "Sala de Aula",
        "description": "Treinamento e ingestão de dados",
    },
    "atelie": {
        "label": "🎨 Atelier",
        "title": "Atelier",
        "description": "Criação e assistência — sem ingestão",
    },
    "sala_de_debates": {
        "label": "💬 Sala de Debates",
        "title": "Sala de Debates",
        "description": "Debates entre personas",
    },
}

_TIMEOUT_MULTIPLIER = max(1, int(os.getenv("LOCAL_TIMEOUT_MULTIPLIER", "10")))


def _scaled_timeout(seconds: int) -> int:
    try:
        return max(1, int(seconds) * _TIMEOUT_MULTIPLIER)
    except Exception:
        return max(1, _TIMEOUT_MULTIPLIER)


def _plan_room(plan: dict) -> str:
    metadata = plan.get("metadata") or {}
    room = str(metadata.get("room") or "").strip()
    return room or "sala_de_aula"


def _load_open_plans_for_persona(persona: str, room: str) -> dict[str, dict]:
    if not persona:
        return {}
    try:
        sys.path.insert(0, str(TOOLS_DIR))
        from plan_store import list_plans as _list_plans, load_plan as _load_plan

        active_states = {"planning", "running", "standby", "resuming", "error", "cancelled"}
        if room == "atelie":
            # No Atelier, permitimos reabrir planos já concluídos para continuar refinando.
            active_states.add("done")
        listed = _list_plans(persona)
        loaded: dict[str, dict] = {}
        for summary in listed:
            if summary.get("state") not in active_states:
                continue
            try:
                full_plan = _load_plan(summary["plan_id"], persona)
            except Exception:
                continue
            if len(full_plan.get("steps", []) or []) == 0:
                continue
            if _plan_room(full_plan) != room:
                continue
            loaded[summary["plan_id"]] = full_plan
        return loaded
    except Exception as e:
        print(f"[app] Erro ao carregar planos ativos: {e}", file=sys.stderr)
        return {}


for _k, _v in _DEFAULTS.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v

# Default persona: carrega do disco se não foi escolhida ainda
if not st.session_state.active_persona:
    _last_persona_file = ROOT / "data" / ".last_persona"
    _proadi = ROOT / "personas" / "proadi-susi.md"
    if _last_persona_file.exists():
        _saved = _last_persona_file.read_text(encoding="utf-8").strip()
        if _saved and (ROOT / "personas" / f"{_saved}.md").exists():
            st.session_state.active_persona = _saved
    elif _proadi.exists():
        st.session_state.active_persona = "proadi-susi"

# ---------------------------------------------------------------------------
# Startup: carrega planos ativos do plan_store filtrados pela sala ativa
# ---------------------------------------------------------------------------

if not st.session_state.open_plans and st.session_state.active_persona:
    st.session_state.open_plans = _load_open_plans_for_persona(
        st.session_state.active_persona,
        st.session_state.get("active_room", "sala_de_aula"),
    )
    st.session_state.active_plan_id = None

apply_theme(st.session_state.theme)

# ---------------------------------------------------------------------------
# Utilitários de execução
# ---------------------------------------------------------------------------


# Env passado a todos os subprocessos: força UTF-8 no stdout/stderr deles (Windows fix)
import os as _os
_SUBPROCESS_ENV = {**_os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def _reload_plan_from_store(plan_id: str, persona: str) -> dict:
    """Recarrega o plano do plan_store para o session_state (atualiza steps/status após execução)."""
    try:
        sys.path.insert(0, str(TOOLS_DIR))
        from plan_store import load_plan as _lp
        updated = _lp(plan_id, persona)
        updated = _sanitize_plan_consistency(plan_id, persona, updated)
        st.session_state.open_plans[plan_id] = updated
        return updated
    except Exception:
        return st.session_state.open_plans.get(plan_id, {})


def _sanitize_plan_consistency(plan_id: str, persona: str, plan: dict) -> dict:
    """Sanity check: evita estado 'done' quando ainda há steps pendentes."""
    if not plan:
        return plan
    state = str(plan.get("state", "")).strip().lower()
    steps = plan.get("steps", []) or []
    has_pending = any(str(s.get("status", "pending")).strip() == "pending" for s in steps)
    if state == "done" and has_pending:
        try:
            sys.path.insert(0, str(TOOLS_DIR))
            from plan_store import update_plan_state as _ups
            reason = "Sanity check automático: estado done com steps pendentes; voltando para running."
            _ups(plan_id, persona, "running", pending_reason=reason)
            plan["state"] = "running"
            plan["pending_reason"] = reason
            st.session_state.setdefault("_sanity_fixed_plans", set()).add(plan_id)
        except Exception:
            pass
    return plan


def _load_debate_markdown(path_str: str) -> str:
    try:
        p = Path(path_str)
        if p.exists() and p.is_file():
            return p.read_text(encoding="utf-8")
    except Exception:
        pass
    return ""


def _list_saved_debates() -> list[Path]:
    debates_dir = ROOT / "data" / "debates"
    if not debates_dir.exists():
        return []
    files = [p for p in debates_dir.glob("*.md") if p.is_file()]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def _publish_debate_in_chat(path_str: str) -> None:
    content = _load_debate_markdown(path_str)
    if not content:
        return
    preview = content[:1200].strip()
    if len(content) > 1200:
        preview += "\n\n_(conteúdo truncado no preview)_"
    chat_add(
        "assistant",
        "🗂️ **Debate completo**\n\n"
        + f"Arquivo: `{path_str}`\n\n"
        + preview,
        meta={
            "collapsible_markdown": content,
            "collapsible_label": "Expandir debate completo",
        },
    )


def _build_tools_trace_markdown(steps_run: list[dict], status: str = "") -> str:
    if not steps_run:
        return ""

    lines: list[str] = []
    if status:
        lines.append(f"Status da execução: **{status}**")
        lines.append("")

    tools_flat: list[str] = []
    models_flat: list[str] = []
    for step in steps_run:
        for t in (step.get("tools_used") or []):
            if t not in tools_flat:
                tools_flat.append(t)
        m = (step.get("model") or "").strip()
        if m and m not in models_flat:
            models_flat.append(m)

    if tools_flat:
        lines.append("**Tools usadas no fluxo:**")
        lines.extend([f"- {t}" for t in tools_flat])
        lines.append("")

    if models_flat:
        lines.append("**Modelos usados:**")
        lines.extend([f"- {m}" for m in models_flat])
        lines.append("")

    lines.append("**Detalhe por etapa:**")
    for step in steps_run:
        icon = {"done": "✅", "error": "❌", "skipped": "⏭️"}.get(step.get("status", ""), "⚙️")
        title = step.get("title") or step.get("tool", "?")
        tool_name = step.get("tool", "?")
        lines.append(f"- {icon} {title} (`{tool_name}`)")
        nested_tools = step.get("tools_used") or []
        if nested_tools:
            lines.append(f"  - chain: {', '.join(nested_tools)}")
        if step.get("engine"):
            lines.append(f"  - engine: {step.get('engine')}")
        if step.get("model"):
            lines.append(f"  - model: {step.get('model')}")

    return "\n".join(lines).strip()


def _publish_execution_trace_in_chat(exec_result: dict) -> None:
    if st.session_state.get("active_room", "sala_de_aula") == "atelie":
        return
    steps_run = exec_result.get("steps_run", []) or []
    md = _build_tools_trace_markdown(steps_run, status=exec_result.get("status", ""))
    _audit = exec_result.get("auto_remediation_audit", []) or []
    if _audit:
        audit_lines = ["", "**Auto-remediação (coder/sandbox):**"]
        for a in _audit:
            status = a.get("retry_status") or a.get("coder_status") or "?"
            tool = a.get("tool", "?")
            attempt = a.get("attempt", "?")
            info = a.get("sandbox_file") or a.get("retry_error") or a.get("coder_error") or ""
            audit_lines.append(f"- step={a.get('step', '?')} tool={tool} tentativa={attempt} status={status}")
            if info:
                audit_lines.append(f"  - detalhe: {str(info)[:180]}")
        md = (md + "\n" + "\n".join(audit_lines)).strip()
    if not md:
        return
    chat_add(
        "assistant",
        "🔎 **Rastro de execução (tools e engine)**\n\nResumo técnico da execução concluída.",
        meta={
            "collapsible_markdown": md,
            "collapsible_label": "Expandir rastro técnico",
        },
    )
    # Cards individuais por step: detalhe de execução e raciocínio
    _skip_tools = {"context_note"}  # steps internos sem card
    for _step in steps_run:
        _tool = _step.get("tool", "")
        if _tool in _skip_tools:
            continue
        _st_status = _step.get("status", "")
        _st_icon = {"done": "✅", "error": "❌", "skipped": "⏭️"}.get(_st_status, "⚙️")
        _st_title = _step.get("title") or _tool or "?"
        _elapsed = _step.get("elapsed_seconds")
        _started = (_step.get("started_at") or "")[:19].replace("T", " ")
        _ended = (_step.get("ended_at") or "")[:19].replace("T", " ")
        _preview = (_step.get("preview") or "").strip()
        _code = _step.get("code_preview", "")
        _model = (_step.get("model") or "").strip()
        _engine = (_step.get("engine") or "").strip()
        _used = _step.get("tools_used") or []

        # Monta corpo do card
        _card_lines = [f"**Tool:** `{_tool}`"]
        if _elapsed is not None:
            _card_lines.append(f"**Tempo:** {float(_elapsed):.1f}s")
        if _started:
            _card_lines.append(f"**Início:** {_started}")
        if _ended:
            _card_lines.append(f"**Fim:** {_ended}")
        if _engine:
            _card_lines.append(f"**Engine:** {_engine}")
        if _model:
            _card_lines.append(f"**Modelo:** {_model}")
        if len(_used) > 1:
            _card_lines.append(f"**Chain:** {' → '.join(_used)}")
        if _preview:
            _card_lines.append("\n---\n**Saída / Raciocínio:**\n" + _preview[:600])
        if _code:
            _card_lines.append(f"\n---\n**Código gerado:**\n```python\n{_code[:1200]}\n```")

        _card_md = "\n".join(_card_lines)
        _label_suffix = f" · {float(_elapsed):.1f}s" if _elapsed is not None else ""
        chat_add(
            "assistant",
            f"{_st_icon} **{_st_title}**{_label_suffix}",
            meta={
                "collapsible_markdown": _card_md,
                "collapsible_label": f"Ver detalhes — {_tool}",
            },
        )


def _open_plan_in_chat(plan_id: str, plan: dict) -> None:
    """Publica no chat o contexto do plano selecionado (estado + próximos passos)."""
    if st.session_state.get("active_room", "sala_de_aula") == "atelie":
        return
    state = str(plan.get("state", "")).strip() or "unknown"
    pending = [s for s in plan.get("steps", []) if s.get("status", "pending") == "pending"]
    pending.sort(key=lambda s: int(s.get("step", 10**9)) if str(s.get("step", "")).isdigit() else 10**9)
    preview = pending[:8]
    lines = [
        f"📋 **Plano ativo no chat:** `{plan_id}`",
        f"Estado atual: **{state}**",
        f"Steps pendentes: **{len(pending)}**",
    ]
    if preview:
        lines.append("\nPróximos passos:")
        for s in preview:
            lines.append(f"- {s.get('title') or s.get('tool', '?')}")
        if len(pending) > len(preview):
            lines.append("- ...")
    chat_add("assistant", "\n".join(lines))


def _format_step_timer(step: dict[str, Any]) -> str:
    val = step.get("elapsed_seconds")
    if val is None:
        return ""
    try:
        return f" · {float(val):.1f}s"
    except Exception:
        return ""


def _pause_plan_from_exec_card(plan_id: str, persona: str) -> None:
    """Pausa explicitamente o plano ativo pelo card de execução."""
    try:
        sys.path.insert(0, str(TOOLS_DIR))
        from plan_store import update_plan_state as _ups

        _ups(
            plan_id,
            persona,
            "standby",
            pending_reason="Pausado manualmente pelo usuário no card de execução.",
        )
        _reload_plan_from_store(plan_id, persona)
        chat_add("assistant", f"⏸ Plano `{plan_id}` pausado manualmente.")
    except Exception as exc:
        chat_add("assistant", f"❌ Não foi possível pausar o plano `{plan_id}`: {exc}")


def _mark_plan_pending_from_step(plan_id: str, persona: str, step_index: int) -> None:
    """Marca como pending todos os steps a partir do step escolhido.

    Usa o número lógico do step (campo `step`) e neutraliza pendências anteriores
    para impedir replay indevido desde o início do plano.
    """
    try:
        sys.path.insert(0, str(TOOLS_DIR))
        from plan_store import load_plan as _lp
        import yaml

        plan = _lp(plan_id, persona)
        steps = plan.get("steps", []) or []
        if not (0 <= int(step_index) < len(steps)):
            chat_add("assistant", f"❌ Step inválido para retomar a partir daqui: {step_index}.")
            return

        selected = steps[int(step_index)]
        selected_step_no = selected.get("step", step_index)
        try:
            selected_step_no = int(selected_step_no)
        except Exception:
            selected_step_no = int(step_index)

        for idx, stp in enumerate(steps):
            step_no = stp.get("step", idx)
            try:
                step_no = int(step_no)
            except Exception:
                step_no = idx

            if step_no >= selected_step_no:
                stp["status"] = "pending"
                stp.pop("elapsed_seconds", None)
                stp.pop("started_at", None)
                stp.pop("ended_at", None)
            elif stp.get("status") == "pending":
                # Evita executar pendências anteriores ao ponto escolhido.
                stp["status"] = "skipped"

        plan["steps"] = steps
        plan["state"] = "standby"
        plan["pending_reason"] = f"Reprocessamento solicitado a partir do step {selected_step_no}."
        plan["updated"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

        plan_file = ROOT / "data" / "plans" / persona / f"{plan_id}.yaml"
        plan_file.write_text(
            yaml.dump(plan, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )

        st.session_state.open_plans[plan_id] = plan
        chat_add(
            "assistant",
            f"↺ Steps a partir de **{selected_step_no}** foram marcados como pendentes no plano `{plan_id}`. "
            "Clique em **Retomar** para continuar desse ponto.",
        )
    except Exception as exc:
        chat_add("assistant", f"❌ Não foi possível preparar reprocessamento do plano `{plan_id}`: {exc}")


def _resume_plan_from_exec_card(plan_id: str, persona: str, status_container=None) -> None:
    """Retoma execução de um plano diretamente pelo card de execução."""
    if not plan_id:
        chat_add("assistant", "❌ Não foi possível retomar: plan_id inválido.")
        return
    _room = st.session_state.get("active_room", "sala_de_aula")
    _timeout = 3600 if _room == "sala_de_debates" else 600

    st.session_state.pipeline_running = True
    try:
        _step_flush_cache: set[tuple[Any, str]] = set()

        def _on_step_finished(_step: dict[str, Any]) -> None:
            if _room == "atelie":
                _k = (_step.get("step"), _step.get("status", ""))
                if _k in _step_flush_cache:
                    return
                _step_flush_cache.add(_k)
                _append_atelier_step_block(
                    plan_id,
                    persona,
                    _step,
                    goal=(_plan_before or {}).get("goal", ""),
                )

        _plan_before = st.session_state.get("open_plans", {}).get(plan_id, {})
        if _plan_before:
            _open_plan_in_chat(plan_id, _plan_before)

        chat_add("assistant", f"▶️ Retomando execução do plano `{plan_id}`...")

        _ctx = status_container if status_container is not None else st
        with _ctx.status(f"⚙️ Executando plano `{plan_id}`...", expanded=True) as _exec_st:
            _exec_progress_ph = st.empty()
            _exec_live_steps_ph = st.empty()
            _exec_live_md_ph = st.empty()

            _last_live_preview_ts = [0.0]

            def _on_live_tick() -> None:
                if _room != "atelie":
                    return
                _now = time.time()
                if (_now - _last_live_preview_ts[0]) < 1.0:
                    return
                _last_live_preview_ts[0] = _now
                _md_p = _atelier_plan_md_path(plan_id, persona)
                if not _md_p.exists():
                    return
                _md_txt = _md_p.read_text(encoding="utf-8")
                _exec_live_md_ph.markdown("**Preview ao vivo (Atelier)**")
                _exec_live_md_ph.markdown(_md_txt[-4000:] if len(_md_txt) > 4000 else _md_txt)

            _exec_result = run_tool_streaming(
                _exec_progress_ph,
                str(TOOLS_DIR / "executor.py"),
                "--plan-id", plan_id,
                "--persona", persona,
                timeout=_timeout,
                enable_half_timeout_prompt=True,
                step_log_placeholder=_exec_live_steps_ph,
                reset_timeout_on_step=True,
                on_step_finished=_on_step_finished,
                on_tick=_on_live_tick,
            )
            _exec_steps_run = _exec_result.get("steps_run", []) or []
            for _es in _exec_steps_run:
                _si = {"done": "✅", "error": "❌", "skipped": "⏭️"}.get(_es.get("status", ""), "⚙️")
                _elapsed_s = f" · {float(_es['elapsed_seconds']):.1f}s" if _es.get("elapsed_seconds") is not None else ""
                st.write(f"{_si} {_es.get('title') or _es.get('tool', '?')}{_elapsed_s}")
                if _es.get("preview"):
                    st.caption(_es["preview"][:200])
            _exec_live_steps_ph.empty()

        st.session_state["last_tools_trace"] = _exec_result.get("steps_run", []) or []
        st.session_state["last_tools_trace_plan_id"] = plan_id
        _updated = _reload_plan_from_store(plan_id, persona)
        _open_plan_in_chat(plan_id, _updated)
        _exec_status_val = (_exec_result.get("status") or "").strip()

        if is_error(_exec_result):
            chat_add("assistant", f"❌ Falha na execução do plano: {_exec_result['error']}")
            _publish_execution_trace_in_chat(_exec_result)
            return

        if _exec_status_val == "standby":
            _q = _exec_result.get("question", "") or _updated.get("pending_reason", "")
            chat_add(
                "assistant",
                f"⏸ **Plano em standby.**\n\n**Pergunta:** {_q or 'Aguardando informações para continuar.'}",
            )
            _publish_execution_trace_in_chat(_exec_result)
            return

        if _exec_status_val == "done" or _updated.get("state") == "done":
            _n_steps = _exec_result.get("steps_completed", 0)
            _n_chunks = _exec_result.get("chunks_inserted", 0)
            _chunks_msg = f" · **{_n_chunks}** fragmento(s) indexado(s)" if _n_chunks else ""
            chat_add("assistant", f"✅ **Plano concluído!** {_n_steps} step(s) processados{_chunks_msg}.")
            _publish_execution_trace_in_chat(_exec_result)
            return

        _pending = [s for s in _updated.get("steps", []) if s.get("status", "pending") == "pending"]
        chat_add(
            "assistant",
            f"▶️ Plano `{plan_id}` retomado. Ainda restam **{len(_pending)}** step(s) pendente(s).",
        )
        _publish_execution_trace_in_chat(_exec_result)
    finally:
        st.session_state.pipeline_running = False


def run_tool(*args: str, timeout: int = 300) -> dict:
    cmd = [sys.executable] + [str(a) for a in args]
    tool_name = Path(args[0]).stem if args else "?"
    effective_timeout = _scaled_timeout(timeout)
    print(f"[app] → {tool_name} {' '.join(str(a) for a in args[1:])}", file=sys.stderr, flush=True)
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", timeout=effective_timeout,
            cwd=str(ROOT), env=_SUBPROCESS_ENV,
        )
        # Echo subprocess stderr to our own terminal (useful during development)
        if proc.stderr.strip():
            print(proc.stderr, file=sys.stderr, flush=True)
        stdout = proc.stdout.strip()
        if not stdout:
            print(f"[app] ← {tool_name} SEM SAÍDA (stderr: {proc.stderr.strip()[:200]})", file=sys.stderr, flush=True)
            return {"error": f"Sem saída. stderr: {proc.stderr.strip()[:300]}", "step": "app"}
        start = stdout.find("{")
        if start < 0:
            print(f"[app] ← {tool_name} SEM JSON: {stdout[:200]}", file=sys.stderr, flush=True)
            return {"error": f"Nenhum JSON: {stdout[:200]}", "step": "app"}
        result = json.loads(stdout[start:])
        status = result.get("status") or ("error" if "error" in result else "ok")
        print(f"[app] ← {tool_name} status={status}", file=sys.stderr, flush=True)
        return result
    except subprocess.TimeoutExpired:
        print(f"[app] ← {tool_name} TIMEOUT ({effective_timeout}s)", file=sys.stderr, flush=True)
        return {"error": f"Tempo limite atingido ({effective_timeout}s).", "step": "app"}
    except json.JSONDecodeError as exc:
        print(f"[app] ← {tool_name} JSON ERROR: {exc}", file=sys.stderr, flush=True)
        return {"error": f"JSON inválido: {exc}", "step": "app"}
    except Exception as exc:
        print(f"[app] ← {tool_name} EXCEPTION: {exc}", file=sys.stderr, flush=True)
        return {"error": str(exc), "step": "app"}


def run_tool_streaming(
    progress_placeholder,
    *args: str,
    timeout: int = 600,
    enable_half_timeout_prompt: bool = False,
    step_log_placeholder=None,
    reset_timeout_on_step: bool = False,
    on_step_finished=None,
    on_tick=None,
) -> dict:
    import re as _re
    import time

    cmd = [sys.executable] + [str(a) for a in args]
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", cwd=str(ROOT), env=_SUBPROCESS_ENV,
        )
    except Exception as exc:
        return {"error": str(exc), "step": "app"}

    stderr_q: queue.Queue[str] = queue.Queue()
    stdout_buf: list[str] = []
    stdout_done = threading.Event()

    def _read_stderr() -> None:
        buf = ""
        try:
            for chunk in iter(lambda: proc.stderr.read(256), ""):
                buf += chunk
                parts = _re.split(r"[\r\n]", buf)
                buf = parts[-1]
                for line in parts[:-1]:
                    if line.strip():
                        stderr_q.put(line)
                        # Echo to parent terminal so logs appear in the Streamlit console
                        print(line, file=sys.stderr, flush=True)
            if buf.strip():
                stderr_q.put(buf)
                print(buf, file=sys.stderr, flush=True)
        except Exception:
            pass

    def _read_stdout() -> None:
        try:
            data = proc.stdout.read()
            stdout_buf.append(data)
        except Exception:
            pass
        finally:
            stdout_done.set()

    threading.Thread(target=_read_stderr, daemon=True).start()
    threading.Thread(target=_read_stdout, daemon=True).start()

    base_timeout = _scaled_timeout(timeout)
    half_timeout = max(1, base_timeout // 2)
    current_timeout = base_timeout
    half_prompted = False
    start = time.time()
    window_start = start
    active_step_pos: int | None = None
    live_steps: list[dict[str, Any]] = []

    def _render_live_steps() -> None:
        if step_log_placeholder is None:
            return
        lines = ["**Rastro de execução (tempo real):**"]
        for s in live_steps[-10:]:
            icon = {"running": "⚙️", "done": "✅", "error": "❌", "skipped": "⏭️"}.get(s.get("status", "running"), "⚙️")
            lines.append(f"- {icon} {s.get('title', '?')}")
            if s.get("preview"):
                lines.append(f"  <br><small style='color: gray; margin-left: 20px;'>└ Contexto: {s['preview'][:100]}...</small>")
        step_log_placeholder.markdown("\n".join(lines), unsafe_allow_html=True)

    step_re = _re.compile(r"STEP\s+(\d+):\s+(.*)")
    step_preview_re = _re.compile(r"preview\s*:\s*(.*)$")

    while proc.poll() is None:
        now = time.time()
        elapsed_total = now - start
        elapsed_window = now - window_start

        # Interrupção manual solicitada pelo usuário no botão "Parar"
        if st.session_state.get("stop_requested"):
            st.session_state.stop_requested = False
            proc.kill()
            stdout_done.wait(timeout=3)
            return {"error": "Execução interrompida pelo usuário.", "step": "app"}

        # Na metade do timeout, pergunta na caixa de execução e amplia a janela em +timeout/2
        if enable_half_timeout_prompt and not half_prompted and elapsed_window >= half_timeout:
            half_prompted = True
            current_timeout += half_timeout
            progress_placeholder.caption(
                f"⏱️ Metade do tempo atingida ({half_timeout}s de {base_timeout}s). "
                f"Deseja continuar a execução? Clique em ⏹ Parar para interromper. "
                f"Sem interrupção, estendi automaticamente em +{half_timeout}s "
                f"(novo limite para este passo: {current_timeout}s)."
            )

        if elapsed_window > current_timeout:
            proc.kill()
            stdout_done.wait(timeout=3)
            return {"error": f"Tempo limite atingido ({current_timeout}s).", "step": "app"}
        last_line = None
        try:
            while True:
                last_line = stderr_q.get_nowait()
        except queue.Empty:
            pass
        if last_line:
            clean = last_line.strip()
            m_step = step_re.search(clean)
            if m_step:
                _step_idx = int(m_step.group(1))
                _step_title = m_step.group(2).strip()
                if active_step_pos is not None and 0 <= active_step_pos < len(live_steps):
                    if live_steps[active_step_pos].get("status") == "running":
                        live_steps[active_step_pos]["status"] = "done"
                live_steps.append({"step": _step_idx, "title": _step_title, "status": "running", "preview": ""})
                active_step_pos = len(live_steps) - 1
                _render_live_steps()

                if reset_timeout_on_step:
                    window_start = now
                    current_timeout = base_timeout
                    half_prompted = False

            # Coder phase progress: atualiza título do step em execução
            if "CODER_PHASE:" in clean and active_step_pos is not None and 0 <= active_step_pos < len(live_steps):
                _phase_labels = {
                    "spec": "🔍 Planejando spec...",
                    "code": "⚙️ Gerando código...",
                    "validate": "🔎 Validando código...",
                    "test": "🧪 Testando importação...",
                    "done": "✅ Código gerado",
                }
                _raw_phase = clean.split("CODER_PHASE:")[-1].strip().split(":")[0].lower()
                _retry_n = ""
                if "retry" in _raw_phase or "retry" in clean.split("CODER_PHASE:")[-1].lower():
                    _retry_n = clean.split("CODER_PHASE:")[-1].strip()
                    _phase_label = f"🔄 Retry {_retry_n}"
                else:
                    _phase_label = _phase_labels.get(_raw_phase, f"⚙️ {_raw_phase}")
                _base_title = live_steps[active_step_pos].get("_base_title") or live_steps[active_step_pos].get("title", "coder")
                live_steps[active_step_pos]["_base_title"] = _base_title
                live_steps[active_step_pos]["title"] = f"{_base_title} · {_phase_label}"
                _render_live_steps()

            _m_prev = step_preview_re.search(clean)
            if _m_prev and active_step_pos is not None and 0 <= active_step_pos < len(live_steps):
                _preview_txt = (_m_prev.group(1) or "").strip()
                if _preview_txt:
                    live_steps[active_step_pos]["preview"] = _preview_txt

            if "result   : status=done" in clean and active_step_pos is not None:
                live_steps[active_step_pos]["status"] = "done"
                if on_step_finished:
                    try:
                        on_step_finished(dict(live_steps[active_step_pos]))
                    except Exception:
                        pass
                _render_live_steps()
            elif "result   : status=error" in clean and active_step_pos is not None:
                live_steps[active_step_pos]["status"] = "error"
                if on_step_finished:
                    try:
                        on_step_finished(dict(live_steps[active_step_pos]))
                    except Exception:
                        pass
                _render_live_steps()

            if "%" in clean and "|" in clean:
                pct_part = clean.split("%")[0].strip()
                try:
                    pct = int(float(pct_part))
                    elapsed_int = int(elapsed_total)
                    progress_placeholder.caption(f"⏳ {pct}% concluído ({elapsed_int}s)")
                except ValueError:
                    progress_placeholder.caption(f"⏳ {clean}")
            elif clean:
                progress_placeholder.caption(f"⏳ {clean}")

        if on_tick:
            try:
                on_tick()
            except Exception:
                pass
        time.sleep(0.3)

    stdout_done.wait(timeout=15)
    stdout_data = "".join(stdout_buf).strip()
    if not stdout_data:
        return {"error": "Sem saída da ferramenta.", "step": "app"}
    start_brace = stdout_data.find("{")
    if start_brace < 0:
        return {"error": f"Nenhum JSON: {stdout_data[:200]}", "step": "app"}
    try:
        return json.loads(stdout_data[start_brace:])
    except json.JSONDecodeError as exc:
        return {"error": f"JSON inválido: {exc}", "step": "app"}


def is_error(result: dict) -> bool:
    return "error" in result


def get_personas() -> list[dict]:
    # Cache curto para evitar spam de --list em cada rerun do Streamlit.
    cache = st.session_state.get("_personas_cache") or {}
    ts = float(cache.get("ts") or 0.0)
    if cache.get("data") is not None and (time.time() - ts) < 60.0:
        return list(cache.get("data") or [])

    result = run_tool(str(TOOLS_DIR / "persona_manager.py"), "--list", timeout=30)
    personas = result.get("personas", [])
    st.session_state["_personas_cache"] = {"ts": time.time(), "data": list(personas)}
    return personas


def _invalidate_personas_cache() -> None:
    st.session_state.pop("_personas_cache", None)


# ---------------------------------------------------------------------------
# Helpers de batch e pipeline
# ---------------------------------------------------------------------------


def load_batch_preview(batch_id: str, persona: str, max_chars: int = 500) -> str:
    raw_dir = DATA_DIR / "raw" / persona / batch_id
    if not raw_dir.exists():
        return "(sem preview disponível)"
    # Busca em raw_dir e nos subdirs item_XX (web_searcher salva em subdirs)
    candidates_to_check = list(raw_dir.glob("*.txt")) + list(raw_dir.glob("**/*.txt"))
    for pattern in ["*_dom.txt", "*_raw.txt", "*_ocr.txt"]:
        for candidate in sorted(raw_dir.rglob(pattern)):
            try:
                text = candidate.read_text(encoding="utf-8", errors="ignore").strip()
                if text and len(text) > 30:
                    return text[:max_chars] + ("…" if len(text) > max_chars else "")
            except Exception:
                continue
    return "(sem preview disponível)"


def collect_batch_screenshots(batch_id: str, persona: str, max_images: int = 6) -> list[str]:
    """Retorna lista de caminhos absolutos de screenshots do batch."""
    raw_dir = DATA_DIR / "raw" / persona / batch_id
    if not raw_dir.exists():
        return []
    exts = {".png", ".jpg", ".jpeg", ".webp"}
    imgs = sorted(
        [str(p) for p in raw_dir.rglob("*") if p.suffix.lower() in exts],
        key=lambda p: p,
    )
    return imgs[:max_images]


# ---------------------------------------------------------------------------
# Helpers de memória e batch (usados pelos modais)
# ---------------------------------------------------------------------------


def read_persona_docs(persona: str) -> list[dict]:
    """Lê metadados de todos os .md de memória da persona."""
    import frontmatter as _fm
    md_dir = DATA_DIR / "markdown" / persona
    if not md_dir.exists():
        return []
    docs = []
    for f in sorted(md_dir.glob("*.md")):
        try:
            post = _fm.load(str(f))
            meta = dict(post.metadata)
            meta["_file"] = str(f)
            meta["_content_len"] = len(post.content or "")
            docs.append(meta)
        except Exception:
            continue
    return docs


def delete_doc_from_memory(persona: str, doc_id: str, md_file: str) -> dict:
    """Deleta um documento específico do ChromaDB e remove o arquivo .md."""
    try:
        import chromadb
        from dotenv import load_dotenv as _ldotenv
        _ldotenv(ROOT / ".env", override=True)
        chromadb_path = ROOT / _os.getenv("CHROMADB_PATH", "data/index")
        client = chromadb.PersistentClient(path=str(chromadb_path))
        collection = client.get_collection(name="firekeeper_knowledge")
        result = collection.get(where={"$and": [{"doc_id": doc_id}, {"persona": persona}]}, include=[])
        ids = result.get("ids", [])
        if ids:
            collection.delete(ids=ids)
        md_path = Path(md_file)
        if md_path.exists():
            md_path.unlink()
        return {"deleted_chunks": len(ids), "ok": True}
    except Exception as exc:
        return {"error": str(exc)}



# ---------------------------------------------------------------------------
# Pipeline dinâmica (planner + executor)
# ---------------------------------------------------------------------------

def _execute_item_pipeline(
    batch_id: str,
    persona: str,
    item: dict,
    item_index: int,
    progress_cb=None,
    force_tasks: dict | None = None,
) -> dict:
    """Planeja e executa a pipeline para um único item do batch.

    Args:
        force_tasks: se fornecido, substitui o tasks dict antes de planejar
                     (usado para forçar re-processamento de steps já concluídos)
    """
    from dotenv import load_dotenv as _ldotenv
    _ldotenv(ROOT / ".env", override=True)
    use_planner_llm = _os.getenv("USE_PLANNER_LLM", "false").lower() == "true"

    md_file = (item.get("tool_outputs", {}).get("format", {}) or {}).get("markdown_file", "")
    tasks = force_tasks if force_tasks is not None else dict(item.get("tasks", {}))

    item_state = {
        "batch_id": batch_id,
        "item_index": item_index,
        "persona": persona,
        "title": item.get("title", ""),
        "source_type": item.get("source_type", ""),
        "downloaded_file": item.get("downloaded_file", ""),
        "md_file": md_file,
        "tasks": tasks,
    }

    from executor import execute_plan, load_config as exec_load_config
    from tool_registry import get_catalog
    from planner import plan as do_plan, _default_pipeline

    exec_cfg = exec_load_config()

    if use_planner_llm:
        catalog = get_catalog()
        planned = do_plan(item_state, persona, catalog, exec_cfg)
    else:
        planned = _default_pipeline(item_state)
        planned["source"] = "fallback"

    if progress_cb:
        source_label = "\U0001f916" if planned.get("source") == "llm" else "\U0001f4cb"
        steps = [s["tool"] for s in planned.get("pipeline", [])]
        steps_str = " \u2192 ".join(steps) if steps else "(nenhum step pendente)"
        progress_cb(f"{source_label} {steps_str}")

    return execute_plan(
        plan=planned,
        item_state=item_state,
        persona=persona,
        cfg=exec_cfg,
        progress_cb=progress_cb,
    )


def process_specific_items(
    batch_id: str, persona: str, indices: list[int], pipeline_status
) -> dict:
    """Roda o pipeline dinâmico para um subset de itens do batch."""
    try:
        from tools.batch_manager import AppConfig as BMConfig, load_batch
        batch = load_batch(batch_id, persona, BMConfig())
    except Exception as exc:
        return {"error": str(exc), "step": "app"}

    items = batch.get("items", [])
    total_chunks = 0
    ok = 0

    # Force-reset: re-roda format/interpret/embed independente do estado atual
    FORCE_PENDING = {
        "format": "pending", "interpret": "pending", "chunk": "pending", "embed": "pending",
    }

    for idx in indices:
        if idx < 0 or idx >= len(items):
            continue
        item = items[idx]

        def _cb(msg: str, _idx: int = idx) -> None:
            pipeline_status.update(label=f"[item {_idx}] {msg}")

        pipeline_status.update(label=f"\u2699\ufe0f Planejando pipeline (item {idx})...")
        result = _execute_item_pipeline(
            batch_id, persona, item, idx,
            progress_cb=_cb,
            force_tasks={**dict(item.get("tasks", {})), **FORCE_PENDING},
        )
        if is_error(result):
            st.warning(f"\u26a0\ufe0f Pipeline falhou (item {idx}): {result['error']}")
            continue
        total_chunks += result.get("chunks_inserted", 0)
        ok += 1

    if ok == 0:
        return {"error": "Nenhum item processado com sucesso.", "step": "batch_reprocess"}
    return {"chunks_inserted": total_chunks, "items_indexed": ok, "batch_id": batch_id}


def process_batch_items(batch_id: str, persona: str, pipeline_status) -> dict:
    try:
        from tools.batch_manager import AppConfig as BMConfig, load_batch
        batch = load_batch(batch_id, persona, BMConfig())
    except Exception as exc:
        return {"error": f"Falha ao carregar batch '{batch_id}': {exc}", "step": "app"}

    items = batch.get("items", [])
    if not items:
        return {"error": "Batch sem itens.", "step": "app"}

    # --- Fase 1: Transcri\u00e7\u00e3o (streaming) para itens de \u00e1udio ---
    for item in items:
        transcribe_state = item.get("tasks", {}).get("transcribe", "pending")
        if transcribe_state in {"done", "skipped"}:
            continue
        audio_path = item.get("downloaded_file") or item.get("file", "")
        if not audio_path:
            continue
        pipeline_status.update(label=f"\U0001f399\ufe0f Transcrevendo `{item.get('title', batch_id)}`...")
        wp = st.empty()
        tr = run_tool_streaming(
            wp,
            str(TOOLS_DIR / "transcriber.py"),
            "--input", str(Path(audio_path) if Path(audio_path).is_absolute() else ROOT / audio_path),
            "--persona", persona,
            timeout=600,
        )
        wp.empty()
        if is_error(tr):
            st.warning(f"\u26a0\ufe0f Transcri\u00e7\u00e3o falhou: {tr['error']}")

    # Reload batch ap\u00f3s transcri\u00e7\u00e3o para refletir tasks atualizadas
    try:
        from tools.batch_manager import AppConfig as BMConfig, load_batch as _lb
        batch = _lb(batch_id, persona, BMConfig())
        items = batch.get("items", [])
    except Exception:
        pass

    # --- Fase 2: Pipeline din\u00e2mica (format \u2192 interpret \u2192 ingest) ---
    pipeline_status.update(label="\U0001f4dd Formatando e indexando...")
    total_chunks = 0
    fmt_ok = 0

    for idx, item in enumerate(items):
        def _cb(msg: str, _idx: int = idx) -> None:
            pipeline_status.update(label=f"[item {_idx}] {msg}")

        pipeline_status.update(label=f"\u2699\ufe0f Planejando pipeline (item {idx})...")
        result = _execute_item_pipeline(batch_id, persona, item, idx, progress_cb=_cb)

        if is_error(result):
            st.warning(f"\u26a0\ufe0f Pipeline falhou (item {idx}): {result['error']}")
            continue
        total_chunks += result.get("chunks_inserted", 0)
        fmt_ok += 1

    if fmt_ok == 0:
        return {"error": "Nenhum item foi indexado com sucesso.", "step": "format/index"}

    pipeline_status.update(
        label=f"\u2705 {total_chunks} fragmento(s) na mem\u00f3ria de {persona}.",
        state="complete",
    )
    return {"chunks_inserted": total_chunks, "batch_id": batch_id, "items_indexed": fmt_ok}


def resume_pipeline(batch_id: str, item: dict, persona: str) -> None:
    tasks = item.get("tasks", {})
    item_index = item.get("index", 0)
    mp3_path = item.get("downloaded_file", "")
    title = item.get("title", batch_id)

    with st.status(f"Retomando \u2014 {title}", expanded=True) as status:
        # --- Transcri\u00e7\u00e3o (streaming, se necess\u00e1rio) ---
        if tasks.get("transcribe") not in {"done", "skipped"}:
            if not mp3_path:
                status.update(label="\u274c Arquivo de \u00e1udio n\u00e3o encontrado.", state="error")
                return
            status.update(label="\U0001f399\ufe0f Transcrevendo...")
            wp = st.empty()
            tr = run_tool_streaming(
                wp, str(TOOLS_DIR / "transcriber.py"),
                "--input", mp3_path, "--persona", persona, timeout=600,
            )
            wp.empty()
            if is_error(tr):
                status.update(label="\u274c Falha na transcri\u00e7\u00e3o.", state="error")
                st.error(tr["error"])
                return
            # Recarrega item para refletir transcribe=done
            try:
                from tools.batch_manager import AppConfig as BMConfig, load_batch
                _batch = load_batch(batch_id, persona, BMConfig())
                _items = _batch.get("items", [])
                if item_index < len(_items):
                    item = _items[item_index]
            except Exception:
                pass

        # --- Pipeline din\u00e2mica ---
        status.update(label="\u2699\ufe0f Planejando pipeline...")

        def _cb(msg: str) -> None:
            status.update(label=msg)

        result = _execute_item_pipeline(batch_id, persona, item, item_index, progress_cb=_cb)

        if is_error(result):
            status.update(label="\u274c Falha na pipeline.", state="error")
            st.error(result["error"])
            return

        status.update(
            label=f"\u2705 {result.get('chunks_inserted', 0)} fragmento(s) indexado(s).",
            state="complete",
        )



def prepare_url_batch(persona: str, url: str, progress_status) -> dict:
    audio_domains = {"soundcloud.com", "youtube.com", "youtu.be", "spotify.com", "anchor.fm"}
    is_audio = any(d in url.lower() for d in audio_domains)

    if is_audio:
        progress_status.update(label=f"⬇️ Baixando áudio de `{url}`...")
        result = run_tool(
            str(TOOLS_DIR / "downloader.py"),
            "--url", url, "--persona", persona,
            timeout=180,
        )
    else:
        progress_status.update(label=f"🌐 Analisando site `{url}`...")
        _prog = st.empty()
        result = run_tool_streaming(
            _prog,
            str(TOOLS_DIR / "site_analyzer.py"),
            "--url", url, "--persona", persona,
            "--max-scrolls", "5", "--max-clicks", "3", "--max-depth", "1",
            timeout=300,
        )
        _prog.empty()

    if is_error(result):
        return result

    batch_id = result.get("batch_id", "")
    if not batch_id:
        return {"error": "Ferramenta não retornou batch_id.", "step": "prepare"}

    preview = load_batch_preview(batch_id, persona)
    return {
        "type": "teach_url",
        "batch_id": batch_id,
        "persona": persona,
        "source_label": url,
        "preview": preview,
        "is_audio": is_audio,
    }


def prepare_upload_batch(persona: str, uploaded_file, progress_status) -> dict:
    temp_dir = Path(tempfile.mkdtemp(prefix="firekeeper_upload_"))
    try:
        temp_path = temp_dir / uploaded_file.name
        temp_path.write_bytes(uploaded_file.getbuffer())
        progress_status.update(label=f"📥 Preparando `{uploaded_file.name}`...")
        result = run_tool(
            str(TOOLS_DIR / "uploader.py"),
            "--file", str(temp_path), "--persona", persona,
            timeout=180,
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    if is_error(result):
        return result

    batch_id = result.get("batch_id", "")
    if not batch_id:
        return {"error": "Uploader não retornou batch_id.", "step": "prepare"}

    preview = load_batch_preview(batch_id, persona)
    return {
        "type": "teach_upload",
        "batch_id": batch_id,
        "persona": persona,
        "source_label": uploaded_file.name,
        "preview": preview,
        "is_audio": False,
    }


def chat_add(role: str, text: str, sources: list[dict] | None = None, meta: dict | None = None) -> None:
    """Adiciona mensagem ao histórico de chat.

    Args:
        role:    'user' ou 'assistant'
        text:    Texto em Markdown a exibir
        sources: Lista de chunks/fontes para exibir no popover de fontes (opcional)
    """
    msg = {"role": role, "text": text}
    if sources:
        msg["sources"] = sources
    if meta:
        msg.update(meta)
    st.session_state.chat_history.append(msg)
    # Espelha no histórico do plano ativo para restaurar ao voltar ao plano
    _active_pid = st.session_state.get("active_plan_id")
    if _active_pid:
        _hists = st.session_state.setdefault("plan_chat_histories", {})
        _hists.setdefault(_active_pid, [])
        _hists[_active_pid].append(msg)


def _do_ingest(pending: dict) -> None:
    persona = pending["persona"]
    with st.status("Indexando na memória...", expanded=True) as ps:
        result = process_batch_items(pending["batch_id"], persona, ps)
    if is_error(result):
        chat_add("assistant", f"❌ Falha: {result['error']}")
    else:
        n = result.get("chunks_inserted", 0)
        chat_add(
            "assistant",
            f"✅ **{n} fragmento(s)** guardado(s) na memória de **{persona}**.\n\n"
            f"Origem: `{pending['source_label']}`",
        )


def _do_lobotomize(pending: dict) -> None:
    """Executa a deleção efetiva de memória após confirmação do usuário."""
    persona = pending["persona"]
    query = pending.get("query", "").strip()
    scope_msg = f" sobre **\"{query}\"**" if query else ""

    params = [str(TOOLS_DIR / "lobotomizer.py"), "--persona", persona, "--confirm"]
    if query:
        params += ["--query", query]

    with st.status(f"🗑️ Apagando memória{scope_msg} de **{persona}**...", expanded=True) as ps:
        ps.update(label=f"🗑️ Removendo documentos...")
        result = run_tool(*params, timeout=120)

    if is_error(result):
        chat_add("assistant", f"❌ Falha ao apagar memória: {result['error']}")
    else:
        n_docs = result.get("deleted_docs", 0)
        n_chunks = result.get("deleted_chunks", 0)
        chat_add(
            "assistant",
            f"🗑️ Memória{scope_msg} de **{persona}** apagada: "
            f"**{n_docs}** documento(s) e **{n_chunks}** fragmento(s) removido(s).",
        )


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "").strip().lower())
    return s.strip("_") or "aprendizado"


def _atelier_plan_md_path(plan_id: str, persona: str) -> Path:
    d = DATA_DIR / "atelier" / persona
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{plan_id}.md"


def _latest_atelier_md_for_persona(persona: str) -> Path | None:
    if not persona:
        return None
    d = DATA_DIR / "atelier" / persona
    if not d.exists() or not d.is_dir():
        return None
    files = [p for p in d.glob("*.md") if p.is_file()]
    if not files:
        return None
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0]


def _load_atelier_draft_excerpt(plan_id: str, persona: str, max_chars: int = 12000) -> str:
    if not plan_id or not persona:
        return ""
    p = _atelier_plan_md_path(plan_id, persona)
    if not p.exists() or not p.is_file():
        return ""
    try:
        txt = p.read_text(encoding="utf-8")
    except Exception:
        return ""
    txt = (txt or "").strip()
    if len(txt) <= max_chars:
        return txt
    return txt[-max_chars:]


def _ensure_atelier_plan_md(plan_id: str, persona: str, goal: str = "") -> Path:
    p = _atelier_plan_md_path(plan_id, persona)
    if p.exists():
        return p
    _goal = (goal or "Criação em andamento no Atelier").strip()
    p.write_text(
        "\n".join([
            f"# Atelier — {plan_id}",
            "",
            f"Objetivo: {_goal}",
            "",
            "---",
            "",
            "## Rascunho",
            "",
        ]),
        encoding="utf-8",
    )
    return p


def _append_atelier_md(plan_id: str, persona: str, role: str, text: str, goal: str = "") -> None:
    if not plan_id or not persona:
        return
    body = (text or "").strip()
    if not body:
        return
    # Evita poluir o rascunho com mensagens estritamente técnicas.
    _skip_signals = ["Rastro de execução", "Ver tools/modelos usados", "Plano criado:"]
    if any(sig.lower() in body.lower() for sig in _skip_signals):
        return
    p = _ensure_atelier_plan_md(plan_id, persona, goal=goal)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    heading = "## Usuário" if role == "user" else "## Assistente"
    with p.open("a", encoding="utf-8") as f:
        f.write(f"\n{heading} ({ts})\n\n{body}\n")


def _append_atelier_step_blocks(plan_id: str, persona: str, steps_run: list[dict[str, Any]], goal: str = "") -> None:
    if not plan_id or not persona or not steps_run:
        return
    p = _ensure_atelier_plan_md(plan_id, persona, goal=goal)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines: list[str] = [f"\n## Blocos incrementais por step ({ts})\n"]
    for step in steps_run:
        tool = str(step.get("tool", "")).strip()
        if tool == "context_note":
            continue
        title = (step.get("title") or tool or "step").strip()
        status = (step.get("status") or "?").strip()
        preview = (step.get("preview") or "").strip()
        if not preview:
            continue
        lines.append(f"### {title}")
        lines.append(f"- tool: {tool}")
        lines.append(f"- status: {status}")
        lines.append("")
        lines.append(preview)
        lines.append("")
    if len(lines) <= 1:
        return
    with p.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _append_atelier_step_block(plan_id: str, persona: str, step: dict[str, Any], goal: str = "") -> None:
    if not plan_id or not persona or not step:
        return
    tool = str(step.get("tool", "")).strip()
    if not tool or tool == "context_note":
        return
    preview = (step.get("preview") or "").strip()
    title = (step.get("title") or tool or "step").strip()
    status = (step.get("status") or "?").strip()

    p = _ensure_atelier_plan_md(plan_id, persona, goal=goal)
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with p.open("a", encoding="utf-8") as f:
        f.write(f"\n### {title} ({ts})\n")
        f.write(f"- tool: {tool}\n")
        f.write(f"- status: {status}\n\n")
        if preview:
            f.write(preview + "\n")
        else:
            f.write("(sem preview textual neste step)\n")


def _create_training_plan_from_atelier_md(plan_id: str, persona: str) -> dict:
    md_path = _atelier_plan_md_path(plan_id, persona)
    if not md_path.exists():
        return {"error": f"Arquivo de atelier não encontrado: {md_path}", "step": "atelier_train"}

    _cls = run_tool(
        str(TOOLS_DIR / "source_classifier.py"),
        "--files", str(md_path),
        timeout=30,
    )
    if is_error(_cls):
        return _cls

    detected = _cls.get("sources", []) or []
    context = {
        "persona": persona,
        "memory_context": st.session_state.get("memory_context", {}),
        "entities": {"persona": persona, "question": f"Treinar com markdown do atelier {plan_id}"},
        "constraints": ["canonical_pipeline_first"],
        "detected_sources": detected,
        "room": "sala_de_aula",
    }
    return run_tool(
        str(TOOLS_DIR / "meta_planner.py"),
        "--goal", f"Ingerir e memorizar conteúdo (arquivo local) para a persona {persona}",
        "--persona", persona,
        "--context-json", json.dumps(context),
        timeout=120,
    )


def _save_generated_answer_as_learning(persona: str) -> dict:
    answer = (st.session_state.get("last_generated_answer") or "").strip()
    goal = (st.session_state.get("last_generated_goal") or "").strip()
    if not answer:
        return {"error": "Não há conteúdo gerado recente para salvar."}

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    short_goal = goal[:80] if goal else "conteudo_gerado"
    title = f"Aprendizado gerado no Atelier - {short_goal}".strip(" -")
    fname = f"generated_learning_{ts}_{_slugify(short_goal)[:24]}.md"
    out_dir = DATA_DIR / "markdown" / persona
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / fname

    frontmatter = [
        "---",
        f"title: \"{title.replace('\\\"', '')}\"",
        "tags:",
        "  - aprendizado",
        "  - atelier",
        "source: atelier_generated",
        f"date_ingested: \"{datetime.now().isoformat()}\"",
        "---",
        "",
    ]
    out_file.write_text("\n".join(frontmatter) + answer + "\n", encoding="utf-8")

    result = run_tool(
        str(TOOLS_DIR / "ingestor.py"),
        "--file", str(out_file),
        "--collection", persona,
        timeout=240,
    )
    if is_error(result):
        return result
    result["file"] = str(out_file)
    return result


def _publish_next_pipeline_suggestions(exec_result: dict, goal_hint: str = "") -> None:
    suggestions = exec_result.get("next_pipeline_suggestions", []) or []
    if not suggestions:
        st.session_state.post_pipeline_suggestions = []
        return

    st.session_state.post_pipeline_suggestions = suggestions
    if goal_hint:
        st.session_state.last_generated_goal = goal_hint

    lines = ["🔁 **Próximo passo sugerido:**"]
    for i, s in enumerate(suggestions, start=1):
        lines.append(f"{i}. {s.get('label', 'Opção')} — digite `opção {i}`")
    lines.append("Se preferir, escreva direto: `quero gerar um plano de aula de 5 dias ...`.")
    chat_add("assistant", "\n".join(lines), meta={"suggestion_cards": suggestions})


def _build_intent_chat_context(max_msgs: int = 8, max_chars: int = 2200) -> str:
    """Build compact recent chat context for intent parsing disambiguation."""
    history = st.session_state.get("chat_history", []) or []
    tail = history[-max_msgs:]
    lines: list[str] = []
    for msg in tail:
        role = "Usuário" if msg.get("role") == "user" else "Assistente"
        text = str(msg.get("text", "")).strip().replace("\n", " ")
        if not text:
            continue
        if len(text) > 260:
            text = text[:260] + "..."
        lines.append(f"{role}: {text}")
    out = "\n".join(lines)
    return out[:max_chars]


# ---------------------------------------------------------------------------
# Modais (st.dialog)
# ---------------------------------------------------------------------------

_TASK_ICONS = {
    "done": "✅",
    "skipped": "⏭️",
    "pending": "⏳",
    "error": "❌",
    "processing": "🔄",
}
_TASK_LABELS = {
    "download": "DL",
    "transcribe": "TR",
    "format": "FMT",
    "interpret": "INT",
    "chunk": "CHK",
    "embed": "EMB",
}


@st.dialog("🧠 Memórias", width="large")
def memories_modal(persona: str) -> None:
    """Modal com gerenciamento de documentos da memória da persona."""
    st.markdown(f"Persona: **{persona}**")

    docs = read_persona_docs(persona)
    if not docs:
        st.info("Nenhum documento armazenado nesta persona.")
        return

    search = st.text_input("🔍 Filtrar", placeholder="Pesquise por título, tag ou assunto…", key="mem_search")

    if search:
        q = search.lower()
        docs = [
            d for d in docs
            if q in d.get("title", "").lower()
            or q in " ".join(d.get("tags", [])).lower()
            or q in (d.get("summary") or "").lower()
        ]

    # Agrupa por primeiro tag (categoria)
    categories: dict[str, list] = {}
    for doc in docs:
        tags = doc.get("tags") or []
        cat = str(tags[0]).replace("_", " ").title() if tags else "Sem categoria"
        categories.setdefault(cat, []).append(doc)

    st.caption(f"**{len(docs)}** documento(s) · **{len(categories)}** categoria(s)")

    if not docs:
        st.info("Nenhum resultado para o filtro.")
        return

    for cat, cat_docs in sorted(categories.items()):
        with st.expander(f"🏷️ **{cat}** — {len(cat_docs)} doc(s)", expanded=True):
            for doc in cat_docs:
                doc_id = doc.get("id", "")
                title = doc.get("title") or Path(doc["_file"]).stem
                md_file = doc["_file"]

                c_info, c_del = st.columns([10, 1])
                with c_info:
                    st.markdown(f"**{title}**")
                    if doc.get("summary"):
                        st.caption(doc["summary"][:250])
                    tags_list = doc.get("tags") or []
                    meta_parts = []
                    if tags_list:
                        meta_parts.append("🏷️ " + " · ".join(str(t) for t in tags_list[:8]))
                    created = (doc.get("created") or doc.get("date_ingested") or "")[:10]
                    if created:
                        meta_parts.append(f"📅 {created}")
                    if doc.get("source_url"):
                        meta_parts.append(f"[🔗 Fonte]({doc['source_url']})")
                    if meta_parts:
                        st.caption("  ·  ".join(meta_parts[:3]))
                with c_del:
                    btn_key = f"del__{doc_id or Path(md_file).stem}"
                    if st.button("🗑️", key=btn_key, help=f"Excluir '{title}' da memória"):
                        if doc_id:
                            res = delete_doc_from_memory(persona, doc_id, md_file)
                        else:
                            # Fallback: usa lobotomizer com título exato
                            res = run_tool(
                                str(TOOLS_DIR / "lobotomizer.py"),
                                "--persona", persona, "--query", title, "--confirm",
                                timeout=60,
                            )
                        if res.get("error"):
                            st.error(res["error"])
                        else:
                            n = res.get("deleted_chunks", 0) or res.get("deleted_chunks", 0)
                            st.success(f"Removido ({n} chunk(s))")
                            st.rerun()

                st.divider()


@st.dialog("📦 Controle de Batches", width="large")
def batches_modal(persona: str) -> None:
    """Modal de controle e reprocessamento de batches."""
    from tools.batch_manager import AppConfig as BMConfig, load_batch, list_batches

    bm_cfg = BMConfig()
    batch_ids = list_batches(persona, bm_cfg)

    if not batch_ids:
        st.info(f"Nenhum batch encontrado para **{persona}**.")
        return

    st.markdown(f"Persona: **{persona}** · **{len(batch_ids)}** batch(es)")
    st.caption("Selecione um batch para ver detalhes e reprocessar itens com falha.")

    # Mostra do mais recente para o mais antigo
    for bid in batch_ids:
        try:
            batch = load_batch(bid, persona, bm_cfg)
        except Exception:
            continue

        items = batch.get("items", [])
        created = (batch.get("created") or "")[:16]
        source = str(batch.get("source_url") or "")
        source_short = source.split("/")[-1][:50] if source else "—"

        # Conta status de tarefas (ex: itens com qualquer task pending)
        pending_items = [
            it for it in items
            if any(
                v == "pending"
                for k, v in (it.get("tasks") or {}).items()
                if k not in ("download", "transcribe")
            )
        ]
        all_ok = len(pending_items) == 0

        badge = "✅ completo" if all_ok else f"⏳ {len(pending_items)} item(s) pendente(s)"
        header = f"**{bid}** — {created} — {source_short} — {badge}"

        with st.expander(header, expanded=not all_ok):
            # Botões de ação no topo do expander
            bc1, bc2, bc3 = st.columns([2, 2, 4])
            with bc1:
                if st.button("▶️ Reprocessar tudo", key=f"rp_all_{bid}",
                             help="Roda format → interpret → ingest para todos os itens"):
                    all_indices = [it.get("index", i) for i, it in enumerate(items)]
                    st.session_state["_batch_reprocess"] = {
                        "batch_id": bid, "persona": persona,
                        "indices": all_indices, "label": f"Tudo ({len(all_indices)} itens)",
                    }
                    st.session_state.show_batches_modal = False
                    st.rerun()
            with bc2:
                if pending_items:
                    pend_indices = [it.get("index", i) for i, it in enumerate(pending_items)]
                    if st.button(f"▶️ Só pendentes ({len(pend_indices)})", key=f"rp_pend_{bid}",
                                 help="Roda apenas itens com tarefas incompletas"):
                        st.session_state["_batch_reprocess"] = {
                            "batch_id": bid, "persona": persona,
                            "indices": pend_indices,
                            "label": f"Pendentes ({len(pend_indices)} itens)",
                        }
                        st.session_state.show_batches_modal = False
                        st.rerun()

            st.divider()

            # Lista de itens
            for it in items:
                idx = it.get("index", 0)
                title = it.get("title", f"Item {idx}")
                tasks = it.get("tasks") or {}
                outputs = it.get("tool_outputs") or {}

                # Linha: título + badges de tasks
                t_col, a_col = st.columns([7, 2])
                with t_col:
                    st.markdown(f"**[{idx}]** {title}")

                    # Pipeline de tasks como badges coloridas
                    task_badges = []
                    for task_key in ("download", "transcribe", "format", "interpret", "chunk", "embed"):
                        status = tasks.get(task_key, "pending")
                        icon = _TASK_ICONS.get(status, "❓")
                        label = _TASK_LABELS.get(task_key, task_key)
                        task_badges.append(f"{icon}`{label}`")
                    st.caption("  ".join(task_badges))

                with a_col:
                    has_pending = any(
                        v == "pending"
                        for k, v in tasks.items()
                        if k not in ("download", "transcribe")
                    )
                    if has_pending:
                        if st.button(f"▶️", key=f"rp_item_{bid}_{idx}",
                                     help=f"Reprocessar item {idx}"):
                            st.session_state["_batch_reprocess"] = {
                                "batch_id": bid, "persona": persona,
                                "indices": [idx],
                                "label": f"Item {idx}: {title[:40]}",
                            }
                            st.session_state.show_batches_modal = False
                            st.rerun()

                # Preview de arquivos fonte em colunas
                src_files: list[tuple[str, str]] = []
                if outputs.get("upload", {}).get("source_file"):
                    src_files.append(("📄 Fonte", str(outputs["upload"]["source_file"])))
                if outputs.get("upload", {}).get("copied_file"):
                    src_files.append(("📂 Cópia raw", str(outputs["upload"]["copied_file"])))
                if outputs.get("transcribe", {}).get("raw_file"):
                    src_files.append(("📝 Transcrição", str(outputs["transcribe"]["raw_file"])))
                if outputs.get("format", {}).get("markdown_file"):
                    src_files.append(("📋 Markdown", str(outputs["format"]["markdown_file"])))

                if src_files:
                    file_cols = st.columns(len(src_files))
                    for col, (lbl, path) in zip(file_cols, src_files):
                        with col:
                            p = Path(path)
                            exists = p.exists()
                            display = p.name
                            st.caption(f"**{lbl}**")
                            if exists:
                                st.code(display, language=None)
                                # Preview do conteúdo texto
                                if p.suffix in {".txt", ".md"} and p.stat().st_size < 50_000:
                                    with st.expander("👁️ Preview", expanded=False):
                                        try:
                                            st.text(p.read_text(encoding="utf-8", errors="ignore")[:800])
                                        except Exception:
                                            st.caption("(erro ao ler)")
                            else:
                                st.caption(f"~~{display}~~ _(não encontrado)_")

                st.divider()


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.title("🔥 Firekeeper")
    st.caption("Sistema de memória com IA")
    st.divider()

    personas = get_personas()
    persona_names = [p["name"] for p in personas]

    if not persona_names:
        st.warning("Nenhuma persona. Crie com:\n`python tools/persona_manager.py --create <nome>`")
        st.session_state.active_persona = ""
    else:
        prev_persona = st.session_state.active_persona
        default_idx = persona_names.index(prev_persona) if prev_persona in persona_names else 0
        selected_persona = st.selectbox(
            "Persona ativa",
            options=persona_names,
            index=default_idx,
            disabled=st.session_state.pipeline_running,
        )
        # Atualiza planos quando a persona muda
        if selected_persona != prev_persona:
            st.session_state.active_persona = selected_persona
            st.session_state.active_plan_id = None
            st.session_state.open_plans = _load_open_plans_for_persona(
                selected_persona,
                st.session_state.get("active_room", "sala_de_aula"),
            )
            st.session_state.chat_history = []  # limpa chat ao trocar persona
            st.session_state.pop("exec_plan_selector", None)
            # Persiste a seleção em disco
            try:
                (ROOT / "data" / ".last_persona").write_text(selected_persona, encoding="utf-8")
            except Exception:
                pass
            st.rerun()
        # Persiste sempre (em caso de primeiro load)
        try:
            (ROOT / "data" / ".last_persona").write_text(selected_persona, encoding="utf-8")
        except Exception:
            pass
        st.session_state.active_persona = selected_persona

    st.divider()

    st.caption("📎 Arquivos para treino")
    sidebar_uploads = st.file_uploader(
        "Arquivos",
        type=["mp3", "wav", "m4a", "aac", "ogg", "txt", "pdf",
              "jpg", "jpeg", "png", "webp", "gif"],
        accept_multiple_files=True,
        label_visibility="collapsed",
        key="sidebar_uploader",
    )
    # Sincroniza pasta de uploads com o widget automaticamente (sem botão)
    if st.session_state.active_persona:
        _up_dir = ROOT / "data" / "uploads" / st.session_state.active_persona
        _up_dir.mkdir(parents=True, exist_ok=True)
        _widget_names = {f.name for f in (sidebar_uploads or [])}
        # Remove do disco arquivos que foram removidos do widget
        for _existing in list(_up_dir.iterdir()):
            if _existing.name not in _widget_names:
                _existing.unlink(missing_ok=True)
                print(f"[app] upload removido: {_existing.name}", file=__import__('sys').stderr, flush=True)
        # Salva arquivos novos
        for _f in (sidebar_uploads or []):
            _dest = _up_dir / _f.name
            if not _dest.exists():
                _dest.write_bytes(_f.getbuffer())
                print(f"[app] upload salvo: {_dest}", file=__import__('sys').stderr, flush=True)
    if sidebar_uploads:
        st.caption(f"✅ {len(sidebar_uploads)} arquivo(s) prontos.")

    st.divider()

    # Seletor de ambiente
    _room_keys = list(_ROOMS_UI.keys())
    _room_labels = [v["label"] for v in _ROOMS_UI.values()]
    _cur_room = st.session_state.get("active_room", "sala_de_aula")
    _room_idx = _room_keys.index(_cur_room) if _cur_room in _room_keys else 0
    _sel_room = st.selectbox(
        "Ambiente",
        options=_room_keys,
        format_func=lambda k: _ROOMS_UI[k]["label"],
        index=_room_idx,
        key="room_selector",
        label_visibility="visible",
    )
    if _sel_room != _cur_room:
        _old_pid = st.session_state.get("active_plan_id")
        if _old_pid:
            st.session_state.setdefault("plan_chat_histories", {})
            st.session_state["plan_chat_histories"][_old_pid] = list(st.session_state.chat_history)
        st.session_state.active_room = _sel_room
        st.session_state.open_plans = _load_open_plans_for_persona(
            st.session_state.active_persona,
            _sel_room,
        )
        st.session_state.active_plan_id = None
        st.session_state.chat_history = []  # ao trocar de sala, começa sempre em <Novo>
        st.session_state.pop("exec_plan_selector", None)
        st.rerun()
    st.caption(_ROOMS_UI[_sel_room]["description"])

    if _sel_room == "atelie":
        _edit_mode_opts = ["hybrid", "patch", "rewrite"]
        _edit_mode_labels = {
            "hybrid": "Hybrid (padrão inteligente)",
            "patch": "Patch (ajusta só trechos)",
            "rewrite": "Rewrite (reescreve completo)",
        }
        _cur_mode = str(st.session_state.get("atelier_edit_mode", "hybrid"))
        if _cur_mode not in _edit_mode_opts:
            _cur_mode = "hybrid"
        _sel_mode = st.selectbox(
            "Modo de refinamento",
            options=_edit_mode_opts,
            index=_edit_mode_opts.index(_cur_mode),
            format_func=lambda v: _edit_mode_labels.get(v, v),
            key="atelier_edit_mode_selector",
        )
        st.session_state["atelier_edit_mode"] = _sel_mode

    # Seletor de personas para debate (apenas na Sala de Debates)
    if _sel_room == "sala_de_debates" and persona_names:
        _debate_personas = st.session_state.get("debate_personas", [])
        _debate_sel = st.multiselect(
            "👥 Personas no debate",
            options=persona_names,
            default=[p for p in _debate_personas if p in persona_names] or
                    ([persona_names[0]] if persona_names else []),
            key="debate_personas_selector",
        )
        st.session_state["debate_personas"] = _debate_sel[:3]

        _debate_topology = st.selectbox(
            "🔀 Dinâmica",
            options=["all_to_all", "random"],
            index=0 if st.session_state.get("debate_topology", "all_to_all") == "all_to_all" else 1,
            format_func=lambda v: "Todos respondem a todos" if v == "all_to_all" else "Aleatório a cada rodada",
            key="debate_topology_selector",
        )
        st.session_state["debate_topology"] = _debate_topology

        _debate_rounds = st.number_input(
            "❓ Quantidade de perguntas (1-10)",
            min_value=1,
            max_value=10,
            value=int(st.session_state.get("debate_rounds", 3)),
            step=1,
            key="debate_rounds_input",
        )
        st.session_state["debate_rounds"] = int(_debate_rounds)

        _max_depth = 2 if len(st.session_state["debate_personas"]) <= 2 else 1
        _depth_options = list(range(_max_depth + 1))
        _depth_labels = {0: "Sem réplica", 1: "Até réplicas", 2: "Até tréplicas"}
        _current_depth = min(int(st.session_state.get("debate_reply_depth", 1)), _max_depth)
        _depth = st.selectbox(
            "🗣️ Profundidade",
            options=_depth_options,
            index=_depth_options.index(_current_depth),
            format_func=lambda v: _depth_labels.get(v, str(v)),
            key="debate_reply_depth_selector",
        )
        st.session_state["debate_reply_depth"] = int(_depth)

        _questions_text = st.text_area(
            "📝 Perguntas do debate",
            value=st.session_state.get("debate_questions_text", ""),
            height=140,
            placeholder="Uma pergunta por linha. Se deixar vazio, o planner pedirá no início do debate.",
            key="debate_questions_textarea",
        )
        st.session_state["debate_questions_text"] = _questions_text

    st.divider()

    # Botões de modal: Memórias e Batches
    _btn_mem, _btn_bat = st.columns(2)
    with _btn_mem:
        if st.button(
            "🧠 Memórias",
            use_container_width=True,
            disabled=not st.session_state.active_persona,
            help="Ver e gerenciar documentos na memória da persona",
        ):
            st.session_state.show_memories_modal = True
            st.rerun()
    with _btn_bat:
        if st.button(
            "📦 Batches",
            use_container_width=True,
            disabled=not st.session_state.active_persona,
            help="Ver e reprocessar batches de ingestão",
        ):
            st.session_state.show_batches_modal = True
            st.rerun()

    # Abre os modais se solicitado
    if st.session_state.get("show_memories_modal") and st.session_state.active_persona:
        st.session_state.show_memories_modal = False
        memories_modal(st.session_state.active_persona)

    if st.session_state.get("show_batches_modal") and st.session_state.active_persona:
        st.session_state.show_batches_modal = False
        batches_modal(st.session_state.active_persona)

    st.divider()

    theme_keys = list(THEMES.keys())
    theme_labels = [THEMES[k]["label"] for k in theme_keys]
    selected_label = st.selectbox(
        "Tema",
        options=theme_labels,
        index=theme_keys.index(st.session_state.theme),
        disabled=st.session_state.pipeline_running,
    )
    chosen_theme = theme_keys[theme_labels.index(selected_label)]
    if chosen_theme != st.session_state.theme and not st.session_state.pipeline_running:
        st.session_state.theme = chosen_theme
        st.rerun()

    if st.session_state.pipeline_running:
        st.warning("⚙️ Pipeline em execução...")

    st.divider()
    _stop_label = "⏹ Parar operação" if st.session_state.pipeline_running else "⏹ Parar"
    if st.button(_stop_label, key="stop_btn", use_container_width=True,
                 help="Cancela a ação pendente e interrompe antes da próxima operação"):
        st.session_state.stop_requested = True
        if st.session_state.pending_action:
            st.session_state.pending_action = None
            chat_add("assistant", "⏹ Ação pendente cancelada.")
        st.rerun()

    st.caption("FASE 12 — v0.1")

# ---------------------------------------------------------------------------
# Handler de reprocessamento de batch (disparado pelos modais)
# ---------------------------------------------------------------------------

if st.session_state.get("_batch_reprocess"):
    _rp = st.session_state.pop("_batch_reprocess")
    _rp_bid = _rp["batch_id"]
    _rp_persona = _rp["persona"]
    _rp_indices = _rp["indices"]
    _rp_label = _rp.get("label", "itens selecionados")

    with st.status(f"♻️ Reprocessando {_rp_label}…", expanded=True) as _rp_status:
        _rp_result = process_specific_items(_rp_bid, _rp_persona, _rp_indices, _rp_status)

    if is_error(_rp_result):
        chat_add("assistant", f"❌ Reprocessamento falhou: {_rp_result['error']}")
    else:
        _n = _rp_result.get("chunks_inserted", 0)
        _ok = _rp_result.get("items_indexed", 0)
        chat_add(
            "assistant",
            f"♻️ Reprocessamento concluído — **{_ok}** item(s), **{_n}** fragmento(s) indexado(s).\n\n"
            f"Batch: `{_rp_bid}` · Persona: **{_rp_persona}**",
        )
    st.rerun()

# ---------------------------------------------------------------------------
# Layout principal: col_chat (esq) + col_exec (dir)
# ---------------------------------------------------------------------------


@st.dialog("📝 Debate", width="large")
def debate_modal(file_path: str) -> None:
    p = Path(file_path)
    if not p.exists() or not p.is_file():
        st.error(f"Arquivo não encontrado: {file_path}")
        return
    content = p.read_text(encoding="utf-8")
    st.caption(str(p))
    st.markdown(content)


col_chat, col_exec = st.columns([2, 1])

# Modal de debate: abrir no ciclo principal (fora da sidebar) para resposta imediata ao clique
if st.session_state.get("show_debate_modal") and st.session_state.get("active_debate_file"):
    st.session_state.show_debate_modal = False
    debate_modal(st.session_state.get("active_debate_file", ""))

with col_exec:
    _exec_room = st.session_state.get("active_room", "sala_de_aula")
    _active_plan_id = st.session_state.get("active_plan_id")
    _open_plans = st.session_state.get("open_plans", {})

    if _exec_room != "atelie":
        # Título com botão apagar plano
        _hdr_col, _del_col = st.columns([5, 1])
        with _hdr_col:
            st.subheader("📋 Execução")
        with _del_col:
            if _active_plan_id and _active_plan_id in _open_plans:
                if st.button("🗑", key="btn_delete_plan", help="Apagar este plano"):
                    # Remove do session_state e do plan_store (muda state para 'cancelled')
                    try:
                        _plan_persona = _open_plans[_active_plan_id].get("persona") or st.session_state.active_persona
                        sys.path.insert(0, str(TOOLS_DIR))
                        from plan_store import update_plan_state as _ups
                        _ups(_active_plan_id, _plan_persona, "cancelled")
                    except Exception:
                        pass
                    del st.session_state.open_plans[_active_plan_id]
                    st.session_state.active_plan_id = (
                        list(st.session_state.open_plans.keys())[-1]
                        if st.session_state.open_plans else None
                    )
                    st.rerun()

        # Selectbox de planos — sempre visível (exceto Atelier)
        _plan_options = ["(Novo)"] + [
            f"📋 {v.get('goal','')[:35]} [{v.get('state','')}]"
            for k, v in _open_plans.items()
        ]
        _plan_ids = [None] + list(_open_plans.keys())
        _cur_pid = st.session_state.get("active_plan_id")
        # Se um novo plano acabou de ser criado, força a seleção dele
        _force_pid = st.session_state.pop("_new_plan_select", None)
        if _force_pid and _force_pid in _plan_ids:
            _cur_pid = _force_pid
            st.session_state.active_plan_id = _force_pid
        _cur_idx = _plan_ids.index(_cur_pid) if _cur_pid in _plan_ids else 0
        # Evita warning do Streamlit: não setar Session State e index no mesmo render
        if "exec_plan_selector" not in st.session_state:
            st.session_state["exec_plan_selector"] = _cur_idx
        elif _force_pid and _force_pid in _plan_ids:
            st.session_state["exec_plan_selector"] = _cur_idx
        if "exec_plan_selector" in st.session_state:
            _sel_idx = st.selectbox(
                "Plano ativo",
                options=range(len(_plan_options)),
                format_func=lambda i: _plan_options[i],
                label_visibility="collapsed",
                key="exec_plan_selector",
            )
        else:
            _sel_idx = st.selectbox(
                "Plano ativo",
                options=range(len(_plan_options)),
                format_func=lambda i: _plan_options[i],
                index=_cur_idx,
                label_visibility="collapsed",
                key="exec_plan_selector",
            )
        if _plan_ids[_sel_idx] != st.session_state.get("active_plan_id"):
            # Salva histórico atual no plano antigo antes de trocar
            _old_pid = st.session_state.get("active_plan_id")
            if _old_pid:
                st.session_state.setdefault("plan_chat_histories", {})
                st.session_state["plan_chat_histories"][_old_pid] = list(st.session_state.chat_history)
            # Carrega histórico do novo plano (vazio se nunca teve)
            _new_pid = _plan_ids[_sel_idx]
            st.session_state.active_plan_id = _new_pid
            if _new_pid:
                st.session_state.chat_history = list(
                    st.session_state.get("plan_chat_histories", {}).get(_new_pid, [])
                )
            else:
                st.session_state.chat_history = []
            st.rerun()

        _active_plan_id = st.session_state.get("active_plan_id")
        _open_plans = st.session_state.get("open_plans", {})
    else:
        st.subheader("🎨 Atelier")
        st.caption("Processo fluido: planos ocultos na interface.")

    if _exec_room != "atelie" and _active_plan_id and _active_plan_id in _open_plans:
        _plan = _open_plans[_active_plan_id]
        _plan_persona = _plan.get("persona") or st.session_state.active_persona
        _plan = _sanitize_plan_consistency(_active_plan_id, _plan_persona, _plan)
        _state = _plan.get("state", "")
        _steps_preview = _plan.get("steps", [])
        _pending_count = sum(1 for s in _steps_preview if s.get("status", "pending") == "pending")
        # Badge de inconsistência: exibe quando sanity check corrigiu o plano nesta sessão
        if _active_plan_id in st.session_state.get("_sanity_fixed_plans", set()):
            st.markdown(
                "<div style='background:#7f1d1d;color:#fca5a5;border-radius:6px;"
                "padding:4px 10px;font-size:0.8rem;margin-bottom:6px;'>"
                "⚠️ <b>Inconsistente</b> — estado <code>done</code> com steps pendentes. Auto-corrigido para <code>running</code>."
                "</div>",
                unsafe_allow_html=True,
            )
        if str(_state).strip().lower() == "done" and _pending_count > 0:
            st.warning("⚠️ Sanity check: plano marcado como done, mas ainda há steps pendentes. Estado corrigido para running.")
        _state_icon = {
            "planning": "🧠",
            "running": "⚙️",
            "standby": "⏸",
            "resuming": "🔄",
            "done": "✅",
            "error": "❌",
        }.get(_state, "❓")
        st.markdown(f"**{_state_icon} {_plan.get('goal', _active_plan_id)[:60]}**")
        st.caption(f"ID: `{_active_plan_id}` · Estado: **{_state}**")
        _has_pending_steps = any(s.get("status", "pending") == "pending" for s in _steps_preview)

        _ctrl_col_stop, _ctrl_col_resume = st.columns(2)
        with _ctrl_col_stop:
            if st.button(
                "⏹ Parar",
                key=f"exec_stop_{_active_plan_id}",
                use_container_width=True,
                disabled=_state in {"done", "cancelled"},
                help="Pausa o plano atual e marca como standby",
            ):
                if st.session_state.get("pipeline_running"):
                    st.session_state.stop_requested = True
                    chat_add("assistant", f"⏹ Solicitação de parada enviada para o plano `{_active_plan_id}`.")
                else:
                    _pause_plan_from_exec_card(_active_plan_id, _plan_persona)
                st.rerun()

        with _ctrl_col_resume:
            if st.button(
                "▶️ Retomar",
                key=f"exec_resume_{_active_plan_id}",
                use_container_width=True,
                disabled=(not _has_pending_steps) or _state in {"done", "cancelled"} or st.session_state.get("pipeline_running", False),
                help="Executa novamente o plano a partir dos steps pendentes",
            ):
                st.session_state["_resume_plan_request"] = {
                    "plan_id": _active_plan_id,
                    "persona": _plan_persona,
                }
                st.rerun()

        _steps = _plan.get("steps", [])
        if _steps:
            for _idx, _s in enumerate(_steps):
                _si = {
                    "pending": "⏳",
                    "done": "✅",
                    "error": "❌",
                    "running": "⚙️",
                    "skipped": "⏭️",
                }.get(_s.get("status", "pending"), "⏳")
                _timer = _format_step_timer(_s)
                _col_step, _col_reset = st.columns([0.82, 0.18])
                with _col_step:
                    st.markdown(f"{_si} {_s.get('title') or _s.get('tool', '?')}{_timer}")
                with _col_reset:
                    if st.button(
                        "↺ daqui",
                        key=f"reset_from_{_active_plan_id}_{_idx}",
                        use_container_width=True,
                        disabled=_state in {"done", "cancelled"} or st.session_state.get("pipeline_running", False),
                        help="Marca este step e todos os seguintes como pendentes",
                    ):
                        st.session_state["_resume_from_step_request"] = {
                            "plan_id": _active_plan_id,
                            "persona": _plan_persona,
                            "step_index": _idx,
                        }
                        st.rerun()
            # Acumulado total de elapsed_seconds dos steps concluídos
            _done_statuses = {"done", "error", "skipped"}
            _total_elapsed = sum(
                float(_s.get("elapsed_seconds") or 0)
                for _s in _steps
                if _s.get("status") in _done_statuses and _s.get("elapsed_seconds") is not None
            )
            if _total_elapsed > 0:
                st.caption(f"⏱ Total: {_total_elapsed:.1f}s")
            _debate_file = _plan.get("debate_file", "")
            if _debate_file:
                st.caption(f"📝 {_debate_file}")
                _db_col_open, _db_col_down = st.columns(2)
                with _db_col_open:
                    if st.button("Abrir Debate", key=f"open_debate_{_active_plan_id}"):
                        st.session_state.active_debate_file = _debate_file
                        st.session_state.show_debate_modal = True
                        st.rerun()
                with _db_col_down:
                    try:
                        _db_bytes = Path(_debate_file).read_bytes()
                        st.download_button(
                            "Baixar Markdown",
                            data=_db_bytes,
                            file_name=Path(_debate_file).name,
                            mime="text/markdown",
                            key=f"download_debate_{_active_plan_id}",
                            use_container_width=True,
                        )
                    except Exception:
                        st.caption("⚠️ Não foi possível carregar o markdown para download.")
        else:
            st.caption("_(sem steps ainda)_")
    else:
        _exec_steps = st.session_state.get("execution_panel_steps", [])
        if _exec_steps:
            for _s in _exec_steps:
                _si = {"pending": "⏳", "done": "✅", "error": "❌", "running": "⚙️"}.get(
                    _s.get("status", "pending"), "⏳")
                _timer = _format_step_timer(_s)
                st.markdown(f"{_si} {_s.get('title') or _s.get('tool', '?')}{_timer}")
        else:
            _room = st.session_state.get("active_room", "sala_de_aula")
            if _room == "sala_de_aula":
                st.info("Nenhum plano ativo nesta sala. Inicie um novo treino para criar um plano de execução.")
            elif _room == "atelie":
                st.info(
                    "Nenhum plano ativo no Atelier.\n\n"
                    "Converse no chat para definir objetivo e formato. "
                    "Quando o plano estiver pronto, você escolhe iniciar ou refinar antes."
                )
            else:
                st.info("Nenhum plano de debate ativo. Descreva o tema no chat para montar um novo debate.")

    _room_exec = st.session_state.get("active_room", "sala_de_aula")
    _pid_exec = st.session_state.get("active_plan_id")
    _plan_exec = st.session_state.get("open_plans", {}).get(_pid_exec, {}) if _pid_exec else {}
    if _room_exec == "atelie":
        _persona_exec = (_plan_exec.get("persona") if _plan_exec else "") or st.session_state.active_persona
        _goal_exec = _plan_exec.get("goal", "") if _plan_exec else ""

        _md_path: Path | None = None
        if _pid_exec and _plan_exec:
            _md_path = _ensure_atelier_plan_md(_pid_exec, _persona_exec, goal=_goal_exec)
        else:
            _md_path = _latest_atelier_md_for_persona(_persona_exec)

        _md_content = _md_path.read_text(encoding="utf-8") if (_md_path and _md_path.exists()) else ""

        st.divider()
        st.caption("📝 Preview Markdown (Atelier)")
        if _md_path:
            st.caption(f"Arquivo: {_md_path.name}")
        if _md_content.strip():
            st.markdown(_md_content)
        else:
            st.caption("Rascunho vazio por enquanto.")

        _can_train = bool(_pid_exec and _plan_exec)
        _md_btn_train, _md_btn_down = st.columns(2)
        with _md_btn_train:
            if st.button(
                "Criar Plano de Treino",
                key=f"atelier_train_{_pid_exec or 'none'}",
                use_container_width=True,
                disabled=not _can_train,
                help="Disponível quando houver plano ativo do Atelier.",
            ):
                _train = _create_training_plan_from_atelier_md(_pid_exec, _persona_exec)
                if is_error(_train):
                    chat_add("assistant", f"❌ Falha ao criar plano de treino: {_train.get('error', 'erro desconhecido')}")
                else:
                    _tpid = _train.get("plan_id") or ((_train.get("plan") or {}).get("plan_id", ""))
                    chat_add(
                        "assistant",
                        "✅ Plano de treino criado na Sala de Aula. "
                        f"ID: `{_tpid}`. Ao mudar para a Sala de Aula, ele aparecerá no combo de planos.",
                    )
                st.rerun()
        with _md_btn_down:
            st.download_button(
                "Download",
                data=_md_content.encode("utf-8"),
                file_name=(_md_path.name if _md_path else "atelier_preview.md"),
                mime="text/markdown",
                key=f"atelier_md_download_{_pid_exec or 'none'}",
                use_container_width=True,
                disabled=not bool(_md_content.strip()),
            )

    st.divider()
    if st.session_state.get("active_room", "sala_de_aula") == "sala_de_debates":
        st.caption("📚 Debates concluídos")
        _saved_debates = _list_saved_debates()
        if _saved_debates:
            _debate_labels = [p.name for p in _saved_debates]
            _selected_label = st.selectbox(
                "Selecionar debate",
                options=_debate_labels,
                key="saved_debate_selector",
                label_visibility="collapsed",
            )
            _selected_file = next((p for p in _saved_debates if p.name == _selected_label), None)
            if _selected_file:
                st.caption(str(_selected_file))
                _hist_open_col, _hist_down_col = st.columns(2)
                with _hist_open_col:
                    if st.button("Abrir Debate", key=f"open_saved_debate_{_selected_file.name}"):
                        st.session_state.active_debate_file = str(_selected_file)
                        st.session_state.show_debate_modal = True
                        st.rerun()
                with _hist_down_col:
                    st.download_button(
                        "Baixar Markdown",
                        data=_selected_file.read_bytes(),
                        file_name=_selected_file.name,
                        mime="text/markdown",
                        key=f"download_saved_debate_{_selected_file.name}",
                        use_container_width=True,
                    )
        else:
            st.caption("Nenhum debate salvo ainda.")

    # Botão ligar/desligar meta_planner
    st.divider()
    _use_planner = st.checkbox(
        "🧠 Usar meta_planner",
        value=st.session_state.get("use_planner", True),
        help="Liga o planejamento automático para intents complexas",
    )
    if _use_planner != st.session_state.get("use_planner"):
        st.session_state.use_planner = _use_planner
        st.rerun()

    _trace_plan_id = st.session_state.get("last_tools_trace_plan_id", "")
    _trace_steps = st.session_state.get("last_tools_trace", [])
    if _trace_steps and (_trace_plan_id == (st.session_state.get("active_plan_id") or "")):
        st.divider()
        st.caption("🛠️ Rastro técnico da última execução")
        with st.expander("Ver tools/modelos usados", expanded=False):
            st.markdown(_build_tools_trace_markdown(_trace_steps))


with col_chat:
    # (standby banner movido para abaixo das mensagens)
    _active_pid = st.session_state.get("active_plan_id")
    _is_standby = False
    _is_error_standby = False
    if _active_pid and _active_pid in st.session_state.get("open_plans", {}):
        _plan_state = st.session_state.open_plans[_active_pid].get("state", "")
        if _plan_state == "standby":
            _reason = st.session_state.open_plans[_active_pid].get("pending_reason", "")
            _is_error_standby = _reason.startswith("Erro no step") or _reason.startswith("Muitos erros")
            if not _is_error_standby:
                _is_standby = True

# ---------------------------------------------------------------------------
# Área de chat principal
# ---------------------------------------------------------------------------

with col_chat:
    _chat_room = st.session_state.get("active_room", "sala_de_aula")
    _chat_room_ui = _ROOMS_UI.get(_chat_room, _ROOMS_UI["sala_de_aula"])
    st.subheader(_chat_room_ui["label"])
    st.caption(f"Ambiente atual: {_chat_room_ui['title']}")
    st.divider()

    for idx, msg in enumerate(st.session_state.chat_history):
        with st.chat_message(msg["role"]):
            st.markdown(msg["text"])
            _cards = msg.get("suggestion_cards") or []
            if _cards:
                _cols = st.columns(min(3, len(_cards)))
                for _i, _card in enumerate(_cards):
                    _label = str(_card.get("label") or f"Opção {_i + 1}")
                    _cmd = str(_card.get("command") or f"opção {_i + 1}")
                    with _cols[_i % len(_cols)]:
                        st.caption(_label)
                        if st.button(f"▶️ Opção {_i + 1}", key=f"suggest_card_{idx}_{_i}", use_container_width=True):
                            st.session_state["_quick_input"] = f"opção {_i + 1}" if _cmd else f"opção {_i + 1}"
                            st.rerun()
            if msg.get("collapsible_markdown"):
                with st.expander(msg.get("collapsible_label", "Expandir conteúdo"), expanded=False):
                    st.markdown(msg.get("collapsible_markdown", ""))
            if msg.get("sources"):
                with st.popover(f"📄 Ver {len(msg['sources'])} trecho(s) consultado(s)"):
                    for i, s in enumerate(msg["sources"], start=1):
                        title = s.get("title") or s.get("source_url") or Path(s.get("file", "")).stem or f"Trecho {i}"
                        st.markdown(f"**Trecho {i} — {title}**")
                        txt = (s.get("text") or s.get("snippet") or "").strip()
                        if txt:
                            st.write(txt)
                        if s.get("source_url"):
                            st.markdown(f"[Abrir fonte]({s.get('source_url')})")
                        if s.get("file"):
                            rel = _os.path.relpath(s.get("file"), str(ROOT))
                            st.markdown(f"Arquivo: `{rel}` — Persona: **{s.get('persona','')}**")
                        st.divider()

    # Standby banner: aparece ABAIXO das mensagens de chat
    if _active_pid and _active_pid in st.session_state.get("open_plans", {}):
        if _is_error_standby:
            _reason = st.session_state.open_plans[_active_pid].get("pending_reason", "")
            st.error(f"❌ **Plano com erro:** {_reason}")
            st.caption("Use o botão 🗑 para apagar este plano e iniciar um novo.")
        elif _is_standby:
            _reason = st.session_state.open_plans[_active_pid].get("pending_reason", "")
            st.warning(f"⏸ **Plano aguardando:** {_reason or 'informações necessárias'}")
            st.caption("Envie o(s) arquivo(s) pela barra lateral 📎 e depois envie uma mensagem no chat para continuar.")

# ---------------------------------------------------------------------------
# Ingest em tela cheia (executado fora de qualquer coluna — largura total)
# ---------------------------------------------------------------------------

if st.session_state.get("_pending_ingest"):
    _ingest_action = st.session_state.pop("_pending_ingest")
    _do_ingest(_ingest_action)
    st.session_state.pipeline_running = False
    st.rerun()

if st.session_state.get("_pending_lobotomize"):
    _lobo_action = st.session_state.pop("_pending_lobotomize")
    _do_lobotomize(_lobo_action)
    st.rerun()

if st.session_state.get("_resume_plan_request"):
    _rq = st.session_state.pop("_resume_plan_request")
    with col_chat:
        _resume_plan_from_exec_card(
            _rq.get("plan_id", ""),
            _rq.get("persona", st.session_state.active_persona),
            status_container=col_chat,
        )
    st.rerun()

if st.session_state.get("_resume_from_step_request"):
    _rq = st.session_state.pop("_resume_from_step_request")
    _mark_plan_pending_from_step(
        _rq.get("plan_id", ""),
        _rq.get("persona", st.session_state.active_persona),
        int(_rq.get("step_index", 0)),
    )
    st.rerun()

# ---------------------------------------------------------------------------
# Card de confirmação pendente
# ---------------------------------------------------------------------------

if st.session_state.pending_action:
    pending = st.session_state.pending_action
    _ptype = str(pending.get("type", ""))
    persona_p = pending.get("persona", st.session_state.get("active_persona", ""))
    source = pending.get("source_label", "")
    preview = pending.get("preview", "")

    if _ptype == "lobotomize":
        # Card especial para confirmação de deleção de memória
        docs = pending.get("docs", [])
        query = pending.get("query", "")
        scope_msg = f" sobre **\"{query}\"**" if query else ""
        doc_lines = []
        for d in docs[:10]:
            line = f"- **{d['title']}** ({d['chunks']} fragmento(s))"
            if d.get("source_url"):
                line += f" — [{d['source_url'][:60]}...]({d['source_url']})"
            doc_lines.append(line)
        if len(docs) > 10:
            doc_lines.append(f"- _(e mais {len(docs) - 10} documento(s)...)_")
        doc_list = "\n".join(doc_lines) if doc_lines else "_(nenhum documento listado)_"
        total_chunks = sum(d.get("chunks", 0) for d in docs)

        with st.chat_message("assistant"):
            st.markdown(
                f"⚠️ **Você está prestes a apagar a memória{scope_msg} de {persona_p}.**\n\n"
                f"**Documentos que serão removidos ({len(docs)}) — {total_chunks} fragmento(s) total:**\n\n"
                f"{doc_list}\n\n"
                f"**Essa ação é irreversível. Confirma?**"
            )
            c1, c2, _ = st.columns([1, 1, 5])
            with c1:
                if st.button(
                    "🗑️ Sim, apagar",
                    type="primary",
                    key="lobo_confirm_yes",
                ):
                    action = st.session_state.pending_action
                    st.session_state.pending_action = None
                    chat_add("user", "Sim, apagar.")
                    st.session_state["_pending_lobotomize"] = action
                    st.rerun()
            with c2:
                if st.button("❌ Cancelar", key="lobo_confirm_no"):
                    st.session_state.pending_action = None
                    chat_add("user", "Cancelar.")
                    chat_add("assistant", "Ok, não apaguei nada. A memória permanece intacta.")
                    st.rerun()
    elif _ptype == "atelier_start_plan":
        _plan_id = str(pending.get("plan_id", "")).strip()
        _plan_preview = str(pending.get("plan_preview", "")).strip()
        with st.chat_message("assistant"):
            st.markdown(
                f"🎨 **Plano do Atelier pronto para iniciar**\n\n"
                f"Plano: `{_plan_id}`\n\n"
                f"{_plan_preview}\n\n"
                f"Deseja iniciar agora ou prefere refinar no chat antes de executar?"
            )
            c1, c2, _ = st.columns([1, 1, 5])
            with c1:
                if st.button(
                    "▶️ Iniciar plano",
                    type="primary",
                    key="atelier_plan_start_yes",
                    disabled=st.session_state.pipeline_running,
                ):
                    action = st.session_state.pending_action
                    st.session_state.pending_action = None
                    chat_add("user", "Iniciar plano do Atelier.")
                    st.session_state["_resume_plan_request"] = {
                        "plan_id": action.get("plan_id", ""),
                        "persona": action.get("persona", st.session_state.active_persona),
                    }
                    st.rerun()
            with c2:
                if st.button(
                    "✏️ Refinar antes",
                    key="atelier_plan_start_no",
                    disabled=st.session_state.pipeline_running,
                ):
                    st.session_state.pending_action = None
                    chat_add("user", "Refinar antes de iniciar.")
                    chat_add(
                        "assistant",
                        "Perfeito. Me diga os ajustes e eu refino o plano antes de executar.",
                    )
                    st.rerun()
    else:
        with st.chat_message("assistant"):
            st.markdown(
                f"**Conteúdo obtido de `{source}` para a memória de {persona_p}:**\n\n"
                f"```\n{preview[:400]}\n```\n\n"
                f"**Deseja guardar isso na memória?**"
            )
            # Exibe screenshots capturadas (web_search / site_analyzer)
            _batch_id = pending.get("batch_id", "")
            if _batch_id:
                _shots = collect_batch_screenshots(_batch_id, persona_p)
                if _shots:
                    st.caption(f"📷 {len(_shots)} screenshot(s) capturada(s):")
                    _cols = st.columns(min(len(_shots), 3))
                    for _i, _img_path in enumerate(_shots):
                        with _cols[_i % 3]:
                            st.image(_img_path, use_column_width=True)
            c1, c2, _ = st.columns([1, 1, 5])
            with c1:
                if st.button(
                    "✅ Sim, guardar",
                    type="primary",
                    key="confirm_yes",
                    disabled=st.session_state.pipeline_running,
                ):
                    action = st.session_state.pending_action
                    st.session_state.pending_action = None
                    st.session_state.pipeline_running = True
                    chat_add("user", "Sim, guardar.")
                    st.session_state["_pending_ingest"] = action
                    st.rerun()
            with c2:
                if st.button(
                    "❌ Não",
                    key="confirm_no",
                    disabled=st.session_state.pipeline_running,
                ):
                    st.session_state.pending_action = None
                    chat_add("user", "Não, descartar.")
                    chat_add(
                        "assistant",
                        "Ok, não indexei. O conteúdo bruto permanece em `data/raw/` "
                        "caso queira recuperar depois.",
                    )
                    st.rerun()

# ---------------------------------------------------------------------------
# Entrada do usuário
# ---------------------------------------------------------------------------

_chat_typed_input = st.chat_input(
    "Mensagem... (ex: guarda https://... na memória do Romano  |  o que o Romano sabe sobre...?)",
    disabled=st.session_state.pipeline_running,
)

_quick_input = str(st.session_state.pop("_quick_input", "") or "").strip()
user_input = _chat_typed_input or _quick_input

if not user_input:
    st.stop()

chat_add("user", user_input)
active_persona = st.session_state.active_persona

if st.session_state.get("active_room", "sala_de_aula") == "atelie":
    _pid_user_md = st.session_state.get("active_plan_id")
    _plan_user_md = st.session_state.get("open_plans", {}).get(_pid_user_md, {}) if _pid_user_md else {}
    if _pid_user_md and _plan_user_md:
        _persona_user_md = _plan_user_md.get("persona") or active_persona
        _append_atelier_md(
            _pid_user_md,
            _persona_user_md,
            "user",
            user_input,
            goal=_plan_user_md.get("goal", ""),
        )

# Se há ação pendente, testa confirm/reject primeiro
if st.session_state.pending_action:
    lower = user_input.strip().lower()
    first = lower.split()[0] if lower.split() else ""

    CONFIRM_SET = {"sim", "s", "pode", "vai", "ok", "confirma", "confirmo", "guarda", "salva", "yes", "bora"}
    REJECT_SET = {"não", "nao", "n", "cancela", "para", "desiste", "esquece", "ignora", "no", "deixa"}

    if first in CONFIRM_SET:
        action = st.session_state.pending_action
        st.session_state.pending_action = None
        if action.get("type") == "lobotomize":
            chat_add("user", "Sim, apagar.")
            st.session_state["_pending_lobotomize"] = action
        elif action.get("type") == "atelier_start_plan":
            chat_add("user", "Iniciar plano do Atelier.")
            st.session_state["_resume_plan_request"] = {
                "plan_id": action.get("plan_id", ""),
                "persona": action.get("persona", st.session_state.active_persona),
            }
        else:
            st.session_state.pipeline_running = True
            chat_add("user", "Sim, guardar.")
            st.session_state["_pending_ingest"] = action
        st.rerun()
    elif first in REJECT_SET:
        pending_type = st.session_state.pending_action.get("type", "teach")
        st.session_state.pending_action = None
        chat_add("user", "Não.")
        if pending_type == "lobotomize":
            chat_add("assistant", "Ok, não apaguei nada. A memória permanece intacta.")
        elif pending_type == "atelier_start_plan":
            chat_add("assistant", "Perfeito. Vamos refinar o plano no chat antes de iniciar.")
        else:
            chat_add(
                "assistant",
                "Ok, descartei. Conteúdo bruto permanece em `data/raw/` para referência futura.",
            )
        st.rerun()
    else:
        # Novo comando enquanto havia pendência — cancela e processa novo comando
        st.session_state.pending_action = None
        chat_add("assistant", "ℹ️ Cancelei a ação anterior. Processando novo comando...")

# Sugestões pós-pipeline (ex.: opção 1 / opção 2)
_suggestions = st.session_state.get("post_pipeline_suggestions", []) or []
_active_pid_pre = st.session_state.get("active_plan_id")
_has_standby_pre = (
    _active_pid_pre
    and _active_pid_pre in st.session_state.get("open_plans", {})
    and st.session_state.open_plans[_active_pid_pre].get("state") in {"standby", "resuming"}
)
_intent_input = user_input
if _suggestions and not _has_standby_pre:
    _m_opt = re.search(r"\b(?:op(?:ç|c)ão|option)\s*(\d{1,2})\b", user_input.strip().lower())
    _idx = -1
    if _m_opt:
        _idx = int(_m_opt.group(1)) - 1
    else:
        _low = user_input.strip().lower()
        for _j, _cand in enumerate(_suggestions):
            _cmd_c = str(_cand.get("command", "")).strip().lower()
            _lbl_c = str(_cand.get("label", "")).strip().lower()
            if _cmd_c and (_low == _cmd_c or _cmd_c in _low):
                _idx = _j
                break
            if _lbl_c and _lbl_c in _low:
                _idx = _j
                break
    if _idx >= 0:
        if 0 <= _idx < len(_suggestions):
            _selected = _suggestions[_idx]
            _stype = str(_selected.get("type", "prompt")).strip()
            if _stype == "save_learning":
                _save = _save_generated_answer_as_learning(active_persona)
                if is_error(_save):
                    chat_add("assistant", f"❌ Falha ao guardar aprendizado: {_save['error']}")
                else:
                    _chunks = int(_save.get("chunks_inserted", 0) or 0)
                    _file = str(_save.get("file", ""))
                    chat_add(
                        "assistant",
                        f"✅ Aprendizado guardado na memória de **{active_persona}** ({_chunks} chunk(s)).\n\nArquivo: `{_file}`",
                    )
                    st.session_state.post_pipeline_suggestions = []
                st.rerun()
            _intent_input = str(_selected.get("command", "")).strip() or user_input
            chat_add("assistant", f"🎯 Aplicando sugestão {_idx + 1}: {_selected.get('label', 'opção')}")
            st.session_state.post_pipeline_suggestions = []

_room_now = st.session_state.get("active_room", "sala_de_aula")
_is_internal_pipeline_cmd = bool(re.match(r"^atelier_[a-z0-9_]+(\s+--persona\s+\S+)?$", _intent_input.strip().lower()))
if _room_now == "atelie" and _is_internal_pipeline_cmd:
    _active_pid_hint = st.session_state.get("active_plan_id")
    if _active_pid_hint and _active_pid_hint in st.session_state.get("open_plans", {}):
        chat_add(
            "assistant",
            "Esse comando é o nome interno de uma pipe do Atelier. "
            "Descreva o ajuste desejado no conteúdo e eu refino o plano atual.",
        )
        st.rerun()
    _intent_input = f"criar conteúdo no atelier com base na memória: {_intent_input.strip()}"

# Interpreta intenção via intent_parser
with st.spinner("Interpretando..."):
    _chat_context_for_intent = _build_intent_chat_context()
    intent = run_tool(
        str(TOOLS_DIR / "intent_parser.py"),
        "--message", _intent_input,
        *(["--chat-context", _chat_context_for_intent] if _chat_context_for_intent else []),
        *(["--persona", active_persona] if active_persona else []),
        timeout=60,
    )

if is_error(intent):
    chat_add("assistant", f"❌ Erro ao interpretar: {intent['error']}")
    st.rerun()

# Verifica se o usuário pediu para parar enquanto a interpretação ocorria
if st.session_state.pop("stop_requested", False):
    chat_add("assistant", "⏹ Operação interrompida antes de iniciar.")
    st.rerun()

action = intent.get("action", "unknown")
intent_persona = (intent.get("persona") or "").strip() or active_persona
url = (intent.get("url") or "").strip()
question = (intent.get("question") or "").strip() or _intent_input

# Verifica standby antes de qualquer filtro de ambiente
_active_pid = st.session_state.get("active_plan_id")
_is_standby_routing = (
    _active_pid
    and _active_pid in st.session_state.get("open_plans", {})
    and st.session_state.open_plans[_active_pid].get("state") in {"standby", "resuming"}
)

# ---------------------------------------------------------------------------
# Filtro e routing por ambiente
# ---------------------------------------------------------------------------
_active_room = st.session_state.get("active_room", "sala_de_aula")

_INGEST_ACTIONS = {"teach"}

# Real sources: only actual URLs or file paths — NOT the "__local_files__" placeholder
# (that placeholder fires when the word 'arquivo' appears in the message, unrelated to real files).
_url_sources = [s for s in intent.get("detected_sources", []) if s != "__local_files__"]
_has_real_sources = bool(url) or bool(_url_sources)

_looks_creative_request = bool(re.search(
    r"\b(palestra|aula|roteiro|script|escreva|crie|criar|texto|topicos|t[oó]picos|resumo|resuma|muda|mude|ajusta|ajuste|inclua|incluir|acrescente|refina|refine|melhore|continue)\b",
    user_input,
    flags=re.IGNORECASE,
))

# Atelier: reclassify misrouted intents and ALWAYS use meta_planner for creative tasks.
# This handles cases like 'arquivo' triggering LOCAL_FILE_PATTERN in intent_parser.
if _active_room == "atelie":
    # teach without a real URL = user wants to create content, not ingest files
    if action in _INGEST_ACTIONS and not bool(url):
        action = "ask"
        intent["action"] = "ask"
        intent["question"] = user_input
        intent["goal"] = user_input
    # creative ask ALWAYS goes through meta_planner (memory_profile → reasoner)
    if action == "ask" and _looks_creative_request:
        intent["requires_plan"] = True
        if not intent.get("goal"):
            intent["goal"] = user_input
        constraints = intent.get("constraints", []) or []
        if "atelier_creation_from_memory" not in constraints:
            constraints.append("atelier_creation_from_memory")
        intent["constraints"] = constraints

    # Com plano ativo no Atelier, qualquer pedido textual vira refinamento contínuo
    # para manter edição indefinida do markdown atual.
    _active_pid_ctx = st.session_state.get("active_plan_id")
    _has_active_plan_ctx = bool(_active_pid_ctx and _active_pid_ctx in st.session_state.get("open_plans", {}))
    if action == "ask" and _has_active_plan_ctx and not bool(url):
        intent["requires_plan"] = True
        if not intent.get("goal"):
            intent["goal"] = user_input
        constraints = intent.get("constraints", []) or []
        if "atelier_continuous_refinement" not in constraints:
            constraints.append("atelier_continuous_refinement")
        if "atelier_creation_from_memory" not in constraints:
            constraints.append("atelier_creation_from_memory")
        intent["constraints"] = constraints

if _active_room == "sala_de_aula" and action not in _INGEST_ACTIONS and action != "unknown" and _has_real_sources:
    chat_add("assistant", (
        f"🎓 **Sala de Aula** — aqui só treino/ingestão de dados para a persona.\n\n"
        f"Mude para **Atelier** ou **Sala de Debates** para esse tipo de ação."
    ))
    st.rerun()

# Ateliê: bloqueia ingestão apenas se houver URL real para ingerir
# (não bloqueia quando 'arquivo' aparece no texto sem ser um arquivo real para upload)
if _active_room == "atelie" and action in _INGEST_ACTIONS and bool(url):
    chat_add("assistant", (
        "🎨 **Atelier** — aqui não há ingestão de dados.\n\n"
        "Para treinar a persona com novos arquivos, vá para a **Sala de Aula**."
    ))
    st.rerun()

# Sala de Debates: qualquer mensagem vai para o planner como objetivo de debate
if _active_room == "sala_de_debates" and not _is_standby_routing:
    _debate_personas = st.session_state.get("debate_personas", [active_persona])
    _debate_goal = (
        f"Debate entre personas [{', '.join(_debate_personas)}] sobre: {user_input}"
    )
    intent["requires_plan"] = True
    intent["goal"] = _debate_goal

# ---------------------------------------------------------------------------
# Meta Planner routing — when intent requires a multi-step plan
# ---------------------------------------------------------------------------

if _is_standby_routing:
    _active_plan_state = st.session_state.open_plans[_active_pid].get("state", "standby")
    _resume_persona = st.session_state.open_plans[_active_pid].get("persona") or active_persona

    if _active_plan_state == "resuming":
        # Plano já foi retomado mas executor não rodou ainda — executa direto
        _resumed_plan = st.session_state.open_plans[_active_pid]
        _steps_preview = [s.get("title", s.get("tool", "?")) for s in _resumed_plan.get("steps", [])[:5] if s.get("status","pending") == "pending"]
        _resume_reply = (
            f"▶️ **Continuando plano `{_active_pid}`...**\n\n"
            + "\n".join(f"⏳ {t}" for t in _steps_preview[:5])
        ) if _steps_preview else f"▶️ Executando plano `{_active_pid}`..."
    else:
        # state == "standby": chamar meta_planner --resume com inputs do usuário
        # Escaneia pasta de uploads da persona para encontrar arquivos enviados via sidebar
        _uploads_dir = ROOT / "data" / "uploads" / _resume_persona
        _uploads_dir.mkdir(parents=True, exist_ok=True)
        _uploaded_files = sorted(_uploads_dir.iterdir()) if _uploads_dir.exists() else []
        _sources_for_resume = []
        if _uploaded_files:
            _cls_args = ["--files"] + [str(p) for p in _uploaded_files]
            _cls_result = run_tool(str(TOOLS_DIR / "source_classifier.py"), *_cls_args, timeout=15)
            _sources_for_resume = _cls_result.get("sources", [])
        if user_input.strip():
            _ctx_args = ["--text", user_input]
            _cls_text = run_tool(str(TOOLS_DIR / "source_classifier.py"), *_ctx_args, timeout=15)
            _sources_for_resume += _cls_text.get("sources", [])

        with st.spinner("🔄 Retomando plano..."):
            _resume_result = run_tool(
                str(TOOLS_DIR / "meta_planner.py"),
                "--resume",
                "--plan-id", _active_pid,
                "--persona", _resume_persona,
                "--sources-json", json.dumps(_sources_for_resume),
                "--context-note", user_input,
                timeout=90,
            )
        if is_error(_resume_result):
            chat_add("assistant", f"❌ Erro ao retomar plano: {_resume_result['error']}")
            st.rerun()

        _resumed_plan = _resume_result.get("plan", {})
        st.session_state.open_plans[_active_pid] = _resumed_plan
        _steps_preview = [s.get("title", s.get("tool", "?")) for s in _resumed_plan.get("steps", [])[:5]]
        _resume_reply = (
            f"🔄 **Plano retomado!** Próximos steps:\n\n"
            + "\n".join(f"⏳ {t}" for t in _steps_preview)
            + ("\n- ..." if len(_resumed_plan.get("steps", [])) > 5 else "")
        )

    # Auto-executa os steps pendentes do plano (LOOP PASSO A PASSO DINÂMICO)
    _exec_plan = st.session_state.open_plans[_active_pid]
    if _exec_plan.get("steps"):
        _total_steps = len(_exec_plan.get("steps", []))
        _steps_run_all = []
        _chunks_total = 0
        
        with st.status(f"⚙️ Executando plano `{_active_pid}`...", expanded=True) as _res_exec_status:
            while True:
                # 1. Verifica se o usuário pediu para parar
                if st.session_state.get("stop_requested"):
                    st.session_state.stop_requested = False
                    chat_add("assistant", f"⏹ Interrupção solicitada. Plano `{_active_pid}` pausado.")
                    break
                
                # 2. Recarrega para ver qual é o próximo passo pendente
                _p = _reload_plan_from_store(_active_pid, _resume_persona)
                _steps = _p.get("steps", [])
                _pending = [s for s in _steps if s.get("status", "pending") == "pending"]
                
                if not _pending:
                    break
                
                _next_step = _pending[0]
                _res_exec_status.update(label=f"⚙️ Executando: **{_next_step.get('title')}**")
                
                # 3. Chama o executor para APENAS UM passo
                _step_result = run_tool(
                    str(TOOLS_DIR / "executor.py"),
                    "--plan-id", _active_pid,
                    "--persona", _resume_persona,
                    "--limit", "1",
                    timeout=900 # Tempo generoso para transcrição
                )
                
                if is_error(_step_result):
                    st.error(f"❌ Erro no step: {_step_result['error']}")
                    _publish_execution_trace_in_chat(_step_result)
                    break
                
                # 4. Coleta resultados e atualiza UI parcial
                _steps_run = _step_result.get("steps_run", [])
                _steps_run_all.extend(_steps_run)
                _chunks_total += _step_result.get("chunks_inserted", 0)
                
                for _rs in _steps_run:
                    _si = {"done": "✅", "error": "❌", "skipped": "⏭️"}.get(_rs.get("status", ""), "⚙️")
                    st.write(f"{_si} {_rs.get('title') or _rs.get('tool', '?')}")
                
                # Se o executor retornou standby (ex: pergunta), paramos o loop
                if _step_result.get("status") == "standby":
                    break
                    
                # Se terminou tudo
                if _step_result.get("status") == "done":
                    break
            
            _res_exec_status.update(label=f"✅ Plano concluído ou pausado", state="complete")

        # Pós-processamento do resultado acumulado
        _reload_plan_from_store(_active_pid, _resume_persona)
        _last_status = st.session_state.open_plans[_active_pid].get("state", "")
        
        if _last_status == "done":
             chat_add("assistant", f"✅ **Plano concluído!** {_total_steps} step(s) processados.")
        elif _last_status == "standby":
             _q = st.session_state.open_plans[_active_pid].get("pending_reason", "Aguardando input...")
             chat_add("assistant", f"⏸ **Plano em standby.**\n\n**Pergunta:** {_q}")
        
        st.rerun()
    else:
        chat_add("assistant", _resume_reply)
    st.rerun()

_requires_plan = intent.get("requires_plan", False)
_plan_id_to_resume = intent.get("plan_id_to_resume")

if _plan_id_to_resume and not _is_standby_routing:
    # User explicitly mentioned a plan ID to resume → set active plan
    if _plan_id_to_resume in st.session_state.get("open_plans", {}):
        st.session_state.active_plan_id = _plan_id_to_resume
    chat_add("assistant", f"📋 Plano `{_plan_id_to_resume}` selecionado como contexto ativo.")
    st.rerun()

if _requires_plan and st.session_state.get("use_planner", True) and not _is_standby_routing:
    # Create a new plan via meta_planner
    _goal = intent.get("goal") or user_input
    _plan_persona = active_persona if _active_room == "sala_de_debates" else (intent_persona or active_persona)
    _context_for_plan = {
        "persona": _plan_persona,
        "memory_context": st.session_state.get("memory_context", {}),
        "entities": intent.get("entities", {}),
        "constraints": intent.get("constraints", []),
        "detected_sources": intent.get("detected_sources", []),
        "room": _active_room,  # ambiente ativo — restringe tools disponíveis no plano
        "debate_personas": st.session_state.get("debate_personas", []),
        "debate_topology": st.session_state.get("debate_topology", "all_to_all"),
        "debate_rounds": st.session_state.get("debate_rounds", 3),
        "debate_reply_depth": st.session_state.get("debate_reply_depth", 1),
        "debate_questions_text": st.session_state.get("debate_questions_text", ""),
    }
    if _active_room == "atelie":
        _active_pid_ctx = st.session_state.get("active_plan_id")
        _active_plan_ctx = st.session_state.get("open_plans", {}).get(_active_pid_ctx, {}) if _active_pid_ctx else {}
        _active_persona_ctx = _active_plan_ctx.get("persona") or _plan_persona
        _draft_excerpt = _load_atelier_draft_excerpt(_active_pid_ctx, _active_persona_ctx) if _active_pid_ctx else ""
        _context_for_plan.update({
            "atelier_active_plan_id": _active_pid_ctx or "",
            "atelier_active_plan_goal": _active_plan_ctx.get("goal", ""),
            "atelier_active_md_path": str(_atelier_plan_md_path(_active_pid_ctx, _active_persona_ctx)) if _active_pid_ctx else "",
            "atelier_draft_excerpt": _draft_excerpt,
            "atelier_edit_mode": str(st.session_state.get("atelier_edit_mode", "hybrid")),
        })
    with st.spinner("🧠 Planejando..."):
        _plan_result = run_tool(
            str(TOOLS_DIR / "meta_planner.py"),
            "--goal", _goal,
            "--persona", _plan_persona,
            "--context-json", json.dumps(_context_for_plan),
            timeout=120,
        )
    if is_error(_plan_result):
        chat_add("assistant", f"❌ Erro no planejador: {_plan_result['error']}")
        st.rerun()
    _new_plan = _plan_result.get("plan", {})
    _new_plan_id = _plan_result.get("plan_id", "")
    if _new_plan_id:
        st.session_state.open_plans[_new_plan_id] = _new_plan
        st.session_state.active_plan_id = _new_plan_id
        if _active_room == "atelie":
            _ensure_atelier_plan_md(
                _new_plan_id,
                _new_plan.get("persona") or _plan_persona,
                goal=_new_plan.get("goal", _goal),
            )
        # Sinaliza ao selectbox para se auto-selecionar no próximo render
        st.session_state["_new_plan_select"] = _new_plan_id
        st.session_state.pop("exec_plan_selector", None)
        _plan_meta = _new_plan.get("metadata", {}) or {}
        _clarifs = _new_plan.get("clarifications_needed", [])
        _reasoning = _new_plan.get("reasoning", "").strip()
        _steps_preview = [s.get("title", s.get("tool", "?")) for s in _new_plan.get("steps", [])[:5]]
        _reply = f"🧠 **Plano criado:** `{_new_plan_id}`\n\n"
        if _active_room == "atelie":
            _confidence = str(_plan_meta.get("confidence", "")).strip()
            _confidence_reason = str(_plan_meta.get("confidence_reason", "")).strip()
            _suggested_pipe = str(_plan_meta.get("suggested_pipeline", "")).strip()
            _pipe_options = [str(p).strip() for p in (_plan_meta.get("pipeline_options") or []) if str(p).strip()]
            if _suggested_pipe or _pipe_options:
                _reply += "**Pipe sugerida x alternativas (Atelier):**\n"
                if _suggested_pipe:
                    _reply += f"- Sugerida: `{_suggested_pipe}`"
                    if _confidence:
                        _reply += f" (confiança: **{_confidence}**)"
                    _reply += "\n"
                if _confidence_reason:
                    _reply += f"- Motivo da confiança: `{_confidence_reason}`\n"
                _alts = [p for p in _pipe_options if p != _suggested_pipe][:3]
                if _alts:
                    _reply += "- Alternativas: " + ", ".join(f"`{p}`" for p in _alts) + "\n"
                _reply += "\n"
        if _steps_preview:
            _reply += "**Steps planejados:**\n" + "\n".join(f"- {t}" for t in _steps_preview)
            if len(_new_plan.get("steps", [])) > 5:
                _reply += "\n- ..."
        if _clarifs:
            _reply += "\n\n**Preciso de mais informações antes de começar:**\n"
            _reply += "\n".join(f"- {q}" for q in _clarifs)
        _meta_dict = {}
        if _reasoning:
            _meta_dict["collapsible_markdown"] = _reasoning
            _meta_dict["collapsible_label"] = "🤔 O que o Firekeeper está pensando..."

        # No Atelier, skips verbose plan message — only shows final answer or clarifications
        if _active_room != "atelie":
            chat_add("assistant", _reply, meta=_meta_dict if _meta_dict else None)
        elif _clarifs:
            chat_add("assistant", "❓ **Preciso saber antes de criar o conteúdo:**\n" + "\n".join(f"- {q}" for q in _clarifs), meta=_meta_dict if _meta_dict else None)

        # Atelier: executa o plano silenciosamente e mostra só a resposta final no chat
        _plan_state = _new_plan.get("state", "")
        if _active_room == "atelie" and _plan_state == "running" and _new_plan.get("steps") and not _clarifs:
            _atelier_exec_persona = _new_plan.get("persona") or _plan_persona
            _atelier_flushed_steps: set[tuple[Any, str]] = set()

            def _on_atelier_step_finished(_step: dict[str, Any]) -> None:
                _k = (_step.get("step"), _step.get("status", ""))
                if _k in _atelier_flushed_steps:
                    return
                _atelier_flushed_steps.add(_k)
                _append_atelier_step_block(
                    _new_plan_id,
                    _atelier_exec_persona,
                    _step,
                    goal=_new_plan.get("goal", ""),
                )

            with st.status(f"🎨 Gerando conteúdo do Atelier `{_new_plan_id}`...", expanded=True):
                _exec_progress_ph = st.empty()
                _exec_live_steps_ph = st.empty()
                _exec_live_md_ph = st.empty()

                _last_live_preview_ts = [0.0]

                def _on_live_tick() -> None:
                    _now = time.time()
                    if (_now - _last_live_preview_ts[0]) < 1.0:
                        return
                    _last_live_preview_ts[0] = _now
                    _md_p = _atelier_plan_md_path(_new_plan_id, _atelier_exec_persona)
                    if not _md_p.exists():
                        return
                    _md_txt = _md_p.read_text(encoding="utf-8")
                    _exec_live_md_ph.markdown("**Preview ao vivo (Atelier)**")
                    _exec_live_md_ph.markdown(_md_txt[-4000:] if len(_md_txt) > 4000 else _md_txt)

                _atelier_exec_res = run_tool_streaming(
                    _exec_progress_ph,
                    str(TOOLS_DIR / "executor.py"),
                    "--plan-id", _new_plan_id,
                    "--persona", _atelier_exec_persona,
                    timeout=600,
                    enable_half_timeout_prompt=True,
                    step_log_placeholder=_exec_live_steps_ph,
                    reset_timeout_on_step=True,
                    on_step_finished=_on_atelier_step_finished,
                    on_tick=_on_live_tick,
                )
                _exec_live_steps_ph.empty()
            _reload_plan_from_store(_new_plan_id, _atelier_exec_persona)
            _atelier_ans = (_atelier_exec_res.get("answer") or "").strip()
            if is_error(_atelier_exec_res):
                chat_add("assistant", f"❌ Erro ao gerar conteúdo: {_atelier_exec_res['error']}")
            elif _atelier_ans:
                st.session_state.last_generated_answer = _atelier_ans
                st.session_state.last_generated_goal = _new_plan.get("goal", "")
                _append_atelier_md(
                    _new_plan_id, _atelier_exec_persona, "assistant", _atelier_ans,
                    goal=_new_plan.get("goal", ""),
                )
                chat_add("assistant", _atelier_ans, sources=_atelier_exec_res.get("sources"))
            else:
                chat_add("assistant", "✅ Conteúdo gerado. Diga 'gere o markdown' para salvar em arquivo.")

        # Auto-executa se o plano tem steps e não precisa de clarificações (non-Atelier)
        elif _plan_state == "running" and _new_plan.get("steps") and not _clarifs:
            _exec_persona = _new_plan.get("persona") or _plan_persona
            with st.status(f"⚙️ Executando plano `{_new_plan_id}`...", expanded=True) as _exec_status:
                _exec_progress_ph = st.empty()
                _exec_live_steps_ph = st.empty()
                _exec_result = run_tool_streaming(
                    _exec_progress_ph,
                    str(TOOLS_DIR / "executor.py"),
                    "--plan-id", _new_plan_id,
                    "--persona", _exec_persona,
                    timeout=3600 if _active_room == "sala_de_debates" else 600,
                    enable_half_timeout_prompt=True,
                    step_log_placeholder=_exec_live_steps_ph,
                    reset_timeout_on_step=True,
                )
                # Mostra steps executados no card
                _exec_steps_run = _exec_result.get("steps_run", [])
                for _es in _exec_steps_run:
                    _si = {"done": "✅", "error": "❌", "skipped": "⏭️"}.get(_es.get("status", ""), "⚙️")
                    st.write(f"{_si} {_es.get('title') or _es.get('tool', '?')}")
                    if _es.get("preview"):
                        st.caption(_es.get("preview"))
                _exec_live_steps_ph.empty()
            _exec_status_val = _exec_result.get("status", "")
            st.session_state["last_tools_trace"] = _exec_result.get("steps_run", []) or []
            st.session_state["last_tools_trace_plan_id"] = _new_plan_id
            # Recarrega plano do disk (steps/status atualizados pelo executor)
            _reload_plan_from_store(_new_plan_id, _exec_persona)
            if is_error(_exec_result):
                chat_add("assistant", f"❌ Falha na execução do plano: {_exec_result['error']}")
                _publish_execution_trace_in_chat(_exec_result)
            elif _exec_status_val == "standby":
                _q = _exec_result.get("question", "")
                st.session_state.open_plans[_new_plan_id]["state"] = "standby"
                st.session_state.open_plans[_new_plan_id]["pending_reason"] = _q
                _n_done = _exec_result.get("steps_completed", 0)
                chat_add(
                    "assistant",
                    f"⏸ **Plano pausado** após {_n_done} step(s).\n\n**Pergunta:** {_q}\n\n"
                    f"Responda no chat ou envie os arquivos necessários para continuar.",
                )
                _publish_execution_trace_in_chat(_exec_result)
            elif _exec_status_val == "done":
                st.session_state.open_plans[_new_plan_id]["state"] = "done"
                _n_steps = _exec_result.get("steps_completed", 0)
                _n_chunks = _exec_result.get("chunks_inserted", 0)
                _chunks_msg = f" · **{_n_chunks}** fragmento(s) indexado(s)" if _n_chunks else ""
                _debate_file = _exec_result.get("debate_file", "")
                _debate_preview = (_exec_result.get("summary") or "").strip()
                _debate_msg = ""
                if _debate_file:
                    st.session_state.open_plans[_new_plan_id]["debate_file"] = _debate_file
                    _debate_msg += f"\n\n📝 Debate salvo em: `{_debate_file}`"
                if _debate_preview:
                    _debate_msg += f"\n\n**Síntese:** {_debate_preview}"
                _answer = (_exec_result.get("answer") or "").strip()
                _sources = _exec_result.get("sources", [])
                if _answer:
                    st.session_state.last_generated_answer = _answer
                    st.session_state.last_generated_goal = _new_plan.get("goal", "")
                _mem_categories = _exec_result.get("memory_categories", []) or []
                if _mem_categories:
                    _cat_lines = ["📚 **Panorama da memória (categorias):**"]
                    for _c in _mem_categories[:12]:
                        _name = _c.get("name", "?")
                        _count = _c.get("count", 0)
                        _ex = ", ".join((_c.get("examples") or [])[:2])
                        _cat_lines.append(f"- {_name}: {_count} item(ns)" + (f". Ex.: {_ex}" if _ex else ""))
                    chat_add("assistant", "\n".join(_cat_lines))

                if _answer:
                    chat_add(
                        "assistant",
                        f"✅ **Plano concluído!** {_n_steps} step(s) executado(s).\n\n{_answer}",
                        sources=_sources if _sources else None,
                    )
                    if _active_room == "atelie":
                        _append_atelier_md(
                            _new_plan_id,
                            _exec_persona,
                            "assistant",
                            _answer,
                            goal=_new_plan.get("goal", ""),
                        )
                else:
                    chat_add(
                        "assistant",
                        f"✅ **Plano concluído!** {_n_steps} step(s) executado(s){_chunks_msg}." + _debate_msg,
                    )
                _publish_next_pipeline_suggestions(_exec_result, goal_hint=_new_plan.get("goal", ""))
                _publish_execution_trace_in_chat(_exec_result)
                if _debate_file:
                    _publish_debate_in_chat(_debate_file)
        st.rerun()

# confirm / reject via LLM (sem pending ativo)
if action in {"confirm", "reject"}:
    chat_add("assistant", "Não há nenhuma ação pendente para confirmar ou cancelar.")
    st.rerun()

# create_persona
if action == "create_persona":
    import unicodedata as _unicodedata

    raw_name = (intent.get("name") or "").strip()
    description = (intent.get("description") or "").strip()

    # If the LLM/heuristic couldn't extract a clean slug, ask the user
    if not raw_name or raw_name in {"persona", "assistente", "agente", "nova", "novo"}:
        chat_add(
            "assistant",
            "❓ Qual deve ser o **nome interno** (slug) da nova persona?\n\n"
            "Use apenas letras, números e `_` ou `-`. Exemplo: `proadi_susi`",
        )
        st.rerun()

    # Normalize slug (remove accents, lower, replace invalid chars)
    nfkd = _unicodedata.normalize("NFKD", raw_name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9_-]+", "_", nfkd.lower()).strip("_-")

    if not slug:
        chat_add("assistant", "❌ Nome inválido. Use apenas letras e números.")
        st.rerun()

    with st.spinner(f"Criando persona **{slug}**..."):
        result = run_tool(
            str(TOOLS_DIR / "persona_manager.py"),
            "--create", slug,
            "--description", description,
            timeout=30,
        )

    if is_error(result):
        chat_add("assistant", f"❌ Falha ao criar persona: {result['error']}")
    else:
        st.session_state.active_persona = slug
        _invalidate_personas_cache()
        chat_add(
            "assistant",
            f"✅ Persona **{slug}** criada com sucesso!\n\n"
            f"Já defini ela como persona ativa. Agora você pode:\n"
            f"- Ensinar: `Guarda https://... na memória de {slug}`\n"
            f"- Perguntar: `O que a {slug} sabe sobre...?`",
        )
    st.rerun()

# teach
if action == "teach":
    if not url:
        chat_add(
            "assistant",
            "❓ Qual URL devo guardar?\n\n"
            "Exemplo: `Guarda https://bancodeimagens.io na memória do Romano`",
        )
        st.rerun()
    if not intent_persona:
        chat_add(
            "assistant",
            "❓ Para qual persona?\n\n"
            "Exemplo: `Guarda https://... na memória do Romano`",
        )
        st.rerun()

    # Intercept search engine URLs → route to web_searcher
    from tools.web_searcher import is_search_engine_url, extract_query_from_url
    if is_search_engine_url(url):
        _q = extract_query_from_url(url)
        if _q:
            chat_add(
                "assistant",
                f"🔍 URL de buscador detectada. Vou pesquisar **\"{_q}\"** via DuckDuckGo "
                f"e visitar cada resultado com o Playwright (screenshots incluídos).",
            )
            with st.status(f"Buscando \"{_q}\"...", expanded=True) as ps:
                _prog = st.empty()
                result = run_tool_streaming(
                    _prog,
                    str(TOOLS_DIR / "web_searcher.py"),
                    "--query", _q, "--persona", intent_persona,
                    "--max-results", "5",
                    "--depth", "normal",
                    timeout=600,
                )
                _prog.empty()
            if is_error(result):
                chat_add("assistant", f"❌ Falha na busca: {result['error']}")
                st.rerun()
            n = result.get("items_crawled", 0)
            bid = result.get("batch_id", "")
            preview = load_batch_preview(bid, intent_persona)
            st.session_state.pending_action = {
                "type": "teach_url",
                "batch_id": bid,
                "persona": intent_persona,
                "source_label": f"web_search:{_q}",
                "preview": preview,
                "is_audio": False,
            }
            # Save memory context for follow-up questions
            st.session_state.memory_context = {
                "persona": intent_persona,
                "subject": _q,
                "batch_id": bid,
                "last_action": "web_search",
            }
            snippet = preview[:400].replace("\n", " ")
            chat_add(
                "assistant",
                f"🔍 Pesquisa concluída — **{n} página(s)** visitada(s) com screenshots.\n\n"
                f"**Preview:**\n> {snippet}\n\n"
                f"**Quer salvar isso na memória de {intent_persona}?** Responda **sim** ou use os botões.",
            )
            st.rerun()

    with st.status(f"Preparando `{url}`...", expanded=True) as ps:
        result = prepare_url_batch(intent_persona, url, ps)

    if is_error(result):
        chat_add("assistant", f"❌ Falha ao preparar: {result['error']}")
        st.rerun()

    st.session_state.pending_action = result
    # remember context (subject) for follow-up queries
    st.session_state.memory_context = {
        "persona": intent_persona,
        "subject": url,
        "batch_id": result.get("batch_id", ""),
        "last_action": "teach_url",
    }
    snippet = result["preview"][:400].replace("\n", " ")
    chat_add(
        "assistant",
        f"Obtive o conteúdo de `{result['source_label']}` para a memória de **{result['persona']}**.\n\n"
        f"**Preview:**\n> {snippet}\n\n"
        f"**Quer salvar isso na memória?** Responda **sim** ou use os botões acima.",
    )
    st.rerun()

# search_web
if action == "search_web":
    _query = (intent.get("query") or "").strip() or user_input
    _depth = (intent.get("depth") or "normal").strip()
    if not intent_persona:
        chat_add(
            "assistant",
            "❓ Para qual persona devo guardar os resultados?\n\n"
            "Exemplo: `Pesquisa sobre Ana Estela Haddad na web para o Romano`",
        )
        st.rerun()
    _depth_label = {"superficial": " (modo rápido)", "detalhada": " (modo detalhado — busca iterativa)"}.get(_depth, "")
    chat_add(
        "assistant",
        f"🔍 Vou pesquisar **\"{_query}\"** no DuckDuckGo{_depth_label} "
        f"e visitar cada resultado com o Playwright (DOM + screenshots). Isso pode levar alguns minutos...",
    )
    _max_results = "8" if _depth == "detalhada" else "5" if _depth == "normal" else "10"
    with st.status(f"Buscando \"{_query}\"...", expanded=True) as ps:
        _prog = st.empty()
        result = run_tool_streaming(
            _prog,
            str(TOOLS_DIR / "web_searcher.py"),
            "--query", _query, "--persona", intent_persona,
            "--max-results", _max_results,
            "--depth", _depth,
            timeout=600,
        )
        _prog.empty()
    if is_error(result):
        chat_add("assistant", f"❌ Falha na busca: {result['error']}")
        st.rerun()
    n = result.get("items_crawled", 0)
    bid = result.get("batch_id", "")
    preview = load_batch_preview(bid, intent_persona)
    st.session_state.pending_action = {
        "type": "teach_url",
        "batch_id": bid,
        "persona": intent_persona,
        "source_label": f"web_search:{_query}",
        "preview": preview,
        "is_audio": False,
    }
    st.session_state.memory_context = {
        "persona": intent_persona,
        "subject": _query,
        "batch_id": bid,
        "last_action": "search_web",
    }
    snippet = preview[:400].replace("\n", " ")
    chat_add(
        "assistant",
        f"✅ Pesquisa concluída — **{n} página(s)** visitada(s) com screenshots.\n\n"
        f"**Preview:**\n> {snippet}\n\n"
        f"**Quer salvar isso na memória de {intent_persona}?** Responda **sim** ou use os botões.",
    )
    st.rerun()

# summarize_memory — ask for a summary of what's stored about a subject
if action == "summarize_memory":
    persona_to_use = intent_persona or st.session_state.get("memory_context", {}).get("persona", "")
    subject = (intent.get("subject") or "").strip() or st.session_state.get("memory_context", {}).get("subject", "")
    if not persona_to_use:
        chat_add(
            "assistant",
            "❓ Para qual persona devo consultar a memória e resumir? Exemplo: 'O que você guardou sobre X para o Romano?'",
        )
        st.rerun()

    with st.spinner(f"Resumindo memória de **{persona_to_use}** sobre '{subject or '— (tudo)'}'..."):
        params = [str(TOOLS_DIR / "memory_browser.py"), "--persona", persona_to_use]
        if subject:
            params += ["--query", subject]
        params += ["--summarize"]
        result = run_tool(*params, timeout=60)

    if is_error(result):
        chat_add("assistant", f"❌ Falha ao resumir memória: {result['error']}")
    else:
        summary = result.get("summary", "(sem resumo)")
        matches = result.get("matches", [])
        # If no matches for the specific persona+subject, try a cross-persona search
        if subject and not matches:
            with st.spinner(f"Nenhuma correspondência em {persona_to_use}. Buscando em todas as personas..."):
                params_all = [str(TOOLS_DIR / "memory_browser.py"), "--persona", "all", "--query", subject, "--summarize"]
                result_all = run_tool(*params_all, timeout=60)
            if not is_error(result_all):
                matches = result_all.get("matches", [])
                summary = result_all.get("summary", summary)

        text = f"**Resumo:**\n\n{summary}\n\n" + (f"_Encontradas {len(matches)} correspondência(s)._" if matches else "_Nenhuma correspondência encontrada._")
        chat_add("assistant", text, sources=matches if matches else None)
        # update context
        st.session_state.memory_context = {
            "persona": persona_to_use,
            "subject": subject,
            "last_action": "summarize_memory",
        }
    st.rerun()

# lobotomize — apagar memória total ou parcial de uma persona
if action == "lobotomize":
    persona_to_use = intent_persona or active_persona
    query = (intent.get("query") or "").strip()

    if not persona_to_use:
        chat_add(
            "assistant",
            "❓ Qual persona devo lobotomizar?\n\n"
            "Exemplo: `Apaga a memória do Romano` ou `Esquece o que você guardou sobre caridade para o Romano`",
        )
        st.rerun()

    scope_msg = f" sobre **\"{query}\"**" if query else ""
    with st.spinner(f"Verificando memória{scope_msg} de **{persona_to_use}**..."):
        params = [str(TOOLS_DIR / "lobotomizer.py"), "--persona", persona_to_use, "--dry-run"]
        if query:
            params += ["--query", query]
        result = run_tool(*params, timeout=60)

    if is_error(result):
        chat_add("assistant", f"❌ Falha ao verificar memória: {result['error']}")
        st.rerun()

    docs = result.get("docs", [])
    total_docs = result.get("total_docs", 0)
    total_chunks = result.get("total_chunks", 0)

    if total_docs == 0:
        chat_add(
            "assistant",
            f"ℹ️ Nenhum documento encontrado na memória de **{persona_to_use}**{scope_msg}. Nada para apagar.",
        )
        st.rerun()

    # Montar lista de docs para preview
    doc_lines = []
    for d in docs[:10]:
        line = f"- **{d['title']}** ({d['chunks']} fragmento(s))"
        if d.get("source_url"):
            line += f" — [{d['source_url'][:60]}...]({d['source_url']})"
        doc_lines.append(line)
    if len(docs) > 10:
        doc_lines.append(f"- _(e mais {len(docs) - 10} documento(s)...)_")
    doc_list = "\n".join(doc_lines)

    chat_add(
        "assistant",
        f"🔍 Encontrei **{total_docs}** documento(s) com **{total_chunks}** fragmento(s) "
        f"na memória de **{persona_to_use}**{scope_msg}:\n\n{doc_list}\n\n"
        f"⚠️ **Tem certeza que deseja apagar? Essa ação é irreversível.**\n"
        f"Responda **sim** para confirmar ou **não** para cancelar.",
    )
    st.session_state.pending_action = {
        "type": "lobotomize",
        "persona": persona_to_use,
        "query": query,
        "docs": docs,
        "source_label": f"Memória de {persona_to_use}{scope_msg}",
        "preview": f"{total_docs} doc(s), {total_chunks} chunks",
    }
    st.rerun()

# ask
if action == "ask":
    if not intent_persona:
        chat_add(
            "assistant",
            "❓ Qual persona devo consultar?\n\n"
            "Exemplo: `O que o Romano sabe sobre caridade?`",
        )
        st.rerun()

    _ask_room = st.session_state.get("active_room", "sala_de_aula")
    _ask_lower = (question or "").lower()
    _wants_md_file = _ask_room == "atelie" and bool(re.search(r"\b(arquivo\s*md|markdown|\.md|gera?r?\s+um\s+arquivo)\b", _ask_lower))
    if _wants_md_file:
        _pid = st.session_state.get("active_plan_id")
        _last_gen = (st.session_state.get("last_generated_answer") or "").strip()
        if not _pid or _pid not in st.session_state.get("open_plans", {}):
            # No active plan — if there's a last generated answer, create a temp atelier file
            if _last_gen:
                _tmp_pid = f"adhoc_{int(__import__('time').time())}"
                _tmp_path = _ensure_atelier_plan_md(_tmp_pid, intent_persona, goal="Conteúdo gerado no Atelier")
                _append_atelier_md(_tmp_pid, intent_persona, "assistant", _last_gen, goal="")
                chat_add("assistant", f"✅ Arquivo markdown pronto: `{_tmp_path}`\n\nUse o botão **Download** no preview do Atelier para baixar.")
            else:
                chat_add("assistant", "❓ Ainda não há conteúdo consolidado no Atelier para salvar em `.md`. Me peça primeiro um resumo/palestra.")
            st.rerun()
        _plan = st.session_state.open_plans.get(_pid, {})
        _persona_md = _plan.get("persona") or intent_persona
        _md_path = _ensure_atelier_plan_md(_pid, _persona_md, goal=_plan.get("goal", ""))
        _md_text = _md_path.read_text(encoding="utf-8") if _md_path.exists() else ""
        # Check for actual content after the header (---), not just frontmatter
        _md_body = _md_text.split("---", 1)[-1].strip() if "---" in _md_text else _md_text.strip()
        if len(_md_body) < 40:
            if _last_gen:
                _append_atelier_md(_pid, _persona_md, "assistant", _last_gen, goal=_plan.get("goal", ""))
                _md_text = _md_path.read_text(encoding="utf-8") if _md_path.exists() else _md_text
        chat_add(
            "assistant",
            f"✅ Arquivo markdown pronto: `{_md_path}`\n\nUse o botão **Download** no preview do Atelier para baixar.",
        )
        st.rerun()

    # Fallback: if user asked what was 'guardado' (what was saved), prefer memory summary
    q_lower = question.lower()
    if re.search(r"\b(guardou|salvou|foi guardado|foi salvo)\b", q_lower):
        persona_to_use = intent_persona or st.session_state.get("memory_context", {}).get("persona", "")
        subject = st.session_state.get("memory_context", {}).get("subject", "")
        if not persona_to_use:
            chat_add("assistant", "❓ Para qual persona devo procurar?")
            st.rerun()
        with st.spinner(f"Resumindo memória de **{persona_to_use}** sobre '{subject or '— (tudo)'}'..."):
            params = [str(TOOLS_DIR / "memory_browser.py"), "--persona", persona_to_use]
            if subject:
                params += ["--query", subject]
            params += ["--summarize"]
            result = run_tool(*params, timeout=60)
        if is_error(result):
            chat_add("assistant", f"❌ Falha ao resumir: {result['error']}")
        else:
            summary = result.get("summary", "(sem resumo)")
            matches = result.get("matches", [])
            if subject and not matches:
                with st.spinner(f"Nenhuma correspondência em {persona_to_use}. Buscando em todas as personas..."):
                    params_all = [str(TOOLS_DIR / "memory_browser.py"), "--persona", "all", "--query", subject, "--summarize"]
                    result_all = run_tool(*params_all, timeout=60)
                if not is_error(result_all):
                    matches = result_all.get("matches", [])
                    summary = result_all.get("summary", summary)

            text = f"**Resumo:**\n\n{summary}\n\n" + (f"_Encontradas {len(matches)} correspondência(s)._" if matches else "_Nenhuma correspondência encontrada._")
            chat_add("assistant", text, sources=matches if matches else None)
        st.rerun()

    with st.status(f"Consultando memória de **{intent_persona}**...", expanded=True) as _ask_status:
        try:
            from tools.reasoner import reason as _reason, load_config as _reason_cfg
            _rcfg = _reason_cfg()
            _detail = (intent.get("detail_level") or "normal").strip()
            _ask_status.update(label="🔍 Buscando contexto relevante...")
            result = _reason(persona=intent_persona, question=question, cfg=_rcfg, detail_level=_detail)
            _ask_status.update(label="✅ Resposta pronta", state="complete")
            answer = result.get("answer", "(sem resposta)")
            sources = result.get("sources", [])
            steps = result.get("steps", [])
            iterations = result.get("iterations", 1)
            st.session_state.last_generated_answer = answer
            st.session_state.last_generated_goal = question
            # Mostra quantas buscas foram feitas como dica contextual
            search_steps = [s for s in steps if s.get("action") == "search"]
            hint = ""
            if search_steps:
                queries = [s.get("query", "") for s in search_steps if s.get("query")]
                hint = f"\n\n_Raciocínio: {iterations} iteração(ões) — buscas: {', '.join(f'`{q}`' for q in queries)}_"
            chat_add("assistant", answer + hint, sources=sources if sources else None)
            if st.session_state.get("active_room", "sala_de_aula") == "atelie":
                _pid = st.session_state.get("active_plan_id")
                if _pid and _pid in st.session_state.get("open_plans", {}):
                    _p = st.session_state.open_plans.get(_pid, {})
                    _persona = _p.get("persona") or intent_persona
                    _append_atelier_md(_pid, _persona, "assistant", answer, goal=_p.get("goal", ""))
        except Exception as exc:
            _ask_status.update(label="❌ Falha no reasoner", state="error")
            chat_add("assistant", f"❌ Erro na consulta: {exc}")
    st.rerun()

# list
if action == "list":
    if not intent_persona:
        chat_add("assistant", "❓ De qual persona quer ver os batches?")
        st.rerun()
    try:
        from tools.batch_manager import list_batches, load_batch, AppConfig as BMConfig
        bm_cfg = BMConfig()
        batch_ids = list_batches(intent_persona, bm_cfg)
        if not batch_ids:
            chat_add("assistant", f"Nenhum batch encontrado para **{intent_persona}**.")
        else:
            lines = [f"**{intent_persona}** — {len(batch_ids)} batch(es):"]
            for bid in batch_ids[-10:]:
                try:
                    b = load_batch(bid, intent_persona, bm_cfg)
                    items = b.get("items", [])
                    created = b.get("created", "")[:10]
                    lines.append(f"- `{bid}` — {len(items)} item(s) — {created}")
                except Exception:
                    lines.append(f"- `{bid}`")
            chat_add("assistant", "\n".join(lines))
    except Exception as exc:
        chat_add("assistant", f"❌ Erro ao listar: {exc}")
    st.rerun()

# unknown
suggestion = intent.get("suggestion", "")
msg = "❓ Não entendi o comando.\n\n"
if suggestion:
    msg += suggestion
else:
    msg += (
        "**Exemplos:**\n"
        "- `Guarda https://bancodeimagens.io na memória do Romano`\n"
        "- `O que o Romano sabe sobre caridade?`\n"
        "- `Lista as memórias do Romano`\n"
        "- Envie um arquivo pela barra lateral (📎)"
    )
chat_add("assistant", msg)
st.rerun()

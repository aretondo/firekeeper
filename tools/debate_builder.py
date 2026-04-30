#!/usr/bin/env python3
"""Debate Builder — gera debate estruturado entre duas personas e salva em markdown.

Fluxo:
  1) Rodada inicial da persona A
  2) Rodada inicial da persona B
  3) Reflexao cruzada de A sobre B
  4) Reflexao cruzada de B sobre A
  5) Sintese final mediada (LLM)

Saida:
  {"status":"done","debate_file":"...","summary":"...","topic":"...","personas":[...]}"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "debate_builder"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Gera debate entre personas (A/B, reflexao cruzada e sintese) e salva em markdown.",
    "applicable_when": [
        "quando o usuario pedir debate entre duas personas",
        "quando for necessario registrar debate em markdown",
    ],
    "inputs": {
        "topic": "tema do debate",
        "personas_json": "lista JSON de personas (minimo 2)",
        "allow_web": "1 para permitir complemento web no contexto",
        "persona": "persona ativa/opcional",
    },
    "outputs": {
        "debate_file": "arquivo markdown gerado em data/debates/",
        "summary": "sintese final curta do debate",
    },
    "cli_template": "debate_builder.py --topic <tema> --personas-json '[\"romano\",\"proadi-susi\"]'",
    "produces_task": "debate_markdown",
    "sandbox": False,
}


def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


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
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
    }


def _slugify(text: str) -> str:
    s = (text or "").lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    return s or "debate"


def _state_dir(root: Path) -> Path:
    d = root / "data" / "debates" / ".state"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _state_file(root: Path, plan_id: str) -> Path:
    return _state_dir(root) / f"{_slugify(plan_id)}.json"


def _load_state(root: Path, plan_id: str) -> dict[str, Any]:
    f = _state_file(root, plan_id)
    if not f.exists():
        return {"entries": []}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {"entries": []}


def _save_state(root: Path, plan_id: str, state: dict[str, Any]) -> None:
    _state_file(root, plan_id).write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _append_transcript_entry(root: Path, plan_id: str, entry: dict[str, Any]) -> None:
    state = _load_state(root, plan_id)
    entries = state.get("entries", [])
    entries = [
        existing for existing in entries
        if not (
            existing.get("round_index") == entry.get("round_index")
            and existing.get("phase") == entry.get("phase")
            and existing.get("speaker") == entry.get("speaker")
            and existing.get("other_persona", "") == entry.get("other_persona", "")
        )
    ]
    entries.append(entry)
    state["entries"] = entries
    _save_state(root, plan_id, state)


def _call_llm_text(system_prompt: str, user_prompt: str, cfg: dict[str, Any]) -> str:
    payload = {
        "model": cfg.get("ollama_model") or "llama3.1:8b",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "stream": False,
        "options": {"temperature": 0.4, "num_predict": 900},
    }
    req = urllib.request.Request(
        f"{cfg.get('ollama_base_url')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        out = json.loads(resp.read().decode("utf-8"))
    return out.get("message", {}).get("content", "").strip()


def _telemetry(cfg: dict[str, Any], flow: list[str]) -> dict[str, Any]:
    return {
        "tools_used": ["debate_builder"] + [f for f in flow if f != "debate_builder"],
        "engine": "ollama",
        "model": cfg.get("ollama_model", ""),
    }


def _reason_for_persona(persona: str, question: str, allow_web: bool) -> dict[str, Any]:
    # Reusa o reasoner existente para aproveitar memoria/index da persona.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import reasoner

    cfg = reasoner.load_config()
    q = question
    if allow_web:
        q += "\n\nSe a memoria for insuficiente, sinalize lacunas e complemente com conhecimento geral confiavel."
    return reasoner.reason(persona=persona, question=q, cfg=cfg, detail_level="normal")


def _cross_reflect(persona: str, topic: str, other_persona: str, other_answer: str, cfg: dict[str, Any]) -> str:
    return _call_llm_text(
        system_prompt=(
            f"Voce esta escrevendo como a persona {persona}. "
            "Reaja com rigor, clareza e respeito. Nao repita o argumento do outro sem analise."
        ),
        user_prompt=(
            f"Tema do debate: {topic}\n\n"
            f"Argumento apresentado por {other_persona}:\n{other_answer[:2600]}\n\n"
            "Agora responda em primeira pessoa como a persona indicada. "
            "Aponte convergencias, divergencias, limites do argumento e uma proposta de integracao pratica."
        ),
        cfg=cfg,
    )


def _save_markdown(
    root: Path,
    topic: str,
    personas: list[str],
    r1: dict[str, Any],
    r2: dict[str, Any],
    x1: dict[str, Any],
    x2: dict[str, Any],
    synthesis: str,
) -> Path:
    debates_dir = root / "data" / "debates"
    debates_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    a, b = personas[0], personas[1]
    fname = f"{_slugify(a)}_vs_{_slugify(b)}_{ts}.md"
    out = debates_dir / fname

    def _src_count(r: dict[str, Any]) -> int:
        return len(r.get("sources", []))

    md = []
    md.append(f"# Debate: {topic}")
    md.append("")
    md.append(f"Data: {datetime.now().isoformat(timespec='seconds')}")
    md.append(f"Personas: {a} vs {b}")
    md.append("")
    md.append("## Rodada 1 - Posição inicial")
    md.append("")
    md.append(f"### {a}")
    md.append(r1.get("answer", ""))
    md.append("")
    md.append(f"_Fontes consultadas: {_src_count(r1)}_")
    md.append("")
    md.append(f"### {b}")
    md.append(r2.get("answer", ""))
    md.append("")
    md.append(f"_Fontes consultadas: {_src_count(r2)}_")
    md.append("")
    md.append("## Rodada 2 - Reflexão cruzada")
    md.append("")
    md.append(f"### {a} reage ao argumento de {b}")
    md.append(x1.get("answer", ""))
    md.append("")
    md.append(f"_Fontes consultadas: {_src_count(x1)}_")
    md.append("")
    md.append(f"### {b} reage ao argumento de {a}")
    md.append(x2.get("answer", ""))
    md.append("")
    md.append(f"_Fontes consultadas: {_src_count(x2)}_")
    md.append("")
    md.append("## Síntese final")
    md.append("")
    md.append(synthesis)
    md.append("")

    out.write_text("\n".join(md), encoding="utf-8")
    return out


def _save_markdown_multi(
    root: Path,
    topic: str,
    personas: list[str],
    questions: list[str],
    entries: list[dict[str, Any]],
    synthesis: str,
) -> Path:
    debates_dir = root / "data" / "debates"
    debates_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"{'_'.join(_slugify(p) for p in personas[:3])}_{ts}.md"
    out = debates_dir / fname

    md: list[str] = []
    md.append(f"# Debate: {topic}")
    md.append("")
    md.append(f"Data: {datetime.now().isoformat(timespec='seconds')}")
    md.append(f"Personas: {', '.join(personas)}")
    md.append("")

    for round_idx, question in enumerate(questions):
        md.append(f"## Rodada {round_idx + 1}")
        md.append("")
        md.append(f"**Pergunta:** {question}")
        md.append("")
        round_entries = [e for e in entries if int(e.get("round_index", -1)) == round_idx]
        round_entries.sort(key=lambda e: (e.get("phase_order", 0), e.get("speaker", ""), e.get("other_persona", "")))
        for entry in round_entries:
            phase = entry.get("phase", "position")
            speaker = entry.get("speaker", "")
            other = entry.get("other_persona", "")
            if phase == "position":
                title = f"### Posição inicial de {speaker}"
            elif phase == "replica":
                title = f"### Réplica de {speaker} para {other}"
            elif phase == "treplica":
                title = f"### Tréplica de {speaker} para {other}"
            else:
                title = f"### {phase.title()} de {speaker}"
            md.append(title)
            md.append(entry.get("text", ""))
            md.append("")
            md.append(f"_Fontes consultadas: {int(entry.get('sources_count', 0))}_")
            md.append("")

    md.append("## Síntese final")
    md.append("")
    md.append(synthesis)
    md.append("")
    out.write_text("\n".join(md), encoding="utf-8")
    return out


def _generate_position(speaker: str, topic: str, angle: str, allow_web: bool) -> dict[str, Any]:
    if angle == "complementar":
        question = (
            f"Tema: {topic}.\n"
            "Apresente sua posição inicial sobre este tema com perspectiva complementar, "
            "incluindo contrapontos relevantes e implicações práticas."
        )
    else:
        question = (
            f"Tema: {topic}.\n"
            "Apresente sua posição inicial sobre este tema de forma equilibrada, "
            "com argumentos, limites, riscos e aplicações práticas."
        )
    return _reason_for_persona(speaker, question, allow_web)


def _generate_position_for_question(speaker: str, topic: str, question: str, angle: str, allow_web: bool) -> dict[str, Any]:
    prompt = (
        f"Tema geral do debate: {topic}.\n"
        f"Pergunta da rodada: {question}\n"
    )
    if angle == "complementar":
        prompt += (
            "Apresente sua posição inicial com perspectiva complementar, incluindo contrapontos relevantes "
            "e implicações práticas."
        )
    else:
        prompt += (
            "Apresente sua posição inicial de forma equilibrada, com argumentos, limites, riscos e aplicações práticas."
        )
    return _reason_for_persona(speaker, prompt, allow_web)


def _save_from_parts(
    cfg: dict[str, Any],
    topic: str,
    personas: list[str],
    round_a_text: str,
    round_b_text: str,
    cross_a_text: str,
    cross_b_text: str,
    round_a_sources_count: int,
    round_b_sources_count: int,
) -> dict[str, Any]:
    a, b = personas[0], personas[1]
    synthesis = _call_llm_text(
        system_prompt=(
            "Voce e um mediador imparcial. Produza uma sintese clara e util de um debate, "
            "com pontos de convergencia, divergencia e recomendacoes praticas."
        ),
        user_prompt=(
            f"Tema: {topic}\n\n"
            f"Posicao {a}:\n{round_a_text}\n\n"
            f"Posicao {b}:\n{round_b_text}\n\n"
            f"Reflexao de {a}:\n{cross_a_text}\n\n"
            f"Reflexao de {b}:\n{cross_b_text}\n\n"
            "Agora gere uma sintese final com: 1) consenso minimo, 2) tensoes em aberto, 3) "
            "como aplicar na pratica assistencial sem impor crenças."
        ),
        cfg=cfg,
    )

    out = _save_markdown(
        cfg["root"],
        topic,
        [a, b],
        {"answer": round_a_text, "sources": [None] * max(round_a_sources_count, 0)},
        {"answer": round_b_text, "sources": [None] * max(round_b_sources_count, 0)},
        {"answer": cross_a_text, "sources": [], "iterations": 1},
        {"answer": cross_b_text, "sources": [], "iterations": 1},
        synthesis,
    )
    return {"synthesis": synthesis, "debate_file": str(out)}


def _save_from_transcript(
    cfg: dict[str, Any],
    plan_id: str,
    topic: str,
    personas: list[str],
    questions: list[str],
) -> dict[str, Any]:
    state = _load_state(cfg["root"], plan_id)
    entries = state.get("entries", [])
    transcript_parts = []
    for question in questions:
        transcript_parts.append(f"Pergunta: {question}")
    for entry in entries:
        who = entry.get("speaker", "")
        other = entry.get("other_persona", "")
        phase = entry.get("phase", "position")
        label = who if not other else f"{who} -> {other}"
        transcript_parts.append(f"[{phase}] {label}: {entry.get('text','')}")
    synthesis = _call_llm_text(
        system_prompt=(
            "Voce e um mediador imparcial. Produza uma sintese clara e util de um debate, "
            "com pontos de convergencia, divergencia e recomendacoes praticas."
        ),
        user_prompt=(
            f"Tema: {topic}\n\n"
            f"Perguntas: {' | '.join(questions)}\n\n"
            + "\n\n".join(transcript_parts)
            + "\n\nGere uma sintese final com consensos, tensoes em aberto e implicacoes praticas."
        ),
        cfg=cfg,
    )
    out = _save_markdown_multi(cfg["root"], topic, personas, questions, entries, synthesis)
    return {"synthesis": synthesis, "debate_file": str(out)}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Gera debate estruturado em markdown")
    p.add_argument("--mode", default="full")
    p.add_argument("--plan-id", default="")
    p.add_argument("--topic", required=True)
    p.add_argument("--question", default="")
    p.add_argument("--questions-json", default="[]")
    p.add_argument("--personas-json", default="[]")
    p.add_argument("--allow-web", default="1")
    p.add_argument("--persona", default="")
    p.add_argument("--speaker", default="")
    p.add_argument("--angle", default="equilibrado")
    p.add_argument("--other-persona", default="")
    p.add_argument("--previous-text", default="")
    p.add_argument("--phase", default="reflection")
    p.add_argument("--round-index", default="0")
    p.add_argument("--output-key", default="")
    p.add_argument("--round-a-text", default="")
    p.add_argument("--round-b-text", default="")
    p.add_argument("--cross-a-text", default="")
    p.add_argument("--cross-b-text", default="")
    p.add_argument("--round-a-sources-count", default="0")
    p.add_argument("--round-b-sources-count", default="0")
    p.add_argument("--topology", default="all_to_all")
    p.add_argument("--reply-depth", default="1")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()

    try:
        personas = json.loads(args.personas_json or "[]")
        personas = [p.strip() for p in personas if isinstance(p, str) and p.strip()]
        if len(personas) < 2:
            if args.persona:
                personas = [args.persona, "proadi-susi" if args.persona != "proadi-susi" else "romano"]
            else:
                personas = ["romano", "proadi-susi"]

        a, b = personas[0], personas[1]
        topic = args.topic.strip()
        allow_web = str(args.allow_web).strip().lower() in {"1", "true", "yes", "y", "sim"}
        mode = (args.mode or "full").strip().lower()
        plan_id = (args.plan_id or "").strip()

        log(f"debate_builder mode={mode} tema='{topic[:80]}' personas={a},{b} allow_web={allow_web}")

        if mode == "position":
            speaker = (args.speaker or a).strip()
            question = (args.question or topic).strip()
            result = _generate_position_for_question(speaker, topic, question, args.angle, allow_web)
            if plan_id:
                _append_transcript_entry(cfg["root"], plan_id, {
                    "round_index": int(args.round_index or "0"),
                    "question": question,
                    "phase": "position",
                    "phase_order": 0,
                    "speaker": speaker,
                    "other_persona": "",
                    "text": result.get("answer", ""),
                    "sources_count": len(result.get("sources", [])),
                })
            emit({
                "status": "done",
                "topic": topic,
                "speaker": speaker,
                "text": result.get("answer", ""),
                "output_key": args.output_key,
                "iterations": result.get("iterations", 0),
                "sources_count": len(result.get("sources", [])),
                **_telemetry(cfg, ["reasoner", "searcher", "ollama_chat"]),
            })

        if mode == "reflection":
            speaker = (args.speaker or a).strip()
            other_persona = (args.other_persona or b).strip()
            phase = (args.phase or "reflection").strip().lower()
            text = _cross_reflect(speaker, topic, other_persona, args.previous_text, cfg)
            if plan_id:
                _append_transcript_entry(cfg["root"], plan_id, {
                    "round_index": int(args.round_index or "0"),
                    "question": (args.question or topic).strip(),
                    "phase": phase,
                    "phase_order": 1 if phase == "replica" else 2,
                    "speaker": speaker,
                    "other_persona": other_persona,
                    "text": text,
                    "sources_count": 0,
                })
            emit({
                "status": "done",
                "topic": topic,
                "speaker": speaker,
                "text": text,
                "output_key": args.output_key,
                "iterations": 1,
                "sources_count": 0,
                **_telemetry(cfg, ["ollama_chat"]),
            })

        if mode == "synthesize_save":
            saved = _save_from_parts(
                cfg,
                topic,
                [a, b],
                args.round_a_text,
                args.round_b_text,
                args.cross_a_text,
                args.cross_b_text,
                int(args.round_a_sources_count or "0"),
                int(args.round_b_sources_count or "0"),
            )
            emit({
                "status": "done",
                "topic": topic,
                "personas": [a, b],
                "debate_file": saved["debate_file"],
                "summary": saved["synthesis"][:400].strip(),
                **_telemetry(cfg, ["ollama_chat", "markdown_writer"]),
            })

        if mode == "save_multi":
            questions = json.loads(args.questions_json or "[]")
            questions = [q.strip() for q in questions if isinstance(q, str) and q.strip()]
            saved = _save_from_transcript(cfg, plan_id, topic, personas, questions)
            emit({
                "status": "done",
                "topic": topic,
                "personas": personas,
                "debate_file": saved["debate_file"],
                "summary": saved["synthesis"][:400].strip(),
                **_telemetry(cfg, ["ollama_chat", "markdown_writer"]),
            })

        r1 = _generate_position(a, topic, "equilibrado", allow_web)
        r2 = _generate_position(b, topic, "complementar", allow_web)

        x1 = {
            "answer": _cross_reflect(a, topic, b, r2.get("answer", ""), cfg),
            "sources": [],
            "iterations": 1,
        }
        x2 = {
            "answer": _cross_reflect(b, topic, a, r1.get("answer", ""), cfg),
            "sources": [],
            "iterations": 1,
        }

        synthesis = _call_llm_text(
            system_prompt=(
                "Voce e um mediador imparcial. Produza uma sintese clara e util de um debate, "
                "com pontos de convergencia, divergencia e recomendacoes praticas."
            ),
            user_prompt=(
                f"Tema: {topic}\n\n"
                f"Posicao {a}:\n{r1.get('answer','')}\n\n"
                f"Posicao {b}:\n{r2.get('answer','')}\n\n"
                f"Reflexao de {a}:\n{x1.get('answer','')}\n\n"
                f"Reflexao de {b}:\n{x2.get('answer','')}\n\n"
                "Agora gere uma sintese final com: 1) consenso minimo, 2) tensoes em aberto, 3) "
                "como aplicar na pratica assistencial sem impor crenças."
            ),
            cfg=cfg,
        )

        out = _save_markdown(cfg["root"], topic, [a, b], r1, r2, x1, x2, synthesis)
        summary = synthesis[:400].strip()

        emit({
            "status": "done",
            "topic": topic,
            "personas": [a, b],
            "debate_file": str(out),
            "summary": summary,
            "steps": {
                "round_a_iterations": r1.get("iterations", 0),
                "round_b_iterations": r2.get("iterations", 0),
                "cross_a_iterations": x1.get("iterations", 0),
                "cross_b_iterations": x2.get("iterations", 0),
            },
            **_telemetry(cfg, ["reasoner", "searcher", "ollama_chat", "markdown_writer"]),
        })
    except Exception as exc:
        emit_error(str(exc))


if __name__ == "__main__":
    main()

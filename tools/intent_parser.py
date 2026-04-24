#!/usr/bin/env python3
"""Parse user intent from natural language input.

CLI actions:
- --message "<text>"  — free text from user
- --persona <name>    — (optional) active persona context

Output contract:
- Success: JSON in stdout with action: teach|ask|list|unknown
- Error: {"error": "...", "step": "intent_parser"}

Actions:
  teach:   {"action":"teach",   "persona":"romano", "url":"https://...", "note":"", "source":"llm|heuristic"}
  ask:     {"action":"ask",     "persona":"romano", "question":"...",               "source":"llm|heuristic"}
  list:    {"action":"list",    "persona":"romano",                                 "source":"llm|heuristic"}
  unknown: {"action":"unknown", "raw_message":"...", "suggestion":"...",            "source":"llm|heuristic"}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "intent_parser"

URL_PATTERN = re.compile(r"https?://\S+")

TEACH_KEYWORDS = re.compile(
    r"\b(guarda|salva|adiciona|aprende|memoriza|ensina|registra|coloca na mem[oó]ria|adicione|aprenda)\b",
    re.IGNORECASE,
)
ASK_KEYWORDS = re.compile(
    r"\b(o que|como|quando|por que|porque|qual|quem|onde|diz|fala|explica|conta|sabe sobre|me fala)\b|\?",
    re.IGNORECASE,
)
LIST_KEYWORDS = re.compile(
    r"\b(lista|listar|ver|mostrar|mostra|mem[oó]rias|o que (você|vc) sabe|o que foi ensinado|quais mem[oó]rias)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT = """Você é um classificador de intenções para um sistema de memória de IA.
O usuário envia um comando em linguagem natural. Retorne SOMENTE um JSON válido, sem markdown, sem explicações.

Possíveis ações:
- "teach": usuário quer salvar conteúdo na memória. Extraia a URL e a persona mencionada.
- "ask": usuário quer consultar a memória de uma persona. Extraia a pergunta completa e a persona.
- "list": usuário quer ver o que foi memorizado.
- "unknown": não foi possível identificar a intenção.

Formato de saída por ação:
teach:   {"action":"teach",   "persona":"<nome_lowercase_sem_acento>", "url":"<url>", "note":"<nota opcional>"}
ask:     {"action":"ask",     "persona":"<nome_lowercase_sem_acento>", "question":"<pergunta completa>"}
list:    {"action":"list",    "persona":"<nome_lowercase_sem_acento ou vazio>"}
unknown: {"action":"unknown", "raw_message":"<mensagem original>", "suggestion":"<sugestão útil>"}

Regras:
- persona deve ser lowercase, sem acentos, sem espaços (ex: romano, joao_silva). Se não mencionada, use "".
- Se a ação for "teach" mas não houver URL na mensagem, retorne "unknown".
- Retorne APENAS o JSON. Nenhum outro texto."""


@dataclass
class AppConfig:
    ollama_base_url: str
    ollama_model: str
    personas_dir: Path


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log_stderr(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


def load_config(root: Path) -> AppConfig:
    load_dotenv(root / ".env")
    return AppConfig(
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        ollama_model=os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        personas_dir=root / os.getenv("PERSONAS_DIR", "personas"),
    )


def list_known_personas(personas_dir: Path) -> list[str]:
    """Return names of existing persona files."""
    if not personas_dir.exists():
        return []
    return [p.stem for p in personas_dir.glob("*.md")]


def _detect_persona_heuristic(message: str, known_personas: list[str]) -> str:
    """Try to find a known persona name in the message (case-insensitive)."""
    message_lower = message.lower()
    for persona in known_personas:
        if persona.lower() in message_lower:
            return persona
    return ""


def heuristic_parse(message: str, persona_hint: str | None, known_personas: list[str]) -> dict[str, Any]:
    """Fallback parser using keyword matching when Ollama is unavailable."""
    url_match = URL_PATTERN.search(message)
    url = url_match.group(0) if url_match else None
    persona = persona_hint or _detect_persona_heuristic(message, known_personas)

    # URL present + teach keyword → teach
    if url and TEACH_KEYWORDS.search(message):
        return {"action": "teach", "persona": persona, "url": url, "note": "", "source": "heuristic"}

    # URL present with no question signals → treat as teach
    if url and not ASK_KEYWORDS.search(message):
        return {"action": "teach", "persona": persona, "url": url, "note": "", "source": "heuristic"}

    if LIST_KEYWORDS.search(message):
        return {"action": "list", "persona": persona, "source": "heuristic"}

    if ASK_KEYWORDS.search(message):
        return {"action": "ask", "persona": persona, "question": message.strip(), "source": "heuristic"}

    return {
        "action": "unknown",
        "raw_message": message,
        "suggestion": "Tente: 'Guarda <URL> na memória do Romano' ou 'O que diz o Romano sobre caridade?'",
        "source": "heuristic",
    }


def _validate_llm_result(result: dict[str, Any], message: str) -> dict[str, Any]:
    """Ensure required fields exist for each action after LLM response."""
    action = result.get("action", "unknown")

    if action == "teach":
        if not result.get("url"):
            return {
                "action": "unknown",
                "raw_message": message,
                "suggestion": "Comando de ensino sem URL detectada. Inclua o link do áudio.",
                "source": "llm",
            }
        result.setdefault("persona", "")
        result.setdefault("note", "")

    elif action == "ask":
        result.setdefault("persona", "")
        if not result.get("question"):
            result["question"] = message.strip()

    elif action == "list":
        result.setdefault("persona", "")

    else:
        result["action"] = "unknown"
        result.setdefault("raw_message", message)
        result.setdefault(
            "suggestion",
            "Tente: 'Guarda <URL> na memória do Romano' ou 'O que diz o Romano sobre caridade?'",
        )

    return result


def llm_parse(message: str, persona_hint: str | None, cfg: AppConfig) -> dict[str, Any] | None:
    """Call Ollama to parse intent. Returns None if Ollama is unavailable or fails."""
    try:
        import ollama as ollama_sdk
    except ImportError:
        log_stderr("ollama SDK não instalado, usando heurística")
        return None

    user_content = f"[Persona atual: {persona_hint}]\n{message}" if persona_hint else message

    try:
        log_stderr(f"chamando ollama modelo={cfg.ollama_model}")
        response = ollama_sdk.chat(
            model=cfg.ollama_model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            format="json",
            options={"temperature": 0},
        )
        raw = response["message"]["content"].strip()
        log_stderr(f"resposta raw: {raw[:200]}")
        parsed = json.loads(raw)
        parsed["source"] = "llm"
        return _validate_llm_result(parsed, message)
    except json.JSONDecodeError as exc:
        log_stderr(f"JSON inválido retornado pelo LLM: {exc}")
        return None
    except Exception as exc:
        log_stderr(f"ollama falhou ({type(exc).__name__}): {exc}")
        return None


def parse_intent(
    message: str,
    persona_hint: str | None,
    cfg: AppConfig,
    known_personas: list[str],
) -> dict[str, Any]:
    """Try LLM first, fall back to heuristic."""
    result = llm_parse(message, persona_hint, cfg)

    if result is None:
        log_stderr("usando fallback heurístico")
        result = heuristic_parse(message, persona_hint, known_personas)

    # If persona is still empty but we have a context hint, apply it
    if not result.get("persona") and persona_hint:
        result["persona"] = persona_hint

    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Interpreta intenção do usuário a partir de linguagem natural",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python tools/intent_parser.py --message "Guarda esse audio na memoria do Romano: https://soundcloud.com/..."
  python tools/intent_parser.py --message "O que diz o Romano sobre caridade?" --persona romano
  python tools/intent_parser.py --message "Lista as memorias do Romano"
  python tools/intent_parser.py --message "texto qualquer sem intenção clara"
""",
    )
    parser.add_argument("--message", required=True, help="Mensagem do usuário em linguagem natural")
    parser.add_argument(
        "--persona",
        required=False,
        default=None,
        help="Persona de contexto atual (opcional, usado como fallback se não detectada na mensagem)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    root = Path(__file__).resolve().parent.parent
    cfg = load_config(root)
    known_personas = list_known_personas(cfg.personas_dir)

    message = args.message.strip()
    if not message:
        emit_error("Mensagem não pode ser vazia")

    result = parse_intent(message, args.persona, cfg, known_personas)
    emit(result)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

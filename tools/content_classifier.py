#!/usr/bin/env python3
"""Content Classifier — analyzes raw text to decide formatting and interpreter usage.

CLI:
  --text "<conteúdo>"    Raw text to analyze
  --file <path>         File containing raw text
  --persona <nome>      Target persona context

Output:
  Success: {
    "status": "done",
    "content_type": "...",
    "suggested_formatter_prompt": "...",
    "use_interpreter": true|false,
    "reasoning": "..."
  }
"""

import argparse
import json
import os
import sys
import re
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from dotenv import load_dotenv

STEP_NAME = "content_classifier"

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)

def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)

def log_stderr(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)

def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
    }

_SYSTEM_PROMPT = """\
Você é um analista de conteúdo. Sua tarefa é classificar o tipo de texto fornecido e decidir como ele deve ser processado.

TIPOS DE CONTEÚDO:
- "palestra/aula": Alguém falando para um público, rico em 1ª pessoa. (Requer interpreter)
- "entrevista/conversa": Diálogo entre duas ou mais pessoas. (Requer interpreter)
- "documento_tecnico": Manual, artigo científico, documentação, tutorial passo-a-passo. (NÃO requer interpreter)
- "artigo_opiniao": Texto em 1ª pessoa expressando visão pessoal. (Requer interpreter)
- "noticia/relatorio": Texto em 3ª pessoa, fatos objetivos. (NÃO requer interpreter)

REGRAS PARA 'use_interpreter':
- true: Se o texto for predominantemente em 1ª pessoa ("eu", "nós", "a gente") e precisar ser convertido para narrativa biográfica para melhor busca.
- false: Se o texto já estiver em 3ª pessoa, for estritamente técnico ou estruturado (listas, comandos, código).

Retorne SOMENTE um JSON válido:
{
  "content_type": "palestra/aula | entrevista/conversa | documento_tecnico | artigo_opiniao | noticia/relatorio",
  "use_interpreter": true | false,
  "suggested_formatter_prompt": "instrução curta para o formatter (ex: manter jargão técnico, focar em datas, etc)",
  "reasoning": "breve explicação"
}
"""

def classify_content(text: str, cfg: dict[str, Any]) -> dict[str, Any]:
    # Use a snippet if text is too long
    snippet = text[:4000]
    
    payload = {
        "model": cfg["ollama_model"],
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": f"Analise este conteúdo:\n\n{snippet}"}
        ],
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.1}
    }
    
    req = Request(
        f"{cfg['ollama_base_url']}/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}
    )
    
    try:
        with urlopen(req, timeout=60) as resp:
            raw = json.loads(resp.read().decode())
            content = raw["message"]["content"]
            # Basic cleanup if not pure JSON
            m = re.search(r"(\{.*\})", content, re.DOTALL)
            if m:
                return json.loads(m.group(1))
            return json.loads(content)
    except Exception as exc:
        log_stderr(f"Erro LLM: {exc}")
        # Fallback conservador
        return {
            "content_type": "unknown",
            "use_interpreter": True,
            "suggested_formatter_prompt": "Processamento padrão.",
            "reasoning": f"Falha no LLM: {exc}"
        }

def main() -> None:
    parser = argparse.ArgumentParser(description="Classifica conteúdo para otimizar pipeline")
    parser.add_argument("--text", default="")
    parser.add_argument("--file", default="")
    parser.add_argument("--persona", default="")
    args = parser.parse_args()

    content = args.text
    if args.file:
        p = Path(args.file)
        if p.exists():
            content = p.read_text(encoding="utf-8")
    
    if not content:
        emit_error("Forneça --text ou --file")

    cfg = load_config()
    result = classify_content(content, cfg)
    result["status"] = "done"
    emit(result)

if __name__ == "__main__":
    main()

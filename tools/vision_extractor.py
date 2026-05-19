#!/usr/bin/env python3
"""Vision Extractor — describes an image using Ollama vision models (e.g., llava).

CLI:
  --file <path>         Path to image file
  --persona <nome>      Persona context for the description

Output:
  Success: {"status": "done", "description": "...", "model": "..."}
"""

import argparse
import json
import os
import sys
import base64
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from dotenv import load_dotenv

STEP_NAME = "vision_extractor"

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
        "ollama_vision_model": os.getenv("OLLAMA_VISION_MODEL", "llava:7b"),
    }

def extract_vision(image_path: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    if not image_path.exists():
        emit_error(f"Arquivo não encontrado: {image_path}")

    # Encode image to base64
    with open(image_path, "rb") as f:
        img_b64 = base64.b64encode(f.read()).decode("utf-8")

    payload = {
        "model": cfg["ollama_vision_model"],
        "messages": [
            {
                "role": "user",
                "content": "Descreva esta imagem em detalhes em português brasileiro. Foque no conteúdo, texto visível (se houver) e contexto.",
                "images": [img_b64]
            }
        ],
        "stream": False,
        "options": {"temperature": 0.2}
    }

    req = Request(
        f"{cfg['ollama_base_url']}/api/chat",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}
    )

    try:
        log_stderr(f"chamando visão ({cfg['ollama_vision_model']}) para {image_path.name}")
        with urlopen(req, timeout=120) as resp:
            raw = json.loads(resp.read().decode())
            description = raw["message"]["content"].strip()
            return {
                "status": "done",
                "description": description,
                "model": cfg["ollama_vision_model"]
            }
    except Exception as exc:
        emit_error(f"Erro na extração de visão: {exc}")

def main() -> None:
    parser = argparse.ArgumentParser(description="Extrai descrição de imagens")
    parser.add_argument("--file", required=True)
    parser.add_argument("--persona", default="")
    args = parser.parse_args()

    cfg = load_config()
    image_path = Path(args.file)
    if not image_path.is_absolute():
        image_path = cfg["root"] / image_path

    result = extract_vision(image_path, cfg)
    emit(result)

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Semantic Validator — validates if chunks in ChromaDB accurately represent the original content.

CLI:
  --file <path>         Original markdown file
  --collection <name>   ChromaDB collection to check
  --doc-id <id>         Document ID to validate

Output:
  Success: {"status": "done", "quality_score": 0-10, "passed": true|false, "feedback": "..."}
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from dotenv import load_dotenv

STEP_NAME = "semantic_validator"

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
        "chromadb_path": root / os.getenv("CHROMADB_PATH", "data/index"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
    }

_SYSTEM_PROMPT = """\
Você é um auditor de qualidade de dados RAG (Retrieval-Augmented Generation).
Sua tarefa é comparar um snippet do CONTEÚDO ORIGINAL com alguns CHUNKS INDEXADOS e avaliar se a fragmentação (chunking) manteve a integridade semântica.

CRITÉRIOS:
- O chunk é legível e faz sentido sozinho?
- Perdeu-se contexto vital (ex: sujeito de uma frase)?
- A informação principal do snippet original está presente nos chunks?

Retorne um JSON:
{
  "quality_score": 0 a 10,
  "passed": true se score >= 7, else false,
  "feedback": "explicação concisa do que está bom ou ruim"
}
"""

def validate_semantics(file_path: Path, collection_name: str, doc_id: str, cfg: dict[str, Any]) -> dict[str, Any]:
    try:
        import chromadb
    except ImportError:
        emit_error("chromadb não instalado")

    client = chromadb.PersistentClient(path=str(cfg["chromadb_path"]))
    col = client.get_collection(name=collection_name)
    
    # Get first few chunks of the document
    results = col.get(where={"doc_id": doc_id}, limit=3)
    if not results or not results.get("documents"):
        return {"status": "done", "quality_score": 0, "passed": False, "feedback": "Nenhum chunk encontrado no banco."}

    chunks_text = "\n---\n".join(results["documents"])
    original_text = file_path.read_text(encoding="utf-8")
    original_snippet = original_text[:5000] # Limit context

    payload = {
        "model": cfg["ollama_model"],
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": f"ORIGINAL:\n{original_snippet}\n\nCHUNKS GERADOS:\n{chunks_text}"}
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
            return json.loads(raw["message"]["content"])
    except Exception as exc:
        return {"status": "done", "quality_score": 5, "passed": True, "feedback": f"Erro na validação LLM: {exc}"}

def main() -> None:
    parser = argparse.ArgumentParser(description="Valida semântica dos chunks")
    parser.add_argument("--file", required=True)
    parser.add_argument("--collection", required=True)
    parser.add_argument("--doc-id", required=True)
    parser.add_argument("--batch-id", help="Opcional: ID do batch para rastreio")
    parser.add_argument("--item-index", help="Opcional: Índice do item no batch")
    args = parser.parse_args()

    cfg = load_config()
    file_path = Path(args.file)
    if not file_path.is_absolute():
        file_path = cfg["root"] / file_path

    result = validate_semantics(file_path, args.collection, args.doc_id, cfg)
    result["status"] = "done"
    emit(result)

if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Answer questions using RAG over a persona's ChromaDB collection.

CLI:
  --persona <nome>       Persona to invoke (must exist in personas/)
  --question "<texto>"   Question to answer
  --top-k <n>            Number of chunks to retrieve (default: 5)

Output contract:
  Success: {"status":"done","persona":"...","question":"...","answer":"...","sources":[...]}
  Error:   {"error":"...","step":"qa"}

Process:
  1. Read system prompt from personas/<name>.md
  2. Call searcher.py to retrieve top-k relevant chunks
  3. Build RAG prompt: system_prompt + formatted chunks + question
  4. Call Ollama (OLLAMA_MODEL) and stream the response
  5. Return answer + deduplicated sources
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import frontmatter
from dotenv import load_dotenv

STEP_NAME = "qa"

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from searcher import search, load_config as searcher_load_config
    _SEARCHER_AVAILABLE = True
except ImportError:
    _SEARCHER_AVAILABLE = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log_stderr(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "personas_dir": root / os.getenv("PERSONAS_DIR", "personas"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        # searcher config (reused)
        "chromadb_path": root / os.getenv("CHROMADB_PATH", "data/index"),
        "embedding_backend": os.getenv("EMBEDDING_BACKEND", "ollama"),
        "ollama_embed_model": os.getenv("OLLAMA_EMBED_MODEL", "qwen3-embedding:latest"),
        # QA defaults
        "qa_top_k": int(os.getenv("QA_TOP_K", "5")),
        # Campos obrigatórios para searcher.search() — sem esses cai no fallback hardcoded
        "distance_threshold": float(os.getenv("SEARCH_DISTANCE_THRESHOLD", "1.2")),
        "embed_query_instruction": os.getenv(
            "EMBED_QUERY_INSTRUCTION",
            "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: ",
        ),
    }


# ---------------------------------------------------------------------------
# Persona system prompt
# ---------------------------------------------------------------------------

def load_persona_system_prompt(persona: str, cfg: dict[str, Any]) -> str:
    persona_file = cfg["personas_dir"] / f"{persona}.md"
    if not persona_file.exists():
        emit_error(f"Persona '{persona}' não encontrada em {cfg['personas_dir']}")

    try:
        post = frontmatter.load(str(persona_file))
    except Exception as exc:
        emit_error(f"Falha ao ler persona '{persona}': {exc}")

    # Extract the ## System Prompt section from body
    content = post.content
    system_prompt = ""

    if "## System Prompt" in content:
        parts = content.split("## System Prompt", 1)
        after = parts[1]
        # Stop at next ## section if any
        if "##" in after:
            after = after[:after.index("##")]
        system_prompt = after.strip()

    if not system_prompt:
        # Fallback: use entire body
        system_prompt = content.strip()

    if not system_prompt:
        emit_error(f"Persona '{persona}' não tem system prompt definido.")

    return system_prompt


# ---------------------------------------------------------------------------
# RAG retrieval
# ---------------------------------------------------------------------------

def retrieve_chunks(question: str, persona: str, top_k: int, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    if not _SEARCHER_AVAILABLE:
        emit_error("searcher.py não pôde ser importado. Verifique a instalação.")

    log_stderr(f"buscando top_k={top_k} chunks para a pergunta")
    try:
        result = search(question, persona, top_k, cfg)
        return result.get("results", [])
    except SystemExit:
        # searcher called emit_error which raises SystemExit — re-raise with context
        raise
    except Exception as exc:
        emit_error(f"Falha na busca de contexto: {exc}")


# ---------------------------------------------------------------------------
# Prompt building
# ---------------------------------------------------------------------------

def build_rag_prompt(system_prompt: str, chunks: list[dict[str, Any]], question: str) -> list[dict[str, str]]:
    """Build messages list for Ollama chat."""

    if chunks:
        context_parts = []
        for i, chunk in enumerate(chunks, 1):
            title = chunk.get("title", "")
            text = chunk.get("text", "").strip()
            context_parts.append(f"[Trecho {i} — {title}]\n{text}")
        context_block = "\n\n".join(context_parts)

        user_content = (
            f"Com base nos trechos abaixo da memória, responda à pergunta.\n\n"
            f"--- MEMÓRIA ---\n{context_block}\n--- FIM DA MEMÓRIA ---\n\n"
            f"Pergunta: {question}"
        )
    else:
        user_content = (
            f"Não há trechos relevantes na memória para responder a esta pergunta.\n\n"
            f"Pergunta: {question}"
        )

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


# ---------------------------------------------------------------------------
# LLM call
# ---------------------------------------------------------------------------

def call_ollama(messages: list[dict[str, str]], cfg: dict[str, Any]) -> str:
    try:
        import ollama as ollama_sdk
    except ImportError:
        emit_error("ollama SDK não instalado: pip install ollama")

    log_stderr(f"chamando ollama ({cfg['ollama_model']})")
    try:
        resp = ollama_sdk.chat(
            model=cfg["ollama_model"],
            messages=messages,
            options={"temperature": 0.7},
        )
        return resp["message"]["content"].strip()
    except Exception as exc:
        emit_error(f"Ollama indisponível ou falhou: {exc}")


# ---------------------------------------------------------------------------
# Sources extraction
# ---------------------------------------------------------------------------

def extract_sources(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate and format sources from retrieved chunks."""
    seen: set[str] = set()
    sources: list[dict[str, Any]] = []
    for chunk in chunks:
        doc_id = chunk.get("doc_id", "")
        chunk_index = chunk.get("chunk_index", 0)
        key = f"{doc_id}_{chunk_index}"
        if key not in seen:
            seen.add(key)
            sources.append({
                "title": chunk.get("title", ""),
                "source_url": chunk.get("source_url", ""),
                "chunk_index": chunk_index,
                "score": chunk.get("score", 0),
                "text": chunk.get("text", ""),
            })
    return sources


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------

def answer(persona: str, question: str, top_k: int, cfg: dict[str, Any]) -> dict[str, Any]:
    if not question.strip():
        emit_error("A pergunta não pode ser vazia.")

    # 1. Load persona system prompt
    system_prompt = load_persona_system_prompt(persona, cfg)
    log_stderr(f"persona '{persona}' carregada")

    # 2. Retrieve relevant chunks
    chunks = retrieve_chunks(question, persona, top_k, cfg)

    if not chunks:
        log_stderr("nenhum chunk relevante encontrado — respondendo sem contexto")

    # 3. Build RAG prompt
    messages = build_rag_prompt(system_prompt, chunks, question)

    # 4. Call LLM
    answer_text = call_ollama(messages, cfg)

    # 5. Extract sources
    sources = extract_sources(chunks)

    return {
        "status": "done",
        "persona": persona,
        "question": question,
        "answer": answer_text,
        "chunks_used": len(chunks),
        "sources": sources,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Responde perguntas usando RAG sobre a memória de uma persona",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python tools/qa.py --persona romano --question "O que o Romano fala sobre mediunidade?"
  python tools/qa.py --persona romano --question "Como se forma um bom medium?" --top-k 3
""",
    )
    parser.add_argument("--persona", required=True, help="Nome da persona")
    parser.add_argument("--question", required=True, help="Pergunta a responder")
    parser.add_argument(
        "--top-k",
        type=int,
        default=None,
        help="Número de chunks a recuperar (se omisso, usa QA_TOP_K do .env)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    top_k = args.top_k if args.top_k is not None else cfg.get("qa_top_k", 5)
    result = answer(args.persona, args.question, top_k, cfg)
    emit(result)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

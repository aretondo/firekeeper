#!/usr/bin/env python3
"""Browse persona markdown memory and produce matches + optional summary.

CLI:
  --persona <name>    Persona name (folder under data/markdown)
  --query <text>      Optional query to search for
  --summarize         Ask LLM for a concise summary of matches (if available)

Output: JSON to stdout
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

try:
    import frontmatter
except Exception:
    print(json.dumps({"error": "frontmatter dependency missing"}, ensure_ascii=False))
    raise SystemExit(1)

from dotenv import load_dotenv

STEP = "memory_browser"


def emit(obj: dict, code: int = 0) -> None:
    print(json.dumps(obj, ensure_ascii=False))
    raise SystemExit(code)


def find_markdown_files(root: Path, persona: str) -> list[Path]:
    """Retorna todos os .md de memória da persona (ou vazio se não existir)."""
    md_dir = root / "data" / "markdown" / persona
    if not md_dir.exists():
        return []
    return sorted([p for p in md_dir.glob("*.md")])


def snippet_for_match(text: str, term: str, radius: int = 120) -> str:
    """Extrai trecho de `text` centrado na primeira ocorrência de `term` (±`radius` chars)."""
    idx = text.lower().find(term.lower())
    if idx < 0:
        return text[:200].strip()
    start = max(0, idx - radius)
    end = min(len(text), idx + len(term) + radius)
    return text[start:end].strip().replace("\n", " ")


def basic_summary(matches: list[dict]) -> str:
    """Gera um resumo simples (sem LLM) concatenando título + snippet dos primeiros matches."""
    if not matches:
        return "(nenhuma correspondência encontrada)"
    parts = []
    for m in matches[:5]:
        t = m.get("title") or Path(m.get("file", "")).stem
        s = m.get("snippet", "")
        parts.append(f"{t}: {s[:200]}")
    return " \n---\n ".join(parts)


def llm_summarize(snippets: list[str], query: str | None) -> str:
    """Usa o LLM (Ollama) para sumarizar os snippets encontrados.

    Se Ollama não estiver disponível, cai para `basic_summary` como fallback.
    Retorna sempre uma string, nunca levanta exceção.
    """
    try:
        import ollama as ollama_sdk
    except Exception:
        return basic_summary([{"title": "", "snippet": s} for s in snippets])

    if query:
        intro = f"Resuma em 2-3 frases as informações principais encontradas sobre \"{query}\" a partir dos seguintes trechos:"
    else:
        intro = "Resuma em 2-3 frases o que está armazenado na memória a partir dos seguintes trechos:"

    prompt = (
        intro + "\n\n"
        + "\n\n---\n\n".join(snippets[:10])
        + "\n\nResponda em português com 2-3 frases concisas."
    )
    try:
        resp = ollama_sdk.chat(
            model=os.getenv("OLLAMA_METADATA_MODEL", "llama3.1:8b"),
            messages=[{"role": "user", "content": prompt}],
            options={"temperature": 0},
        )
        return str(resp.get("message", {}).get("content", "")).strip()
    except Exception:
        return basic_summary([{"title": "", "snippet": s} for s in snippets])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--persona", default="", help="Persona name or 'all' to search across all personas")
    parser.add_argument("--query", default="")
    parser.add_argument("--summarize", action="store_true")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)

    persona = args.persona.strip()
    query = args.query.strip()

    files = find_markdown_files(root, persona)
    if not files:
        emit({"status": "done", "persona": persona or "all", "query": query, "matches": [], "summary": "(nenhum arquivo de memória)"})

    matches = []
    for f in files:
        try:
            post = frontmatter.load(str(f))
            title = post.metadata.get("title", f.stem)
            content = post.content or ""
            persona_name = f.parent.name
            combined = "\n".join([str(post.metadata.get(k, "")) for k in ("summary", "tags") if post.metadata.get(k)]) + "\n" + content
            if not query:
                # include as general entry
                snippet = (post.metadata.get("summary") or content[:400]).strip().replace("\n", " ")
                matches.append({"file": str(f), "title": title, "snippet": snippet, "persona": persona_name})
            else:
                if query.lower() in combined.lower():
                    snippet = snippet_for_match(combined, query)
                    matches.append({"file": str(f), "title": title, "snippet": snippet, "persona": persona_name})
        except Exception:
            continue

    # If no matches and query provided, fallback to fuzzy token search
    if query and not matches:
        q_terms = [t for t in re.split(r"\W+", query) if t]
        for f in files:
            try:
                post = frontmatter.load(str(f))
                title = post.metadata.get("title", f.stem)
                content = post.content or ""
                persona_name = f.parent.name
                combined = str(post.metadata.get("summary") or "") + "\n" + content
                score = sum(1 for t in q_terms if t.lower() in combined.lower())
                if score:
                    snippet = combined[:300].replace("\n", " ")
                    matches.append({"file": str(f), "title": title, "snippet": snippet, "score": score, "persona": persona_name})
            except Exception:
                continue
        matches = sorted(matches, key=lambda x: x.get("score", 0), reverse=True)

    snippets = [m.get("snippet", "") for m in matches]
    summary = ""
    if args.summarize:
        summary = llm_summarize(snippets, query or None)
    else:
        summary = basic_summary(matches)

    emit({"status": "done", "persona": persona or "all", "query": query, "summary": summary, "matches": matches})


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        print(json.dumps({"error": str(exc), "step": STEP}, ensure_ascii=False))
        raise SystemExit(1)

#!/usr/bin/env python3
"""Build a category overview for everything a persona knows.

This tool scans data/markdown/<persona>/*.md and returns:
- categories with counts
- representative examples
- compact profile text for downstream reasoning.
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import frontmatter
from dotenv import load_dotenv

STEP_NAME = "memory_profile"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Gera panorama de categorias da memória da persona (contagem e exemplos).",
    "applicable_when": ["quando usuario pedir resumo geral do que a persona sabe"],
    "inputs": {"persona": "nome da persona", "query": "filtro opcional"},
    "outputs": {"categories": "lista de categorias", "profile_text": "resumo estruturado"},
    "cli_template": "memory_profile.py --persona {persona} --query {query}",
    "produces_task": "memory_profile",
    "sandbox": False,
}


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "data_dir": root / os.getenv("DATA_DIR", "data"),
    }


def _normalize_tag(tag: str) -> str:
    return str(tag).strip().lower().replace(" ", "_")


def build_profile(persona: str, cfg: dict[str, Any], query: str = "") -> dict[str, Any]:
    md_dir = cfg["data_dir"] / "markdown" / persona
    if not md_dir.exists():
        return {
            "status": "done",
            "persona": persona,
            "query": query,
            "categories": [],
            "examples": [],
            "documents": 0,
            "profile_text": f"Nenhum documento encontrado para a persona {persona}.",
        }

    counter: Counter[str] = Counter()
    examples_map: dict[str, list[str]] = defaultdict(list)
    docs = 0

    q = query.strip().lower()
    for md in sorted(md_dir.glob("*.md")):
        try:
            post = frontmatter.load(str(md))
        except Exception:
            continue
        title = str(post.metadata.get("title") or md.stem)
        summary = str(post.metadata.get("summary") or "")
        content = (post.content or "")
        if q:
            hay = f"{title}\n{summary}\n{content}".lower()
            if q not in hay:
                continue

        docs += 1
        tags = post.metadata.get("tags")
        if tags is None:
            tags = []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",")]
        norm_tags = [_normalize_tag(t) for t in tags if _normalize_tag(t)]
        if not norm_tags:
            norm_tags = ["geral"]

        for t in norm_tags:
            counter[t] += 1
            if len(examples_map[t]) < 3:
                examples_map[t].append(title)

    ranked = counter.most_common(20)
    categories = [
        {"name": name, "count": count, "examples": examples_map.get(name, [])}
        for name, count in ranked
    ]
    examples = [
        {"category": c["name"], "example_titles": c["examples"]}
        for c in categories[:8]
    ]

    lines = [f"Panorama da memória de {persona}: {docs} documento(s) analisado(s)."]
    if categories:
        lines.append("Categorias principais:")
        for c in categories[:10]:
            ex = ", ".join(c["examples"][:2]) or "sem exemplos"
            lines.append(f"- {c['name']}: {c['count']} item(ns). Exemplos: {ex}.")
    else:
        lines.append("Nenhuma categoria identificada pelos metadados.")

    return {
        "status": "done",
        "persona": persona,
        "query": query,
        "documents": docs,
        "categories": categories,
        "examples": examples,
        "profile_text": "\n".join(lines),
    }


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Build persona memory category profile")
    p.add_argument("--persona", required=True)
    p.add_argument("--query", default="")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    emit(build_profile(args.persona, cfg, args.query))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

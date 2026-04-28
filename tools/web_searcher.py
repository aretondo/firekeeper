#!/usr/bin/env python3
"""Search the web via DuckDuckGo, then crawl each result with Playwright.

Fluxo:
  1. Usa duckduckgo-search (lib Python, sem browser) para obter URLs dos N primeiros resultados
  2. Para cada URL, chama crawl_page() do site_analyzer (Playwright headless) → DOM text + screenshots
  3. Agrega tudo em um único batch com N items (um por resultado)

CLI:
  --query "<texto>"      Consulta de busca (obrigatório)
  --persona <name>       Persona destino (obrigatório)
  --max-results <n>      Máximo de resultados a crawlear (default: 5)
  --max-scrolls <n>      Scrolls por página no Playwright (default: 3)
  --max-clicks <n>       Links a seguir por página (default: 0 — sem recursão)
  --include-snippets     Salva o snippet do DDG mesmo sem crawl bem-sucedido

Output contract:
  Success: {"status":"done","batch_id":...,"query":...,"results_found":N,"items_crawled":K}
  Error:   {"error":"...","step":"web_searcher"}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

# site_analyzer está na mesma pasta — importa funções internas
sys.path.insert(0, str(Path(__file__).resolve().parent))

STEP_NAME = "web_searcher"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


def slugify(value: str, max_length: int = 60) -> str:
    base = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    base = re.sub(r"[^a-zA-Z0-9]+", "_", base).strip("_").lower()
    return (base or "result")[:max_length]


def to_relpath(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def load_config():
    """Reusa AppConfig do site_analyzer."""
    from site_analyzer import load_config as _load
    return _load()


def validate_persona(cfg, persona: str) -> str:
    from site_analyzer import validate_persona as _vp
    return _vp(cfg, persona)


# ---------------------------------------------------------------------------
# DDG search
# ---------------------------------------------------------------------------

_SEARCH_ENGINE_PATTERN = re.compile(
    r"(?:www\.)?(?:google|bing|yahoo|duckduckgo|ecosia|brave)\.[a-z]{2,6}/"
    r"(?:search|html|s|results)",
    re.IGNORECASE,
)


def is_search_engine_url(url: str) -> bool:
    return bool(_SEARCH_ENGINE_PATTERN.search(url))


def extract_query_from_url(url: str) -> str | None:
    """Extrai parâmetro q= de URLs de buscadores."""
    from urllib.parse import urlparse, parse_qs
    qs = parse_qs(urlparse(url).query)
    candidates = qs.get("q") or qs.get("p") or qs.get("query") or []
    return candidates[0] if candidates else None


def ddg_search(query: str, max_results: int) -> list[dict[str, str]]:
    """Retorna lista de {title, url, snippet} via pacote ddgs (DuckDuckGo)."""
    try:
        from ddgs import DDGS
    except ImportError:
        emit_error(
            "Biblioteca 'ddgs' não instalada. "
            "Execute: pip install ddgs"
        )

    results = []
    log(f"DDG search: '{query}' (max={max_results})")
    try:
        with DDGS() as ddgs:
            for r in ddgs.text(query, max_results=max_results):
                results.append({
                    "title": r.get("title", ""),
                    "url": r.get("href", ""),
                    "snippet": r.get("body", ""),
                })
                log(f"  → {r.get('href','')[:80]}")
    except Exception as exc:
        emit_error(f"Falha na busca DDG: {exc}")
    return results


# ---------------------------------------------------------------------------
# Batch helpers
# ---------------------------------------------------------------------------


def _save_batch_file(batch_file: Path, batch_data: dict[str, Any]) -> None:
    frontmatter_yaml = yaml.dump(
        batch_data,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
    )
    batch_file.write_text(f"---\n{frontmatter_yaml}---\n", encoding="utf-8")


def generate_unique_batch_id(cfg, persona: str) -> str:
    from site_analyzer import generate_unique_batch_id as _g
    return _g(cfg, persona)


# ---------------------------------------------------------------------------
# Crawl one search result
# ---------------------------------------------------------------------------


def crawl_result(
    page,
    item_idx: int,
    result: dict[str, str],
    cfg,
    raw_dir: Path,
    max_scrolls: int,
    max_clicks: int,
) -> dict[str, Any]:
    """
    Crawl a single search result URL.
    Returns item dict compatible with batch manifest.
    """
    from site_analyzer import (
        crawl_page,
        compile_content,
        DEFAULT_ITEM_TASKS,
    )
    # site_analyzer exports DEFAULT_ITEM_TASKS via batch_manager import
    from batch_manager import DEFAULT_ITEM_TASKS as _DIT  # noqa: F401

    url = result["url"]
    title = result["title"] or url
    snippet = result["snippet"]
    url_slug = slugify(f"{item_idx:02d}_{title[:40]}")

    item_raw_dir = raw_dir / f"item_{item_idx:02d}"
    item_raw_dir.mkdir(parents=True, exist_ok=True)

    log(f"[item {item_idx}] Crawling: {url[:80]}")

    visited: set[str] = set()
    try:
        sections, _, images, ocr_texts, dom_files = crawl_page(
            page, url, cfg,
            max_scrolls=max_scrolls,
            max_clicks=max_clicks,
            max_depth=0,
            depth=0,
            visited_urls=visited,
            raw_dir=item_raw_dir,
        )
    except Exception as exc:
        log(f"[item {item_idx}] Erro no crawl: {exc}")
        sections, images, ocr_texts, dom_files = [], [], [], []

    # Build content
    if sections:
        content = compile_content(url, sections)
    elif snippet:
        # Fallback: usa snippet do DDG se o crawl falhou
        content = (
            f"=== Resultado de busca: {url} ===\n"
            f"=== Título: {title} ===\n\n"
            f"{snippet}"
        )
        log(f"[item {item_idx}] Crawl vazio — usando snippet DDG")
    else:
        content = f"=== Sem conteúdo coletado: {url} ==="

    raw_path = item_raw_dir / f"{url_slug}_raw.txt"
    raw_path.write_text(content, encoding="utf-8")

    ocr_content = "\n\n".join(s.strip() for s in ocr_texts if s and s.strip())
    if not ocr_content:
        dom_parts = []
        for df in (dom_files or []):
            try:
                dom_parts.append(df.read_text(encoding="utf-8").strip())
            except Exception:
                pass
        ocr_content = "\n\n".join(dom_parts) or content

    ocr_path = item_raw_dir / f"{url_slug}_ocr.txt"
    ocr_path.write_text(ocr_content, encoding="utf-8")

    image_rels = [to_relpath(p, cfg.root) for p in images]
    dom_rels = [to_relpath(p, cfg.root) for p in dom_files]

    tasks = {
        "download": "done",
        "transcribe": "done",
        "format": "pending",
        "chunk": "pending",
        "embed": "pending",
    }

    return {
        "index": item_idx,
        "title": title,
        "url": url,
        "slug": url_slug,
        "snippet": snippet,
        "status": "done" if sections else "partial",
        "downloaded_file": None,
        "error": None,
        "source_type": "web_search",
        "tasks": tasks,
        "tool_outputs": {
            "download": {"source_url": url, "images": image_rels + dom_rels},
            "transcribe": {
                "raw_file": to_relpath(raw_path, cfg.root),
                "ocr_file": to_relpath(ocr_path, cfg.root),
            },
        },
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Helpers de profundidade
# ---------------------------------------------------------------------------


def _superficial_items(
    results: list[dict[str, str]],
    cfg,
    raw_dir: Path,
) -> tuple[list[dict[str, Any]], int]:
    """Constrói items de batch a partir dos snippets DDG — sem Playwright."""
    items: list[dict[str, Any]] = []
    for idx, result in enumerate(results):
        url = result.get("url", "")
        if not url or not url.startswith("http"):
            continue
        title = result.get("title") or url
        snippet = result.get("snippet") or "(sem snippet)"
        url_slug = slugify(f"{idx:02d}_{title[:40]}")

        item_raw_dir = raw_dir / f"item_{idx:02d}"
        item_raw_dir.mkdir(parents=True, exist_ok=True)

        content = (
            f"=== Resultado de busca (superficial): {url} ===\n"
            f"=== Título: {title} ===\n\n"
            f"{snippet}"
        )
        raw_path = item_raw_dir / f"{url_slug}_raw.txt"
        raw_path.write_text(content, encoding="utf-8")

        items.append({
            "index": idx,
            "title": title,
            "url": url,
            "slug": url_slug,
            "snippet": snippet,
            "status": "done",
            "downloaded_file": None,
            "error": None,
            "source_type": "web_search",
            "tasks": {
                "download": "done",
                "transcribe": "done",
                "format": "pending",
                "chunk": "pending",
                "embed": "pending",
            },
            "tool_outputs": {
                "download": {"source_url": url, "images": []},
                "transcribe": {
                    "raw_file": to_relpath(raw_path, cfg.root),
                    "ocr_file": to_relpath(raw_path, cfg.root),
                },
            },
        })
        log(f"[superficial item {idx}] {url[:80]}")

    return items, len(items)


def _suggest_followup_queries(initial_query: str, found_items: list[dict[str, Any]]) -> list[str]:
    """Usa LLM para sugerir consultas de busca complementares baseadas nos resultados encontrados."""
    import ollama as _ollama

    model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
    base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

    titles = [it.get("title", "") for it in found_items if it.get("title")]
    snippets = [it.get("snippet", "") for it in found_items if it.get("snippet")]

    context = "\n".join(f"- {t}" for t in titles[:8])
    if snippets:
        context += "\n\nTrechos encontrados:\n" + "\n".join(f"- {s[:120]}" for s in snippets[:4])

    prompt = (
        f'Realizei uma busca por "{initial_query}" e encontrei:\n{context}\n\n'
        f'Baseado nesses resultados, sugira 2 consultas de busca adicionais em português '
        f'para aprofundar o tema, cobrindo aspectos importantes que ainda não apareceram.\n'
        f'Retorne APENAS JSON: {{"queries": ["consulta1", "consulta2"]}}\n'
        f'Sem texto adicional.'
    )

    try:
        client = _ollama.Client(host=base_url)
        resp = client.chat(
            model=model,
            messages=[{"role": "user", "content": prompt}],
        )
        raw = resp["message"]["content"]
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start >= 0 and end > start:
            data = json.loads(raw[start:end])
            queries = [q.strip() for q in data.get("queries", []) if q.strip()]
            log(f"Consultas sugeridas pelo LLM: {queries}")
            return queries[:3]
    except Exception as exc:
        log(f"Falha ao sugerir consultas complementares: {exc}")
    return []


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Busca na web via DDG + Playwright crawler.")
    parser.add_argument("--query", required=True, help="Consulta de busca")
    parser.add_argument("--persona", required=True, help="Persona destino")
    parser.add_argument("--max-results", type=int, default=5, help="Máximo de resultados a crawlear (default: 5)")
    parser.add_argument("--max-scrolls", type=int, default=3, help="Scrolls por página no Playwright (default: 3)")
    parser.add_argument("--max-clicks", type=int, default=0, help="Links a seguir por página (default: 0)")
    parser.add_argument("--depth", choices=["superficial", "normal", "detalhada"], default="normal",
                        help="Profundidade: superficial (só DDG, sem Playwright), normal (padrão), detalhada (iterativa)")
    parser.add_argument("--no-mobile", dest="mobile", action="store_false", help="Usar viewport desktop")
    parser.set_defaults(mobile=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    persona = validate_persona(cfg, args.persona)

    # 1. Busca DDG
    results = ddg_search(args.query, args.max_results)
    if not results:
        emit_error(f"Nenhum resultado encontrado para: '{args.query}'")

    log(f"{len(results)} resultado(s) encontrado(s)")

    # 2. Prepara diretório do batch
    batch_id = generate_unique_batch_id(cfg, persona)
    raw_dir = cfg.data_dir / "raw" / persona / batch_id
    raw_dir.mkdir(parents=True, exist_ok=True)

    items: list[dict[str, Any]] = []
    items_crawled = 0

    if args.depth == "superficial":
        # --- Modo superficial: sem Playwright, apenas snippets DDG ---
        log("Modo superficial: usando apenas snippets DDG (sem Playwright)")
        items, items_crawled = _superficial_items(results, cfg, raw_dir)
    else:
        # --- Modos normal e detalhada: usa Playwright ---
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            emit_error("Playwright não instalado. Execute: pip install playwright && playwright install chromium")

        mobile_ua = (
            "Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) "
            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.0 Mobile/15E148 Safari/604.1"
        )

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            if args.mobile:
                context = browser.new_context(
                    viewport={"width": 390, "height": 844},
                    user_agent=mobile_ua,
                    is_mobile=True,
                    has_touch=True,
                )
            else:
                context = browser.new_context(
                    viewport={"width": 1280, "height": 800},
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0.0.0 Safari/537.36"
                    ),
                )
            page = context.new_page()

            try:
                for idx, result in enumerate(results):
                    url = result.get("url", "")
                    if not url or not url.startswith("http"):
                        log(f"[item {idx}] URL inválida, pulando: {url!r}")
                        continue
                    item = crawl_result(
                        page, idx, result, cfg, raw_dir,
                        max_scrolls=args.max_scrolls,
                        max_clicks=args.max_clicks,
                    )
                    items.append(item)
                    if item["status"] in ("done", "partial"):
                        items_crawled += 1

                # --- Modo detalhada: LLM sugere consultas complementares ---
                if args.depth == "detalhada" and items:
                    followup_queries = _suggest_followup_queries(args.query, items)
                    for fq in followup_queries[:2]:
                        log(f"Busca complementar: '{fq}'")
                        fq_results = ddg_search(fq, max_results=3)
                        for fq_result in fq_results:
                            fq_url = fq_result.get("url", "")
                            if not fq_url or not fq_url.startswith("http"):
                                continue
                            # Evita URLs já visitadas
                            if any(it.get("url") == fq_url for it in items):
                                log(f"URL duplicada, pulando: {fq_url[:60]}")
                                continue
                            idx_new = len(items)
                            item = crawl_result(
                                page, idx_new, fq_result, cfg, raw_dir,
                                max_scrolls=args.max_scrolls,
                                max_clicks=args.max_clicks,
                            )
                            # Anota a query de origem no item
                            item["followup_query"] = fq
                            items.append(item)
                            if item["status"] in ("done", "partial"):
                                items_crawled += 1
            finally:
                browser.close()

    if not items:
        emit_error("Nenhum item pôde ser processado.")

    # 4. Cria batch manifest
    batch_data: dict[str, Any] = {
        "batch_id": batch_id,
        "persona": persona,
        "source_url": f"web_search:{args.query}",
        "query": args.query,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_items": len(items),
        "status": "processing",
        "items": items,
    }

    batch_dir = cfg.data_dir / "batches" / persona
    batch_dir.mkdir(parents=True, exist_ok=True)
    batch_file = batch_dir / f"batch_{batch_id}.md"
    _save_batch_file(batch_file, batch_data)
    log(f"Batch criado: {batch_file.name} ({len(items)} items)")

    emit({
        "status": "done",
        "batch_id": batch_id,
        "query": args.query,
        "results_found": len(results),
        "items_crawled": items_crawled,
        "persona": persona,
    })


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

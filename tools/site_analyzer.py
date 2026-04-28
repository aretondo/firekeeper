#!/usr/bin/env python3
"""Analyze websites via screenshot + LLaVA vision — no HTML parsing needed.

Behavior:
- Opens the URL in a headless Chromium browser (Playwright)
- Takes screenshots while scrolling; sends each to LLaVA for OCR + description
- Collects links relevant to the persona and navigates them recursively
- Compiles all text into a _raw.txt and creates a batch manifest

CLI:
  --url <URL>            Target URL (required)
  --persona <name>       Persona name (required)
  --max-scrolls <n>      Max scroll iterations per page (default: 5)
  --max-clicks <n>       Max relevant links to follow (default: 3)
  --max-depth <n>        Max recursion depth (default: 2)
  --title <text>         Override batch item title

Output contract:
  Success: {"status": "done", "batch_id": ..., "source_type": "website", ...}
  Error:   {"error": "...", "step": "site_analyzer"}
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from io import BytesIO
import concurrent.futures
from urllib.parse import urljoin, urlparse

import yaml
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from batch_manager import DEFAULT_ITEM_TASKS

STEP_NAME = "site_analyzer"

# ---------------------------------------------------------------------------
# Config & utilities
# ---------------------------------------------------------------------------


@dataclass
class AppConfig:
    root: Path
    data_dir: Path
    personas_dir: Path
    vision_model: str


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


def load_config() -> AppConfig:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env")
    return AppConfig(
        root=root,
        data_dir=root / os.getenv("DATA_DIR", "data"),
        personas_dir=root / os.getenv("PERSONAS_DIR", "personas"),
        vision_model=os.getenv("OLLAMA_VISION_MODEL", "llava:7b"),
    )


def slugify(value: str, max_length: int = 80) -> str:
    base = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    base = re.sub(r"[^a-zA-Z0-9]+", "_", base).strip("_").lower()
    return (base or "site")[:max_length]


# ---------------------------------------------------------------------------
# DOM text cleaning
# ---------------------------------------------------------------------------

# Navigation/UI single-token labels that appear as isolated lines in DOM dumps.
# These are filtered when they appear as standalone lines (≤3 words).
_DOM_NOISE_WORDS: frozenset[str] = frozenset({
    "procurar", "idioma", "vigiar", "editar", "buscar", "search", "menu",
    "home", "início", "voltar", "fechar", "compartilhar", "inscrever",
    "assinar", "newsletter", "subscribe", "notifications", "notificações",
    "login", "entrar", "cadastrar", "sair", "skip", "pular",
    "copyright", "privacidade", "cookies", "termos", "settings",
    "ver mais", "leia mais", "read more", "saiba mais",
    "compartilhar notícia", "ver comentários",
})


def clean_dom_text(text: str) -> str:
    """Remove typical nav/UI boilerplate from DOM text extraction.

    Strategy:
    - Deduplicate lines.
    - Drop isolated lines (≤3 words) whose lowercase content is in _DOM_NOISE_WORDS.
    - Collapse runs of blank lines to at most one blank line.
    """
    seen: set[str] = set()
    cleaned: list[str] = []
    consecutive_blank = 0
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            if consecutive_blank == 0:
                cleaned.append("")
            consecutive_blank += 1
            continue
        consecutive_blank = 0
        if line in seen:
            continue
        seen.add(line)
        # Filter isolated noise words/phrases
        lower = line.lower()
        words = lower.split()
        if len(words) <= 3 and lower in _DOM_NOISE_WORDS:
            continue
        cleaned.append(line)
    return "\n".join(cleaned).strip()


def to_relpath(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


def validate_persona(cfg: AppConfig, persona: str) -> str:
    normalized = persona.strip().lower()
    if not normalized:
        emit_error("Persona nao pode ser vazia")
    persona_file = cfg.personas_dir / f"{normalized}.md"
    if not persona_file.exists():
        emit_error(f"Persona '{normalized}' nao existe")
    return normalized


def generate_unique_batch_id(cfg: AppConfig, persona: str) -> str:
    base = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    candidate = base
    counter = 1
    batches_dir = cfg.data_dir / "batches" / persona
    while (batches_dir / f"batch_{candidate}.md").exists():
        candidate = f"{base}_{counter:02d}"
        counter += 1
    return candidate


def save_batch_file(batch_file: Path, batch_data: dict[str, Any]) -> None:
    frontmatter_yaml = yaml.dump(
        batch_data,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
    )
    batch_file.write_text(f"---\n{frontmatter_yaml}---\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Persona loading
# ---------------------------------------------------------------------------


def load_persona_description(cfg: AppConfig, persona: str) -> str:
    """Read the persona markdown file and return its full text content."""
    persona_file = cfg.personas_dir / f"{persona}.md"
    raw = persona_file.read_text(encoding="utf-8")
    # Strip YAML frontmatter if present
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) >= 3:
            return parts[2].strip()
    return raw.strip()


# ---------------------------------------------------------------------------
# Screenshot → LLaVA analysis
# ---------------------------------------------------------------------------

_ANALYZE_PROMPT_TEMPLATE = """\
You are a vision tool analyzing a webpage screenshot. Be concise.
1) In `description`: briefly describe what is visible in this page section (layout, content type, images, banners, etc). One or two sentences max.
2) In `links`: list the visible clickable link and button labels exactly as they appear.
3) In `relevant_links`: from `links`, pick the most important ones worth navigating to.

Do NOT transcribe body text — focus on describing the visual layout and identifying navigation targets.

Respond ONLY with valid JSON (no markdown fences, no extra text):
{"description": "...", "links": ["..."], "relevant_links": ["..."]}
"""


# ---------------------------------------------------------------------------
# Ollama lifecycle helpers
# ---------------------------------------------------------------------------


def _restart_ollama() -> None:
    """Kill all Ollama processes and restart the serve daemon.

    Called automatically when Ollama stops responding (timeout). Waits a few
    seconds after starting the daemon before returning so the next request has
    a chance to hit a live server.
    """
    import platform
    import subprocess
    import time

    log("Ollama timeout — matando processo e reiniciando...")
    try:
        if platform.system() == "Windows":
            subprocess.run(
                ["taskkill", "/F", "/IM", "ollama.exe"],
                capture_output=True, timeout=10,
            )
        else:
            subprocess.run(["pkill", "-f", "ollama"], capture_output=True, timeout=10)
        log("Processo Ollama encerrado.")
    except Exception as exc:
        log(f"Aviso: não foi possível matar Ollama: {exc}")

    time.sleep(2)

    try:
        if platform.system() == "Windows":
            subprocess.Popen(
                ["ollama", "serve"],
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        log("Ollama reiniciado — aguardando 6s para estabilizar...")
        time.sleep(6)
    except Exception as exc:
        log(f"Aviso: falha ao reiniciar Ollama: {exc}")


# ---------------------------------------------------------------------------
# Screenshot helpers
# ---------------------------------------------------------------------------


def screenshot_to_base64(page: Any, save_path: Path | None = None) -> tuple[str, bytes]:
    """Capture a viewport screenshot and return (base64, raw_bytes).

    If `save_path` is provided the PNG is written to disk for later inspection.
    """
    png_bytes = page.screenshot(full_page=False)

    # Attempt to downscale and compress the image to reduce LLaVA/GPU load.
    try:
        from PIL import Image

        img = Image.open(BytesIO(png_bytes)).convert("RGB")
        # 1024px max keeps mobile screenshots (390x844) intact; avoids resolution loss
        max_dim = 1024
        w, h = img.size
        if max(w, h) > max_dim:
            ratio = max_dim / float(max(w, h))
            new_size = (int(w * ratio), int(h * ratio))
            img = img.resize(new_size, Image.LANCZOS)

        out = BytesIO()
        # quality=85: bom equilíbrio entre tamanho e fidelidade de texto para OCR
        img.save(out, format="JPEG", quality=85, optimize=True)
        out_bytes = out.getvalue()

        if save_path is not None:
            try:
                save_path.write_bytes(out_bytes)
            except Exception:
                log(f"Falha ao salvar screenshot (comprimida): {save_path}")

        log(f"Screenshot capturada ({w}x{h}) → enviada {len(out_bytes)} bytes")
        return base64.b64encode(out_bytes).decode("utf-8"), out_bytes
    except Exception as exc:
        # Fallback: send original PNG bytes
        if save_path is not None:
            try:
                save_path.write_bytes(png_bytes)
            except Exception:
                log(f"Falha ao salvar screenshot (original): {save_path}")
        log(f"Compressão de imagem falhou, enviando PNG original: {exc}")
        return base64.b64encode(png_bytes).decode("utf-8"), png_bytes


def analyze_screenshot(
    b64_image: str,
    vision_model: str,
    save_raw_path: Path | None = None,
    ollama_timeout: int = 20,
) -> dict[str, Any]:
    """Send a screenshot to the vision model for description + link detection only.

    Text extraction is NOT performed here — text comes from the DOM.
    Returns {"description": str, "relevant_links": list[str]}.
    On timeout, kills and restarts Ollama, then returns an empty result.
    """
    try:
        import ollama as ollama_sdk
    except ImportError as exc:
        emit_error(f"Dependencia ausente (ollama SDK): {exc}")

    prompt = _ANALYZE_PROMPT_TEMPLATE

    def _call_ollama() -> dict:
        return ollama_sdk.chat(
            model=vision_model,
            messages=[{"role": "user", "content": prompt, "images": [b64_image]}],
            # NOTE: format="json" removed — grammar-constrained sampling locks GPU at 100%
            options={"temperature": 0},
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        fut = ex.submit(_call_ollama)
        try:
            response = fut.result(timeout=ollama_timeout)
        except concurrent.futures.TimeoutError:
            log(f"Ollama não respondeu em {ollama_timeout}s — reiniciando serviço")
            if save_raw_path is not None:
                try:
                    save_raw_path.write_text("[TIMEOUT]", encoding="utf-8")
                except Exception:
                    pass
            _restart_ollama()
            return {"description": "", "relevant_links": []}
        except Exception as exc:
            log(f"Erro na chamada ao Ollama: {exc}")
            return {"description": "", "relevant_links": []}

    raw_content = str(response.get("message", {}).get("content", "")).strip()
    if save_raw_path is not None:
        try:
            save_raw_path.write_text(raw_content, encoding="utf-8")
        except Exception:
            log(f"Falha ao salvar resposta bruta do modelo: {save_raw_path}")

    log(f"Resposta do modelo (raw, primeiros 300 chars): {raw_content[:300]!r}")

    # Strip code fences that some models wrap around JSON
    json_str = raw_content
    if "```" in json_str:
        match = re.search(r"```(?:json)?\s*([\s\S]+?)```", json_str)
        if match:
            json_str = match.group(1).strip()

    try:
        parsed = json.loads(json_str)
        description = str(parsed.get("description", "")).strip()
        relevant_links = list(parsed.get("relevant_links", []))
        log(f"Visão OK — description[{len(description)} chars], relevant_links={len(relevant_links)}")
        return {"description": description, "relevant_links": relevant_links}
    except (json.JSONDecodeError, ValueError) as exc:
        log(f"JSON parse falhou ({exc}) — sem descrição nem links desta screenshot")
        return {"description": "", "relevant_links": []}


# ---------------------------------------------------------------------------
# Link resolution
# ---------------------------------------------------------------------------


def resolve_links_on_page(page: Any, link_texts: list[str], base_url: str) -> list[str]:
    """Try to resolve link texts to actual URLs by querying the DOM."""
    resolved: list[str] = []
    for text in link_texts:
        try:
            # Find anchor whose visible text closely matches
            safe_text = text.replace("'", "\\'").replace('"', '\\"')[:80]
            href = page.evaluate(
                f"""() => {{
                    const anchors = Array.from(document.querySelectorAll('a[href]'));
                    const match = anchors.find(a => a.innerText.trim().toLowerCase().includes('{safe_text.lower()}'));
                    return match ? match.href : null;
                }}"""
            )
            if href and href.startswith("http"):
                resolved.append(href)
        except Exception:
            pass
    return list(dict.fromkeys(resolved))  # deduplicate preserving order


# ---------------------------------------------------------------------------
# Cookie banner dismissal
# ---------------------------------------------------------------------------

# Texto dos botões de aceitar/rejeitar cookies — ordem: rejeitar primeiro (menos intrusivo)
_COOKIE_BUTTON_TEXTS: list[str] = [
    # Rejeitar (preferido — coleta menos dados)
    "Rejeitar cookies", "Rejeitar tudo", "Rejeitar todos", "Recusar cookies",
    "Recusar tudo", "Reject all", "Reject cookies", "Decline all", "Decline",
    # Aceitar (fallback — garante que o banner suma)
    "Aceitar cookies", "Aceitar tudo", "Aceitar todos", "Aceitar",
    "Accept all", "Accept cookies", "Allow all", "I accept", "Got it", "OK",
    # Gov.br específico
    "Aceitar cookies", "Gerenciar cookies",
]

# Seletores CSS comuns de banners de cookie e seus botões
_COOKIE_SELECTORS: list[str] = [
    # Botões genéricos dentro de banners conhecidos
    "[class*='cookie'] button", "[id*='cookie'] button",
    "[class*='consent'] button", "[id*='consent'] button",
    "[class*='gdpr'] button", "[id*='gdpr'] button",
    "[class*='lgpd'] button", "[id*='lgpd'] button",
    "[class*='privacy'] button", "[id*='privacy'] button",
    # OneTrust / CookieYes / Quantcast (os mais comuns no Brasil)
    "#onetrust-accept-btn-handler",
    "#onetrust-reject-all-handler",
    ".ot-sdk-btn",
    "#CybotCookiebotDialogBodyButtonDecline",
    "#CybotCookiebotDialogBodyLevelButtonLevelOptinDeclineAll",
    "#CybotCookiebotDialogBodyButtonAccept",
    ".cc-btn.cc-dismiss",
    ".cc-btn.cc-deny",
    "#cookieChoiceInfo button",
    ".cookie-compliance__agree",
    ".cookie-consent__button",
    # Gov.br
    "[data-testid='cookie-reject']",
    "[data-testid='cookie-accept']",
]


def dismiss_cookie_banner(page: Any) -> None:
    """Tenta fechar banners de cookie antes de capturar DOM ou screenshots.

    Estratégia:
      1. Tenta clicar em seletores CSS específicos de frameworks populares.
      2. Tenta clicar em botões visíveis pelo texto (português + inglês).
      3. Se qualquer clique for bem-sucedido, aguarda 800ms para o banner sumir.
    Todos os erros são ignorados — se nenhum banner existir, segue normalmente.
    """
    clicked = False

    # 1) Seletores CSS diretos
    for sel in _COOKIE_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=500):
                loc.click(timeout=1000)
                log(f"  Cookie banner fechado via seletor: {sel}")
                clicked = True
                break
        except Exception:
            continue

    # 2) Busca por texto do botão
    if not clicked:
        for text in _COOKIE_BUTTON_TEXTS:
            try:
                # Playwright: busca case-insensitive por texto exato ou parcial
                loc = page.get_by_role("button", name=text, exact=False).first
                if loc.is_visible(timeout=500):
                    loc.click(timeout=1000)
                    log(f"  Cookie banner fechado via texto: {text!r}")
                    clicked = True
                    break
            except Exception:
                continue

    if clicked:
        try:
            page.wait_for_timeout(800)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Page crawler
# ---------------------------------------------------------------------------


def crawl_page(
    page: Any,
    url: str,
    cfg: AppConfig,
    max_scrolls: int,
    max_clicks: int,
    max_depth: int,
    depth: int,
    visited_urls: set[str],
    raw_dir: Path,
) -> tuple[list[str], list[str], list[Path], list[str], list[Path]]:
    """
    Navigate to url, scroll-and-screenshot the page, analyze with LLaVA.
    Returns (sections, relevant_link_urls, image_paths, ocr_texts, dom_files).
    """
    if url in visited_urls:
        return [], [], [], [], []
    visited_urls.add(url)

    log(f"[depth={depth}] Abrindo: {url}")
    # Try domcontentloaded first (tolerant of analytics/trackers that never reach networkidle).
    # Fall back progressively if the page still doesn't load.
    _loaded = False
    for _wait, _timeout in [("domcontentloaded", 20000), ("load", 30000), ("commit", 15000)]:
        try:
            page.goto(url, wait_until=_wait, timeout=_timeout)
            log(f"  Página carregada (wait_until={_wait!r})")
            _loaded = True
            break
        except Exception as exc:
            log(f"  goto wait_until={_wait!r} falhou: {exc!s:.120}")
    if not _loaded:
        log(f"Não foi possível carregar {url} — abortando esta página")
        return [], [], [], [], []
    # Brief settle time so JS-rendered content has time to appear in the DOM
    try:
        page.wait_for_timeout(1500)
    except Exception:
        pass

    # Fechar banner de cookies antes de capturar DOM ou screenshots
    dismiss_cookie_banner(page)

    sections: list[str] = []
    all_relevant_texts: list[str] = []
    images: list[Path] = []
    ocr_texts: list[str] = []
    dom_files: list[Path] = []
    last_scroll_y: int = -1
    page_slug = slugify(url)

    # Extract full DOM text ONCE per page visit (before scroll loop)
    # This is always available as a reliable text source regardless of LLaVA quality
    # Smart DOM extraction: focus on main content area, strip nav/header/footer noise
    _DOM_EXTRACT_JS = """() => {
        const noise = [
            'nav', 'header', 'footer', 'aside',
            '[role="navigation"]', '[role="banner"]', '[role="contentinfo"]', '[role="complementary"]',
            'script', 'style', 'noscript',
            '.navbox', '.sidebar', '.toc', '#toc',
            '.mw-navigation', '#mw-navigation', '.mw-footer', '#footer-info',
            '.menu', '.navbar', '.breadcrumb', '.breadcrumbs',
            '[aria-hidden="true"]', '.cookie-banner', '.cookie-notice',
            '.ad', '.advertisement', '.promo', '.related-posts'
        ];
        const mains = [
            'main', 'article', '[role="main"]',
            '#content', '#main', '#main-content',
            '.main-content', '.article-content', '.post-content',
            '.entry-content', '.page-content',
            '.mw-body-content', '#mw-content-text'
        ];
        let root = null;
        for (const sel of mains) {
            const el = document.querySelector(sel);
            if (el && (el.innerText || '').trim().length > 200) { root = el; break; }
        }
        if (!root) root = document.body;
        const clone = root.cloneNode(true);
        for (const sel of noise) { clone.querySelectorAll(sel).forEach(el => el.remove()); }
        return (clone.innerText || clone.textContent || '').trim();
    }"""
    try:
        raw_dom = page.evaluate(_DOM_EXTRACT_JS) or ""
        # Some JS-heavy sites need extra time to hydrate; retry once if DOM looks empty
        if len(raw_dom.strip()) < 100:
            log("  DOM parece vazio, aguardando 2s para hidratação JS...")
            page.wait_for_timeout(2000)
            raw_dom = page.evaluate(_DOM_EXTRACT_JS) or ""
        log(f"  DOM bruto obtido: {len(raw_dom)} chars")
        dom_text = clean_dom_text(raw_dom)
        log(f"  DOM após limpeza: {len(dom_text)} chars")
    except Exception as exc:
        log(f"  Falha ao extrair DOM: {exc}")
        dom_text = ""

    # Save DOM text to disk as ground-truth reference for ingestion consensus
    dom_file = raw_dir / f"{page_slug}_d{depth}_dom.txt"
    try:
        dom_file.write_text(dom_text, encoding="utf-8")
        dom_files.append(dom_file)
        log(f"DOM texto salvo: {dom_file.name} ({len(dom_text)} chars)")
    except Exception as exc:
        log(f"Falha ao salvar DOM text: {exc}")

    for scroll_idx in range(max_scrolls):
        current_scroll_y: int = page.evaluate("() => window.scrollY")

        # Detect end of page (scroll position unchanged)
        if scroll_idx > 0 and current_scroll_y == last_scroll_y:
            log(f"Fim de página detectado no scroll {scroll_idx}")
            break
        last_scroll_y = current_scroll_y

        log(f"  Screenshot #{scroll_idx + 1} (scrollY={current_scroll_y})")
        screenshot_name = f"{page_slug}_d{depth}_s{scroll_idx+1}.png"
        screenshot_path = raw_dir / screenshot_name
        b64, _ = screenshot_to_base64(page, save_path=screenshot_path)
        llava_raw = raw_dir / f"{page_slug}_d{depth}_s{scroll_idx+1}_llava.txt"
        result = analyze_screenshot(
            b64,
            cfg.vision_model,
            save_raw_path=llava_raw,
            ollama_timeout=20,
        )

        images.append(screenshot_path)

        # LLaVA only contributes visual description — text comes from DOM
        if result["description"]:
            sections.append(f"[Descrição scroll {scroll_idx + 1}] {result['description']}")

        all_relevant_texts.extend(result.get("relevant_links", []))

        # Scroll down
        page.evaluate("() => window.scrollBy(0, window.innerHeight)")
        page.wait_for_timeout(600)

    # DOM text is the canonical text source for this page — add as final section
    if dom_text:
        sections.append(f"[Texto extraído DOM]\n{dom_text}")
        ocr_texts.append(dom_text)

    # Resolve relevant link texts to actual URLs via DOM
    relevant_urls = resolve_links_on_page(page, all_relevant_texts, url)

    # Recurse into relevant links if depth budget allows
    if depth < max_depth:
        for link_url in relevant_urls[:max_clicks]:
            if link_url in visited_urls:
                continue
            child_sections, _, child_images, child_ocr, child_dom_files = crawl_page(
                page, link_url, cfg,
                max_scrolls, max_clicks, max_depth,
                depth + 1, visited_urls, raw_dir,
            )
            if child_sections:
                sections.append(f"\n\n--- Página relacionada: {link_url} ---\n")
                sections.extend(child_sections)
            if child_images:
                images.extend(child_images)
            if child_ocr:
                ocr_texts.extend(child_ocr)
            if child_dom_files:
                dom_files.extend(child_dom_files)

    return sections, relevant_urls, images, ocr_texts, dom_files


# ---------------------------------------------------------------------------
# Content compilation & batch creation
# ---------------------------------------------------------------------------


def compile_content(url: str, sections: list[str]) -> str:
    """Build the archival _raw.txt content.

    LLaVA visual descriptions are relegated to a supplemental section at the
    end so they do not dilute the main text content used for indexing.
    DOM text sections (the canonical text source) come first.
    """
    header = f"=== Site analisado: {url} ===\n=== Data: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===\n\n"
    dom_sections = [s.strip() for s in sections if s.strip() and not s.strip().startswith("[Descrição scroll")]
    visual_sections = [s.strip() for s in sections if s.strip() and s.strip().startswith("[Descrição scroll")]
    body_parts = dom_sections
    if visual_sections:
        body_parts = body_parts + ["\n--- Contexto visual (LLaVA) ---\n"] + visual_sections
    body = "\n\n---\n\n".join(p for p in body_parts if p)
    return header + body


def create_batch_manifest(
    batch_id: str,
    persona: str,
    url: str,
    title: str,
    slug: str,
    raw_rel: str,
    cfg: AppConfig,
    transcribe_status: str = "skipped",
    transcribe_raw_rel: str | None = None,
    images: list[str] | None = None,
) -> Path:
    tasks = dict(DEFAULT_ITEM_TASKS)
    tasks["download"] = "done"
    tasks["transcribe"] = transcribe_status

    item: dict[str, Any] = {
        "index": 0,
        "title": title,
        "url": url,
        "slug": slug,
        "status": "done",
        "downloaded_file": None,
        "error": None,
        "source_type": "website",
        "tasks": tasks,
        "tool_outputs": {
            "download": {"source_url": url, "images": images or []},
            "transcribe": {"raw_file": transcribe_raw_rel or raw_rel},
        },
    }

    batch_data: dict[str, Any] = {
        "batch_id": batch_id,
        "persona": persona,
        "source_url": url,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_items": 1,
        "status": "processing",
        "items": [item],
    }

    batch_dir = cfg.data_dir / "batches" / persona
    batch_dir.mkdir(parents=True, exist_ok=True)
    batch_file = batch_dir / f"batch_{batch_id}.md"
    save_batch_file(batch_file, batch_data)
    return batch_file


# ---------------------------------------------------------------------------
# Argument parsing & main
# ---------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Analisa sites via screenshot + LLaVA.")
    parser.add_argument("--url", required=True, help="URL do site alvo")
    parser.add_argument("--persona", required=True, help="Nome da persona")
    parser.add_argument("--max-scrolls", type=int, default=5, help="Máximo de scrolls por página (default: 5)")
    parser.add_argument("--max-clicks", type=int, default=3, help="Máximo de links relevantes para seguir (default: 3)")
    parser.add_argument("--max-depth", type=int, default=2, help="Profundidade máxima de navegação (default: 2)")
    parser.add_argument("--title", default=None, help="Título do batch item (default: título da página)")
    parser.add_argument("--mobile", dest="mobile", action="store_true", help="Emular versão mobile (viewport e user agent)")
    parser.add_argument("--desktop", dest="mobile", action="store_false", help="Forçar versão desktop (override do padrão mobile)")
    parser.set_defaults(mobile=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    persona = validate_persona(cfg, args.persona)

    # Validate URL
    parsed_url = urlparse(args.url)
    if parsed_url.scheme not in {"http", "https"}:
        emit_error(f"URL inválida (deve começar com http:// ou https://): {args.url}")

    batch_id = generate_unique_batch_id(cfg, persona)
    raw_dir = cfg.data_dir / "raw" / persona / batch_id
    raw_dir.mkdir(parents=True, exist_ok=True)

    # Determine slug and title from URL (overridden after page load if possible)
    url_path = parsed_url.netloc + parsed_url.path
    slug = slugify(url_path)
    title = args.title or args.url

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        emit_error("Playwright não instalado. Execute: pip install playwright && playwright install chromium")

    log(f"Iniciando análise de {args.url} (max_scrolls={args.max_scrolls}, max_clicks={args.max_clicks}, max_depth={args.max_depth})")

    sections: list[str] = []
    visited_urls: set[str] = set()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        if args.mobile:
            mobile_ua = (
                "Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.0 Mobile/15E148 Safari/604.1"
            )
            context = browser.new_context(
                viewport={"width": 390, "height": 844},
                user_agent=mobile_ua,
                is_mobile=True,
                has_touch=True,
            )
            log("Modo mobile ativado: viewport 390x844, user agent iPhone")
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
            sections, _, images, ocr_texts, dom_files = crawl_page(
                page, args.url, cfg,
                args.max_scrolls, args.max_clicks, args.max_depth,
                depth=0, visited_urls=visited_urls, raw_dir=raw_dir,
            )

            # Try to get the actual page title if not overridden
            if args.title is None:
                try:
                    page_title = page.title()
                    if page_title and page_title.strip():
                        title = page_title.strip()
                        slug = slugify(title)
                except Exception:
                    pass
        finally:
            browser.close()

    if not sections:
        log("AVISO: nenhuma seção foi coletada. Verifique os logs acima para detalhes.")
        emit_error("Nenhum conteúdo foi coletado do site")

    content = compile_content(args.url, sections)

    raw_path = raw_dir / f"{slug}_raw.txt"
    raw_path.write_text(content, encoding="utf-8")
    raw_rel = to_relpath(raw_path, cfg.root)
    log(f"Conteúdo salvo: {raw_path} ({len(content)} chars)")

    # Build the OCR/transcribe file as a consensus between LLaVA OCR and DOM text
    # Priority: LLaVA ocr_texts if non-empty, else fall back to all DOM files merged
    ocr_content = "\n\n".join(s.strip() for s in (ocr_texts or []) if s and s.strip())
    if not ocr_content:
        # Merge all saved DOM files as the text source
        dom_parts = []
        for df in (dom_files or []):
            try:
                dom_parts.append(df.read_text(encoding="utf-8").strip())
            except Exception:
                pass
        ocr_content = "\n\n".join(dom_parts)

    ocr_path = raw_dir / f"{slug}_ocr.txt"
    ocr_path.write_text(ocr_content or content, encoding="utf-8")
    ocr_rel = to_relpath(ocr_path, cfg.root)
    log(f"OCR/transcribe salvo: {ocr_path.name} ({len(ocr_content)} chars)")

    image_rels = [to_relpath(p, cfg.root) for p in (images or [])]
    dom_rels = [to_relpath(p, cfg.root) for p in (dom_files or [])]

    batch_file = create_batch_manifest(
        batch_id, persona, args.url, title, slug, raw_rel, cfg,
        transcribe_status="done", transcribe_raw_rel=ocr_rel,
        images=image_rels + dom_rels,
    )
    log(f"Batch criado: {batch_file}")

    emit({
        "status": "done",
        "batch_id": batch_id,
        "source_type": "website",
        "total_items": 1,
        "needs_transcription": False,
        "persona": persona,
        "batch_file": to_relpath(batch_file, cfg.root),
        "title": title,
        "pages_visited": len(visited_urls),
        "content_chars": len(content),
    })


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

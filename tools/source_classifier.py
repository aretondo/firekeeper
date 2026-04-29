#!/usr/bin/env python3
"""Source Classifier - detecta o tipo de cada fonte de informacao.

Suporta: PDF, MP3/WAV/M4A, video, TXT/MD, imagem, ZIP/tar,
         YouTube, SoundCloud, playlists, sites e anotacoes de texto.

CLI:
  python tools/source_classifier.py --files a.pdf b.mp3 --urls https://... --text "nota"

Output:
  Success: {"status":"done","sources":[{"type":"...","source":"...","pipeline_hint":[...]},...]}
  Error:   {"error":"...","step":"source_classifier"}

Uso como modulo:
  from tools.source_classifier import classify_sources
"""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path
from typing import Any

STEP_NAME = "source_classifier"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Detecta o tipo de cada fonte (arquivo, URL, texto) para o meta_planner.",
    "applicable_when": ["sempre que o usuario fornece fontes heterogeneas para ingestao"],
    "inputs": {
        "files": "lista de caminhos de arquivos locais",
        "urls": "lista de URLs",
        "text": "texto livre (pode conter URLs embutidas e anotacoes contextuais)",
    },
    "outputs": {"sources": "lista de {type, source, pipeline_hint, ...}"},
    "cli_template": "source_classifier.py --files <f1> <f2> --urls <u1> --text <t>",
    "produces_task": "",
    "sandbox": False,
}

_YT          = re.compile(r"(youtube\.com/(?:watch|playlist|shorts)|youtu\.be/)", re.I)
_YT_PL       = re.compile(r"youtube\.com/playlist", re.I)
_SC          = re.compile(r"soundcloud\.com/", re.I)
_SC_PL       = re.compile(r"soundcloud\.com/[^/]+/sets/", re.I)
_GENERIC_URL = re.compile(r"^https?://", re.I)

_EXT_MAP: dict[str, str] = {
    ".pdf": "pdf", ".epub": "pdf",
    ".mp3": "audio_file", ".wav": "audio_file", ".m4a": "audio_file",
    ".ogg": "audio_file", ".flac": "audio_file", ".aac": "audio_file",
    ".mp4": "video_file", ".mkv": "video_file", ".webm": "video_file",
    ".txt": "text_file", ".md": "text_file", ".rst": "text_file",
    ".docx": "text_file", ".doc": "text_file",
    ".jpg": "image", ".jpeg": "image", ".png": "image",
    ".webp": "image", ".gif": "image", ".bmp": "image",
    ".zip": "archive", ".tar": "archive", ".gz": "archive", ".7z": "archive",
    ".csv": "spreadsheet", ".xlsx": "spreadsheet", ".xls": "spreadsheet",
}

_PIPELINE_HINT: dict[str, list[str]] = {
    "pdf":                  ["uploader", "formatter", "interpreter", "ingestor"],
    "audio_file":           ["uploader", "transcriber", "formatter", "interpreter", "ingestor"],
    "video_file":           ["uploader", "transcriber", "formatter", "interpreter", "ingestor"],
    "text_file":            ["uploader", "formatter", "interpreter", "ingestor"],
    "image":                ["vision_extractor", "formatter", "ingestor"],
    "archive":              ["extract_zip", "__reclassify__"],
    "youtube":              ["downloader", "transcriber", "formatter", "interpreter", "ingestor"],
    "soundcloud":           ["downloader", "transcriber", "formatter", "interpreter", "ingestor"],
    "youtube_playlist":     ["playlist_extractor", "downloader", "transcriber", "formatter", "interpreter", "ingestor"],
    "soundcloud_playlist":  ["playlist_extractor", "downloader", "transcriber", "formatter", "interpreter", "ingestor"],
    "webpage":              ["downloader", "formatter", "interpreter", "ingestor"],
    "spreadsheet":          ["uploader", "formatter", "interpreter", "ingestor"],
    "context_note":         [],
}


def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False)); raise SystemExit(exit_code)

def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def _classify_url(url: str) -> dict[str, Any]:
    url = url.strip()
    if _YT_PL.search(url):       t = "youtube_playlist"
    elif _YT.search(url):        t = "youtube"
    elif _SC_PL.search(url):     t = "soundcloud_playlist"
    elif _SC.search(url):        t = "soundcloud"
    elif _GENERIC_URL.match(url): t = "webpage"
    else:                        t = "unknown_url"
    return {"type": t, "source": url,
            "pipeline_hint": _PIPELINE_HINT.get(t, ["downloader", "formatter", "ingestor"])}


def _classify_file(file_path: str) -> dict[str, Any]:
    p = Path(file_path)
    t = _EXT_MAP.get(p.suffix.lower(), "binary")
    return {
        "type": t, "source": str(p), "filename": p.name,
        "pipeline_hint": _PIPELINE_HINT.get(t, ["formatter", "ingestor"]),
        "needs_sandbox_tool": t in {"image", "archive"},
    }


def classify_sources(
    files: list[str] | None = None,
    urls: list[str] | None = None,
    text: str = "",
) -> list[dict[str, Any]]:
    """Classifica todas as fontes; extrai URLs embutidas no texto."""
    sources: list[dict[str, Any]] = []
    for f in (files or []):
        s = _classify_file(f); sources.append(s)
        log(f"arquivo: {Path(f).name} -> {s['type']}")
    for u in (urls or []):
        s = _classify_url(u); sources.append(s)
        log(f"url: {u[:70]} -> {s['type']}")
    if text:
        embedded = re.findall(r"https?://\S+", text)
        remaining = re.sub(r"https?://\S+", "", text).strip()
        for u in embedded:
            s = _classify_url(u); sources.append(s)
            log(f"url no texto: {u[:70]} -> {s['type']}")
        if remaining:
            sources.append({"type": "context_note", "source": remaining, "pipeline_hint": []})
            log(f"context_note: {remaining[:60]}")
    return sources


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Classifica fontes de informacao")
    p.add_argument("--files", nargs="*", default=[])
    p.add_argument("--urls",  nargs="*", default=[])
    p.add_argument("--text",  default="")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if not args.files and not args.urls and not args.text:
        emit_error("Nenhuma fonte fornecida.")
    try:
        sources = classify_sources(files=args.files, urls=args.urls, text=args.text)
        emit({"status": "done", "sources": sources, "count": len(sources)})
    except Exception as exc:
        emit_error(str(exc))


if __name__ == "__main__":
    main()

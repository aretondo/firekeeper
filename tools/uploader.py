#!/usr/bin/env python3
"""Upload local files into Firekeeper batch manifests.

CLI:
- --file <path>
- --persona <name>
- --type auto|audio|text|pdf|image
- --pages-per-section <n>
- --chars-per-section <n>

Output contract:
- Success: JSON in stdout
- Error: {"error": "...", "step": "uploader"}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from batch_manager import DEFAULT_ITEM_TASKS


STEP_NAME = "uploader"

TOOL_META = {
    "name": "uploader",
    "description": (
        "Registra arquivos locais no sistema (PDF, mp3, wav, texto, imagem) criando um batch manifest. "
        "Use SEMPRE que o usuário enviar arquivos locais (sem URL). "
        "É o primeiro step para qualquer fluxo com arquivos locais: uploader → transcriber (áudio) ou uploader → formatter (texto/pdf)."
    ),
    "applicable_when": [
        "local_files=True",
        "source_type=pdf_file",
        "source_type=text_file",
        "source_type=image_file",
        "source_type=audio_file",
        "source_type=mp3",
    ],
    "inputs": {"file": "caminho do arquivo local", "persona": "nome da persona", "type": "tipo: auto|audio|text|pdf|image"},
    "outputs": {"batch_id": "ID do batch criado", "total_items": "número de items no batch"},
    "cli_template": "uploader.py --file {file} --persona {persona} --type auto",
    "produces_task": "download",
    "sandbox": False,
}

TEXT_TYPES = {"text", "text_file"}
PDF_TYPES = {"pdf", "pdf_file"}
IMAGE_TYPES = {"image", "image_file"}
AUDIO_TYPES = {"audio", "audio_file"}
FILE_TYPE_MAP = {
    "audio": "audio_file",
    "text": "text_file",
    "pdf": "pdf_file",
    "image": "image_file",
}


@dataclass
class AppConfig:
    root: Path
    data_dir: Path
    personas_dir: Path
    vision_model: str
    pdf_pages_per_section: int
    text_chars_per_section: int


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log_stderr(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


def load_config() -> AppConfig:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env")
    return AppConfig(
        root=root,
        data_dir=root / os.getenv("DATA_DIR", "data"),
        personas_dir=root / os.getenv("PERSONAS_DIR", "personas"),
        vision_model=os.getenv("OLLAMA_VISION_MODEL", "llava:7b"),
        pdf_pages_per_section=int(os.getenv("PDF_PAGES_PER_SECTION", "10")),
        text_chars_per_section=int(os.getenv("TEXT_CHARS_PER_SECTION", "12000")),
    )


def validate_persona(cfg: AppConfig, persona: str) -> str:
    normalized = persona.strip().lower()
    if not normalized:
        emit_error("Persona nao pode ser vazia")
    persona_file = cfg.personas_dir / f"{normalized}.md"
    if not persona_file.exists():
        emit_error(f"Persona '{normalized}' nao existe")
    return normalized


def resolve_input_path(file_value: str, root: Path) -> Path:
    file_path = Path(file_value)
    if not file_path.is_absolute():
        file_path = root / file_path
    file_path = file_path.resolve()
    if not file_path.exists():
        emit_error(f"Arquivo nao encontrado: {file_value}")
    return file_path


def slugify(value: str, max_length: int = 80) -> str:
    base = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    base = re.sub(r"[^a-zA-Z0-9]+", "_", base).strip("_").lower()
    return (base or "arquivo")[:max_length]


def to_relpath(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


def detect_file_type(file_path: Path) -> str:
    header = file_path.read_bytes()[:16]
    suffix = file_path.suffix.lower()

    if suffix == ".pdf" or header.startswith(b"%PDF-"):
        return "pdf_file"
    if suffix in {".txt", ".md"}:
        return "text_file"
    if suffix in {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".mp4", ".webm"}:
        return "audio_file"
    if suffix in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return "image_file"

    if header.startswith(b"ID3") or header.startswith(b"OggS"):
        return "audio_file"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] in {b"WAVE", b"WEBP"}:
        return "audio_file" if header[8:12] == b"WAVE" else "image_file"
    if header.startswith(b"\x89PNG\r\n\x1a\n") or header[:3] == b"\xff\xd8\xff" or header[:6] in {b"GIF87a", b"GIF89a"}:
        return "image_file"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return "audio_file"

    try:
        file_path.read_text(encoding="utf-8")
        return "text_file"
    except Exception:
        return "unsupported"


def save_batch_file(batch_file: Path, batch_data: dict[str, Any]) -> None:
    frontmatter_yaml = yaml.dump(
        batch_data,
        default_flow_style=False,
        allow_unicode=True,
        sort_keys=False,
    )
    batch_file.write_text(f"---\n{frontmatter_yaml}---\n", encoding="utf-8")


def generate_unique_batch_id(cfg: AppConfig, persona: str) -> str:
    base = datetime.now().strftime("%Y%m%d_%H%M%S")
    candidate = base
    counter = 1
    batches_dir = cfg.data_dir / "batches" / persona

    while (batches_dir / f"batch_{candidate}.md").exists():
        candidate = f"{base}_{counter:02d}"
        counter += 1

    return candidate


def copy_source_file(file_path: Path, raw_dir: Path, slug: str) -> Path:
    destination = raw_dir / f"{slug}{file_path.suffix.lower()}"
    if destination.resolve() != file_path.resolve():
        shutil.copy2(file_path, destination)
    return destination


def read_text_with_fallback(file_path: Path) -> str:
    for encoding in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return file_path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    emit_error(f"Nao foi possivel ler o arquivo de texto: {file_path.name}")


def split_long_paragraph(paragraph: str, max_chars: int) -> list[str]:
    words = paragraph.split()
    if not words:
        return []

    chunks: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= max_chars:
            current = candidate
            continue
        chunks.append(current)
        current = word
    if current:
        chunks.append(current)
    return chunks


def split_text_sections(text: str, max_chars: int) -> list[str]:
    paragraphs = [part.strip() for part in text.replace("\r\n", "\n").split("\n\n") if part.strip()]
    if not paragraphs:
        return [""]

    sections: list[str] = []
    current = ""

    for paragraph in paragraphs:
        pieces = [paragraph]
        if len(paragraph) > max_chars:
            pieces = split_long_paragraph(paragraph, max_chars)

        for piece in pieces:
            candidate = piece if not current else f"{current}\n\n{piece}"
            if current and len(candidate) > max_chars:
                sections.append(current)
                current = piece
            else:
                current = candidate

    if current:
        sections.append(current)

    return sections or [text.strip()]


def build_item(
    index: int,
    title: str,
    slug: str,
    source_url: str,
    source_type: str,
    downloaded_file: str | None,
    transcribe_status: str,
    tool_outputs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    tasks = dict(DEFAULT_ITEM_TASKS)
    tasks["download"] = "done"
    tasks["transcribe"] = transcribe_status

    item = {
        "index": index,
        "title": title,
        "url": source_url,
        "slug": slug,
        "status": "done",
        "downloaded_file": downloaded_file,
        "error": None,
        "source_type": source_type,
        "tasks": tasks,
    }
    if tool_outputs:
        item["tool_outputs"] = tool_outputs
    return item


def route_audio(file_path: Path, batch_id: str, persona: str, cfg: AppConfig) -> dict[str, Any]:
    raw_dir = cfg.data_dir / "raw" / persona / batch_id
    raw_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify(file_path.stem)
    copied_path = copy_source_file(file_path, raw_dir, slug)
    relative_copied = to_relpath(copied_path, cfg.root)

    item = build_item(
        index=0,
        title=file_path.stem,
        slug=slug,
        source_url=str(file_path),
        source_type="audio_file",
        downloaded_file=relative_copied,
        transcribe_status="pending",
        tool_outputs={"upload": {"source_file": str(file_path), "copied_file": relative_copied}},
    )
    return {
        "items": [item],
        "needs_transcription": True,
        "source_type": "audio_file",
        "copied_file": relative_copied,
    }


def route_text(file_path: Path, batch_id: str, persona: str, cfg: AppConfig, chars_per_section: int) -> dict[str, Any]:
    raw_dir = cfg.data_dir / "raw" / persona / batch_id
    raw_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify(file_path.stem)
    copied_path = copy_source_file(file_path, raw_dir, slug)
    text = read_text_with_fallback(file_path)
    sections = split_text_sections(text, chars_per_section)
    items: list[dict[str, Any]] = []

    for idx, section in enumerate(sections):
        item_slug = slug if len(sections) == 1 else f"{slug}_parte_{idx + 1:03d}"
        title = file_path.stem if len(sections) == 1 else f"{file_path.stem} — Parte {idx + 1}"
        raw_path = raw_dir / f"{item_slug}_raw.txt"
        raw_path.write_text(section.strip() + "\n", encoding="utf-8")
        raw_rel = to_relpath(raw_path, cfg.root)

        items.append(
            build_item(
                index=idx,
                title=title,
                slug=item_slug,
                source_url=str(file_path),
                source_type="text_file",
                downloaded_file=to_relpath(copied_path, cfg.root),
                transcribe_status="skipped",
                tool_outputs={
                    "upload": {"source_file": str(file_path), "copied_file": to_relpath(copied_path, cfg.root)},
                    "transcribe": {"raw_file": raw_rel},
                },
            )
        )

    return {
        "items": items,
        "needs_transcription": False,
        "source_type": "text_file",
    }


def route_pdf(file_path: Path, batch_id: str, persona: str, cfg: AppConfig, pages_per_section: int) -> dict[str, Any]:
    try:
        import fitz
    except Exception as exc:
        emit_error(f"Dependencia ausente para PDF: {exc}")

    raw_dir = cfg.data_dir / "raw" / persona / batch_id
    raw_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify(file_path.stem)
    copied_path = copy_source_file(file_path, raw_dir, slug)

    try:
        document = fitz.open(file_path)
    except Exception as exc:
        emit_error(f"Falha ao abrir PDF: {exc}")

    try:
        metadata = document.metadata or {}
        base_title = str(metadata.get("title") or file_path.stem).strip() or file_path.stem
        total_pages = len(document)
        items: list[dict[str, Any]] = []

        for start in range(0, total_pages, pages_per_section):
            end = min(start + pages_per_section, total_pages)
            chunks: list[str] = []
            for page_index in range(start, end):
                page_text = document.load_page(page_index).get_text("text").strip()
                if not page_text:
                    continue
                chunks.append(f"--- Pagina {page_index + 1} ---\n\n{page_text}")

            section_text = "\n\n".join(chunks).strip()
            if not section_text:
                section_text = f"PDF sem texto extraivel entre as paginas {start + 1} e {end}."

            is_single = total_pages <= pages_per_section
            item_slug = slug if is_single else f"{slug}_pag_{start + 1:03d}_{end:03d}"
            title = base_title if is_single else f"{base_title} — Pags. {start + 1}-{end}"
            raw_path = raw_dir / f"{item_slug}_raw.txt"
            raw_path.write_text(section_text + "\n", encoding="utf-8")
            raw_rel = to_relpath(raw_path, cfg.root)

            items.append(
                build_item(
                    index=len(items),
                    title=title,
                    slug=item_slug,
                    source_url=str(file_path),
                    source_type="pdf_file",
                    downloaded_file=to_relpath(copied_path, cfg.root),
                    transcribe_status="skipped",
                    tool_outputs={
                        "upload": {"source_file": str(file_path), "copied_file": to_relpath(copied_path, cfg.root)},
                        "transcribe": {"raw_file": raw_rel},
                    },
                )
            )

        return {
            "items": items,
            "needs_transcription": False,
            "source_type": "pdf_file",
        }
    finally:
        document.close()


def describe_image(file_path: Path, vision_model: str) -> str:
    try:
        import ollama as ollama_sdk
    except Exception as exc:
        emit_error(f"Dependencia ausente para Ollama: {exc}")

    prompt = (
        "Descreva esta imagem em detalhes. Se houver texto visivel, transcreva-o integralmente "
        "na lingua original. Inclua todo contexto visual relevante."
    )
    try:
        response = ollama_sdk.chat(
            model=vision_model,
            messages=[
                {
                    "role": "user",
                    "content": prompt,
                    "images": [str(file_path)],
                }
            ],
            options={"temperature": 0},
        )
    except Exception as exc:
        emit_error(f"Falha ao processar imagem com {vision_model}: {exc}")

    text = str(response.get("message", {}).get("content", "")).strip()
    if not text:
        emit_error("O modelo de visao nao retornou descricao para a imagem")
    return text


def route_image(file_path: Path, batch_id: str, persona: str, cfg: AppConfig) -> dict[str, Any]:
    raw_dir = cfg.data_dir / "raw" / persona / batch_id
    raw_dir.mkdir(parents=True, exist_ok=True)

    slug = slugify(file_path.stem)
    copied_path = copy_source_file(file_path, raw_dir, slug)
    description = describe_image(file_path, cfg.vision_model)
    raw_path = raw_dir / f"{slug}_raw.txt"
    raw_path.write_text(description + "\n", encoding="utf-8")
    raw_rel = to_relpath(raw_path, cfg.root)
    copied_rel = to_relpath(copied_path, cfg.root)

    item = build_item(
        index=0,
        title=file_path.stem,
        slug=slug,
        source_url=str(file_path),
        source_type="image_file",
        downloaded_file=copied_rel,
        transcribe_status="skipped",
        tool_outputs={
            "upload": {"source_file": str(file_path), "copied_file": copied_rel},
            "transcribe": {"raw_file": raw_rel},
        },
    )
    return {
        "items": [item],
        "needs_transcription": False,
        "source_type": "image_file",
    }


def create_batch_manifest(batch_id: str, persona: str, source_url: str, items: list[dict[str, Any]], cfg: AppConfig) -> Path:
    batch_dir = cfg.data_dir / "batches" / persona
    batch_dir.mkdir(parents=True, exist_ok=True)
    batch_file = batch_dir / f"batch_{batch_id}.md"
    batch_data = {
        "batch_id": batch_id,
        "persona": persona,
        "source_url": source_url,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_items": len(items),
        "status": "processing",
        "items": items,
    }
    save_batch_file(batch_file, batch_data)
    return batch_file


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Uploader de arquivos locais para o Firekeeper.")
    parser.add_argument("--file", required=True, help="Caminho do arquivo a ser enviado")
    parser.add_argument("--persona", required=True, help="Nome da persona")
    parser.add_argument("--type", default="auto", choices=["auto", "audio", "text", "pdf", "image"], help="Tipo do arquivo")
    parser.add_argument("--pages-per-section", type=int, default=None, help="Paginas por secao para PDFs")
    parser.add_argument("--chars-per-section", type=int, default=None, help="Chars por secao para textos")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()
    persona = validate_persona(cfg, args.persona)
    file_path = resolve_input_path(args.file, cfg.root)
    file_type = detect_file_type(file_path) if args.type == "auto" else FILE_TYPE_MAP[args.type]

    if file_type == "unsupported":
        emit_error(f"Tipo de arquivo nao suportado: {file_path.suffix.lower() or file_path.name}")

    batch_id = generate_unique_batch_id(cfg, persona)
    if file_type == "audio_file":
        routed = route_audio(file_path, batch_id, persona, cfg)
    elif file_type == "text_file":
        routed = route_text(file_path, batch_id, persona, cfg, args.chars_per_section or cfg.text_chars_per_section)
    elif file_type == "pdf_file":
        routed = route_pdf(file_path, batch_id, persona, cfg, args.pages_per_section or cfg.pdf_pages_per_section)
    elif file_type == "image_file":
        routed = route_image(file_path, batch_id, persona, cfg)
    else:
        emit_error(f"Roteamento nao implementado para o tipo: {file_type}")

    batch_file = create_batch_manifest(batch_id, persona, str(file_path), routed["items"], cfg)
    log_stderr(f"batch criado: {batch_file}")

    emit(
        {
            "status": "done",
            "batch_id": batch_id,
            "source_type": routed["source_type"],
            "total_items": len(routed["items"]),
            "needs_transcription": bool(routed["needs_transcription"]),
            "persona": persona,
            "batch_file": to_relpath(batch_file, cfg.root),
        }
    )


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

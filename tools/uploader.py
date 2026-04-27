#!/usr/bin/env python3
"""
Uploader Tool — Fase 13
Permite upload local de arquivos (áudio, texto, PDF, imagem) para o pipeline Firekeeper.
Cria batch manifest, roteia para transcrição ou ingestão direta, e prepara para formatter/ingestor.
"""
import argparse
import os
import sys
import shutil
from pathlib import Path
import mimetypes
import uuid
import json
from datetime import datetime

# --- Utilidades ---
def detect_file_type(file_path: Path) -> str:
    """Detecta tipo do arquivo por extensão/magic bytes."""
    ext = file_path.suffix.lower()
    if ext in {'.mp3', '.wav', '.m4a', '.aac', '.ogg'}:
        return 'audio'
    if ext in {'.txt'}:
        return 'text'
    if ext in {'.pdf'}:
        return 'pdf'
    if ext in {'.jpg', '.jpeg', '.png', '.webp', '.gif'}:
        return 'image'
    # fallback por mimetype
    mime, _ = mimetypes.guess_type(str(file_path))
    if mime and mime.startswith('audio/'):
        return 'audio'
    if mime and mime.startswith('image/'):
        return 'image'
    return 'unknown'


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)

def emit_error(msg, step="uploader"):
    print(json.dumps({"error": msg, "step": step}, ensure_ascii=False))
    sys.exit(1)

# --- CLI ---
def parse_args():
    parser = argparse.ArgumentParser(description="Uploader de arquivos locais para o Firekeeper.")
    parser.add_argument("--file", required=True, help="Caminho do arquivo a ser enviado.")
    parser.add_argument("--persona", required=True, help="Nome da persona.")
    parser.add_argument("--type", default="auto", help="Tipo do arquivo (auto, audio, text, pdf, image)")
    return parser.parse_args()

# --- Main ---
def main():
    args = parse_args()
    file_path = Path(args.file)
    persona = args.persona
    file_type = args.type
    if file_type == "auto":
        file_type = detect_file_type(file_path)
    if not file_path.exists():
        emit_error(f"Arquivo não encontrado: {file_path}")
    if file_type == "unknown":
        emit_error(f"Tipo de arquivo não suportado: {file_path.suffix}")

    # --- Criação do batch ---
    batch_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = file_path.stem[:50]
    batch_dir = Path("data/batches") / persona
    batch_dir.mkdir(parents=True, exist_ok=True)
    batch_manifest = batch_dir / f"batch_{batch_id}.md"
    raw_dir = Path("data/raw") / persona / batch_id
    raw_dir.mkdir(parents=True, exist_ok=True)

    # --- Copia arquivo para raw ---
    dest_file = raw_dir / f"{slug}{file_path.suffix}"
    shutil.copy2(file_path, dest_file)

    # --- Cria item no batch manifest ---
    item = {
        "title": slug,
        "slug": slug,
        "source_type": file_type,
        "tool_outputs": {},
    }
    if file_type == "audio":
        item["file"] = str(dest_file)
        item["needs_transcription"] = True
    elif file_type in {"text", "pdf", "image"}:
        item["file"] = str(dest_file)
        item["needs_transcription"] = False
    else:
        emit_error(f"Tipo de arquivo não suportado para ingestão: {file_type}")

    batch = {
        "batch_id": batch_id,
        "persona": persona,
        "created": datetime.now().isoformat(),
        "items": [item],
    }
    with open(batch_manifest, "w", encoding="utf-8") as f:
        f.write(json.dumps(batch, ensure_ascii=False, indent=2))

    emit({
        "status": "ok",
        "batch_id": batch_id,
        "file_type": file_type,
        "batch_manifest": str(batch_manifest),
        "raw_file": str(dest_file),
        "needs_transcription": item["needs_transcription"],
    })

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        emit_error(str(exc))

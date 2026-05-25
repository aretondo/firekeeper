#!/usr/bin/env python3
"""Manage personas for the Firekeeper workspace.

CLI actions:
- --create <name>
- --list
- --delete <name> --confirm

Output contract:
- Success: JSON in stdout
- Error: {"error": "...", "step": "persona_manager"}
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import os


STEP_NAME = "persona_manager"
NAME_PATTERN = re.compile(r"^[a-z0-9_-]+$")


@dataclass
class AppConfig:
    data_dir: Path
    personas_dir: Path
    chromadb_path: Path


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=True))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def load_config(root: Path) -> AppConfig:
    load_dotenv(root / ".env", override=True)

    data_dir = root / os.getenv("DATA_DIR", "data")
    personas_dir = root / os.getenv("PERSONAS_DIR", "personas")
    chromadb_path_env = os.getenv("CHROMADB_PATH", "data/index")
    chromadb_path = root / chromadb_path_env

    return AppConfig(
        data_dir=data_dir,
        personas_dir=personas_dir,
        chromadb_path=chromadb_path,
    )


def validate_name(name: str) -> str:
    normalized = name.strip().lower()
    if not normalized:
        emit_error("Nome da persona nao pode ser vazio")
    if not NAME_PATTERN.match(normalized):
        emit_error("Nome invalido. Use apenas: a-z, 0-9, _ e -")
    return normalized


def get_chroma_client(chromadb_path: Path):
    try:
        import chromadb
    except Exception as exc:  # pragma: no cover
        emit_error(f"Dependencia ausente para ChromaDB: {exc}")

    chromadb_path.mkdir(parents=True, exist_ok=True)
    try:
        return chromadb.PersistentClient(path=str(chromadb_path))
    except Exception as exc:
        emit_error(f"Nao foi possivel inicializar ChromaDB: {exc}")


def persona_template(name: str, created: str, description: str = "") -> str:
    desc_block = description.strip() if description.strip() else (
        f"Voce e {name}, uma persona treinavel deste workspace. Voce responde apenas\n"
        "com base no conteudo ensinado e recuperado por RAG. Se nao houver base\n"
        "suficiente para responder, diga claramente que ainda nao foi ensinado."
    )
    return f"""---
name: {name}
collection: firekeeper_knowledge
created: {created}
tags_domain: []
---

## System Prompt

{desc_block}

## Memory

### Estrutura
- Cada entrada deve registrar: data/hora, tipo de treino, fonte, categorias, descrição, reflexão e referências.
- Novos treinamentos devem ser adicionados automaticamente pelo pipeline.

### Entradas
- (vazio)

## Instrucao de Ferramenta

Antes de responder, acione:
`tools/searcher.py --query "<pergunta>" --collection {name} --top-k 5`
Baseie sua resposta somente nos chunks retornados.
"""


def create_persona(root: Path, cfg: AppConfig, name: str, description: str = "") -> None:
    persona_file = cfg.personas_dir / f"{name}.md"
    raw_dir = cfg.data_dir / "raw" / name
    markdown_dir = cfg.data_dir / "markdown" / name
    batches_dir = cfg.data_dir / "batches" / name

    if persona_file.exists():
        emit_error(f"Persona '{name}' ja existe")

    # Validate ChromaDB first so we do not create partial filesystem state
    # when dependencies are missing or ChromaDB is unavailable.
    client = get_chroma_client(cfg.chromadb_path)

    cfg.personas_dir.mkdir(parents=True, exist_ok=True)
    raw_dir.mkdir(parents=True, exist_ok=True)
    markdown_dir.mkdir(parents=True, exist_ok=True)
    batches_dir.mkdir(parents=True, exist_ok=True)

    created = datetime.now().strftime("%Y-%m-%d")
    persona_file.write_text(persona_template(name=name, created=created, description=description), encoding="utf-8")

    try:
        client.get_or_create_collection(name="firekeeper_knowledge")
    except Exception as exc:
        # Roll back files/directories created for this persona to keep state consistent.
        persona_file.unlink(missing_ok=True)
        for p in (raw_dir, markdown_dir, batches_dir):
            if p.exists():
                shutil.rmtree(p)
        emit_error(f"Falha ao criar collection '{name}': {exc}")

    emit(
        {
            "status": "created",
            "persona": name,
            "collection": "firekeeper_knowledge",
            "paths": {
                "persona_file": str(persona_file.relative_to(root)),
                "raw_dir": str(raw_dir.relative_to(root)),
                "markdown_dir": str(markdown_dir.relative_to(root)),
                "batches_dir": str(batches_dir.relative_to(root)),
                "chromadb_path": str(cfg.chromadb_path.relative_to(root)),
            },
        }
    )


def list_personas(root: Path, cfg: AppConfig) -> None:
    cfg.personas_dir.mkdir(parents=True, exist_ok=True)
    client = get_chroma_client(cfg.chromadb_path)

    records: list[dict[str, Any]] = []
    for md_file in sorted(cfg.personas_dir.glob("*.md")):
        name = md_file.stem
        info: dict[str, Any] = {
            "name": name,
            "persona_file": str(md_file.relative_to(root)),
            "created_at": datetime.fromtimestamp(md_file.stat().st_ctime).strftime("%Y-%m-%d %H:%M:%S"),
            "collection": name,
            "collection_exists": False,
            "doc_count": 0,
        }

        try:
            col = client.get_collection(name="firekeeper_knowledge")
            info["collection_exists"] = True
            result = col.get(where={"persona": name}, include=[])
            info["doc_count"] = len(result.get("ids", []))
        except Exception:
            info["collection_exists"] = False
            info["doc_count"] = 0

        records.append(info)

    emit({"status": "ok", "count": len(records), "personas": records})


def delete_persona(root: Path, cfg: AppConfig, name: str, confirm: bool) -> None:
    if not confirm:
        emit_error("Delete requer confirmacao explicita: use --confirm")

    persona_file = cfg.personas_dir / f"{name}.md"
    raw_dir = cfg.data_dir / "raw" / name
    markdown_dir = cfg.data_dir / "markdown" / name
    batches_dir = cfg.data_dir / "batches" / name

    if not persona_file.exists():
        emit_error(f"Persona '{name}' nao encontrada")

    removed_paths: list[str] = []

    persona_file.unlink(missing_ok=True)
    removed_paths.append(str(persona_file.relative_to(root)))

    for p in (raw_dir, markdown_dir, batches_dir):
        if p.exists():
            shutil.rmtree(p)
            removed_paths.append(str(p.relative_to(root)))

    client = get_chroma_client(cfg.chromadb_path)
    collection_deleted = False
    try:
        col = client.get_collection(name="firekeeper_knowledge")
        result = col.get(where={"persona": name}, include=[])
        ids = result.get("ids", [])
        if ids:
            col.delete(ids=ids)
        collection_deleted = True
    except Exception:
        collection_deleted = False

    emit(
        {
            "status": "deleted",
            "persona": name,
            "collection": "firekeeper_knowledge",
            "collection_deleted": collection_deleted,
            "removed_paths": removed_paths,
        }
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Gerencia personas do workspace")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--create", metavar="NOME", help="Cria uma nova persona")
    action.add_argument("--list", action="store_true", help="Lista personas existentes")
    action.add_argument("--delete", metavar="NOME", help="Deleta uma persona")
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Confirmacao explicita para operacoes destrutivas (ex: --delete)",
    )
    parser.add_argument(
        "--description",
        metavar="TEXTO",
        default="",
        help="Descricao / system prompt da persona (usado em --create)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    root = Path(__file__).resolve().parent.parent
    cfg = load_config(root)

    if args.create:
        create_persona(root, cfg, validate_name(args.create), description=args.description)
    if args.list:
        list_personas(root, cfg)
    if args.delete:
        delete_persona(root, cfg, validate_name(args.delete), confirm=args.confirm)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover
        emit_error(f"Falha inesperada: {exc}")

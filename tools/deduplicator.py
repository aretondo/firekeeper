#!/usr/bin/env python3
"""Deduplicator — checks if a source (URL or file) is already in ChromaDB.

CLI:
  --url <link>          URL to check
  --file <path>         Local file path to check
  --collection <nome>   ChromaDB collection (persona)
  --persona <nome>      Alias for collection

Output:
  Success: {"status": "done", "duplicate": true|false, "reason": "...", "doc_id": "..."}
  Error:   {"error": "...", "step": "deduplicator"}
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any
from dotenv import load_dotenv

STEP_NAME = "deduplicator"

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
    }

def check_duplicate(url: str, file_path: str, collection_name: str, cfg: dict[str, Any]) -> dict[str, Any]:
    try:
        import chromadb
    except ImportError:
        emit_error("chromadb não instalado")

    client = chromadb.PersistentClient(path=str(cfg["chromadb_path"]))
    
    try:
        # Check if collection exists
        collection = client.get_collection(name=collection_name)
    except Exception:
        # Collection doesn't exist yet, so no duplicates possible
        return {"status": "done", "duplicate": False, "reason": "collection_not_found"}

    if url:
        log_stderr(f"verificando URL: {url}")
        results = collection.get(where={"source_url": url}, limit=1)
        if results and results.get("ids"):
            doc_id = results["metadatas"][0].get("doc_id", results["ids"][0].split("_chunk")[0])
            return {
                "status": "done",
                "duplicate": True,
                "reason": "url_exists",
                "doc_id": doc_id,
                "title": results["metadatas"][0].get("title", "")
            }

    if file_path:
        # For files, we could check file_path or content hash in the future.
        # Currently, ingestor uses a stable doc_id based on file path.
        log_stderr(f"verificando arquivo: {file_path}")
        # Note: file_path in metadata is absolute or relative to root.
        # We try to match the basename at least or the full string if provided.
        results = collection.get(where={"file_path": file_path}, limit=1)
        if results and results.get("ids"):
            doc_id = results["metadatas"][0].get("doc_id", results["ids"][0].split("_chunk")[0])
            return {
                "status": "done",
                "duplicate": True,
                "reason": "file_path_exists",
                "doc_id": doc_id,
                "title": results["metadatas"][0].get("title", "")
            }

    return {"status": "done", "duplicate": False, "reason": "not_found"}

def main() -> None:
    parser = argparse.ArgumentParser(description="Verifica duplicatas no ChromaDB")
    parser.add_argument("--url", default="")
    parser.add_argument("--file", default="")
    parser.add_argument("--collection", default="")
    parser.add_argument("--persona", default="")
    args = parser.parse_args()

    collection = args.collection or args.persona
    if not collection:
        emit_error("Forneça --collection ou --persona")
    if not args.url and not args.file:
        emit_error("Forneça --url ou --file")

    cfg = load_config()
    result = check_duplicate(args.url, args.file, collection, cfg)
    emit(result)

if __name__ == "__main__":
    main()

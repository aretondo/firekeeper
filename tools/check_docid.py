#!/usr/bin/env python3
"""Debug utility: verifica se um doc_id específico existe na coleção ChromaDB.

Script de uso único para diagnóstico — o DOC_ID e a COL (collection) estão
hardcoded. Útil para depurar problemas de ingestão ou indexação duplicada.

Uso:
    python tools/check_docid.py
"""
import json
from pathlib import Path
import sys

try:
    import chromadb
except Exception as exc:
    print(json.dumps({"error": f"chromadb import failed: {exc}"}, ensure_ascii=False))
    raise SystemExit(1)

DOC_ID = "doc_d1b60a2847a0c5f7f4fce56e"
COL = "proadi-susi"

root = Path(__file__).resolve().parent.parent
idx = root / "data" / "index"
client = chromadb.PersistentClient(path=str(idx))
col = client.get_collection(name="firekeeper_knowledge")
res = col.get(where={"persona": COL}, include=["metadatas"])['metadatas']
found = None
for meta in res:
    if isinstance(meta, dict) and meta.get('doc_id') == DOC_ID:
        found = meta
        break
if found:
    print(json.dumps({"found": True, "meta": found}, ensure_ascii=False))
else:
    print(json.dumps({"found": False, "search_doc_id": DOC_ID}, ensure_ascii=False))

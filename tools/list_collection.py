#!/usr/bin/env python3
"""List documents in a ChromaDB collection (doc_id, title, source_url).
Usage: python tools/list_collection.py --collection proadi-susi
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path

try:
    import chromadb
except Exception as exc:
    print(json.dumps({"error": f"chromadb import failed: {exc}"}, ensure_ascii=False))
    raise SystemExit(1)


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--collection", required=True)
    return p.parse_args()


def main():
    args = parse_args()
    root = Path(__file__).resolve().parent.parent
    idx = root / "data" / "index"
    try:
        client = chromadb.PersistentClient(path=str(idx))
    except Exception as exc:
        print(json.dumps({"error": f"Failed to open ChromaDB: {exc}"}, ensure_ascii=False))
        raise SystemExit(1)
    try:
        col = client.get_collection(name="firekeeper_knowledge")
    except Exception as exc:
        print(json.dumps({"error": f"Collection not found: {exc}"}, ensure_ascii=False))
        raise SystemExit(1)

    print(json.dumps({"collection": args.collection, "count": col.count()}, ensure_ascii=False))

    try:
        res = col.get(where={"persona": args.collection}, include=["metadatas"])  # metadatas is a list of dicts
        metas = res.get("metadatas", [])
        out = []
        for i, meta in enumerate(metas):
            out.append({
                "index": i,
                "doc_id": meta.get("doc_id") if isinstance(meta, dict) else None,
                "title": meta.get("title") if isinstance(meta, dict) else None,
                "source_url": meta.get("source_url") if isinstance(meta, dict) else None,
            })
        print(json.dumps({"docs": out}, ensure_ascii=False, indent=2))
    except Exception as exc:
        print(json.dumps({"error": f"Failed to read collection contents: {exc}"}, ensure_ascii=False))
        raise SystemExit(1)


if __name__ == '__main__':
    main()

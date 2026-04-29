# Firekeeper Sandbox Tool Guidelines

Every file in `tools/sandbox/` is a **single-function tool** that the meta-planner
can compose freely. Follow these rules strictly — the AST validator enforces most of them.

---

## 1. One file = one public function

Each `.py` file exposes exactly **one primary function** that implements the tool logic.
Helper functions are allowed but must be prefixed with `_`.

```python
# GOOD
def extract_zip(input_file: str, output_dir: str) -> dict: ...
def _validate_path(p: str) -> Path: ...

# BAD — two unrelated public functions in the same file
def extract_zip(...): ...
def compress_dir(...): ...  # put this in compress_dir.py instead
```

---

## 2. TOOL_META is mandatory

Every file must export a `TOOL_META` dict at module level, immediately after imports.

```python
TOOL_META = {
    "name": "extract_zip",          # snake_case, matches filename without .py
    "description": "...",           # one sentence describing what the tool does
    "applicable_when": [            # list of conditions (strings) for the planner
        "source_type == 'archive'",
        "file ends with .zip",
    ],
    "inputs": {                     # {param_name: description}
        "file": "path to the .zip file",
        "output_dir": "directory to extract into",
    },
    "outputs": {                    # {key_name: description}
        "extracted_dir": "path to the extraction directory",
        "file_count": "number of files extracted",
    },
    "cli_template": "extract_zip.py --file <file> --output-dir <output_dir>",
    "produces_task": "",            # e.g. "format", "embed", or "" if not a pipeline task
    "sandbox": True,                # always True for sandbox tools
}
```

---

## 3. CLI via argparse + JSON stdout

Use `argparse` for all inputs. Never read from stdin.

Output **must** be a single JSON object on stdout:
- Success: `{"status": "done", <result_keys>: <values>}`
- Error: `{"error": "<message>", "step": "<tool_name>"}`

Use the provided `emit()` / `emit_error()` helpers — never `print()` for output.
Logs and progress go to **stderr**:
```python
print("[extract_zip] extracting...", file=sys.stderr)
```

---

## 4. Environment via dotenv

Call `load_dotenv` at the top of your main function (not at module level):

```python
from dotenv import load_dotenv
from pathlib import Path

def extract_zip(file: str, output_dir: str) -> dict:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    ...
```

---

## 5. Allowed imports

**stdlib only** by default:
`pathlib`, `json`, `os`, `re`, `sys`, `shutil`, `zipfile`, `tarfile`,
`urllib.request`, `csv`, `io`, `base64`, `hashlib`, `datetime`, `time`

**External libs** allowed if already in `requirements.txt`:
`requests`, `dotenv`, `yaml`, `PIL`, `bs4`, `chromadb`, `ollama`

**Forbidden:** `subprocess`, `exec`, `eval`, `__import__`

---

## 6. Size and complexity limits

- Max **150 lines** per file
- Max **3 levels of nesting**
- No global mutable state
- No code outside `if __name__ == "__main__":`  (no side effects at import)

---

## 7. Error handling — required

Every tool must catch its own errors and return `emit_error(...)` — never crash silently.

```python
try:
    result = do_work(...)
except FileNotFoundError as exc:
    emit_error(f"Arquivo nao encontrado: {exc}")
except Exception as exc:
    emit_error(f"Erro inesperado: {exc}")
```

---

## 8. Minimal template

```python
#!/usr/bin/env python3
"""One-line description."""
from __future__ import annotations
import argparse, json, sys
from pathlib import Path
from typing import Any
from dotenv import load_dotenv

STEP_NAME = "my_tool"
TOOL_META = {
    "name": STEP_NAME, "description": "...",
    "applicable_when": [], "inputs": {}, "outputs": {},
    "cli_template": f"{STEP_NAME}.py", "produces_task": "", "sandbox": True,
}

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False)); raise SystemExit(exit_code)

def emit_error(msg: str, exit_code: int = 1) -> None:
    emit({"error": msg, "step": STEP_NAME}, exit_code)

def my_tool(arg: str) -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {"status": "done"}

def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--arg", required=True)
    return p.parse_args()

def main():
    args = parse_args()
    try:
        emit(my_tool(args.arg))
    except Exception as exc:
        emit_error(str(exc))

if __name__ == "__main__":
    main()
```
#!/usr/bin/env python3
"""Sandbox Manager — cria, lista e gerencia ferramentas Python criadas pelo LLM/persona.

As sandbox tools ficam em tools/sandbox/<name>.py e precisam exportar TOOL_META.
Antes de serem executadas pelo executor.py, precisam ser aprovadas pelo usuário.

CLI:
  python tools/sandbox_manager.py --action list
  python tools/sandbox_manager.py --action create --name <name> --description "<desc>" --code "<python_code>"
  python tools/sandbox_manager.py --action approve --name <name>
  python tools/sandbox_manager.py --action delete --name <name>
  python tools/sandbox_manager.py --action show --name <name>

Output contract:
  Success: {"status": "done", ...}
  Error:   {"error": "...", "step": "sandbox_manager"}

Uso como módulo:
  from tools.sandbox_manager import create_tool, list_tools, approve_tool
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any

STEP_NAME = "sandbox_manager"

TOOLS_DIR = Path(__file__).resolve().parent
SANDBOX_DIR = TOOLS_DIR / "sandbox"
APPROVALS_FILE = SANDBOX_DIR / ".approvals.json"

# Template para novas sandbox tools
_TOOL_TEMPLATE = '''\
#!/usr/bin/env python3
"""{description}

Sandbox tool criada automaticamente pelo Firekeeper.

CLI:
{cli_docs}

Output contract:
  Success: {{"status": "done", ...}}
  Error:   {{"error": "...", "step": "{name}"}}
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

STEP_NAME = "{name}"

TOOL_META = {{
    "name": "{name}",
    "description": "{description}",
    "applicable_when": {applicable_when},
    "inputs": {inputs},
    "outputs": {outputs},
    "cli_template": "{cli_template}",
    "produces_task": "{produces_task}",
    "sandbox": True,
}}


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({{"error": message, "step": STEP_NAME}}, exit_code=exit_code)


# ---------------------------------------------------------------------------
# Implementação
# ---------------------------------------------------------------------------

{code}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="{description}")
{arg_defs}
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    # TODO: implementar chamada à função principal
    emit({{"status": "done", "message": "Tool '{name}' executada (stub)"}})


if __name__ == "__main__":
    main()
'''


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def _load_approvals() -> set[str]:
    if not APPROVALS_FILE.exists():
        return set()
    try:
        data = json.loads(APPROVALS_FILE.read_text(encoding="utf-8"))
        return set(data.get("approved", []))
    except Exception:
        return set()


def _save_approvals(approved: set[str]) -> None:
    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    APPROVALS_FILE.write_text(
        json.dumps({"approved": sorted(approved)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _validate_tool_name(name: str) -> None:
    import re
    if not re.match(r"^[a-z][a-z0-9_]{1,48}$", name):
        raise ValueError(
            f"Nome de tool inválido: '{name}'. Use apenas letras minúsculas, números e '_' (2-49 chars, começa com letra)."
        )
    forbidden = {"batch_manager", "tool_registry", "planner", "executor", "sandbox_manager"}
    if name in forbidden:
        raise ValueError(f"Nome reservado: '{name}'")


# ---------------------------------------------------------------------------
# Core operations
# ---------------------------------------------------------------------------

def create_tool(
    name: str,
    description: str,
    code: str,
    applicable_when: list[str] | None = None,
    inputs: dict[str, str] | None = None,
    outputs: dict[str, str] | None = None,
    produces_task: str = "",
    cli_template: str = "",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Cria uma nova sandbox tool."""
    _validate_tool_name(name)

    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    tool_file = SANDBOX_DIR / f"{name}.py"

    if tool_file.exists() and not overwrite:
        return {"error": f"Tool '{name}' já existe. Use --overwrite para substituir.", "step": STEP_NAME}

    applicable_when = applicable_when or []
    inputs = inputs or {}
    outputs = outputs or {"result": "output da ferramenta"}
    cli_template = cli_template or f"{name}.py"

    # Gera definições de argumentos para o template
    arg_defs_lines = []
    for inp_name in inputs:
        arg_defs_lines.append(f'    parser.add_argument("--{inp_name.replace("_", "-")}", required=True)')
    arg_defs = "\n".join(arg_defs_lines) if arg_defs_lines else '    pass  # adicione argumentos aqui'

    cli_docs = f"  python tools/sandbox/{name}.py"
    for inp_name in inputs:
        cli_docs += f" --{inp_name.replace('_', '-')} <valor>"

    content = _TOOL_TEMPLATE.format(
        name=name,
        description=description,
        cli_docs=cli_docs,
        applicable_when=json.dumps(applicable_when, ensure_ascii=False),
        inputs=json.dumps(inputs, ensure_ascii=False),
        outputs=json.dumps(outputs, ensure_ascii=False),
        cli_template=cli_template,
        produces_task=produces_task,
        code=textwrap.indent(code.strip(), ""),
        arg_defs=arg_defs,
    )

    tool_file.write_text(content, encoding="utf-8")

    return {
        "status": "done",
        "name": name,
        "file": str(tool_file),
        "approved": False,
        "message": f"Tool '{name}' criada em {tool_file}. Aprovação necessária antes de executar.",
    }


def approve_tool(name: str) -> dict[str, Any]:
    """Aprova uma sandbox tool para execução."""
    tool_file = SANDBOX_DIR / f"{name}.py"
    if not tool_file.exists():
        return {"error": f"Tool '{name}' não encontrada em sandbox/", "step": STEP_NAME}

    approved = _load_approvals()
    approved.add(name)
    _save_approvals(approved)

    return {"status": "done", "name": name, "approved": True}


def revoke_tool(name: str) -> dict[str, Any]:
    """Remove aprovação de uma sandbox tool."""
    approved = _load_approvals()
    approved.discard(name)
    _save_approvals(approved)
    return {"status": "done", "name": name, "approved": False}


def delete_tool(name: str) -> dict[str, Any]:
    """Remove uma sandbox tool e sua aprovação."""
    tool_file = SANDBOX_DIR / f"{name}.py"
    if not tool_file.exists():
        return {"error": f"Tool '{name}' não encontrada", "step": STEP_NAME}

    tool_file.unlink()
    revoke_tool(name)

    # Remove tool_meta.json se existir
    meta_file = SANDBOX_DIR / f"{name}_meta.json"
    if meta_file.exists():
        meta_file.unlink()

    return {"status": "done", "name": name, "deleted": True}


def list_tools() -> list[dict[str, Any]]:
    """Lista todas as sandbox tools com status de aprovação."""
    if not SANDBOX_DIR.exists():
        return []

    approved = _load_approvals()
    tools = []
    for py_file in sorted(SANDBOX_DIR.glob("*.py")):
        if py_file.name.startswith("_"):
            continue
        tools.append({
            "name": py_file.stem,
            "file": str(py_file),
            "approved": py_file.stem in approved,
            "size_bytes": py_file.stat().st_size,
        })
    return tools


def show_tool(name: str) -> dict[str, Any]:
    """Retorna o código-fonte de uma sandbox tool."""
    tool_file = SANDBOX_DIR / f"{name}.py"
    if not tool_file.exists():
        return {"error": f"Tool '{name}' não encontrada", "step": STEP_NAME}

    approved = _load_approvals()
    return {
        "name": name,
        "file": str(tool_file),
        "approved": name in approved,
        "code": tool_file.read_text(encoding="utf-8"),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Gerencia sandbox tools do Firekeeper")
    parser.add_argument("--action", required=True,
                        choices=["list", "create", "approve", "revoke", "delete", "show"],
                        help="Ação a executar")
    parser.add_argument("--name", help="Nome da tool")
    parser.add_argument("--description", default="", help="Descrição da tool")
    parser.add_argument("--code", default="", help="Código Python da tool")
    parser.add_argument("--applicable-when", default="", help="Condições (separadas por vírgula)")
    parser.add_argument("--inputs", default="{}", help="JSON de inputs {nome: descrição}")
    parser.add_argument("--outputs", default="{}", help="JSON de outputs {nome: descrição}")
    parser.add_argument("--produces-task", default="", help="Task que a tool produz")
    parser.add_argument("--cli-template", default="", help="Template CLI")
    parser.add_argument("--overwrite", action="store_true", help="Substitui tool existente")
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if args.action == "list":
        tools = list_tools()
        emit({"status": "done", "tools": tools, "count": len(tools)})

    elif args.action == "create":
        if not args.name:
            emit_error("--name obrigatório para create")
        try:
            inputs = json.loads(args.inputs)
            outputs = json.loads(args.outputs)
        except Exception as exc:
            emit_error(f"JSON inválido: {exc}")
        applicable_when = [s.strip() for s in args.applicable_when.split(",") if s.strip()]
        result = create_tool(
            name=args.name,
            description=args.description,
            code=args.code,
            applicable_when=applicable_when,
            inputs=inputs,
            outputs=outputs,
            produces_task=args.produces_task,
            cli_template=args.cli_template,
            overwrite=args.overwrite,
        )
        emit(result)

    elif args.action == "approve":
        if not args.name:
            emit_error("--name obrigatório para approve")
        emit(approve_tool(args.name))

    elif args.action == "revoke":
        if not args.name:
            emit_error("--name obrigatório para revoke")
        emit(revoke_tool(args.name))

    elif args.action == "delete":
        if not args.name:
            emit_error("--name obrigatório para delete")
        emit(delete_tool(args.name))

    elif args.action == "show":
        if not args.name:
            emit_error("--name obrigatório para show")
        emit(show_tool(args.name))


if __name__ == "__main__":
    main()

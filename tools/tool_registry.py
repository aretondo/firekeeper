#!/usr/bin/env python3
"""Tool Registry — descobre e cataloga todas as ferramentas disponíveis.

Escaneia tools/ (ferramentas core) e tools/sandbox/ (ferramentas criadas pelo LLM).
Cada ferramenta deve exportar um dict TOOL_META no nível do módulo.

Ferramentas do sandbox que ainda não foram aprovadas pelo usuário são marcadas
com approved=False e não são executáveis pelo planner sem aprovação explícita.

CLI:
  python tools/tool_registry.py [--json]

Output:
  {"tools": [{name, description, applicable_when, inputs, outputs, cli_template, produces_task, sandbox, approved}, ...]}

Uso como módulo:
  from tools.tool_registry import get_catalog, load_config
  catalog = get_catalog()
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

STEP_NAME = "tool_registry"

TOOLS_DIR = Path(__file__).resolve().parent
SANDBOX_DIR = TOOLS_DIR / "sandbox"
APPROVALS_FILE = SANDBOX_DIR / ".approvals.json"

# Ferramentas core que fazem parte da pipeline de ingestion
PIPELINE_TOOLS = {
    "downloader", "uploader", "transcriber", "formatter",
    "interpreter", "ingestor",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_tool_meta_ast(py_file: Path) -> dict[str, Any] | None:
    """Extrai TOOL_META do arquivo fonte via AST sem executar o módulo.

    Funciona mesmo quando o módulo tem dependências não instaladas.
    Suporta apenas literais (str, int, bool, list, dict) — suficiente para TOOL_META.
    Retorna None se não encontrado OU se o arquivo não puder ser parseado.
    Retorna o sentinel _NO_TOOL_META se o arquivo foi parseado mas não tem TOOL_META
    (para evitar exec_module desnecessário).
    """
    try:
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        found = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "TOOL_META":
                        found = True
                        try:
                            return ast.literal_eval(node.value)
                        except Exception:
                            # Expressão dinâmica — deixa exec_module tentar
                            return None
        if found is False:
            # Arquivo parseado com sucesso mas sem TOOL_META → sentinela
            return _NO_TOOL_META
    except Exception:
        pass
    return None


_NO_TOOL_META: dict = {}  # sentinela: arquivo sem TOOL_META (não deve tentar exec_module)


def _load_meta_from_file(py_file: Path, is_sandbox: bool) -> dict[str, Any] | None:
    """Extrai TOOL_META de um arquivo de tool, tentando três estratégias em ordem."""
    # Tentativa 1: json ao lado (sandbox tools simples)
    json_meta = py_file.with_name("tool_meta.json")
    if not json_meta.exists():
        json_meta = py_file.parent / (py_file.stem + "_meta.json")

    if json_meta.exists():
        try:
            meta = json.loads(json_meta.read_text(encoding="utf-8"))
            meta.setdefault("sandbox", is_sandbox)
            meta.setdefault("file", str(py_file))
            return meta
        except Exception:
            pass

    # Tentativa 2: AST — lê TOOL_META do fonte sem executar o módulo (sem side effects)
    ast_result = _extract_tool_meta_ast(py_file)
    if ast_result is _NO_TOOL_META:
        # Arquivo parseado mas sem TOOL_META — não vale exec_module
        return None
    if ast_result and isinstance(ast_result, dict):
        meta = dict(ast_result)
        meta.setdefault("sandbox", is_sandbox)
        meta.setdefault("file", str(py_file))
        return meta

    # Tentativa 3: importar e executar o módulo (para TOOL_META com expressões dinâmicas)
    try:
        spec = importlib.util.spec_from_file_location(py_file.stem, py_file)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[arg-type]
        meta = getattr(mod, "TOOL_META", None)
        if not isinstance(meta, dict):
            return None
        meta = dict(meta)
        meta.setdefault("sandbox", is_sandbox)
        meta.setdefault("file", str(py_file))
        return meta
    except (SystemExit, KeyboardInterrupt):
        return None
    except Exception:
        return None


def _load_approvals() -> set[str]:
    """Retorna o conjunto de nomes de sandbox tools aprovadas."""
    if not APPROVALS_FILE.exists():
        return set()
    try:
        data = json.loads(APPROVALS_FILE.read_text(encoding="utf-8"))
        return set(data.get("approved", []))
    except Exception:
        return set()


def approve_sandbox_tool(name: str) -> None:
    """Marca uma sandbox tool como aprovada."""
    SANDBOX_DIR.mkdir(parents=True, exist_ok=True)
    approved = _load_approvals()
    approved.add(name)
    APPROVALS_FILE.write_text(
        json.dumps({"approved": sorted(approved)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

def get_catalog(include_non_pipeline: bool = False) -> list[dict[str, Any]]:
    """Retorna lista de TOOL_META de todas as ferramentas descobertas.

    Args:
        include_non_pipeline: se True, inclui ferramentas não-pipeline (qa, searcher, etc.)
    """
    catalog: list[dict[str, Any]] = []
    approved = _load_approvals()

    # Core tools
    for py_file in sorted(TOOLS_DIR.glob("*.py")):
        if py_file.name.startswith("_") or py_file.stem == "tool_registry":
            continue
        meta = _load_meta_from_file(py_file, is_sandbox=False)
        if meta is None:
            continue
        # Filtra tools não-pipeline a menos que solicitado
        if not include_non_pipeline and meta.get("name") not in PIPELINE_TOOLS:
            if not meta.get("applicable_when"):  # só inclui se tiver applicable_when
                continue
        meta["approved"] = True  # core tools sempre aprovadas
        catalog.append(meta)

    # Sandbox tools
    if SANDBOX_DIR.exists():
        for py_file in sorted(SANDBOX_DIR.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            meta = _load_meta_from_file(py_file, is_sandbox=True)
            if meta is None:
                continue
            meta["approved"] = meta.get("name", py_file.stem) in approved
            catalog.append(meta)

    return catalog


def get_tool_by_name(name: str) -> dict[str, Any] | None:
    """Retorna o TOOL_META de uma ferramenta pelo nome."""
    for tool in get_catalog(include_non_pipeline=True):
        if tool.get("name") == name:
            return tool
    return None


def catalog_as_prompt_block(catalog: list[dict[str, Any]]) -> str:
    """Serializa o catálogo como bloco de texto para uso em prompts LLM."""
    lines = []
    for t in catalog:
        approved_tag = "" if t.get("approved", True) else " [NÃO APROVADA — requer aprovação do usuário]"
        sandbox_tag = " [SANDBOX]" if t.get("sandbox") else ""
        lines.append(f"- {t['name']}{sandbox_tag}{approved_tag}")
        lines.append(f"  Descrição: {t.get('description', '')}")
        applicable = t.get("applicable_when", [])
        if applicable:
            lines.append(f"  Aplicável quando: {', '.join(applicable)}")
        lines.append(f"  CLI: {t.get('cli_template', '')}")
        lines.append(f"  Produz task: {t.get('produces_task', '')}")
        outputs = t.get("outputs", {})
        if outputs:
            out_keys = ", ".join(f"{k} ({v})" for k, v in outputs.items())
            lines.append(f"  Outputs: {out_keys}")
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Lista ferramentas disponíveis no Firekeeper")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--all", action="store_true", dest="all_tools", help="Inclui ferramentas não-pipeline")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    catalog = get_catalog(include_non_pipeline=args.all_tools)
    if args.json:
        print(json.dumps({"tools": catalog}, ensure_ascii=False, indent=2))
    else:
        print(catalog_as_prompt_block(catalog))


if __name__ == "__main__":
    main()

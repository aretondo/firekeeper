"""Write all Phase 1 tool files for the Firekeeper Universal Agentic Pipeline."""
import pathlib, ast, sys

ROOT = pathlib.Path(r'c:\repository\firekeeper')
TOOLS = ROOT / 'tools'
SANDBOX = TOOLS / 'sandbox'
PLANS = ROOT / 'data' / 'plans'
PLANS.mkdir(parents=True, exist_ok=True)

FILES = {}

# ============================================================
# source_classifier.py
# ============================================================
FILES['source_classifier.py'] = r'''#!/usr/bin/env python3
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
    "pdf":                  ["formatter", "interpreter", "ingestor"],
    "audio_file":           ["transcriber", "formatter", "interpreter", "ingestor"],
    "video_file":           ["transcriber", "formatter", "interpreter", "ingestor"],
    "text_file":            ["formatter", "interpreter", "ingestor"],
    "image":                ["vision_extractor", "formatter", "ingestor"],
    "archive":              ["extract_zip", "__reclassify__"],
    "youtube":              ["downloader", "transcriber", "formatter", "interpreter", "ingestor"],
    "soundcloud":           ["downloader", "transcriber", "formatter", "interpreter", "ingestor"],
    "youtube_playlist":     ["playlist_extractor", "downloader", "transcriber", "formatter", "interpreter", "ingestor"],
    "soundcloud_playlist":  ["playlist_extractor", "downloader", "transcriber", "formatter", "interpreter", "ingestor"],
    "webpage":              ["downloader", "formatter", "interpreter", "ingestor"],
    "spreadsheet":          ["formatter", "interpreter", "ingestor"],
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
'''

# ============================================================
# plan_store.py
# ============================================================
FILES['plan_store.py'] = r'''#!/usr/bin/env python3
"""Plan Store -- CRUD de planos de execucao persistidos em YAML.

Planos ficam em data/plans/<persona>/<plan_id>.yaml
Estados: planning | running | standby | resuming | done | error

CLI:
  python tools/plan_store.py --action save   --plan-id <id> --persona <p> --goal "..." --steps-json "[...]"
  python tools/plan_store.py --action load   --plan-id <id> --persona <p>
  python tools/plan_store.py --action list   --persona <p>
  python tools/plan_store.py --action update --plan-id <id> --persona <p> --state standby --pending-reason "..."
  python tools/plan_store.py --action delete --plan-id <id> --persona <p>
  python tools/plan_store.py --action history --plan-id <id> --persona <p>

Output:
  Success: {"status":"done", ...}
  Error:   {"error":"...", "step":"plan_store"}

Uso como modulo:
  from tools.plan_store import save_plan, load_plan, list_plans, update_plan_state
"""
from __future__ import annotations
import argparse, json, os, sys
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

STEP_NAME = "plan_store"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Salva, carrega, lista e atualiza planos de execucao persistidos em YAML.",
    "applicable_when": ["quando o meta_planner precisa persistir ou recuperar um plano"],
    "inputs": {
        "action": "save|load|list|update|delete|history",
        "plan_id": "identificador unico do plano",
        "persona": "persona associada ao plano",
        "goal": "objetivo do plano em linguagem natural",
        "steps_json": "lista JSON de steps",
        "state": "planning|running|standby|resuming|done|error",
        "pending_reason": "motivo pelo qual o plano esta em standby",
    },
    "outputs": {"plan": "dicionario com todos os campos do plano", "plans": "lista de planos"},
    "cli_template": "plan_store.py --action <action> --plan-id <id> --persona <p>",
    "produces_task": "",
    "sandbox": False,
}

VALID_STATES = {"planning", "running", "standby", "resuming", "done", "error"}


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def _plans_dir(persona: str) -> Path:
    root = _root()
    load_dotenv(root / ".env", override=True)
    data_dir = root / os.getenv("DATA_DIR", "data")
    d = data_dir / "plans" / persona
    d.mkdir(parents=True, exist_ok=True)
    return d


def _plan_file(plan_id: str, persona: str) -> Path:
    return _plans_dir(persona) / f"{plan_id}.yaml"


def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False)); raise SystemExit(exit_code)

def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)

def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

def _dump(data: Any) -> str:
    return yaml.dump(data, Dumper=yaml.SafeDumper, allow_unicode=True,
                     default_flow_style=False, sort_keys=False)


# ---------------------------------------------------------------------------
# API publica
# ---------------------------------------------------------------------------

def save_plan(
    plan_id: str,
    persona: str,
    goal: str,
    steps: list[dict[str, Any]],
    state: str = "planning",
    reasoning: str = "",
    pending_reason: str = "",
    sources_received: list[Any] | None = None,
) -> dict[str, Any]:
    """Cria ou sobrescreve um plano."""
    plan = {
        "plan_id": plan_id,
        "persona": persona,
        "goal": goal,
        "state": state,
        "created": _now(),
        "updated": _now(),
        "reasoning": reasoning,
        "pending_reason": pending_reason,
        "sources_received": sources_received or [],
        "steps": steps,
        "execution_history": [],
    }
    _plan_file(plan_id, persona).write_text(_dump(plan), encoding="utf-8")
    log(f"plano salvo: {plan_id} ({persona}) state={state}")
    return plan


def load_plan(plan_id: str, persona: str) -> dict[str, Any]:
    """Carrega um plano pelo ID."""
    f = _plan_file(plan_id, persona)
    if not f.exists():
        raise FileNotFoundError(f"Plano nao encontrado: {plan_id} ({persona})")
    return yaml.safe_load(f.read_text(encoding="utf-8")) or {}


def list_plans(persona: str, state: str | None = None) -> list[dict[str, Any]]:
    """Lista planos de uma persona, opcionalmente filtrados por estado."""
    plans = []
    d = _plans_dir(persona)
    for f in sorted(d.glob("*.yaml")):
        try:
            plan = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            if state and plan.get("state") != state:
                continue
            # Retorna resumo (sem steps completos)
            plans.append({
                "plan_id": plan.get("plan_id", f.stem),
                "goal": plan.get("goal", ""),
                "state": plan.get("state", "unknown"),
                "created": plan.get("created", ""),
                "updated": plan.get("updated", ""),
                "pending_reason": plan.get("pending_reason", ""),
                "step_count": len(plan.get("steps", [])),
            })
        except Exception:
            continue
    return plans


def update_plan_state(
    plan_id: str,
    persona: str,
    state: str,
    pending_reason: str = "",
    step_index: int | None = None,
    step_status: str = "",
    execution_entry: dict[str, Any] | None = None,
    sources_received: list[Any] | None = None,
) -> dict[str, Any]:
    """Atualiza estado (e opcionalmente um step) do plano."""
    if state not in VALID_STATES:
        raise ValueError(f"Estado invalido: {state}")
    plan = load_plan(plan_id, persona)
    plan["state"] = state
    plan["updated"] = _now()
    if pending_reason:
        plan["pending_reason"] = pending_reason
    if sources_received is not None:
        plan["sources_received"] = sources_received
    if step_index is not None and step_status:
        steps = plan.get("steps", [])
        if 0 <= step_index < len(steps):
            steps[step_index]["status"] = step_status
            plan["steps"] = steps
    if execution_entry:
        hist = plan.get("execution_history", [])
        hist.append({**execution_entry, "ts": _now()})
        plan["execution_history"] = hist
    _plan_file(plan_id, persona).write_text(_dump(plan), encoding="utf-8")
    log(f"plano atualizado: {plan_id} state={state}")
    return plan


def delete_plan(plan_id: str, persona: str) -> None:
    f = _plan_file(plan_id, persona)
    if f.exists():
        f.unlink()
        log(f"plano deletado: {plan_id}")


def get_plan_history(plan_id: str, persona: str) -> list[dict[str, Any]]:
    return load_plan(plan_id, persona).get("execution_history", [])


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="CRUD de planos de execucao")
    p.add_argument("--action", required=True,
                   choices=["save", "load", "list", "update", "delete", "history"])
    p.add_argument("--plan-id", default="")
    p.add_argument("--persona", required=True)
    p.add_argument("--goal", default="")
    p.add_argument("--steps-json", default="[]")
    p.add_argument("--state", default="planning")
    p.add_argument("--pending-reason", default="")
    p.add_argument("--reasoning", default="")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    try:
        if args.action == "save":
            steps = json.loads(args.steps_json)
            plan = save_plan(args.plan_id, args.persona, args.goal, steps,
                             state=args.state, reasoning=args.reasoning,
                             pending_reason=args.pending_reason)
            emit({"status": "done", "plan": plan})
        elif args.action == "load":
            emit({"status": "done", "plan": load_plan(args.plan_id, args.persona)})
        elif args.action == "list":
            emit({"status": "done", "plans": list_plans(args.persona)})
        elif args.action == "update":
            plan = update_plan_state(args.plan_id, args.persona, args.state,
                                     pending_reason=args.pending_reason)
            emit({"status": "done", "plan": plan})
        elif args.action == "delete":
            delete_plan(args.plan_id, args.persona)
            emit({"status": "done", "deleted": args.plan_id})
        elif args.action == "history":
            emit({"status": "done", "history": get_plan_history(args.plan_id, args.persona)})
    except FileNotFoundError as exc:
        emit_error(str(exc))
    except Exception as exc:
        emit_error(str(exc))


if __name__ == "__main__":
    main()
'''

# ============================================================
# coder.py
# ============================================================
FILES['coder.py'] = r'''#!/usr/bin/env python3
"""Coder -- gera ferramentas Python para o sandbox via LLM.

Fluxo Plan-then-Code:
  1. Spec: LLM planeja a funcao (assinatura, algoritmo, edge cases)
  2. Code: LLM gera o codigo seguindo GUIDELINES.md + template do sandbox
  3. Validate: ast.parse() + verificacoes de TOOL_META e emit()
  4. Save: sandbox_manager.create_tool() com approval=False

CLI:
  python tools/coder.py --name extract_zip --description "descompacta zip" \
      --inputs "file:caminho do zip,output_dir:diretorio de saida" \
      --outputs "extracted_dir:diretorio de extracao,file_count:numero de arquivos" \
      --logic "use zipfile stdlib, validate paths, return file list"

Output:
  Success: {"status":"done","name":"...","file":"...","approved":false}
  Error:   {"error":"...","step":"coder"}

Uso como modulo:
  from tools.coder import generate_tool
"""
from __future__ import annotations
import argparse, ast, json, os, re, sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "coder"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Gera ferramentas Python para o sandbox via LLM (Plan-then-Code).",
    "applicable_when": [
        "quando o planner precisa de uma tool que nao existe no catalogo",
        "quando o usuario pede criacao de uma nova ferramenta",
    ],
    "inputs": {
        "name": "nome snake_case da tool (sem .py)",
        "description": "descricao em uma frase do que a tool faz",
        "inputs": "pares 'param:descricao' separados por virgula",
        "outputs": "pares 'chave:descricao' separados por virgula",
        "logic": "descricao livre do algoritmo/logica a implementar",
    },
    "outputs": {
        "name": "nome da tool gerada",
        "file": "caminho do arquivo .py criado",
        "approved": "sempre False -- requer aprovacao do usuario",
        "spec": "especificacao gerada pelo LLM antes do codigo",
    },
    "cli_template": "coder.py --name <name> --description <desc> --inputs <i> --outputs <o> --logic <l>",
    "produces_task": "",
    "sandbox": False,
}

MAX_TOKENS_SPEC = 512
MAX_TOKENS_CODE = 1200
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
RESERVED = {"batch_manager", "tool_registry", "planner", "executor", "sandbox_manager",
            "meta_planner", "coder", "plan_store", "source_classifier", "intent_parser"}


def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False)); raise SystemExit(exit_code)

def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def _load_cfg() -> dict[str, Any]:
    root = _root()
    load_dotenv(root / ".env", override=True)
    return {
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": os.getenv("OLLAMA_PLANNER_MODEL") or os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        "timeout": int(os.getenv("PLANNER_TIMEOUT", "120")),
    }


def _call_llm(prompt: str, system: str, cfg: dict[str, Any], max_tokens: int) -> str:
    import urllib.request, socket
    payload = {
        "model": cfg["ollama_model"],
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": prompt}],
        "stream": False,
        "options": {"temperature": 0.2, "num_predict": max_tokens},
    }
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{cfg['ollama_base_url']}/api/chat", data=data,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    socket.setdefaulttimeout(cfg["timeout"])
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode())["message"]["content"]


def _extract_code_block(text: str) -> str:
    """Extrai bloco ```python ... ``` ou retorna o texto inteiro."""
    m = re.search(r"```python\s*(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    m = re.search(r"```\s*(.*?)```", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    return text.strip()


def _validate_code(code: str, name: str) -> list[str]:
    """Retorna lista de problemas encontrados (vazia = OK)."""
    problems = []
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return [f"SyntaxError: {exc}"]
    # Verifica presenca de TOOL_META
    assigns = [n for n in ast.walk(tree) if isinstance(n, ast.Assign)]
    has_meta = any(
        isinstance(t, ast.Name) and t.id == "TOOL_META"
        for a in assigns for t in a.targets
    )
    if not has_meta:
        problems.append("TOOL_META nao encontrado")
    # Verifica presenca de emit() ou emit_error()
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    call_names = {getattr(n.func, "id", "") for n in calls}
    if "emit" not in call_names and "emit_error" not in call_names:
        problems.append("emit() / emit_error() nao encontrado")
    # Verifica subprocess/eval/exec proibidos
    for forbidden in ("subprocess", "eval", "exec"):
        if forbidden in code:
            problems.append(f"uso proibido de '{forbidden}'")
    # Verifica tamanho
    lines = code.split("\n")
    if len(lines) > 160:
        problems.append(f"arquivo muito longo ({len(lines)} linhas, max 150)")
    return problems


_SPEC_SYSTEM = """\
Voce e um engenheiro de software especialista em Python.
Sua tarefa e planejar (APENAS planejar, nao codificar) uma funcao Python simples.
Retorne um JSON com: spec (dict com: function_signature, algorithm_steps (lista), edge_cases (lista), stdlib_imports (lista)).
Responda APENAS com o JSON, sem markdown extra.
"""

_CODE_SYSTEM = """\
Voce e um gerador de codigo Python seguindo diretrizes estritas.
Gere o codigo completo de um arquivo Python para uma ferramenta do Firekeeper sandbox.

Regras obrigatorias:
- 1 funcao publica principal
- TOOL_META dict obrigatorio imediatamente apos imports
- argparse + emit() + emit_error() para CLI
- load_dotenv(root / ".env", override=True) dentro da funcao principal
- logs em stderr (print(..., file=sys.stderr))
- Max 150 linhas
- Sem subprocess, eval, exec
- Apenas imports stdlib ou da requirements.txt (requests,dotenv,yaml,PIL,bs4,chromadb)
- Tratamento de erro com try/except em main()
- Codigo dentro de if __name__ == "__main__": main()

Retorne APENAS o bloco de codigo Python (sem explicacoes), dentro de ```python ... ```.
"""


def generate_tool(
    name: str,
    description: str,
    inputs: dict[str, str],
    outputs: dict[str, str],
    logic: str,
) -> dict[str, Any]:
    """Gera uma sandbox tool via LLM e salva em tools/sandbox/<name>.py."""
    root = _root()
    load_dotenv(root / ".env", override=True)

    if not NAME_RE.match(name):
        raise ValueError(f"Nome invalido: '{name}'. Use snake_case com 2-49 chars.")
    if name in RESERVED:
        raise ValueError(f"Nome reservado: '{name}'")

    cfg = _load_cfg()
    sandbox_dir = root / "tools" / "sandbox"
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    target_file = sandbox_dir / f"{name}.py"
    if target_file.exists():
        raise FileExistsError(f"Tool ja existe: {target_file}")

    # --- Fase 1: Spec ---
    log("gerando spec...")
    spec_prompt = (
        f"Tool: {name}\nDescricao: {description}\n"
        f"Inputs: {json.dumps(inputs)}\nOutputs: {json.dumps(outputs)}\n"
        f"Logica: {logic}"
    )
    try:
        spec_raw = _call_llm(spec_prompt, _SPEC_SYSTEM, cfg, MAX_TOKENS_SPEC)
        spec = json.loads(re.search(r"\{.*\}", spec_raw, re.DOTALL).group(0))
    except Exception as exc:
        log(f"spec LLM falhou ({exc}), usando spec minima")
        spec = {"function_signature": f"def {name}(...)", "algorithm_steps": [logic],
                "edge_cases": [], "stdlib_imports": []}

    # --- Fase 2: Code ---
    log("gerando codigo...")
    guidelines_file = sandbox_dir / "GUIDELINES.md"
    guidelines_hint = guidelines_file.read_text(encoding="utf-8")[:800] if guidelines_file.exists() else ""
    code_prompt = (
        f"Crie o arquivo tools/sandbox/{name}.py para a seguinte ferramenta:\n\n"
        f"Nome: {name}\nDescricao: {description}\n"
        f"Inputs: {json.dumps(inputs)}\nOutputs: {json.dumps(outputs)}\n"
        f"Spec: {json.dumps(spec)}\n\n"
        f"Diretrizes (extrato):\n{guidelines_hint}"
    )
    code_raw = _call_llm(code_prompt, _CODE_SYSTEM, cfg, MAX_TOKENS_CODE)
    code = _extract_code_block(code_raw)

    # --- Fase 3: Validate ---
    log("validando codigo...")
    problems = _validate_code(code, name)
    if problems:
        log(f"problemas encontrados: {problems}")
        raise ValueError(f"Codigo gerado invalido: {'; '.join(problems)}")

    # --- Save ---
    target_file.write_text(code, encoding="utf-8")
    log(f"tool salva: {target_file}")

    # Registrar no approvals (nao aprovada)
    approvals_file = sandbox_dir / ".approvals.json"
    approvals: dict[str, Any] = {}
    if approvals_file.exists():
        try:
            approvals = json.loads(approvals_file.read_text(encoding="utf-8"))
        except Exception:
            pass
    # Se nao estiver na lista, adiciona como nao aprovada
    if name not in approvals.get("approved", []):
        approved_list = approvals.get("approved", [])
        # Nao adiciona -- requer aprovacao explicita
        approvals["pending_approval"] = list(set(approvals.get("pending_approval", []) + [name]))
        approvals_file.write_text(json.dumps(approvals, indent=2), encoding="utf-8")

    return {
        "status": "done",
        "name": name,
        "file": str(target_file),
        "approved": False,
        "spec": spec,
        "validation": "ok",
        "lines": len(code.split("\n")),
    }


def _parse_kv_pairs(s: str) -> dict[str, str]:
    """Parseia 'chave:valor,chave2:valor2' em dict."""
    result = {}
    for pair in s.split(","):
        pair = pair.strip()
        if ":" in pair:
            k, v = pair.split(":", 1)
            result[k.strip()] = v.strip()
    return result


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Gera sandbox tools via LLM")
    p.add_argument("--name", required=True)
    p.add_argument("--description", required=True)
    p.add_argument("--inputs", default="", help="'param:desc,param2:desc2'")
    p.add_argument("--outputs", default="", help="'chave:desc,chave2:desc2'")
    p.add_argument("--logic", default="", help="Descricao livre da logica")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    try:
        result = generate_tool(
            name=args.name,
            description=args.description,
            inputs=_parse_kv_pairs(args.inputs),
            outputs=_parse_kv_pairs(args.outputs),
            logic=args.logic,
        )
        emit(result)
    except FileExistsError as exc:
        emit_error(str(exc))
    except ValueError as exc:
        emit_error(str(exc))
    except Exception as exc:
        emit_error(f"Erro inesperado: {exc}")


if __name__ == "__main__":
    main()
'''

# ============================================================
# meta_planner.py
# ============================================================
FILES['meta_planner.py'] = r'''#!/usr/bin/env python3
"""Meta Planner -- orquestrador universal Plan-and-Solve+ com loop ReAct.

Diferente do planner.py (focado em ingestao de batches), o meta_planner
planeja qualquer objetivo: busca, geracao de conteudo, ingestao de fontes
heterogeneas, criacao de tools, etc.

Fluxo:
  1. initial_plan(goal, context, catalog, cfg) -> plano inicial com steps
  2. Por step: executor.execute_step() -> result
  3. reflect(step_result, remaining, goal, cfg) -> continue|inject|ask|done
  4. Se standby: plan_store salva estado; resume() retoma quando usuario fornece input

CLI:
  python tools/meta_planner.py --goal "criar aula sobre X" --persona romano
  python tools/meta_planner.py --resume --plan-id <id> --persona romano
      --sources-json '[{"type":"pdf","source":"file.pdf"}]'

Output:
  Success: {"status":"done","plan":{...},"plan_id":"..."}
  Error:   {"error":"...","step":"meta_planner"}

Uso como modulo:
  from tools.meta_planner import initial_plan, reflect, resume_plan, load_config
"""
from __future__ import annotations
import argparse, json, os, re, sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from dotenv import load_dotenv

STEP_NAME = "meta_planner"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Planeja qualquer objetivo via Plan-and-Solve+ com loop ReAct (reflect apos cada step).",
    "applicable_when": [
        "quando o usuario envia qualquer mensagem que requer multiplos steps",
        "busca, ingestao, geracao de conteudo, criacao de ferramentas",
    ],
    "inputs": {
        "goal": "objetivo em linguagem natural",
        "persona": "persona ativa",
        "context": "informacoes adicionais de contexto (memoria, historico)",
        "catalog": "catalogo de tools disponíveis",
    },
    "outputs": {
        "plan_id": "ID unico do plano criado",
        "plan": "dicionario completo do plano",
        "state": "planning|running|standby|done",
        "clarifications_needed": "lista de perguntas ao usuario (se houver)",
    },
    "cli_template": "meta_planner.py --goal <goal> --persona <persona>",
    "produces_task": "",
    "sandbox": False,
}

MAX_TOKENS_PLAN = 2048
MAX_TOKENS_REFLECT = 512


def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr, flush=True)

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False)); raise SystemExit(exit_code)

def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_config() -> dict[str, Any]:
    root = _root()
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": (os.getenv("OLLAMA_PLANNER_MODEL")
                         or os.getenv("OLLAMA_MODEL", "llama3.1:8b")),
        "planner_timeout": int(os.getenv("PLANNER_TIMEOUT", "120")),
    }


def _call_llm(messages: list[dict], cfg: dict[str, Any], max_tokens: int) -> str:
    import urllib.request, socket
    payload = {
        "model": cfg.get("ollama_model") or os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0.3, "num_predict": max_tokens},
    }
    data = json.dumps(payload).encode()
    base = cfg.get("ollama_base_url") or os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    req = urllib.request.Request(
        f"{base}/api/chat", data=data,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    timeout = cfg.get("planner_timeout") or int(os.getenv("PLANNER_TIMEOUT", "120"))
    socket.setdefaulttimeout(timeout)
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode())["message"]["content"]


def _extract_json(text: str) -> dict[str, Any] | None:
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if m:
        try: return json.loads(m.group(1))
        except Exception: pass
    start = text.find("{")
    if start >= 0:
        depth = 0
        for i, ch in enumerate(text[start:], start):
            if ch == "{": depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try: return json.loads(text[start:i+1])
                    except Exception: break
    return None


def _gen_plan_id() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

_PLAN_SYSTEM = """\
Voce e um agente de planejamento avancado que usa a metodologia Plan-and-Solve+.

Seu trabalho:
1. Entender completamente o objetivo do usuario
2. Verificar quais informacoes estao disponiveis (memoria, fontes, context)
3. Identificar o que falta e se deve perguntar ao usuario
4. Montar um plano detalhado com steps ordenados e dependencias claras
5. Pensar como um humano: ser curioso, verificar pressupostos, evitar suposicoes

Retorne SOMENTE um JSON valido neste formato:
{
  "reasoning": "raciocinio detalhado passo a passo",
  "clarifications_needed": ["pergunta 1", "pergunta 2"],
  "state": "planning | standby | running",
  "steps": [
    {
      "step": 0,
      "title": "Titulo legivel para o usuario",
      "tool": "nome_da_tool",
      "description": "o que este step faz",
      "cli_args": {"chave": "valor"},
      "produces": "o que este step produz",
      "depends_on": [],
      "status": "pending"
    }
  ]
}

- Se precisar de informacao do usuario antes de comecar: state="standby", clarifications_needed nao vazio
- Se puder comecar imediatamente: state="running", clarifications_needed=[]
- Se a tool necessaria nao existir no catalogo: inclua um step com tool="coder" para gerar a tool primeiro
- Seja especifico nos cli_args usando os campos disponiveis no context
"""

_REFLECT_SYSTEM = """\
Voce e um agente ReAct (Reason-Act-Observe). Apos a execucao de um step,
decida o que fazer a seguir.

Retorne SOMENTE um JSON:
{
  "action": "continue | inject | ask | done",
  "reasoning": "por que esta acao",
  "new_steps": [],
  "question": ""
}

- continue: prosseguir para o proximo step normalmente
- inject: inserir novos steps antes dos restantes (new_steps preenchido)
- ask: pausar e perguntar algo ao usuario (question preenchido)
- done: objetivo atingido, nao ha mais steps necessarios
"""


# ---------------------------------------------------------------------------
# API publica
# ---------------------------------------------------------------------------

def initial_plan(
    goal: str,
    persona: str,
    context: dict[str, Any],
    catalog: list[dict[str, Any]],
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """Gera o plano inicial para um objetivo.

    Retorna o plano completo com plan_id, steps e estado inicial.
    Se clarifications_needed, estado sera 'standby'.
    """
    sys.path.insert(0, str(_root() / "tools"))
    from tool_registry import catalog_as_prompt_block

    catalog_block = catalog_as_prompt_block(catalog) if catalog else "(nenhuma tool disponivel)"
    context_block = json.dumps(context, ensure_ascii=False, indent=2)

    user_msg = (
        f"## Objetivo\n{goal}\n\n"
        f"## Persona ativa\n{persona}\n\n"
        f"## Contexto disponivel\n{context_block}\n\n"
        f"## Ferramentas disponiveis\n{catalog_block}\n\n"
        "Monte o plano de execucao. Raciocine antes de decidir."
    )

    log(f"planejando: '{goal[:80]}' (persona={persona})")
    try:
        raw = _call_llm([
            {"role": "system", "content": _PLAN_SYSTEM},
            {"role": "user", "content": user_msg},
        ], cfg, MAX_TOKENS_PLAN)
        parsed = _extract_json(raw)
        if not parsed:
            raise ValueError("LLM nao retornou JSON valido")
    except Exception as exc:
        log(f"LLM falhou ({exc}), usando plano minimo")
        parsed = {
            "reasoning": f"Fallback: {exc}",
            "clarifications_needed": [],
            "state": "running",
            "steps": [],
        }

    plan_id = _gen_plan_id()
    steps = parsed.get("steps", [])
    # Garante campo status em cada step
    for i, s in enumerate(steps):
        s.setdefault("step", i)
        s.setdefault("status", "pending")
        s.setdefault("depends_on", [])

    return {
        "plan_id": plan_id,
        "goal": goal,
        "persona": persona,
        "state": parsed.get("state", "running"),
        "reasoning": parsed.get("reasoning", ""),
        "clarifications_needed": parsed.get("clarifications_needed", []),
        "steps": steps,
        "created": datetime.now().isoformat(),
    }


def reflect(
    step_result: dict[str, Any],
    remaining_steps: list[dict[str, Any]],
    goal: str,
    cfg: dict[str, Any],
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Loop ReAct: decide o que fazer apos cada step.

    Retorna: {action: continue|inject|ask|done, new_steps, question, reasoning}
    """
    user_msg = (
        f"## Objetivo original\n{goal}\n\n"
        f"## Resultado do ultimo step\n{json.dumps(step_result, ensure_ascii=False, indent=2)}\n\n"
        f"## Steps restantes ({len(remaining_steps)})\n"
        f"{json.dumps(remaining_steps, ensure_ascii=False, indent=2)}\n\n"
        "Decida: continuar, injetar novos steps, perguntar ao usuario, ou finalizar."
    )
    try:
        raw = _call_llm([
            {"role": "system", "content": _REFLECT_SYSTEM},
            {"role": "user", "content": user_msg},
        ], cfg, MAX_TOKENS_REFLECT)
        parsed = _extract_json(raw)
        if not parsed:
            raise ValueError("JSON invalido")
    except Exception as exc:
        log(f"reflect LLM falhou ({exc}), continuando")
        parsed = {"action": "continue", "reasoning": str(exc), "new_steps": [], "question": ""}

    if progress_cb:
        progress_cb(f"[reflect] {parsed.get('action','?')}: {parsed.get('reasoning','')[:80]}")
    return parsed


def resume_plan(
    plan_id: str,
    persona: str,
    sources: list[dict[str, Any]],
    context_note: str,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """Retoma um plano em standby injetando steps de ingestao para as novas fontes."""
    sys.path.insert(0, str(_root() / "tools"))
    from plan_store import load_plan, update_plan_state

    plan = load_plan(plan_id, persona)
    if plan.get("state") not in {"standby", "planning"}:
        raise ValueError(f"Plano nao esta em standby: state={plan.get('state')}")

    # Injeta steps de ingestao para cada fonte
    ingest_steps: list[dict[str, Any]] = []
    step_offset = 0
    for src in sources:
        src_type = src.get("type", "")
        pipeline_hint = src.get("pipeline_hint", [])
        source_path = src.get("source", "")
        for tool_name in pipeline_hint:
            if tool_name.startswith("__"):
                continue  # placeholder de reclassificacao
            ingest_steps.append({
                "step": step_offset,
                "title": f"Ingerir {src_type}: {Path(source_path).name if source_path else '?'}",
                "tool": tool_name,
                "description": f"Processar fonte {src_type}",
                "cli_args": {"source": source_path, "persona": persona},
                "produces": "ingestao",
                "depends_on": [],
                "status": "pending",
                "source_ref": src,
            })
            step_offset += 1

    if context_note:
        ingest_steps.append({
            "step": step_offset,
            "title": "Registrar nota de contexto",
            "tool": "context_note",
            "description": "Adicionar nota do usuario ao contexto do plano",
            "cli_args": {"text": context_note},
            "produces": "context",
            "depends_on": [],
            "status": "pending",
        })

    # Remunera steps existentes
    existing_steps = plan.get("steps", [])
    remaining = [s for s in existing_steps if s.get("status") != "done"]
    for i, s in enumerate(remaining):
        s["step"] = step_offset + i

    new_steps = ingest_steps + remaining
    updated = update_plan_state(
        plan_id, persona, "resuming",
        sources_received=sources,
    )
    updated["steps"] = new_steps
    # Salva steps atualizados
    import yaml
    plan_file = _root() / "data" / "plans" / persona / f"{plan_id}.yaml"
    updated_data = yaml.safe_load(plan_file.read_text(encoding="utf-8")) or {}
    updated_data["steps"] = new_steps
    updated_data["state"] = "resuming"
    updated_data["sources_received"] = sources
    plan_file.write_text(
        yaml.dump(updated_data, Dumper=yaml.SafeDumper, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    log(f"plano retomado: {plan_id}, {len(ingest_steps)} steps de ingestao injetados")
    return updated_data


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Meta Planner universal")
    p.add_argument("--goal", default="")
    p.add_argument("--persona", required=True)
    p.add_argument("--context-json", default="{}")
    p.add_argument("--resume", action="store_true")
    p.add_argument("--plan-id", default="")
    p.add_argument("--sources-json", default="[]")
    p.add_argument("--context-note", default="")
    p.add_argument("--dry-run", action="store_true")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = load_config()

    try:
        if args.resume:
            if not args.plan_id:
                emit_error("--plan-id obrigatorio com --resume")
            sources = json.loads(args.sources_json)
            result = resume_plan(args.plan_id, args.persona, sources, args.context_note, cfg)
            emit({"status": "done", "plan": result, "plan_id": args.plan_id})
        else:
            if not args.goal:
                emit_error("--goal obrigatorio")
            sys.path.insert(0, str(_root() / "tools"))
            from tool_registry import get_catalog
            catalog = get_catalog()
            context = json.loads(args.context_json)
            plan = initial_plan(args.goal, args.persona, context, catalog, cfg)
            if not args.dry_run:
                from plan_store import save_plan
                save_plan(
                    plan["plan_id"], args.persona, args.goal,
                    plan["steps"], state=plan["state"],
                    reasoning=plan.get("reasoning", ""),
                    pending_reason="; ".join(plan.get("clarifications_needed", [])),
                )
            emit({"status": "done", "plan": plan, "plan_id": plan["plan_id"]})
    except Exception as exc:
        emit_error(str(exc))


if __name__ == "__main__":
    main()
'''

# Write all files
for filename, content in FILES.items():
    dest = TOOLS / filename
    dest.write_text(content, encoding='utf-8')
    # syntax check
    try:
        ast.parse(content)
        print(f'OK  {filename} ({len(content.splitlines())} lines)')
    except SyntaxError as e:
        print(f'ERR {filename}: {e}', file=sys.stderr)

print('All files written.')


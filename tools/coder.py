#!/usr/bin/env python3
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
MAX_RETRIES = 4  # tentativas de regeração após falha de validação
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
        "ollama_model": os.getenv("OLLAMA_CODER_MODEL") or os.getenv("OLLAMA_PLANNER_MODEL") or os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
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
    # Verifica chamadas proibidas por AST (evita falso positivo em comentário/docstring)
    forbidden_calls = {"eval", "exec", "system", "popen", "run"}
    for n in calls:
        fn = n.func
        call_name = ""
        if isinstance(fn, ast.Name):
            call_name = fn.id
        elif isinstance(fn, ast.Attribute):
            call_name = fn.attr
            if isinstance(fn.value, ast.Name) and fn.value.id == "subprocess":
                problems.append("uso proibido de 'subprocess'")
                continue
        if call_name in forbidden_calls:
            problems.append(f"uso proibido de '{call_name}'")
    # Verifica tamanho
    lines = code.split("\n")
    if len(lines) > 160:
        problems.append(f"arquivo muito longo ({len(lines)} linhas, max 150)")
    return problems


def _smoke_test_code(code: str) -> list[str]:
    """Tenta executar o arquivo com --help em subprocess para capturar erros de runtime (imports, syntax, etc)."""
    import tempfile, subprocess
    
    with tempfile.NamedTemporaryFile(suffix=".py", mode="w", encoding="utf-8", delete=False) as f:
        f.write(code)
        temp_path = f.name
        
    try:
        proc = subprocess.run(
            [sys.executable, temp_path, "--help"],
            capture_output=True,
            text=True,
            timeout=10
        )
        if proc.returncode != 0:
            return [f"Erro em Runtime/Import (Exit Code {proc.returncode}):\n{proc.stderr.strip()}"]
        return []
    except subprocess.TimeoutExpired:
        return ["Timeout durante compilação/teste."]
    except Exception as exc:
        return [f"Erro inesperado no teste de runtime: {exc}"]
    finally:
        try:
            os.remove(temp_path)
        except OSError:
            pass


_SPEC_SYSTEM = """\
Voce e um engenheiro de software especialista em Python.
Sua tarefa e planejar (APENAS planejar, nao codificar) uma funcao Python simples.
Retorne um JSON com: spec (dict com: function_signature, algorithm_steps (lista), edge_cases (lista), stdlib_imports (lista)).
Pense nos edge cases e evite loops infinitos ou bloqueios lógicos.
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
- Apenas imports stdlib ou da requirements.txt (requests,dotenv,yaml,PIL,bs4,chromadb) - CUIDADO PARA NÃO USAR LIBS INEXISTENTES COMO OLLAMA.
- OBRIGATÓRIO retornar sucesso chamando `emit(payload)`
- Tratamento de erro RIGOROSO com try/except em main() chamando `emit_error(str(exc))`
- Codigo dentro de if __name__ == "__main__": main()

Se voce falhar nas validacoes acima, o codigo será descartado.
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
    log(f"CODER_PHASE:spec")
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

    guidelines_file = sandbox_dir / "GUIDELINES.md"
    guidelines_hint = guidelines_file.read_text(encoding="utf-8")[:800] if guidelines_file.exists() else ""

    # --- Fase 2: Code (com retry loop) ---
    code = ""
    all_problems: list[str] = []
    for _attempt in range(1 + MAX_RETRIES):
        if _attempt == 0:
            log(f"CODER_PHASE:code")
            log("gerando codigo...")
            code_prompt = (
                f"Crie o arquivo tools/sandbox/{name}.py para a seguinte ferramenta:\n\n"
                f"Nome: {name}\nDescricao: {description}\n"
                f"Inputs: {json.dumps(inputs)}\nOutputs: {json.dumps(outputs)}\n"
                f"Spec: {json.dumps(spec)}\n\n"
                f"Diretrizes (extrato):\n{guidelines_hint}"
            )
        else:
            log(f"CODER_PHASE:retry:{_attempt}/{MAX_RETRIES}")
            log(f"retry {_attempt}/{MAX_RETRIES}: problemas detectados: {all_problems}")
            code_prompt = (
                f"O codigo anterior para '{name}' falhou. Traceback ou problemas encontrados:\n"
                + "\n".join(f"- {p}" for p in all_problems)
                + f"\n\nReflita passo-a-passo sobre por que ocorreu essa falha (ex: lib não instalada, loop infinito, quebra de sintaxe) "
                f"e depois apresente o codigo corrigido.\n"
                f"Spec Original: {json.dumps(spec)}\n\nDiretrizes (extrato):\n{guidelines_hint}\n\n"
                f"IMPORTANTE: Você deve consertar todos os erros e NÃO introduzir novos defeitos. Retorne APENAS a flag python final."
            )

        code_raw = _call_llm(code_prompt, _CODE_SYSTEM, cfg, MAX_TOKENS_CODE)
        code = _extract_code_block(code_raw)

        # --- Fase 3: Validate + Smoke test ---
        log(f"CODER_PHASE:validate")
        log("validando codigo...")
        problems = _validate_code(code, name)
        log(f"CODER_PHASE:test")
        smoke = _smoke_test_code(code)
        all_problems = problems + smoke

        if not all_problems:
            break
        log(f"problemas encontrados (tentativa {_attempt+1}): {all_problems}")

    if all_problems:
        log(f"codigo invalido apos {1+MAX_RETRIES} tentativas: {all_problems}")
        raise ValueError(f"Codigo gerado invalido: {'; '.join(all_problems)}")

    # --- Save ---
    log(f"CODER_PHASE:done")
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

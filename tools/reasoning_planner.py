#!/usr/bin/env python3
"""Reasoning Planner -- Planejador multi-round utilizando Chain of Thought, focado em modelos avançados.

O fluxo acontece em 5 etapas interativas para validar rigorosamente a criação de pipelines:
Round 1 - DECOMPOSE: Quebra o objetivo em sub-tarefas atômicas.
Round 2 - TOOL_MATCH: Escolhe as tools do catálogo (ou solicita nova custom_tool).
Round 3 - VALIDATE_ARGS: Preenche os parâmetros e valida constraints do cli_args de cada tool.
Round 4 - DEPENDENCY_CHECK: Define a ordem (depends_on) garantindo encadeamento.
Round 5 - SELF_CRITIQUE: Revisa a pipeline inteira buscando erros. Se houver erro, re-planeja ou arruma steps.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable

def _extract_json(text: str) -> dict[str, Any] | None:
    """Extrai dict JSON de uma string possivelmente envolta em markdown (ou não)."""
    text = text.strip()
    
    # Try finding markdown JSON block
    m = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
            
    # Fallback try finding the first '{' and last '}'
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except Exception:
            pass
            
    # Final try parsing directly
    try:
        return json.loads(text)
    except Exception:
        return None


def _call_llm_json(prompt: str, system: str, cfg: dict[str, Any], max_tokens: int = 1500) -> dict[str, Any]:
    """Chama a API do Ollama forçando a saída para JSON (temperature = 0.2 para raciocínio) com retries."""
    import urllib.request
    import socket
    
    payload = {
        "model": cfg.get("ollama_planner_model") or cfg.get("ollama_model", "gemma4:e2b"),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt}
        ],
        "stream": False,
        "format": "json",
        "options": {
            "temperature": 0.2, 
            "num_predict": max_tokens
        }
    }
    
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{cfg.get('ollama_base_url', 'http://localhost:11434')}/api/chat",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    
    socket.setdefaulttimeout(cfg.get("timeout", 120))
    
    # Retry on malformed JSON
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req) as resp:
                resp_data = resp.read().decode("utf-8")
                
            raw = json.loads(resp_data)["message"]["content"]
            parsed = _extract_json(raw)
            if parsed:
                return parsed
                
            # If not parsed, feedback into a retry
            payload["messages"].append({"role": "assistant", "content": raw})
            payload["messages"].append({"role": "user", "content": "O output anterior não foi um JSON válido. Por favor, retorne **APENAS** um JSON válido sem formatações adicionais ou explicações."})
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(
                f"{cfg.get('ollama_base_url', 'http://localhost:11434')}/api/chat",
                data=data,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
        except Exception as exc:
            print(f"[reasoning_planner] LLM network/decode error on attempt {attempt+1}: {exc}", file=sys.stderr)
            time.sleep(2)
            
    raise ValueError("LLM não retornou um JSON válido após 3 tentativas.")


# --- Prompts ---

_PROMPT_DECOMPOSE = """Você é um agente de planejamento. Seu trabalho é decompor um objetivo complexo em sub-tarefas atômicas.

Objetivo: {goal}
Persona: {persona}
Contexto: {context}

Regras:
- Cada sub-tarefa deve ser resolvível por UMA ÚNICA ferramenta
- Não pule etapas — se precisa baixar áudio, transcrever e indexar, são 3+ sub-tarefas separadas
- Se o objetivo requer uma capacidade que nenhuma ferramenta existente resolve, marque como "custom_tool_needed" e descreva o que a ferramenta deveria fazer
- Ordene as sub-tarefas na sequência lógica de execução

EXEMPLO CORRETO de decomposição para "guardar este áudio do SoundCloud":
1. Baixar áudio da URL (downloader)
2. Verificar se já foi indexado (deduplicator)
3. Transcrever áudio para texto (transcriber)
4. Classificar tipo de conteúdo (content_classifier)
5. Formatar texto em markdown estruturado (formatter)
6. Interpretar e enriquecer metadados (interpreter)
7. Sincronizar memória da persona (persona_memory_sync)
8. Indexar no ChromaDB (ingestor)
9. Validar qualidade da indexação (semantic_validator)

EXEMPLO INCORRETO:
1. Baixar e processar áudio (???) — step ambíguo, qual tool usar?
2. Indexar (???) — pula formatter, interpreter, sync

Retorne JSON:
{{
  "subtasks": [
    {{"id": 0, "description": "...", "requires": "download|transcribe|format|index|custom_tool_needed", "custom_tool_spec": "...(se custom)"}}
  ],
  "reasoning": "..."
}}
"""

_PROMPT_TOOL_MATCH = """Você é um agente que seleciona ferramentas para cada sub-tarefa.

Sub-tarefas:
{subtasks_json}

Catálogo de ferramentas disponíveis:
{catalog_block}

Pipelines canônicas e templates de sucesso como referência:
{pipeline_collection_block}

Regras:
- Para cada sub-tarefa, escolha UMA ferramenta do catálogo
- Se nenhuma ferramenta resolve, use "coder" e preencha coder_spec com: name, description, inputs, outputs, logic
- NUNCA invente nomes de ferramentas — use apenas as listadas no catálogo
- Se uma pipeline canônica cobre várias sub-tarefas, use-a como base

Retorne JSON:
{{
  "steps": [
    {{"subtask_id": 0, "tool": "downloader", "cli_args": {{"url": "...", "persona": "..."}}, "coder_spec": null}},
    {{"subtask_id": 1, "tool": "coder", "cli_args": {{}}, "coder_spec": {{"name": "...", "description": "...", "inputs": {{...}}, "outputs": {{...}}, "logic": "..."}}}}
  ],
  "reasoning": "..."
}}
"""

_PROMPT_VALIDATE_ARGS = """Você é um agente de validação. Verifique se cada step tem cli_args completos e resolvíveis.

Steps planejados:
{steps_json}

Contexto disponível (fatos que você pode usar para preencher variáveis faltantes, ex. URL, arquivo, etc.):
{context_json}

Regras de validação (Algumas exigências comuns das ferramentas, preencha sempre com o exato template se não souber o path atual):
- downloader EXIGE: url (string não-vazia), persona
- uploader EXIGE: file (path real ou template {{uploaded_file}}), persona
- transcriber EXIGE: input (path real ou template {{downloaded_file}}), persona
- formatter EXIGE: batch_id (string ou template {{batch_id}}), persona
- ingestor EXIGE: file (path ou template {{md_file}}), collection
- coder EXIGE: name, description, inputs, outputs, logic
- Todas ferramentas (exceto coder, site_analyzer, downloader, uploader, content_classifier, deduplicator) requerem template {{batch_id}} a menos que seja passado via pipeline anterior

Para cada step, se houver um erro em `cli_args`, sugira o `fix` completo do `cli_args`.

Retorne JSON:
{{
  "validations": [
    {{"step": 0, "valid": true, "issues": []}},
    {{"step": 1, "valid": false, "issues": ["cli_args.url está vazio — o objetivo menciona uma URL?"]}}
  ],
  "fixes": [
    {{"step": 1, "field": "cli_args", "suggested_value": {{"url": "https://...extraído do goal...", "persona": "..."}}}}
  ]
}}
"""

_PROMPT_DEPENDENCY_CHECK = """Valide a cadeia de dependências entre steps.

Steps (atualmente validados com args):
{steps_json}

Regras:
- Um step que usa {{batch_id}} DEVE depender de um step anterior que produz batch_id (downloader, uploader, site_analyzer)
- Um step que usa {{downloaded_file}} DEVE depender de downloader ou uploader
- Um step que usa {{raw_file}} DEVE depender de transcriber
- Um step que usa {{md_file}} DEVE depender de formatter ou interpreter
- Nenhum step pode depender de si mesmo ou criar ciclos
- coder steps DEVEM vir antes dos steps que usam a ferramenta que o coder vai criar

Retorne JSON APENAS com a lista completa do encadeamento de depends_on:
{{
  "depends_on": [
    {{"step": 0, "depends": []}},
    {{"step": 1, "depends": [0]}}
  ]
}}
"""

_PROMPT_SELF_CRITIQUE = """Você é um revisor crítico. Analise o plano final e identifique problemas.

Plano final (Steps formados):
{plan_json}

Objetivo original:
{goal}

Critérios de revisão:
1. O plano alcança o objetivo completo? Se não, o que falta?
2. Existe algum step redundante que pode ser removido?
3. Existe alguma tool que deveria ser criada via coder e não foi identificada?
4. Os cli_args têm valores concretos quando possível (não templates genéricos)?
5. A pipeline segue a ordem canônica quando aplicável?

Retorne JSON:
{{
  "approved": true,
  "issues": ["..."],
  "fixes": [{{"step": 0, "action": "modify", "detail": "..."}}],
  "reasoning": "..."
}}
"""

def load_success_templates() -> str:
    """Lê templates de sucesso para usar no prompt de tool match."""
    root = Path(__file__).resolve().parent.parent
    templates_dir = root / "data" / "plan_templates"
    if not templates_dir.exists():
        return "Nenhum template encontrado."
        
    out = []
    for f in templates_dir.glob("*.yaml"):
        try:
            out.append(f"Template {f.name}:\n{f.read_text(encoding='utf-8')}")
        except Exception:
            pass
    return "\n\n".join(out)


def multi_round_plan(
    goal: str,
    persona: str,
    context: dict[str, Any],
    catalog: list[dict[str, Any]],
    pipeline_collection: dict[str, Any],
    cfg: dict[str, Any],
    max_rounds: int = 5,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Executa o loop de raciocínio multi-round."""
    
    def report(msg: str):
        if progress_cb:
            progress_cb(msg)
            
    # Tools stringified
    from tool_registry import catalog_as_prompt_block
    catalog_block = catalog_as_prompt_block(catalog)
    
    # Pipielines + Templates
    from pipeline_library import pipeline_collection_as_prompt_block
    pipe_block = pipeline_collection_as_prompt_block()
    templates_block = load_success_templates()
    combined_pipeline_block = f"{pipe_block}\n\nTemplates Base:\n{templates_block}"

    # Round 1: DECOMPOSE
    report("🧠 Round 1/5: Decompondo objetivo...")
    p1 = _PROMPT_DECOMPOSE.format(goal=goal, persona=persona, context=json.dumps(context, ensure_ascii=False))
    r1 = _call_llm_json(p1, "Você é um especialista em desconstruir problemas lógicos.", cfg)
    
    subtasks = r1.get("subtasks", [])
    if not subtasks:
        raise ValueError("Ollma falhou em gerar subtasks no Round 1.")
        
    report(f"🔧 Round 2/5: Selecionando ferramentas ({len(subtasks)} sub-tarefas)...")
    p2 = _PROMPT_TOOL_MATCH.format(
        subtasks_json=json.dumps(subtasks, ensure_ascii=False),
        catalog_block=catalog_block,
        pipeline_collection_block=combined_pipeline_block
    )
    r2 = _call_llm_json(p2, "Você é um especialista em mapeamento de ferramentas.", cfg)
    
    steps = r2.get("steps", [])
    if not steps:
        raise ValueError("Ollma falhou em mapear as tools no Round 2.")
        
    # Standardize step shape (id, tool, cli_args)
    for i, step in enumerate(steps):
        step["step"] = i
        if "title" not in step:
            step["title"] = f"Executar {step.get('tool', 'tool')}"
            
    report("✅ Round 3/5: Validando argumentos...")
    p3 = _PROMPT_VALIDATE_ARGS.format(
        steps_json=json.dumps(steps, ensure_ascii=False),
        context_json=json.dumps(context, ensure_ascii=False)
    )
    r3 = _call_llm_json(p3, "Você é um validador estrito de syntax de CLI e placeholders.", cfg)
    
    # Apply fixes
    fixes = r3.get("fixes", [])
    for fix in fixes:
        s_idx = fix.get("step")
        field = fix.get("field")
        val = fix.get("suggested_value")
        if s_idx is not None and 0 <= s_idx < len(steps) and field == "cli_args":
            steps[s_idx]["cli_args"] = val
            
    report("🔗 Round 4/5: Verificando dependências...")
    p4 = _PROMPT_DEPENDENCY_CHECK.format(steps_json=json.dumps(steps, ensure_ascii=False))
    r4 = _call_llm_json(p4, "Você é especialista em Grafos e encadeamento DAG.", cfg)
    
    depends = r4.get("depends_on", [])
    for d in depends:
        s_idx = d.get("step")
        if s_idx is not None and 0 <= s_idx < len(steps):
            steps[s_idx]["depends_on"] = d.get("depends", [])
            
    report("🔍 Round 5/5: Auto-revisão final...")
    p5 = _PROMPT_SELF_CRITIQUE.format(plan_json=json.dumps(steps, ensure_ascii=False), goal=goal)
    r5 = _call_llm_json(p5, "Você é um auditor severo de qualidade de planos de AI.", cfg)
    
    if not r5.get("approved", True):
        report("⚠️ O modelo criticou o próprio plano! Aplicando correções...")
        # Aplica fixes sugeridas caso tenha (para simplificar, não faremos uma 6ª rodada se ele não aprovar, só acataremos os fixes que ele der aqui)
        for fix in r5.get("fixes", []):
            action = fix.get("action")
            s_idx = fix.get("step")
            if s_idx is not None and 0 <= s_idx < len(steps):
                if action == "remove":
                    # Marca como skipped ou remove
                    steps[s_idx]["status"] = "skipped"
                    
    # Format plan equivalent to what meta_planner expects
    for step in steps:
        step.setdefault("status", "pending")
        if step.get("tool") == "coder" and step.get("coder_spec"):
            # Put the spec directly into cli_args so the executor can invoke `coder.py` correctly
            spec = step.get("coder_spec", {})
            step.setdefault("cli_args", {}).update({
                "name": spec.get("name", "custom_tool"),
                "description": spec.get("description", "A custom tool"),
                "inputs": ",".join(f"{k}:{v}" for k, v in spec.get("inputs", {}).items()),
                "outputs": ",".join(f"{k}:{v}" for k, v in spec.get("outputs", {}).items()),
                "logic": spec.get("logic", "")
            })

    report("🚀 Planejamento concluído com sucesso!")
    
    return {
        "reasoning": f"Multi-round Reasoning Flow.\nRound 1: {r1.get('reasoning','')}\nRound 2: {r2.get('reasoning','')}\nRound 5 Critique: {r5.get('reasoning','')}",
        "steps": steps,
        "clarifications_needed": [],  # Multi-round tries its best to fill without clarifications if it can
        "state": "running"
    }

if __name__ == "__main__":
    # Test stub
    pass

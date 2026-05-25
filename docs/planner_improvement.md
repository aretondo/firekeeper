# Planner Improvement — Roadmap de Tarefas Detalhadas

> Documento de tarefas para evolução do Firekeeper.
> Cada seção contém tarefas **extremamente detalhadas**, prontas para execução com o Gemma4.
> Ordem recomendada: 1 → 2 → 3 → 4 → 5

---

## 1. Planner com Raciocínio Multi-Round (Gemma4 Reasoning)

### Problema atual
O `meta_planner.py` faz **uma única chamada LLM** (`initial_plan`) para gerar o plano completo. Isso é frágil porque:
- O modelo gera steps incompletos ou com `cli_args` vazios
- Não valida se as tools escolhidas realmente resolvem o objetivo
- Não cria tools via `coder` quando deveria (porque não raciocina sobre gaps)
- O `reflect` pós-execução corrige reativamente, mas já é tarde demais
- Guard rails de sala (`sala_de_aula`, `atelie`, `sala_de_debates`) estão hardcoded com heurísticas de keywords em vez de decisão semântica

### Objetivo
Transformar o planner em um **loop multi-round de raciocínio** com Gemma4, onde cada rodada refina o plano antes de enviá-lo ao executor. O resultado deve ser uma pipeline correta, com tools reais e `cli_args` completos, mesmo que isso leve 3–5 rodadas de planejamento.

### Tarefas

#### 1.1 — Criar módulo `tools/reasoning_planner.py`

**O que fazer:**
Criar um novo módulo que implementa o loop de raciocínio multi-round. Não alterar `meta_planner.py` diretamente — o novo módulo será chamado pelo `meta_planner.initial_plan()` no lugar da chamada LLM única.

**Estrutura do módulo:**
```python
def multi_round_plan(
    goal: str,
    persona: str,
    context: dict,
    catalog: list[dict],
    pipeline_collection: dict,
    cfg: dict,
    max_rounds: int = 5,
    progress_cb: Callable | None = None,
) -> dict:
    """
    Loop de planejamento:
    Round 1 — DECOMPOSE: Quebra o objetivo em sub-tarefas atômicas
    Round 2 — TOOL_MATCH: Para cada sub-tarefa, encontra a tool do catálogo ou marca como "needs_coder"
    Round 3 — VALIDATE_ARGS: Para cada step, valida se cli_args estão completos e resolvíveis
    Round 4 — DEPENDENCY_CHECK: Valida a cadeia de dependências e ordena os steps
    Round 5 — SELF_CRITIQUE: O modelo critica o próprio plano e propõe correções
    """
```

**Prompts por rodada (escrever em português):**

**Round 1 — DECOMPOSE:**
```
Você é um agente de planejamento. Seu trabalho é decompor um objetivo complexo em sub-tarefas atômicas.

Objetivo: {goal}
Persona: {persona}
Contexto: {context}

Regras:
- Cada sub-tarefa deve ser resolvível por UMA ÚNICA ferramenta
- Não pule etapas — se precisa baixar áudio, transcrever e indexar, são 3+ sub-tarefas separadas
- Se o objetivo requer uma capacidade que nenhuma ferramenta existente resolve, marque como "custom_tool_needed" e descreva o que a ferramenta deveria fazer
- Ordene as sub-tarefas na sequência lógica de execução

Retorne JSON:
{
  "subtasks": [
    {"id": 0, "description": "...", "requires": "download|transcribe|format|index|custom_tool_needed", "custom_tool_spec": "...(se custom)"},
    ...
  ],
  "reasoning": "..."
}
```

**Round 2 — TOOL_MATCH:**
```
Você é um agente que seleciona ferramentas para cada sub-tarefa.

Sub-tarefas:
{subtasks_json}

Catálogo de ferramentas disponíveis:
{catalog_block}

Pipelines canônicas:
{pipeline_collection_block}

Regras:
- Para cada sub-tarefa, escolha UMA ferramenta do catálogo
- Se nenhuma ferramenta resolve, use "coder" e preencha coder_spec com: name, description, inputs, outputs, logic
- NUNCA invente nomes de ferramentas — use apenas as listadas no catálogo
- Se uma pipeline canônica cobre várias sub-tarefas, use-a como base

Retorne JSON:
{
  "steps": [
    {"subtask_id": 0, "tool": "downloader", "cli_args": {"url": "...", "persona": "..."}, "coder_spec": null},
    {"subtask_id": 1, "tool": "coder", "cli_args": {}, "coder_spec": {"name": "...", "description": "...", "inputs": {...}, "outputs": {...}, "logic": "..."}},
    ...
  ],
  "reasoning": "..."
}
```

**Round 3 — VALIDATE_ARGS:**
```
Você é um agente de validação. Verifique se cada step tem cli_args completos e resolvíveis.

Steps planejados:
{steps_json}

Contexto disponível:
{context_json}

Regras de validação:
- downloader EXIGE: url (string não-vazia), persona
- uploader EXIGE: file (path real ou template {uploaded_file}), persona
- transcriber EXIGE: input (path real ou template {downloaded_file}), persona
- formatter EXIGE: batch_id (string ou template {batch_id}), persona
- ingestor EXIGE: file (path ou template {md_file}), collection
- coder EXIGE: name, description, inputs, outputs, logic

Para cada step, retorne:
{
  "validations": [
    {"step": 0, "valid": true, "issues": []},
    {"step": 1, "valid": false, "issues": ["cli_args.url está vazio — o objetivo menciona uma URL?"]},
    ...
  ],
  "fixes": [
    {"step": 1, "field": "cli_args.url", "suggested_value": "https://...extraído do goal..."},
    ...
  ]
}
```

**Round 4 — DEPENDENCY_CHECK:**
```
Valide a cadeia de dependências entre steps.

Steps:
{steps_json}

Regras:
- Um step que usa {batch_id} DEVE depender de um step anterior que produz batch_id (downloader, uploader, site_analyzer)
- Um step que usa {downloaded_file} DEVE depender de downloader ou uploader
- Um step que usa {raw_file} DEVE depender de transcriber
- Um step que usa {md_file} DEVE depender de formatter ou interpreter
- Nenhum step pode depender de si mesmo ou criar ciclos
- coder steps DEVEM vir antes dos steps que usam a ferramenta que o coder vai criar

Retorne JSON com depends_on corrigido para cada step.
```

**Round 5 — SELF_CRITIQUE:**
```
Você é um revisor crítico. Analise o plano final e identifique problemas.

Plano final:
{plan_json}

Objetivo original:
{goal}

Critérios de revisão:
1. O plano alcança o objetivo completo? Se não, o que falta?
2. Existe algum step redundante que pode ser removido?
3. Existe alguma tool que deveria ser criada via coder e não foi identificada?
4. Os cli_args têm valores concretos quando possível (não templates genéricos)?
5. A pipeline segue a ordem canônica quando aplicável?

Retorne:
{
  "approved": true/false,
  "issues": ["..."],
  "fixes": [{"step": N, "action": "add|remove|modify", "detail": "..."}],
  "reasoning": "..."
}
```

**Implementação detalhada:**
- Cada rodada chama `_call_llm()` com `format: "json"` e `temperature: 0.2`
- Se uma rodada retornar JSON inválido, retry até 2 vezes com prompt de correção
- Entre rodadas, aplicar as fixes automaticamente no plano em memória
- Na Round 5, se `approved: false`, aplicar os fixes e re-executar Round 5 (até 2 vezes)
- O resultado final é o plano completo com steps, cli_args e depends_on validados
- Usar `progress_cb` para reportar progresso ao app: `"🧠 Round 1/5: Decompondo objetivo..."`
- Timeout por round: 60s (Gemma4 é lento em raciocínio)
- Se Gemma4 falhar em qualquer round, fallback para o planner antigo (chamada única)

#### 1.2 — Integrar `reasoning_planner` no `meta_planner.py`

**O que fazer:**
Modificar a função `initial_plan()` em `meta_planner.py` (linhas ~997–1339):

1. Após montar `default_steps` e detectar a sala/pipeline, **antes** da chamada `_call_llm()` na linha ~1187:
   - Se `cfg` tem modelo Gemma4 (`"gemma"` no nome do modelo), chamar `multi_round_plan()` em vez da chamada LLM única
   - Passar os `default_steps` como `context["default_pipeline"]` para que o Round 2 os use como base
2. O retorno de `multi_round_plan()` já deve ter o formato de steps esperado pelo executor
3. Manter o fallback: se `multi_round_plan()` falhar (exception), cair na chamada LLM única atual

**Arquivo:** `tools/meta_planner.py`
**Linhas a modificar:** ~1186–1203 (bloco try/except da chamada `_call_llm`)

```python
# Novo código (inserir antes do bloco try existente):
_use_reasoning = "gemma" in str(cfg.get("ollama_model", "")).lower()
if _use_reasoning:
    try:
        from reasoning_planner import multi_round_plan
        parsed = multi_round_plan(
            goal=goal, persona=persona, context=context,
            catalog=catalog, pipeline_collection=PIPELINE_COLLECTION,
            cfg=cfg, progress_cb=lambda msg: log(msg),
        )
        # multi_round_plan já retorna {"steps": [...], "reasoning": "...", ...}
    except Exception as exc:
        log(f"reasoning_planner falhou ({exc}), caindo no planner simples")
        _use_reasoning = False

if not _use_reasoning:
    # código LLM único existente...
```

#### 1.3 — Adicionar variável de ambiente `OLLAMA_PLANNER_MODEL`

**O que fazer:**
Garantir que o `.env` suporte um modelo separado para o planner. Já existe parcialmente em `load_config()` (linha ~94), mas documentar no `.env.example`:

```env
# Modelo para planejamento (suporta Gemma4 com raciocínio)
OLLAMA_PLANNER_MODEL=gemma4:latest
```

**Arquivo:** `.env` — adicionar linha se não existir
**Arquivo:** `docs/Project_Firekeeper.md` — documentar na seção de modelos

#### 1.4 — Unitizar pipeline: preferir muitas tarefas pequenas

**O que fazer:**
Modificar o prompt do Round 1 (DECOMPOSE) para instruir o modelo a **maximizar a atomicidade**:

- Em vez de "transcrever e formatar", quebrar em: "transcrever áudio" → "classificar conteúdo" → "formatar markdown" → "interpretar metadados" → "sincronizar memória" → "indexar"
- Incluir no prompt exemplos concretos de decomposição correta:

```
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
```

#### 1.5 — Implementar cache de planos aprovados

**O que fazer:**
Criar `data/plan_templates/` com planos que já foram executados com sucesso, para que o planner possa reutilizar ao invés de replanejar do zero.

**Estrutura:**
```
data/plan_templates/
├── media_url_ingest_success.yaml   # plano real que funcionou
├── local_audio_ingest_success.yaml
└── webpage_ingest_success.yaml
```

**Lógica:**
- Após um plano terminar com `state: done` e todos os steps `done`, salvar uma cópia sanitizada (sem IDs específicos) em `data/plan_templates/`
- No Round 2 do `reasoning_planner`, incluir templates de sucesso como exemplos no prompt
- O modelo pode copiar/adaptar um template ao invés de criar do zero

---

## 2. Comunicação Robusta entre Tools (Context Bus)

### Problema atual
O executor passa contexto entre tools via dicionário em memória (`context`). Quando um step falha ou o pipeline reinicia, **perde-se** o `batch_id`, `downloaded_file`, `raw_file`, `md_file` etc. O `_hydrate_context_for_step()` tenta reconstruir a partir do batch manifest, mas nem sempre funciona (especialmente em playlists com múltiplos batch_ids).

### Objetivo
Criar um **context bus persistente** por plano que sobrevive a crashes, restarts e execuções parciais.

### Tarefas

#### 2.1 — Criar arquivo de contexto persistente por plano

**O que fazer:**
Criar `data/plans/{persona}/{plan_id}_context.yaml` que armazena todas as variáveis de contexto acumuladas durante a execução.

**Arquivo a criar:** `tools/plan_context.py`

```python
"""Context bus persistente para execução de planos.

Salva e carrega o contexto acumulado entre execuções de um mesmo plano,
garantindo que batch_id, downloaded_file, raw_file, md_file etc.
sobrevivam a crashes e restarts.
"""

import yaml
from pathlib import Path
from typing import Any

def context_file(plan_id: str, persona: str) -> Path:
    root = Path(__file__).resolve().parent.parent
    return root / "data" / "plans" / persona / f"{plan_id}_context.yaml"

def save_context(plan_id: str, persona: str, context: dict[str, Any]) -> None:
    """Salva contexto acumulado em disco (YAML)."""
    path = context_file(plan_id, persona)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Filtrar valores não-serializáveis
    safe = {k: v for k, v in context.items() if isinstance(v, (str, int, float, bool, list, dict, type(None)))}
    path.write_text(yaml.dump(safe, allow_unicode=True, sort_keys=False), encoding="utf-8")

def load_context(plan_id: str, persona: str) -> dict[str, Any]:
    """Carrega contexto salvo ou retorna dict vazio."""
    path = context_file(plan_id, persona)
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}

def update_context(plan_id: str, persona: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Merge updates no contexto existente e salva."""
    ctx = load_context(plan_id, persona)
    ctx.update(updates)
    save_context(plan_id, persona, ctx)
    return ctx
```

#### 2.2 — Integrar context bus no executor

**O que fazer:**
Modificar `execute_meta_plan()` em `tools/executor.py` (~linha 785):

1. **No início da execução**, carregar contexto salvo:
```python
from plan_context import load_context, save_context
saved_ctx = load_context(plan_id, persona)
context.update(saved_ctx)  # merge com o contexto do runtime
```

2. **Após cada step concluído com sucesso**, salvar contexto:
```python
# Dentro do loop de steps, após _enrich_meta_context():
save_context(plan_id, persona, context)
```

3. **No `_enrich_meta_context()`**, além de atualizar o dict em memória, logar as chaves importantes atualizadas:
```python
log(f"context atualizado: batch_id={context.get('batch_id')}, downloaded_file={context.get('downloaded_file','')[:80]}")
```

**Arquivo:** `tools/executor.py`
**Linhas a modificar:** ~785–800 (início de `execute_meta_plan`), e dentro do loop de steps

#### 2.3 — Resolver o problema de batch_id em playlists

**O que fazer:**
O bug descrito em `docs/firekeeper-batch-lessons.md` mostra que playlists geram batch_ids diferentes para cada item. O context bus deve manter um **mapa de batch_ids por item**:

```python
# Em _enrich_meta_context, quando tool é downloader:
if tool_name == "downloader":
    item_idx = str(result.get("item_index", context.get("item_index", "0")))
    batch_id = result.get("batch_id", "")
    if batch_id:
        context.setdefault("batch_ids_by_item", {})[item_idx] = batch_id
        context["batch_id"] = batch_id  # último batch_id como default
```

Depois, no `_substitute_template_vars()`, resolver `{batch_id}` usando o mapa quando `item_index` está disponível.

#### 2.4 — Adicionar log estruturado de contexto por step

**O que fazer:**
Criar um log por plano em `data/plans/{persona}/{plan_id}_log.jsonl` com uma linha JSON por step:

```json
{"timestamp": "2026-05-24T19:30:00", "step": 0, "tool": "downloader", "status": "done", "context_snapshot": {"batch_id": "20260524_193000", "downloaded_file": "data/raw/romano/..."}}
```

Isso permite debug completo de qualquer pipeline sem depender do stderr.

**Arquivo:** `tools/plan_context.py` — adicionar função `append_step_log()`

---

## 3. Coder Insistente e Robusto

### Problema atual
O `coder.py` tem apenas 2 retries (`MAX_RETRIES = 2`) e valida apenas sintaxe/AST. Não testa se o código realmente funciona. Além disso, está desabilitado no executor (`AUTO_REMEDIATE_ENABLED = False` na linha 55 de `executor.py`).

### Objetivo
Tornar o coder **insistente**: ele deve tentar até 5 vezes, com feedback incremental, e incluir testes funcionais básicos antes de declarar sucesso.

### Tarefas

#### 3.1 — Aumentar resiliência do coder

**O que fazer em `tools/coder.py`:**

1. **Aumentar `MAX_RETRIES` para 5** (linha 59)
2. **Aumentar `MAX_TOKENS_CODE` para 2048** (linha 58) — o Gemma4 precisa de mais espaço
3. **Adicionar fase de teste funcional** após a validação AST:

```python
def _functional_test(code: str, name: str, inputs: dict[str, str]) -> list[str]:
    """Tenta executar a tool com --help e verifica se argparse funciona."""
    problems = []
    import tempfile, subprocess
    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, encoding="utf-8") as f:
        f.write(code)
        f.flush()
        try:
            proc = subprocess.run(
                [sys.executable, f.name, "--help"],
                capture_output=True, text=True, timeout=10,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            )
            if proc.returncode != 0:
                problems.append(f"--help falhou: {proc.stderr[:200]}")
        except subprocess.TimeoutExpired:
            problems.append("--help timeout (10s)")
        except Exception as exc:
            problems.append(f"--help exception: {exc}")
        finally:
            os.unlink(f.name)
    return problems
```

4. **Feedback incremental entre retries**: ao invés de só listar problemas, incluir o código anterior completo no prompt de correção:

```python
code_prompt = (
    f"O código anterior para '{name}' FALHOU nos testes.\n\n"
    f"Código que falhou:\n```python\n{code}\n```\n\n"
    f"Problemas encontrados:\n"
    + "\n".join(f"- {p}" for p in all_problems)
    + f"\n\nCorreja todos os problemas. O código DEVE:\n"
    f"1. Parsear com ast.parse() sem erros\n"
    f"2. Ter TOOL_META dict\n"
    f"3. Usar emit()/emit_error() para output JSON\n"
    f"4. Funcionar com --help (argparse correto)\n"
    f"5. Não usar subprocess, eval, exec\n\n"
    f"Spec original: {json.dumps(spec)}\n"
    f"Diretrizes:\n{guidelines_hint}"
)
```

#### 3.2 — Reabilitar auto-remediação no executor (com guards)

**O que fazer em `tools/executor.py`:**

1. **Mudar `AUTO_REMEDIATE_ENABLED` para `True`** (linha 55), mas com condições:
   - Só usar auto-remediação quando o step falhado **não é** uma tool core (downloader, transcriber, formatter, ingestor, etc.)
   - Só usar quando o step tem `"tool": "coder"` ou quando o planner marcou como `"needs_coder": true`
   - Limite de 1 tentativa de auto-remediação por step

2. **Adicionar aprovação automática para sandbox tools criadas durante execução:**
   - Se o coder gerou a tool E os testes passaram, aprovar automaticamente para esta execução
   - Registrar em `auto_remediation_audit` para o app mostrar ao usuário

**Linhas a modificar em `executor.py`:** ~55, e no loop de steps do `execute_meta_plan`

#### 3.3 — Melhorar prompts do coder para Gemma4

**O que fazer em `tools/coder.py`:**

1. Mudar `_SPEC_SYSTEM` para incluir Chain-of-Thought:
```
Voce e um engenheiro de software. Planeje a ferramenta passo a passo:
1. Qual é o input? (args do CLI)
2. Qual é o processamento? (algoritmo)
3. Qual é o output? (JSON para stdout)
4. Quais edge cases tratar? (arquivo inexistente, timeout, etc.)

Pense em voz alta antes de responder. Retorne JSON com spec.
```

2. Adicionar variável `OLLAMA_CODER_MODEL` no `.env` para usar modelo específico para código (Gemma4 com code tuning)

#### 3.4 — Criar guidelines melhoradas para sandbox

**O que fazer:**
Atualizar ou criar `tools/sandbox/GUIDELINES.md` com exemplos concretos de tools que funcionaram:

```markdown
# Sandbox Tool Guidelines

## Template obrigatório
[Incluir template completo com TOOL_META, argparse, emit, try/except]

## Exemplo real: extract_zip.py
[Incluir código completo de uma tool simples que funciona]

## Erros comuns e como evitar
1. Esquecer TOOL_META → o registry não encontra a tool
2. print() no stdout → quebra o JSON output
3. Imports fora do stdlib sem verificar → crash no import
4. Não tratar encoding UTF-8 → crash no Windows
```

---

## 4. UI Aprimorada (Estilo Antigravity)

### Problema atual
- O chat não mostra progresso intermediário durante o planejamento multi-round
- Quando um plano entra em standby, o usuário não sabe exatamente o que está sendo perguntado
- Não há resumo do contexto acumulado visível ao usuário
- As decisões baseadas em contexto anterior são fracas — o app não preserva o raciocínio do planner entre rodadas

### Objetivo
Tornar o chat mais transparente e informativo, nunca deixando o usuário no escuro sobre o que o sistema está fazendo.

### Tarefas

#### 4.1 — Card de Raciocínio no Chat (Thinking Card)

**O que fazer em `app.py`:**

Criar um componente de chat que mostra o raciocínio do planner em tempo real, inspirado no Antigravity:

```python
def _render_thinking_card(reasoning_text: str, round_number: int, total_rounds: int):
    """Renderiza um card colapsável com o raciocínio do planner."""
    with st.expander(f"🧠 Pensando... (Round {round_number}/{total_rounds})", expanded=False):
        st.markdown(reasoning_text)
```

- Cada round do `reasoning_planner` deve publicar um thinking card no chat
- O card deve ser colapsável (expandir para ver o raciocínio completo)
- Mostrar: "🧠 Decompondo objetivo...", "🔧 Selecionando ferramentas...", "✅ Validando argumentos...", "🔗 Verificando dependências...", "🔍 Auto-revisão final..."

**Integração:** O `progress_cb` passado ao `reasoning_planner` deve chamar `chat_add()` com meta `collapsible_markdown`.

#### 4.2 — Status Bar de Pipeline em Tempo Real

**O que fazer em `app.py`:**

Criar um componente persistente no topo do chat que mostra:
- Nome do plano ativo
- Step atual em execução (com spinner)
- Barra de progresso (X de Y steps)
- Último resultado (sucesso/erro do step anterior)
- Botão "Parar" sempre visível

```python
def _render_pipeline_status_bar(plan: dict, current_step: int):
    steps = plan.get("steps", [])
    total = len(steps)
    done = sum(1 for s in steps if s.get("status") == "done")
    
    col1, col2, col3 = st.columns([3, 1, 1])
    with col1:
        st.progress(done / max(total, 1), text=f"Step {done}/{total}")
    with col2:
        current_tool = steps[current_step].get("tool", "?") if current_step < total else "done"
        st.caption(f"⚙️ {current_tool}")
    with col3:
        st.button("⏹ Parar", key="stop_pipeline")
```

#### 4.3 — Painel de Contexto Acumulado

**O que fazer em `app.py`:**

Na sidebar ou em um expander, mostrar o contexto acumulado do plano ativo:

```python
def _render_context_panel(plan_id: str, persona: str):
    """Mostra variáveis de contexto acumuladas pelo executor."""
    from tools.plan_context import load_context
    ctx = load_context(plan_id, persona)
    
    with st.expander("📋 Contexto do Plano", expanded=False):
        important_keys = ["batch_id", "downloaded_file", "raw_file", "md_file", "chunks_inserted", "doc_id"]
        for key in important_keys:
            val = ctx.get(key, "—")
            if val and val != "—":
                st.markdown(f"**{key}:** `{val}`")
```

#### 4.4 — Melhorar retomada de contexto entre mensagens

**O que fazer em `app.py`:**

Quando o usuário envia uma nova mensagem com um plano ativo:
1. Carregar o contexto salvo do plano (`plan_context.load_context()`)
2. Incluir as últimas 5 mensagens do chat como `--chat-context` no intent_parser
3. Se o plano está em standby, interpretar a mensagem como resposta à pergunta pendente (não como novo objetivo)
4. Mostrar no chat: "📎 Retomando plano `{plan_id}` — integrando sua resposta..."

**Trecho em `app.py`, no handler de mensagens do chat (bloco que processa `st.chat_input`):**

```python
# Verificar se há plano ativo em standby
active_plan = st.session_state.open_plans.get(st.session_state.active_plan_id, {})
if active_plan.get("state") == "standby":
    # Interpretar mensagem como resposta ao standby
    chat_add("assistant", f"📎 Retomando plano `{st.session_state.active_plan_id}` com sua resposta...")
    # Chamar resume com context_note = mensagem do usuário
    ...
```

#### 4.5 — Feedback visual de erro com sugestão de ação

**O que fazer em `app.py`:**

Quando um step falha, o chat deve mostrar:
1. O erro em linguagem humana (não JSON cru)
2. A causa provável (ex: "O Ollama pode estar offline", "A URL não é acessível")
3. Sugestões de ação:
   - "Tente novamente" (botão)
   - "Pular este step" (botão)
   - "Editar argumentos" (expandir cli_args para edição)

```python
def _render_step_error_card(step: dict, error: str):
    with st.container():
        st.error(f"❌ **{step.get('title', '?')}** falhou")
        
        # Diagnóstico
        if "timeout" in error.lower():
            st.caption("⏱️ Causa provável: timeout — o modelo ou a ferramenta demorou demais.")
        elif "não encontrada" in error.lower() or "not found" in error.lower():
            st.caption("🔍 Causa provável: ferramenta ou arquivo não encontrado.")
        elif "ollama" in error.lower() or "connection" in error.lower():
            st.caption("🔌 Causa provável: Ollama offline ou modelo não carregado.")
        
        col1, col2, col3 = st.columns(3)
        with col1:
            if st.button("🔄 Tentar novamente", key=f"retry_{step.get('step')}"):
                ...
        with col2:
            if st.button("⏭️ Pular", key=f"skip_{step.get('step')}"):
                ...
        with col3:
            with st.expander("🔧 Ver detalhes"):
                st.json(step.get("cli_args", {}))
```

---

## 5. Indexação Centralizada com Tags de Persona

### Problema atual
Cada persona tem sua própria collection no ChromaDB e seu próprio bloco `## Memory` no arquivo `personas/{nome}.md`. Isso causa:
- **Informação duplicada:** se dois treinamentos idênticos forem feitos em personas diferentes, os chunks são armazenados duas vezes
- **Sem visão global:** o agente principal não tem acesso a todo o conhecimento — precisa buscar persona por persona
- **Escalabilidade ruim:** cada nova persona multiplica o uso de disco/memória

### Objetivo
Migrar para uma **collection única** (`firekeeper_knowledge`) com **tags de persona nos metadados**. As personas filtram por tags no momento da busca, mas o armazenamento é centralizado.

### Tarefas

#### 5.1 — Criar collection unificada

**O que fazer:**

Criar uma nova collection `firekeeper_knowledge` no ChromaDB. Os metadados de cada chunk devem incluir:

```python
metadata = {
    "doc_id": "...",
    "title": "...",
    "source_url": "...",
    "tags": "espiritismo,mediunidade",  # tags de conteúdo (do formatter)
    "personas": "romano,proadi-susi",   # quais personas têm acesso a este chunk
    "source_type": "audio_transcription",
    "date_ingested": "2026-05-24",
    "chunk_index": 0,
    "file_path": "data/markdown/romano/arquivo.md",
}
```

**Arquivo a criar:** `tools/knowledge_store.py`

```python
"""Central knowledge store — collection única com tags de persona.

Substituirá o modelo atual de collection-por-persona.
"""

import chromadb
from pathlib import Path
from typing import Any

COLLECTION_NAME = "firekeeper_knowledge"

def get_collection(chromadb_path: str) -> chromadb.Collection:
    client = chromadb.PersistentClient(path=chromadb_path)
    return client.get_or_create_collection(name=COLLECTION_NAME)

def upsert_chunks(
    chunks: list[str],
    embeddings: list[list[float]],
    metadatas: list[dict[str, Any]],
    doc_id: str,
    personas: list[str],
    chromadb_path: str,
) -> int:
    """Indexa chunks na collection central com tags de persona."""
    col = get_collection(chromadb_path)
    
    # Adicionar personas aos metadados
    for m in metadatas:
        m["personas"] = ",".join(personas)
    
    ids = [f"{doc_id}_chunk{i}" for i in range(len(chunks))]
    
    # Remover chunks antigos do mesmo doc_id
    old = col.get(where={"doc_id": doc_id}, include=[])
    if old.get("ids"):
        col.delete(ids=old["ids"])
    
    col.upsert(ids=ids, documents=chunks, embeddings=embeddings, metadatas=metadatas)
    return len(chunks)

def search(
    query_embedding: list[float],
    persona: str | None = None,
    top_k: int = 5,
    chromadb_path: str = "data/index",
) -> list[dict[str, Any]]:
    """Busca na collection central, filtrando por persona se fornecida."""
    col = get_collection(chromadb_path)
    
    where_filter = None
    if persona:
        # ChromaDB where filter: personas contém o nome da persona
        where_filter = {"personas": {"$contains": persona}}
    
    results = col.query(
        query_embeddings=[query_embedding],
        n_results=top_k,
        where=where_filter,
        include=["documents", "metadatas", "distances"],
    )
    
    # Formatar resultados
    hits = []
    for i in range(len(results["ids"][0])):
        hits.append({
            "chunk_id": results["ids"][0][i],
            "text": results["documents"][0][i],
            "metadata": results["metadatas"][0][i],
            "score": 1 - results["distances"][0][i],  # cosine distance → similarity
        })
    return hits

def add_persona_tag(doc_id: str, persona: str, chromadb_path: str) -> int:
    """Adiciona tag de persona a chunks existentes (para compartilhar conteúdo)."""
    col = get_collection(chromadb_path)
    existing = col.get(where={"doc_id": doc_id}, include=["metadatas"])
    
    updated = 0
    for i, chunk_id in enumerate(existing.get("ids", [])):
        meta = existing["metadatas"][i]
        current_personas = set(meta.get("personas", "").split(","))
        if persona not in current_personas:
            current_personas.add(persona)
            meta["personas"] = ",".join(sorted(current_personas))
            col.update(ids=[chunk_id], metadatas=[meta])
            updated += 1
    return updated

def remove_persona_tag(doc_id: str, persona: str, chromadb_path: str) -> int:
    """Remove tag de persona de chunks (desvincular conteúdo de uma persona)."""
    col = get_collection(chromadb_path)
    existing = col.get(where={"doc_id": doc_id}, include=["metadatas"])
    
    updated = 0
    for i, chunk_id in enumerate(existing.get("ids", [])):
        meta = existing["metadatas"][i]
        current_personas = set(meta.get("personas", "").split(","))
        current_personas.discard(persona)
        if current_personas:
            meta["personas"] = ",".join(sorted(current_personas))
            col.update(ids=[chunk_id], metadatas=[meta])
        else:
            col.delete(ids=[chunk_id])  # nenhuma persona → remover chunk
        updated += 1
    return updated
```

#### 5.2 — Migrar o `ingestor.py` para usar collection unificada

**O que fazer em `tools/ingestor.py`:**

1. Manter compatibilidade backward: aceitar `--collection` (persona) como antes
2. Internamente, indexar na collection `firekeeper_knowledge` com tag da persona
3. Adicionar flag `--global-store` (default: true) para usar a nova collection

```python
# No ingestor, ao invés de:
#   col = client.get_or_create_collection(name=collection_name)
# Usar:
from knowledge_store import upsert_chunks
upsert_chunks(chunks, embeddings, metadatas, doc_id, personas=[collection_name], chromadb_path=...)
```

**Arquivo:** `tools/ingestor.py`
**Linhas a modificar:** onde faz `client.get_or_create_collection()` e `col.upsert()`

#### 5.3 — Migrar o `searcher.py` para buscar na collection unificada

**O que fazer em `tools/searcher.py`:**

1. Manter `--collection` (persona) como filtro
2. Internamente, buscar na collection `firekeeper_knowledge` com filtro `where={"personas": {"$contains": persona}}`
3. Sem filtro de persona (ex: agente principal pesquisando), buscar em tudo

**Arquivo:** `tools/searcher.py`

#### 5.4 — Migrar `persona_memory_sync.py` para modelo centralizado

**O que fazer:**

O bloco `## Memory` no arquivo `personas/{nome}.md` deve continuar existindo como **índice textual** (para contexto do LLM), mas os chunks reais devem estar na collection unificada.

1. O `_reindex_persona_file()` deve indexar na collection `firekeeper_knowledge` com tag da persona
2. Os `memory_id` continuam no markdown como antes (compatibilidade)
3. Adicionar campo `"source_type": "persona_memory"` nos metadados para distinguir chunks de persona dos chunks de conteúdo treinado

**Arquivo:** `tools/persona_memory_sync.py`
**Linhas a modificar:** `_reindex_persona_file()` (~linha 203)

#### 5.5 — Script de migração de dados existentes

**O que fazer:**
Criar `tools/migrate_to_unified_store.py` que:

1. Lista todas as collections existentes (uma por persona)
2. Para cada collection, lê todos os chunks com metadados
3. Adiciona campo `personas: "{nome_da_persona}"` nos metadados
4. Insere na collection `firekeeper_knowledge`
5. Não deleta as collections antigas (manter backup até validar)

```python
"""Migração one-shot: collections por persona → collection unificada."""

def migrate():
    import chromadb
    client = chromadb.PersistentClient(path="data/index")
    
    # Listar collections existentes
    collections = client.list_collections()
    target = client.get_or_create_collection(name="firekeeper_knowledge")
    
    for col_info in collections:
        if col_info.name == "firekeeper_knowledge":
            continue
        
        persona_name = col_info.name
        col = client.get_collection(name=persona_name)
        
        # Ler todos os chunks
        all_data = col.get(include=["documents", "metadatas", "embeddings"])
        
        if not all_data.get("ids"):
            continue
        
        # Adicionar tag de persona
        for meta in all_data["metadatas"]:
            existing_personas = meta.get("personas", "")
            if persona_name not in existing_personas:
                meta["personas"] = f"{existing_personas},{persona_name}".strip(",")
        
        # Upsert na collection unificada
        target.upsert(
            ids=all_data["ids"],
            documents=all_data["documents"],
            embeddings=all_data["embeddings"],
            metadatas=all_data["metadatas"],
        )
        
        print(f"Migrado: {persona_name} ({len(all_data['ids'])} chunks)")
    
    print("Migração concluída. Collections antigas mantidas como backup.")
```

**CLI:** `python tools/migrate_to_unified_store.py`

#### 5.6 — Atualizar `memory_profile.py` e `qa.py`

**O que fazer:**

- `memory_profile.py`: buscar na collection unificada filtrando por persona
- `qa.py`: usar `searcher.py` que já foi migrado (transparente)

---

## Resumo da Ordem de Execução

| # | Tarefa | Arquivos | Risco | Estimativa |
|---|--------|----------|-------|------------|
| 1 | Planner multi-round | `reasoning_planner.py` (novo), `meta_planner.py` | Médio | 3–4h |
| 2 | Context bus persistente | `plan_context.py` (novo), `executor.py` | Baixo | 1–2h |
| 3 | Coder insistente | `coder.py`, `executor.py`, `sandbox/GUIDELINES.md` | Baixo | 1–2h |
| 4 | UI aprimorada | `app.py` | Médio | 3–4h |
| 5 | Indexação unificada | `knowledge_store.py` (novo), `ingestor.py`, `searcher.py`, `persona_memory_sync.py`, `migrate_to_unified_store.py` (novo) | Alto | 3–4h |

> **Nota:** A tarefa 5 (indexação) é a de maior risco porque requer migração de dados. Recomenda-se fazer backup completo de `data/index/` antes de executar.

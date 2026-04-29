# ✅ tools_tasks.md — Lista de Tarefas Completa: Projeto OpenClaw

> **Modo atual:** Desenvolvimento e testes locais com GitHub Copilot como orquestrador.  
> **Objetivo:** Implementar e validar cada ferramenta de forma isolada antes de integrar ao OpenClaw.  
> **Contrato global:** Toda tool aceita argumentos CLI e retorna **JSON no stdout**. Em erro: `{"error": "mensagem", "step": "nome_da_tool"}`.

---

## FASE 0 — Preparação do Ambiente

### 0.1 — Estrutura de Pastas
- [X] Criar pasta `tools/`
- [X] Criar pasta `personas/`
- [X] Criar pasta `data/`
- [X] Criar pasta `data/raw/`
- [X] Criar pasta `data/markdown/`
- [X] Criar pasta `data/batches/`
- [X] Criar pasta `data/index/` (ChromaDB)
- [X] Criar pasta `data/logs/`

### 0.2 — Ambiente Python
- [X] Criar virtualenv: `python -m venv .venv`
- [X] Ativar `.venv`: `.venv\Scripts\activate`
- [X] Instalar dependências base:
  ```
  pip install -r requirements.txt
  ```
- [X] Verificar instalação: `pip list` e confirmar todos os pacotes

### 0.3 — Dependências Externas
- [X] Verificar se FFmpeg está no PATH: `ffmpeg -version`
  - Se ausente: `winget install -e --id Gyan.FFmpeg`
- [X] (Opcional agora) Validar execução do `ffmpeg` com um arquivo pequeno

### 0.4 — Arquivo de Configuração
- [X] Criar arquivo `.env` na raiz com as variáveis:
  ```env
  WHISPER_MODEL=small
  WHISPER_DEVICE=auto
  DATA_DIR=data
  PERSONAS_DIR=personas
  CHROMADB_PATH=data/index
  EMBEDDING_BACKEND=local_hash
  METADATA_BACKEND=heuristic
  ```
- [X] Criar arquivo `.gitignore` excluindo `.venv/`, `.env`, `data/raw/`, `data/index/`

---

## FASE 1 — `tools/persona_manager.py`

**Prioridade:** Alta — é a primeira tool, pois cria a estrutura base de uma persona.

### Especificação
- Argumentos CLI:
  - `--create <nome>` — cria nova persona
  - `--list` — lista personas existentes
  - `--delete <nome>` — deleta persona
- Ao criar, gera:
  - Arquivo `personas/<nome>.md` com frontmatter YAML + template de system prompt
  - Collection no ChromaDB com nome da persona
  - Subpastas em `data/raw/<nome>/`, `data/markdown/<nome>/`, `data/batches/<nome>/`
- Saída JSON: `{"status": "created", "persona": "<nome>", "collection": "<nome>", "paths": {...}}`

### Tarefas de Implementação
- [X] Criar `tools/persona_manager.py` com parsing de args CLI (`argparse`)
- [X] Implementar `--create`: criar pastas, arquivo `personas/<nome>.md`, inicializar collection ChromaDB
- [X] Implementar `--list`: listar arquivos em `personas/`, retornar JSON com metadados (nome, data de criação, n° de docs na collection)
- [X] Implementar `--delete`: remover arquivos e collection ChromaDB (com confirmação via arg `--confirm`)
- [X] Implementar leitura do `.env` via `python-dotenv`
- [X] Garantir saída JSON pura no stdout (sem prints extras)
- [X] Tratar erros: persona já existente, persona não encontrada, ChromaDB inacessível
- [x] Documentar uso da tool em `docs/Readme_Tools.md`

### Atualizações recentes (app.py)

- [x] Refatorado o chat para usar `st.chat_message` (histórico nativo e rolagem automática).
- [x] Extraída função reutilizável `run_teach_pipeline(persona, url)` para unificar o fluxo de ensino.
- [x] Integrado o comando `teach` enviado pelo chat para executar o pipeline e reportar progresso/resumo no histórico.
- [x] Teste E2E do comando `teach` via chat (URL real validada).

### Tarefas de Teste
- [X] **Teste 1 — Criar persona:**
  ```
  python tools/persona_manager.py --create romano
  ```
  Verificar: arquivo `personas/romano.md` criado, pastas `data/*/romano/` criadas, collection no ChromaDB.

- [X] **Teste 2 — Listar personas:**
  ```
  python tools/persona_manager.py --list
  ```
  Verificar: JSON com "romano" listado e metadados corretos.

- [X] **Teste 3 — Erro: criar persona duplicada:**
  ```
  python tools/persona_manager.py --create romano
  ```
  Verificar: retorna `{"error": "Persona 'romano' já existe", "step": "persona_manager"}` sem exceção não tratada.

- [X] **Teste 4 — Deletar persona:**
  ```
  python tools/persona_manager.py --delete romano --confirm
  ```
  Verificar: arquivos removidos, collection apagada do ChromaDB.

- [X] Recriar persona "romano" após o teste de delete para usar nos próximos testes.

---

## FASE 2 — `tools/downloader.py` + `tools/batch_manager.py`

**Dependência:** FFmpeg no PATH, yt-dlp instalado.

**Arquitetura:**
- `batch_manager.py` — módulo auxiliar que gerencia manifestos de batch em YAML+Markdown
- `downloader.py` — ferramenta que detecta URL, cria/resume batches, processa items sequencialmente

### Especificação de downloader.py

**Argumentos CLI:**
- `--url <URL> --persona <nome>` — detecta tipo e cria batch, processa items
- `--resume <batch_id> --persona <nome>` — retoma batch parado (para cron)
- `--list-batches --persona <nome>` — lista batches disponíveis
- `--status <batch_id> --persona <nome>` — consulta status do batch
- `--limit <n>` — limita items de playlist (testes)

### Tarefas de Implementação
- [X] Criar `tools/batch_manager.py` (módulo auxiliar)
- [X] Criar `tools/downloader.py` (ferramenta principal)
- [X] Detectar se URL é playlist ou item único
- [X] Criar batch manifest em `data/batches/<persona>/batch_<timestamp>.md`
- [X] Gerar slugs normalizados (sem acentos, lowercase, underscores)
- [X] Implementar `--url` com auto-detecção e criação de batch
- [X] Implementar `--resume <batch_id>` para retomada (cron)
- [X] Implementar `--list-batches` e `--status`
- [X] Configurar yt-dlp para MP3 (192kbps)
- [X] Capturar duração via metadata
- [X] Update batch manifest com status de cada item
- [X] Tratar erros: URL inválida, persona não existe, vídeo indisponível
- [X] Documentar uso da tool em `docs/Readme_Tools.md`
- [X] Compatibilidade com manifestos legados (items no body)
- [X] Fallback de retomada: se MP3 já existe, marcar `done` sem re-download
- [X] Versionar lições aprendidas em `docs/firekeeper-batch-lessons.md`

### Tarefas de Teste
- [X] **Teste 1 — URL única (YouTube):**
  ```
  python tools/downloader.py --url "https://www.youtube.com/watch?v=<video_curto>" --persona romano
  ```
  Verificar: batch criado em `data/batches/romano/`, arquivo MP3 em `data/raw/romano/<batch_id>/`, JSON com `"status": "done"` e batch_id

- [X] **Teste 2 — Playlist com limite:**
  ```
  python tools/downloader.py --url "https://www.youtube.com/playlist?list=<id>" --persona romano --limit 3
  ```
  Verificar: 3 items baixados, batch com `"total_items": 3`, `"items_processed": 3`

- [X] **Teste 3 — Resume após parada (simular com Ctrl+C):**
  ```
  python tools/downloader.py --url "https://www.youtube.com/playlist?list=<id>" --persona romano --limit 5
  ```
  Depois de interromper, retomar:
  ```
  python tools/downloader.py --resume <batch_id> --persona romano
  ```
  Verificar: resume processa apenas items com status pending

- [X] **Teste 4 — Listar batches:**
  ```
  python tools/downloader.py --list-batches --persona romano
  ```
  Verificar: retorna lista de batch_ids

- [X] **Teste 5 — Consultar status de batch:**
  ```
  python tools/downloader.py --status <batch_id> --persona romano
  ```
  Verificar: retorna pending_count, done_count, error_count

- [X] **Teste 8 — Slug normalização:**
  Verificar que titulo com acentos/caracteres especiais gera slug valido

- [X] **Teste extra — URL única (SoundCloud):**
  ```
  python tools/downloader.py --url "https://soundcloud.com/reflexoes/232-reuniao-22-04-2026" --persona romano
  ```
  Verificar: JSON com `status: done`, `batch_id` gerado e MP3 salvo em `data/raw/romano/<batch_id>/`

---

## FASE 3 — `tools/transcriber.py`

**Dependência:** Whisper instalado, FFmpeg no PATH e PyTorch com suporte CUDA quando houver GPU disponível.

**Nota prática (Windows):** se GPU/VRAM não estiver disponível, a tool deve permitir fallback para CPU sem quebrar o contrato JSON.

### Especificação
- Argumentos CLI:
  - `--input <caminho.mp3>` — arquivo de áudio
  - `--persona <nome>` — para log/contexto
  - `--model <modelo>` — (opcional, default do `.env`)
  - `--device <auto|cuda|cpu>` — (opcional, default do `.env`)
  - `--no-vad` — desativa pré-processamento com `ffmpeg silenceremove`
  - `--force` — reprocessa mesmo com saídas já existentes
- Saída:
  - Arquivo `<audio>_<model>_raw.txt` com transcrição limpa
  - Arquivo `<audio>_<model>_timestamp.txt` com timestamps por segmento
  - JSON: `{"status": "done", "file": "<caminho_raw.txt>", "timestamp_file": "<caminho_timestamp.txt>", "duration": <segundos>, "language": "<lang>", "device": "cuda|cpu"}`
  - Se ambos os artefatos já existirem e não houver `--force`, retorna `status: skipped`
  - Se só existir `_timestamp`, reconstrói `_raw` sem Whisper e retorna `status: recovered_partial`
  - Se o áudio pertencer a um batch conhecido, atualiza a task `transcribe` no manifest

### Tarefas de Implementação
- [X] Criar `tools/transcriber.py`
- [X] Integrar Whisper (`openai-whisper`) para transcrição
- [X] Salvar TXT limpo (`_raw`) e TXT com timestamps (`_timestamp`)
- [X] Detectar e retornar idioma identificado pelo Whisper
- [X] Implementar leitura do modelo via `.env` (default atual: `small`)
- [X] Implementar seleção de device via `.env`/CLI (`auto`, `cuda`, `cpu`)
- [X] Implementar fallback automático para CPU quando CUDA não estiver disponível em `auto`
- [X] Implementar VAD simples com `ffmpeg silenceremove` e opção `--no-vad`
- [X] Implementar cache/skip quando saídas já existirem e `--force` para reprocessamento
- [X] Implementar recuperação parcial do `_raw` a partir do `_timestamp`
- [X] Atualizar manifest de batch com task `transcribe` (`processing`, `done`, `skipped`)
- [X] Tratar erros: arquivo não encontrado, CUDA indisponível sob `--device cuda`, modelo inválido
- [X] Log de progresso no stderr (não no stdout, para não contaminar o JSON)
- [X] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [X] **Teste 1 — Transcrição básica:**
  Usar o MP3 baixado na Fase 2 (caminho real com `<batch_id>`):
  ```
  python tools/transcriber.py --input "data/raw/romano/<batch_id>/<arquivo>.mp3" --persona romano
  ```
  Verificar: arquivos `_raw.txt` e `_timestamp.txt` criados na mesma pasta, JSON com `status: done`.

- [X] **Teste 2 — Verificar qualidade:** abrir o TXT e checar se o conteúdo faz sentido com o áudio.
  Observação: `tiny` foi considerado útil para smoke test, mas insuficiente para qualidade final em PT-BR; `small` tornou-se o default atual.

- [X] **Teste 3 — Erro: arquivo inexistente:**
  ```
  python tools/transcriber.py --input "data/raw/romano/naoexiste.mp3" --persona romano
  ```
  Verificar: retorna JSON de erro.

- [X] **Teste 4 — Modelo alternativo:**
  ```
  python tools/transcriber.py --input "<arquivo.mp3>" --persona romano --model tiny
  ```
  Verificar: transcrição com modelo `tiny` funciona (útil para testes rápidos).

- [X] **Teste 5 — Cache/skip:** reexecutar com mesmo input/modelo sem `--force` e verificar `status: skipped`.

- [X] **Teste 6 — Recuperação parcial:** apagar apenas `_raw` e verificar `status: recovered_partial`.

- [X] **Teste 7 — CUDA explícito:** validar `--device cuda`, `device: cuda` no JSON e throughput melhorado.

- [X] **Teste 8 — Default automático:** definir `WHISPER_DEVICE=auto` no `.env` e verificar seleção automática de CUDA quando disponível.

---

## FASE 4 — `tools/playlist_extractor.py`

**Dependência:** yt-dlp instalado.

**Nota sobre arquitetura:**
- `downloader.py --url <url>` detecta playlists automaticamente e faz tudo (cria batch + processa items)
- `playlist_extractor.py` é uma ferramenta **auxiliar** que SÓ extrai playlist e cria batch (sem download)
- Use `playlist_extractor.py` para validar playlist antes de fazer download
- Use `downloader.py --url <url>` para tudo de uma vez

### Especificação
- Argumentos CLI:
  - `--url <URL_playlist>` — URL da playlist ou canal
  - `--persona <nome>` — persona de destino
  - `--limit <n>` — (opcional) limitar número de items extraídos
- Saída:
  - Arquivo `data/batches/<persona>/batch_<timestamp>.md` com items em status pending
  - JSON: `{"status": "done", "batch_id": "<id>", "file": "<caminho>", "total_items": <n>, "items": [...]}`
- **Não faz download** — apenas extrai metadados

### Tarefas de Implementação
- [X] Criar `tools/playlist_extractor.py`
- [X] Usar yt-dlp para extrair metadados (sem download)
- [X] Usar batch_manager para criar manifesto
- [X] Implementar `--limit` para testes
- [X] Validar persona
- [X] Tratar erros: playlist privada, URL inválida, persona não existe
- [X] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [X] **Teste 1 — Extrair playlist sem download:**
  ```
  python tools/playlist_extractor.py --url "https://www.youtube.com/playlist?list=<id>" --persona romano --limit 3
  ```
  Verificar: arquivo `batch_*.md` criado, JSON com `total_items: 3`, nenhum MP3 em `data/raw/`

- [X] **Teste 2 — Usar downloader.py --resume para processar:**
  ```
  python tools/downloader.py --resume <batch_id> --persona romano
  ```
  Verificar: batch resume baixa todos os 3 items

---

## FASE 5 — `tools/metadata_analyzer.py` 🚫 CANCELADA

> Absorvida pelo `formatter.py` (FASE 6). Tags, resumo e tom do locutor são extraídos diretamente via Ollama no formatter.

---

## FASE 5.5 — `tools/intent_parser.py`

**Dependência:** Ollama rodando com o modelo configurado em `.env`.

**Papel:** Recebe o texto livre do usuário (ex: "Guarda esse áudio na memória do Romano") e retorna um JSON estruturado com a intenção e parâmetros extraídos. É o ponto de entrada natural para o pipeline e para o app standalone — a LLM precisa estar **na entrada** do sistema para interpretar comandos em linguagem natural e convertê-los em chamadas às tools.

### Especificação
- Argumentos CLI:
  - `--message "<texto>"` — mensagem do usuário em linguagem natural
  - `--persona <nome>` — (opcional) persona de contexto atual da sessão
- Saída JSON com 3 possíveis actions:
  ```json
  { "action": "teach",   "persona": "romano", "url": "https://soundcloud.com/...", "note": "texto opcional" }
  { "action": "ask",     "persona": "romano", "question": "O que diz o Romano sobre caridade?" }
  { "action": "list",    "persona": "romano" }
  { "action": "unknown", "raw_message": "...", "suggestion": "Tente: 'Guarda <URL> na memória' ou 'Pergunta sobre...'" }
  ```

### Prompt interno para o LLM (referência de implementação)
```
Você é um classificador de intenções. O usuário vai dizer algo em linguagem natural.
Sua tarefa é retornar SOMENTE um JSON com a intenção identificada.

Possíveis ações:
- "teach": usuário quer salvar conteúdo na memória. Extraia a URL e a persona mencionada.
- "ask": usuário quer consultar a memória de uma persona. Extraia a pergunta e a persona.
- "list": usuário quer ver o que foi memorizado.
- "unknown": não foi possível identificar a intenção.

Exemplos:
Usuário: "Guarda esse áudio do SoundCloud na memória do Romano: https://..."
Retorno: {"action":"teach","persona":"romano","url":"https://...","note":""}

Usuário: "Estou fazendo um curso sobre o Sermão da Montanha, o que diz o Romano?"
Retorno: {"action":"ask","persona":"romano","question":"O que diz o Romano sobre o Sermão da Montanha?"}

Responda APENAS com o JSON. Sem explicações.
```

### Tarefas de Implementação
- [X] Criar `tools/intent_parser.py`
- [X] Montar prompt de sistema para o LLM reconhecer as 3 intenções
- [X] Garantir que a LLM retorne JSON estrito (usar `format: json` do Ollama)
- [X] Parsear e validar o JSON da resposta do LLM por action
- [X] Fallback heurístico: se o LLM não retornar JSON válido, detectar URL, palavras-chave "guarda", "pergunta", etc.
- [X] Implementar leitura do `.env` para modelo e URL do Ollama
- [X] Tratar erros: Ollama indisponível, JSON malformado, ação não reconhecida
- [X] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [X] **Teste 1 — Intenção "teach" com URL:**
  ```
  python tools/intent_parser.py --message "Guarda esse áudio na memória do Romano: https://soundcloud.com/..."
  ```
  Verificar: JSON com `action: teach`, `url` e `persona` corretos.
- [X] **Teste 2 — Intenção "ask":**
  ```
  python tools/intent_parser.py --message "O que diz o Romano sobre caridade?"
  ```
  Verificar: JSON com `action: ask` e `question` preenchida.
- [X] **Teste 3 — Intenção "list":**
  Verificar: JSON com `action: list`.
- [X] **Teste 4 — Mensagem ambígua:**
  Verificar: retorna `action: unknown` com `suggestion` útil.
- [X] **Teste 5 — Ollama offline:**
  Verificar: fallback heurístico ativado, JSON ainda retornado sem quebrar.

---

## FASE 6 — `tools/formatter.py` ✅

**Dependência:** Ollama (`OLLAMA_METADATA_MODEL`) + batch manifest como fonte de metadados estruturais.

**Design alterado:** CLI simplificado — lê tudo do batch (título, URL, slug, transcrição via `tool_outputs.transcribe.raw_file`). Chama Ollama para extrair `tags`, `summary` e `speaker_tone`. Fallback heurístico se Ollama indisponível. Elimina necessidade do `metadata_analyzer.py`.

### Especificação (implementada)
- Argumentos CLI:
  - `--batch-id <id>` — ID do batch (ex: `20260423_154546`)
  - `--item-index <n>` — índice do item no batch (padrão: 0)
  - `--persona <nome>`
- Saída JSON: `{"status":"done","file":"<path>","id":"<doc_id>","tags":[...],"summary":"...","metadata_source":"llm|heuristic"}`

### Tarefas de Implementação
- [x] Criar `tools/formatter.py`
- [x] Ler metadados estruturais (title, url, slug, created) direto do batch
- [x] Ler transcrição via `tool_outputs.transcribe.raw_file` do batch
- [x] Chamar Ollama para extrair tags/summary/speaker_tone (com fallback heurístico)
- [x] Calcular hash SHA256 do conteúdo
- [x] Gerar `doc_id` estável (sha256 de `persona+batch_id+slug`)
- [x] Escrever YAML frontmatter manualmente (sem `frontmatter.dumps()`)
- [x] Atualizar batch task `format` → `done` com path do `.md` gerado
- [x] Documentar uso em `docs/Readme_Tools.md`

### Tarefas de Teste
- [x] **Teste 1 — Geração real:** Tags LLM corretas, batch task `format: done` ✅
- [x] **Teste 2 — Verificar YAML:** frontmatter com todos os campos ✅

---

## FASE 7 — `tools/ingestor.py` ✅

**Dependência:** ChromaDB + Ollama (`nomic-embed-text:latest`). Implementado com embeddings reais desde o início (FASE 11.3 já incorporada).

### Especificação
- Argumentos CLI:
  - `--file <caminho.md>` — arquivo markdown com frontmatter
  - `--collection <nome>` — nome da collection ChromaDB (deve existir)
- Processo:
  1. Lê o `.md` e extrai frontmatter + conteúdo
  2. Faz chunking do conteúdo (ex: 500 tokens com 50 de overlap)
  3. Gera embeddings locais determinísticos (`local_hash`) para testes
  4. Insere chunks no ChromaDB com metadados do frontmatter
- Saída JSON: `{"status": "done", "doc_id": "<uuid>", "chunks_inserted": <n>, "collection": "<nome>"}`

### Tarefas de Implementação
- [x] Criar `tools/ingestor.py`
- [x] Implementar leitura do `.md` com `python-frontmatter`
- [x] Implementar chunking por tamanho de caracteres (configurável via `.env`, padrão: 1500 chars, overlap: 150)
- [x] Embeddings via Ollama `nomic-embed-text:latest` (fallback: `local_hash`)
- [x] Inserir chunks no ChromaDB com `metadatas` contendo: `doc_id`, `persona`, `title`, `tags`, `source_url`, `chunk_index`
- [x] Upsert — não duplica chunks com mesmo `doc_id`
- [x] Atualizar batch manifest: tasks `chunk` + `embed` → `done` após ingestão
- [x] Tratar erros: collection não existe, embedding inconsistente, arquivo mal formatado
- [x] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [x] **Teste 1 — Ingestão básica:** 23 chunks, `embedding_backend: ollama` ✅
- [x] **Teste 2 — Batch atualizado:** tasks `chunk` + `embed` marcadas `done` ✅

---

## FASE 8 — `tools/searcher.py` ✅

**Dependência:** ChromaDB com dados ingeridos pelo backend `ollama` (`nomic-embed-text:latest`).

### Especificação
- Argumentos CLI:
  - `--query <texto>` — pergunta ou termo de busca
  - `--collection <nome>` — collection a pesquisar
  - `--top-k <n>` — número de resultados (padrão: 5)
- Saída JSON:
  ```json
  {
    "query": "caridade",
    "collection": "romano",
    "results": [
      {
        "chunk_id": "...",
        "doc_id": "...",
        "title": "...",
        "source_url": "...",
        "score": 0.87,
        "text": "trecho relevante..."
      }
    ]
  }
  ```

### Tarefas de Implementação
- [x] Criar `tools/searcher.py`
- [x] Gerar embedding da query com Ollama `nomic-embed-text:latest` (fallback: `local_hash`)
- [x] Executar busca vetorial no ChromaDB (`collection.query`)
- [x] Mapear resultados para o formato JSON de saída (incluindo `score` de similaridade)
- [x] Tratar coleção vazia, query vazia, coleção inexistente
- [x] Implementar leitura do `.env`
- [x] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [x] **Teste 1 — Busca básica:** top-2 com trecho literal sobre formação moral do médium ✅
- [x] **Teste 2 — Relevância:** busca semântica funcionando ✅

---

## FASE 8.5 — `tools/qa.py`

**Dependência:** `tools/searcher.py` funcionando, Ollama rodando, persona criada com system prompt.

**Papel:** Recebe uma pergunta e uma persona, busca o contexto relevante em ChromaDB via `searcher.py`, monta o prompt RAG com o system prompt da persona e retorna a resposta gerada pelo LLM local (Ollama). É o coração da invocação de personas.

### Especificação
- Argumentos CLI:
  - `--persona <nome>` — persona a invocar
  - `--question "<texto>"` — pergunta do usuário
  - `--top-k <n>` — (opcional, padrão: 5) número de chunks a recuperar
- Processo:
  1. Lê `personas/<nome>.md` para extrair o system prompt
  2. Chama `searcher.py --query <question> --collection <persona> --top-k <n>`
  3. Monta o prompt: `system_prompt + contexto_chunks + pergunta`
  4. Chama Ollama com o modelo configurado no `.env`
  5. Retorna JSON com a resposta e as fontes usadas
- Saída JSON:
  ```json
  {
    "status": "done",
    "persona": "romano",
    "question": "O que diz o Romano sobre caridade?",
    "answer": "...",
    "sources": [
      { "title": "Reunião 232", "source_url": "https://...", "chunk_index": 3 }
    ]
  }
  ```

### Tarefas de Implementação
- [x] Criar `tools/qa.py`
- [x] Implementar leitura do system prompt de `personas/<nome>.md`
- [x] Chamar `searcher.py` como subprocess (manter contrato JSON) ou importar como módulo
- [x] Montar prompt RAG: system prompt + chunks formatados + pergunta do usuário
- [x] Chamar Ollama via Python SDK (`ollama`)
- [x] Extrair e formatar `sources` a partir dos metadados dos chunks
- [x] Tratar caso onde `results` do searcher está vazio (responder que não há memória suficiente)
- [x] Implementar leitura do `.env`
- [x] Tratar erros: persona não existe, Ollama offline, collection vazia
- [x] Documentar uso da tool em `docs/Readme_Tools.md`
- [x] `qa_top_k` configurável via `QA_TOP_K` no `.env` (default: 5)

### Tarefas de Teste
- [x] **Teste 1 — Pergunta com contexto:** resposta no tom da persona, `sources` com URLs reais ✅
- [x] **Teste 2 — Sem contexto relevante:** resposta honesta sem inventar ✅
- [x] **Teste 3 — Ollama offline:** JSON de erro claro ✅
- [x] **Teste 4 — Persona não existe:** JSON de erro ✅

---

## FASE 9 — Testes de Pipeline Completo ✅ Concluída

Pipeline validado end-to-end via `app.py` (Streamlit): URL/arquivo → downloader/uploader/site_analyzer → transcriber → formatter → ingestor → searcher/qa. Retomabilidade de batch validada em produção.

---

## FASE 10 — Validação Final e Documentação Inline ✅ Concluída

Docstrings e module docstrings adicionadas a todas as tools. JSON puro no stdout validado. Logs no stderr. `Readme_Tools.md` atualizado.

---

## FASE 11 — Integração Ollama (Depois)

**Objetivo:** substituir os backends locais por modelos reais quando as tools já estiverem estáveis.

### 11.1 — Dependências Externas (adiadas)
- [X] Verificar se Ollama está instalado: `ollama --version`
  - Se ausente: `winget install Ollama.Ollama`
- [X] Verificar se Ollama está rodando: `ollama list`
- [X] Pull do modelo principal: `ollama pull llama3.1:8b` _(qwen2.5:7b não instalado; usando llama3.1:8b)_
- [X] Pull do modelo de embeddings: `ollama pull nomic-embed-text:latest`
- [X] Confirmar modelos disponíveis: `ollama list`

### 11.2 — Ajustes de Configuração
- [X] Atualizar `.env`:
  ```env
  OLLAMA_BASE_URL=http://localhost:11434
  OLLAMA_MODEL=llama3.1:8b
  OLLAMA_EMBED_MODEL=nomic-embed-text:latest
  EMBEDDING_BACKEND=ollama
  METADATA_BACKEND=ollama
  ```

### 11.3 — Migração de Ferramentas
- [x] `ingestor.py`: usa embeddings `nomic-embed-text` (768-dim) via Ollama ✅
- [x] `searcher.py`: gera embedding de query com `nomic-embed-text` ✅
- [x] `formatter.py`: extrai tags/resumo/tom via `llama3.1:8b` ✅

### 11.4 — Retestes após migração
- [x] Reexecutar testes das fases 7 e 8 com backend Ollama ✅
- [ ] Reexecutar Fase 9 completa e comparar qualidade semântica
- [ ] Ajustar chunk size/top_k após validação de relevância

---

## FASE 12 — App Standalone (`app.py`)

**Objetivo:** Interface standalone para uso por pessoas não técnicas. A usuária escreve em linguagem natural, e o sistema executa o pipeline completo de forma transparente.

**Stack:** Streamlit — roda no navegador local, sem instalação extra para o usuário final.

### Como o Streamlit chama as tools

O Streamlit é um processo Python como qualquer outro — ele pode chamar as tools de duas formas:

**Opção A — Import direto (preferida para performance):**
Importar as funções das tools diretamente no `app.py`. Como as tools já são módulos Python, o Streamlit chama as funções sem abrir subprocessos.
```python
import sys
sys.path.insert(0, "tools")
from downloader import process_batch
from transcriber import transcribe_audio
from ingestor import ingest_file
```

**Opção B — subprocess (fallback, mantém isolamento JSON):**
Chamar cada tool como processo separado, lendo o JSON do stdout — igual ao terminal.
```python
import subprocess, json
result = subprocess.run(
    ["python", "tools/downloader.py", "--url", url, "--persona", persona],
    capture_output=True, text=True
)
data = json.loads(result.stdout)
```

**Feedback visual em tempo real com `st.status`:**
```python
with st.status("Processando...") as status:
    status.update(label="Baixando áudio...")
    # chama downloader
    status.update(label="Transcrevendo com Whisper...")
    # chama transcriber
    status.update(label="Salvando na memória...")
    # chama ingestor
    status.update(label="Pronto!", state="complete")
```

**Atenção — Whisper pode demorar vários minutos:** rodar em thread separada (`threading` + `st.spinner`) para não bloquear a interface. Ollama e Streamlit rodam em paralelo sem conflito (são processos separados).

### Conceito de Interface — 3 abas

**Aba "Ensinar"**
- Campo de texto: "Escreva um comando (ex: Guarda esse áudio na memória do Romano: https://...)"
- Botão "Executar"
- Área de progresso com feedback por etapa: download → transcrição → ingestão
- Feedback final: "Aprendi! X itens memorizados na persona Romano."

**Aba "Perguntar"**
- Seletor de persona (dropdown com personas existentes)
- Campo de texto: "Faça uma pergunta..."
- Botão "Perguntar"
- Área de resposta com o texto gerado pela persona
- Seção expansível "Fontes" com títulos e URLs das referências usadas

**Aba "Memórias"**
- Seletor de persona
- Lista de batches ingeridos: título, data, fonte, status de cada etapa
- Contagem de documentos na collection ChromaDB
- Botão "Ver transcrição" para abrir o `.md` de um item

### Tarefas de Implementação
- [x] Instalar dependência: `pip install streamlit` e adicionar ao `requirements.txt`
- [x] Criar `app.py` na raiz do projeto com estrutura de 3 abas via `st.tabs`
- [x] **Aba Ensinar:**
  - [x] Integrar `intent_parser.py` para interpretar o comando em linguagem natural
  - [x] Executar pipeline em sequência: `downloader → transcriber → formatter → ingestor`
  - [x] Usar `st.status` com update por etapa para feedback visual em tempo real
  - [x] Rodar etapas longas (Whisper) em thread separada para não bloquear a UI (`threading.Thread` + `st.spinner`)
  - [x] Exibir erros com mensagem amigável (sem stack trace para o usuário final)
- [x] **Aba Perguntar:**
  - [x] Popular dropdown com resultado de `persona_manager.py --list`
  - [x] Integrar `qa.py` para gerar a resposta
  - [x] Exibir resposta e fontes de forma expansível
- [x] **Aba Memórias:**
  - [x] Listar batches por persona via `batch_manager`
  - [x] Exibir contagem de docs no ChromaDB por persona
  - [x] Botão para visualizar transcrição de um item
- [x] Criar `run.bat` na raiz para facilitar o start: `streamlit run app.py`
- [x] Tratar primeiro acesso sem personas: guiar o usuário a criar a primeira persona
- [x] Documentar uso em `docs/Readme_Tools.md`

### Tarefas de Teste
- [x] **Teste 1 — Fluxo Ensinar:** URL SoundCloud, pipeline end-to-end com feedback visual ✅
- [x] **Teste 2 — Fluxo Perguntar:** resposta com fontes em popover ✅
- [x] **Teste 3 — Memórias na sidebar:** listagem e contagem de docs ✅
- [x] **Teste 4 — Erro amigável:** mensagens de erro sem stack trace ✅
- [x] **Teste 5 — Primeiro acesso:** guia para criar persona ✅

---

## MELHORIAS PRÉ-FASE 13 — Correções e Aprimoramentos

> Identificadas durante a preparação para a Fase 13. Implementadas antes de qualquer novo recurso.

### M1 — `.gitignore`: adicionar `data/markdown/`
- [x] Adicionar `data/markdown/` ao `.gitignore` para evitar commit acidental de arquivos gerados.

### M2 — `app.py`: loop de formatter e ingestor por item do batch
- [x] Transformar chamada única ao `formatter.py` em loop que itera sobre todos os `items_count` itens do batch, passando `--item-index N` para cada um.
- [x] Integrar indexação (`ingestor.py`) dentro do mesmo loop, por item.
- [x] Acumular `total_chunks` e `fmt_ok` para relatório final. Pipeline não aborta na falha de um item isolado (usa `st.warning`).

### M3 — `batch_manager.py`: adicionar `"format"` ao `DEFAULT_ITEM_TASKS`
- [x] Adicionar `"format": "pending"` ao `DEFAULT_ITEM_TASKS` entre `transcribe` e `chunk`.
- [x] Leitura de `source_type` em `read_batch_item` no formatter (default `"url"` para retrocompatibilidade).

### M4 — `formatter.py`: prompt condicional + args CLI de override
- [x] Separar prompt em `_METADATA_SYSTEM_PROMPT_AUDIO` e `_METADATA_SYSTEM_PROMPT_TEXT`.
- [x] `_extract_metadata_llm` recebe `source_type`; usa prompt TEXT para `text_file`, `pdf_file`, `image_file`.
- [x] `read_batch_item` retorna campo `source_type` do manifest.
- [x] `build_markdown` aceita `notes: str = ""` — se preenchido, adiciona seção `## Contexto do usuário` no markdown.
- [x] Args CLI novos: `--title` (sobrescreve título do batch), `--notes` (contexto extra do usuário), `--extra-tags` (tags adicionais, merged deduplicado com LLM tags).

---

## FASE 13 — `tools/uploader.py` — Upload de Arquivos Locais

**Objetivo:** Permitir que o usuário treine uma persona a partir de arquivos locais (MP3, WAV, TXT, PDF, imagens) além de URLs. O uploader normaliza qualquer entrada para o formato que o pipeline já entende — cria um batch manifest e escreve o `_raw.txt` no lugar certo — sem alterar `formatter.py` nem `ingestor.py`.

**Modelo de visão recomendado:** `llava:7b` via Ollama (usa ~4.5 GB VRAM, ideal para RTX 3070 Ti com 8 GB). Melhor qualidade que `moondream` e cabe confortavelmente na VRAM disponível.

**Roteamento por tipo de arquivo:**

| Entrada | Pré-processamento | Task `transcribe` | Continua para |
| :--- | :--- | :--- | :--- |
| `mp3 / wav / m4a` | nenhum | `pending` → Whisper roda normalmente | formatter → ingestor |
| `txt` | normalizar encoding | copia como `_raw.txt`, marca `skipped` | formatter → ingestor |
| `pdf` | PyMuPDF extrai texto por página | salva como `_raw.txt`, marca `skipped` | formatter → ingestor |
| `image (jpg/png/webp/gif)` | LLaVA descreve + OCR | salva descrição como `_raw.txt`, marca `skipped` | formatter → ingestor |

**Insight de arquitetura:** o `formatter.py` já lê `tool_outputs.transcribe.raw_file` do batch. O uploader apenas cria o batch e escreve o `_raw.txt` — o formatter e o ingestor rodam idênticos a qualquer outro pipeline.

**Livros e documentos grandes — splitting de itens:**

Um PDF de 300 páginas ou um TXT de 400 KB não deve ser um único item de batch: o contexto do LLM explodiria no `formatter.py` e os embeddings perderiam especificidade. A solução é dividir no nível de **item do batch** (não de chunk do ingestor): um livro = um batch com N itens, cada item = uma seção do livro com seu próprio `_raw.txt`, resumo, tags e embedding.

Parâmetros configuráveis via `.env`:
- `PDF_PAGES_PER_SECTION=20` — páginas por item para PDFs grandes
- `TEXT_CHARS_PER_SECTION=12000` — chars por item para TXTs grandes (quebra sempre em boundary de `\n\n`, nunca no meio de uma frase)

---

### Dependências novas

- [x] `requirements.txt`: adicionar `pymupdf`
- [x] `.env`: adicionar `OLLAMA_VISION_MODEL=llava:7b`
- [x] `.env`: adicionar `PDF_PAGES_PER_SECTION=20`
- [x] `.env`: adicionar `TEXT_CHARS_PER_SECTION=12000`
- [x] Documentar na `Readme_Tools.md`: `ollama pull llava:7b`

---

### Tarefas de Implementação

#### batch_manager.py — suporte a `source_type`
- [x] Campo `source_type` no manifest: `"url"` | `"audio_file"` | `"text_file"` | `"pdf_file"` | `"image_file"`. Compatível com manifests antigos (default `"url"`).

#### formatter.py — overrides de metadados via CLI
- [x] `--title`, `--notes`, `--extra-tags` implementados e funcionando.

#### tools/uploader.py — implementação principal
- [x] Criar `tools/uploader.py` com CLI: `--file <caminho> --persona <nome> [--type auto]`
- [x] `detect_file_type(path) -> str` — detecta por extensão + magic bytes (primeiros 8 bytes do arquivo), não só extensão. Retorna: `"audio"` | `"text"` | `"pdf"` | `"image"` | `"unsupported"`
- [x] `route_audio(path, batch_id, persona, cfg)` — cria batch com `source_type: "audio_file"`, `downloaded_file = path`, deixa `transcribe: pending`. Retorna `needs_transcription: True`
- [x] `route_text(path, batch_id, persona, cfg)` — detecta encoding (tentar UTF-8, fallback latin-1), lê conteúdo, aplica splitting se `len > TEXT_CHARS_PER_SECTION` (quebra em `\n\n`), cria um item de batch por seção. Cada item: salva `_raw.txt` em `data/raw/<persona>/<batch_id>/`, atualiza `tool_outputs.transcribe.raw_file`, marca `transcribe: skipped`
- [x] `route_pdf(path, batch_id, persona, cfg)` — PyMuPDF: extrai texto página a página. Se `total_pages <= PDF_PAGES_PER_SECTION`: um item único. Se `total_pages > PDF_PAGES_PER_SECTION`: divide em grupos de `PDF_PAGES_PER_SECTION` páginas, cada grupo = um item. Título de cada item: `"{titulo_base} — Págs. {start}–{end}"`. Extrai `title` dos metadados PDF (se disponível) como título base. Salva `_raw.txt` por item com separador `\n\n--- Página N ---\n\n` entre páginas
- [x] `route_image(path, batch_id, persona, cfg)` — chama `llava:7b` via Ollama com prompt: *"Descreva esta imagem em detalhes. Se houver texto visível, transcreva-o integralmente na língua original. Inclua todo contexto visual relevante."* Salva resposta como `_raw.txt`. Cria um item único no batch com `source_type: "image_file"`, `transcribe: skipped`
- [x] Saída JSON com `status`, `batch_id`, `source_type`, `total_items`, `needs_transcription`, `persona`
- [x] Tratar erros: arquivo não encontrado, tipo não suportado, PDF corrompido, Ollama offline

#### app.py — integração do uploader
- [x] `st.file_uploader` na sidebar com múltiplos arquivos, tipos: `mp3, wav, m4a, txt, pdf, jpg, jpeg, png, webp, gif`
- [x] Arquivo salvo em diretório temporário seguro (`tempfile.mkdtemp()`), deletado ao finalizar (bloco `finally`)
- [x] Para cada arquivo: chamar `uploader.py`, verificar `needs_transcription` na resposta
- [x] Se `needs_transcription: True`: seguir pipeline normal com `run_tool_streaming` para Whisper
- [x] Se `needs_transcription: False`: pular etapa Whisper, ir direto para formatter
- [x] Para N arquivos: processar em sequência (um batch por arquivo)
- [ ] O pre-flight (Fase 14) roda antes do `uploader.py` — ver integração na Fase 14

---

### Tarefas de Teste

- [x] **Teste 1 — Upload MP3:** pipeline completo, batch com tasks `done` ✅
- [x] **Teste 2 — Upload TXT:** `transcribe: skipped`, formatter + ingestor OK ✅
- [x] **Teste 3 — Upload PDF:** texto extraído, item único, metadata do PDF como título ✅
- [x] **Teste 4 — Upload imagem:** LLaVA gera `_raw.txt` com descrição/OCR ✅

---

## FASE 14 — Confirmação Contextual ✅ Absorvida pelo `app.py`

Implementada diretamente no chat: preview do conteúdo + botões ✅/❌ antes de qualquer ingesta. `preflight.py` como CLI separado não é necessário na arquitetura atual.

---

---

## FASE 15 — `tools/site_analyzer.py` ✅ Implementada

**Objetivo:** Scraping de sites via browser headless (Playwright) + visão (Ollama LLaVA). O texto é extraído prioritariamente do **DOM** (`document.body.innerText`), não por OCR. O LLaVA é usado apenas para `description` (contexto visual) e `relevant_links` (links para seguir).

**Decisões de implementação:**
- **DOM como fonte primária:** `document.body.innerText` é mais completo e confiável que OCR via LLaVA.
- **Goto cascade:** `domcontentloaded`(20s) → `load`(30s) → `commit`(15s). **Nunca `networkidle`** (sites reais jamais param de carregar trackers/analytics).
- **Retry de DOM:** se DOM < 100 chars após goto, aguarda 2s (sites JS-heavy) e tenta novamente.
- **Timeout Ollama 20s:** `ThreadPoolExecutor` com timeout; em caso de `TimeoutError`, reinicia Ollama (`taskkill /F /IM ollama.exe` + `ollama serve`) e continua.
- **Viewport:** mobile 390x844 (iPhone UA) por padrão; `--no-mobile` ativa modo desktop.
- **Screenshots:** JPEG comprimido, máx. 1024px, enviado como base64 ao Ollama.

**Dependências:**
- `playwright` — automação de browser headless (Chromium)
- `Pillow` — processamento de imagens (já instalado via requirements)
- `ollama` (SDK Python) — envio de screenshot ao LLaVA
- Setup único pós-instalação: `playwright install chromium`

**Source type no batch manifest:** `"website"`

---

### Especificação CLI

```
python tools/site_analyzer.py --url <URL> --persona <name> [opções]
```

| Argumento | Default | Descrição |
|---|---|---|
| `--url` | obrigatório | URL alvo |
| `--persona` | obrigatório | Nome da persona |
| `--max-scrolls` | 5 | Máximo de scrolls por página |
| `--max-clicks` | 3 | Máximo de links relevantes para clicar |
| `--max-depth` | 2 | Profundidade máxima de navegação |
| `--title` | (extraído da página) | Título do batch item |

**Saída (sucesso):**
```json
{
  "status": "done",
  "batch_id": "20260427_152355",
  "source_type": "website",
  "total_items": 1,
  "needs_transcription": false,
  "persona": "romano",
  "batch_file": "data/batches/romano/batch_20260427_152355.md"
}
```

**Saída (erro):**
```json
{"error": "mensagem de erro", "step": "site_analyzer"}
```

---

### Checklist de Implementação

- [x] Instalar dependências: `pip install playwright Pillow` + `playwright install chromium`
- [x] Criar `tools/site_analyzer.py` com todas as funções acima
- [x] Implementar goto cascade (`domcontentloaded` → `load` → `commit`)
- [x] Implementar extração de DOM text (`document.body.innerText`) como fonte primária
- [x] Implementar `screenshot_to_base64()` com compressão JPEG (máx 1024px)
- [x] Implementar `analyze_screenshot()` — envia ao LLaVA via ollama SDK, parse JSON, fallback para texto bruto
- [x] Implementar `crawl_page()` — loop de scroll + DOM + screenshots + acumulação de sections
- [x] Implementar detecção de fim de página (comparar `scrollY` antes e depois do scroll)
- [x] Implementar navegação recursiva para links relevantes (respeitando max_clicks e max_depth)
- [x] Implementar timeout 20s no Ollama + restart automático (`_restart_ollama()`)
- [x] Implementar `compile_content()` — concatena sections com separadores
- [x] Implementar `create_batch_manifest()` — mesmo padrão do uploader.py
- [x] Garantir `tool_outputs.transcribe.raw_file` no item do batch
- [x] Garantir saída JSON idêntica ao uploader.py
- [x] Tratar erros: URL inválida, Playwright falha, LLaVA offline, JSON parse error

### Tarefas de Teste

- [x] **Teste 1 — Site simples:** `python tools/site_analyzer.py --url https://www.irmaoromano.org.br/ --persona romano` → JSON com `status: done`
- [x] **Teste 2 — Verificar raw:** `data/raw/romano/<batch_id>/<slug>_dom.txt` existe e tem conteúdo
- [x] **Teste 3 — Verificar batch manifest:** `source_type: website`, `transcribe: skipped`, `raw_file` apontado ✅
- [x] **Teste 4 — Pipeline completo:** formatter + ingestor sobre batch de site ✅
- [x] **Teste 5 — Site de notícias Gov.br:** DOM extraído sem banner de cookies (dismiss automático) ✅
- [x] **Teste 6 — LLaVA timeout:** reinicia Ollama automaticamente, continua sem crash ✅

---

## Resumo de Dependências entre Tools

```
persona_manager.py  ← (nenhuma — deve ser executado primeiro)
       │
       ▼
downloader.py  ←── playlist_extractor.py (gera o manifesto)
       │
       ▼
transcriber.py
       │
       ▼
formatter.py  (tags/resumo via llama3.1:8b)
       │
       ▼
ingestor.py
       │
       ▼
searcher.py  ←── (ponto de verificação final do pipeline)

intent_parser.py  ←── LLM na ENTRADA (interpreta linguagem natural do usuário)
       │
       ├── action: teach         →  downloader | site_analyzer | uploader → transcriber → formatter → ingestor
       ├── action: ask           →  qa.py → searcher.py → Ollama LLM
       ├── action: confirm/reject →  confirma ou cancela action pendente no app
       └── action: create_persona →  persona_manager.py --create

uploader.py  ←── entrada alternativa (arquivos locais: mp3/txt/pdf/image)
       ├── audio  → transcriber (Whisper) → formatter → ingestor
       ├── txt    → _raw.txt direto → formatter → ingestor
       ├── pdf    → PyMuPDF → N itens de batch → formatter → ingestor (por item)
       └── image  → LLaVA (llava:7b) → _raw.txt → formatter → ingestor

site_analyzer.py  ←── entrada alternativa (URLs de websites)
       ├── Playwright → DOM text + screenshots → _dom.txt
       └── Ollama LLaVA → description + relevant_links
               ▼
          formatter → ingestor

app.py (Streamlit — chat único, sem abas)
       ├── intent_parser.py  (classifica mensagem do usuário)
       ├── downloader.py / site_analyzer.py / uploader.py  (fontes de conteúdo)
       ├── confirmação contextual (preview + botões no chat)
       ├── qa.py             (perguntas → RAG)
       └── persona_manager.py (criar persona via chat)
```

---

## Status Geral

| Fase | Tool | Status |
| :--- | :--- | :---: |
| 0 | Ambiente e configuração | ✅ Concluída |
| 1 | `persona_manager.py` | ✅ Concluída |
| 2 | `downloader.py` | ✅ Concluída |
| 3 | `transcriber.py` | ✅ Concluída |
| 4 | `playlist_extractor.py` | ✅ Concluída |
| 5 | `metadata_analyzer.py` | 🚫 Cancelada — absorvida pelo `formatter.py` |
| 5.5 | `intent_parser.py` | ✅ Concluída |
| 6 | `formatter.py` | ✅ Concluída |
| 7 | `ingestor.py` | ✅ Concluída |
| 8 | `searcher.py` | ✅ Concluída |
| 8.5 | `qa.py` | ✅ Concluída |
| 9 | Pipeline completo | ✅ Concluída |
| 10 | Validação final | ✅ Concluída |
| 11 | Integração Ollama | ✅ Concluída |
| 12 | App Standalone (Streamlit) | ✅ Concluída |
| 13 | `uploader.py` — Upload de Arquivos Locais | ✅ Concluída |
| 14 | `preflight.py` — Confirmação Contextual | ✅ Absorvida pelo `app.py` (chat confirm/reject) |
| 15 | `site_analyzer.py` — Scraping via browser + visão | ✅ Concluída |
| 16 | Chat UI refactor + `create_persona` + `--description` | ✅ Concluída |
| 17 | UI fixes + tema Retro + Google→DuckDuckGo | ✅ Concluída |
| Final | Empacotamento e Distribuição | ⬜ Pendente (fase futura) |

---

## FASE 16 — Chat UI Refactor + `create_persona` + `--description` ✅ Concluída

### 16.1 — `app.py`: Chat Único (sem abas)
- [x] Reescrever `app.py` como chat único usando `st.chat_message` (sem abas Ensinar/Perguntar/Memórias)
- [x] `st.session_state`: `chat_history`, `pending_action`, `active_persona`, `pipeline_running`
- [x] Confirmação obrigatória antes de ingestar: preview do conteúdo + botões ✅/❌ no chat
- [x] Logs de stderr de subprocessos visíveis no terminal do Streamlit
- [x] Seletor de persona na sidebar + file uploader + expander "🧠 Memórias"

### 16.2 — `intent_parser.py`: Actions `confirm`, `reject`, `create_persona`
- [x] Adicionar `CONFIRM_KEYWORDS` regex (sim/ok/pode/confirma/...)
- [x] Adicionar `REJECT_KEYWORDS` regex (não/cancela/desiste/...)
- [x] Adicionar `CREATE_PERSONA_KEYWORDS` regex (cria/nova/adiciona + persona/assistente/agente)
- [x] Atualizar `SYSTEM_PROMPT` com as novas actions e formato de saída
- [x] `heuristic_parse()`: detectar confirm/reject pela primeira palavra; detectar create_persona e extrair slug + description
- [x] `_validate_llm_result()`: tratar `create_persona`, garantir campos `name` e `description`
- [x] Testado: "cria uma nova persona PROADI-SUSi" → `{"action":"create_persona","name":"proadi-susi","description":"..."}`

### 16.3 — `persona_manager.py`: Flag `--description`
- [x] `persona_template(name, created, description)`: se `description` fornecida, usa como System Prompt; senão usa texto padrão
- [x] `create_persona(root, cfg, name, description)`: passa `description` para `persona_template()`
- [x] `parse_args()`: adicionar `--description TEXTO` (opcional)
- [x] `main()`: passar `args.description` para `create_persona()`

### 16.4 — `app.py`: Handler `create_persona`
- [x] Normalizar slug (remove acentos via `unicodedata.normalize`, lowercase, regex `[^a-z0-9_-]+`)
- [x] Validar slug não vazio e não é palavra genérica
- [x] Chamar `persona_manager.py --create <slug> --description <desc>` via `run_tool()`
- [x] Ativar nova persona como `st.session_state.active_persona`
- [x] Confirmar no chat com instruções de uso

---

## FASE 18 — Melhorias de Raciocínio e Memória ✅ Concluída

### 18.1 — `tools/reasoner.py`: loop ReAct multi-step
- [x] Loop ReAct (Reason + Act) com até 5 iterações
- [x] Busca inicial automática com a pergunta original
- [x] LLM decide: `search` (busca mais contexto) ou `answer` (resposta final)
- [x] Proteção contra queries duplicadas, fallback `_force_answer` ao atingir MAX_STEPS
- [x] `app.py`: intent `ask` usa `reasoner.py` em vez de `qa.py` diretamente
- [x] Hint de raciocínio no chat: mostra iterações e queries usadas

### 18.2 — `intent_parser.py`: intent `summarize_memory`
- [x] `SUMMARIZE_KEYWORDS` regex ("o que vc guardou", "o que foi salvo", etc.)
- [x] Heurística: extrai `subject` via regex `sobre <X>`
- [x] LLM: `summarize_memory` com campos `persona` e `subject`
- [x] `_validate_llm_result`: valida e normaliza campos

### 18.3 — `tools/memory_browser.py`: browse de memória em markdown
- [x] Busca exata + fuzzy token em arquivos `.md` da persona
- [x] `--summarize`: usa LLM (Ollama) para sumarizar matches, fallback para `basic_summary`
- [x] Cross-persona: `--persona all` busca em todas as personas
- [x] `app.py`: intent `summarize_memory` e fallback `ask` com keywords de "guardado"

### 18.4 — `site_analyzer.py`: dismiss de banner de cookies
- [x] `dismiss_cookie_banner()`: seletores CSS de frameworks comuns + busca por texto do botão
- [x] Preferência por rejeitar (menos coleta de dados), aceitar como fallback
- [x] Chamado automaticamente após carregamento da página, antes de DOM/screenshots

### 18.5 — `web_searcher.py`: migração para `ddgs`
- [x] Desinstalar `duckduckgo_search`, instalar `ddgs>=9.0`
- [x] Atualizar import e mensagem de erro

### 18.6 — `qa.py`: `qa_top_k` via `.env`
- [x] `QA_TOP_K` lido do `.env` (default: 5)
- [x] `--top-k` CLI agora usa `QA_TOP_K` quando omitido

### 18.7 — `app.py`: popover de fontes + memory_context
- [x] `chat_add()` aceita `sources` → popover "📄 Ver N trecho(s)" por mensagem
- [x] `memory_context` no `session_state`: rastreia `persona`, `subject`, `batch_id`, `last_action` entre turnos
- [x] Default persona: `proadi-susi` quando nenhuma está selecionada

---

## FASE 19 — `tools/lobotomizer.py` ✅ Concluída

**Objetivo:** Permitir apagar partes da memória ou toda a memória de uma persona, com prévia do que será apagado e confirmação do usuário antes da deleção efetiva.

### Especificação

- Argumentos CLI:
  - `--persona <nome>` — persona alvo (obrigatório)
  - `--query <texto>` — apagar apenas docs relacionados ao assunto (opcional; sem query = apagar tudo)
  - `--dry-run` — preview sem apagar (padrão implícito)
  - `--confirm` — executa a deleção efetiva
- Processo:
  1. Conecta ao ChromaDB da persona
  2. Se `--query`: busca semântica para encontrar docs relacionados; senão lista todos os docs
  3. `--dry-run`: retorna lista de docs que seriam apagados (título, source_url, contagem de chunks)
  4. `--confirm`: remove chunks do ChromaDB + arquivo `.md` associado (via frontmatter `id`)
- Saída JSON:
  - Dry-run: `{"status":"preview","persona":"...","scope":"all|partial","docs":[...],"total_docs":N,"total_chunks":N}`
  - Done: `{"status":"done","persona":"...","deleted_docs":N,"deleted_chunks":N}`

### Fluxo no app.py

```
Usuário: "apaga a memória do Romano" / "esquece o que você guardou sobre X"
  → intent_parser retorna {"action":"lobotomize","persona":"romano","query":"X ou vazio"}
  → app chama lobotomizer --dry-run → mostra docs + chunks que serão apagados
  → app exibe card de confirmação com lista de documentos
  → Usuário confirma → app chama lobotomizer --confirm → feedback de deleção
```

### Tarefas de Implementação

#### tools/lobotomizer.py
- [x] Criar `tools/lobotomizer.py` com args `--persona`, `--query`, `--dry-run`, `--confirm`
- [x] `list_docs_in_collection()`: lista docs únicos com título, source_url, chunk count
- [x] `find_docs_by_query()`: busca semântica (Ollama embed) com fallback textual
- [x] `delete_doc_from_collection()`: remove todos os chunks de um `doc_id` via ChromaDB
- [x] `delete_markdown_file()`: remove o `.md` associado (busca pelo frontmatter `id`)
- [x] Dry-run por padrão; `--confirm` para deletar de fato
- [x] Tratar: collection inexistente, Ollama offline, 0 docs encontrados

#### intent_parser.py
- [x] Adicionar `LOBOTOMIZE_KEYWORDS` regex (apaga/delete/remove/limpa/zera/lobotomiza + memória/tudo)
- [x] Heurística: extrair `query` via regex `sobre <X>`
- [x] Adicionar `lobotomize` ao `SYSTEM_PROMPT` com formato `{"action":"lobotomize","persona":"...","query":"..."}`
- [x] Adicionar `lobotomize` ao `_validate_llm_result`

#### app.py

---

## FASE 20 — Universal Agentic Pipeline ✅ Concluída

**Objetivo:** Transformar o Firekeeper em um agente universal com planejamento automático, estado de planos persistido e suporte a fontes heterogêneas.

### Arquitetura

```
user_input
  → intent_parser (enriquecido: requires_plan, detected_sources, goal, entities)
  → [se requires_plan=True] meta_planner.initial_plan() → plan_store.save_plan()
  → executor.execute_plan() com reflect hook ReAct
  → [se reflect → ask] plan.state = standby → aguarda input do usuário
  → [user envia fontes] source_classifier → meta_planner.resume_plan()
  → [se tool não existe] coder.generate_tool() → sandbox
```

### Novos arquivos criados

#### `tools/source_classifier.py` ✅
- Detecta tipo de cada fonte: pdf, audio_file, video_file, text_file, image, archive, youtube, soundcloud, youtube_playlist, soundcloud_playlist, webpage, context_note
- Extrai URLs embutidas em texto livre
- Gera `pipeline_hint[]` por tipo (ex: audio → transcriber+formatter+interpreter+ingestor)
- `classify_sources(files, urls, text)` → `list[{type, source, pipeline_hint, ...}]`
- CLI: `--files`, `--urls`, `--text`

#### `tools/plan_store.py` ✅
- CRUD de planos em `data/plans/<persona>/<plan_id>.yaml`
- Estados: `planning | running | standby | resuming | done | error`
- Funções: `save_plan()`, `load_plan()`, `list_plans()`, `update_plan_state()`, `delete_plan()`, `get_plan_history()`
- CLI: `--action save|load|list|update|delete|history`

#### `tools/coder.py` ✅
- Gera sandbox tools via LLM (Plan-then-Code pattern)
- Fase 1 (Spec): LLM planeja assinatura/algoritmo em JSON
- Fase 2 (Code): LLM gera código seguindo GUIDELINES.md
- Fase 3 (Validate): `ast.parse()` + verifica TOOL_META, `emit()`, sem subprocess/eval/exec
- Salva em `tools/sandbox/<name>.py` com status `approved=False`
- CLI: `--name`, `--description`, `--inputs`, `--outputs`, `--logic`

#### `tools/meta_planner.py` ✅
- Planejador universal Plan-and-Solve+ com reflect loop ReAct
- `initial_plan(goal, persona, context, catalog, cfg)` → plano com steps e estado
- `reflect(step_result, remaining, goal, cfg)` → `{action: continue|inject|ask|done}`
- `resume_plan(plan_id, persona, sources, context_note, cfg)` → injeta steps de ingestão
- Persiste planos via `plan_store.save_plan()`
- CLI: `--goal --persona` (novo plano) | `--resume --plan-id --sources-json` (retomada)

#### `tools/sandbox/GUIDELINES.md` ✅
- Regras estritas para geração de sandbox tools pelo coder LLM
- 1 arquivo = 1 função pública; TOOL_META obrigatório; argparse + JSON stdout; max 150 linhas

### Modificações em arquivos existentes

#### `tools/intent_parser.py` 🔄 Enriquecido
- Novos campos em todo output: `goal`, `entities`, `context`, `constraints`, `requires_plan`, `plan_id_to_resume`, `detected_sources`
- `requires_plan=True` para teach, search_web, summarize_memory, ask complexo (>40 palavras, múltiplos ?, ou com URLs)
- `plan_id_to_resume` preenchido quando mensagem menciona um ID de plano explicitamente
- `PLAN_RESUME_PATTERN` regex para detectar retomada de plano em standby

#### `app.py` 🔄 UI Overhauled
- Novos session_state: `use_planner`, `active_plan_id`, `open_plans{}`, `execution_panel_steps[]`, `standby_uploads[]`
- Layout `st.columns([2, 1])`: chat à esquerda, painel de execução à direita
- Seletor de contexto de plano (selectbox) no topo da coluna de chat
- Banner de standby quando plano ativo está em estado `standby`
- `st.file_uploader` condicional dentro do col_chat quando em standby
- Roteamento: `requires_plan=True` → `meta_planner.initial_plan()`, standby → `meta_planner.resume_plan()`
- Checkbox `use_planner` no painel direito para ligar/desligar meta_planner

### TODO
- [ ] Integrar `executor.execute_plan()` com reflect hook do meta_planner (atualmente apenas planos são criados, não executados automaticamente)
- [ ] Implementar `coder.py` approval flow no app.py (mostrar código gerado antes de aprovar)
- [ ] Persistência de `open_plans` entre sessões (carregar do `plan_store.list_plans()` no startup)
- [ ] `source_classifier` para arquivos reais (upload via standby_uploader → salvar em temp dir → classificar)
- [ ] Testes unitários para `source_classifier`, `plan_store`, `meta_planner`

---

## FASE 21 — Plan Execution Integration ✅ Concluída

**Objetivo:** Conectar `meta_planner` com `executor` para que planos sejam automaticamente executados step-by-step com o loop ReAct (reflect após cada step).

### Modificações

#### `tools/executor.py`
- [x] `_enrich_meta_context(context, tool_name, result)`: atualiza contexto acumulado com outputs de cada tool (batch_id, downloaded_file, md_file, raw_file, classified_sources, generated_tool_file)
- [x] `execute_meta_plan(plan_id, persona, cfg, progress_cb, dry_run)`: executa plano do meta_planner com reflect loop ReAct
  - Carrega plano via `plan_store.load_plan()`
  - Filtra steps pendentes (não done/skipped)
  - Marca plano como `running` via `plan_store.update_plan_state()`
  - Por step: `_run_tool()` → `_enrich_meta_context()` → `meta_planner.reflect()`
  - Reflect actions: `continue` (próximo step), `inject` (insere novos steps), `ask` → state=standby, `done` → state=done
  - Persiste status de cada step via `update_plan_state(step_index=..., step_status=...)`
  - Suporte a `dry_run=True` para simulação
- [x] CLI: `--plan-id <id>` (novo modo, exclusivo de `--plan` e `--batch-id`)

#### `app.py`
- [x] **Startup plan loading**: ao iniciar, carrega planos ativos (não done/error) do `plan_store.list_plans()` para a persona ativa e popula `open_plans`; auto-seleciona o mais recente como `active_plan_id`
- [x] **Auto-execução**: após `meta_planner.initial_plan()`, se `state=running` e sem `clarifications_needed`, chama `executor.py --plan-id` automaticamente via `run_tool()`
- [x] **Resultado de execução**: exibe mensagem de conclusão, pausamento (standby + pergunta) ou erro; atualiza `open_plans[plan_id].state`

- [x] Adicionar `_do_lobotomize(pending)` (chama lobotomizer `--confirm`)
- [x] Adicionar `"_pending_lobotomize": None` em `_DEFAULTS`
- [x] Handler `_pending_lobotomize` no topo (mesmo padrão de `_pending_ingest`)
- [x] Card de confirmação: mostrar lista de docs com título/chunks quando `type == "lobotomize"`
- [x] Confirm via chat input: redirecionar para `_pending_lobotomize` quando tipo é `lobotomize`
- [x] Handler da action `lobotomize`: chama dry-run, monta preview, seta `pending_action`

### Tarefas de Teste
- [x] **Teste 1 — Dry-run:** `lobotomizer.py --persona romano --dry-run` → JSON com 3 docs, 109 chunks ✅
- [ ] **Teste 2 — Apagar tudo:** "apaga a memória do Romano" → preview com todos os docs, confirmação apaga tudo
- [ ] **Teste 3 — Apagar parcial:** "esquece o que você guardou sobre caridade" → preview filtra docs relacionados
- [ ] **Teste 4 — Cancelar:** usuário diz "não" → nada é apagado
- [ ] **Teste 5 — Persona sem memória:** preview informa 0 documentos encontrados

**Objetivo:** Permitir apagar partes da memória ou toda a memória de uma persona, com prévia do que será apagado e confirmação do usuário antes da deleção efetiva.

### Especificação

- Argumentos CLI:
  - `--persona <nome>` — persona alvo (obrigatório)
  - `--query <texto>` — apagar apenas docs relacionados ao assunto (opcional; sem query = apagar tudo)
  - `--dry-run` — preview sem apagar (padrão implícito)
  - `--confirm` — executa a deleção efetiva
- Processo:
  1. Conecta ao ChromaDB da persona
  2. Se `--query`: busca semântica para encontrar docs relacionados; senão lista todos os docs
  3. `--dry-run`: retorna lista de docs que seriam apagados (título, source_url, contagem de chunks)
  4. `--confirm`: remove chunks do ChromaDB + arquivo `.md` associado (via frontmatter `id`)
- Saída JSON:
  - Dry-run: `{"status":"preview","persona":"...","scope":"all|partial","docs":[...],"total_docs":N,"total_chunks":N}`
  - Done: `{"status":"done","persona":"...","deleted_docs":N,"deleted_chunks":N}`

### Fluxo no app.py

```
Usuário: "apaga a memória do Romano" / "esquece o que você guardou sobre X"
  → intent_parser retorna {"action":"lobotomize","persona":"romano","query":"X ou vazio"}
  → app chama lobotomizer --dry-run → mostra docs + chunks que serão apagados
  → app exibe card de confirmação com lista de documentos
  → Usuário confirma → app chama lobotomizer --confirm → feedback de deleção
```

### Tarefas de Implementação

#### tools/lobotomizer.py
- [ ] Criar `tools/lobotomizer.py` com args `--persona`, `--query`, `--dry-run`, `--confirm`
- [ ] `list_docs_in_collection()`: lista docs únicos com título, source_url, chunk count
- [ ] `find_docs_by_query()`: busca semântica (Ollama embed) com fallback textual
- [ ] `delete_doc_from_collection()`: remove todos os chunks de um `doc_id` via ChromaDB
- [ ] `delete_markdown_file()`: remove o `.md` associado (busca pelo frontmatter `id`)
- [ ] Dry-run por padrão; `--confirm` para deletar de fato
- [ ] Tratar: collection inexistente, Ollama offline, 0 docs encontrados

#### intent_parser.py
- [ ] Adicionar `LOBOTOMIZE_KEYWORDS` regex (apaga/delete/remove/limpa/zera/lobotomiza + memória/tudo)
- [ ] Heurística: extrair `query` via regex `sobre <X>`
- [ ] Adicionar `lobotomize` ao `SYSTEM_PROMPT` com formato `{"action":"lobotomize","persona":"...","query":"..."}`
- [ ] Adicionar `lobotomize` ao `_validate_llm_result`

#### app.py
- [ ] Adicionar `_do_lobotomize(pending)` (chama lobotomizer `--confirm`)
- [ ] Adicionar `"_pending_lobotomize": None` em `_DEFAULTS`
- [ ] Handler `_pending_lobotomize` no topo (mesmo padrão de `_pending_ingest`)
- [ ] Card de confirmação: mostrar lista de docs com título/chunks quando `type == "lobotomize"`
- [ ] Confirm via chat input: redirecionar para `_pending_lobotomize` quando tipo é `lobotomize`
- [ ] Handler da action `lobotomize`: chama dry-run, monta preview, seta `pending_action`

### Tarefas de Teste
- [ ] **Teste 1 — Apagar tudo:** "apaga a memória do Romano" → preview com todos os docs, confirmação apaga tudo ✅
- [ ] **Teste 2 — Apagar parcial:** "esquece o que você guardou sobre caridade" → preview filtra docs relacionados
- [ ] **Teste 3 — Cancelar:** usuário diz "não" → nada é apagado
- [ ] **Teste 4 — Persona sem memória:** preview informa 0 documentos encontrados
- [ ] **Teste 5 — Verificação pós-deleção:** `searcher.py` confirma que os chunks foram removidos

---

## FASE 20 — Tuning de Embeddings ✅ Concluída

### 20.1 — Modelo: `qwen3-embedding` (substituiu `nomic-embed-text`)
- [x] Trocar `OLLAMA_EMBED_MODEL=qwen3-embedding:latest` no `.env`
- [x] Atualizar defaults em `ingestor.py`, `searcher.py`, `reasoner.py`, `lobotomizer.py`
- [x] Modelo já instalado: `ollama pull qwen3-embedding` (confirmado disponível)
- [ ] **Re-ingestão obrigatória** de todos os docs existentes (índice incompatível com modelo anterior)

### 20.2 — Chunk size ajustado para transcrições PT-BR
- [x] `CHUNK_SIZE=800`, `CHUNK_OVERLAP=120` (era 1500/150)
- [x] `AUDIO_CHUNK_SIZE=700`, `AUDIO_CHUNK_OVERLAP=150` — modo especial para áudio
- [x] `ingestor.py`: detecta automaticamente transcri\u00e7\u00f5es de áudio (baixa densidade de `\n\n`) e usa `chunk_audio_text()` (por sentença, com overlap maior)

### 20.3 — Threshold de relevância no `searcher.py`
- [x] `SEARCH_DISTANCE_THRESHOLD=0.55` no `.env`
- [x] Chunks com `distance > threshold` são descartados (log no stderr)
- [x] Campo `distance` adicionado ao JSON de resultado

### 20.4 — `top_k` dinâmico por nível de detalhe
- [x] `QA_TOP_K=10` (normal), `QA_TOP_K_DETAILED=12` (detalhado) no `.env`
- [x] `intent_parser.py`: `DETAIL_KEYWORDS` regex → `detail_level: "normal"|"detailed"` no JSON de `ask`
- [x] `reasoner.py`: recebe `detail_level`, usa `top_k_detailed` e `MAX_CONTEXT_CHARS * 2` quando `detailed`
- [x] `app.py`: passa `detail_level` ao `reason()`

### Exemplos de uso
- `"O que o Romano sabe sobre caridade?"` → resposta normal (top_k=10)
- `"Me dá mais detalhes sobre o que o Romano fala sobre caridade"` → resposta detalhada (top_k=12, contexto 2x maior)
- `"Explica com exemplos o que o Romano ensina sobre mediunidade"` → idem

---

## FASE 21 — Botão Parar + Busca Web com Profundidade ✅ Concluída

### 21.1 — Botão "⏹ Parar" no Streamlit
- [x] `stop_requested` adicionado ao `_DEFAULTS` do session_state
- [x] Botão "⏹ Parar" sempre visível no sidebar (desabilita `pending_action` imediatamente)
- [x] Check após `intent_parser` — se o usuário clicou Parar durante a interpretação, ação é cancelada antes de iniciar
- **Limitação conhecida**: não interrompe mid-stream de subprocessos bloqueantes (crawl ativo); age entre operações

### 21.2 — Profundidade de busca na web (`depth`)
**intent_parser.py:**
- [x] `DEPTH_KEYWORDS_WEB` regex detecta: superficial/rápido → `"superficial"`, detalhada/profunda/aprofundada → `"detalhada"`, demais → `"normal"`
- [x] `_web_depth(message)` helper
- [x] `search_web` JSON agora inclui `"depth": "superficial|normal|detalhada"`
- [x] SYSTEM_PROMPT e heurística atualizados

**web_searcher.py:**
- [x] `--depth superficial|normal|detalhada` adicionado ao CLI
- [x] Modo `superficial`: sem Playwright, apenas snippets DDG — resultado em ~3s (ideal para triagem)
- [x] Modo `normal`: comportamento anterior (DDG + Playwright, 5 resultados)
- [x] Modo `detalhada`: DDG + Playwright (8 resultados) + LLM sugere 2 consultas complementares → crawl adicional (3 por consulta) → batch unificado

**app.py:**
- [x] `depth` extraído do intent e passado ao `web_searcher.py`
- [x] `max-results` ajustado por depth: superficial=10, normal=5, detalhada=8
- [x] Label informativo no chat mostra o modo ativo

### Exemplos de uso
- `"pesquisa superficial sobre PROADI-SUS na web"` → só snippets DDG, ~3s
- `"busca sobre Ana Estela Haddad na web para proadi-susi"` → modo normal (~60s)
- `"pesquisa detalhada sobre gestão hospitalar SUS"` → iterativa: busca inicial + LLM sugere 2 queries complementares + crawl adicional (~5min)

---

## FASE 22 — Correções de Retrieval e UX ✅ Concluída

### 22.1 — Threshold e embedding corrigidos para qwen3-embedding

**Problema:** Após migrar de `nomic-embed-text` (768 dim) para `qwen3-embedding` (4096 dim), o threshold `SEARCH_DISTANCE_THRESHOLD=0.55` rejeitava todos os resultados (distâncias L2 típicas: 0.7–1.5 para bons matches).

**Correções:**
- [x] `SEARCH_DISTANCE_THRESHOLD=1.2` no `.env` (era 0.55)
- [x] `EMBED_QUERY_INSTRUCTION` adicionado ao `.env` — prefixo assimétrico obrigatório para queries com qwen3-embedding:
  ```
  Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: 
  ```
- [x] `tools/searcher.py` — `embed_query()` aplica o prefixo e loga `embedding dim=N`
- [x] `tools/searcher.py` — threshold padrão atualizado para 1.2; chunks descartados são logados

### 22.2 — Reasoner: queries não contaminadas pela persona

**Problema:** `_REACT_USER_TEMPLATE` incluía `{persona_prompt}` sem orientação → LLM acrescentava contexto da persona às queries (ex: "Ana Estela Haddad PROADI-SUS Banco de Imagens").

**Correções:**
- [x] `_REACT_SYSTEM` ganhou seção **REGRAS CRÍTICAS PARA BUSCAS**: queries curtas (2–5 palavras), usar apenas termos da pergunta, não repetir query igual
- [x] `_REACT_USER_TEMPLATE` move `{persona_prompt}` para seção explícita "use APENAS para formular a resposta final, NÃO para criar queries"

### 22.3 — Preview do card de confirmação em subdirs

**Problema:** `web_searcher.py` salva arquivos em `data/raw/{persona}/{batch_id}/item_NN/*.txt`, mas `load_batch_preview()` buscava apenas em `raw_dir/*.txt` (sem recursão).

**Correção:**
- [x] `app.py` — `load_batch_preview()` usa `raw_dir.rglob(pattern)` para buscar em todos os subdirs
- [x] Filtro `len(text) > 30` para ignorar arquivos vazios/curtos

### 22.4 — Screenshots no card de confirmação

**Problema:** Screenshots capturadas pelo Playwright (`*.png`) ficavam invisíveis no card de confirmação.

**Correção:**
- [x] `app.py` — nova função `collect_batch_screenshots(batch_id, persona, max_images=6)` com `rglob("*.png")`
- [x] Card de confirmação (ramo não-lobotomize) exibe thumbnails em colunas (até 3 por linha) quando há screenshots

### 22.5 — "pesquise na memória" não deve rotear para search_web

**Problema:** Frases como "pesquise na memória" ou "busque apenas na memória" às vezes acionavam `search_web` pelo LLM.

**Correções:**
- [x] `tools/intent_parser.py` — `MEMORY_ONLY_KEYWORDS` regex detecta: "apenas na memória", "somente na memória", "na sua memória", "não procure na internet", "sem internet", "offline", etc.
- [x] Heurística verifica `MEMORY_ONLY_KEYWORDS` antes de `SEARCH_WEB_KEYWORDS` → força `ask`
- [x] `_validate_llm_result()` — override pós-LLM: se action=`search_web` mas `MEMORY_ONLY_KEYWORDS` presente → converte para `ask`
- [x] SYSTEM_PROMPT atualizado com regra explícita para esse caso

---

## BUGS CONHECIDOS / PENDENTES

### BUG-01 — `charmap` codec ao consultar persona (Windows)

**Erro:**
```
❌ Erro na consulta: Falha inesperada: 'charmap' codec can't encode character '\u0301' in position 8842: character maps to <undefined>
```

**Causa provável:** Alguma tool (`qa.py`, `searcher.py` ou `formatter.py`) abre ou escreve arquivo de texto sem forçar `encoding="utf-8"`. No Windows, o codec padrão é `cp1252` (charmap), que não suporta caracteres como `\u0301` (acento combinado) presentes em textos em português.

**Onde investigar:**
- `tools/qa.py` — leitura do system prompt da persona ou montagem do prompt RAG
- `tools/searcher.py` — leitura de chunks do ChromaDB ou escrita de saída
- `tools/formatter.py` — escrita do `.md` gerado
- `subprocess.run()` em `app.py` sem `encoding="utf-8"` no stdout/stderr

**Fix aplicado em `app.py`:**
- `sys.stdout.reconfigure(encoding="utf-8")` e `sys.stderr.reconfigure(encoding="utf-8")` no início do processo Streamlit.
- `env={"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}` passado para todos os `subprocess.run()` e `subprocess.Popen()` → todas as tools filhas herdam UTF-8 automaticamente.
- `encoding="utf-8"` em ambos os subprocess calls.

**Status:** ✅ Resolvido

---

## FASE 17 — UI Fixes + Tema Retro + Google→DuckDuckGo ✅ Concluída

### 17.1 — BUG-02: Google CAPTCHA ao tentar scraping de busca
- [x] **Causa:** `site_analyzer.py` tentava abrir `google.com/search?q=...` via Playwright → Google detecta headless e exibe CAPTCHA
- [x] **Fix:** Em `app.py`, no handler `teach`, interceptar URLs `google.*/search` antes de chamar `prepare_url_batch()`:
  - Extrai o parâmetro `q=` via `urllib.parse`
  - Redireciona para `https://html.duckduckgo.com/html/?q=<query>` (versão HTML estática, sem JS, sem bloqueio)
  - Notifica o usuário no chat sobre o redirecionamento
- [x] **Cobertura futura:** Outros mecanismos de busca (Bing, Yahoo) podem ser adicionados com o mesmo padrão

### 17.2 — BUG-03: Tema Escuro não aplicava em chat input e file uploader
- [x] **Causa:** Faltavam seletores CSS para os componentes `stChatInput` (barra de digitação no rodapé) e `stFileUploader` (dropzone de upload)
- [x] **Fix em `app_themes.py`** — adicionado ao `_CSS_ESCURO`:
  - `[data-testid="stBottom"]`, `[data-testid="stBottomBlockContainer"]` → fundo escuro no rodapé fixo
  - `[data-testid="stChatInput"]` e `textarea` dentro → fundo `surface`, texto claro, sem borda interna
  - `[data-testid="stChatInput"] textarea::placeholder` → cor `text_muted`
  - `[data-testid="stChatInputSubmitButton"] button` → cor `primary`
  - `[data-testid="stFileUploader"]`, `[data-testid="stFileUploaderDropzone"]` → fundo escuro, borda escura, texto claro

### 17.3 — BUG-04: Botão "Sim, guardar" permitia duplo clique
- [x] **Causa:** Botão não tinha `disabled=` vinculado ao estado da pipeline
- [x] **Fix em `app.py`:** `disabled=st.session_state.pipeline_running` nos botões "✅ Sim, guardar" e "❌ Não"
- [x] Ao clicar "Sim", `pipeline_running = True` é setado e `st.rerun()` é chamado imediatamente → na próxima renderização os botões já estão desabilitados

### 17.4 — BUG-05: Caixa de execução da pipeline abria na largura do botão "Sim"
- [x] **Causa:** `_do_ingest()` (que contém `st.status(...)`) era chamado dentro de `with c1:` (coluna estreita [1, 1, 5])
- [x] **Fix em `app.py`:** Padrão "deferred ingest":
  - Ao clicar "Sim", armazena o `action` em `st.session_state["_pending_ingest"]` e chama `st.rerun()`
  - No início do ciclo de renderização seguinte, antes de qualquer coluna, verifica `_pending_ingest`:
    ```python
    if st.session_state.get("_pending_ingest"):
        _ingest_action = st.session_state.pop("_pending_ingest")
        _do_ingest(_ingest_action)   # st.status() renderiza em largura total
        st.session_state.pipeline_running = False
        st.rerun()
    ```
  - O `st.status()` agora renderiza na largura total do chat

### 17.5 — Tema Retro
- [x] Adicionado `_RETRO` paleta (verde Matrix `#00FF41` sobre preto `#0D0D0D`) em `app_themes.py`
- [x] `_CSS_RETRO` implementado com:
  - Fonte monospace (`Courier New`) em toda a interface
  - Scanlines sutis via `repeating-linear-gradient` no fundo
  - Brilho verde (`text-shadow`) nos textos
  - Bordas sem `border-radius` (estética terminal quadrada)
  - Botões com efeito invertido ao hover (fundo verde, texto preto)
  - Alerta com borda âmbar (`#FFB800`) à esquerda
  - Code blocks em âmbar sobre preto
  - Chat input e file uploader com estilo terminal
- [x] Adicionado `"Retro": {"label": "📟 Retro", "css": _CSS_RETRO}` no dicionário `THEMES`
- [x] Aparece no seletor de tema da sidebar


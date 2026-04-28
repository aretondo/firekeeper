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
- [X] Documentar uso da tool em `docs/Readme_Tools.md`

### Atualizações recentes (app.py)

- [x] Refatorado o chat para usar `st.chat_message` (histórico nativo e rolagem automática).
- [x] Extraída função reutilizável `run_teach_pipeline(persona, url)` para unificar o fluxo de ensino.
- [x] Integrado o comando `teach` enviado pelo chat para executar o pipeline e reportar progresso/resumo no histórico.
- [ ] Teste E2E do comando `teach` via chat (requer URL real para validação).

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

- [ ] **Teste 6 — Erro: URL inválida:**
  Verificar JSON de erro

- [ ] **Teste 7 — Erro: persona não existe:**
  Verificar JSON de erro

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

- [ ] **Teste 3 — Erro: playlist privada:**
  Verificar JSON de erro

- [ ] **Teste 4 — Erro: persona não existe:**
  Verificar JSON de erro

- [ ] **Teste 5 — Canal em SoundCloud:**
  Testar com URL de artista/canal

---

## FASE 5 — `tools/metadata_analyzer.py` 🚫 CANCELADA

> **Esta fase foi absorvida pelo `formatter.py` (FASE 6).** A extração de tags, resumo e tom do locutor é feita diretamente pelo `formatter.py` via Ollama, eliminando a necessidade desta ferramenta separada. As tarefas abaixo são mantidas apenas como referência histórica.

**Dependência (modo atual):** ChromaDB com ao menos uma collection existente. Sem Ollama por enquanto.

### Especificação
- Argumentos CLI:
  - `--title <titulo>` — título do áudio
  - `--transcript <caminho.txt>` — arquivo de transcrição
  - `--persona <nome>` — persona de destino
- Processo:
  1. Lê a transcrição
  2. Consulta ChromaDB da persona por conexões com conteúdo existente
  3. Usa modo heurístico local para extrair: tags, resumo, série, tom do locutor
  4. Cruza com conexões encontradas no RAG
- Saída JSON:
  ```json
  {
    "tags": ["tag1", "tag2"],
    "series_id": "batch_id_referência",
    "summary": "Resumo curto do conteúdo.",
    "connections": ["doc_id_42", "doc_id_17"],
    "speaker_tone": "didático"
  }
  ```

### Tarefas de Implementação
- [ ] Criar `tools/metadata_analyzer.py`
- [ ] Implementar leitura do arquivo TXT de transcrição
- [ ] Implementar extração heurística local de tags (palavras mais frequentes sem stopwords)
- [ ] Implementar resumo local (1-2 frases iniciais ou melhor bloco por tamanho)
- [ ] Implementar `speaker_tone` heurístico (ex.: didático/reflexivo/informativo)
- [ ] Implementar busca RAG no ChromaDB da persona para encontrar conexões com docs existentes
- [ ] Retornar lista de IDs dos documentos mais similares como `connections`
- [ ] Garantir que a saída seja sempre JSON válido
- [ ] Tratar caso onde a collection está vazia (sem connections)
- [ ] Implementar leitura do `.env`
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [ ] **Teste 1 — Com collection vazia:**
  ```
  python tools/metadata_analyzer.py --title "A Fé e o Livre Arbítrio" --transcript "data/raw/romano/test_001/<arquivo>.txt" --persona romano
  ```
  Verificar: retorna JSON com `tags`, `summary`, `connections: []`, `speaker_tone`.

- [ ] **Teste 2 — Qualidade dos metadados:** avaliar subjetivamente se as tags e o resumo fazem sentido.

- [ ] **Teste 3 — Com docs na collection (após Fase 6+7):** reexecutar e verificar se `connections` retorna IDs reais.

- [ ] **Teste 4 — Erro: arquivo TXT não encontrado:**
  Verificar JSON de erro.

- [ ] **Teste 5 — Entrada curta:**
  Testar com transcrição muito pequena e validar que ainda retorna JSON completo.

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
- [ ] Documentar uso em `docs/Readme_Tools.md`

### Tarefas de Teste
- [x] **Teste 1 — Geração real:**
  ```
  python tools/formatter.py --batch-id 20260423_154546 --persona romano
  ```
  Tags LLM: `mediunidade, formacao_moral, espiritismo, caracteristica_mediunica`. Batch task `format: done` ✅

- [x] **Teste 2 — Verificar YAML:** frontmatter com `id`, `hash`, `date`, `tags`, `summary`, `speaker_tone`, `status: ready` ✅
- [ ] **Teste 3 — Fallback heurístico** (Ollama offline)
- [ ] **Teste 4 — Idempotência:** rodar duas vezes — mesmo `doc_id`, arquivo sobrescrito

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
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [x] **Teste 1 — Ingestão básica:** `232_reuniao_22042026.md` → 23 chunks, `embedding_backend: ollama`
- [x] **Teste 2 — Batch atualizado:** tasks `chunk` + `embed` marcadas `done` no batch `20260423_154546`
- [ ] **Teste 3 — Idempotência (upsert):** rodar a ingestão duas vezes com o mesmo arquivo.
- [ ] **Teste 4 — Múltiplos arquivos:** ingerir 2-3 arquivos.
- [ ] **Teste 5 — Erro: collection inexistente.**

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
- [ ] Implementar fallback para busca por keywords se ChromaDB retornar vazio
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [x] **Teste 1 — Busca básica:** query "formacao moral do medium" → chunks 1 e 7 (exatamente sobre formação moral do médium) com `embedding_backend: ollama`
- [x] **Teste 2 — Relevância:** top-2 resultados contêm trecho literal "formação moral do médium" — busca semântica funcionando.
- [ ] **Teste 3 — Query fora do contexto** (ex: "receita de bolo")
- [ ] **Teste 4 — top-k variável**
- [ ] **Teste 5 — Erro: collection inexistente**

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
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [x] **Teste 1 — Pergunta com contexto disponível:**
  ```
  python tools/qa.py --persona romano --question "O que diz o Romano sobre caridade?"
  ```
  Verificar: resposta gerada no tom da persona, `sources` com títulos e URLs reais. ✅
- [x] **Teste 2 — Pergunta sem contexto relevante:**
  Verificar: resposta honesta informando que não há memória sobre o tema (sem inventar). ✅
- [ ] **Teste 3 — Qualidade da resposta:** avaliar subjetivamente se o tom e conteúdo condizem com a persona.
- [x] **Teste 4 — Ollama offline:**
  Verificar: JSON de erro claro. ✅
- [x] **Teste 5 — Persona não existe:**
  Verificar: JSON de erro. ✅

---

## FASE 9 — Testes de Pipeline Completo

**Objetivo desta fase:** validar pipeline end-to-end local, sem Ollama.

### 9.1 — Pipeline de Treino (URL única)

- [ ] **Teste End-to-End com 1 vídeo:**
  Executar em sequência:
  1. `downloader.py` → MP3
  2. `transcriber.py` → `_raw.txt` + `_timestamp.txt`
  3. `formatter.py` → MD canônico (tags/resumo via Ollama)
  4. `ingestor.py` → ChromaDB
  5. `searcher.py` → verificar se o conteúdo é encontrável

  Verificar: cada step retorna JSON com `status: done`, sem erros em cadeia.

### 9.2 — Pipeline de Treino (Batch/Playlist)

- [ ] **Teste End-to-End com playlist de 3 itens:**
  1. `playlist_extractor.py --limit 3` → manifesto
  2. Loop nos items `pending` do manifesto:
     - `downloader.py`
     - `transcriber.py`
     - `formatter.py`
     - `ingestor.py`
  3. Atualizar tasks do item no manifesto por etapa (`download`, `transcribe`, `format`, `chunk`, `embed`)
  4. `searcher.py` para validar os 3 documentos

- [ ] **Teste de Retomabilidade:** interromper o batch no meio, marcar 1 item como `done` manualmente, reiniciar o pipeline. Verificar que o item `done` é pulado.

### 9.3 — Pipeline de Invocação (RAG simples)

- [ ] **Teste de conversa simulada:**
  Usar `searcher.py` para buscar contexto e montar manualmente um prompt RAG:
  ```
  python tools/searcher.py --query "<pergunta>" --collection romano --top-k 5
  ```
  Verificar que os chunks retornados são suficientes para uma resposta contextualizada.

### 9.4 — Testes de Robustez e Edge Cases

- [ ] **Transcrição PT-BR:** confirmar qualidade com áudio em português.
- [ ] **Áudio longo (>30min):** verificar tempo de transcrição e tamanho do chunking.
- [ ] **Caracteres especiais em títulos:** slugs gerados corretamente.
- [ ] **Múltiplas personas:** criar segunda persona, garantir isolamento completo de collections.
- [ ] **ChromaDB com dados de duas personas:** garantir que `searcher.py` só retorna dados da collection especificada.

---

## FASE 10 — Validação Final e Documentação Inline

- [ ] Revisar cada tool e garantir que o `--help` (argparse) está claro e útil
- [ ] Confirmar que **nenhuma tool** imprime texto fora do JSON no stdout
- [ ] Confirmar que logs/progresso vão para o **stderr**, não stdout
- [ ] Testar `python tools/<tool>.py --help` para todas as 8 tools
- [ ] Documentar no início de cada arquivo: propósito, args, saída esperada, dependências
- [ ] Criar `tools/README.md` com tabela de referência rápida de todas as tools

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
- [ ] **Teste 1 — Fluxo Ensinar:** inserir URL de SoundCloud, verificar pipeline end-to-end com feedback visual.
- [ ] **Teste 2 — Fluxo Perguntar:** fazer pergunta e verificar resposta com fontes.
- [ ] **Teste 3 — Aba Memórias:** verificar listagem correta de batches e contagem de docs.
- [ ] **Teste 4 — Erro amigável:** inserir URL inválida e verificar que a mensagem é clara para não-técnicos.
- [ ] **Teste 5 — Primeiro acesso sem personas:** verificar fluxo de onboarding.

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
- [ ] `.env`: adicionar `OLLAMA_VISION_MODEL=llava:7b`
- [ ] `.env`: adicionar `PDF_PAGES_PER_SECTION=20`
- [ ] `.env`: adicionar `TEXT_CHARS_PER_SECTION=12000`
- [ ] Documentar na `Readme_Tools.md`: `ollama pull llava:7b` (uma vez após setup)

---

### Tarefas de Implementação

#### batch_manager.py — suporte a `source_type`
- [ ] Adicionar campo `source_type` no manifest: `"url"` | `"audio_file"` | `"text_file"` | `"pdf_file"` | `"image_file"`. Compatível com manifests antigos (default `"url"` se ausente).

#### formatter.py — aceitar overrides de metadados via CLI
- [ ] Adicionar argumento `--title <texto>` — sobrescreve o título extraído do batch
- [ ] Adicionar argumento `--notes <texto>` — contexto extra do usuário, inserido no markdown como seção `## Contexto do usuário` após o frontmatter
- [ ] Adicionar argumento `--extra-tags <tag1,tag2>` — tags complementares às extraídas pela LLM (merge, sem duplicatas)
- [ ] Esses args têm prioridade sobre os valores do batch e da LLM

#### downloader.py — suporte a seleção de items de playlist
- [ ] Adicionar argumento `--url-list <url1,url2,...>` — quando presente, baixa apenas as URLs especificadas (ignorando o restante da playlist). Usado pelo app.py quando o usuário desmarca items no pre-flight.

#### tools/uploader.py — implementação principal
- [x] Criar `tools/uploader.py` com CLI: `--file <caminho> --persona <nome> [--type auto]`
- [x] `detect_file_type(path) -> str` — detecta por extensão + magic bytes (primeiros 8 bytes do arquivo), não só extensão. Retorna: `"audio"` | `"text"` | `"pdf"` | `"image"` | `"unsupported"`
- [x] `route_audio(path, batch_id, persona, cfg)` — cria batch com `source_type: "audio_file"`, `downloaded_file = path`, deixa `transcribe: pending`. Retorna `needs_transcription: True`
- [x] `route_text(path, batch_id, persona, cfg)` — detecta encoding (tentar UTF-8, fallback latin-1), lê conteúdo, aplica splitting se `len > TEXT_CHARS_PER_SECTION` (quebra em `\n\n`), cria um item de batch por seção. Cada item: salva `_raw.txt` em `data/raw/<persona>/<batch_id>/`, atualiza `tool_outputs.transcribe.raw_file`, marca `transcribe: skipped`
- [x] `route_pdf(path, batch_id, persona, cfg)` — PyMuPDF: extrai texto página a página. Se `total_pages <= PDF_PAGES_PER_SECTION`: um item único. Se `total_pages > PDF_PAGES_PER_SECTION`: divide em grupos de `PDF_PAGES_PER_SECTION` páginas, cada grupo = um item. Título de cada item: `"{titulo_base} — Págs. {start}–{end}"`. Extrai `title` dos metadados PDF (se disponível) como título base. Salva `_raw.txt` por item com separador `\n\n--- Página N ---\n\n` entre páginas
- [x] `route_image(path, batch_id, persona, cfg)` — chama `llava:7b` via Ollama com prompt: *"Descreva esta imagem em detalhes. Se houver texto visível, transcreva-o integralmente na língua original. Inclua todo contexto visual relevante."* Salva resposta como `_raw.txt`. Cria um item único no batch com `source_type: "image_file"`, `transcribe: skipped`
- [ ] Saída JSON:
  ```json
  {
    "status": "done",
    "batch_id": "20260427_143200",
    "source_type": "pdf_file",
    "total_items": 18,
    "needs_transcription": false,
    "persona": "romano"
  }
  ```
- [ ] Tratar erros: arquivo não encontrado, tipo não suportado (JSON de erro claro), PDF corrompido, Ollama offline quando processando imagem

#### app.py — integração do uploader na aba Ensinar
- [x] Adicionar `st.file_uploader` na aba Ensinar, acima do campo de texto existente. Aceitar múltiplos arquivos (`accept_multiple_files=True`). Tipos: `mp3, wav, m4a, txt, pdf, jpg, jpeg, png, webp, gif`
- [ ] Quando arquivo(s) forem enviados: salvar em diretório temporário seguro (`tempfile.mkdtemp()`), deletar ao finalizar o pipeline (bloco `finally`)
- [x] Quando arquivo(s) forem enviados: salvar em diretório temporário seguro (`tempfile.mkdtemp()`), deletar ao finalizar o pipeline (bloco `finally`)
- [x] Para cada arquivo: chamar `uploader.py`, verificar `needs_transcription` na resposta
- [x] Se `needs_transcription: True`: seguir pipeline normal com `run_tool_streaming` para Whisper
- [x] Se `needs_transcription: False`: pular etapa Whisper, ir direto para formatter
- [x] Para N arquivos: processar em sequência (um batch por arquivo)
- [ ] O pre-flight (Fase 14) roda antes do `uploader.py` — ver integração na Fase 14

---

### Tarefas de Teste

- [ ] **Teste 1 — Upload MP3:** Whisper roda normalmente, pipeline completo, batch atualizado com todas as tasks `done`
- [ ] **Teste 2 — Upload TXT simples:** pula transcrição (`transcribe: skipped`), formatter + ingestor rodam, `.md` gerado com conteúdo correto
- [ ] **Teste 3 — Upload PDF pequeno (≤ 20 págs):** texto extraído, item único no batch, metadata do PDF usado como título
- [ ] **Teste 4 — Upload PDF grande (livro, > 100 págs):** batch criado com N itens (págs. 1–20, 21–40, etc.), cada item com `_raw.txt` próprio. Verificar que o formatter processa cada item independentemente
- [ ] **Teste 5 — Upload TXT grande (livro):** arquivo de ~150 KB → N itens no batch, cada um com ~12 KB de conteúdo, quebras sempre em `\n\n`
- [ ] **Teste 6 — Upload imagem com texto visível:** LLaVA transcreve o texto presente na imagem no `_raw.txt`
- [ ] **Teste 7 — Upload imagem sem texto (foto):** LLaVA gera descrição visual útil para embedding semântico
- [ ] **Teste 8 — Múltiplos arquivos de uma vez:** 2 PDFs e 1 TXT → 3 batches criados, processados em sequência
- [ ] **Teste 9 — Tipo não suportado (ex: `.docx`):** erro amigável na UI, sem crash, nenhum batch criado
- [ ] **Teste 10 — PDF corrompido:** erro tratado, JSON de erro claro, pipeline não avança

---

## FASE 14 — Confirmação Contextual (pre-flight)

**Status: Parcialmente absorvida pelo `app.py`.**

A confirmação contextual foi implementada diretamente no chat do `app.py` — sem `preflight.py` separado. Antes de qualquer ingesta, o app:
1. Prepara o batch e mostra um **preview do conteúdo** no chat.
2. Exibe botões ✅ / ❌ para o usuário confirmar ou cancelar.
3. Só após confirmação o pipeline formatter → ingestor é iniciado.

As actions `confirm` e `reject` foram adicionadas ao `intent_parser.py` (heurística + LLM).

A ferramenta `preflight.py` como ferramenta CLI separada **não foi implementada** e não é mais necessária na arquitetura atual.

> Funcionalidades avançadas (edição de título/notas/tags via UI, seleção de items de playlist) permanecem como evoluções futuras.

**Fluxo resumido:**
```
URL ou arquivo → preflight.py (extrai metadados, sem download)
                     ↓
               preflight_dialog() no Streamlit
               - preview do conteúdo / lista de items
               - campos editáveis: título, notas, tags
               - para playlist: checkboxes por item
               - para PDF/TXT grande: ajuste de tamanho de seção
               - para imagem: descrição LLaVA editável
                     ↓
         usuário confirma → pipeline inicia com metadados enriquecidos
         usuário cancela → nenhum batch criado
```

---

### Tarefas de Implementação

#### tools/preflight.py — tool auxiliar de extração de metadados
- [ ] Criar `tools/preflight.py` com dois modos de operação:

**Modo URL (`--url <URL>`):**
- [ ] Chamar `yt-dlp --extract-info` (sem download) para obter metadados
- [ ] Detectar `"single"` vs `"playlist"` (presença de `entries` na resposta)
- [ ] Saída para URL única:
  ```json
  {
    "type": "single",
    "title": "03.06.2025 - Cap. XVII - Sede Perfeitos",
    "duration_seconds": 2847,
    "channel": "Reflexões Espíritas",
    "thumbnail_url": "https://...",
    "url": "https://soundcloud.com/..."
  }
  ```
- [ ] Saída para playlist:
  ```json
  {
    "type": "playlist",
    "title": "Sede Perfeitos — Série Completa",
    "total_items": 12,
    "total_duration_seconds": 34164,
    "items": [
      {"index": 0, "title": "...", "duration_seconds": 2847, "url": "..."},
      ...
    ]
  }
  ```
- [ ] Tratar: URL inválida, yt-dlp offline, playlist privada — retornar JSON de erro claro

**Modo arquivo (`--file <path>`):**
- [ ] Áudio: usar `ffprobe -v quiet -print_format json -show_format` para extrair duração e tamanho. Saída: `{file_type: "audio", duration_seconds, size_bytes, suggested_title}`
- [ ] TXT: ler primeiros 500 chars como preview, detectar encoding, calcular número estimado de seções. Saída: `{file_type: "text", size_bytes, preview_text, suggested_title, encoding, estimated_sections}`
- [ ] PDF: PyMuPDF extrai título dos metadados (se disponível), conta páginas, lê primeiro parágrafo como preview. Saída: `{file_type: "pdf", page_count, size_bytes, preview_text, suggested_title, estimated_sections}`
- [ ] Imagem: chamar `llava:7b` via Ollama com descrição completa (roda no pre-flight para que o usuário veja e possa editar antes de confirmar). Saída: `{file_type: "image", size_bytes, width, height, llava_description}`
- [ ] Tratar: arquivo não encontrado, tipo não suportado, Ollama offline para imagem — retornar erro claro

#### app.py — função `preflight_dialog(preflight_data, persona_names)`
- [ ] Criar função `preflight_dialog()` que recebe o JSON do `preflight.py` e renderiza um `st.form("preflight_confirm")`
- [ ] **Para URL única:** exibir campos editáveis: título (`st.text_input`, pré-preenchido), duração formatada (read-only), persona (`st.selectbox`), notas/contexto (`st.text_area`, opcional), tags extras (`st.text_input`, opcional)
- [ ] **Para playlist:** exibir `st.data_editor` com colunas: `✓ Selecionar` (checkbox), `Título`, `Duração`. Mostrar duração total dos items selecionados no rodapé. Campo notas global. Persona dropdown.
- [ ] **Para PDF/TXT grande:** exibir preview do texto (primeiras linhas), número de seções estimado, `st.number_input("Páginas por seção", value=20, min_value=5, max_value=100)` (PDF) ou `st.number_input("Chars por seção (×1000)", ...)` (TXT). Persona dropdown + notas.
- [ ] **Para imagem:** exibir a imagem via `st.image()`, mostrar a descrição LLaVA como `st.text_area("Descrição / contexto", value=llava_description)` — editável para que o usuário possa complementar ou corrigir. Persona dropdown.
- [ ] Botões `"✅ Confirmar e Iniciar"` e `"❌ Cancelar"`. Cancelar retorna `{"confirmed": False}` sem criar nenhum batch.
- [ ] Retornar:
  ```python
  {
    "confirmed": True,
    "title": "...",         # título editado pelo usuário
    "notes": "...",         # contexto adicional (pode ser vazio)
    "extra_tags": [...],    # tags adicionais (pode ser vazio)
    "selected_items": [...],# para playlist: URLs selecionadas
    "pages_per_section": 20 # para PDF
  }
  ```

#### app.py — integrar pre-flight no fluxo de URL (aba Ensinar)
- [ ] Após `intent_parser` retornar `action: teach` + URL: chamar `preflight.py --url <URL>` com `st.spinner("🔍 Analisando...")`
- [ ] Chamar `preflight_dialog()` com os dados obtidos
- [ ] Se `confirmed: False` → `st.info("Pipeline cancelado.")` + `st.stop()` — nenhum batch criado
- [ ] Se playlist com items selecionados < total: passar `--url-list` ao `downloader.py` com apenas as URLs selecionadas
- [ ] Metadados confirmados (título, notas, tags) são passados ao `formatter.py` via `--title`, `--notes`, `--extra-tags`

#### app.py — integrar pre-flight no fluxo de arquivo (aba Ensinar)
- [ ] Após receber arquivo(s) via `st.file_uploader`, antes de chamar `uploader.py`: chamar `preflight.py --file <path>` para cada arquivo com `st.spinner`
- [ ] Chamar `preflight_dialog()` com os dados do preview
- [ ] Se `confirmed: False` → cancelar sem criar batch, deletar temporários
- [ ] Parâmetros ajustados pelo usuário (`pages_per_section`, título editado, notas) são passados ao `uploader.py` via CLI e ao `formatter.py` via `--title`, `--notes`, `--extra-tags`

---

### Tarefas de Teste

- [ ] **Teste 1 — URL única:** pre-flight mostra título e duração corretos, confirmação inicia pipeline com o título do pre-flight
- [ ] **Teste 2 — URL de playlist (5 itens):** pre-flight lista todos com checkboxes, usuário desmarca 2, pipeline processa apenas 3 URLs
- [ ] **Teste 3 — URL com yt-dlp lento:** spinner aparece durante busca de metadados, UI não trava
- [ ] **Teste 4 — Arquivo PDF pequeno:** preview do primeiro parágrafo visível, título dos metadados PDF pré-preenchido
- [ ] **Teste 5 — Arquivo PDF livro (> 100 págs):** pre-flight mostra número de seções estimado (ex: "18 seções de 20 págs. cada"), usuário ajusta para 30 págs/seção → batch criado com número correto de itens
- [ ] **Teste 6 — Imagem:** LLaVA roda no pre-flight, descrição aparece como `text_area` editável, usuário adiciona contexto antes de confirmar. Contexto extra aparece no `.md` final
- [ ] **Teste 7 — Usuário edita o título:** título editado chega até o frontmatter YAML do `.md` gerado pelo formatter
- [ ] **Teste 8 — Usuário cancela:** nenhum batch criado, nenhum arquivo processado, temporários deletados
- [ ] **Teste 9 — Notas do usuário:** aparecem como seção `## Contexto do usuário` no markdown gerado e são indexadas junto com o conteúdo
- [ ] **Teste 10 — URL inválida no pre-flight:** erro amigável antes de chegar no downloader

---

## FASE FINAL — Empacotamento e Distribuição

**Objetivo:** Gerar um instalador Windows standalone para distribuição.

### Estratégia de empacotamento
- O app Python + dependências são empacotados com `PyInstaller`
- Modelos Whisper e Ollama são instalados separadamente (são grandes demais para bundlar no `.exe`)
- Um instalador `Inno Setup` guia o usuário pelo processo completo

### Notas importantes
- FFmpeg pode ser bundlado dentro do instalador (binário único, licença OK)
- Ollama deve ser instalado separadamente (muito grande + precisa de drivers de GPU)
- Modelos Whisper são baixados automaticamente na primeira execução do Whisper
- Modelos Ollama precisam de `ollama pull` uma vez após instalação

### Tarefas de Implementação
- [ ] Instalar `PyInstaller`: `pip install pyinstaller` e adicionar ao `requirements.txt`
- [ ] Criar `firekeeper.spec` com configurações de build (incluir `ffmpeg`, `.env`, `personas/`, `tools/`)
- [ ] Build inicial: `pyinstaller firekeeper.spec`
- [ ] Testar executável em máquina limpa (sem `.venv`)
- [ ] Criar `installer/setup.iss` com Inno Setup:
  - [ ] Verificar/instalar FFmpeg se ausente
  - [ ] Verificar/instalar Ollama se ausente
  - [ ] Criar atalho na área de trabalho para `run.bat`
  - [ ] Exibir instruções pós-instalação: `ollama pull qwen2.5:7b` e `ollama pull nomic-embed-text`
- [ ] Documentar processo de build em `docs/Readme_Tools.md`

### Tarefas de Teste
- [ ] **Teste 1 — Build limpo:** gerar `.exe` e verificar que roda sem `.venv`
- [ ] **Teste 2 — Instalador:** testar `setup.iss` em máquina sem dependências
- [ ] **Teste 3 — Fluxo completo pós-instalação:** abrir app, criar persona, ensinar, perguntar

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

### Fluxo de Execução

```
URL → Playwright abre browser headless
    → page.goto(url) + wait_for_load_state("networkidle")
    → Loop de scrolls (até max_scrolls):
        → page.screenshot() → PNG bytes → base64
        → ollama.chat(model='llava', prompt=ANALYZE_PROMPT + persona_desc)
        → parse JSON do LLaVA → accumula: description, text, relevant_links
        → window.scrollBy(0, innerHeight) + wait 500ms
        → detecta fim de página (scroll position não mudou)
    → Seleciona até max_clicks links únicos dos relevant_links
    → Para cada link (se depth < max_depth):
        → page.goto(link) → crawl_page recursivo (depth+1)
    → Compila todo conteúdo acumulado → _raw.txt
    → create_batch_manifest → update tasks → JSON output
```

---

### Prompt LLaVA (por screenshot)

```
You are analyzing a webpage screenshot for a knowledge base persona with these interests:
{persona_desc}

Perform the following tasks:
1. Describe what this page is about in 1-2 sentences.
2. Extract ALL visible text from the page thoroughly (like OCR). Include headlines, body text, captions.
3. List all visible clickable links and buttons with their text.
4. Based on the persona's interests above, which links are most relevant to follow?

Respond ONLY with valid JSON in this exact format:
{
  "description": "...",
  "text": "...",
  "links": ["link text 1", "link text 2"],
  "relevant_links": ["most relevant link text 1", "most relevant link text 2"]
}
```

Fallback: se o LLaVA não retornar JSON válido, usar a resposta inteira como texto bruto.

---

### Implementação — Funções Principais

- `load_persona_description(cfg, persona)` → lê `personas/<persona>.md` e retorna texto completo
- `screenshot_to_base64(page)` → `page.screenshot()` → base64 string
- `analyze_screenshot(b64_image, persona_desc, vision_model)` → retorna `{description, text, links, relevant_links}`
- `crawl_page(page, url, persona_desc, cfg, args, depth)` → acumula sections e relevant_links
- `compile_content(sections)` → junta tudo com separadores legíveis
- `create_batch_manifest(...)` → cria batch file (mesmo padrão do uploader.py)

---

### Integração com Pipeline

O `_raw.txt` gerado é apontado em `tool_outputs.transcribe.raw_file` — **idêntico ao padrão do uploader.py**. Nenhuma alteração é necessária no `formatter.py`, `ingestor.py` ou fases seguintes.

```yaml
# batch manifest gerado
source_type: website
tasks:
  download: done
  transcribe: skipped
  format: pending
  chunk: pending
  embed: pending
tool_outputs:
  transcribe:
    raw_file: data/raw/romano/20260427_152355/slug_raw.txt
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
- [x] **Teste 3 — Verificar batch manifest:** `source_type: website`, `transcribe: skipped`, `raw_file` apontado
- [ ] **Teste 4 — Pipeline completo:** rodar `formatter.py` e depois `ingestor.py` sobre o batch → sem erros
- [ ] **Teste 5 — Site de notícias:** `--url https://g1.globo.com --persona romano --max-scrolls 3 --max-clicks 2`
- [ ] **Teste 6 — Profundidade 2:** LLaVA identifica link relevante, tool navega e coleta conteúdo da página-filha
- [x] **Teste 7 — LLaVA timeout:** reinicia Ollama automaticamente, continua sem crash
- [ ] **Teste 8 — URL inválida:** erro claro antes de tentar navegar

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
| 9 | Pipeline completo | ⬜ Pendente |
| 10 | Validação final | ⬜ Pendente |
| 11 | Integração Ollama | ✅ Concluída |
| 12 | App Standalone (Streamlit) | ✅ Concluída |
| 13 | `uploader.py` — Upload de Arquivos Locais | ✅ Concluída |
| 14 | `preflight.py` — Confirmação Contextual | ✅ Absorvida pelo `app.py` (chat confirm/reject) |
| 15 | `site_analyzer.py` — Scraping via browser + visão | ✅ Concluída |
| 16 | Chat UI refactor + `create_persona` + `--description` | ✅ Concluída |
| 17 | UI fixes + tema Retro + Google→DuckDuckGo | ✅ Concluída |
| Final | Empacotamento e Distribuição | ⬜ Pendente |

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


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

## FASE 5 — `tools/metadata_analyzer.py`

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
- [ ] Criar `tools/intent_parser.py`
- [ ] Montar prompt de sistema para o LLM reconhecer as 3 intenções
- [ ] Garantir que a LLM retorne JSON estrito (usar `format: json` do Ollama)
- [ ] Parsear e validar o JSON da resposta do LLM por action
- [ ] Fallback heurístico: se o LLM não retornar JSON válido, detectar URL, palavras-chave "guarda", "pergunta", etc.
- [ ] Implementar leitura do `.env` para modelo e URL do Ollama
- [ ] Tratar erros: Ollama indisponível, JSON malformado, ação não reconhecida
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [ ] **Teste 1 — Intenção "teach" com URL:**
  ```
  python tools/intent_parser.py --message "Guarda esse áudio na memória do Romano: https://soundcloud.com/..."
  ```
  Verificar: JSON com `action: teach`, `url` e `persona` corretos.
- [ ] **Teste 2 — Intenção "ask":**
  ```
  python tools/intent_parser.py --message "O que diz o Romano sobre caridade?"
  ```
  Verificar: JSON com `action: ask` e `question` preenchida.
- [ ] **Teste 3 — Intenção "list":**
  Verificar: JSON com `action: list`.
- [ ] **Teste 4 — Mensagem ambígua:**
  Verificar: retorna `action: unknown` com `suggestion` útil.
- [ ] **Teste 5 — Ollama offline:**
  Verificar: fallback heurístico ativado, JSON ainda retornado sem quebrar.

---

## FASE 6 — `tools/formatter.py`

**Dependência:** Nenhuma externa além do Python padrão + `python-frontmatter`.

### Especificação
- Argumentos CLI:
  - `--transcript <caminho.txt>` — transcrição limpa
  - `--metadata <json_string ou @arquivo.json>` — JSON de metadados (output do `metadata_analyzer.py`)
  - `--persona <nome>`
  - `--title <titulo>`
  - `--source-url <url>`
  - `--batch-id <id>`
- Saída:
  - Arquivo `data/markdown/<persona>/<slug_titulo>.md` com frontmatter YAML completo
  - JSON: `{"status": "done", "file": "<caminho>", "id": "<uuid>"}`
- Formato do arquivo gerado:
  ```yaml
  ---
  id: <uuid-gerado>
  persona: romano
  title: "Título"
  source_url: https://...
  series_id: batch_20260412_001
  date: 2026-04-23
  tags: [tag1, tag2]
  summary: "Resumo."
  connections: [doc_id_1, doc_id_2]
  hash: sha256:<hash_do_conteúdo>
  status: ready
  ---
  [texto transcrito limpo]
  ```

### Tarefas de Implementação
- [ ] Criar `tools/formatter.py`
- [ ] Gerar UUID para o documento
- [ ] Calcular hash SHA256 do conteúdo da transcrição
- [ ] Gerar slug do título para usar como nome de arquivo
- [ ] Aceitar `--metadata` como string JSON direta **ou** como `@caminho/para/arquivo.json`
- [ ] Usar `python-frontmatter` para serializar o YAML + conteúdo
- [ ] Criar o diretório `data/markdown/<persona>/` se não existir
- [ ] Tratar erros: metadados JSON inválido, arquivo TXT não encontrado
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [ ] **Teste 1 — Formato básico:**
  ```
  python tools/formatter.py --transcript "data/raw/romano/test_001/<arquivo>.txt" --metadata '{"tags": ["fé"], "summary": "Teste.", "connections": [], "speaker_tone": "didático", "series_id": "test_001"}' --persona romano --title "A Fé e o Livre Arbítrio" --source-url "https://..." --batch-id test_001
  ```
  Verificar: arquivo `.md` criado em `data/markdown/romano/`, JSON com `status: done` e `id` UUID.

- [ ] **Teste 2 — Verificar YAML:** abrir o `.md` e validar frontmatter (uuid, hash, data, tags, connections).

- [ ] **Teste 3 — Metadata via arquivo:**
  Salvar metadata em `metadata.json` e usar `--metadata @metadata.json`.

- [ ] **Teste 4 — Idempotência:** rodar duas vezes com o mesmo input. O arquivo deve ser sobrescrito (mesmo UUID se o hash for igual, ou novo UUID?). Definir comportamento e implementar.

- [ ] **Teste 5 — Erro: JSON de metadata inválido:**
  Verificar JSON de erro.

---

## FASE 7 — `tools/ingestor.py`

**Dependência (modo atual):** ChromaDB. Sem Ollama por enquanto.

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
- [ ] Criar `tools/ingestor.py`
- [ ] Implementar leitura do `.md` com `python-frontmatter`
- [ ] Implementar chunking por tamanho de caracteres (configurável via `.env`, padrão: 1500 chars, overlap: 150)
- [ ] Implementar função de embedding local determinística (mesma dimensão fixa para todos os chunks)
- [ ] Inserir chunks no ChromaDB com `metadatas` contendo: `doc_id`, `persona`, `title`, `tags`, `source_url`, `chunk_index`
- [ ] Verificar se o documento já existe (mesmo `doc_id`) e atualizar em vez de duplicar (upsert)
- [ ] Tratar erros: collection não existe, embedding inconsistente, arquivo mal formatado
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [ ] **Teste 1 — Ingestão básica:**
  ```
  python tools/ingestor.py --file "data/markdown/romano/<arquivo>.md" --collection romano
  ```
  Verificar: JSON com `chunks_inserted > 0`.

- [ ] **Teste 2 — Verificar no ChromaDB:** consultar a collection via Python para confirmar que os chunks estão lá com os metadados corretos.

- [ ] **Teste 3 — Idempotência (upsert):** rodar a ingestão duas vezes com o mesmo arquivo. Verificar que não duplica chunks.

- [ ] **Teste 4 — Múltiplos arquivos:** ingerir 2-3 arquivos e confirmar contagem de chunks correta.

- [ ] **Teste 5 — Erro: collection inexistente:**
  ```
  python tools/ingestor.py --file "<arquivo>.md" --collection nao_existe
  ```
  Verificar JSON de erro.

---

## FASE 8 — `tools/searcher.py`

**Dependência (modo atual):** ChromaDB com dados ingeridos pelo backend `local_hash`.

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
- [ ] Criar `tools/searcher.py`
- [ ] Gerar embedding da query com o mesmo backend local (`local_hash`) usado no `ingestor.py`
- [ ] Executar busca vetorial no ChromaDB (`collection.query`)
- [ ] Mapear resultados para o formato JSON de saída (incluindo `score` de similaridade)
- [ ] Implementar fallback para busca por keywords se ChromaDB retornar vazio
- [ ] Implementar leitura do `.env`
- [ ] Tratar erros: collection vazia, query vazia, collection inexistente
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [ ] **Teste 1 — Busca básica:**
  ```
  python tools/searcher.py --query "fé e livre arbítrio" --collection romano --top-k 3
  ```
  Verificar: JSON com resultados relevantes e scores de similaridade.

- [ ] **Teste 2 — Relevância:** avaliar subjetivamente se os chunks retornados são pertinentes à query.

- [ ] **Teste 3 — Query sem resultado relevante:**
  Buscar por algo completamente fora do contexto (ex: "receita de bolo").
  Verificar: retorna JSON com `results: []` ou resultados com scores baixos (não erros).

- [ ] **Teste 4 — top-k variável:**
  Testar com `--top-k 1` e `--top-k 10`.

- [ ] **Teste 5 — Erro: collection inexistente:**
  Verificar JSON de erro.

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
- [ ] Criar `tools/qa.py`
- [ ] Implementar leitura do system prompt de `personas/<nome>.md`
- [ ] Chamar `searcher.py` como subprocess (manter contrato JSON) ou importar como módulo
- [ ] Montar prompt RAG: system prompt + chunks formatados + pergunta do usuário
- [ ] Chamar Ollama via Python SDK (`ollama`)
- [ ] Extrair e formatar `sources` a partir dos metadados dos chunks
- [ ] Tratar caso onde `results` do searcher está vazio (responder que não há memória suficiente)
- [ ] Implementar leitura do `.env`
- [ ] Tratar erros: persona não existe, Ollama offline, collection vazia
- [ ] Documentar uso da tool em `docs/Readme_Tools.md`

### Tarefas de Teste
- [ ] **Teste 1 — Pergunta com contexto disponível:**
  ```
  python tools/qa.py --persona romano --question "O que diz o Romano sobre caridade?"
  ```
  Verificar: resposta gerada no tom da persona, `sources` com títulos e URLs reais.
- [ ] **Teste 2 — Pergunta sem contexto relevante:**
  Verificar: resposta honesta informando que não há memória sobre o tema (sem inventar).
- [ ] **Teste 3 — Qualidade da resposta:** avaliar subjetivamente se o tom e conteúdo condizem com a persona.
- [ ] **Teste 4 — Ollama offline:**
  Verificar: JSON de erro claro.
- [ ] **Teste 5 — Persona não existe:**
  Verificar: JSON de erro.

---

## FASE 9 — Testes de Pipeline Completo

**Objetivo desta fase:** validar pipeline end-to-end local, sem Ollama.

### 9.1 — Pipeline de Treino (URL única)

- [ ] **Teste End-to-End com 1 vídeo:**
  Executar em sequência:
  1. `downloader.py` → MP3
  2. `transcriber.py` → `_raw.txt` + `_timestamp.txt`
  3. `metadata_analyzer.py` → JSON de metadados
  4. `formatter.py` → MD canônico
  5. `ingestor.py` → ChromaDB
  6. `searcher.py` → verificar se o conteúdo é encontrável

  Verificar: cada step retorna JSON com `status: done`, sem erros em cadeia.

### 9.2 — Pipeline de Treino (Batch/Playlist)

- [ ] **Teste End-to-End com playlist de 3 itens:**
  1. `playlist_extractor.py --limit 3` → manifesto
  2. Loop nos items `pending` do manifesto:
     - `downloader.py`
     - `transcriber.py`
     - `metadata_analyzer.py`
     - `formatter.py`
     - `ingestor.py`
  3. Atualizar tasks do item no manifesto por etapa (`download`, `transcribe`, ...)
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
- [ ] Verificar se Ollama está instalado: `ollama --version`
  - Se ausente: `winget install Ollama.Ollama`
- [ ] Verificar se Ollama está rodando: `ollama list`
- [ ] Pull do modelo principal: `ollama pull qwen2.5:7b`
- [ ] Pull do modelo de embeddings: `ollama pull nomic-embed-text`
- [ ] Confirmar modelos disponíveis: `ollama list`

### 11.2 — Ajustes de Configuração
- [ ] Atualizar `.env`:
  ```env
  OLLAMA_BASE_URL=http://localhost:11434
  OLLAMA_MODEL=qwen2.5:7b
  OLLAMA_EMBED_MODEL=nomic-embed-text
  EMBEDDING_BACKEND=ollama
  METADATA_BACKEND=ollama
  ```

### 11.3 — Migração de Ferramentas
- [ ] `metadata_analyzer.py`: trocar heurística local por extração via LLM (JSON estrito)
- [ ] `ingestor.py`: trocar `local_hash` por embeddings `nomic-embed-text`
- [ ] `searcher.py`: gerar embedding de query com `nomic-embed-text`

### 11.4 — Retestes após migração
- [ ] Reexecutar testes das fases 5, 7 e 8 com backend Ollama
- [ ] Reexecutar Fase 9 completa e comparar qualidade semântica vs. `local_hash`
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
- [ ] Instalar dependência: `pip install streamlit` e adicionar ao `requirements.txt`
- [ ] Criar `app.py` na raiz do projeto com estrutura de 3 abas via `st.tabs`
- [ ] **Aba Ensinar:**
  - [ ] Integrar `intent_parser.py` para interpretar o comando em linguagem natural
  - [ ] Executar pipeline em sequência: `downloader → transcriber → metadata_analyzer → formatter → ingestor`
  - [ ] Usar `st.status` com update por etapa para feedback visual em tempo real
  - [ ] Rodar etapas longas (Whisper) em thread separada para não bloquear a UI (`threading.Thread` + `st.spinner`)
  - [ ] Exibir erros com mensagem amigável (sem stack trace para o usuário final)
- [ ] **Aba Perguntar:**
  - [ ] Popular dropdown com resultado de `persona_manager.py --list`
  - [ ] Integrar `qa.py` para gerar a resposta
  - [ ] Exibir resposta e fontes de forma expansível
- [ ] **Aba Memórias:**
  - [ ] Listar batches por persona via `batch_manager`
  - [ ] Exibir contagem de docs no ChromaDB por persona
  - [ ] Botão para visualizar transcrição de um item
- [ ] Criar `run.bat` na raiz para facilitar o start: `streamlit run app.py`
- [ ] Tratar primeiro acesso sem personas: guiar o usuário a criar a primeira persona
- [ ] Documentar uso em `docs/Readme_Tools.md`

### Tarefas de Teste
- [ ] **Teste 1 — Fluxo Ensinar:** inserir URL de SoundCloud, verificar pipeline end-to-end com feedback visual.
- [ ] **Teste 2 — Fluxo Perguntar:** fazer pergunta e verificar resposta com fontes.
- [ ] **Teste 3 — Aba Memórias:** verificar listagem correta de batches e contagem de docs.
- [ ] **Teste 4 — Erro amigável:** inserir URL inválida e verificar que a mensagem é clara para não-técnicos.
- [ ] **Teste 5 — Primeiro acesso sem personas:** verificar fluxo de onboarding.

---

## FASE 13 — Empacotamento e Distribuição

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
metadata_analyzer.py  ←── searcher.py (usa RAG para connections)
       │
       ▼
formatter.py
       │
       ▼
ingestor.py
       │
       ▼
searcher.py  ←── (ponto de verificação final do pipeline)

(fase posterior) metadata/search/ingestor migram de `local_hash` para `ollama`

intent_parser.py  ←── LLM na ENTRADA (interpreta linguagem natural do usuário)
       │
       ├── action: teach  →  downloader → transcriber → metadata_analyzer → formatter → ingestor
       │
       └── action: ask    →  qa.py
                                  │
                                  ├── searcher.py  (recupera chunks relevantes)
                                  └── Ollama LLM   (gera resposta com personas/<nome>.md)

app.py (Streamlit — interface standalone)
       ├── intent_parser.py  (aba Ensinar)
       ├── qa.py             (aba Perguntar)
       └── batch_manager     (aba Memórias)
```

---

## Status Geral

| Fase | Tool | Status |
| :--- | :--- | :---: |
| 0 | Ambiente e configuração | ✅ Concluída |
| 1 | `persona_manager.py` | ✅ Concluída |
| 2 | `downloader.py` | 🟨 Em progresso (implementação concluída; faltam testes negativos e integração de tasks por etapa nas próximas tools) |
| 3 | `transcriber.py` | ✅ Concluída |
| 4 | `playlist_extractor.py` | 🟨 Em progresso (implementação concluída; 2/5 testes) |
| 5 | `metadata_analyzer.py` | ⬜ Pendente |
| 5.5 | `intent_parser.py` | ⬜ Pendente |
| 6 | `formatter.py` | ⬜ Pendente |
| 7 | `ingestor.py` | ⬜ Pendente |
| 8 | `searcher.py` | ⬜ Pendente |
| 8.5 | `qa.py` | ⬜ Pendente |
| 9 | Pipeline completo | ⬜ Pendente |
| 10 | Validação final | ⬜ Pendente |
| 11 | Integração Ollama (depois) | ⬜ Pendente |
| 12 | App Standalone (Streamlit) | ⬜ Pendente |
| 13 | Empacotamento e Distribuição | ⬜ Pendente |

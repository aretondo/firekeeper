# Readme_Tools.md

Documentacao central das tools do projeto Firekeeper, com foco em uso pratico no VS Code.

## Convencoes Gerais

- Todas as tools devem retornar JSON no stdout.
- Em erro, o formato deve ser:
  {"error": "mensagem", "step": "nome_da_tool"}
- Logs de progresso e debug devem ir para stderr, nunca para stdout.
- Todas as tools devem expor help via argparse:
  python tools/<tool>.py --help

## Como usar o persona_manager

Objetivo: criar, listar e deletar personas.

### 1) Ativar ambiente

No terminal, dentro da pasta do projeto:

powershell
.\.venv\Scripts\Activate.ps1

Ambiente padrao do projeto: `.venv`

### 2) Criar persona

powershell
python tools/persona_manager.py --create romano

Com system prompt customizado:

powershell
python tools/persona_manager.py --create proadi-susi --description "Você é PROADI-SUSi, assistente de Relações Públicas do PROADI-SUS Banco de Imagens."

O que acontece:
- Cria o arquivo personas/romano.md (com system prompt padrão ou o fornecido via --description)
- Cria as pastas data/raw/romano, data/markdown/romano e data/batches/romano
- Cria ou garante a collection romano no ChromaDB (data/index)
- Retorna JSON de sucesso

### 3) Listar personas

powershell
python tools/persona_manager.py --list

Retorna JSON com:
- name
- persona_file
- collection_exists
- doc_count

### 4) Testar erro de duplicata

powershell
python tools/persona_manager.py --create romano

Resultado esperado: erro JSON informando que a persona ja existe.

### 5) Deletar persona

powershell
python tools/persona_manager.py --delete romano --confirm

Importante:
- Sem --confirm, a delecao e bloqueada.
- Remove arquivo e pastas da persona.
- Tenta remover a collection no ChromaDB.

### 6) Recriar para continuar os testes

powershell
python tools/persona_manager.py --create romano

### 2) Interface Streamlit — Chat Único

### 1) Iniciar o app
No terminal dentro da raiz do projeto:

powershell
run.bat

ou:

powershell
.\.venv\Scripts\streamlit.exe run app.py

### 2) Interface
O app usa um **chat único** — sem abas. Basta digitar na caixa de mensagem:

- **Ensinar URL:** `"Guarda https://... na memória do Romano"`
- **Ensinar arquivo:** suba o arquivo na sidebar e confirme no chat.
- **Perguntar:** `"O que o Romano sabe sobre caridade?"`
- **Criar persona:** `"Cria uma nova persona chamada proadi-susi"`
- **Ver memórias:** `"Lista o que o Romano tem na memória"`

O app pede **confirmação** antes de ingestar qualquer conteúdo (mostra preview do texto).

### 3) Sidebar
- **Persona ativa** — dropdown para selecionar a persona em uso.
- **Upload de arquivo** — MP3, WAV, TXT, PDF, imagens.
- **Memórias** — expander com batches indexados e contagem de documentos.

## Como pedir para o Copilot executar uma tool

Use um pedido direto, sempre com 3 partes:

1. Nome da tool
2. Argumentos completos
3. Objetivo do teste

Modelo:

"Executa a tool tools/<nome>.py com os argumentos <args>. Quero validar <objetivo>."

Exemplos:

- "Executa tools/persona_manager.py --list e me mostra se a collection romano existe."
- "Executa tools/persona_manager.py --create joao para eu validar criacao de persona."
- "Executa tools/downloader.py --url <url> --persona romano e confirma o caminho final do mp3."
- "Executa tools/downloader.py --url <url> --persona romano e depois roda tools/downloader.py --status <batch_id_gerado> --persona romano."

Dica pratica:
- Se voce quiser, pode pedir tambem para eu rodar uma sequencia completa, por exemplo:
  "Roda os testes 1 a 4 da Fase 1 e me devolve os JSONs."

### Pedido encadeado (sem saber batch_id antes)

Modelo recomendado:

"Executa tools/downloader.py --url \"<url>\" --persona romano e em seguida roda tools/downloader.py --status <batch_id_gerado> --persona romano. Se ficar pending, ja roda tools/downloader.py --resume <batch_id_gerado> --persona romano."

Observacao:
- Nao precisa informar `batch_id` no primeiro pedido.
- O `batch_id` e lido automaticamente do JSON da primeira execucao.

## Ferramentas e documentacao por tool

## Notas tecnicas versionadas

- Licoes de implementacao/estabilidade de batch: `docs/firekeeper-batch-lessons.md`
- O batch agora pode armazenar `tasks` por item para representar o pipeline por etapa (`download`, `transcribe`, `chunk`, `embed`). No momento, `downloader` e `transcriber` ja escrevem nesse formato.

## tools/persona_manager.py
- Status: ✅ implementada
- Objetivo: criar, listar e deletar personas
- Entradas principais: --create, --list, --delete, --confirm
- Saida: JSON de status e metadados da persona

## tools/downloader.py + batch_manager.py
- Status: ✅ implementada
- Objetivo: baixar audios com suporte a batches e retomada
- Entradas principais: --url, --resume, --list-batches, --status, --limit
- Saida esperada: JSON com batch_id, items_processed, processed_items

### Como usar downloader.py

**1) Primeira execução — detecta playlist/item e cria batch:**

powershell
python tools/downloader.py --url "https://www.youtube.com/watch?v=XYZ" --persona romano

Resultado: 
- Batch criado em `data/batches/romano/batch_<timestamp>.md`
- Arquivo MP3 em `data/raw/romano/<batch_id>/`
- JSON com batch_id e items_processed

Exemplo real validado (SoundCloud):

powershell
python tools/downloader.py --url "https://soundcloud.com/reflexoes/232-reuniao-22-04-2026" --persona romano

Retorno validado:
- `status: done`
- `batch_id` gerado automaticamente
- arquivo salvo em `data/raw/romano/<batch_id>/232_reuniao_22042026.mp3`

**2) Retomar batch parado (para usar com cron depois):**

powershell
python tools/downloader.py --resume 20260423_142300 --persona romano

Resultado: resume processa apenas items pendentes

**3) Listar batches da persona:**

powershell
python tools/downloader.py --list-batches --persona romano

Resultado: JSON com lista de batch_ids

**4) Consultar status de um batch:**

powershell
python tools/downloader.py --status 20260423_142300 --persona romano

Resultado: JSON com pending_count, done_count, error_count

## tools/transcriber.py
- Status: ✅ implementada
- Objetivo: transcrever audio local com Whisper, gerar TXT limpo e TXT com timestamps
- Entradas principais: --input, --persona, --model, --device, --no-vad, --force
- Saida esperada: JSON com raw_file, timestamp_file, duration, language, model, device

### Como usar transcriber.py

**1) Execucao normal com default do .env:**

powershell
python tools/transcriber.py --input "data/raw/romano/<batch_id>/<arquivo>.mp3" --persona romano

Resultado:
- gera `<arquivo>_<model>_raw.txt`
- gera `<arquivo>_<model>_timestamp.txt`
- retorna JSON com `status: done`

**2) Forcar reprocessamento:**

powershell
python tools/transcriber.py --input "data/raw/romano/<batch_id>/<arquivo>.mp3" --persona romano --model small --force

Resultado:
- ignora cache local
- roda Whisper novamente

**3) Selecionar device explicitamente:**

powershell
python tools/transcriber.py --input "data/raw/romano/<batch_id>/<arquivo>.mp3" --persona romano --model small --device cuda

Resultado:
- usa GPU quando disponivel
- se `--device cuda` for pedido sem CUDA disponivel, retorna erro JSON
- com `WHISPER_DEVICE=auto`, o comportamento padrao e: usa CUDA se disponivel, senao CPU

**4) Desativar VAD:**

powershell
python tools/transcriber.py --input "data/raw/romano/<batch_id>/<arquivo>.mp3" --persona romano --no-vad

Resultado:
- pula o pre-processamento `ffmpeg silenceremove`

**5) Cache e recuperacao parcial:**

- Se `_raw` e `_timestamp` ja existirem e nao houver `--force`, retorna `status: skipped`
- Se apenas `_timestamp` existir, reconstrói `_raw` sem rodar Whisper e retorna `status: recovered_partial`
- Quando o audio pertence a um batch conhecido, a tool atualiza a task `transcribe` dentro do manifest do batch

**6) Exemplo real validado no projeto:**

powershell
python tools/transcriber.py --input "data/raw/romano/20260423_154546/232_reuniao_22042026.mp3" --persona romano --model small --force

Resultado validado:
- `status: done`
- `model: small`
- `device: cuda`
- `vad_applied: true`
- arquivos gerados:
  - `data/raw/romano/20260423_154546/232_reuniao_22042026_small_raw.txt`
  - `data/raw/romano/20260423_154546/232_reuniao_22042026_small_timestamp.txt`

## tools/playlist_extractor.py
- Status: ✅ implementada
- Objetivo: extrair itens de playlist e criar batch manifest (SEM fazer download)
- Entradas principais: --url, --persona, --limit
- Saida esperada: JSON com batch_id, total_items, items list

### Como usar playlist_extractor.py

**1) Extrair playlist sem fazer download:**

powershell
python tools/playlist_extractor.py --url "https://www.youtube.com/playlist?list=ABC" --persona romano --limit 5

Resultado:
- Batch criado em `data/batches/romano/batch_<timestamp>.md`
- JSON com total_items e items (status: pending para todos)
- **Nenhum arquivo MP3 é baixado**

**2) Depois usar downloader.py --resume para processar:**

powershell
python tools/downloader.py --resume <batch_id> --persona romano

Resultado: todos os items pendentes são baixados

## tools/intent_parser.py
- Status: ✅ implementada
- Objetivo: interpretar mensagem em linguagem natural e retornar intenção estruturada (teach/ask/list/unknown)
- Entradas principais: --message, --persona (opcional)
- Saida esperada: JSON com action, persona, url ou question conforme a ação
- Depends: Ollama (`OLLAMA_MODEL`); fallback heurístico se Ollama offline

### Como usar intent_parser.py

**1) Detectar intenção de ensinar:**

powershell
python tools/intent_parser.py --message "Guarda esse áudio na memória do Romano: https://soundcloud.com/..."

Retorno: `{"action": "teach", "persona": "romano", "url": "https://...", "note": ""}`

**2) Detectar intenção de perguntar:**

powershell
python tools/intent_parser.py --message "O que diz o Romano sobre caridade?"

Retorno: `{"action": "ask", "persona": "romano", "question": "O que diz o Romano sobre caridade?"}`

**3) Com Ollama offline — fallback heurístico:**
- Detecta URLs para `teach`, palavras-chave como "pergunta"/"o que" para `ask`
- Retorna JSON válido mesmo sem LLM

## tools/formatter.py
- Status: ✅ implementada
- Objetivo: converter batch + transcrição bruta em `.md` canônico com frontmatter YAML
- Entradas principais: --batch-id, --item-index (padrão: 0), --persona
- Saida esperada: JSON com file, id, tags, summary, metadata_source
- Depends: Ollama (`OLLAMA_METADATA_MODEL`) para extração de tags/resumo; fallback heurístico

### Como usar formatter.py

**1) Formatar item de um batch:**

powershell
python tools/formatter.py --batch-id 20260423_154546 --persona romano

Resultado:
- Lê título, URL, slug e caminho do `_raw.txt` direto do batch
- Chama `llama3.1:8b` para extrair tags, resumo e tom
- Gera `data/markdown/romano/<slug>.md` com frontmatter YAML completo
- Atualiza task `format` → `done` no batch
- Retorna JSON com `status: done`, `file`, `id`, `tags`, `summary`

**Exemplo real validado:**

powershell
python tools/formatter.py --batch-id 20260423_154546 --persona romano

Retorno validado:
- `status: done`
- `metadata_source: llm`
- Tags geradas: `mediunidade, formacao_moral, espiritismo, caracteristica_mediunica`
- Arquivo: `data/markdown/romano/232_reuniao_22042026.md`

## tools/ingestor.py
- Status: ✅ implementada
- Objetivo: quebrar `.md` em chunks, gerar embeddings e inserir no ChromaDB
- Entradas principais: --file, --collection
- Saida esperada: JSON com doc_id, chunks_inserted, collection, embedding_backend
- Depends: Ollama (`nomic-embed-text:latest`) para embeddings; fallback `local_hash`

### Como usar ingestor.py

**1) Ingerir arquivo markdown:**

powershell
python tools/ingestor.py --file data/markdown/romano/232_reuniao_22042026.md --collection romano

Resultado:
- Faz chunking do conteúdo (1500 chars, overlap 150)
- Gera embeddings com `nomic-embed-text:latest` (768 dim)
- Upsert dos chunks no ChromaDB (não duplica se mesmo `doc_id`)
- Atualiza tasks `chunk` + `embed` → `done` no batch
- Retorna JSON com `chunks_inserted` e `embedding_backend`

**Exemplo real validado:**
- 23 chunks inseridos na collection `romano`
- `embedding_backend: ollama` (768-dim)

**Atenção — dimensão de embedding:**
A dimensão é fixada na primeira inserção. Se mudar de `local_hash` (384-dim) para `ollama` (768-dim), é necessário deletar e recriar a collection:

powershell
python -c "import chromadb; c=chromadb.PersistentClient(path='data/index'); c.delete_collection('romano'); c.create_collection('romano')"

## tools/searcher.py
- Status: ✅ implementada
- Objetivo: buscar chunks relevantes por query semântica na collection ChromaDB
- Entradas principais: --query, --collection, --top-k (padrão: 5)
- Saida esperada: JSON com lista de resultados (chunk_id, doc_id, title, source_url, score, text)
- Depends: Ollama (`nomic-embed-text:latest`) para embedding da query; fallback `local_hash`

### Como usar searcher.py

**1) Busca semântica:**

powershell
python tools/searcher.py --query "formação moral do médium" --collection romano --top-k 5

Resultado: JSON com os 5 chunks mais relevantes, cada um com `score`, `text` e metadados

**Exemplo real validado:**
- Query: "formacao moral do medium"
- Top resultado: chunk 1 com trecho literal sobre "formação moral do médium"
- `embedding_backend: ollama`

## tools/qa.py
- Status: ✅ implementada
- Objetivo: responder perguntas em linguagem natural usando RAG sobre a memória da persona
- Entradas principais: --persona, --question, --top-k (padrão: 5)
- Saida esperada: JSON com answer, sources (title, source_url, chunk_index, score), chunks_used
- Depends: `searcher.py` (import direto), Ollama (`OLLAMA_MODEL`)

### Como usar qa.py

**1) Fazer pergunta a uma persona:**

powershell
python tools/qa.py --persona romano --question "O que o Romano fala sobre a formação do médium?"

Resultado:
- Busca os top-5 chunks relevantes via `searcher.py`
- Monta prompt RAG com system prompt da persona + contexto + pergunta
- Chama `llama3.1:8b` para gerar a resposta
- Retorna JSON com `answer` e `sources[]`

**2) Com topicó não indexado:**
- LLM responde honestamente que não há informação sobre o tema na memória

**3) Erros tratados:**
- Persona inexistente → `{"error": "Persona 'x' não encontrada...", "step": "qa"}`
- Ollama offline/modelo inválido → `{"error": "Ollama indisponível...", "step": "qa"}`

## Ordem de execução do pipeline completo

### Pipeline áudio/vídeo
```
1. persona_manager.py --create <nome>           # criar persona
2. downloader.py --url <url> --persona <n>      # baixar áudio + criar batch
3. transcriber.py --input <mp3> --persona <n>   # transcrever com Whisper
4. formatter.py --batch-id <id> --persona <n>   # gerar .md + extrair metadados via LLM
5. ingestor.py --file <md> --collection <n>     # chunking + embeddings + ChromaDB
6. searcher.py --query "<q>" --collection <n>   # validar busca semântica
7. qa.py --persona <n> --question "<q>"         # resposta RAG via LLM
```

### Pipeline website
```
1. site_analyzer.py --url <url> --persona <n> --max-scrolls 5 --max-depth 1
2. formatter.py --batch-id <id> --persona <n>
3. ingestor.py --file <md> --collection <n>
```

### Pipeline arquivo local
```
1. uploader.py --file <arquivo> --persona <n>   # MP3, PDF, TXT, imagem
2. [transcriber.py ...]                          # apenas se audio
3. formatter.py --batch-id <id> --persona <n>
4. ingestor.py --file <md> --collection <n>
```

### Para perguntas em linguagem natural (via app):

```
intent_parser.py --message "<texto>"  # detecta ação
  ├─ action: teach         → downloader ou site_analyzer → transcriber → formatter → ingestor
  ├─ action: ask           → qa.py
  ├─ action: create_persona → persona_manager.py --create
  └─ action: confirm/reject → confirma ou cancela action pendente
```

## tools/site_analyzer.py
- Status: ✅ implementada
- Objetivo: extrair conteúdo de websites via browser headless (Playwright) + visão (Ollama)
- Entradas principais: --url, --persona, --max-scrolls, --max-clicks, --max-depth, --mobile/--no-mobile
- Saída esperada: JSON com batch_id, pages_visited, content_chars
- Depends: Playwright (Chromium), Ollama vision (`OLLAMA_VISION_MODEL`), Pillow

### Como usar site_analyzer.py

**1) Analisar site com configuração padrão (mobile, profundidade 0):**

powershell
python tools/site_analyzer.py --url "https://www.exemplo.com.br" --persona romano

Resultado:
- Abre o site em viewport mobile 390x844 (iPhone)
- Captura screenshots a cada scroll
- Envia screenshots para Ollama vision (describi da cena + links relevantes)
- Extrai texto completo do DOM (JavaScript-rendered)
- Cria batch em `data/batches/romano/batch_<id>.md`
- Retorna JSON com batch_id

**2) Seguir links (crawl multi-página):**

powershell
python tools/site_analyzer.py --url "https://www.exemplo.com.br" --persona romano --max-depth 2 --max-clicks 5

Resultado: visita até 5 links por página, até 2 níveis de profundidade

**3) Modo desktop:**

powershell
python tools/site_analyzer.py --url "https://..." --persona romano --no-mobile

**Comportamentos resilientes:**
- Goto cascade: `domcontentloaded`(20s) → `load`(30s) → `commit`(15s) — nunca usa `networkidle`
- Se DOM < 100 chars, aguarda 2s e tenta novamente (sites JS-heavy)
- Timeout 20s no Ollama vision → restart automático do processo Ollama (`taskkill` + `ollama serve`)
- LLaVA retorna apenas `description` e `relevant_links` (sem OCR)
- Texto principal vem do DOM (`document.body.innerText`), não da visão

## tools/uploader.py
- Status: ✅ implementada
- Objetivo: receber arquivo local e criar batch manifest com itens prontos para o pipeline
- Entradas principais: --file, --persona, --type (auto|audio|text|pdf|image)
- Saída esperada: JSON com batch_id, source_type, total_items, needs_transcription
- Depends: PyMuPDF (PDF), Ollama vision (imagem), python-dotenv

### Como usar uploader.py

**1) Upload de MP3:**

powershell
python tools/uploader.py --file "caminho/para/audio.mp3" --persona romano

Resultado: cria 1 item no batch com `transcribe: pending`; em seguida rodar transcriber.py

**2) Upload de PDF:**

powershell
python tools/uploader.py --file "relatorio.pdf" --persona romano

Resultado: extrai texto por faixa de páginas, cria múltiplos itens no batch (1 por seção)

**3) Upload de TXT grande:**

powershell
python tools/uploader.py --file "artigo.txt" --persona romano --chars-per-section 5000

Resultado: divide em seções de 5000 chars, cada uma vira 1 item no batch

**4) Upload de imagem:**

powershell
python tools/uploader.py --file "foto.jpg" --persona romano

Resultado: Ollama vision descreve a imagem; descrição vira o conteúdo do item no batch

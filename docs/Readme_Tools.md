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

O que acontece:
- Cria o arquivo personas/romano.md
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

## tools/metadata_analyzer.py
- Status: pendente
- Objetivo: gerar metadados (modo heuristico local, por enquanto)
- Entradas principais: --title, --transcript, --persona
- Saida esperada: JSON com tags, summary, connections, speaker_tone

## tools/formatter.py
- Status: pendente
- Objetivo: gerar markdown canonico com frontmatter
- Entradas principais: --transcript, --metadata, --persona, --title, --source-url, --batch-id
- Saida esperada: JSON com file e id

## tools/ingestor.py
- Status: pendente
- Objetivo: quebrar conteudo em chunks e inserir no ChromaDB
- Entradas principais: --file, --collection
- Saida esperada: JSON com doc_id, chunks_inserted, collection

## tools/searcher.py
- Status: pendente
- Objetivo: buscar chunks relevantes por query na collection
- Entradas principais: --query, --collection, --top-k
- Saida esperada: JSON com lista de resultados

## Ordem de implementacao recomendada

1. tools/persona_manager.py
2. tools/downloader.py
3. tools/transcriber.py
4. tools/playlist_extractor.py
5. tools/metadata_analyzer.py
6. tools/formatter.py
7. tools/ingestor.py
8. tools/searcher.py

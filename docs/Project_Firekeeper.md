# Projeto Firekeeper — Blueprint

Este documento é o **blueprint definitivo** do Firekeeper, um sistema de memória por IA para uso pessoal. A premissa é simples: **app standalone no Windows + scripts Python como ferramentas**. Sem Docker, sem microserviços, sem complexidade de rede.

---

## 🎯 Conceito Central

O sistema é construído em torno de dois eixos:

1. **Treinar uma Persona** — Alimentar a memória de uma entidade com conteúdo de áudio/vídeo da internet.
2. **Invocar uma Persona** — Conversar com essa entidade, que responde baseada exclusivamente na sua base de conhecimento.

Cada persona é definida por dois elementos:
- Um **system prompt** (arquivo em `personas/`) que define sua voz, tom e comportamento.
- Uma **collection isolada no ChromaDB** que contém apenas os vetores referentes a ela.

---

## 🏛️ Arquitetura do Sistema

O Firekeeper é um **app standalone Streamlit** (`app.py`) que orquestra um conjunto de tools Python. Não há agentes externos — tudo roda localmente.

### Camadas

```
[Usuário]
    ↓ linguagem natural
[app.py — Streamlit]
    ├─ intent_parser.py  (interpreta o comando)
    ├─ Pipeline de Treino:
    │     downloader → transcriber → formatter → ingestor
    └─ Pipeline de Invocação:
          qa.py → searcher.py → ChromaDB → Ollama LLM
[Modelos locais — Ollama]
    ├─ llama3.1:8b        (LLM principal)
    └─ nomic-embed-text  (embeddings)
[Whisper] (transcrição offline, sem Ollama)
```

### Personas

Cada persona é definida por dois elementos:
- Um **system prompt** (arquivo em `personas/`) que define sua voz, tom e comportamento.
- Uma **collection isolada no ChromaDB** que contém apenas os vetores referentes a ela.

---

## 🔄 Fluxo 1: Treinar uma Persona

### Comando do usuário (exemplo):
> *"Guarda esse áudio na memória do Irmão Romano: https://soundcloud.com/..."*

### Pipeline completo:

```
[1] intent_parser.py --message "<mensagem>"
        └─► detecta action: teach, persona: romano, url: https://...

[2] downloader.py --url <URL> --persona romano
        └─► cria data/batches/romano/batch_<id>.md
        └─► data/raw/romano/<batch_id>/<slug>.mp3

[3] transcriber.py --input <arquivo.mp3> --persona romano
        └─► data/raw/romano/<batch_id>/<slug>_small_raw.txt
        └─► data/raw/romano/<batch_id>/<slug>_small_timestamp.txt
        └─► atualiza task `transcribe` no batch manifest

[4] formatter.py --batch-id <id> --persona romano
        └─► chama llama3.1:8b para extrair tags, resumo e tom
        └─► gera data/markdown/romano/<slug>.md com frontmatter YAML
        └─► atualiza task `format` no batch manifest

[5] ingestor.py --file <arquivo.md> --collection romano
        └─► chunking (1500 chars, overlap 150)
        └─► embeddings nomic-embed-text (768-dim via Ollama)
        └─► upsert no ChromaDB collection "romano"
        └─► atualiza tasks `chunk` + `embed` no batch manifest
```

### Ao final do pipeline:
- Batch manifest atualizado com todas as tasks `done`.
- O conteúdo está indexado e pronto para busca semântica.

---

## 🗣️ Fluxo 2: Invocar uma Persona

### Comando do usuário (exemplo):
> *"O que diz o Irmão Romano sobre caridade?"*

### Pipeline:

```
[1] intent_parser.py --message "<pergunta>"
        └─► detecta action: ask, persona: romano, question: "..."

[2] qa.py --persona romano --question "<pergunta>" --top-k 5
        └─► lê system prompt de personas/romano.md
        └─► searcher.py --query "<pergunta>" --collection romano --top-k 5
              └─► embedding da query (nomic-embed-text)
              └─► busca vetorial no ChromaDB
              └─► retorna top-5 chunks com score e metadados
        └─► monta prompt RAG: system_prompt + chunks + pergunta
        └─► chama llama3.1:8b via Ollama
        └─► retorna JSON com answer + sources[]
```

---

## 🛠️ Ferramentas Core

Todas as tools em `tools/` seguem o contrato: **argumentos CLI simples → JSON no stdout**.

| Tool | Função |
| :--- | :--- |
| `tools/intent_parser.py` | Interpreta mensagem em linguagem natural → JSON com action (teach/ask/list). |
| `tools/playlist_extractor.py` | Extrai URLs e títulos de playlist/canal (yt-dlp). Gera o batch manifest. |
| `tools/downloader.py` | Baixa áudio de URL única via yt-dlp → MP3. |
| `tools/transcriber.py` | Transcreve MP3 com Whisper local → `_raw.txt` + `_timestamp.txt`. |
| `tools/formatter.py` | Gera MD canônico com frontmatter YAML + extrai tags/resumo via LLM usando um loop por item. Suporta texto ou áudio. |
| `tools/ingestor.py` | Chunking + embeddings (nomic-embed-text) → ChromaDB na collection da persona. |
| `tools/searcher.py` | Busca RAG em uma collection específica → JSON com chunks ranqueados por score. |
| `tools/qa.py` | RAG completo: searcher + prompt + LLM → resposta em linguagem natural + sources. |
| `tools/persona_manager.py` | Criar, listar e deletar personas (pasta, `personas/<nome>.md`, collection). |
| `tools/batch_manager.py` | Gerencia os manifests em YAML para lidar com o status (`download`, `transcribe`, `format`, `chunk`, `embed`). |
| `tools/uploader.py` | *(Fase 13)* Upload e parsing de arquivos locais como MP3, PDF e TXT. |
| `tools/preflight.py` | *(Fase 14)* Confirmação contextual e override de metadados antes de injetar no pipeline. |

---

## 📂 Estrutura de Pastas

```text
workspace/
├── tools/                          # Scripts Python do pipeline
│   ├── intent_parser.py
│   ├── persona_manager.py
│   ├── batch_manager.py
│   ├── playlist_extractor.py
│   ├── downloader.py
│   ├── uploader.py                 # (Fase 13 - Em breve)
│   ├── preflight.py                # (Fase 14 - Em breve)
│   ├── transcriber.py
│   ├── formatter.py
│   ├── ingestor.py
│   ├── searcher.py
│   └── qa.py
│
├── personas/                       # Definições das personas treináveis
│   ├── romano.md                   # System prompt + metadados da persona
│   └── <nova_persona>.md
│
├── data/
│   ├── raw/{persona}/              # MP3 + TXT brutos, organizados por persona
│   │   └── {batch_id}/
│   ├── markdown/{persona}/         # MDs canônicos com frontmatter
│   ├── batches/{persona}/          # Manifestos de batch (job tracker + retomabilidade)
│   │   └── batch_<id>.md
│   ├── index/                      # ChromaDB (collections por persona)
│   └── logs/                       # Logs de execução do pipeline
│
├── docs/
│   └── Project_Firekeeper.md       # Este blueprint
```

---

## 📄 Formato: Persona Definition File (`personas/<nome>.md`)

Cada persona é definida por um arquivo com dois blocos:

```markdown
---
name: romano
collection: romano
created: 2026-04-12
tags_domain: [espiritismo, filosofia espírita, mediunidade, caridade]
---

## System Prompt

Você é o Irmão Romano, um orientador espiritual sereno e sábio. Suas respostas
são baseadas exclusivamente no conteúdo que lhe foi ensinado. Você fala com
calma, profundidade e amor fraternal. Quando não encontrar resposta na sua
base de conhecimento, seja honesto — diga que aquilo ainda não foi ensinado a
você. Nunca invente ou especule além do que foi transcrito.

## Instrução de Ferramenta

Antes de qualquer resposta substantiva, você DEVE acionar:
`tools/searcher.py --query "<pergunta>" --collection romano --top_k 5`
Baseie sua resposta exclusivamente nos chunks retornados.
```

---

## �️ Hardware de Referência

Este projeto foi validado recentemente em:
- **Windows** com `.venv`
- **GPU:** NVIDIA GeForce RTX 3070 Ti Laptop GPU
- **Whisper:** `small` em `cuda` com `fp16=true`

Blueprint original de dimensionamento:
- **CPU:** Xeon 2680v4 (14c/28t, Broadwell)
- **RAM:** 32GB
- **GPU:** classe 8GB VRAM

**Fator limitante:** VRAM (8GB). Modelos e transcrição devem ser escolhidos para caber nesse limite. O Ollama faz offload automático para RAM quando necessário, com custo de velocidade.

---

## 🧠 Modelos Recomendados

### Linguagem (Ollama)

| Modelo | VRAM (Q4_K_M) | Uso | Comando |
| :--- | :--- | :--- | :--- |
| `qwen2.5:7b` | ~4.5GB | Alternativa em PT-BR. | `ollama pull qwen2.5:7b` |
| `llama3.1:8b` | ~5.0GB | **Principal atual** — formatter, qa, intent_parser. | `ollama pull llama3.1:8b` |
| `qwen2.5:14b` | ~8.9GB | Raciocínio mais profundo. Extrapola VRAM — Ollama faz offload para RAM. Mais lento, bom para metadata em background. | `ollama pull qwen2.5:14b` |

### Embeddings (ChromaDB)

| Modelo | VRAM | Uso | Comando |
| :--- | :--- | :--- | :--- |
| `nomic-embed-text` | ~0.3GB | **Obrigatório** — embeddings para RAG. Multilingue, excelente em textos longos PT-BR. | `ollama pull nomic-embed-text` |

### Transcrição (Whisper — roda direto via Python, fora do Ollama)

| Modelo | VRAM | Uso |
| :--- | :--- | :--- |
| `whisper medium` | ~1.5GB | **Pipeline automático** — velocidade equilibrada, boa qualidade. |
| `whisper large-v3` | ~3.2GB | **Manual / qualidade máxima** — rodar separado, não ao mesmo tempo que o Ollama. |

> **Combinação recomendada para uso simultâneo:** `qwen2.5:7b` (~4.5GB) + `nomic-embed-text` (~0.3GB) + `whisper medium` (~1.5GB) = **~6.3GB VRAM** — margem confortável.

---

## ⚙️ Configuração do Ambiente (`.env`)

Todas as tools leem configuração via arquivo `.env` na raiz do workspace. Isso permite trocar modelos sem tocar no código.

```env
# Ollama
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=llama3.1:8b
OLLAMA_EMBED_MODEL=nomic-embed-text:latest
OLLAMA_METADATA_MODEL=llama3.1:8b

# Whisper
WHISPER_MODEL=small
WHISPER_DEVICE=auto

# Caminhos
DATA_DIR=data
PERSONAS_DIR=personas

# ChromaDB
CHROMADB_PATH=data/index
EMBEDDING_BACKEND=ollama
METADATA_BACKEND=ollama
```

---

## 🛠️ Requisitos do Ambiente (Windows)

1. **Python 3.10+** com ambiente virtual em `.venv`.
2. **FFmpeg** no PATH — instalar via `winget install -e --id Gyan.FFmpeg`.
3. **Ollama** instalado e rodando — `winget install Ollama.Ollama`.
4. **Dependências Python:**
   ```
        --extra-index-url https://download.pytorch.org/whl/cu126
        torch==2.11.0+cu126
   yt-dlp
   openai-whisper
   chromadb
   langchain
   langchain-community
   ollama
   python-frontmatter
   python-dotenv
   ```

---

## 💡 Princípios de Implementação

1. **JSON-in, JSON-out:** Todas as tools aceitam argumentos CLI e retornam JSON no stdout. Em erro: `{"error": "mensagem", "step": "nome_da_tool"}`. Nunca texto livre.
2. **Retomabilidade:** O batch manifest é a fonte da verdade para o progresso de um job. O app sempre relê o manifesto antes de iniciar para pular itens e tasks já processados.
3. **Isolamento por persona:** Cada persona tem sua própria subpasta em `data/` e sua própria collection no ChromaDB. Uma persona nunca acessa dados de outra.
4. **Batch manifest como índice canônico:** Cada tool lê e atualiza suas tasks (`download`, `transcribe`, `format`, `chunk`, `embed`) no manifesto.
5. **Logs sempre:** Toda execução registrada em `data/logs/`. Nenhuma ação deve ocorrer em silêncio.

---

## ✅ Checklist de Bootstrap (Novo Workspace)

**1. Ambiente base:**
- [ ] Criar ambiente virtual Python: `python -m venv .venv`
- [ ] Instalar dependências: `pip install yt-dlp openai-whisper chromadb langchain langchain-community ollama python-frontmatter python-dotenv`
- [ ] Instalar FFmpeg: `winget install -e --id Gyan.FFmpeg`
- [ ] Instalar Ollama: `winget install Ollama.Ollama`

**2. Modelos Ollama:**
- [ ] `ollama pull llama3.1:8b`
- [ ] `ollama pull nomic-embed-text:latest`
- [ ] Verificar: `ollama list`

**3. Configuração:**
- [ ] Criar arquivo `.env` na raiz do workspace com as variáveis de configuração
- [ ] Criar estrutura de pastas base (`tools/`, `personas/`, `data/`)

**4. Tools implementadas (ordem de dependência):**
- [x] `tools/persona_manager.py`
- [x] `tools/downloader.py`
- [x] `tools/transcriber.py`
- [x] `tools/playlist_extractor.py`
- [x] `tools/intent_parser.py`
- [x] `tools/formatter.py`
- [x] `tools/ingestor.py`
- [x] `tools/searcher.py`
- [x] `tools/qa.py`
- [x] `app.py` (Streamlit)

**5. Testes:**
- [ ] Criar primeira persona: `python tools/persona_manager.py --create romano`
- [ ] Testar pipeline com 1 URL única antes de playlist

---

> **Princípio do projeto:** A complexidade fica nas tools, não no app. As tools são modulares, testáveis e encadeáveis. O app é apenas a interface.

# � Projeto OpenClaw — Blueprint do Novo Workspace (Windows Nativo)

Este documento é o **blueprint definitivo** para construir o ecossistema de IA pessoal a partir do zero. A premissa é simples: **OpenClaw no Windows + scripts Python como ferramentas**. Sem Docker, sem microserviços, sem complexidade de rede.

---

## 🎯 Conceito Central

O sistema é construído em torno de dois eixos:

1. **Treinar uma Persona** — Alimentar a memória de uma entidade com conteúdo de áudio/vídeo da internet.
2. **Invocar uma Persona** — Conversar com essa entidade, que responde baseada exclusivamente na sua base de conhecimento.

Cada persona é definida por dois elementos:
- Um **system prompt** (arquivo em `personas/`) que define sua voz, tom e comportamento.
- Uma **collection isolada no ChromaDB** que contém apenas os vetores referentes a ela.

---

## 🏛️ Arquitetura de Agentes

O sistema tem **dois agentes no OpenClaw**, com papéis muito distintos:

### Agente 1: Firekeeper (Interface Principal)
A Firekeeper é a porta de entrada do usuário. Ela **não executa tarefas pesadas diretamente** — ela entende a intenção do usuário, orquestra o fluxo e apresenta os resultados.

Ela possui dois **arautos** — modos de comunicação que ela pode adotar conforme o contexto:
- **Moon** — Voz contemplativa, poética e simbólica. Para assuntos emocionais, filosóficos ou reflexivos.
- **Sun** — Voz direta, analítica e estratégica. Para planejamento, análise e execução prática.

> Os arautos não são agentes separados e não possuem base de dados própria. São apenas variações de tom da Firekeeper, ativadas por contexto ou por pedido explícito do usuário.

**System Prompt da Firekeeper (base):**
> Você é Firekeeper, guardiã do conhecimento e interface principal deste sistema. Você recebe comandos do usuário, decide se a ação é de **treino** (adicionar memória a uma persona) ou de **invocação** (conversar com uma persona). Para treino, você instrui o Agente de Terminal com o pipeline completo. Para invocação, você carrega o system prompt da persona solicitada, executa a busca RAG na collection dela e responde em sua voz. Quando o assunto pede profundidade emocional, você pode adotar o tom Moon. Quando pede análise clara, adote o tom Sun. Seja sempre precisa, serena e confiável.

---

### Agente 2: Terminal Agent (Executor Self-Healing)
Este agente opera em background. Sua única responsabilidade é **executar o pipeline de tools** com autonomia total.

**Acesso:** Leitura/Escrita completa no sistema de arquivos e execução de comandos no PowerShell/CMD.

**System Prompt do Terminal Agent:**
> Você é um agente executor autônomo. Sua função é rodar scripts Python da pasta `tools/` em sequência, conforme instruído. Regras absolutas:
> 1. **Self-Healing:** Se um comando falhar por dependência ausente (ex: `ffmpeg is not recognized`, `ModuleNotFoundError`), você NÃO para. Leia o erro, instale a dependência (`winget install` ou `pip install`), confirme a instalação e reexecute o comando original.
> 2. **Retomabilidade:** Antes de iniciar qualquer batch, leia o arquivo de manifesto em `data/batches/`. Se existir, pule os itens com `status: done` e processe apenas os `pending` ou `error`.
> 3. **Criação de Ferramentas:** Se for solicitada uma tarefa para a qual não existe tool em `tools/`, você tem permissão para criar um novo script Python nessa pasta, testá-lo e usá-lo.
> 4. **Saída padronizada:** Toda tool retorna JSON no stdout. Em erro, retorne `{"error": "descrição", "step": "nome_da_tool"}`. Nunca retorne texto livre.
> 5. **Logs:** Toda execução popula `data/logs/{data}.log` com timestamp, tool chamada, args e resultado.

---

## 🔄 Fluxo 1: Treinar uma Persona

### Comando do usuário (exemplo):
> *"Firekeeper, adiciona esta playlist do SoundCloud à memória do Irmão Romano."*

### Pipeline completo:

```
[1] playlist_extractor.py --url <URL> --persona romano
        └─► cria data/batches/romano/batch_<id>.md
            ┌────────────────────────────────────────────────┐
            │ batch_id: 20260412_001                         │
            │ persona: romano                                │
            │ source_url: https://soundcloud.com/...         │
            │ items:                                         │
            │   - title: "A Fé e o Livre Arbítrio"           │
            │     url: https://...                           │
            │     status: pending                            │
            │   - title: "Caridade e Evolução"               │
            │     url: https://...                           │
            │     status: pending                            │
            └────────────────────────────────────────────────┘

[Para cada item pending no manifesto:]

[2] downloader.py --url <item.url> --persona romano --batch <batch_id>
        └─► data/raw/romano/<batch_id>/<slug_titulo>.mp3

[3] transcriber.py --input <arquivo.mp3> --persona romano --model <modelo> --device auto
        └─► data/raw/romano/<batch_id>/<slug_titulo>_<modelo>_raw.txt
        └─► data/raw/romano/<batch_id>/<slug_titulo>_<modelo>_timestamp.txt
        └─► atualiza task `transcribe` no batch (`processing` → `done`/`skipped`)

[4] metadata_analyzer.py --title <item.title> --transcript <arquivo.txt> --persona romano
        └─► consulta ChromaDB collection "romano" por conexões existentes
        └─► usa Ollama local para extrair tópicos, tags, resumo e conexões
        └─► retorna JSON:
            {
              "tags": ["fé", "livre arbítrio", "evolução espiritual"],
              "series_id": "batch_20260412_001",
              "summary": "Reflexão sobre o papel da fé como força motriz...",
              "connections": ["doc_id_romano_42", "doc_id_romano_17"],
              "speaker_tone": "didático"
            }

[5] formatter.py --transcript <arquivo.txt> --metadata <json> --persona romano
        └─► data/markdown/romano/<slug_titulo>.md
            ┌────────────────────────────────────────────────┐
            │ ---                                            │
            │ id: <uuid>                                     │
            │ persona: romano                                │
            │ title: "A Fé e o Livre Arbítrio"               │
            │ source_url: https://...                        │
            │ series_id: batch_20260412_001                  │
            │ date: 2026-04-12                               │
            │ tags: [fé, livre arbítrio, evolução espiritual] │
            │ summary: "Reflexão sobre o papel da fé..."     │
            │ connections: [doc_id_42, doc_id_17]            │
            │ hash: sha256:...                               │
            │ status: ready                                  │
            │ ---                                            │
            │ [texto transcrito limpo]                       │
            └────────────────────────────────────────────────┘

[6] ingestor.py --file <arquivo.md> --collection romano
        └─► chunking + embeddings → ChromaDB collection "romano"

[7] Atualiza batch manifest por etapa:
        item.tasks.download = done
        item.tasks.transcribe = done
        ...
        (se error em qualquer step: registra a task com `error` e guarda mensagem)
```

### Ao final do batch:
- Manifesto atualizado com status final de cada item.
- Um resumo das conexões encontradas entre os novos documentos e a base existente é exibido pela Firekeeper.

---

## 🗣️ Fluxo 2: Invocar uma Persona

### Comando do usuário (exemplo):
> *"Firekeeper, quero conversar com o Irmão Romano sobre caridade."*

### Pipeline:

```
[1] Firekeeper carrega personas/romano.md
        └─► lê system prompt da persona

[2] searcher.py --query "caridade" --collection romano --top_k 5
        └─► retorna JSON com chunks mais relevantes + metadados (título, série, conexões)

[3] Firekeeper monta o contexto:
        system prompt do Romano + chunks RAG → gera resposta

[4] Resposta entregue ao usuário no tom/voz do Irmão Romano.
        (Firekeeper continua gerenciando a sessão — pode pedir mais contexto
         ou buscar em outras queries automaticamente se a primeira não for suficiente)
```

---

## 🛠️ Ferramentas Core (Fase 1)

Todas as tools em `tools/` seguem o contrato: **argumentos CLI simples → JSON no stdout**.

| Tool | Função |
| :--- | :--- |
| `tools/playlist_extractor.py` | Extrai URLs individuais e títulos de playlist/canal (yt-dlp). Gera o batch manifest. |
| `tools/downloader.py` | Baixa áudio de URL única via yt-dlp → MP3. |
| `tools/transcriber.py` | Transcreve MP3 com Whisper local → `_raw.txt` + `_timestamp.txt`, com VAD, cache e selecao `auto|cuda|cpu`. |
| `tools/metadata_analyzer.py` | Analisa título + transcrição via Ollama + RAG cross-ref → JSON de metadados sugeridos. |
| `tools/formatter.py` | Gera MD canônico com frontmatter YAML a partir do TXT + metadata JSON. |
| `tools/ingestor.py` | Chunking + embeddings → ChromaDB na collection da persona. |
| `tools/searcher.py` | Busca RAG em uma collection específica → JSON com chunks. |
| `tools/persona_manager.py` | Criar, listar e deletar personas (gera pasta, arquivo `personas/<nome>.md`, registra collection). |

---

## 📂 Estrutura de Pastas

```text
workspace/
├── tools/                          # Scripts executáveis pelo Terminal Agent
│   ├── playlist_extractor.py
│   ├── downloader.py
│   ├── transcriber.py
│   ├── metadata_analyzer.py
│   ├── formatter.py
│   ├── ingestor.py
│   ├── searcher.py
│   └── persona_manager.py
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
│   └── logs/                       # Logs de execução do Terminal Agent
│
├── docs/
│   └── PROJETO_OPENCLAW.md         # Este blueprint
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
| `qwen2.5:7b` | ~4.5GB | **Principal** — Firekeeper, metadata_analyzer, personas. Melhor PT-BR nessa faixa. | `ollama pull qwen2.5:7b` |
| `llama3.1:8b` | ~5.0GB | Alternativa sólida se preferir Llama. | `ollama pull llama3.1:8b` |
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
OLLAMA_MODEL=qwen2.5:7b
OLLAMA_EMBED_MODEL=nomic-embed-text

# Whisper
WHISPER_MODEL=small
WHISPER_DEVICE=auto

# Caminhos
DATA_DIR=data
PERSONAS_DIR=personas

# ChromaDB
CHROMADB_PATH=data/index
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
2. **Retomabilidade:** O batch manifest é a fonte da verdade para o progresso de um job. O Terminal Agent sempre relê o manifesto antes de iniciar para pular itens e tasks já processados.
3. **Isolamento por persona:** Cada persona tem sua própria subpasta em `data/` e sua própria collection no ChromaDB. Uma persona nunca acessa dados de outra.
4. **Título como âncora de contexto:** O título do áudio/vídeo é o metadado mais importante antes da transcrição e deve sempre ser passado ao `metadata_analyzer.py`.
5. **Logs sempre:** O Terminal Agent registra toda execução em `data/logs/`. Nenhuma ação deve ocorrer em silêncio.
6. **Self-Healing:** Dependências ausentes são instaladas automaticamente pelo Terminal Agent. O fluxo nunca para por causa de um `pip install` faltando.

---

## ✅ Checklist de Bootstrap (Novo Workspace)

**1. Ambiente base:**
- [ ] Criar ambiente virtual Python: `python -m venv .venv`
- [ ] Instalar dependências: `pip install yt-dlp openai-whisper chromadb langchain langchain-community ollama python-frontmatter python-dotenv`
- [ ] Instalar FFmpeg: `winget install -e --id Gyan.FFmpeg`
- [ ] Instalar Ollama: `winget install Ollama.Ollama`

**2. Modelos Ollama:**
- [ ] `ollama pull qwen2.5:7b`
- [ ] `ollama pull nomic-embed-text`
- [ ] Verificar: `ollama list`

**3. Configuração:**
- [ ] Criar arquivo `.env` na raiz do workspace com as variáveis de configuração
- [ ] Criar estrutura de pastas base (`tools/`, `personas/`, `data/`)

**4. Tools (implementar nesta ordem):**
- [ ] `tools/persona_manager.py` — primeiro, pois cria as collections no ChromaDB
- [ ] `tools/downloader.py`
- [X] `tools/transcriber.py`
- [ ] `tools/playlist_extractor.py`
- [ ] `tools/metadata_analyzer.py`
- [ ] `tools/formatter.py`
- [ ] `tools/ingestor.py`
- [ ] `tools/searcher.py`

**5. Testes:**
- [ ] Criar primeira persona: `python tools/persona_manager.py --create romano`
- [ ] Testar pipeline com 1 URL única antes de playlist
- [ ] Testar Self-Healing: rodar com FFmpeg ausente e verificar se o Terminal Agent instala e retoma

**6. OpenClaw:**
- [ ] Configurar agente Firekeeper com o system prompt deste documento
- [ ] Configurar agente Terminal com as regras de Self-Healing e retomabilidade

---

> **Princípio do projeto:** A complexidade fica nas tools, não nos agentes. Os agentes são simples e autônomos. As tools são modulares, testáveis e encadeáveis.

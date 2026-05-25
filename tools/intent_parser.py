#!/usr/bin/env python3
"""Parse user intent from natural language input.

CLI actions:
- --message "<text>"  — free text from user
- --persona <name>    — (optional) active persona context
- --chat-context <txt> — (optional) compact recent chat transcript for disambiguation

Output contract:
- Success: JSON in stdout with enriched intent fields
- Error: {"error": "...", "step": "intent_parser"}

Actions:
  teach:          {"action":"teach",          "persona":"...", "url":"...", "note":"", "source":"llm|heuristic", ...enriched}
  ask:            {"action":"ask",            "persona":"...", "question":"...",       "source":"...", ...enriched}
  list:           {"action":"list",           "persona":"...",                         "source":"...", ...enriched}
  confirm:        {"action":"confirm", ...enriched}
  reject:         {"action":"reject",  ...enriched}
  create_persona: {"action":"create_persona", "name":"...", "description":"...",      "source":"...", ...enriched}
  search_web:     {"action":"search_web",     "persona":"...", "query":"...",          "source":"...", ...enriched}
  summarize_memory: {"action":"summarize_memory", ...enriched}
  lobotomize:     {"action":"lobotomize",     "persona":"...", "query":"...",          "source":"...", ...enriched}
  unknown:        {"action":"unknown",        "raw_message":"...", "suggestion":"...", "source":"...", ...enriched}

Enriched fields added to every action (for meta_planner integration):
  goal            : string summarising what user wants to accomplish
  entities        : dict of extracted named entities
  context         : additional context extracted from message
  constraints     : list of constraint strings
  requires_plan   : bool — True when the intent needs a multi-step plan
  plan_id_to_resume : str | None — filled when user resumes a standby plan
  detected_sources  : list[str] — URLs or file paths found in the message
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "intent_parser"

URL_PATTERN = re.compile(r"https?://\S+")

# Detects when user is resuming a previously created plan
PLAN_RESUME_PATTERN = re.compile(
    r"\b(retoma[rr]?|continua[rr]?|resume|volta[rr]?|seguir?|prossegui[rr]?)\b.{0,40}"
    r"\b(plano|tarefa|processo|pipeline)\b"
    r"|\b(aqui\s+(?:est[aá]o?|segue[ms]?)|manda[nd]o|enviand[oa])\b.{0,60}"
    r"\b(arquivos?|pdfs?|links?|fontes?|urls?)\b",
    re.IGNORECASE,
)

# Actions that always require a multi-step plan
_PLAN_REQUIRED_ACTIONS = {"teach", "search_web", "summarize_memory"}
# Actions that never require a plan
_PLAN_NOT_REQUIRED_ACTIONS = {"confirm", "reject", "list", "create_persona", "lobotomize"}

# Detecta intenção de treinar com arquivos locais (sem URL)
LOCAL_FILE_PATTERN = re.compile(
    r"\b(mp3s?|áudios?|audios?|arquivos?|pdfs?|docs?|planilhas?|v[ií]deos?|wavs?|m4as?|oggs?)\b"
    r"|\b(tenho\s+(?:aqui|local|no\s+pc|na\s+m[aá]quina)|vou\s+(?:enviar|mandar|subir|upload)\b)"
    r"|\b(upload|enviar\s+(?:arquivos?|mp3|áudio|pdf)|arquivos?\s+locais?)\b",
    re.IGNORECASE,
)

TEACH_KEYWORDS = re.compile(
    r"\b(guarda|salva|adiciona|aprende|memoriza|ensina|registra|coloca na mem[oó]ria|adicione|aprenda)\b",
    re.IGNORECASE,
)
ASK_KEYWORDS = re.compile(
    r"\b(o que|como|quando|por que|porque|qual|quem|onde|diz|fala|explica|conta|sabe sobre|me fala)\b|\?",
    re.IGNORECASE,
)
LIST_KEYWORDS = re.compile(
    r"\b(lista|listar|ver|mostrar|mostra|mem[oó]rias|o que (você|vc) sabe|o que foi ensinado|quais mem[oó]rias)\b",
    re.IGNORECASE,
)
CONFIRM_KEYWORDS = re.compile(
    r"^(sim|s|pode|vai|ok|confirma|confirmo|guarda|salva|yes|bora|manda ver)$",
    re.IGNORECASE,
)
REJECT_KEYWORDS = re.compile(
    r"^(n[aã]o|n|cancela|para|desiste|esquece|ignora|no|deixa)$",
    re.IGNORECASE,
)
CREATE_PERSONA_KEYWORDS = re.compile(
    r"(?:\b(cria|criar|crie|adiciona|adicione|cadastra|cadastre)\b.{0,30}\b(persona|assistente|agente)\b)"
    r"|(?:^\s*(nova|novo)\s+(persona|assistente|agente)\b)",
    re.IGNORECASE,
)
SEARCH_WEB_KEYWORDS = re.compile(
    r"\b(pesquisa|pesquisar|busca|buscar|procura|procurar|googl[ae]|search)\b.{0,50}"
    r"\b(internet|web|online|net|google|bing|duckduckgo)\b"
    r"|\b(busca|pesquisa|procura)\b.{0,40}\b(sobre|por|a respeito de)\b",
    re.IGNORECASE,
)

# Detecta pedidos de apagar memória (intent lobotomize)
LOBOTOMIZE_KEYWORDS = re.compile(
    r"\b(lobotomiz[ae]r?)\b"
    r"|\b(apag[ao]?|delet[ao]?|remov[ao]?|limp[ao]?|zer[ao]?|esquecer?)\b.{0,60}"
    r"\b(mem[oó]ri[ao]s?|o que (?:voc[eê]|vc|tu) (?:guardou|salvou|sabe|aprendeu)|tudo(?:\s+que)?|dados?)\b",
    re.IGNORECASE,
)

# Detecta pedidos de buscar SOMENTE na memória (bloqueia search_web)
MEMORY_ONLY_KEYWORDS = re.compile(
    r"\b(apenas|somente|só|exclusivamente)\b.{0,30}\b(memória|mem[oó]ria|mem)\b"
    r"|\bna\s+(sua\s+)?mem[oó]ria\b"
    r"|\b(não\s+)?(?:procure|pesquise|busque|vá|acesse)\b.{0,30}\b(internet|web|online)\b"
    r"|\bsem\s+(ir\s+(?:para|na)\s+)?(internet|web|online)\b"
    r"|\boffline\b",
    re.IGNORECASE,
)

# Detecta nível de profundidade para buscas na web
DEPTH_KEYWORDS_WEB = re.compile(
    r"\b(superficial|r[aá]pid[ao]?|sem crawl|sem playwright|detalhad[ao]|profund[ao]|aprofundad[ao]|complet[ao]|m[eé]di[ao]|normal)\b",
    re.IGNORECASE,
)


def _web_depth(message: str) -> str:
    """Detecta o nível de profundidade de busca na mensagem."""
    m = DEPTH_KEYWORDS_WEB.search(message)
    if not m:
        return "normal"
    kw = m.group(0).lower()
    if re.search(r"superficial|rápid|rapid|sem crawl|sem playwright", kw):
        return "superficial"
    if re.search(r"detalhad|profund|aprofundad|complet", kw):
        return "detalhada"
    return "normal"

# Detecta pedidos de resposta mais detalhada / com mais exemplos
DETAIL_KEYWORDS = re.compile(
    r"\b(mais detalhes?|mais detalhado|mais completo|completo|detalh[ae]|aprofund[ae]|elabor[ae]"
    r"|com exemplos?|explica melhor|explique melhor|me d[aá] mais|amplia[rr]?"
    r"|resposta longa|resposta completa|be more specific|more details?)\b",
    re.IGNORECASE,
)

ATELIER_CREATIVE_KEYWORDS = re.compile(
    r"\b(palestra|aula|roteiro|script|escreva|crie|criar|texto|topicos|t[oó]picos|resuma|resumo)\b",
    re.IGNORECASE,
)

PERSONA_CREATION_EXPLICIT = re.compile(
    r"(?:\b(cria|criar|crie|adiciona|adicione|cadastra|cadastre)\b.{0,30}\b(persona|assistente|agente)\b)"
    r"|(?:^\s*(nova|novo)\s+(persona|assistente|agente)\b)",
    re.IGNORECASE,
)

# Detecta perguntas sobre o que foi guardado/salvo na memória (intent summarize_memory)
SUMMARIZE_KEYWORDS = re.compile(
    r"\b(o que (você|vc|tu) guardou|o que foi (guardado|salvo)|o que (você|vc) salvou|oq vc guardou|o que voce guardou|o que você guardou)\b",
    re.IGNORECASE,
)

MEMORY_OVERVIEW_HINTS = re.compile(
    r"\b(resumo\s+de\s+tudo|tudo\s+que\s+(?:ele|ela|vc|você)\s+sabe|"
    r"categorias?\s+do\s+que\s+tem\s+na\s+mem[oó]ria|panorama\s+da\s+mem[oó]ria|"
    r"busca\s+geral\s+na\s+mem[oó]ria|o\s+que\s+tem\s+na\s+mem[oó]ria|"
    r"busc(?:a|ar)\b.{0,30}\bmem[oó]ria|procura\b.{0,30}\bmem[oó]ria)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT = """Você é um classificador de intenções para um sistema de memória de IA.
O usuário envia um comando em linguagem natural. Retorne SOMENTE um JSON válido, sem markdown, sem explicações.

Possíveis ações:
- "teach": usuário quer salvar conteúdo na memória. Extraia a URL e a persona mencionada.
- "ask": usuário quer consultar a memória de uma persona. Extraia a pergunta completa e a persona.
- "list": usuário quer ver o que foi memorizado.
- "confirm": usuário confirmou uma ação anterior (disse sim, pode, ok, confirma, etc.).
- "reject": usuário cancelou uma ação anterior (disse não, cancela, desiste, etc.).
- "create_persona": usuário quer criar uma nova persona/assistente/agente. Extraia o nome e a descrição.
- "search_web": usuário quer buscar algo na internet/web para guardar na memória. Extraia a query e a persona.
- "summarize_memory": usuário quer um resumo do que está salvo na memória para uma persona/assunto. Extraia persona e assunto.
- "lobotomize": usuário quer apagar memória de uma persona (total ou parcial). Extraia persona e query (assunto a apagar, ou vazio para apagar tudo).
- "unknown": não foi possível identificar a intenção.

Formato de saída por ação:
teach:          {"action":"teach",          "persona":"<nome>", "url":"<url ou vazio>", "note":"<nota>", "local_files":<true se sem URL e menciona arquivos/mp3/upload, false caso contrário>}
ask:            {"action":"ask",            "persona":"<nome>", "question":"<pergunta>", "detail_level":"normal|detailed"}
list:           {"action":"list",           "persona":"<nome ou vazio>"}
confirm:        {"action":"confirm"}
reject:         {"action":"reject"}
create_persona: {"action":"create_persona", "name":"<nome_slug>", "description":"<descrição completa>"}
search_web:     {"action":"search_web",     "persona":"<nome>", "query":"<termos de busca limpos>", "depth":"superficial|normal|detalhada"}
lobotomize:     {"action":"lobotomize",     "persona":"<nome>", "query":"<assunto ou vazio para apagar tudo>"}
unknown:        {"action":"unknown",        "raw_message":"<mensagem>", "suggestion":"<sugestão>"}

Regras:
- Para create_persona: "name" deve ser lowercase, sem acentos, sem espaços (use _ ou -). Extraia a descrição/função da persona diretamente da mensagem do usuário.
- Para search_web: "query" deve ser os termos de busca limpos (sem "na internet", "na web", etc.). Ex: "pesquisa sobre Ana Estela Haddad na web para o Romano" → query="Ana Estela Haddad". "depth" deve ser "superficial" (só resultados DDG, rápido), "normal" (padrão, visita páginas) ou "detalhada" (iterativa, sugere novas buscas).
- Para ask: "detail_level" deve ser "detailed" quando o usuário pede mais detalhes/exemplos/completo, caso contrário "normal".
- Se o usuário pedir para buscar SOMENTE na memória, sem ir à internet, ou usar frases como "na sua memória", "apenas na memória", "não procure na internet" → use "ask" mesmo que contenha palavras de busca.
- persona (em teach/ask/list/search_web) deve ser lowercase, sem acentos, sem espaços. Se não mencionada, use "".
- Se a ação for "teach" mas não houver URL: se o usuário mencionar mp3, áudio, pdf, vídeo, arquivos ou que vai enviar/fazer upload → retorne teach com url="" e local_files=true. Só retorne unknown se não houver nenhuma indicação de conteúdo.
- Retorne APENAS o JSON. Nenhum outro texto."""


@dataclass
class AppConfig:
    ollama_base_url: str
    ollama_model: str
    personas_dir: Path


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log_stderr(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


def load_config(root: Path) -> AppConfig:
    load_dotenv(root / ".env", override=True)
    return AppConfig(
        ollama_base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        ollama_model=os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        personas_dir=root / os.getenv("PERSONAS_DIR", "personas"),
    )


def list_known_personas(personas_dir: Path) -> list[str]:
    """Return names of existing persona files."""
    if not personas_dir.exists():
        return []
    return [p.stem for p in personas_dir.glob("*.md")]


def _detect_persona_heuristic(message: str, known_personas: list[str]) -> str:
    """Try to find a known persona name in the message (case-insensitive)."""
    message_lower = message.lower()
    for persona in known_personas:
        if persona.lower() in message_lower:
            return persona
    return ""


def heuristic_parse(message: str, persona_hint: str | None, known_personas: list[str]) -> dict[str, Any]:
    """Fallback parser using keyword matching when Ollama is unavailable."""
    url_match = URL_PATTERN.search(message)
    url = url_match.group(0) if url_match else None
    persona = persona_hint or _detect_persona_heuristic(message, known_personas)

    # Single-word confirm / reject (most reliable heuristic)
    first_word = message.strip().split()[0] if message.strip() else ""
    if CONFIRM_KEYWORDS.match(first_word):
        return {"action": "confirm", "source": "heuristic"}
    if REJECT_KEYWORDS.match(first_word):
        return {"action": "reject", "source": "heuristic"}

    # Create persona
    if CREATE_PERSONA_KEYWORDS.search(message):
        # Best-effort slug extraction: look for quoted name or last quoted/word sequence
        name_match = re.search(r'["\u2018\u2019\u201c\u201d«»]([^"\u2018\u2019\u201c\u201d«»]+)["\u2018\u2019\u201c\u201d«»]', message)
        raw_name = name_match.group(1) if name_match else ""
        if not raw_name:
            # Fallback: grab token right after "persona" keyword
            m2 = re.search(r'\b(?:persona|assistente|agente)\s+["\u201c]?([\w\-]+)["\u201d]?', message, re.IGNORECASE)
            raw_name = m2.group(1) if m2 else ""
        slug = re.sub(r"[^a-z0-9_-]", "_", raw_name.lower().strip()) if raw_name else ""
        return {"action": "create_persona", "name": slug, "description": message.strip(), "source": "heuristic"}

    # Memória-only: bloqueia search_web quando o usuário pede explicitamente só a memória
    _memory_only = MEMORY_ONLY_KEYWORDS.search(message)

    # Search web (sem URL na mensagem, mas com palavras de busca na internet)
    if SEARCH_WEB_KEYWORDS.search(message) and not url_match and not _memory_only:
        _STRIP = re.compile(
            r"\b(pesquisa[rr]?|busca[rr]?|procura[rr]?|googl[ae]r?|search"
            r"|na internet|na web|online|na net|no google|no bing|no duckduckgo"
            r"|e guarda|e salva|na mem[oó]ria do?a?\s*\w*"
            r"|do\b|da\b|para o\b|para a\b|pra o\b|pra a\b)\b",
            re.IGNORECASE,
        )
        query = _STRIP.sub(" ", message).strip()
        query = re.sub(r"\s{2,}", " ", query).strip()
        depth = _web_depth(message)
        return {"action": "search_web", "persona": persona, "query": query, "depth": depth, "source": "heuristic"}

    # Summarize memory request (e.g. "o que vc guardou sobre Ana Estela Haddad?")
    if SUMMARIZE_KEYWORDS.search(message):
        m = re.search(r"\b(?:sobre|acerca de|sobre a|sobre o)\s+(.+)$", message, re.IGNORECASE)
        subject = m.group(1).strip() if m else ""
        return {"action": "summarize_memory", "persona": persona, "subject": subject, "source": "heuristic"}

    # Lobotomize — apagar memória (total ou parcial)
    if LOBOTOMIZE_KEYWORDS.search(message):
        m = re.search(r"\b(?:sobre|acerca de|de|sobre a|sobre o)\s+([\w\s\-]+?)(?:\s+(?:para|do|da|de)\s+\w+)?[.!?]?$", message, re.IGNORECASE)
        query = m.group(1).strip() if m else ""
        return {"action": "lobotomize", "persona": persona, "query": query, "source": "heuristic"}

    # Arquivos locais (sem URL) → teach com local_files=True
    if LOCAL_FILE_PATTERN.search(message) and not url_match:
        _local_note = re.sub(LOCAL_FILE_PATTERN, "", message).strip()
        return {
            "action": "teach",
            "persona": persona,
            "url": "",
            "note": _local_note,
            "local_files": True,
            "source": "heuristic",
        }

    # URL present + teach keyword → teach
    if url and TEACH_KEYWORDS.search(message):
        return {"action": "teach", "persona": persona, "url": url, "note": "", "local_files": False, "source": "heuristic"}

    # URL present with no question signals → treat as teach
    if url and not ASK_KEYWORDS.search(message):
        return {"action": "teach", "persona": persona, "url": url, "note": "", "local_files": False, "source": "heuristic"}

    if LIST_KEYWORDS.search(message):
        return {"action": "list", "persona": persona, "source": "heuristic"}

    if ASK_KEYWORDS.search(message) or _memory_only:
        detail = "detailed" if DETAIL_KEYWORDS.search(message) else "normal"
        return {"action": "ask", "persona": persona, "question": message.strip(), "detail_level": detail, "source": "heuristic"}

    return {
        "action": "unknown",
        "raw_message": message,
        "suggestion": "Tente: 'Guarda <URL> na memória do Romano' ou 'O que diz o Romano sobre caridade?'",
        "source": "heuristic",
    }


def _validate_llm_result(result: dict[str, Any], message: str) -> dict[str, Any]:
    """Ensure required fields exist for each action after LLM response."""
    action = result.get("action", "unknown")

    # Override: pedidos criativos não são criação de persona.
    if action == "create_persona":
        looks_creative = bool(ATELIER_CREATIVE_KEYWORDS.search(message or ""))
        explicit_persona_creation = bool(PERSONA_CREATION_EXPLICIT.search(message or ""))
        if looks_creative and not explicit_persona_creation:
            detail = "detailed" if DETAIL_KEYWORDS.search(message) else "normal"
            return {
                "action": "ask",
                "persona": result.get("persona", ""),
                "question": message.strip(),
                "detail_level": detail,
                "source": "llm_override_creative_not_persona",
            }

    # Override: se o LLM retornou search_web mas o usuário pediu só memória → ask
    if action == "search_web" and MEMORY_ONLY_KEYWORDS.search(message):
        query = result.get("query") or message.strip()
        detail = "detailed" if DETAIL_KEYWORDS.search(message) else "normal"
        return {
            "action": "ask",
            "persona": result.get("persona", ""),
            "question": query,
            "detail_level": detail,
            "source": "llm_override_memory_only",
        }

    if action in {"confirm", "reject"}:
        return {"action": action, "source": "llm"}

    if action == "create_persona":
        result.setdefault("name", "")
        result.setdefault("description", "")
        return result

    if action == "search_web":
        result.setdefault("persona", "")
        result.setdefault("query", message.strip())
        result.setdefault("depth", "normal")
        return result

    if action == "summarize_memory":
        result.setdefault("persona", "")
        result.setdefault("subject", "")
        return result

    if action == "lobotomize":
        result.setdefault("persona", "")
        result.setdefault("query", "")
        return result

    if action == "teach":
        if not result.get("url"):
            # Sem URL: verifica se o usuário quer enviar arquivos locais
            if LOCAL_FILE_PATTERN.search(message):
                result["url"] = ""
                result["local_files"] = True
                result.setdefault("persona", "")
                result.setdefault("note", "")
            elif ATELIER_CREATIVE_KEYWORDS.search(message):
                detail = "detailed" if DETAIL_KEYWORDS.search(message) else "normal"
                return {
                    "action": "ask",
                    "persona": result.get("persona", ""),
                    "question": message.strip(),
                    "detail_level": detail,
                    "source": "llm_override_creative_not_teach",
                }
            else:
                return {
                    "action": "unknown",
                    "raw_message": message,
                    "suggestion": "Comando de ensino sem URL detectada. Inclua o link do áudio ou mencione que vai enviar arquivos locais (mp3, pdf, etc.).",
                    "source": "llm",
                }
        else:
            result.setdefault("persona", "")
            result.setdefault("note", "")
            result.setdefault("local_files", False)

    elif action == "ask":
        result.setdefault("persona", "")
        result.setdefault("detail_level", "normal")
        if not result.get("question"):
            result["question"] = message.strip()

    elif action == "list":
        result.setdefault("persona", "")

    else:
        result["action"] = "unknown"
        result.setdefault("raw_message", message)
        result.setdefault(
            "suggestion",
            "Tente: 'Guarda <URL> na memória do Romano' ou 'O que diz o Romano sobre caridade?'",
        )

    return result


def llm_parse(
    message: str,
    persona_hint: str | None,
    cfg: AppConfig,
    chat_context: str | None = None,
) -> dict[str, Any] | None:
    """Call Ollama to parse intent. Returns None if Ollama is unavailable or fails."""
    try:
        import ollama as ollama_sdk
    except ImportError:
        log_stderr("ollama SDK não instalado, usando heurística")
        return None

    sections: list[str] = []
    if persona_hint:
        sections.append(f"[Persona atual: {persona_hint}]")
    if chat_context:
        sections.append("[Contexto recente do chat]\n" + chat_context)
    sections.append(message)
    user_content = "\n\n".join(sections)

    try:
        log_stderr(f"chamando ollama modelo={cfg.ollama_model}")
        response = ollama_sdk.chat(
            model=cfg.ollama_model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            format="json",
            options={"temperature": 0},
        )
        raw = response["message"]["content"].strip()
        log_stderr(f"resposta raw: {raw[:200]}")
        parsed = json.loads(raw)
        parsed["source"] = "llm"
        return _validate_llm_result(parsed, message)
    except json.JSONDecodeError as exc:
        log_stderr(f"JSON inválido retornado pelo LLM: {exc}")
        return None
    except Exception as exc:
        if "requires more system memory" in str(exc):
            log_stderr("OOM detectado! Tentando quantização automática (q4_K_M)...")
            try:
                q_model = f"{cfg.ollama_model.replace(':', '-')}-q4_K_M"
                ollama_sdk.create(
                    model=q_model,
                    from_=cfg.ollama_model,
                    quantize="q4_K_M"
                )
                log_stderr(f"Modelo quantizado '{q_model}' criado. Retentando...")
                # Retenta com o modelo quantizado e contexto reduzido
                response = ollama_sdk.chat(
                    model=q_model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_content},
                    ],
                    format="json",
                    options={"temperature": 0, "num_ctx": 2048},
                )
                raw = response["message"]["content"].strip()
                parsed = json.loads(raw)
                parsed["source"] = "llm_auto_quantized"
                return _validate_llm_result(parsed, message)
            except Exception as inner_exc:
                log_stderr(f"Quantização automática falhou: {inner_exc}")

        log_stderr(f"ollama falhou ({type(exc).__name__}): {exc}")
        return None


def _enrich(result: dict[str, Any], message: str, persona_hint: str | None) -> dict[str, Any]:
    """Add enrichment fields required by meta_planner/app.py to every intent result.

    These fields are always present in the output (never omitted), enabling
    app.py to route to meta_planner without inspecting action-specific keys.
    """
    action = result.get("action", "unknown")
    urls = URL_PATTERN.findall(message)

    # goal: derive a concise description of what the user wants
    if action == "teach":
        _lf = result.get("local_files", False)
        _src = "arquivos locais" if _lf else result.get("url", "")
        goal = f"Ingerir e memorizar conteúdo ({_src}) para a persona {result.get('persona', '')}"
    elif action == "ask":
        goal = result.get("question", message)
    elif action == "search_web":
        goal = f"Pesquisar '{result.get('query', '')}' na web e memorizar para {result.get('persona', '')}"
    elif action == "create_persona":
        goal = f"Criar persona '{result.get('name', '')}'"
    elif action == "summarize_memory":
        goal = f"Resumir o que está na memória de {result.get('persona', '')} sobre {result.get('subject', '')}"
    elif action == "lobotomize":
        goal = f"Apagar memória de {result.get('persona', '')}"
    elif action == "list":
        goal = f"Listar memórias de {result.get('persona', '') or 'todas as personas'}"
    else:
        goal = message

    # entities: structured key→value pairs from the result
    entities: dict[str, Any] = {}
    for key in ("persona", "url", "question", "query", "name", "subject"):
        v = result.get(key)
        if v:
            entities[key] = v
    if persona_hint and "persona" not in entities:
        entities["persona"] = persona_hint

    _msg_low = (message or "").lower()
    _has_mem = any(k in _msg_low for k in ["memória", "memoria", "memórias", "memorias"])
    _has_overview_intent = any(k in _msg_low for k in ["categoria", "categorias", "resumo", "panorama", "busca", "procur"])
    memory_overview_request = bool(MEMORY_OVERVIEW_HINTS.search(message or "")) or (_has_mem and _has_overview_intent)

    # requires_plan
    if action in {"summarize_memory", "ask", "list"} and memory_overview_request:
        requires_plan = True
    elif action in _PLAN_NOT_REQUIRED_ACTIONS:
        requires_plan = False
    elif action in _PLAN_REQUIRED_ACTIONS:
        # teach com arquivos locais → sempre precisa de plano (upload step + ingestão)
        requires_plan = True
    elif action == "ask":
        # complex ask (contains multiple question marks, long, or has urls) → needs plan
        requires_plan = (
            message.count("?") > 1
            or len(message.split()) > 40
            or bool(urls)
        )
    else:
        requires_plan = False

    # plan_id_to_resume: detect if user is resuming a standby plan
    plan_id_to_resume: str | None = None
    plan_id_match = re.search(r"\b(\d{8}_\d{6})\b", message)
    if plan_id_match and PLAN_RESUME_PATTERN.search(message):
        plan_id_to_resume = plan_id_match.group(1)

    result.setdefault("goal", goal)
    result.setdefault("entities", entities)
    result.setdefault("context", "")
    result.setdefault("constraints", [])
    if action in {"summarize_memory", "ask", "list"} and memory_overview_request:
        if "canonical_pipeline_first" not in result["constraints"]:
            result["constraints"].append("canonical_pipeline_first")
        if "memory_overview_pipeline" not in result["constraints"]:
            result["constraints"].append("memory_overview_pipeline")
    # detected_sources: URLs da mensagem + marcador de arquivos locais pendentes
    detected_sources: list[str] = list(urls)
    if result.get("local_files"):
        detected_sources.append("__local_files__")

    result["requires_plan"] = requires_plan
    result["plan_id_to_resume"] = plan_id_to_resume
    result["detected_sources"] = detected_sources
    return result


def parse_intent(
    message: str,
    persona_hint: str | None,
    cfg: AppConfig,
    known_personas: list[str],
    chat_context: str | None = None,
) -> dict[str, Any]:
    """Try LLM first, fall back to heuristic."""
    result = llm_parse(message, persona_hint, cfg, chat_context=chat_context)

    if result is None:
        log_stderr("usando fallback heurístico")
        result = heuristic_parse(message, persona_hint, known_personas)

    # If persona is still empty but we have a context hint, apply it
    if not result.get("persona") and persona_hint:
        result["persona"] = persona_hint

    result = _enrich(result, message, persona_hint)
    return result


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Interpreta intenção do usuário a partir de linguagem natural",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  python tools/intent_parser.py --message "Guarda esse audio na memoria do Romano: https://soundcloud.com/..."
  python tools/intent_parser.py --message "O que diz o Romano sobre caridade?" --persona romano
  python tools/intent_parser.py --message "Lista as memorias do Romano"
  python tools/intent_parser.py --message "texto qualquer sem intenção clara"
""",
    )
    parser.add_argument("--message", required=True, help="Mensagem do usuário em linguagem natural")
    parser.add_argument(
        "--persona",
        required=False,
        default=None,
        help="Persona de contexto atual (opcional, usado como fallback se não detectada na mensagem)",
    )
    parser.add_argument(
        "--chat-context",
        required=False,
        default="",
        help="Contexto recente do chat (opcional) para desambiguar referências como 'isso' e 'aquilo'",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    root = Path(__file__).resolve().parent.parent
    cfg = load_config(root)
    known_personas = list_known_personas(cfg.personas_dir)

    message = args.message.strip()
    if not message:
        emit_error("Mensagem não pode ser vazia")

    result = parse_intent(message, args.persona, cfg, known_personas, chat_context=(args.chat_context or ""))
    emit(result)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        emit_error(f"Falha inesperada: {exc}")

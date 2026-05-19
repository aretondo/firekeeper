#!/usr/bin/env python3
"""Multi-step ReAct reasoner (Reason + Act loop).

Dado uma pergunta complexa, o reasoner decide iterativamente se precisa
buscar mais informações na memória (ou na web) antes de formular a resposta.

Fluxo (máx MAX_STEPS iterações):
  1. LLM recebe a pergunta + contexto acumulado
  2. LLM decide: {"action":"search","query":"..."} ou {"action":"answer","text":"..."}
  3. Se "search": executa busca na memória (searcher), adiciona resultados ao contexto
  4. Se "answer": retorna resposta final
  5. Se atingir MAX_STEPS sem resposta: força resposta com contexto disponível

Uso como módulo (a partir de app.py):
    from tools.reasoner import reason, load_config
    cfg = load_config()
    result = reason(persona="proadi-susi", question="...", cfg=cfg)
    # result: {"answer": "...", "sources": [...], "steps": [...], "iterations": N}

CLI (para debug):
    python tools/reasoner.py --persona proadi-susi --question "..."
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

STEP_NAME = "reasoner"
MAX_STEPS = 5          # máximo de ciclos reason→act
MAX_CHUNKS_PER_STEP = 8  # chunks por busca (aumentado para recuperar mais contexto)
MAX_CONTEXT_CHARS = 16000  # aumentado para comportar chunks maiores (1200 chars) × mais chunks

TOOL_META = {
    "name": STEP_NAME,
    "description": "Executa raciocínio iterativo ReAct para responder perguntas com busca na memória e síntese final.",
    "applicable_when": ["perguntas complexas sobre memória", "geração de conteúdo com base em memória"],
    "inputs": {"persona": "nome da persona", "question": "pergunta do usuário", "top_k": "chunks por busca (opcional)"},
    "outputs": {"answer": "resposta final", "sources": "fontes consultadas", "steps": "log de iterações"},
    "cli_template": "reasoner.py --persona {persona} --question {question} --top-k {top_k}",
    "produces_task": "reasoning",
    "sandbox": False,
}


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "personas_dir": root / os.getenv("PERSONAS_DIR", "personas"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
        "chromadb_path": root / os.getenv("CHROMADB_PATH", "data/index"),
        "embedding_backend": os.getenv("EMBEDDING_BACKEND", "ollama"),
        "ollama_embed_model": os.getenv("OLLAMA_EMBED_MODEL", "qwen3-embedding:latest"),
        "qa_top_k": int(os.getenv("QA_TOP_K", "5")),
        "qa_top_k_detailed": int(os.getenv("QA_TOP_K_DETAILED", "12")),
        # Campos obrigatórios para searcher.search() — sem esses cai no fallback hardcoded
        "distance_threshold": float(os.getenv("SEARCH_DISTANCE_THRESHOLD", "1.2")),
        "embed_query_instruction": os.getenv(
            "EMBED_QUERY_INSTRUCTION",
            "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery: ",
        ),
    }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def log(msg: str) -> None:
    print(f"[{STEP_NAME}] {msg}", file=sys.stderr)


def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


# ---------------------------------------------------------------------------
# Persona loading
# ---------------------------------------------------------------------------

def _load_persona_prompt(persona: str, cfg: dict[str, Any]) -> str:
    try:
        import frontmatter
        persona_file = cfg["personas_dir"] / f"{persona}.md"
        post = frontmatter.load(str(persona_file))
        content = post.content
        if "## System Prompt" in content:
            after = content.split("## System Prompt", 1)[1]
            if "##" in after:
                after = after[:after.index("##")]
            sp = after.strip()
            if sp:
                return sp
        return content.strip()
    except Exception as exc:
        log(f"Aviso: não consegui carregar persona '{persona}': {exc}")
        return f"Você é o assistente {persona}."


# ---------------------------------------------------------------------------
# Memory search
# ---------------------------------------------------------------------------

def _search_memory(query: str, persona: str, top_k: int, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """Busca chunks na memória via searcher.py."""
    try:
        from searcher import search, load_config as searcher_cfg
        result = search(query, persona, top_k, cfg)
        return result.get("results", [])
    except Exception as exc:
        log(f"Falha na busca de memória: {exc}")
        return []


def _format_chunks(chunks: list[dict[str, Any]], step_label: str) -> str:
    if not chunks:
        return f"[{step_label}] Nenhum resultado encontrado."
    parts = []
    for i, c in enumerate(chunks, 1):
        title = c.get("title", "")
        source_url = c.get("source_url", "")
        text = c.get("text", "").strip()[:1200]
        # Atribuição explícita: o texto pode estar em 1ª pessoa — o LLM precisa saber de quem é
        header = f"[{step_label} / Trecho {i}]"
        attribution = f'Fonte: "{title}"'
        if source_url:
            attribution += f" ({source_url})"
        attribution += "\nATENÇÃO: o texto abaixo é uma fala/escrita da pessoa identificada no título acima. Pronomes em 1ª pessoa ('eu', 'minha', 'a gente') referem-se a essa pessoa."
        parts.append(f"{header}\n{attribution}\n\n{text}")
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# ReAct prompt
# ---------------------------------------------------------------------------

_REACT_SYSTEM = """\
Você é um assistente analítico especializado. Para responder perguntas complexas,
você pode buscar fragmentos na memória antes de formular sua resposta final.

Ferramentas disponíveis:
- search_memory(query): busca fragmentos relevantes na memória do sistema

Instruções:
- Raciocine passo a passo. Se precisar de mais contexto, peça uma busca.
- Quando tiver contexto suficiente, formule a resposta final.
- Responda APENAS com JSON válido, sem markdown, sem texto fora do JSON.

IMPORTANTE — Interpretação dos trechos de contexto:
- Cada trecho começa com 'Fonte: "<título>"' — essa é a pessoa ou documento de onde vem o texto
- Se o texto usa 1ª pessoa ('eu', 'minha', 'a gente'), o falante é a pessoa do título
- Ex: se o título é 'Ana Estela Haddad - Inovação...' e o texto diz 'eu me tornei professora titular', significa que ANA ESTELA HADDAD diz isso

REGRAS CRÍTICAS PARA BUSCAS:
- Use queries CURTAS e DIRETAS (2-5 palavras no máximo)
- Use APENAS termos que vieram da PERGUNTA DO USUÁRIO — nunca adicione contexto da persona
- Se a pergunta é sobre "Ana Estela Haddad", a query deve ser "Ana Estela Haddad" — não adicione "PROADI-SUS" nem qualquer outro contexto
- Varie as queries a cada iteração: explore aspectos diferentes (nome, cargo, área de atuação, etc.)
- NUNCA repita exatamente a mesma query duas vezes

DICAS PARA PERGUNTAS SOBRE "ÚLTIMA COISA", "MAIS RECENTE" OU "DATA":
- Olhe atentamente para os títulos das fontes (Ex: '234_reuniao_06052026.mp3' indica data 06/05/2026)
- Compare as datas de todas as fontes encontradas para identificar qual é a mais recente
- Se a primeira busca não trouxer datas claras, faça uma segunda busca variando os termos

Formatos aceitos:
  Para buscar mais contexto:
    {"action": "search", "query": "termos diretos da pergunta", "reasoning": "por que preciso disso"}
  Para responder:
    {"action": "answer", "text": "resposta completa e bem fundamentada"}

Se após múltiplas buscas ainda não houver contexto suficiente, responda com
o que você sabe + indique o que não foi encontrado na memória.
FECHE SEMPRE O OBJETO JSON COM '}'."""


_REACT_USER_TEMPLATE = """\
Contexto da persona (use APENAS para formular a resposta final, NÃO para criar queries de busca):
{persona_prompt}

---

Pergunta do usuário: {question}

Contexto acumulado das buscas anteriores:
{context_block}

Com base no contexto acima, decida: precisa buscar mais informações ou já pode responder?
LEMBRE-SE: queries de busca devem usar APENAS termos da pergunta do usuário.
Responda SOMENTE com JSON (sem nenhum outro texto)."""


# ---------------------------------------------------------------------------
# LLM call
# ---------------------------------------------------------------------------

def _call_llm(messages: list[dict[str, str]], cfg: dict[str, Any]) -> str:
    try:
        import ollama as ollama_sdk
    except ImportError:
        log("ollama SDK não instalado")
        return ""
    try:
        resp = ollama_sdk.chat(
            model=cfg["ollama_model"],
            messages=messages,
            options={
                "temperature": 0.3,
                "num_predict": 4096,
                "num_ctx": 32768,
            },
        )
        return resp["message"]["content"].strip()
    except Exception as exc:
        log(f"Ollama falhou: {exc}")
        return ""


def _parse_llm_json(raw: str) -> dict[str, Any]:
    """Extrai JSON da resposta do LLM, mesmo que venha com markdown fences."""
    text = raw.strip()
    if "```" in text:
        m = re.search(r"```(?:json)?\s*([\s\S]+?)```", text)
        if m:
            text = m.group(1).strip()
    # Tenta encontrar o primeiro objeto JSON
    start = text.find("{")
    if start >= 0:
        text = text[start:]
        # Encontra fechamento do objeto
        depth = 0
        for i, ch in enumerate(text):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    text = text[: i + 1]
                    break
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError) as exc:
        log(f"Erro ao parsear JSON: {exc} | Texto: {text[:100]}...")
        # Tenta um reparo simples se estiver apenas faltando o fechamento
        if text.startswith("{") and not text.endswith("}"):
            try:
                return json.loads(text + '"}')
            except Exception:
                try:
                    return json.loads(text + "}")
                except Exception:
                    pass
        return {}


# ---------------------------------------------------------------------------
# Force-answer fallback
# ---------------------------------------------------------------------------

_CREATIVE_KEYWORDS = re.compile(
    r"\b(palestra|aula|roteiro|script|escreva|escrever|crie|criar|texto|plano de aula|gera?r?|produz)\b",
    re.IGNORECASE,
)


def _force_answer(
    question: str,
    persona_prompt: str,
    context_parts: list[str],
    cfg: dict[str, Any],
) -> str:
    """Força resposta final usando contexto acumulado, sem novo ciclo ReAct."""
    context_block = "\n\n".join(context_parts) if context_parts else "(sem contexto disponível)"
    if len(context_block) > MAX_CONTEXT_CHARS:
        context_block = context_block[:MAX_CONTEXT_CHARS] + "\n\n[contexto truncado]"

    _is_creative = bool(_CREATIVE_KEYWORDS.search(question))

    if _is_creative:
        # Content creation: tell the model to WRITE the content, not list options
        user_content = (
            f"Produza o conteúdo solicitado abaixo, baseando-se nas informações do contexto.\n"
            f"REGRAS OBRIGATÓRIAS:\n"
            f"- Escreva o conteúdo COMPLETO e PRONTO — não liste opções, não dê sugestões, não diga 'aqui estão algumas palestras possíveis'\n"
            f"- Se pedido uma palestra, escreva A palestra completa com introdução, tópicos e conclusão\n"
            f"- Use a voz e o estilo da persona descrita no início do prompt\n"
            f"- Baseie-se nos trechos de contexto para enriquecer o conteúdo\n\n"
            f"--- CONTEXTO DA MEMÓRIA ---\n{context_block}\n--- FIM ---\n\n"
            f"Solicitação: {question}"
        )
    else:
        user_content = (
            f"Com base nos trechos abaixo, responda à pergunta de forma completa.\n"
            f"IMPORTANTE: os trechos podem estar em 1ª pessoa — nesse caso, o falante é a pessoa identificada no cabeçalho 'Fonte:' de cada trecho.\n\n"
            f"--- CONTEXTO ---\n{context_block}\n--- FIM ---\n\n"
            f"Pergunta: {question}"
        )

    messages = [
        {"role": "system", "content": persona_prompt},
        {"role": "user", "content": user_content},
    ]
    return _call_llm(messages, cfg)


# ---------------------------------------------------------------------------
# Main ReAct loop
# ---------------------------------------------------------------------------

def reason(
    persona: str,
    question: str,
    cfg: dict[str, Any],
    top_k: int | None = None,
    detail_level: str = "normal",
) -> dict[str, Any]:
    """Executa o loop ReAct para responder a uma pergunta.

    Args:
        detail_level: "normal" ou "detailed" — se "detailed", usa top_k maior
            e contexto maior para respostas mais completas.

    Retorna:
        {
          "answer": str,
          "sources": list[dict],
          "steps": list[dict],   # log de cada iteração
          "iterations": int,
        }
    """
    is_detailed = detail_level == "detailed"
    _max_context = MAX_CONTEXT_CHARS * 2 if is_detailed else MAX_CONTEXT_CHARS

    if top_k is None:
        if is_detailed:
            top_k = min(cfg.get("qa_top_k_detailed", 12), MAX_CHUNKS_PER_STEP * 2)
        else:
            top_k = min(cfg.get("qa_top_k", 5), MAX_CHUNKS_PER_STEP)

    persona_prompt = _load_persona_prompt(persona, cfg)
    all_sources: list[dict[str, Any]] = []
    context_parts: list[str] = []
    steps: list[dict[str, Any]] = []
    seen_queries: set[str] = set()

    # Se a pergunta já é longa (contém perfil de memória embutido) E é um pedido criativo,
    # pula o loop ReAct e vai direto para a geração de conteúdo \u2014 o contexto já está na questão.
    _already_has_context = len(question) > 400 and bool(_CREATIVE_KEYWORDS.search(question))
    if _already_has_context:
        log("Pergunta longa com pedido criativo \u2014 gerando conte\u00fado diretamente (sem loop ReAct)")
        answer_text = _force_answer(question, persona_prompt, [], cfg)
        return {
            "answer": answer_text,
            "sources": [],
            "steps": [{"iteration": 1, "action": "direct_answer", "reasoning": "question already contains memory context"}],
            "iterations": 1,
        }

    # Busca inicial automática com a pergunta original para já ter algum contexto
    log(f"Busca inicial: '{question[:80]}'")
    initial_chunks = _search_memory(question, persona, top_k, cfg)
    if initial_chunks:
        context_parts.append(_format_chunks(initial_chunks, "Busca inicial"))
        all_sources.extend(initial_chunks)
    seen_queries.add(question.lower()[:80])

    for step_i in range(MAX_STEPS):
        context_block = "\n\n".join(context_parts) if context_parts else "(nenhuma busca realizada ainda)"
        if len(context_block) > _max_context:
            context_block = context_block[:_max_context] + "\n\n[contexto truncado para caber no prompt]"

        user_msg = _REACT_USER_TEMPLATE.format(
            persona_prompt=persona_prompt,
            question=question,
            context_block=context_block,
        )
        if is_detailed:
            user_msg += "\n\nIMPORTANTE: O usuário pediu uma resposta DETALHADA. Use todo o contexto disponível, inclua exemplos e elabore cada ponto. A resposta pode (e deve) ser longa."
        messages = [
            {"role": "system", "content": _REACT_SYSTEM},
            {"role": "user", "content": user_msg},
        ]

        log(f"Iteração {step_i + 1}/{MAX_STEPS} — chamando LLM...")
        raw = _call_llm(messages, cfg)
        log(f"Resposta raw (200 chars): {raw[:200]!r}")

        decision = _parse_llm_json(raw)
        action = decision.get("action", "")
        reasoning = decision.get("reasoning", "")

        step_record: dict[str, Any] = {
            "iteration": step_i + 1,
            "action": action,
            "reasoning": reasoning,
        }

        if action == "search":
            query = (decision.get("query") or "").strip()
            step_record["query"] = query
            steps.append(step_record)

            if not query:
                log("LLM pediu busca mas não forneceu query — encerrando loop")
                break

            # Evitar busca duplicada
            q_key = query.lower()[:80]
            if q_key in seen_queries:
                log(f"Query já buscada antes: '{query}' — forçando resposta")
                break
            seen_queries.add(q_key)

            log(f"Buscando na memória: '{query}'")
            chunks = _search_memory(query, persona, top_k, cfg)
            found = len(chunks)
            step_record["chunks_found"] = found

            if chunks:
                context_parts.append(_format_chunks(chunks, f"Busca {step_i + 1}: '{query}'"))
                all_sources.extend(chunks)
                log(f"  → {found} chunk(s) adicionado(s) ao contexto")
            else:
                context_parts.append(f"[Busca {step_i + 1}: '{query}'] Nenhum resultado.")
                log(f"  → nenhum chunk encontrado para '{query}'")

        elif action == "answer":
            answer_text = (decision.get("text") or "").strip()
            step_record["answer_length"] = len(answer_text)
            steps.append(step_record)

            if not answer_text:
                log("LLM retornou 'answer' sem texto — forçando resposta com contexto")
                answer_text = _force_answer(question, persona_prompt, context_parts, cfg)

            log(f"Resposta final obtida após {step_i + 1} iteração(ões)")
            return {
                "answer": answer_text,
                "sources": _dedup_sources(all_sources),
                "steps": steps,
                "iterations": step_i + 1,
            }

        else:
            # Verifica se o LLM respondeu em formato alternativo (ex: {"answer": "...", "text": "..."}).
            # Evita aceitar pseudo-respostas curtas do tipo "precisa buscar mais informações".
            _alt_text = (decision.get("text") or decision.get("answer") or decision.get("response") or "").strip()
            _alt_low = _alt_text.lower()
            _weak_markers = [
                "precisa buscar",
                "buscar mais",
                "mais informações",
                "mais informacoes",
                "não é possível responder",
                "nao e possivel responder",
                "contexto insuficiente",
                "não há contexto suficiente",
                "nao ha contexto suficiente",
            ]
            _looks_weak = any(m in _alt_low for m in _weak_markers)
            if _alt_text and len(_alt_text) > 80 and not _looks_weak:
                log(f"Campo alternativo aceito como resposta ({len(_alt_text)} chars)")
                step_record["answer_length"] = len(_alt_text)
                steps.append(step_record)
                return {
                    "answer": _alt_text,
                    "sources": _dedup_sources(all_sources),
                    "steps": steps,
                    "iterations": step_i + 1,
                }
            # JSON inesperado ou vazio — força resposta
            log(f"Ação desconhecida '{action}' ou JSON inválido — forçando resposta")
            step_record["raw"] = raw[:200]
            steps.append(step_record)
            break

    # Esgotou iterações — força resposta com contexto disponível
    log("MAX_STEPS atingido ou loop interrompido — forçando resposta final")
    answer_text = _force_answer(question, persona_prompt, context_parts, cfg)
    return {
        "answer": answer_text,
        "sources": _dedup_sources(all_sources),
        "steps": steps,
        "iterations": len(steps),
    }


def _dedup_sources(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result = []
    for c in chunks:
        key = f"{c.get('doc_id', '')}_{c.get('chunk_index', 0)}"
        if key not in seen:
            seen.add(key)
            result.append({
                "title": c.get("title", ""),
                "source_url": c.get("source_url", ""),
                "chunk_index": c.get("chunk_index", 0),
                "score": c.get("score", 0),
                "text": c.get("text", ""),
            })
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="ReAct reasoner — multi-step QA")
    parser.add_argument("--persona", required=True, help="Nome da persona")
    parser.add_argument("--question", required=True, help="Pergunta do usuário")
    parser.add_argument("--top-k", type=int, default=None, help="Chunks por busca")
    args = parser.parse_args()

    cfg = load_config()
    sys.path.insert(0, str(Path(__file__).resolve().parent))

    result = reason(
        persona=args.persona,
        question=args.question,
        cfg=cfg,
        top_k=args.top_k,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

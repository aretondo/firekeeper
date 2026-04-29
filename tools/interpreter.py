#!/usr/bin/env python3
"""Interpret ingested content: rewrite in 3rd person narrative for better semantic retrieval.

Para qualquer tipo de conteúdo ingerido (transcrição de áudio, artigo web, PDF, etc.),
gera uma versão reescrita em 3ª pessoa narrativa, substituindo "eu/a gente/nós" pelo
nome do autor/palestrante identificado no título do documento.

O texto interpretado é appendado ao .md existente como "## Interpretação".
O ingestor pode então re-processar e criar chunks de ambos: original + interpretado.

Pipeline:
  formatter → interpreter → ingestor

CLI:
  --file <path>         Caminho do .md a interpretar
  --batch-id <id>       ID do batch (alternativa ao --file)
  --item-index <n>      Índice do item no batch (default: 0)
  --persona <nome>      Nome da persona (usado com --batch-id)
  --force               Re-interpreta mesmo se "## Interpretação" já existe

Output contract:
  Success: {"status":"done","file":"<path>","chars_added":<n>}
  Skipped: {"status":"skipped","file":"<path>","reason":"already_interpreted"}
  Error:   {"error":"...","step":"interpreter"}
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

STEP_NAME = "interpreter"

TOOL_META = {
    "name": "interpreter",
    "description": "Reescreve o conteúdo formatado em narrativa de 3ª pessoa para melhorar a qualidade semântica dos embeddings. Appenda '## Interpretação' ao .md.",
    "applicable_when": ["tasks.format=done"],
    "inputs": {"file": "caminho do .md formatado", "batch_id": "ID do batch", "item_index": "índice do item"},
    "outputs": {"chars_added": "caracteres adicionados", "file": "caminho do .md atualizado"},
    "cli_template": "interpreter.py --file {md_file} --batch-id {batch_id} --item-index {item_index} --persona {persona}",
    "produces_task": "interpret",
    "sandbox": False,
}

SECTION_MARKER = "## Interpretação"

# Limite de chars por segmento enviado ao LLM (segurança de contexto)
MAX_SEGMENT_CHARS = 4000
# Overlap entre segmentos para manter coerência narrativa
SEGMENT_OVERLAP_CHARS = 200


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def emit(payload: dict[str, Any], exit_code: int = 0) -> None:
    print(json.dumps(payload, ensure_ascii=False))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> None:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log(message: str) -> None:
    print(f"[{STEP_NAME}] {message}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config() -> dict[str, Any]:
    root = Path(__file__).resolve().parent.parent
    load_dotenv(root / ".env", override=True)
    return {
        "root": root,
        "data_dir": root / os.getenv("DATA_DIR", "data"),
        "personas_dir": root / os.getenv("PERSONAS_DIR", "personas"),
        "ollama_base_url": os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        "ollama_model": os.getenv("OLLAMA_INTERPRET_MODEL", os.getenv("OLLAMA_MODEL", "llama3.1:8b")),
    }


# ---------------------------------------------------------------------------
# LLM interpretation
# ---------------------------------------------------------------------------

_SYSTEM_PROMPT = """\
Você é um analista especializado em transformar transcrições e textos em narrativas informativas.

Sua tarefa: reescrever o texto recebido em 3ª pessoa, como se você fosse um jornalista ou biógrafo
narrando as ideias, posições e experiências da pessoa identificada pelo nome fornecido.

REGRAS OBRIGATÓRIAS:
1. NUNCA use "eu", "minha", "meu", "a gente", "nós" referindo-se ao sujeito — substitua sempre pelo nome
2. Faça atribuições explícitas: "Ana Estela Haddad defende que...", "Para ela...", "A pesquisadora relata...",
   "Segundo a professora...", "Ela afirma que...", etc. Varie as formas de atribuição.
3. Preserve TODAS as informações relevantes — não omita fatos, datas, nomes, projetos mencionados
4. Estruture o texto em parágrafos temáticos coesos (não apenas siga a ordem cronológica)
5. Use linguagem clara e objetiva em português brasileiro
6. Se o texto mencionar outras pessoas (ex: Fernando Haddad, Tarso Genro), mantenha seus nomes
7. Mantenha fidelidade total ao conteúdo — não invente nem infira além do que está escrito
8. O resultado deve soar como um texto jornalístico/biográfico de alta qualidade

NÃO faça um resumo — reescreva de forma completa preservando a riqueza do conteúdo original."""


def _split_into_segments(text: str, max_chars: int, overlap: int) -> list[str]:
    """Divide texto em segmentos respeitando fronteiras de frase."""
    if len(text) <= max_chars:
        return [text]

    sentences = re.split(r'(?<=[.!?])\s+', text)
    segments: list[str] = []
    current = ""
    for sent in sentences:
        if len(current) + len(sent) + 1 > max_chars and current:
            segments.append(current.strip())
            # Overlap: carrega as últimas frases do segmento anterior
            carry_chars = 0
            carry_parts: list[str] = []
            for prev_sent in reversed(current.split(". ")):
                if carry_chars + len(prev_sent) <= overlap:
                    carry_parts.insert(0, prev_sent)
                    carry_chars += len(prev_sent)
                else:
                    break
            current = ". ".join(carry_parts) + (" " + sent if carry_parts else sent)
        else:
            current = (current + " " + sent).strip() if current else sent
    if current:
        segments.append(current.strip())
    return segments


def _interpret_segment(segment: str, speaker_name: str, cfg: dict[str, Any], segment_num: int, total: int) -> str:
    """Chama o LLM para reescrever um segmento em 3ª pessoa."""
    try:
        import ollama as ollama_sdk
    except ImportError:
        raise RuntimeError("ollama SDK não instalado")

    ctx_hint = f" (parte {segment_num}/{total})" if total > 1 else ""
    log(f"interpretando segmento {segment_num}/{total} ({len(segment)} chars)")

    resp = ollama_sdk.chat(
        model=cfg["ollama_model"],
        messages=[
            {"role": "system", "content": _SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"Nome do sujeito: {speaker_name}{ctx_hint}\n\n"
                    f"Texto original:\n{segment}\n\n"
                    f"Reescreva em 3ª pessoa narrativa atribuindo todas as ideias a '{speaker_name}':"
                ),
            },
        ],
        options={"temperature": 0.4, "num_ctx": 8192},
    )
    return resp["message"]["content"].strip()


def interpret_text(content: str, speaker_name: str, cfg: dict[str, Any]) -> str:
    """Interpreta o texto completo em segmentos e une os resultados."""
    segments = _split_into_segments(content, MAX_SEGMENT_CHARS, SEGMENT_OVERLAP_CHARS)
    log(f"texto dividido em {len(segments)} segmento(s)")

    interpreted_parts: list[str] = []
    for i, seg in enumerate(segments, 1):
        part = _interpret_segment(seg, speaker_name, cfg, i, len(segments))
        interpreted_parts.append(part)

    return "\n\n".join(interpreted_parts)


# ---------------------------------------------------------------------------
# Speaker name extraction
# ---------------------------------------------------------------------------

def _extract_speaker_name(title: str) -> str:
    """Tenta extrair o nome do palestrante/autor do título do documento.

    Ex: 'Ana Estela Haddad - Inovação e Tecnologia | Prêmio...' → 'Ana Estela Haddad'
    Ex: 'Projeto do PROADI-SUS utiliza inteligência artificial' → título completo (sem pessoa clara)
    """
    # Padrão: Nome Próprio seguido de separador (-, |, :, —)
    m = re.match(r'^([A-ZÁÉÍÓÚÃÕÂÊÔÇÜ][a-záéíóúãõâêôçü]+(?:\s+(?:de\s+|da\s+|do\s+)?[A-ZÁÉÍÓÚÃÕÂÊÔÇÜ][a-záéíóúãõâêôçü]+){1,4})\s*[-|:—]', title)
    if m:
        return m.group(1).strip()
    # Fallback: retorna o título completo
    return title.strip()


# ---------------------------------------------------------------------------
# File handling
# ---------------------------------------------------------------------------

def _read_md_file(file_path: Path) -> tuple[dict[str, Any], str]:
    """Lê frontmatter e conteúdo do arquivo .md. Retorna (meta, content)."""
    try:
        import frontmatter
        post = frontmatter.load(str(file_path))
        return dict(post.metadata), post.content.strip()
    except Exception as exc:
        emit_error(f"Falha ao ler arquivo {file_path}: {exc}")


def _append_interpretation(file_path: Path, interpreted_text: str) -> int:
    """Appenda a seção '## Interpretação' ao arquivo .md. Retorna chars adicionados."""
    current = file_path.read_text(encoding="utf-8")

    # Remove interpretação anterior se existir (para re-interpret)
    if SECTION_MARKER in current:
        current = current[:current.index(SECTION_MARKER)].rstrip()

    addition = f"\n\n{SECTION_MARKER}\n\n{interpreted_text}\n"
    file_path.write_text(current + addition, encoding="utf-8")
    return len(addition)


# ---------------------------------------------------------------------------
# Batch helpers
# ---------------------------------------------------------------------------

def _resolve_file_from_batch(batch_id: str, item_index: int, persona: str, cfg: dict[str, Any]) -> Path:
    """Resolve caminho do .md a partir do batch."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from batch_manager import AppConfig as BMConfig, load_batch
        batch = load_batch(batch_id, persona, BMConfig())
    except Exception as exc:
        emit_error(f"Falha ao carregar batch '{batch_id}': {exc}")

    items = batch.get("items", [])
    if item_index >= len(items):
        emit_error(f"Item index {item_index} fora do range (batch tem {len(items)} item(s))")

    item = items[item_index]
    # Tenta pegar o caminho do .md do campo 'markdown_file' se existir
    md_file = item.get("markdown_file", "")
    if md_file and Path(md_file).exists():
        return Path(md_file)

    # Monta o caminho esperado pelo formatter
    title = item.get("title", batch_id)
    slug = re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_")[:80]
    md_dir = cfg["data_dir"] / "markdown" / persona
    # Tenta encontrar o arquivo pelo slug
    candidates = list(md_dir.glob(f"{slug}*.md")) + list(md_dir.glob(f"*{batch_id}*.md"))
    if candidates:
        return candidates[0]

    emit_error(f"Arquivo .md não encontrado para batch '{batch_id}' item {item_index}. "
               f"Execute o formatter primeiro.")


def _update_batch_task(batch_id: str, item_index: int, persona: str) -> None:
    """Marca task 'interpret' como done no batch manifest."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from batch_manager import AppConfig as BMConfig, update_item_task_status
        update_item_task_status(batch_id, persona, item_index, "interpret", "done", cfg=BMConfig())
    except Exception:
        pass  # Não crítico


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Interpreter: rewrite content in 3rd person narrative")
    parser.add_argument("--file", default="", help="Caminho direto ao arquivo .md")
    parser.add_argument("--batch-id", default="", help="ID do batch (para resolver arquivo e atualizar manifest)")
    parser.add_argument("--item-index", type=int, default=0)
    parser.add_argument("--persona", default="")
    parser.add_argument("--force", action="store_true", help="Re-interpreta mesmo se já interpretado")
    args = parser.parse_args()

    if not args.file and not args.batch_id:
        emit_error("Forneça --file ou --batch-id.")

    cfg = load_config()

    # Resolve arquivo
    if args.file:
        file_path = Path(args.file)
        if not file_path.is_absolute():
            file_path = cfg["root"] / file_path
        if not file_path.exists():
            emit_error(f"Arquivo não encontrado: {file_path}")
        batch_id = args.batch_id or None
    elif args.batch_id:
        file_path = _resolve_file_from_batch(args.batch_id, args.item_index, args.persona, cfg)
        batch_id = args.batch_id
    else:
        emit_error("Forneça --file ou --batch-id.")

    log(f"arquivo: {file_path}")

    # Lê frontmatter e conteúdo
    meta, content = _read_md_file(file_path)

    # Verifica se já foi interpretado
    raw_text = file_path.read_text(encoding="utf-8")
    if SECTION_MARKER in raw_text and not args.force:
        log("já interpretado — pulando (use --force para re-interpretar)")
        emit({"status": "skipped", "file": str(file_path), "reason": "already_interpreted"})

    if not content:
        emit_error("Arquivo não tem conteúdo após o frontmatter.")

    # Extrai nome do palestrante/autor do título
    title = str(meta.get("title", file_path.stem))
    speaker_name = _extract_speaker_name(title)
    log(f"palestrante/autor identificado: '{speaker_name}'")

    # Interpreta
    interpreted = interpret_text(content, speaker_name, cfg)
    if not interpreted.strip():
        emit_error("LLM não retornou texto interpretado.")

    # Salva no arquivo
    chars_added = _append_interpretation(file_path, interpreted)
    log(f"interpretação appendada: {chars_added} chars adicionados")

    # Atualiza batch task se veio de batch
    if batch_id:
        _update_batch_task(batch_id, args.item_index, args.persona)
        log(f"batch {batch_id} item {args.item_index}: task 'interpret' → done")

    emit({
        "status": "done",
        "file": str(file_path),
        "speaker_name": speaker_name,
        "chars_added": chars_added,
        "segments": len(_split_into_segments(content, MAX_SEGMENT_CHARS, SEGMENT_OVERLAP_CHARS)),
    })


if __name__ == "__main__":
    main()

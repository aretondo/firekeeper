"""
app.py — Firekeeper: Interface chat tipo WhatsApp.

Toda a interação acontece via chat natural.
O intent_parser classifica a intenção e o app pede confirmação
antes de executar ações irreversíveis (format → chunk → embed).

Execução:
    streamlit run app.py
    ou use run.bat
"""

import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import streamlit as st

# Garante UTF-8 no stdout/stderr do próprio processo Streamlit (Windows cp1252 fix)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# ---------------------------------------------------------------------------
# Caminhos
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT / "tools"
DATA_DIR = ROOT / "data"

sys.path.insert(0, str(TOOLS_DIR))

from app_themes import THEMES, DEFAULT_THEME, apply_theme  # noqa: E402

# ---------------------------------------------------------------------------
# Configuração de página
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="Firekeeper 🔥",
    page_icon="🔥",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Estado de sessão
# ---------------------------------------------------------------------------

_DEFAULTS: dict = {
    "theme": DEFAULT_THEME,
    "chat_history": [],
    "pending_action": None,
    "_pending_ingest": None,
    "active_persona": "",
    "pipeline_running": False,
}
for _k, _v in _DEFAULTS.items():
    if _k not in st.session_state:
        st.session_state[_k] = _v

apply_theme(st.session_state.theme)

# ---------------------------------------------------------------------------
# Utilitários de execução
# ---------------------------------------------------------------------------


# Env passado a todos os subprocessos: força UTF-8 no stdout/stderr deles (Windows fix)
import os as _os
_SUBPROCESS_ENV = {**_os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}


def run_tool(*args: str, timeout: int = 300) -> dict:
    cmd = [sys.executable] + [str(a) for a in args]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
            cwd=str(ROOT), env=_SUBPROCESS_ENV,
        )
        # Echo subprocess stderr to our own terminal (useful during development)
        if proc.stderr.strip():
            print(proc.stderr, file=sys.stderr, flush=True)
        stdout = proc.stdout.strip()
        if not stdout:
            return {"error": f"Sem saída. stderr: {proc.stderr.strip()[:300]}", "step": "app"}
        start = stdout.find("{")
        if start < 0:
            return {"error": f"Nenhum JSON: {stdout[:200]}", "step": "app"}
        return json.loads(stdout[start:])
    except subprocess.TimeoutExpired:
        return {"error": f"Tempo limite atingido ({timeout}s).", "step": "app"}
    except json.JSONDecodeError as exc:
        return {"error": f"JSON inválido: {exc}", "step": "app"}
    except Exception as exc:
        return {"error": str(exc), "step": "app"}


def run_tool_streaming(progress_placeholder, *args: str, timeout: int = 600) -> dict:
    import re as _re
    import time

    cmd = [sys.executable] + [str(a) for a in args]
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", cwd=str(ROOT), env=_SUBPROCESS_ENV,
        )
    except Exception as exc:
        return {"error": str(exc), "step": "app"}

    stderr_q: queue.Queue[str] = queue.Queue()
    stdout_buf: list[str] = []
    stdout_done = threading.Event()

    def _read_stderr() -> None:
        buf = ""
        try:
            for chunk in iter(lambda: proc.stderr.read(256), ""):
                buf += chunk
                parts = _re.split(r"[\r\n]", buf)
                buf = parts[-1]
                for line in parts[:-1]:
                    if line.strip():
                        stderr_q.put(line)
                        # Echo to parent terminal so logs appear in the Streamlit console
                        print(line, file=sys.stderr, flush=True)
            if buf.strip():
                stderr_q.put(buf)
                print(buf, file=sys.stderr, flush=True)
        except Exception:
            pass

    def _read_stdout() -> None:
        try:
            data = proc.stdout.read()
            stdout_buf.append(data)
        except Exception:
            pass
        finally:
            stdout_done.set()

    threading.Thread(target=_read_stderr, daemon=True).start()
    threading.Thread(target=_read_stdout, daemon=True).start()

    start = time.time()
    while proc.poll() is None:
        if time.time() - start > timeout:
            proc.kill()
            stdout_done.wait(timeout=3)
            return {"error": f"Tempo limite atingido ({timeout}s).", "step": "app"}
        last_line = None
        try:
            while True:
                last_line = stderr_q.get_nowait()
        except queue.Empty:
            pass
        if last_line:
            clean = last_line.strip()
            if "%" in clean and "|" in clean:
                pct_part = clean.split("%")[0].strip()
                try:
                    pct = int(float(pct_part))
                    elapsed = int(time.time() - start)
                    progress_placeholder.caption(f"⏳ {pct}% concluído ({elapsed}s)")
                except ValueError:
                    progress_placeholder.caption(f"⏳ {clean}")
            elif clean:
                progress_placeholder.caption(f"⏳ {clean}")
        time.sleep(0.3)

    stdout_done.wait(timeout=15)
    stdout_data = "".join(stdout_buf).strip()
    if not stdout_data:
        return {"error": "Sem saída da ferramenta.", "step": "app"}
    start_brace = stdout_data.find("{")
    if start_brace < 0:
        return {"error": f"Nenhum JSON: {stdout_data[:200]}", "step": "app"}
    try:
        return json.loads(stdout_data[start_brace:])
    except json.JSONDecodeError as exc:
        return {"error": f"JSON inválido: {exc}", "step": "app"}


def is_error(result: dict) -> bool:
    return "error" in result


def get_personas() -> list[dict]:
    result = run_tool(str(TOOLS_DIR / "persona_manager.py"), "--list", timeout=30)
    return result.get("personas", [])


# ---------------------------------------------------------------------------
# Helpers de batch e pipeline
# ---------------------------------------------------------------------------


def load_batch_preview(batch_id: str, persona: str, max_chars: int = 500) -> str:
    raw_dir = DATA_DIR / "raw" / persona / batch_id
    if not raw_dir.exists():
        return "(sem preview disponível)"
    for pattern in ["*_dom.txt", "*_raw.txt", "*_ocr.txt"]:
        for candidate in sorted(raw_dir.glob(pattern)):
            try:
                text = candidate.read_text(encoding="utf-8", errors="ignore").strip()
                if text:
                    return text[:max_chars] + ("…" if len(text) > max_chars else "")
            except Exception:
                continue
    return "(sem preview disponível)"


def process_batch_items(batch_id: str, persona: str, pipeline_status) -> dict:
    try:
        from tools.batch_manager import AppConfig as BMConfig, load_batch
        batch = load_batch(batch_id, persona, BMConfig())
    except Exception as exc:
        return {"error": f"Falha ao carregar batch '{batch_id}': {exc}", "step": "app"}

    items = batch.get("items", [])
    if not items:
        return {"error": "Batch sem itens.", "step": "app"}

    for item in items:
        transcribe_state = item.get("tasks", {}).get("transcribe", "pending")
        if transcribe_state in {"done", "skipped"}:
            continue
        audio_path = item.get("downloaded_file") or item.get("file", "")
        if not audio_path:
            continue
        pipeline_status.update(label=f"🎙️ Transcrevendo `{item.get('title', batch_id)}`...")
        wp = st.empty()
        tr = run_tool_streaming(
            wp,
            str(TOOLS_DIR / "transcriber.py"),
            "--input", str(Path(audio_path) if Path(audio_path).is_absolute() else ROOT / audio_path),
            "--persona", persona,
            timeout=600,
        )
        wp.empty()
        if is_error(tr):
            st.warning(f"⚠️ Transcrição falhou: {tr['error']}")

    pipeline_status.update(label="📝 Formatando e indexando...")
    total_chunks = 0
    fmt_ok = 0
    for idx in range(len(items)):
        fmt = run_tool(
            str(TOOLS_DIR / "formatter.py"),
            "--batch-id", batch_id, "--item-index", str(idx), "--persona", persona,
            timeout=120,
        )
        if is_error(fmt):
            st.warning(f"⚠️ Formatação falhou (item {idx}): {fmt['error']}")
            continue
        md_file = fmt.get("file", "")
        if not md_file:
            continue
        ing = run_tool(
            str(TOOLS_DIR / "ingestor.py"),
            "--file", md_file, "--collection", persona,
            timeout=120,
        )
        if is_error(ing):
            st.warning(f"⚠️ Indexação falhou (item {idx}): {ing['error']}")
            continue
        total_chunks += ing.get("chunks_inserted", 0)
        fmt_ok += 1

    if fmt_ok == 0:
        return {"error": "Nenhum item foi indexado com sucesso.", "step": "format/index"}

    pipeline_status.update(
        label=f"✅ {total_chunks} fragmento(s) na memória de {persona}.",
        state="complete",
    )
    return {"chunks_inserted": total_chunks, "batch_id": batch_id, "items_indexed": fmt_ok}


def resume_pipeline(batch_id: str, item: dict, persona: str) -> None:
    tasks = item.get("tasks", {})
    item_index = item.get("index", 0)
    mp3_path = item.get("downloaded_file", "")
    title = item.get("title", batch_id)

    with st.status(f"Retomando — {title}", expanded=True) as status:
        if tasks.get("transcribe") not in {"done", "skipped"}:
            if not mp3_path:
                status.update(label="❌ Arquivo de áudio não encontrado.", state="error")
                return
            status.update(label="🎙️ Transcrevendo...")
            wp = st.empty()
            tr = run_tool_streaming(
                wp, str(TOOLS_DIR / "transcriber.py"),
                "--input", mp3_path, "--persona", persona, timeout=600,
            )
            wp.empty()
            if is_error(tr):
                status.update(label="❌ Falha na transcrição.", state="error")
                st.error(tr["error"])
                return

        status.update(label="📝 Formatando...")
        fmt = run_tool(
            str(TOOLS_DIR / "formatter.py"),
            "--batch-id", batch_id, "--item-index", str(item_index), "--persona", persona,
            timeout=120,
        )
        if is_error(fmt):
            status.update(label="❌ Falha na formatação.", state="error")
            st.error(fmt["error"])
            return

        status.update(label="🧩 Indexando...")
        ing = run_tool(
            str(TOOLS_DIR / "ingestor.py"),
            "--file", fmt.get("file", ""), "--collection", persona,
            timeout=120,
        )
        if is_error(ing):
            status.update(label="❌ Falha na indexação.", state="error")
            st.error(ing["error"])
            return

        status.update(
            label=f"✅ {ing.get('chunks_inserted', 0)} fragmento(s) indexado(s).",
            state="complete",
        )


def prepare_url_batch(persona: str, url: str, progress_status) -> dict:
    audio_domains = {"soundcloud.com", "youtube.com", "youtu.be", "spotify.com", "anchor.fm"}
    is_audio = any(d in url.lower() for d in audio_domains)

    if is_audio:
        progress_status.update(label=f"⬇️ Baixando áudio de `{url}`...")
        result = run_tool(
            str(TOOLS_DIR / "downloader.py"),
            "--url", url, "--persona", persona,
            timeout=180,
        )
    else:
        progress_status.update(label=f"🌐 Analisando site `{url}`...")
        _prog = st.empty()
        result = run_tool_streaming(
            _prog,
            str(TOOLS_DIR / "site_analyzer.py"),
            "--url", url, "--persona", persona,
            "--max-scrolls", "5", "--max-clicks", "3", "--max-depth", "1",
            timeout=300,
        )
        _prog.empty()

    if is_error(result):
        return result

    batch_id = result.get("batch_id", "")
    if not batch_id:
        return {"error": "Ferramenta não retornou batch_id.", "step": "prepare"}

    preview = load_batch_preview(batch_id, persona)
    return {
        "type": "teach_url",
        "batch_id": batch_id,
        "persona": persona,
        "source_label": url,
        "preview": preview,
        "is_audio": is_audio,
    }


def prepare_upload_batch(persona: str, uploaded_file, progress_status) -> dict:
    temp_dir = Path(tempfile.mkdtemp(prefix="firekeeper_upload_"))
    try:
        temp_path = temp_dir / uploaded_file.name
        temp_path.write_bytes(uploaded_file.getbuffer())
        progress_status.update(label=f"📥 Preparando `{uploaded_file.name}`...")
        result = run_tool(
            str(TOOLS_DIR / "uploader.py"),
            "--file", str(temp_path), "--persona", persona,
            timeout=180,
        )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    if is_error(result):
        return result

    batch_id = result.get("batch_id", "")
    if not batch_id:
        return {"error": "Uploader não retornou batch_id.", "step": "prepare"}

    preview = load_batch_preview(batch_id, persona)
    return {
        "type": "teach_upload",
        "batch_id": batch_id,
        "persona": persona,
        "source_label": uploaded_file.name,
        "preview": preview,
        "is_audio": False,
    }


def chat_add(role: str, text: str) -> None:
    st.session_state.chat_history.append({"role": role, "text": text})


def _do_ingest(pending: dict) -> None:
    persona = pending["persona"]
    with st.status("Indexando na memória...", expanded=True) as ps:
        result = process_batch_items(pending["batch_id"], persona, ps)
    if is_error(result):
        chat_add("assistant", f"❌ Falha: {result['error']}")
    else:
        n = result.get("chunks_inserted", 0)
        chat_add(
            "assistant",
            f"✅ **{n} fragmento(s)** guardado(s) na memória de **{persona}**.\n\n"
            f"Origem: `{pending['source_label']}`",
        )


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.title("🔥 Firekeeper")
    st.caption("Sistema de memória com IA")
    st.divider()

    personas = get_personas()
    persona_names = [p["name"] for p in personas]

    if not persona_names:
        st.warning("Nenhuma persona. Crie com:\n`python tools/persona_manager.py --create <nome>`")
        st.session_state.active_persona = ""
    else:
        prev_persona = st.session_state.active_persona
        default_idx = persona_names.index(prev_persona) if prev_persona in persona_names else 0
        selected_persona = st.selectbox(
            "Persona ativa",
            options=persona_names,
            index=default_idx,
            disabled=st.session_state.pipeline_running,
        )
        st.session_state.active_persona = selected_persona

    st.divider()

    st.caption("📎 Enviar arquivo")
    sidebar_uploads = st.file_uploader(
        "Arquivos",
        type=["mp3", "wav", "m4a", "aac", "ogg", "txt", "pdf",
              "jpg", "jpeg", "png", "webp", "gif"],
        accept_multiple_files=True,
        label_visibility="collapsed",
        key="sidebar_uploader",
    )
    if sidebar_uploads:
        if st.button(
            "📤 Preparar para confirmação",
            disabled=st.session_state.pipeline_running or not st.session_state.active_persona,
        ):
            persona = st.session_state.active_persona
            st.session_state.pipeline_running = True
            for f in sidebar_uploads:
                chat_add("user", f"📎 Arquivo: `{f.name}`")
                with st.status(f"Preparando `{f.name}`...", expanded=True) as ps:
                    result = prepare_upload_batch(persona, f, ps)
                if is_error(result):
                    chat_add("assistant", f"❌ Falha ao preparar `{f.name}`: {result['error']}")
                else:
                    st.session_state.pending_action = result
                    snippet = result["preview"][:300].replace("\n", " ")
                    chat_add(
                        "assistant",
                        f"Preparei **{f.name}** para a memória de **{persona}**.\n\n"
                        f"**Preview:**\n> {snippet}\n\n"
                        f"Quer guardar na memória? Use os botões ou responda **sim**.",
                    )
            st.session_state.pipeline_running = False
            st.rerun()

    st.divider()

    with st.expander("🧠 Memórias", expanded=False):
        if not persona_names:
            st.info("Nenhuma persona.")
        else:
            try:
                from tools.batch_manager import list_batches, load_batch, AppConfig as BMConfig
                bm_cfg = BMConfig()
                for p in personas:
                    pname = p["name"]
                    doc_count = p.get("doc_count", 0)
                    st.markdown(f"**{pname}** — {doc_count} fragmentos")
                    batch_ids = list_batches(pname, bm_cfg)
                    for bid in batch_ids[-5:]:
                        try:
                            batch = load_batch(bid, pname, bm_cfg)
                            items = batch.get("items", [])
                            created = batch.get("created", "")[:10]
                            st.caption(f"  📦 {bid[:16]}… ({len(items)}) {created}")
                            for item in items:
                                tasks = item.get("tasks", {})
                                pending_t = [
                                    t for t, s in tasks.items()
                                    if s not in {"done", "skipped"} and t != "download"
                                ]
                                if pending_t and tasks.get("download") == "done":
                                    btn_key = f"resume_{bid}_{item.get('index', 0)}"
                                    if st.button(f"▶️ Retomar {bid[:10]}…", key=btn_key):
                                        st.session_state.pipeline_running = True
                                        resume_pipeline(bid, item, pname)
                                        st.session_state.pipeline_running = False
                                        st.rerun()
                        except Exception:
                            pass
                    # Thumbnails de screenshots
                    raw_base = bm_cfg.raw_data_dir / pname
                    if raw_base.exists():
                        for bid in batch_ids[-3:]:
                            raw_dir = raw_base / bid
                            if raw_dir.exists():
                                imgs = sorted([
                                    f for f in raw_dir.iterdir()
                                    if f.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
                                ])
                                if imgs:
                                    with st.expander(f"📷 {bid[:12]}… ({len(imgs)})", expanded=False):
                                        cols = st.columns(min(len(imgs[:6]), 3))
                                        for i, img in enumerate(imgs[:6]):
                                            with cols[i % 3]:
                                                st.image(str(img), caption=img.name, use_column_width=True)
                    st.divider()
            except Exception as exc:
                st.warning(f"Erro ao carregar memórias: {exc}")

    st.divider()

    theme_keys = list(THEMES.keys())
    theme_labels = [THEMES[k]["label"] for k in theme_keys]
    selected_label = st.selectbox(
        "Tema",
        options=theme_labels,
        index=theme_keys.index(st.session_state.theme),
        disabled=st.session_state.pipeline_running,
    )
    chosen_theme = theme_keys[theme_labels.index(selected_label)]
    if chosen_theme != st.session_state.theme and not st.session_state.pipeline_running:
        st.session_state.theme = chosen_theme
        st.rerun()

    if st.session_state.pipeline_running:
        st.warning("⚙️ Pipeline em execução...")

    st.caption("FASE 12 — v0.1")

# ---------------------------------------------------------------------------
# Área de chat principal
# ---------------------------------------------------------------------------

for msg in st.session_state.chat_history:
    with st.chat_message(msg["role"]):
        st.markdown(msg["text"])

# ---------------------------------------------------------------------------
# Ingest em tela cheia (executado fora de qualquer coluna — largura total)
# ---------------------------------------------------------------------------

if st.session_state.get("_pending_ingest"):
    _ingest_action = st.session_state.pop("_pending_ingest")
    _do_ingest(_ingest_action)
    st.session_state.pipeline_running = False
    st.rerun()

# ---------------------------------------------------------------------------
# Card de confirmação pendente
# ---------------------------------------------------------------------------

if st.session_state.pending_action:
    pending = st.session_state.pending_action
    persona_p = pending["persona"]
    source = pending["source_label"]
    preview = pending["preview"]

    with st.chat_message("assistant"):
        st.markdown(
            f"**Conteúdo obtido de `{source}` para a memória de {persona_p}:**\n\n"
            f"```\n{preview[:400]}\n```\n\n"
            f"**Deseja guardar isso na memória?**"
        )
        c1, c2, _ = st.columns([1, 1, 5])
        with c1:
            if st.button(
                "✅ Sim, guardar",
                type="primary",
                key="confirm_yes",
                disabled=st.session_state.pipeline_running,
            ):
                action = st.session_state.pending_action
                st.session_state.pending_action = None
                st.session_state.pipeline_running = True
                chat_add("user", "Sim, guardar.")
                st.session_state["_pending_ingest"] = action
                st.rerun()
        with c2:
            if st.button(
                "❌ Não",
                key="confirm_no",
                disabled=st.session_state.pipeline_running,
            ):
                st.session_state.pending_action = None
                chat_add("user", "Não, descartar.")
                chat_add(
                    "assistant",
                    "Ok, não indexei. O conteúdo bruto permanece em `data/raw/` "
                    "caso queira recuperar depois.",
                )
                st.rerun()

# ---------------------------------------------------------------------------
# Entrada do usuário
# ---------------------------------------------------------------------------

user_input = st.chat_input(
    "Mensagem... (ex: guarda https://... na memória do Romano  |  o que o Romano sabe sobre...?)",
    disabled=st.session_state.pipeline_running,
)

if not user_input:
    st.stop()

chat_add("user", user_input)
active_persona = st.session_state.active_persona

# Se há ação pendente, testa confirm/reject primeiro
if st.session_state.pending_action:
    lower = user_input.strip().lower()
    first = lower.split()[0] if lower.split() else ""

    CONFIRM_SET = {"sim", "s", "pode", "vai", "ok", "confirma", "confirmo", "guarda", "salva", "yes", "bora"}
    REJECT_SET = {"não", "nao", "n", "cancela", "para", "desiste", "esquece", "ignora", "no", "deixa"}

    if first in CONFIRM_SET:
        action = st.session_state.pending_action
        st.session_state.pending_action = None
        st.session_state.pipeline_running = True
        _do_ingest(action)
        st.session_state.pipeline_running = False
        st.rerun()
    elif first in REJECT_SET:
        st.session_state.pending_action = None
        chat_add(
            "assistant",
            "Ok, descartei. Conteúdo bruto permanece em `data/raw/` para referência futura.",
        )
        st.rerun()
    else:
        # Novo comando enquanto havia pendência — cancela e processa novo comando
        st.session_state.pending_action = None
        chat_add("assistant", "ℹ️ Cancelei a ação anterior. Processando novo comando...")

# Interpreta intenção via intent_parser
with st.spinner("Interpretando..."):
    intent = run_tool(
        str(TOOLS_DIR / "intent_parser.py"),
        "--message", user_input,
        *(["--persona", active_persona] if active_persona else []),
        timeout=60,
    )

if is_error(intent):
    chat_add("assistant", f"❌ Erro ao interpretar: {intent['error']}")
    st.rerun()

action = intent.get("action", "unknown")
intent_persona = (intent.get("persona") or "").strip() or active_persona
url = (intent.get("url") or "").strip()
question = (intent.get("question") or "").strip() or user_input

# confirm / reject via LLM (sem pending ativo)
if action in {"confirm", "reject"}:
    chat_add("assistant", "Não há nenhuma ação pendente para confirmar ou cancelar.")
    st.rerun()

# create_persona
if action == "create_persona":
    import unicodedata as _unicodedata

    raw_name = (intent.get("name") or "").strip()
    description = (intent.get("description") or "").strip()

    # If the LLM/heuristic couldn't extract a clean slug, ask the user
    if not raw_name or raw_name in {"persona", "assistente", "agente", "nova", "novo"}:
        chat_add(
            "assistant",
            "❓ Qual deve ser o **nome interno** (slug) da nova persona?\n\n"
            "Use apenas letras, números e `_` ou `-`. Exemplo: `proadi_susi`",
        )
        st.rerun()

    # Normalize slug (remove accents, lower, replace invalid chars)
    nfkd = _unicodedata.normalize("NFKD", raw_name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9_-]+", "_", nfkd.lower()).strip("_-")

    if not slug:
        chat_add("assistant", "❌ Nome inválido. Use apenas letras e números.")
        st.rerun()

    with st.spinner(f"Criando persona **{slug}**..."):
        result = run_tool(
            str(TOOLS_DIR / "persona_manager.py"),
            "--create", slug,
            "--description", description,
            timeout=30,
        )

    if is_error(result):
        chat_add("assistant", f"❌ Falha ao criar persona: {result['error']}")
    else:
        st.session_state.active_persona = slug
        chat_add(
            "assistant",
            f"✅ Persona **{slug}** criada com sucesso!\n\n"
            f"Já defini ela como persona ativa. Agora você pode:\n"
            f"- Ensinar: `Guarda https://... na memória de {slug}`\n"
            f"- Perguntar: `O que a {slug} sabe sobre...?`",
        )
    st.rerun()

# teach
if action == "teach":
    if not url:
        chat_add(
            "assistant",
            "❓ Qual URL devo guardar?\n\n"
            "Exemplo: `Guarda https://bancodeimagens.io na memória do Romano`",
        )
        st.rerun()
    if not intent_persona:
        chat_add(
            "assistant",
            "❓ Para qual persona?\n\n"
            "Exemplo: `Guarda https://... na memória do Romano`",
        )
        st.rerun()

    # Intercept search engine URLs → route to web_searcher
    from tools.web_searcher import is_search_engine_url, extract_query_from_url
    if is_search_engine_url(url):
        _q = extract_query_from_url(url)
        if _q:
            chat_add(
                "assistant",
                f"🔍 URL de buscador detectada. Vou pesquisar **\"{_q}\"** via DuckDuckGo "
                f"e visitar cada resultado com o Playwright (screenshots incluídos).",
            )
            with st.status(f"Buscando \"{_q}\"...", expanded=True) as ps:
                _prog = st.empty()
                result = run_tool_streaming(
                    _prog,
                    str(TOOLS_DIR / "web_searcher.py"),
                    "--query", _q, "--persona", intent_persona,
                    "--max-results", "5",
                    timeout=600,
                )
                _prog.empty()
            if is_error(result):
                chat_add("assistant", f"❌ Falha na busca: {result['error']}")
                st.rerun()
            n = result.get("items_crawled", 0)
            bid = result.get("batch_id", "")
            preview = load_batch_preview(bid, intent_persona)
            st.session_state.pending_action = {
                "type": "teach_url",
                "batch_id": bid,
                "persona": intent_persona,
                "source_label": f"web_search:{_q}",
                "preview": preview,
                "is_audio": False,
            }
            snippet = preview[:400].replace("\n", " ")
            chat_add(
                "assistant",
                f"🔍 Pesquisa concluída — **{n} página(s)** visitada(s) com screenshots.\n\n"
                f"**Preview:**\n> {snippet}\n\n"
                f"**Quer salvar isso na memória de {intent_persona}?** Responda **sim** ou use os botões.",
            )
            st.rerun()

    with st.status(f"Preparando `{url}`...", expanded=True) as ps:
        result = prepare_url_batch(intent_persona, url, ps)

    if is_error(result):
        chat_add("assistant", f"❌ Falha ao preparar: {result['error']}")
        st.rerun()

    st.session_state.pending_action = result
    snippet = result["preview"][:400].replace("\n", " ")
    chat_add(
        "assistant",
        f"Obtive o conteúdo de `{result['source_label']}` para a memória de **{result['persona']}**.\n\n"
        f"**Preview:**\n> {snippet}\n\n"
        f"**Quer salvar isso na memória?** Responda **sim** ou use os botões acima.",
    )
    st.rerun()

# search_web
if action == "search_web":
    _query = (intent.get("query") or "").strip() or user_input
    if not intent_persona:
        chat_add(
            "assistant",
            "❓ Para qual persona devo guardar os resultados?\n\n"
            "Exemplo: `Pesquisa sobre Ana Estela Haddad na web para o Romano`",
        )
        st.rerun()
    chat_add(
        "assistant",
        f"🔍 Vou pesquisar **\"{_query}\"** no DuckDuckGo e visitar cada resultado "
        f"com o Playwright (DOM + screenshots). Isso pode levar alguns minutos...",
    )
    with st.status(f"Buscando \"{_query}\"...", expanded=True) as ps:
        _prog = st.empty()
        result = run_tool_streaming(
            _prog,
            str(TOOLS_DIR / "web_searcher.py"),
            "--query", _query, "--persona", intent_persona,
            "--max-results", "5",
            timeout=600,
        )
        _prog.empty()
    if is_error(result):
        chat_add("assistant", f"❌ Falha na busca: {result['error']}")
        st.rerun()
    n = result.get("items_crawled", 0)
    bid = result.get("batch_id", "")
    preview = load_batch_preview(bid, intent_persona)
    st.session_state.pending_action = {
        "type": "teach_url",
        "batch_id": bid,
        "persona": intent_persona,
        "source_label": f"web_search:{_query}",
        "preview": preview,
        "is_audio": False,
    }
    snippet = preview[:400].replace("\n", " ")
    chat_add(
        "assistant",
        f"✅ Pesquisa concluída — **{n} página(s)** visitada(s) com screenshots.\n\n"
        f"**Preview:**\n> {snippet}\n\n"
        f"**Quer salvar isso na memória de {intent_persona}?** Responda **sim** ou use os botões.",
    )
    st.rerun()

# ask
if action == "ask":
    if not intent_persona:
        chat_add(
            "assistant",
            "❓ Qual persona devo consultar?\n\n"
            "Exemplo: `O que o Romano sabe sobre caridade?`",
        )
        st.rerun()

    with st.spinner(f"Consultando memória de **{intent_persona}**..."):
        result = run_tool(
            str(TOOLS_DIR / "qa.py"),
            "--persona", intent_persona,
            "--question", question,
            "--top-k", "5",
            timeout=180,
        )

    if is_error(result):
        chat_add("assistant", f"❌ Erro na consulta: {result['error']}")
    else:
        answer = result.get("answer", "(sem resposta)")
        sources = result.get("sources", [])
        text = answer
        if sources:
            text += f"\n\n_Fontes: {len(sources)} trecho(s) consultado(s)._"
        chat_add("assistant", text)
    st.rerun()

# list
if action == "list":
    if not intent_persona:
        chat_add("assistant", "❓ De qual persona quer ver os batches?")
        st.rerun()
    try:
        from tools.batch_manager import list_batches, load_batch, AppConfig as BMConfig
        bm_cfg = BMConfig()
        batch_ids = list_batches(intent_persona, bm_cfg)
        if not batch_ids:
            chat_add("assistant", f"Nenhum batch encontrado para **{intent_persona}**.")
        else:
            lines = [f"**{intent_persona}** — {len(batch_ids)} batch(es):"]
            for bid in batch_ids[-10:]:
                try:
                    b = load_batch(bid, intent_persona, bm_cfg)
                    items = b.get("items", [])
                    created = b.get("created", "")[:10]
                    lines.append(f"- `{bid}` — {len(items)} item(s) — {created}")
                except Exception:
                    lines.append(f"- `{bid}`")
            chat_add("assistant", "\n".join(lines))
    except Exception as exc:
        chat_add("assistant", f"❌ Erro ao listar: {exc}")
    st.rerun()

# unknown
suggestion = intent.get("suggestion", "")
msg = "❓ Não entendi o comando.\n\n"
if suggestion:
    msg += suggestion
else:
    msg += (
        "**Exemplos:**\n"
        "- `Guarda https://bancodeimagens.io na memória do Romano`\n"
        "- `O que o Romano sabe sobre caridade?`\n"
        "- `Lista as memórias do Romano`\n"
        "- Envie um arquivo pela barra lateral (📎)"
    )
chat_add("assistant", msg)
st.rerun()

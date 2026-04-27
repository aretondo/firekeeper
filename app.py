"""
app.py — Firekeeper: Interface Streamlit.

Abas:
- 📚 Ensinar   → pipeline completo (download → transcribe → format → ingest)
- 💬 Perguntar → RAG via qa.py
- 🧠 Memórias  → lista de batches e doc counts por persona

Execução:
    streamlit run app.py
    ou use run.bat
"""

import json
import queue
import subprocess
import sys
import threading
from pathlib import Path

import streamlit as st

# ---------------------------------------------------------------------------
# Caminhos
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT / "tools"

# Adiciona tools/ ao path para importações diretas
sys.path.insert(0, str(TOOLS_DIR))

from app_themes import THEMES, DEFAULT_THEME, apply_theme  # noqa: E402

# ---------------------------------------------------------------------------
# Configuração de página (DEVE ser o primeiro comando Streamlit)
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

if "theme" not in st.session_state:
    st.session_state.theme = DEFAULT_THEME
if "pipeline_running" not in st.session_state:
    st.session_state.pipeline_running = False

# Injeta CSS do tema atual (executado em todo re-render)
apply_theme(st.session_state.theme)

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.title("🔥 Firekeeper")
    st.caption("Sistema de memória com IA")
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
        st.warning("⚙️ Pipeline em execução\nNão troque de tema.")

    st.divider()
    st.caption("FASE 12 — v0.1")

# ---------------------------------------------------------------------------
# Utilitários
# ---------------------------------------------------------------------------

def run_tool(*args: str, timeout: int = 300) -> dict:
    """Executa uma ferramenta Python (em tools/) e retorna o JSON parseado."""
    cmd = [sys.executable] + [str(a) for a in args]
    print(f"[run_tool] CMD: {' '.join(cmd)}", file=sys.stderr)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(ROOT),
        )
        stdout = proc.stdout.strip()
        if proc.returncode != 0:
            print(f"[run_tool] returncode={proc.returncode} stderr={proc.stderr.strip()[:300]}", file=sys.stderr)
        if not stdout:
            stderr_hint = proc.stderr.strip()[:300] if proc.stderr else ""
            return {
                "error": f"Sem saída da ferramenta. Detalhes: {stderr_hint}",
                "step": "app",
            }
        print(f"[run_tool] stdout[:200]={stdout[:200]}", file=sys.stderr)
        # Localiza o início do objeto JSON (ignora linhas de progresso do yt-dlp)
        start = stdout.find("{")
        if start < 0:
            return {"error": f"Nenhum JSON encontrado na saída: {stdout[:200]}", "step": "app"}
        return json.loads(stdout[start:])
    except subprocess.TimeoutExpired:
        return {"error": f"Tempo limite atingido ({timeout}s).", "step": "app"}
    except json.JSONDecodeError as exc:
        return {"error": f"Resposta inesperada da ferramenta: {exc}", "step": "app"}
    except Exception as exc:
        return {"error": str(exc), "step": "app"}


def run_tool_streaming(progress_placeholder, *args: str, timeout: int = 600) -> dict:
    """
    Executa uma ferramenta Python com streaming de stderr em tempo real.
    Atualiza `progress_placeholder` (st.empty) com cada linha de progresso.
    Retorna o JSON parseado do stdout.

    Fixes vs versão anterior:
    - stdout lido em thread concorrente (evita bloqueio por handles herdados no Windows)
    - stderr lido em chunks com split em \\r e \\n (tqdm usa \\r no Windows sem TTY)
    - logging de CMD e returncode igual ao run_tool
    """
    import re as _re
    import time

    cmd = [sys.executable] + [str(a) for a in args]
    print(f"[run_tool_streaming] CMD: {' '.join(cmd)}", file=sys.stderr)

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(ROOT),
        )
    except Exception as exc:
        return {"error": str(exc), "step": "app"}

    stderr_q: queue.Queue[str] = queue.Queue()
    stdout_buf: list[str] = []
    stdout_done = threading.Event()

    def _read_stderr() -> None:
        # Lê em chunks e divide em \r ou \n — tqdm usa \r no Windows sem TTY
        buf = ""
        try:
            for chunk in iter(lambda: proc.stderr.read(256), ""):
                buf += chunk
                parts = _re.split(r"[\r\n]", buf)
                buf = parts[-1]  # parte incompleta da última linha
                for line in parts[:-1]:
                    if line.strip():
                        stderr_q.put(line)
            if buf.strip():
                stderr_q.put(buf)
        except Exception:
            pass

    def _read_stdout() -> None:
        # Lê todo o stdout em background — nunca bloqueia a thread principal
        try:
            data = proc.stdout.read()
            stdout_buf.append(data)
        except Exception:
            pass
        finally:
            stdout_done.set()

    stderr_thread = threading.Thread(target=_read_stderr, daemon=True)
    stdout_thread = threading.Thread(target=_read_stdout, daemon=True)
    stderr_thread.start()
    stdout_thread.start()

    start = time.time()

    while proc.poll() is None:
        if time.time() - start > timeout:
            proc.kill()
            stdout_done.wait(timeout=3)
            return {"error": f"Tempo limite atingido ({timeout}s).", "step": "app"}

        # Drena a fila e mostra a última linha relevante
        last_line = None
        try:
            while True:
                last_line = stderr_q.get_nowait()
        except queue.Empty:
            pass

        if last_line:
            # Extrai % do tqdm se presente (ex: " 45%|████  | 45/100 [...]")
            clean = last_line.strip()
            if "%" in clean and "|" in clean:
                pct_part = clean.split("%")[0].strip().lstrip()
                try:
                    pct = int(float(pct_part))
                    elapsed = int(time.time() - start)
                    progress_placeholder.caption(f"⏳ Transcrevendo… {pct}% concluído ({elapsed}s)")
                except ValueError:
                    progress_placeholder.caption(f"⏳ {clean}")
            elif clean and not clean.startswith("[NbConvertApp]"):
                progress_placeholder.caption(f"⏳ {clean}")

        time.sleep(0.3)

    # Processo principal saiu. Aguarda a thread de stdout finalizar (até 15s).
    # O timeout cobre o caso em que subprocessos filhos (ex: workers do PyTorch no
    # Windows) herdaram o handle do pipe e ainda não fecharam — o que bloquearia
    # proc.stdout.read() se chamado diretamente na thread principal.
    stdout_done.wait(timeout=15)
    stderr_thread.join(timeout=2)

    stdout_data = "".join(stdout_buf).strip()
    print(
        f"[run_tool_streaming] returncode={proc.returncode}, stdout[:200]={stdout_data[:200]}",
        file=sys.stderr,
    )

    if not stdout_data:
        return {"error": "Sem saída da ferramenta.", "step": "app"}

    start_brace = stdout_data.find("{")
    if start_brace < 0:
        return {"error": f"Nenhum JSON na saída: {stdout_data[:200]}", "step": "app"}
    try:
        return json.loads(stdout_data[start_brace:])
    except json.JSONDecodeError as exc:
        return {"error": f"Resposta inesperada da ferramenta: {exc}", "step": "app"}


def is_error(result: dict) -> bool:
    return "error" in result


def resume_pipeline(batch_id: str, item: dict, persona: str) -> None:
    """Executa as tasks pendentes de um item de batch."""
    tasks = item.get("tasks", {})
    item_index = item.get("index", 0)
    mp3_path = item.get("downloaded_file", "")
    title = item.get("title", batch_id)

    with st.status(f"Retomando pipeline — {title}", expanded=True) as status:

        # ── Transcrição ───────────────────────────────────────────────────
        if tasks.get("transcribe") != "done":
            if not mp3_path:
                status.update(label="❌ Arquivo MP3 não encontrado no batch.", state="error")
                st.error("O item não tem `downloaded_file` registrado. Refaça o download.")
                return

            status.update(label="🎙️ Transcrevendo com Whisper...")
            st.write(f"🎙️ Transcrevendo `{mp3_path}`...")

            whisper_progress = st.empty()
            tr = run_tool_streaming(
                whisper_progress,
                str(TOOLS_DIR / "transcriber.py"),
                "--input", mp3_path,
                "--persona", persona,
                timeout=600,
            )
            whisper_progress.empty()

            if is_error(tr):
                status.update(label="❌ Falha na transcrição.", state="error")
                st.error(tr["error"])
                return
            st.write("✅ Transcrição concluída.")

        # ── Formatação ────────────────────────────────────────────────────
        status.update(label="📝 Gerando documento...")
        st.write("📝 Formatando documento com metadados...")

        fmt = run_tool(
            str(TOOLS_DIR / "formatter.py"),
            "--batch-id", batch_id,
            "--item-index", str(item_index),
            "--persona", persona,
            timeout=120,
        )
        if is_error(fmt):
            status.update(label="❌ Falha na formatação.", state="error")
            st.error(fmt["error"])
            return

        md_file = fmt.get("file", "")
        st.write(f"✅ Documento gerado: `{md_file}`")

        # ── Indexação ─────────────────────────────────────────────────────
        if not md_file:
            status.update(label="❌ Caminho do .md não retornado.", state="error")
            st.error("O formatter não retornou o caminho do arquivo .md.")
            return

        status.update(label="🧩 Indexando na memória...")
        st.write("🧩 Indexando fragmentos na memória (ChromaDB)...")

        ing = run_tool(
            str(TOOLS_DIR / "ingestor.py"),
            "--file", md_file,
            "--collection", persona,
            timeout=120,
        )
        if is_error(ing):
            status.update(label="❌ Falha na indexação.", state="error")
            st.error(ing["error"])
            return

        chunks = ing.get("chunks_inserted", 0)
        st.write(f"✅ {chunks} fragmento(s) indexado(s).")
        status.update(
            label=f"✅ Pipeline concluído! {chunks} fragmento(s) na memória de {persona}.",
            state="complete",
        )
        st.session_state.pipeline_running = False


def get_personas() -> list[dict]:
    """Retorna lista de personas via persona_manager."""
    result = run_tool(str(TOOLS_DIR / "persona_manager.py"), "--list", timeout=30)
    return result.get("personas", [])


# ---------------------------------------------------------------------------
# Abas principais
# ---------------------------------------------------------------------------

tab_ensinar, tab_perguntar, tab_memorias = st.tabs(
    ["📚 Ensinar", "💬 Perguntar", "🧠 Memórias"]
)

# ===========================================================================
# ABA: ENSINAR
# ===========================================================================

with tab_ensinar:
    st.header("Ensinar")
    st.caption(
        "Diga em linguagem natural o que gravar. "
        "Ex: _\"Guarda esse áudio na memória do Romano: https://...\"_"
    )

    # --- Upload local de arquivos (Fase 13) ---
    st.markdown("""
    <div style='margin-bottom: 0.5em;'></div>
    """, unsafe_allow_html=True)
    uploaded_files = st.file_uploader(
        "Ou envie arquivos locais para treinar a persona (áudio, texto, PDF, imagem)",
        type=["mp3", "wav", "m4a", "aac", "ogg", "txt", "pdf", "jpg", "jpeg", "png", "webp", "gif"],
        accept_multiple_files=True,
        key="uploader_files",
    )
    if uploaded_files:
        st.info("Após o upload, selecione a persona e clique em 'Executar' para processar.")

    command = st.text_area(
        "Comando",
        placeholder="Guarda esse áudio na memória do Romano: https://soundcloud.com/...",
        height=90,
        label_visibility="collapsed",
    )

    run_btn = st.button(
        "▶️ Executar",
        type="primary",
        disabled=st.session_state.pipeline_running,
        on_click=lambda: st.session_state.update(pipeline_running=True),
    )

    if run_btn:
        if not command.strip():
            st.session_state.pipeline_running = False
            st.warning("Digite um comando antes de executar.")
        else:
            try:
                with st.status("Iniciando pipeline...", expanded=True) as pipeline_status:

                    # ── Passo 1: Interpretar intenção ──────────────────────────
                    st.write("🔍 Interpretando comando...")
                    intent = run_tool(
                        str(TOOLS_DIR / "intent_parser.py"),
                        "--message", command,
                        timeout=60,
                    )

                    if is_error(intent):
                        pipeline_status.update(label="❌ Não consegui interpretar o comando.", state="error")
                        st.error(intent["error"])
                        st.stop()

                    action  = intent.get("action", "unknown")
                    persona = intent.get("persona", "").strip()
                    url     = intent.get("url", "").strip()

                    if action != "teach":
                        pipeline_status.update(label="⚠️ Ação não reconhecida.", state="error")
                        if action == "ask":
                            st.warning("💬 Parece uma pergunta! Use a aba **Perguntar**.")
                        else:
                            st.warning(
                                f"Ação detectada: `{action}`. "
                                "Use o formato: _\"Guarda <URL> na memória do <persona>\"_"
                            )
                        st.stop()

                    if not url:
                        pipeline_status.update(label="❌ URL não encontrada.", state="error")
                        st.error(
                            "Não encontrei uma URL no comando. "
                            "Exemplo: _\"Guarda https://... na memória do Romano\"_"
                        )
                        st.stop()

                    if not persona:
                        pipeline_status.update(label="❌ Persona não identificada.", state="error")
                        st.error(
                            "Não identifiquei a persona. "
                            "Exemplo: _\"Guarda https://... na memória do Romano\"_"
                        )
                        st.stop()

                    st.write(f"✅ Intenção: **ensinar** | Persona: **{persona}** | URL: `{url}`")

                    # ── Passo 2: Download ──────────────────────────────────────
                    pipeline_status.update(label="⬇️ Baixando áudio...")
                    st.write(f"⬇️ Baixando `{url}`...")

                    dl = run_tool(
                        str(TOOLS_DIR / "downloader.py"),
                        "--url", url,
                        "--persona", persona,
                        timeout=180,
                    )

                    if is_error(dl):
                        pipeline_status.update(label="❌ Falha no download.", state="error")
                        st.error(dl["error"])
                        st.stop()

                    batch_id = dl.get("batch_id", "")
                    processed_items = dl.get("processed_items", [])
                    items_count = len(processed_items)

                    st.write(f"✅ Download concluído — batch `{batch_id}` ({items_count} item(s))")

                    if not processed_items:
                        pipeline_status.update(label="❌ Nenhum item baixado.", state="error")
                        st.error("O download não retornou nenhum arquivo.")
                        st.stop()

                    # ── Passo 3: Transcrição (Whisper) ─────────────────────────
                    pipeline_status.update(label="🎙️ Transcrevendo com Whisper...")
                    st.write("🎙️ Transcrevendo áudio (pode levar alguns minutos)...")

                    transcribed = 0
                    for item in processed_items:
                        mp3_path = item.get("file", "")
                        if not mp3_path:
                            st.warning(f"⚠️ Item `{item.get('title', '?')}` sem arquivo MP3, pulando.")
                            continue

                        whisper_progress = st.empty()
                        tr = run_tool_streaming(
                            whisper_progress,
                            str(TOOLS_DIR / "transcriber.py"),
                            "--input", mp3_path,
                            "--persona", persona,
                            timeout=600,
                        )
                        whisper_progress.empty()

                        if is_error(tr):
                            st.warning(f"⚠️ Transcrição falhou para `{mp3_path}`: {tr['error']}")
                        else:
                            transcribed += 1

                    if transcribed == 0:
                        pipeline_status.update(label="❌ Transcrição falhou.", state="error")
                        st.error("Nenhum arquivo foi transcrito.")
                        st.stop()

                    st.write(f"✅ Transcrição concluída ({transcribed}/{items_count} arquivo(s))")

                    # ── Passo 4: Formatação + Indexação (por item) ────────────
                    pipeline_status.update(label="📝 Gerando documentos e indexando...")
                    st.write("📝 Formatando e indexando cada item do batch...")

                    total_chunks = 0
                    fmt_ok = 0
                    for idx in range(items_count):
                        fmt = run_tool(
                            str(TOOLS_DIR / "formatter.py"),
                            "--batch-id", batch_id,
                            "--item-index", str(idx),
                            "--persona", persona,
                            timeout=120,
                        )

                        if is_error(fmt):
                            st.warning(f"⚠️ Formatação falhou para item {idx}: {fmt['error']}")
                            continue

                        md_file = fmt.get("file", "")
                        st.write(f"✅ [{idx+1}/{items_count}] Documento gerado: `{md_file}`")

                        if not md_file:
                            st.warning(f"⚠️ Formatter não retornou caminho .md para item {idx}, pulando indexação.")
                            continue

                        # ── Indexação deste item ──────────────────────────────
                        ing = run_tool(
                            str(TOOLS_DIR / "ingestor.py"),
                            "--file", md_file,
                            "--collection", persona,
                            timeout=120,
                        )

                        if is_error(ing):
                            st.warning(f"⚠️ Indexação falhou para item {idx}: {ing['error']}")
                            continue

                        chunks = ing.get("chunks_inserted", 0)
                        total_chunks += chunks
                        fmt_ok += 1
                        st.write(f"   🧩 {chunks} fragmento(s) indexado(s)")

                    if fmt_ok == 0:
                        pipeline_status.update(label="❌ Falha em todos os itens.", state="error")
                        st.error("Nenhum item foi formatado/indexado com sucesso.")
                        st.stop()

                    st.write(f"✅ {fmt_ok}/{items_count} item(s) indexado(s) — {total_chunks} fragmento(s) total na memória de **{persona}**")

                    pipeline_status.update(
                        label=f"✅ Concluído! {total_chunks} fragmento(s) na memória de {persona}.",
                        state="complete",
                    )
            finally:
                st.session_state.pipeline_running = False

# ===========================================================================
# ABA: PERGUNTAR
# ===========================================================================

with tab_perguntar:
    st.header("Perguntar")
    st.caption("Faça uma pergunta baseada no que foi ensinado à persona.")

    personas = get_personas()

    if not personas:
        st.info(
            "Nenhuma persona encontrada. "
            "Crie uma com: `python tools/persona_manager.py --create <nome>`"
        )
    else:
        persona_names = [p["name"] for p in personas]

        col_sel, col_spacer = st.columns([1, 3])
        with col_sel:
            ask_persona = st.selectbox("Persona", persona_names, key="ask_persona")

        question = st.text_input(
            "Pergunta",
            placeholder="Ex: O que o Romano fala sobre a formação do médium?",
        )

        ask_btn = st.button("💬 Perguntar", type="primary", key="ask_btn")

        if ask_btn:
            if not question.strip():
                st.warning("Digite uma pergunta.")
            else:
                with st.spinner("Buscando na memória e gerando resposta..."):
                    result = run_tool(
                        str(TOOLS_DIR / "qa.py"),
                        "--persona", ask_persona,
                        "--question", question,
                        "--top-k", "5",
                        timeout=180,
                    )

                if is_error(result):
                    st.error(result["error"])
                else:
                    answer = result.get("answer", "")
                    sources = result.get("sources", [])

                    st.markdown("### Resposta")
                    st.markdown(answer)

                    if sources:
                        with st.expander(f"📖 Fontes ({len(sources)} trecho(s) usado(s))"):
                            for i, src in enumerate(sources, 1):
                                title     = src.get("title", "—")
                                url       = src.get("source_url", "")
                                chunk_idx = src.get("chunk_index", 0)
                                score     = src.get("score", 0.0)
                                text      = src.get("text", "")
                                link = f"[🔗 fonte]({url})" if url else ""
                                st.markdown(
                                    f"**{i}. {title}** — trecho `{chunk_idx}` | "
                                    f"score: `{score:.4f}` {link}"
                                )
                                if text:
                                    st.caption(text)
                    elif result.get("chunks_used", 0) == 0:
                        st.info("ℹ️ Nenhum trecho relevante encontrado na memória.")

# ===========================================================================
# ABA: MEMÓRIAS
# ===========================================================================

with tab_memorias:
    st.header("Memórias")
    st.caption("Veja o que foi ensinado a cada persona.")

    personas = get_personas()

    if not personas:
        st.info("Nenhuma persona encontrada.")
    else:
        # ── Cards de resumo ────────────────────────────────────────────────
        cols = st.columns(min(len(personas), 4))
        for idx, p in enumerate(personas):
            with cols[idx % len(cols)]:
                st.metric(
                    label=f"🧠 {p['name']}",
                    value=f"{p.get('doc_count', 0)} fragmentos",
                )

        st.divider()

        # ── Detalhes de batches ────────────────────────────────────────────
        persona_names = [p["name"] for p in personas]
        mem_persona = st.selectbox("Ver histórico de", persona_names, key="mem_persona")

        try:
            from batch_manager import list_batches, load_batch, AppConfig as BMConfig  # noqa: E402
            bm_cfg = BMConfig()
            batch_ids = list_batches(mem_persona, bm_cfg)
        except Exception as exc:
            st.error(f"Erro ao carregar batches: {exc}")
            batch_ids = []

        if not batch_ids:
            st.info(f"Nenhum batch encontrado para **{mem_persona}**.")
        else:
            st.write(f"**{len(batch_ids)} batch(es) encontrado(s)**")

            for bid in batch_ids:
                try:
                    batch   = load_batch(bid, mem_persona, bm_cfg)
                    src_url = batch.get("source_url", "")
                    created = batch.get("created", "")
                    items   = batch.get("items", [])
                    total   = batch.get("total_items", len(items))

                    expander_label = f"📦 `{bid}` — {total} item(s) — {created}"
                    with st.expander(expander_label):
                        if src_url:
                            st.markdown(f"🔗 [Origem]({src_url})")

                        for item in items:
                            title  = item.get("title", bid)
                            status = item.get("status", "?")
                            tasks  = item.get("tasks", {})

                            icon = "✅" if status == "done" else ("❌" if status == "error" else "⏳")
                            st.markdown(f"{icon} **{title}**")

                            # Estado de cada task
                            if tasks:
                                task_cols = st.columns(len(tasks))
                                for col_i, (task_name, task_state) in enumerate(tasks.items()):
                                    t_icon = (
                                        "✅" if task_state == "done"
                                        else "❌" if task_state == "error"
                                        else "⏳"
                                    )
                                    task_cols[col_i].caption(f"{t_icon} {task_name}")

                            # Botão retomar pipeline (se há tasks pendentes após download)
                            pending = [
                                t for t, s in tasks.items()
                                if s != "done" and t != "download"
                            ]
                            if pending and tasks.get("download") == "done":
                                item_slug = item.get("slug", str(item.get("index", 0)))
                                resume_key = f"resume_{bid}_{item_slug}"
                                if st.button(
                                    f"▶️ Retomar pipeline ({', '.join(pending)})",
                                    key=resume_key,
                                    type="primary",
                                    disabled=st.session_state.pipeline_running,
                                    on_click=lambda: st.session_state.update(pipeline_running=True),
                                ):
                                    try:
                                        resume_pipeline(bid, item, mem_persona)
                                    finally:
                                        st.session_state.pipeline_running = False
                                    st.rerun()

                            # Botão para ver transcrição
                            tool_outputs = item.get("tool_outputs", {})
                            md_file = tool_outputs.get("format", {}).get("markdown_file", "")
                            if md_file and Path(md_file).exists():
                                btn_key = f"view_{bid}_{item.get('slug', str(items.index(item)))}"
                                if st.button("📄 Ver documento", key=btn_key):
                                    content = Path(md_file).read_text(encoding="utf-8")
                                    st.text_area(
                                        "Conteúdo",
                                        value=content,
                                        height=350,
                                        key=f"content_{btn_key}",
                                    )

                except Exception as exc:
                    st.warning(f"Erro ao carregar batch `{bid}`: {exc}")

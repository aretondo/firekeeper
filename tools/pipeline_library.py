#!/usr/bin/env python3
"""Central pipeline collection for Firekeeper.

This module defines the canonical pipelines that the planner can reuse and adapt.
The goal is to keep default ingestion flows explicit, stable, and aligned with the
real tools available in the repository.
"""

from __future__ import annotations

from pathlib import Path

PIPELINE_COLLECTION: dict[str, dict[str, object]] = {
    "local_media_ingest": {
        "label": "Local media ingest",
        "description": "Local audio/video file -> upload, transcribe, format, interpret, sync persona memory, index.",
        "source_types": ["audio_file", "video_file"],
        "tools": ["uploader", "transcriber", "formatter", "interpreter", "persona_memory_sync", "ingestor"],
    },
    "media_url_ingest": {
        "label": "Remote media ingest",
        "description": "Remote media URL -> download, transcribe, format, interpret, sync persona memory, index.",
        "source_types": ["youtube", "soundcloud", "youtube_playlist", "soundcloud_playlist", "media_url"],
        "tools": ["downloader", "transcriber", "formatter", "interpreter", "persona_memory_sync", "ingestor"],
    },
    "local_document_ingest": {
        "label": "Local document ingest",
        "description": "Local document/text -> upload, format, interpret, sync persona memory, index.",
        "source_types": ["pdf", "text_file", "spreadsheet"],
        "tools": ["uploader", "formatter", "interpreter", "persona_memory_sync", "ingestor"],
    },
    "webpage_ingest": {
        "label": "Webpage ingest",
        "description": "Web page URL -> download/crawl, format, interpret, sync persona memory, index.",
        "source_types": ["webpage"],
        "tools": ["downloader", "formatter", "interpreter", "persona_memory_sync", "ingestor"],
    },
    "atelier_memory_overview": {
        "label": "Atelier memory overview",
        "description": "Build category overview of everything persona knows, then reason final answer with examples.",
        "source_types": ["atelie_memory_overview_goal"],
        "tools": ["memory_profile", "reasoner"],
    },
    "atelier_content_generation": {
        "label": "Atelier content generation",
        "description": "Create content from persona memory/context without ingestion.",
        "source_types": ["atelie_goal"],
        "tools": ["reasoner"],
    },
    "atelier_talk_from_memory": {
        "label": "Atelier talk from memory",
        "description": "Generate a short talk/class with topics using persona memory profile then reasoner synthesis.",
        "source_types": ["atelie_talk_goal"],
        "tools": ["memory_profile", "reasoner"],
    },
    "atelier_lesson_plan_from_memory": {
        "label": "Atelier lesson plan from memory",
        "description": "Generate a day-by-day lesson plan using persona memory profile then reasoner synthesis.",
        "source_types": ["atelie_lesson_plan_goal"],
        "tools": ["memory_profile", "reasoner"],
    },
    "atelier_content_refinement": {
        "label": "Atelier content refinement",
        "description": "Refine, expand, or rewrite drafted content using persona reasoning.",
        "source_types": ["atelie_refine_goal"],
        "tools": ["reasoner"],
    },
}

SOURCE_TYPE_TO_PIPELINE = {
    "audio_file": "local_media_ingest",
    "video_file": "local_media_ingest",
    "youtube": "media_url_ingest",
    "soundcloud": "media_url_ingest",
    "youtube_playlist": "media_url_ingest",
    "soundcloud_playlist": "media_url_ingest",
    "pdf": "local_document_ingest",
    "text_file": "local_document_ingest",
    "spreadsheet": "local_document_ingest",
    "webpage": "webpage_ingest",
}


def get_pipeline_hint(source_type: str) -> list[str]:
    pipeline_name = SOURCE_TYPE_TO_PIPELINE.get((source_type or "").strip())
    if not pipeline_name:
        return []
    return list(PIPELINE_COLLECTION[pipeline_name]["tools"])


def infer_pipeline_name_from_source(source: str) -> str | None:
    src = (source or "").strip().lower()
    if not src:
        return None
    if src.startswith("http"):
        if any(k in src for k in ["youtube.com", "youtu.be", "soundcloud.com", "vimeo.com", "spotify.com", "anchor.fm"]):
            return "media_url_ingest"
        return "webpage_ingest"
    if any(src.endswith(ext) for ext in [".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".mp4", ".webm", ".mkv"]):
        return "local_media_ingest"
    if any(src.endswith(ext) for ext in [".pdf", ".txt", ".md", ".rst", ".doc", ".docx", ".csv", ".xls", ".xlsx"]):
        return "local_document_ingest"
    return None


def pipeline_collection_as_prompt_block() -> str:
    lines: list[str] = []
    for name, data in PIPELINE_COLLECTION.items():
        tools = ", ".join(data["tools"])
        source_types = ", ".join(data["source_types"])
        lines.append(f"- {name}")
        lines.append(f"  Source types: {source_types}")
        lines.append(f"  Tools: {tools}")
        lines.append(f"  Description: {data['description']}")
        lines.append("")
    return "\n".join(lines).strip()


def build_ingest_steps_for_pipeline(
    pipeline_name: str,
    source: str,
    persona: str,
    start_step: int = 0,
) -> list[dict[str, object]]:
    tools = list(PIPELINE_COLLECTION[pipeline_name]["tools"])
    src = (source or "").strip()
    fname = Path(src).name if src else "fonte"
    steps: list[dict[str, object]] = []

    def _step(tool: str, title: str, description: str, cli_args: dict[str, str], produces: str, depends_on: list[int]) -> dict[str, object]:
        return {
            "step": 0,
            "title": title,
            "tool": tool,
            "description": description,
            "cli_args": cli_args,
            "produces": produces,
            "depends_on": depends_on,
            "status": "pending",
        }

    last_idx: int | None = None
    current = start_step
    for tool in tools:
        depends = [last_idx] if last_idx is not None else []
        if tool == "downloader":
            steps.append(_step(tool, f"Baixar fonte remota: {fname}", "Baixa mídia ou conteúdo remoto e cria batch.", {"url": src, "persona": persona}, "downloaded_file", depends))
        elif tool == "uploader":
            steps.append(_step(tool, f"Registrar arquivo local: {fname}", "Registra arquivo local para processamento.", {"file": src, "persona": persona, "type": "auto"}, "batch_id", depends))
        elif tool == "transcriber":
            steps.append(_step(tool, f"Transcrever conteúdo: {fname}", "Transcreve áudio ou vídeo para texto bruto.", {"input": "{downloaded_file}", "persona": persona}, "raw_file", depends))
        elif tool == "formatter":
            steps.append(_step(tool, f"Formatar conteúdo: {fname}", "Converte conteúdo bruto em markdown estruturado.", {"batch_id": "{batch_id}", "item_index": "0", "persona": persona}, "md_file", depends))
        elif tool == "interpreter":
            steps.append(_step(tool, f"Interpretar markdown: {fname}", "Enriquece metadados e interpretação do markdown.", {"file": "{md_file}", "batch_id": "{batch_id}", "item_index": "0", "persona": persona}, "md_file", depends))
        elif tool == "persona_memory_sync":
            steps.append(_step(tool, f"Sincronizar memória da persona: {fname}", "Registra aprendizado no personas/<persona>.md e reindexa arquivo da persona.", {"persona": persona, "file": "{md_file}", "batch_id": "{batch_id}", "item_index": "0"}, "persona_memory", depends))
        elif tool == "ingestor":
            steps.append(_step(tool, f"Indexar na memória: {fname}", "Indexa o conteúdo final na coleção da persona.", {"file": "{md_file}", "collection": persona, "batch_id": "{batch_id}"}, "indexed_chunks", depends))
        last_idx = current
        current += 1

    for i, step in enumerate(steps, start=start_step):
        step["step"] = i
        if step.get("depends_on"):
            step["depends_on"] = [i - 1]
    return steps

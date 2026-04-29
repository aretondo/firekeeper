#!/usr/bin/env python3
"""Transcribe local audio files for Firekeeper.

CLI:
- --input <path.mp3>
- --persona <name>
- --model <name> (optional; defaults to .env)

Output contract:
- Success: JSON in stdout
- Error: {"error": "...", "step": "transcriber"}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).parent))
from batch_manager import AppConfig as BatchConfig
from batch_manager import find_batch_item_for_audio, update_item_task_status


STEP_NAME = "transcriber"

TOOL_META = {
    "name": "transcriber",
    "description": (
        "Transcreve arquivos de áudio locais (mp3, wav, m4a, ogg, flac) para texto usando Whisper. "
        "Use este tool para converter qualquer áudio local em texto. Não precisa de URL — "
        "recebe o caminho do arquivo diretamente. É A ferramenta certa para processar mp3 locais."
    ),
    "applicable_when": [
        "source_type=audio_file",
        "source_type=audio",
        "source_type=mp3",
        "local_files=True",
        "tasks.download=done",
        "tasks.upload=done",
    ],
    "inputs": {"input": "caminho do arquivo de áudio (.mp3/.wav/.m4a etc)", "persona": "nome da persona"},
    "outputs": {"raw_file": "caminho do arquivo de transcrição .txt"},
    "cli_template": "transcriber.py --input {downloaded_file} --persona {persona}",
    "produces_task": "transcribe",
    "sandbox": False,
}


@dataclass
class AppConfig:
    whisper_model: str
    personas_dir: Path
    vad_enabled: bool
    whisper_device: str


def emit(payload: dict[str, Any], exit_code: int = 0) -> NoReturn:
    print(json.dumps(payload, ensure_ascii=True))
    raise SystemExit(exit_code)


def emit_error(message: str, exit_code: int = 1) -> NoReturn:
    emit({"error": message, "step": STEP_NAME}, exit_code=exit_code)


def log_stderr(message: str) -> None:
    print(message, file=sys.stderr)


def load_config(root: Path) -> AppConfig:
    load_dotenv(root / ".env")
    vad_env = os.getenv("WHISPER_VAD_FILTER", "true").strip().lower()
    return AppConfig(
        whisper_model=os.getenv("WHISPER_MODEL", "medium"),
        personas_dir=root / os.getenv("PERSONAS_DIR", "personas"),
        vad_enabled=vad_env in {"1", "true", "yes", "on"},
        whisper_device=os.getenv("WHISPER_DEVICE", "auto").strip().lower() or "auto",
    )


def validate_persona(cfg: AppConfig, persona: str) -> str:
    normalized = persona.strip().lower()
    if not normalized:
        emit_error("Persona nao pode ser vazia")

    persona_file = cfg.personas_dir / f"{normalized}.md"
    if not persona_file.exists():
        emit_error(f"Persona '{normalized}' nao existe")

    return normalized


def resolve_input(root: Path, input_value: str) -> Path:
    input_path = Path(input_value)
    if not input_path.is_absolute():
        input_path = root / input_path
    input_path = input_path.resolve()

    if not input_path.exists():
        emit_error(f"Arquivo de audio nao encontrado: {input_value}")
    if input_path.suffix.lower() not in {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".mp4", ".webm"}:
        emit_error("Formato de audio invalido. Use mp3, wav, m4a, aac, ogg, mp4 ou webm")

    return input_path


def resolve_whisper_device(device_name: str) -> str:
    requested = (device_name or "auto").strip().lower()
    if requested not in {"auto", "cuda", "cpu"}:
        emit_error("Device invalido. Use auto, cuda ou cpu")

    try:
        import torch
    except Exception as exc:  # pragma: no cover
        emit_error(f"Dependencia ausente para PyTorch: {exc}")

    cuda_available = bool(torch.cuda.is_available())
    if requested == "cuda":
        if not cuda_available:
            emit_error("CUDA foi solicitado, mas nao esta disponivel nesta virtualenv")
        return "cuda"

    if requested == "auto":
        return "cuda" if cuda_available else "cpu"

    return "cpu"


def load_whisper_model(model_name: str, device: str) -> Any:
    try:
        import whisper
    except Exception as exc:  # pragma: no cover
        emit_error(f"Dependencia ausente para Whisper: {exc}")

    try:
        log_stderr(f"[{STEP_NAME}] carregando modelo whisper '{model_name}' em {device}")
        return whisper.load_model(model_name, device=device)
    except Exception as exc:
        emit_error(f"Falha ao carregar modelo Whisper '{model_name}': {exc}")


def model_suffix(model_name: str) -> str:
    return "".join(ch for ch in model_name.lower() if ch.isalnum() or ch in {"_", "-"}) or "model"


def format_ts(seconds: float) -> str:
    safe = max(0.0, float(seconds))
    hours = int(safe // 3600)
    minutes = int((safe % 3600) // 60)
    secs = safe % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:06.3f}"
    return f"{minutes:02d}:{secs:06.3f}"


def prepare_audio_for_transcription(input_path: Path, use_vad: bool) -> tuple[Path, Path | None]:
    """Return audio path for whisper and optional temp file to delete."""
    if not use_vad:
        return input_path, None

    temp_path = input_path.with_name(f"{input_path.stem}.vad_tmp.wav")
    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(input_path),
        "-af",
        "silenceremove=start_periods=1:start_silence=0.5:start_threshold=-40dB:"
        "stop_periods=-1:stop_silence=0.5:stop_threshold=-40dB",
        str(temp_path),
    ]

    try:
        log_stderr(f"[{STEP_NAME}] aplicando VAD (silenceremove) com ffmpeg")
        subprocess.run(ffmpeg_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return temp_path, temp_path
    except Exception as exc:
        emit_error(f"Falha ao aplicar VAD com ffmpeg: {exc}")


def transcribe_audio(input_path: Path, model_name: str, use_vad: bool, device: str) -> dict[str, Any]:
    model = load_whisper_model(model_name, device)
    use_fp16 = device == "cuda"

    options = {
        "fp16": use_fp16,
        "verbose": None,  # None = tqdm progress bar no stderr
    }

    prepared_path, temp_to_delete = prepare_audio_for_transcription(input_path, use_vad)

    try:
        log_stderr(f"[{STEP_NAME}] device selecionado: {device} (fp16={str(use_fp16).lower()})")
        log_stderr(f"[{STEP_NAME}] transcrevendo arquivo: {prepared_path.name}")
        result: dict[str, Any] = model.transcribe(str(prepared_path), **options)
    except RuntimeError as exc:
        emit_error(f"Falha de execucao do Whisper (GPU/VRAM/CPU): {exc}")
    except Exception as exc:
        emit_error(f"Falha ao transcrever audio: {exc}")
    finally:
        if temp_to_delete and temp_to_delete.exists():
            try:
                temp_to_delete.unlink()
            except Exception:
                pass

    text = (result.get("text") or "").strip()
    language = result.get("language") or "unknown"
    raw_segments = result.get("segments") or []
    segments = [seg for seg in raw_segments if isinstance(seg, dict)]
    duration = 0.0
    if segments:
        last_segment = segments[-1]
        try:
            duration = float(last_segment.get("end") or 0.0)
        except Exception:
            duration = 0.0

    return {
        "text": text,
        "language": language,
        "duration": duration,
        "segments": segments,
    }


def build_output_paths(input_path: Path, model_name: str) -> tuple[Path, Path]:
    suffix = model_suffix(model_name)
    raw_path = input_path.with_name(f"{input_path.stem}_{suffix}_raw.txt")
    timestamp_path = input_path.with_name(f"{input_path.stem}_{suffix}_timestamp.txt")
    return raw_path, timestamp_path


def save_raw_transcript(output_path: Path, transcript_text: str) -> None:
    try:
        output_path.write_text(transcript_text + ("\n" if transcript_text else ""), encoding="utf-8")
    except Exception as exc:
        emit_error(f"Falha ao salvar transcricao: {exc}")


def save_timestamp_transcript(output_path: Path, segments: list[dict[str, Any]]) -> None:
    lines: list[str] = []
    for seg in segments:
        start = format_ts(float(seg.get("start") or 0.0))
        end = format_ts(float(seg.get("end") or 0.0))
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        lines.append(f"[{start} - {end}] {text}")

    content = "\n".join(lines)
    if content:
        content += "\n"

    try:
        output_path.write_text(content, encoding="utf-8")
    except Exception as exc:
        emit_error(f"Falha ao salvar transcricao com timestamps: {exc}")


def rebuild_raw_from_timestamp_file(timestamp_path: Path) -> str:
    lines: list[str] = []
    try:
        content = timestamp_path.read_text(encoding="utf-8")
    except Exception as exc:
        emit_error(f"Falha ao ler arquivo timestamp para recuperacao parcial: {exc}")

    pattern = re.compile(r"^\[[^\]]+\]\s*(.*)$")
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = pattern.match(line)
        if match:
            text = match.group(1).strip()
            if text:
                lines.append(text)
        else:
            # Keep line as-is if format is unexpected but text is still useful.
            lines.append(line)

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transcreve audio local com Whisper e salva dois TXTs (_raw e _timestamp).",
    )
    parser.add_argument("--input", required=True, help="Caminho do arquivo de audio")
    parser.add_argument("--persona", required=True, help="Nome da persona para contexto/log")
    parser.add_argument("--model", required=False, help="Modelo Whisper (default: valor do .env)")
    parser.add_argument(
        "--device",
        choices=["auto", "cuda", "cpu"],
        help="Device para Whisper: auto, cuda ou cpu (default: valor do .env ou auto)",
    )
    parser.add_argument(
        "--no-vad",
        action="store_true",
        help="Desativa VAD (silenceremove) no pre-processamento com ffmpeg",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Forca reprocessamento mesmo se arquivos de saida ja existirem",
    )
    return parser


def maybe_update_transcribe_task(
    persona: str,
    input_path: Path,
    task_status: str,
    raw_path: Path,
    timestamp_path: Path,
    error: str | None = None,
) -> None:
    """Atualiza status da etapa transcribe no batch quando o áudio pertence a um item conhecido."""
    try:
        match = find_batch_item_for_audio(persona, input_path, BatchConfig())
        if not match:
            return

        output_files = {
            "raw_file": str(raw_path),
            "timestamp_file": str(timestamp_path),
        }
        update_item_task_status(
            batch_id=match["batch_id"],
            persona=persona,
            item_index=match["item_index"],
            task_name="transcribe",
            new_status=task_status,
            output_files=output_files,
            error=error,
            cfg=BatchConfig(),
        )
    except Exception as exc:
        log_stderr(f"[{STEP_NAME}] aviso: nao foi possivel atualizar transcribe no batch: {exc}")


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    cfg = load_config(root)

    args = build_parser().parse_args()
    validate_persona(cfg, args.persona)
    input_path = resolve_input(root, args.input)
    model_name = (args.model or cfg.whisper_model).strip()
    if not model_name:
        emit_error("Modelo Whisper invalido")
    requested_device = (args.device or cfg.whisper_device).strip().lower()

    raw_path, timestamp_path = build_output_paths(input_path, model_name)
    raw_exists = raw_path.exists()
    timestamp_exists = timestamp_path.exists()

    if not args.force:
        if raw_exists and timestamp_exists:
            maybe_update_transcribe_task(
                args.persona,
                input_path,
                "skipped",
                raw_path,
                timestamp_path,
            )
            emit(
                {
                    "status": "skipped",
                    "reason": "outputs_already_exist",
                    "file": str(raw_path.relative_to(root)),
                    "raw_file": str(raw_path.relative_to(root)),
                    "timestamp_file": str(timestamp_path.relative_to(root)),
                    "model": model_name,
                    "vad_applied": False,
                }
            )

        if (not raw_exists) and timestamp_exists:
            rebuilt_raw = rebuild_raw_from_timestamp_file(timestamp_path)
            save_raw_transcript(raw_path, rebuilt_raw)
            maybe_update_transcribe_task(
                args.persona,
                input_path,
                "done",
                raw_path,
                timestamp_path,
            )
            emit(
                {
                    "status": "recovered_partial",
                    "reason": "raw_rebuilt_from_timestamp",
                    "file": str(raw_path.relative_to(root)),
                    "raw_file": str(raw_path.relative_to(root)),
                    "timestamp_file": str(timestamp_path.relative_to(root)),
                    "model": model_name,
                    "vad_applied": False,
                }
            )

    maybe_update_transcribe_task(
        args.persona,
        input_path,
        "processing",
        raw_path,
        timestamp_path,
    )
    use_vad = cfg.vad_enabled and (not args.no_vad)
    selected_device = resolve_whisper_device(requested_device)
    result = transcribe_audio(input_path, model_name, use_vad, selected_device)
    save_raw_transcript(raw_path, result["text"])
    save_timestamp_transcript(timestamp_path, result["segments"])
    maybe_update_transcribe_task(
        args.persona,
        input_path,
        "done",
        raw_path,
        timestamp_path,
    )

    emit(
        {
            "status": "done",
            "file": str(raw_path.relative_to(root)),
            "raw_file": str(raw_path.relative_to(root)),
            "timestamp_file": str(timestamp_path.relative_to(root)),
            "duration": result["duration"],
            "language": result["language"],
            "model": model_name,
            "device": selected_device,
            "vad_applied": use_vad,
        }
    )


if __name__ == "__main__":
    main()

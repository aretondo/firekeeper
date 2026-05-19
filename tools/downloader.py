#!/usr/bin/env python3
"""
downloader.py — Baixador de áudios para Firekeeper.

Responsabilidades:
- Detectar se URL é playlist/canal ou item único
- Criar batch manifest (para playlist) ou batch com 1 item (para URL única)
- Processar items do batch sequencialmente
- Suportar --resume para retomar batches interrompidos
- Gerar slugs normalizados a partir de títulos
- Capturar metadados (título, duração) via yt-dlp

Uso:
  # Primeira execução: detecta e cria batch
  python tools/downloader.py --url "https://..." --persona romano
  
  # Retomar batch parado (para cron)
  python tools/downloader.py --resume <batch_id> --persona romano

Contrato JSON:
  Sucesso:
    {
      "status": "done",
      "batch_id": "20260423_142300",
      "batch_processing": "completed" | "processing",
      "file": "data/raw/romano/20260423_142300/a_fe_e_o_livre_arbitrio.mp3",
      "title": "A Fé e o Livre Arbítrio",
      "duration": 1234.5,
      "item_index": 0,
      "total_items": 2,
      "items_processed": 1
    }
  
  Erro:
    {
      "error": "Persona 'invalidperson' não existe",
      "step": "downloader"
    }
"""

import json
import sys
import subprocess
import unicodedata
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from datetime import datetime
from dotenv import load_dotenv
import os
import yt_dlp

# Importar batch_manager
sys.path.insert(0, str(Path(__file__).parent))
from batch_manager import (
    create_batch,
    load_batch,
    update_item_status,
    get_pending_items,
    list_batches,
    get_batch_status,
    generate_batch_id,
    AppConfig,
)

STEP_NAME = "downloader"

TOOL_META = {
    "name": "downloader",
    "description": (
        "Baixa áudios/vídeos de URLs remotas (YouTube, SoundCloud, etc.) e cria um batch manifest. "
        "Use APENAS quando há uma URL. Para arquivos locais (mp3, pdf, etc.), use uploader."
    ),
    "applicable_when": ["source_type=url", "source_type=youtube", "source_type=soundcloud", "url is not empty"],
    "inputs": {"url": "URL da mídia ou playlist", "persona": "nome da persona"},
    "outputs": {"batch_id": "ID do batch criado", "downloaded_file": "caminho do arquivo de áudio"},
    "cli_template": "downloader.py --url {url} --persona {persona}",
    "produces_task": "download",
    "sandbox": False,
}


class DownloaderConfig(AppConfig):
    """Extensão de AppConfig com settings específicos de downloader"""
    def __init__(self):
        super().__init__()
        load_dotenv(override=True)
        self.raw_data_dir = self.data_dir / "raw"


def emit(data: Dict) -> None:
    """Emite JSON no stdout e sai com sucesso."""
    print(json.dumps(data, ensure_ascii=False, indent=2))
    sys.exit(0)


def emit_error(error: str, step: str = "downloader") -> None:
    """Emite erro JSON no stderr e sai com código 1."""
    err = {"error": error, "step": step}
    print(json.dumps(err, ensure_ascii=False, indent=2), file=sys.stderr)
    sys.exit(1)


def normalize_slug(text: str, max_len: int = 80) -> str:
    """
    Normaliza texto para slug válido.
    
    - Remove acentos
    - Converte para lowercase
    - Substitui espaços por underscore
    - Remove caracteres especiais
    - Limita a max_len caracteres
    """
    # Remover acentos
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    
    # Lowercase
    text = text.lower()
    
    # Espaços → underscore
    text = re.sub(r"\s+", "_", text)
    
    # Remover caracteres especiais (manter apenas alphanumerics e underscore)
    text = re.sub(r"[^a-z0-9_]", "", text)
    
    # Remover underscores duplicados
    text = re.sub(r"_+", "_", text)
    
    # Remover leading/trailing underscores
    text = text.strip("_")
    
    # Limitar comprimento
    text = text[:max_len]
    
    return text


def detect_url_type(url: str) -> str:
    """
    Detecta se a URL é uma playlist/canal ou um item único.
    
    Retorna: "playlist" | "single" | "unknown"
    
    Heurística simples baseada em patterns conhecidos.
    """
    # Links de playlist
    if any(pattern in url.lower() for pattern in [
        "/playlist?",
        "/watch?list=",
        "/channel/",
        "/c/",
        "/user/",
        "@",  # Novo formato YouTube
    ]):
        return "playlist"
    
    # Detectar via yt-dlp para ter certeza
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            info = ydl.extract_info(url, download=False)
            
            # Se tem 'entries', é playlist
            if "entries" in info:
                return "playlist"
            else:
                return "single"
    except Exception:
        # Se não conseguir, asumir single
        return "single"


def extract_playlist_items(url: str, limit: Optional[int] = None) -> List[Dict]:
    """
    Extrai items de uma playlist usando yt-dlp.
    
    Returns:
        Lista de dicts: [{"title": "...", "url": "...", "slug": "..."}, ...]
    
    Raises:
        Exception se URL inválida ou acesso negado
    """
    try:
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": True,  # Não faz download, só metadata
        }
        
        items = []
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            
            # Iterar entries
            entries = info.get("entries", [])
            for idx, entry in enumerate(entries):
                if limit and idx >= limit:
                    break
                
                title = entry.get("title", f"Item_{idx}")
                item_url = entry.get("url") or entry.get("webpage_url", url)
                slug = normalize_slug(title)
                
                items.append({
                    "title": title,
                    "url": item_url,
                    "slug": slug,
                })
        
        return items
    except Exception as e:
        raise Exception(f"Falha ao extrair playlist: {str(e)}")


def extract_single_item(url: str) -> Dict:
    """
    Extrai metadados de um item único.
    
    Returns:
        {"title": "...", "url": url}
    
    Raises:
        Exception se URL inválida
    """
    try:
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            title = info.get("title", "Unknown")
            slug = normalize_slug(title)
            
            return {
                "title": title,
                "url": url,
                "slug": slug,
            }
    except Exception as e:
        raise Exception(f"Falha ao extrair item: {str(e)}")


def download_audio(
    url: str,
    output_path: Path,
    bitrate: str = "192"
) -> Tuple[float, str]:
    """
    Baixa áudio de uma URL usando yt-dlp + FFmpeg.
    
    Args:
        url: URL do vídeo/áudio
        output_path: Path para salvar arquivo .mp3 (sem extensão)
        bitrate: Qualidade do áudio em kbps
    
    Returns:
        (duration_seconds, title_from_file)
    
    Raises:
        Exception se falha no download
    """
    try:
        # Garantir que o diretório existe
        output_path.parent.mkdir(parents=True, exist_ok=True)
        
        ydl_opts = {
            "format": "bestaudio/best",
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": bitrate,
                }
            ],
            "outtmpl": str(output_path),  # Sem extensão, yt-dlp adiciona
            "quiet": True,
            "no_warnings": True,
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            duration = info.get("duration", 0)
            title = info.get("title", "Unknown")
        
        # O arquivo fica como output_path.mp3
        mp3_file = output_path.with_suffix(".mp3")
        
        if not mp3_file.exists():
            raise Exception(f"Arquivo MP3 não foi gerado: {mp3_file}")
        
        return float(duration), title
    except Exception as e:
        raise Exception(f"Falha ao baixar áudio: {str(e)}")


def validate_persona(persona: str, cfg: DownloaderConfig) -> bool:
    """Verifica se a pasta da persona existe."""
    persona_dir = cfg.personas_dir / f"{persona}.md"
    return persona_dir.exists()


def process_batch(batch_id: str, persona: str, cfg: DownloaderConfig, target_index: Optional[int] = None) -> Dict:
    """
    Processa items de um batch. Se target_index for fornecido, foca nele.
    Caso contrário, processa o primeiro pendente.
    """
    try:
        batch = load_batch(batch_id, persona, cfg)
        
        if target_index is not None:
            # Localizar o item específico
            items = [it for it in batch["items"] if it.get("index") == target_index]
            if not items:
                raise Exception(f"Item com index {target_index} não encontrado no batch {batch_id}")
            item = items[0]
            # Se o item já estiver pronto, retornamos sucesso sem baixar de novo
            if item.get("status") == "done":
                batch_status = get_batch_status(batch_id, persona, cfg)
                return {
                    "status": "done",
                    "batch_id": batch_id,
                    "batch_processing": "completed" if batch_status["pending_count"] == 0 else "processing",
                    "file": item.get("downloaded_file"),
                    "item_index": target_index,
                    "total_items": batch_status["total_items"]
                }
        else:
            pending_items = get_pending_items(batch_id, persona, cfg)
            if not pending_items:
                batch_status = get_batch_status(batch_id, persona, cfg)
                return {
                    "status": "done",
                    "batch_id": batch_id,
                    "batch_processing": "completed",
                    "items_processed": 0,
                    "total_items": batch_status["total_items"],
                    "processed_items": []
                }
            item = pending_items[0]

        processed_items = []
        items_processed_count = 0
        error_count = 0
        
        item_index = item["index"]
        title = item["title"]
        url = item["url"]
        slug = item["slug"]
        try:
            # Preparar caminho do arquivo
            batch_dir = cfg.raw_data_dir / persona / batch_id
            output_path = batch_dir / slug
            mp3_file = output_path.with_suffix(".mp3")

            # Retomada resiliente: se o MP3 já existe, não baixa novamente.
            if mp3_file.exists():
                try:
                    mp3_relative = str(mp3_file.relative_to(Path.cwd()))
                except ValueError:
                    mp3_relative = str(mp3_file)

                update_item_status(
                    batch_id,
                    persona,
                    item_index,
                    "done",
                    downloaded_file=mp3_relative,
                    cfg=cfg
                )

                processed_items.append({
                    "index": item_index,
                    "title": title,
                    "file": mp3_relative,
                    "duration": None,
                    "status": "done",
                    "error_message": None,
                })

                items_processed_count += 1
            else:
                # Fazer download
                duration, title_from_file = download_audio(url, output_path)
                
                # Arquivo final é output_path.mp3
                mp3_file = output_path.with_suffix(".mp3")
                
                # Calcular path relativo de forma segura
                try:
                    mp3_relative = str(mp3_file.relative_to(Path.cwd()))
                except ValueError:
                    # Se não conseguir fazer relative_to, usar o caminho completo
                    mp3_relative = str(mp3_file)
                
                # Atualizar status no batch
                update_item_status(
                    batch_id,
                    persona,
                    item_index,
                    "done",
                    downloaded_file=mp3_relative,
                    cfg=cfg
                )
                
                processed_items.append({
                    "index": item_index,
                    "title": title,
                    "file": mp3_relative,
                    "duration": duration,
                    "status": "done",
                    "error_message": None,
                })
                
                items_processed_count += 1
            
        except Exception as e:
            error_msg = str(e)
            error_count += 1
            
            # Atualizar status como erro
            try:
                update_item_status(
                    batch_id,
                    persona,
                    item_index,
                    "error",
                    error=error_msg,
                    cfg=cfg
                )
            except Exception:
                pass
            
            processed_items.append({
                "index": item_index,
                "title": title,
                "file": None,
                "duration": None,
                "status": "error",
                "error_message": error_msg,
            })
        
        # Verificar status final do batch
        batch_status = get_batch_status(batch_id, persona, cfg)
        batch_processing_status = "completed" if batch_status["pending_count"] == 0 else "processing"
        
        overall_status = "partial" if error_count > 0 else "done"
        return {
            "status": overall_status,
            "batch_id": batch_id,
            "batch_processing": batch_processing_status,
            "items_processed": items_processed_count,
            "error_count": error_count,
            "total_items": batch_status["total_items"],
            "processed_items": processed_items,
        }
    
    except Exception as e:
        raise Exception(f"Falha ao processar batch: {str(e)}")


def main():
    """CLI principal para downloader.py"""
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Baixador de áudios com suporte a batches e retomada.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  # Primeira execução: detecta playlist/item e cria batch
  python tools/downloader.py --url "https://..." --persona romano
  
  # Retomar batch parado
  python tools/downloader.py --resume 20260423_142300 --persona romano
  
  # Listar batches disponíveis da persona
  python tools/downloader.py --list-batches --persona romano
  
  # Consultar status de um batch
  python tools/downloader.py --status 20260423_142300 --persona romano
        """,
    )
    
    parser.add_argument(
        "--url",
        type=str,
        help="URL de vídeo, áudio ou playlist (primeira execução)",
    )
    parser.add_argument(
        "--resume",
        type=str,
        help="batch_id para retomar (ex: 20260423_142300)",
    )
    parser.add_argument(
        "--persona",
        type=str,
        required=True,
        help="Nome da persona de destino",
    )
    parser.add_argument(
        "--batch-id",
        type=str,
        help="Alias para --resume (ID do batch)",
    )
    parser.add_argument(
        "--item-index",
        type=int,
        default=None,
        help="Índice específico do item para processar (opcional)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limitar número de items extraídos de playlist (para testes)",
    )
    parser.add_argument(
        "--list-batches",
        action="store_true",
        help="Listar todos os batches da persona",
    )
    parser.add_argument(
        "--status",
        type=str,
        help="Consultar status de um batch específico",
    )
    
    args = parser.parse_args()
    cfg = DownloaderConfig()
    
    # Validar persona
    if not validate_persona(args.persona, cfg):
        emit_error(f"Persona '{args.persona}' não existe")
    
    try:
        # Modo 1: --list-batches
        if args.list_batches:
            batches = list_batches(args.persona, cfg)
            emit({
                "status": "ok",
                "persona": args.persona,
                "batch_count": len(batches),
                "batches": batches,
            })
        
        # Modo 2: --status <batch_id>
        elif args.status:
            status = get_batch_status(args.status, args.persona, cfg)
            emit({
                "status": "ok",
                "batch_status": status,
            })
        
        # Modo 3: --url <url> (primeira execução)
        elif args.url:
            url = args.url
            
            # Detectar tipo
            url_type = detect_url_type(url)
            
            if url_type == "playlist":
                # Extrair items
                items = extract_playlist_items(url, limit=args.limit)
            else:
                # Item único
                item = extract_single_item(url)
                items = [item]
            
            # Criar batch
            batch_id = create_batch(
                args.persona,
                url,
                items,
                cfg,
                batch_id=args.batch_id or args.resume
            )
            
            if url_type == "playlist":
                # Para playlist, criamos o batch e retornamos IMEDIATAMENTE.
                # O executor deverá chamar com --resume para baixar cada item.
                emit({
                    "status": "done",
                    "batch_id": batch_id,
                    "batch_processing": "processing",
                    "total_items": len(items),
                    "message": "Batch de playlist criado com sucesso. Inicie o processamento unitário."
                })
            else:
                # Item único: processa agora mesmo.
                result = process_batch(batch_id, args.persona, cfg)
                emit(result)
        
        # Modo 4: --resume ou --batch-id
        elif args.resume or args.batch_id:
            batch_id = args.resume or args.batch_id
            
            # Se item_index foi fornecido, podemos passar para o process_batch futuramente
            # ou simplesmente deixar o process_batch (que agora pega o primeiro pendente)
            # funcionar, já que o executor vai chamar um por um.
            # Por segurança, vamos garantir que o process_batch use o index se disponível.
            if args.item_index is not None:
                # Modificamos a chamada para aceitar o index
                result = process_batch(batch_id, args.persona, cfg, target_index=args.item_index)
            else:
                result = process_batch(batch_id, args.persona, cfg)
            emit(result)
        
        else:
            parser.print_help()
            emit_error("Forneça --url, --resume, --list-batches ou --status")
    
    except Exception as e:
        emit_error(str(e))


if __name__ == "__main__":
    main()

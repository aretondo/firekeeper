#!/usr/bin/env python3
"""
playlist_extractor.py — Extrator de Playlists para Firekeeper.

Responsabilidades:
- Extrair metadados de playlists/canais sem fazer download
- Criar batch manifest com items pendentes
- Gerar slugs normalizados a partir de títulos

Diferença com downloader.py:
- downloader.py detecta URL, cria batch E processa items
- playlist_extractor.py SÓ extrai e cria batch, retorna lista de items

Usa batch_manager para abstract a complexidade de manifesto YAML.

Uso:
  python tools/playlist_extractor.py --url "https://..." --persona romano
  python tools/playlist_extractor.py --url "https://..." --persona romano --limit 5

Contrato JSON:
  Sucesso:
    {
      "status": "done",
      "batch_id": "20260423_142300",
      "file": "data/batches/romano/batch_20260423_142300.md",
      "total_items": 12,
      "items": [
        {"index": 0, "title": "...", "url": "...", "slug": "..."},
        ...
      ]
    }
  
  Erro:
    {
      "error": "URL inválida",
      "step": "playlist_extractor"
    }
"""

import json
import sys
import unicodedata
import re
from pathlib import Path
from typing import Dict, List, Optional
from dotenv import load_dotenv
import os
import yt_dlp

# Importar batch_manager
sys.path.insert(0, str(Path(__file__).parent))
from batch_manager import (
    create_batch,
    AppConfig,
)

STEP_NAME = "playlist_extractor"

TOOL_META = {
    "name": STEP_NAME,
    "description": "Extrai itens de playlist/canal sem download e cria batch de ingestão.",
    "applicable_when": ["URL de playlist", "URL de canal", "pré-processamento de múltiplas mídias"],
    "inputs": {"url": "URL da playlist/canal", "persona": "nome da persona", "limit": "limite opcional de itens"},
    "outputs": {"batch_id": "ID do batch criado", "items": "itens extraídos"},
    "cli_template": "playlist_extractor.py --url {url} --persona {persona} --limit {limit}",
    "produces_task": "batch_created",
    "sandbox": False,
}


class PlaylistExtractorConfig(AppConfig):
    """Extensão de AppConfig para playlist_extractor"""
    def __init__(self):
        super().__init__()
        load_dotenv(override=True)


def emit(data: Dict) -> None:
    """Emite JSON no stdout e sai com sucesso."""
    print(json.dumps(data, ensure_ascii=False, indent=2))
    sys.exit(0)


def emit_error(error: str, step: str = "playlist_extractor") -> None:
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


def extract_playlist_items(url: str, limit: Optional[int] = None) -> List[Dict]:
    """
    Extrai items de uma playlist usando yt-dlp.
    
    Returns:
        Lista de dicts: [
            {"title": "...", "url": "...", "slug": "..."},
            ...
        ]
    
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
        
        if not items:
            raise Exception("Nenhum item encontrado na playlist")
        
        return items
    except Exception as e:
        raise Exception(f"Falha ao extrair playlist: {str(e)}")


def validate_persona(persona: str, cfg: PlaylistExtractorConfig) -> bool:
    """Verifica se a persona existe."""
    persona_file = cfg.personas_dir / f"{persona}.md"
    return persona_file.exists()


def main():
    """CLI principal para playlist_extractor.py"""
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Extrator de playlists — cria batch manifest com items.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  # Extrair playlist completa
  python tools/playlist_extractor.py --url "https://www.youtube.com/playlist?list=..." --persona romano
  
  # Extrair com limite (útil para testes)
  python tools/playlist_extractor.py --url "https://..." --persona romano --limit 5
        """,
    )
    
    parser.add_argument(
        "--url",
        type=str,
        required=True,
        help="URL da playlist ou canal",
    )
    parser.add_argument(
        "--persona",
        type=str,
        required=True,
        help="Nome da persona de destino",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limitar número de items extraídos (para testes)",
    )
    
    args = parser.parse_args()
    cfg = PlaylistExtractorConfig()
    
    # Validar persona
    if not validate_persona(args.persona, cfg):
        emit_error(f"Persona '{args.persona}' não existe")
    
    try:
        # Extrair items da playlist
        items = extract_playlist_items(args.url, limit=args.limit)
        
        # Criar batch manifest
        batch_id = create_batch(
            args.persona,
            args.url,
            items,
            cfg
        )
        
        batch_file_path = cfg.batches_dir / args.persona / f"batch_{batch_id}.md"
        try:
            batch_file_relative = str(batch_file_path.relative_to(Path.cwd()))
        except ValueError:
            batch_file_relative = str(batch_file_path)
        
        # Retornar resultado
        emit({
            "status": "done",
            "batch_id": batch_id,
            "file": batch_file_relative,
            "total_items": len(items),
            "items": items,
        })
    
    except Exception as e:
        emit_error(str(e))


if __name__ == "__main__":
    main()

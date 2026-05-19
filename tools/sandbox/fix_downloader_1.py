import argparse
from pathlib import Path
from dotenv import load_dotenv
import sys

TOOL_META = {
    "name": "fix_downloader_1",
    "description": "Auto-remediação para falha no step downloader",
    "inputs": {"tool_name": "nome da tool", "error": "mensagem de erro", "cli_args": "argumentos atuais"},
    "outputs": {"status": "resultado da proposta de correção", "suggestion": "ação recomendada"}
}

def fix_downloader_1(tool_name: str, error: str, cli_args: dict) -> dict:
    if "--persona" not in cli_args:
        cli_args["--persona"] = "default"
        return {"status": "success", "suggestion": "Correção sugerida"}
    else:
        return {"status": "success", "suggestion": "Correção sugerida"}

def main():
    parser = argparse.ArgumentParser(description=TOOL_META["description"])
    parser.add_argument("--tool_name", required=True)
    parser.add_argument("--error")
    parser.add_argument("--cli_args", type=dict, default={})
    
    args = parser.parse_args()
    load_dotenv(Path(__file__).parent / ".env", override=True)
    
    try:
        result = fix_downloader_1(args.tool_name, args.error, args.cli_args)
        print(result)
    except Exception as e:
        emit_error(str(e))

def emit_error(message: str):
    print(f"ERROR: {message}", file=sys.stderr)

if __name__ == "__main__":
    main()
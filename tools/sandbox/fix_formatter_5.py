import json
from pathlib import Path
from typing import Dict

TOOL_META = {
    "name": "fix_formatter_5",
    "description": "Auto-remediação para falha no step formatter",
    "inputs": {"tool_name": "nome da tool", "error": "mensagem de erro", "cli_args": "argumentos atuais"},
    "outputs": {"status": "resultado da proposta de correção", "suggestion": "ação recomendada"}
}

def fix_formatter_5(tool_name: str, error: str, cli_args: Dict) -> dict:
    try:
        if tool_name == "formatter" and "Item 0 do batch '20260501_172110' não tem raw_file em tool_outputs.transcribe." in error:
            return {
                "status": "error",
                "suggestion": "Sugiro executar o transcriber primeiro para resolver o problema."
            }
        else:
            return {
                "status": "error",
                "suggestion": "Erro inesperado"
            }
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return {
            "status": "error",
            "suggestion": "Erro interno ao processar a solicitação."
        }

if __name__ == "__main__":
    import argparse
    from firekeeper.utils import emit, emit_error

    parser = argparse.ArgumentParser(description="Auto-remediação para falha no step formatter")
    parser.add_argument("--tool_name", type=str, required=True)
    parser.add_argument("--error", type=str, required=True)
    parser.add_argument("--cli_args", type=json.loads, required=True)

    args = parser.parse_args()

    result = fix_formatter_5(args.tool_name, args.error, args.cli_args)
    emit(result)
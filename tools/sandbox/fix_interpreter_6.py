import os
from dotenv import load_dotenv
import sys

TOOL_META = {
    "name": "fix_interpreter_6",
    "description": "Auto-remediação para falha no step interpreter",
    "inputs": {"tool_name": "nome da tool", "error": "mensagem de erro", "cli_args": "argumentos atuais"},
    "outputs": {"status": "resultado da proposta de correção", "suggestion": "ação recomendada"}
}

def fix_interpreter_6(tool_name: str, error: str, cli_args: dict) -> dict:
    try:
        load_dotenv(root_path=os.path.dirname(os.path.abspath(__file__)), override=True)
        
        if "Arquivo não encontrado" in error:
            file_path = error.split(": ")[1].strip()
            if not os.path.exists(file_path):
                return {
                    "status": "recomendação",
                    "suggestion": f"Crie o arquivo '{os.path.basename(file_path)}' no caminho especificado ou verifique o caminho fornecido."
                }
            else:
                return {
                    "status": "sucesso",
                    "suggestion": f"O arquivo já existe. Verifique se o caminho estiver correto."
                }
        elif "SyntaxError: invalid syntax" in error:
            return {
                "status": "falha",
                "suggestion": "O erro é de sintaxe. Verifique a linha indicada no erro."
            }
        else:
            return {
                "status": "falha",
                "suggestion": f"Erro desconhecido: {error}"
            }
    except Exception as e:
        print(f"Erro interno: {e}", file=sys.stderr)
        return {
            "status": "falha",
            "suggestion": f"Erro interno: {e}"
        }

def main():
    import argparse
    from firekeeper.utils import emit, emit_error

    parser = argparse.ArgumentParser(description=TOOL_META["description"])
    parser.add_argument("tool_name", type=str)
    parser.add_argument("error", type=str)
    parser.add_argument("cli_args", type=dict)

    args = parser.parse_args()

    try:
        result = fix_interpreter_6(args.tool_name, args.error, args.cli_args)
        emit(result)
    except Exception as e:
        emit_error(str(e))

if __name__ == "__main__":
    main()
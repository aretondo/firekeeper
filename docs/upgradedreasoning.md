# Plano de Migração Arquitetural: Firekeeper Agentic Core (Open Interpreter)

## 📌 Objetivo
Substituir o motor determinístico (`intent_parser.py`, `executor.py`) por um núcleo autônomo baseado em **Open Interpreter**. O sistema deve orquestrar as ferramentas em `./tools/` e criar novos scripts dinamicamente. O foco é **confiabilidade e transparência**: o utilizador deve ver o raciocínio da IA (Thinking) em tempo real.

---

## 🛠️ Fase 0: Mapeamento de Contexto (Humano-Primeiro)
**Instrução para a IA de Desenvolvimento:** Antes de começar a codificar, deves ler:
1. `app.py`: Compreender como as mensagens são renderizadas no chat do Streamlit.
2. `Readme_Tools.md`: Compreender o padrão de saída JSON das ferramentas atuais.
3. Diretório `./tools/`: Identificar dependências (ex: playwright, whisper).

---

## 🏗️ Fase 1: Setup do Kernel (Otimizado para 8GB VRAM)
Para garantir que o modelo não esgote a memória da RTX 3070ti ou do Xeon, o limite de contexto deve ser fixo.

1. Instalar `open-interpreter`.
2. Configurar `agent_core.py` com o modelo validado:

```python
import interpreter

# Modelo validado: brnpistone/Qwen3-4B-AgentCoder-q6-k
interpreter.llm.model = "ollama/brnpistone/Qwen3-4B-AgentCoder-q6-k"
interpreter.llm.api_base = "http://localhost:11434"
interpreter.auto_run = True 

# Segurança de Memória (Crucial para evitar Erro 500)
interpreter.llm.context_window = 4096 
interpreter.llm.max_tokens = 2048
⚙️ Fase 2: System Prompt e "Dynamic Tool Creator"
O agente deve saber que pode criar ferramentas se necessário para resolver problemas complexos.

Configurar o prompt no agent_core.py:

Python
interpreter.system_message += """
És o cérebro do Firekeeper.
REGRAS:
1. USA TOOLS EXISTENTES: Consulta `./tools/` e usa via CLI (ex: `python tools/uploader.py --file X`).
2. CRIA TOOLS NOVAS: Se uma tarefa for repetitiva ou complexa, escreve um script Python em `./tools/`.
   - Usa `argparse` e retorna JSON no stdout.
   - Testa sempre a nova tool com um 'dry-run' antes de declarar sucesso.
3. PENSAMENTO (THINKING): Antes de cada bloco de código, explica o teu raciocínio detalhadamente.
"""
🔄 Fase 3: Refatoração da UI (Thinking Stream no Streamlit)
Substituir o loop de chat no app.py. Usar o st.expander para mostrar o processo de pensamento ("Thinking") sem poluir o histórico principal.

Python
# No app.py, integrar o streaming do Interpreter:
with st.chat_message("assistant"):
    # Contentor para o raciocínio (Chain-of-Thought)
    think_container = st.expander("Raciocínio do Agente...", expanded=True)
    think_placeholder = think_container.empty()
    
    # Contentor para a resposta final e execução
    response_placeholder = st.empty()
    
    thinking_content = ""
    final_output = ""

    for chunk in interpreter.chat(prompt, stream=True):
        # Captura o texto de pensamento/raciocínio
        if 'message' in chunk:
            thinking_content += chunk['message']
            think_placeholder.markdown(thinking_content)
        
        # Captura o código que está a ser gerado/executado
        if 'code' in chunk:
            final_output += f"\n```python\n{chunk['code']}\n```"
            response_placeholder.markdown(final_output)
        
        # Captura o resultado da execução (stdout)
        if 'output' in chunk:
            final_output += f"\n**Resultado da Execução:**\n{chunk['output']}"
            response_placeholder.markdown(final_output)
🧪 Fase 4: Validação do Fluxo Autônomo
Teste de Divisão de Tarefa: Pede para "Analisar ficheiros em data/ e gerar relatório". A IA deve criar um script para iterar a pasta em vez de tentar ler tudo de uma vez.

Teste de Resiliência: Pede para usar uma ferramenta com caminho errado. O agente deve ler o erro no stderr, "pensar" sobre a falha e corrigir o comando sozinho.

🚫 Restrições Técnicas
Manter visíveis os logs de stderr no terminal para depuração.

Garantir que o num_ctx: 4096 está sempre presente nas chamadas à API do Ollama.
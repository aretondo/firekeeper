"""
app_themes.py — Definições de temas visuais para o Firekeeper.

Para adicionar um novo tema:
1. Adicione uma entrada em THEMES com chave única.
2. Defina "label" (texto exibido no seletor) e "css" (string CSS injetada via st.markdown).
3. Se "css" for vazio string, usa o visual padrão do Streamlit (tema claro).
"""

import streamlit as st

# ---------------------------------------------------------------------------
# Paletas de cores por tema (usadas também para referência)
# ---------------------------------------------------------------------------

_PADRAO = {
    "primary":    "#FF4B4B",
    "bg":         "#FFFFFF",
    "secondary":  "#F0F2F6",
    "text":       "#31333F",
    "border":     "#D3D3D3",
}

_ESCURO = {
    "primary":    "#FF4B4B",
    "bg":         "#0E1117",
    "secondary":  "#1E2130",
    "surface":    "#262730",
    "text":       "#FAFAFA",
    "text_muted": "#A0A0B0",
    "border":     "#333344",
}

# ---------------------------------------------------------------------------
# CSS: Tema Padrão (Streamlit light — sem override necessário)
# ---------------------------------------------------------------------------

_CSS_PADRAO = ""  # Streamlit light theme via config.toml

# ---------------------------------------------------------------------------
# CSS: Tema Escuro
# ---------------------------------------------------------------------------

_CSS_ESCURO = f"""
/* ===== FIREKEEPER — TEMA ESCURO ===== */

/* ---- Base / App ---- */
.stApp {{
    background-color: {_ESCURO['bg']};
}}
[data-testid="stAppViewContainer"] {{
    background-color: {_ESCURO['bg']};
}}
[data-testid="stHeader"] {{
    background-color: {_ESCURO['bg']};
    border-bottom: 1px solid {_ESCURO['border']};
}}

/* ---- Sidebar ---- */
[data-testid="stSidebar"] {{
    background-color: {_ESCURO['secondary']};
    border-right: 1px solid {_ESCURO['border']};
}}
[data-testid="stSidebar"] * {{
    color: {_ESCURO['text']} !important;
}}

/* ---- Texto geral ---- */
.stApp p, .stApp span, .stApp label, .stApp li,
.stApp .stMarkdown, .stApp .stMarkdown p,
h1, h2, h3, h4, h5, h6 {{
    color: {_ESCURO['text']};
}}
.stApp .stCaption, .stApp small {{
    color: {_ESCURO['text_muted']};
}}

/* ---- Tabs ---- */
[data-baseweb="tab-list"] {{
    background-color: {_ESCURO['secondary']};
    border-bottom: 1px solid {_ESCURO['border']};
}}
[data-baseweb="tab"] {{
    color: {_ESCURO['text_muted']} !important;
}}
[aria-selected="true"] [data-baseweb="tab"] {{
    color: {_ESCURO['text']} !important;
    border-bottom-color: {_ESCURO['primary']} !important;
}}
[data-baseweb="tab-panel"] {{
    background-color: {_ESCURO['bg']};
}}

/* ---- Inputs ---- */
.stTextInput input,
.stTextArea textarea,
.stNumberInput input {{
    background-color: {_ESCURO['surface']} !important;
    color: {_ESCURO['text']} !important;
    border-color: {_ESCURO['border']} !important;
}}
.stTextInput input::placeholder,
.stTextArea textarea::placeholder {{
    color: {_ESCURO['text_muted']} !important;
}}

/* ---- Selectbox / Dropdown ---- */
[data-baseweb="select"] > div:first-child {{
    background-color: {_ESCURO['surface']} !important;
    border-color: {_ESCURO['border']} !important;
}}
[data-baseweb="select"] * {{
    color: {_ESCURO['text']} !important;
    background-color: {_ESCURO['surface']};
}}
[data-baseweb="menu"] {{
    background-color: {_ESCURO['surface']} !important;
}}
[data-baseweb="option"] {{
    background-color: {_ESCURO['surface']} !important;
    color: {_ESCURO['text']} !important;
}}
[data-baseweb="option"]:hover {{
    background-color: {_ESCURO['secondary']} !important;
}}

/* ---- Botões ---- */
.stButton > button[kind="primary"] {{
    background-color: {_ESCURO['primary']};
    color: #FFFFFF;
    border: none;
}}
.stButton > button[kind="secondary"] {{
    background-color: {_ESCURO['surface']};
    color: {_ESCURO['text']};
    border: 1px solid {_ESCURO['border']};
}}

/* ---- Expander ---- */
[data-testid="stExpander"] {{
    background-color: {_ESCURO['secondary']};
    border: 1px solid {_ESCURO['border']};
    border-radius: 6px;
}}
[data-testid="stExpander"] summary {{
    color: {_ESCURO['text']} !important;
}}

/* ---- Status / Spinner ---- */
[data-testid="stStatusWidget"] {{
    background-color: {_ESCURO['secondary']};
    border: 1px solid {_ESCURO['border']};
    color: {_ESCURO['text']};
}}
[data-testid="stSpinner"] {{
    color: {_ESCURO['text']};
}}

/* ---- Alert boxes ---- */
[data-testid="stAlert"] {{
    background-color: {_ESCURO['secondary']};
    color: {_ESCURO['text']};
}}

/* ---- Metrics ---- */
[data-testid="metric-container"] {{
    background-color: {_ESCURO['surface']};
    border: 1px solid {_ESCURO['border']};
    border-radius: 8px;
    padding: 12px 16px;
}}
[data-testid="metric-container"] * {{
    color: {_ESCURO['text']} !important;
}}

/* ---- Divider ---- */
hr {{
    border-color: {_ESCURO['border']};
}}

/* ---- Code blocks ---- */
.stCodeBlock, code {{
    background-color: {_ESCURO['surface']} !important;
    color: #E6EDF3 !important;
}}

/* ---- Chat Input (rodapé fixo) ---- */
[data-testid="stBottom"],
[data-testid="stBottomBlockContainer"] {{
    background-color: {_ESCURO['bg']} !important;
}}
[data-testid="stChatInput"] {{
    background-color: {_ESCURO['surface']} !important;
    border: 1px solid {_ESCURO['border']} !important;
    border-radius: 8px !important;
}}
[data-testid="stChatInput"] textarea {{
    background-color: {_ESCURO['surface']} !important;
    color: {_ESCURO['text']} !important;
    border: none !important;
}}
[data-testid="stChatInput"] textarea::placeholder {{
    color: {_ESCURO['text_muted']} !important;
}}
[data-testid="stChatInputSubmitButton"] button {{
    background-color: {_ESCURO['primary']} !important;
}}

/* ---- File Uploader ---- */
[data-testid="stFileUploader"] {{
    background-color: {_ESCURO['secondary']} !important;
    border-radius: 6px !important;
}}
[data-testid="stFileUploaderDropzone"] {{
    background-color: {_ESCURO['surface']} !important;
    border-color: {_ESCURO['border']} !important;
}}
[data-testid="stFileUploaderDropzone"] * {{
    color: {_ESCURO['text']} !important;
}}
[data-testid="stFileUploader"] label,
[data-testid="stFileUploader"] small {{
    color: {_ESCURO['text']} !important;
}}
"""

# ---------------------------------------------------------------------------
# Paleta: Tema Retro (terminal verde — Matrix)
# ---------------------------------------------------------------------------

_RETRO = {
    "primary":    "#00FF41",
    "bg":         "#0D0D0D",
    "secondary":  "#0A1A0A",
    "surface":    "#0F1F0F",
    "text":       "#00FF41",
    "text_muted": "#00AA2E",
    "border":     "#004D10",
    "accent":     "#FFB800",
}

# ---------------------------------------------------------------------------
# CSS: Tema Retro
# ---------------------------------------------------------------------------

_CSS_RETRO = f"""
/* ===== FIREKEEPER — TEMA RETRO ===== */

/* ---- Fonte monospace ---- */
* {{
    font-family: 'Courier New', Courier, monospace !important;
}}

/* ---- Base / scanlines ---- */
.stApp {{
    background-color: {_RETRO['bg']};
    background-image: repeating-linear-gradient(
        0deg,
        transparent,
        transparent 2px,
        rgba(0,255,65,0.018) 2px,
        rgba(0,255,65,0.018) 4px
    );
}}
[data-testid="stAppViewContainer"] {{
    background-color: {_RETRO['bg']};
}}
[data-testid="stHeader"] {{
    background-color: {_RETRO['bg']};
    border-bottom: 1px solid {_RETRO['border']};
}}

/* ---- Sidebar ---- */
[data-testid="stSidebar"] {{
    background-color: {_RETRO['secondary']};
    border-right: 1px solid {_RETRO['border']};
}}
[data-testid="stSidebar"] * {{
    color: {_RETRO['text']} !important;
}}

/* ---- Texto ---- */
.stApp p, .stApp span, .stApp label, .stApp li,
.stApp .stMarkdown, .stApp .stMarkdown p,
h1, h2, h3, h4, h5, h6 {{
    color: {_RETRO['text']};
    text-shadow: 0 0 6px rgba(0,255,65,0.55);
}}
.stApp .stCaption, .stApp small {{
    color: {_RETRO['text_muted']};
}}

/* ---- Inputs ---- */
.stTextInput input,
.stTextArea textarea,
.stNumberInput input {{
    background-color: {_RETRO['surface']} !important;
    color: {_RETRO['text']} !important;
    border-color: {_RETRO['border']} !important;
    border-radius: 0 !important;
    caret-color: {_RETRO['primary']};
}}
.stTextInput input::placeholder,
.stTextArea textarea::placeholder {{
    color: {_RETRO['text_muted']} !important;
}}

/* ---- Selectbox ---- */
[data-baseweb="select"] > div:first-child {{
    background-color: {_RETRO['surface']} !important;
    border-color: {_RETRO['border']} !important;
    border-radius: 0 !important;
}}
[data-baseweb="select"] * {{
    color: {_RETRO['text']} !important;
    background-color: {_RETRO['surface']};
}}
[data-baseweb="menu"] {{
    background-color: {_RETRO['surface']} !important;
}}
[data-baseweb="option"] {{
    background-color: {_RETRO['surface']} !important;
    color: {_RETRO['text']} !important;
}}
[data-baseweb="option"]:hover {{
    background-color: {_RETRO['secondary']} !important;
}}

/* ---- Botões ---- */
.stButton > button {{
    background-color: {_RETRO['surface']} !important;
    color: {_RETRO['text']} !important;
    border: 1px solid {_RETRO['primary']} !important;
    border-radius: 0 !important;
    text-transform: uppercase;
    letter-spacing: 1px;
}}
.stButton > button:hover {{
    background-color: {_RETRO['primary']} !important;
    color: {_RETRO['bg']} !important;
}}
.stButton > button[kind="primary"] {{
    background-color: {_RETRO['primary']} !important;
    color: {_RETRO['bg']} !important;
}}

/* ---- Expander ---- */
[data-testid="stExpander"] {{
    background-color: {_RETRO['secondary']};
    border: 1px solid {_RETRO['border']};
    border-radius: 0;
}}
[data-testid="stExpander"] summary {{
    color: {_RETRO['text']} !important;
}}

/* ---- Status / Spinner ---- */
[data-testid="stStatusWidget"] {{
    background-color: {_RETRO['secondary']};
    border: 1px solid {_RETRO['border']};
    color: {_RETRO['text']};
    border-radius: 0;
}}
[data-testid="stSpinner"] {{
    color: {_RETRO['text']};
}}

/* ---- Alert boxes ---- */
[data-testid="stAlert"] {{
    background-color: {_RETRO['secondary']};
    color: {_RETRO['text']};
    border-radius: 0;
    border-left: 4px solid {_RETRO['accent']};
}}

/* ---- Metrics ---- */
[data-testid="metric-container"] {{
    background-color: {_RETRO['surface']};
    border: 1px solid {_RETRO['border']};
    border-radius: 0;
    padding: 12px 16px;
}}
[data-testid="metric-container"] * {{
    color: {_RETRO['text']} !important;
}}

/* ---- Divider ---- */
hr {{
    border-color: {_RETRO['border']};
}}

/* ---- Code blocks ---- */
.stCodeBlock, code {{
    background-color: {_RETRO['secondary']} !important;
    color: {_RETRO['accent']} !important;
    border-radius: 0 !important;
}}

/* ---- Chat messages ---- */
[data-testid="stChatMessage"] {{
    background-color: {_RETRO['surface']};
    border: 1px solid {_RETRO['border']};
    border-radius: 0;
}}

/* ---- Chat Input (rodapé fixo) ---- */
[data-testid="stBottom"],
[data-testid="stBottomBlockContainer"] {{
    background-color: {_RETRO['bg']} !important;
}}
[data-testid="stChatInput"] {{
    background-color: {_RETRO['surface']} !important;
    border: 1px solid {_RETRO['border']} !important;
    border-radius: 0 !important;
}}
[data-testid="stChatInput"] textarea {{
    background-color: {_RETRO['surface']} !important;
    color: {_RETRO['text']} !important;
    border: none !important;
    caret-color: {_RETRO['primary']};
}}
[data-testid="stChatInput"] textarea::placeholder {{
    color: {_RETRO['text_muted']} !important;
}}

/* ---- File Uploader ---- */
[data-testid="stFileUploader"] {{
    background-color: {_RETRO['secondary']} !important;
    border-radius: 0 !important;
}}
[data-testid="stFileUploaderDropzone"] {{
    background-color: {_RETRO['surface']} !important;
    border-color: {_RETRO['border']} !important;
    border-radius: 0 !important;
}}
[data-testid="stFileUploaderDropzone"] * {{
    color: {_RETRO['text']} !important;
}}
[data-testid="stFileUploader"] label,
[data-testid="stFileUploader"] small {{
    color: {_RETRO['text']} !important;
}}
"""

# ---------------------------------------------------------------------------
# Registro de temas
# ---------------------------------------------------------------------------

THEMES: dict[str, dict] = {
    "Padrão": {
        "label": "☀️ Padrão",
        "css": _CSS_PADRAO,
    },
    "Escuro": {
        "label": "🌙 Escuro",
        "css": _CSS_ESCURO,
    },
    "Retro": {
        "label": "📟 Retro",
        "css": _CSS_RETRO,
    },
    # Para adicionar novo tema:
    # "Meu Tema": {
    #     "label": "🎨 Meu Tema",
    #     "css": "...",
    # },
}

DEFAULT_THEME = "Padrão"


def apply_theme(theme_name: str) -> None:
    """Injeta o CSS do tema selecionado na página, incluindo overrides densos (Antigravity-like)."""
    
    # CSS global para deixar a interface mais densa e responsiva
    _TIGHT_CSS = """
    /* Redução drástica de margins e paddings estilo Antigravity */
    .block-container {
        padding-top: 1.5rem !important;
        padding-bottom: 1.5rem !important;
        padding-left: 1rem !important;
        padding-right: 1rem !important;
    }
    
    [data-testid="stChatMessage"] {
        padding: 0.5rem 1rem !important;
        border-radius: 8px !important;
        margin-bottom: 0.5rem !important;
    }
    
    [data-testid="stExpander"] {
        margin-bottom: 0.5rem !important;
    }
    
    [data-testid="stExpanderDetails"] {
        padding-top: 0.5rem !important;
        padding-bottom: 0.5rem !important;
    }
    
    [data-testid="stStatusWidget"] {
        margin-bottom: 0.5rem !important;
        padding: 0.5rem !important;
    }
    
    /* Evitar espaçamento exagerado nos markdowns e headers */
    .stMarkdown p {
        margin-bottom: 0.5rem !important;
    }
    """

    css = THEMES.get(theme_name, THEMES[DEFAULT_THEME])["css"]
    final_css = css + _TIGHT_CSS
    st.markdown(f"<style>{final_css}</style>", unsafe_allow_html=True)

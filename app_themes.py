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
    # Para adicionar novo tema:
    # "Meu Tema": {
    #     "label": "🎨 Meu Tema",
    #     "css": "...",
    # },
}

DEFAULT_THEME = "Padrão"


def apply_theme(theme_name: str) -> None:
    """Injeta o CSS do tema selecionado na página."""
    css = THEMES.get(theme_name, THEMES[DEFAULT_THEME])["css"]
    if css:
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)

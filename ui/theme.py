"""Palette, feuille de style et modèle des graphiques : le seul endroit où une couleur est écrite.

(.streamlit/config.toml répète les quelques couleurs dont Streamlit a besoin au démarrage.)
"""
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

FOND, SURFACE, BORDURE, GRILLE = "#FFFFFF", "#F6F8FA", "#DFE5EC", "#EDF0F4"
TEXTE, TEXTE_2 = "#16202E", "#4A5768"
BLEU, BLEU_NUIT, CIEL, CIEL_PALE = "#2468C8", "#1B3A63", "#8FC1EE", "#EAF3FC"
GRIS, GRIS_CLAIR = "#8793A3", "#C3CBD6"
VERT, VERT_TEXTE, VERT_PALE = "#3E9B6B", "#1E6E47", "#E9F5EF"
AMBRE, AMBRE_TEXTE, AMBRE_PALE = "#E0A63A", "#845400", "#FDF5E6"
CORAIL, CORAIL_TEXTE, CORAIL_PALE = "#E2695C", "#AB352B", "#FDEFED"
OMBRE, OMBRE_FORTE = "rgba(22,32,46,.04)", "rgba(22,32,46,.14)"
POLICE = "Inter, 'Segoe UI', system-ui, sans-serif"

# Types de nœuds du graphe : (libellé, couleur, forme). La forme double la couleur.
NOEUDS = {
    "Flight": ("vol", BLEU, "star"), "Airport": ("aéroport", BLEU_NUIT, "square"),
    "Aircraft": ("appareil", GRIS, "hexagon"), "Route": ("route de référence", CIEL, "diamond"),
    "Leg": ("tronçon", "#CFE3F7", "dot"), "AirspaceZone": ("zone d'espace aérien", GRIS_CLAIR, "square"),
    "WeatherZone": ("zone météo", AMBRE, "triangle"), "Regulation": ("règlement", CORAIL, "diamond")}


def alpha(couleur, a):
    """Couleur hexadécimale rendue transparente."""
    r, v, b = (int(couleur[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{v},{b},{a})"


def _variables_css():
    noms = ["FOND", "SURFACE", "BORDURE", "TEXTE", "TEXTE_2", "BLEU", "BLEU_NUIT", "CIEL", "CIEL_PALE", "GRIS",
            "VERT", "VERT_TEXTE", "VERT_PALE", "AMBRE", "AMBRE_TEXTE", "AMBRE_PALE",
            "CORAIL", "CORAIL_TEXTE", "CORAIL_PALE", "OMBRE", "OMBRE_FORTE", "POLICE"]
    return ":root{" + "".join(f"--{n.lower().replace('_', '-')}:{globals()[n]};" for n in noms) + "}"


def appliquer():
    """Charge la feuille de style, une fois par affichage de page."""
    css = (Path(__file__).parent / "styles.css").read_text(encoding="utf-8")
    st.markdown(f"<style>{_variables_css()}\n{css}</style>", unsafe_allow_html=True)


def habiller(fig, **mise_en_page):
    """Applique à un graphique Plotly le style commun : fond blanc, grille discrète, police unique."""
    axe = dict(gridcolor=GRILLE, linecolor=BORDURE, zerolinecolor=GRIS_CLAIR, automargin=True,
               tickfont=dict(color=TEXTE_2, size=12), title=dict(font=dict(color=TEXTE_2, size=12)))
    fig.update_layout(template=go.layout.Template(), paper_bgcolor=FOND, plot_bgcolor=FOND, separators=", ",
                      font=dict(family=POLICE, size=12, color=TEXTE), margin=dict(l=10, r=10, t=30, b=10),
                      hoverlabel=dict(bgcolor=FOND, bordercolor=BORDURE,
                                      font=dict(family=POLICE, color=TEXTE, size=12)),
                      legend=dict(font=dict(size=12, color=TEXTE)))
    fig.update_xaxes(**axe)
    fig.update_yaxes(**axe)
    return fig.update_layout(**mise_en_page)

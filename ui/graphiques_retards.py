"""Courbes de retard selon la capacité (onglet « Plusieurs vols »). Style commun de ui/theme.py."""
import plotly.graph_objects as go

from ui import theme as th

METHODES = (("optimal", "Décision commune", th.BLEU), ("regle", "Premier arrivé, premier servi", th.GRIS))


def retards_selon_capacite(points, cle, titre):
    """Une grandeur par graphique (retard au départ ou à l'arrivée), une courbe par méthode."""
    fig = go.Figure()
    for methode, nom, couleur in METHODES:
        pts = [(round(p["capacite"] * 100), p[methode][cle]) for p in points if p[methode]]
        fig.add_trace(go.Scatter(x=[x for x, _ in pts], y=[y for _, y in pts], name=nom, mode="lines+markers",
                                 marker=dict(size=8, color=couleur), line=dict(color=couleur, width=2),
                                 hovertemplate=nom + ", capacité %{x} % : %{y:,.1f} min<extra></extra>"))
    th.habiller(fig, height=280, margin=dict(l=10, r=10, t=40, b=10),
                title=dict(text=titre, font=dict(size=13, color=th.TEXTE)),
                legend=dict(orientation="h", y=-0.3, x=0))
    fig.update_xaxes(title_text="Capacité disponible (%)", autorange="reversed", tickvals=[100, 80, 60, 40])
    fig.update_yaxes(title_text="min", rangemode="tozero", tickformat=",.0f")
    return fig

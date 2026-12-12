"""Vue interactive (vis-network, via pyvis) du sous-graphe d'un vol."""
import json

import streamlit as st

from ui import theme as th
from ui.format import typo

TAILLES = {"Flight": 34, "Route": 30, "Airport": 26, "Aircraft": 28}


@st.cache_data(show_spinner="Dessin du graphe…")
def page(rows, opt_legs, blocked_ids, height=580):
    """Bordure bleue : tronçon de la route proposée ; bordure corail : zone ou règlement qui interdit
    des arcs du vol. Le nœud « Route proposée » vient du modèle : il n'est dans Neo4j qu'une fois enregistré."""
    from pyvis.network import Network
    net = Network(height=f"{height}px", width="100%", directed=True, cdn_resources="in_line", bgcolor=th.FOND)
    noeuds = {n["key"]: n for r in rows for n in (r["a"], r["b"])}
    for cle, n in noeuds.items():
        _ajouter_noeud(net, cle, n, opt_legs, blocked_ids)
    for r in rows:
        net.add_edge(r["a"]["key"], r["b"]["key"], label=r["rel"], arrows="to", color=th.GRIS_CLAIR, width=1.5,
                     font=dict(size=20, color=th.TEXTE_2, strokeWidth=4, strokeColor=th.FOND))
    if opt_legs:
        net.add_node("OPT", label="Route proposée", shape="box", borderWidth=2, margin=8,
                     color=dict(background=th.FOND, border=th.BLEU), font=dict(size=27, color=th.BLEU),
                     title="Route renvoyée par le modèle")
        for leg in opt_legs:
            if leg in noeuds:
                net.add_edge("OPT", leg, arrows="to", dashes=True, color=th.BLEU, width=1.5)
    net.set_options(json.dumps({
        "layout": {"randomSeed": 3},
        "physics": {"barnesHut": {"gravitationalConstant": -18000, "springLength": 185, "springConstant": 0.03,
                                  "avoidOverlap": 0.8}, "stabilization": {"iterations": 500}},
        "interaction": {"hover": True, "tooltipDelay": 120},
        "edges": {"smooth": {"type": "continuous"}}}))
    # Disposition calculée une fois puis figée ; recadrage quand l'onglet prend sa vraie taille.
    fin = ("<script>function cadrer() { network.fit({animation: false}); }"
           "network.once('stabilizationIterationsDone', function () {"
           " network.setOptions({physics: {enabled: false}}); cadrer(); });"
           "network.on('resize', cadrer);</script></body>")
    style = (f"<style>body{{margin:0;background:{th.FOND};color-scheme:light}}#mynetwork{{border:none!important}}"
             f".card{{border:1px solid {th.BORDURE}!important}}</style></head>")
    return net.generate_html(notebook=False).replace("</head>", style, 1).replace("</body>", fin, 1)


def _ajouter_noeud(net, cle, n, opt_legs, blocked_ids):
    nom, fond, forme = th.NOEUDS.get(n["label"], (n["label"], th.GRIS_CLAIR, "dot"))
    bord, largeur, note = th.GRIS, 1, ""
    if n["label"] == "Leg" and cle in opt_legs:
        bord, largeur, note = th.BLEU, 4, " (emprunté par la route proposée)"
    elif cle in blocked_ids:
        bord, largeur, note = th.CORAIL_TEXTE, 5, " (interdit des arcs de ce vol)"
    actif = dict(background=fond, border=th.TEXTE)
    net.add_node(cle, label=n["caption"], shape=forme, size=TAILLES.get(n["label"], 22), borderWidth=largeur,
                 color=dict(background=fond, border=bord, highlight=actif, hover=actif),
                 title=f"{nom.capitalize()} : {cle}{note}",
                 font=dict(size=31, color=th.TEXTE, strokeWidth=5, strokeColor=th.FOND))


def legende():
    puces = "".join(f"<div class='puce'><span class='forme {forme}' style='background:{couleur}'></span>"
                    f"{typo(nom.capitalize())}</div>" for nom, couleur, forme in th.NOEUDS.values())
    return (puces + "<div class='puce'><span class='forme bord bleu'></span>Tronçon de la route proposée</div>"
            "<div class='puce'><span class='forme bord corail'></span>Zone ou règlement bloquant</div>")

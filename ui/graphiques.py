"""Figures Plotly. Les couleurs et le style commun viennent de ui/theme.py."""
from datetime import timedelta
from math import asinh, degrees, log2, radians, tan

import plotly.graph_objects as go

from ui import theme as th
from ui.format import num, signe, ville

# Côté où placer chaque nom sur la carte, pour éviter les chevauchements
COTE = {"DTTA": "bottom center", "DTMB": "bottom center", "LFPG": "top right", "LFPO": "bottom left",
        "CSL": "middle left", "ANB": "middle left", "FJR": "middle left", "SFC": "middle left",
        "MBY": "middle left", "AMB": "middle left"}
DROITE = "middle right"
CONFIG_CARTE = {"scrollZoom": False, "displaylogo": False,    # la molette fait défiler la page, pas la carte
                "modeBarButtonsToRemove": ["select2d", "lasso2d", "toImage", "pan2d"]}
CONFIG = {"displayModeBar": False}


# --- Carte ------------------------------------------------------------------
def _style_zone(z, bandes, sev_max):
    """(catégorie de légende, couleur, opacité, texte au survol) ; None si la zone n'a rien à signaler."""
    if z["zone_type"] == "WeatherZone":
        haut = "illimité" if z["fl_upper"] >= 999 else f"FL{z['fl_upper']}"
        texte = f"{z['name']}, sévérité {z['severity']}<br>FL{z['fl_lower']:03d} à {haut}"
        if z["severity"] >= sev_max:
            return "Zone interdite", th.CORAIL, 0.28, texte
        if z["severity"] >= 1:
            return "Zone à surveiller", th.AMBRE, 0.22, texte
        return "Vent fort", th.CIEL, 0.20, texte
    b = next((b for b in bandes if b["zone"] == z["id"]), None)
    nom = z["name"].replace(" (simulée)", "")
    if b and b["fl_min"] == 0:
        return "Zone interdite", th.CORAIL, 0.28, f"{nom}<br>{b['text']}"
    if b:
        return "Zone à surveiller", th.AMBRE, 0.16, f"{nom}<br>{b['text']}"
    if z["kind"] == "RESTREINTE":
        return "Zone inactive", th.GRIS, 0.06, f"{nom} : inactive"
    return None


def _cadrage(points, largeur=700, hauteur=540):
    """Centre et zoom pour voir tous les points, avec une marge."""
    def merc(lat):
        return degrees(asinh(tan(radians(lat))))
    lats, lons = [p[0] for p in points], [p[1] for p in points]
    dy, dx = max(merc(max(lats)) - merc(min(lats)), 2), max(max(lons) - min(lons), 2)
    zoom = min(log2(hauteur / 512 * 360 / dy), log2(largeur / 512 * 360 / dx)) - 0.45
    return dict(lat=(max(lats) + min(lats)) / 2, lon=(max(lons) + min(lons)) / 2), zoom


def carte(c, reseau):
    """Carte : la route proposée en bleu épais, le reste en retrait."""
    Trace = go.Scattermap if c.tiles else go.Scattergeo
    fig, pos, r = go.Figure(), c.pos, c.res.get("result")
    route = r["points"] if r else []
    _zones(fig, Trace, c)
    if reseau:
        lat, lon = [], []
        for l in c.legs_now:  # un seul tracé par paire de points
            if l["src"] < l["dst"]:
                lat += [pos[l["src"]][0], pos[l["dst"]][0], None]
                lon += [pos[l["src"]][1], pos[l["dst"]][1], None]
        fig.add_trace(Trace(lat=lat, lon=lon, mode="lines", name="Réseau (simulé)", hoverinfo="skip",
                            line=dict(color=th.alpha(th.GRIS, 0.45), width=1)))

    def ligne(points, couleur, largeur, nom=None):
        fig.add_trace(Trace(lat=[pos[p][0] for p in points], lon=[pos[p][1] for p in points], mode="lines",
                            name=nom or "", showlegend=bool(nom), hoverinfo="skip",
                            line=dict(color=couleur, width=largeur)))
    if route != c.ref_points:
        ligne(c.ref_points, th.TEXTE_2, 2, "Route de référence")
    if r:
        ligne(route, th.FOND, 9)
        ligne(route, th.BLEU, 5, "Route proposée")
    _points(fig, Trace, c, reseau, route)
    if r:
        _niveaux(fig, Trace, pos, r)
    if c.tiles:
        centre, zoom = _cadrage([pos[p] for p in set(c.ref_points) | set(route)])
        fig.update_layout(map=dict(style="carto-positron", center=centre, zoom=zoom))
    else:
        fig.update_geos(projection_type="mercator", fitbounds="locations", resolution=50, showcountries=True, framecolor=th.BORDURE,
                        countrycolor=th.GRIS_CLAIR, showland=True, landcolor=th.SURFACE, showocean=True,
                        oceancolor=th.CIEL_PALE, bgcolor=th.FOND, coastlinecolor=th.GRIS_CLAIR)
    return th.habiller(
        fig, height=540, margin=dict(l=0, r=0, t=0, b=0), uirevision=f"{c.dep}-{c.arr}",
        legend=dict(x=0.012, y=0.015, xanchor="left", yanchor="bottom", bgcolor=th.alpha(th.FOND, 0.92),
                    bordercolor=th.BORDURE, borderwidth=1, traceorder="reversed", font=dict(size=12, color=th.TEXTE)))


def _zones(fig, Trace, c):
    vues = set()
    styles = [(z, _style_zone(z, c.res["bands"], c.sev_max)) for z in c.res["zones"]]
    # Les zones interdites sont dessinées en dernier, par-dessus les autres
    for z, (categorie, couleur, opacite, texte) in sorted((x for x in styles if x[1]), key=lambda x: x[1][2]):
        poly = z["polygon"] + [z["polygon"][0]]
        if not c.tiles:
            poly = poly[::-1]  # sens horaire exigé par ce rendu, sinon l'extérieur est rempli
        fig.add_trace(Trace(lat=[p[0] for p in poly], lon=[p[1] for p in poly], mode="lines", fill="toself",
                            fillcolor=th.alpha(couleur, opacite), line=dict(color=couleur, width=1.2),
                            name=categorie, legendgroup=categorie, showlegend=categorie not in vues,
                            text=texte, hoverinfo="text"))
        vues.add(categorie)


def _points(fig, Trace, c, reseau, route):
    """Balises et aéroports ; seuls les points utiles portent un nom, les autres se lisent au survol."""
    pos, utiles, bouts = c.pos, set(route) | set(c.ref_points), {c.dep, c.arr}
    if reseau:
        autres = [k for k in pos if k not in utiles and k not in c.ap_by]
        fig.add_trace(Trace(lat=[pos[k][0] for k in autres], lon=[pos[k][1] for k in autres], mode="markers",
                            marker=dict(size=5, color=th.GRIS), text=autres, hoverinfo="text", showlegend=False))
    from ui.horaires import hhmm
    passage = {p: f"{ville(p)}<br>Passage à {hhmm(h)}" for p, h in c.passages.items()}
    nommes = [k for k in pos if k in utiles or k in c.ap_by]
    for cote in sorted({COTE.get(k, DROITE) for k in nommes}):      # un tracé par position de texte
        for grand in (False, True):
            ks = [k for k in nommes if COTE.get(k, DROITE) == cote and (k in bouts) == grand]
            if not ks:
                continue
            fig.add_trace(Trace(
                lat=[pos[k][0] for k in ks], lon=[pos[k][1] for k in ks], mode="markers+text",
                text=[c.iata.get(k, k) for k in ks], textposition=cote,
                textfont=dict(size=15 if grand else 12, color=th.TEXTE if grand else th.TEXTE_2),
                hovertext=[passage.get(k, ville(k)) for k in ks], hoverinfo="text", showlegend=False,
                marker=dict(size=14 if grand else 8, color=[
                    th.BLEU if k in route or k in bouts else th.GRIS for k in ks])))


def _niveaux(fig, Trace, pos, r):
    """Niveau de vol écrit seulement là où il change."""
    vus = [i for i, fl in enumerate(r["levels"]) if i == 0 or fl != r["levels"][i - 1]]

    def milieu(i, k):
        return (pos[r["points"][i]][k] + pos[r["points"][i + 1]][k]) / 2
    fig.add_trace(Trace(lat=[milieu(i, 0) for i in vus], lon=[milieu(i, 1) for i in vus], mode="markers+text", marker=dict(size=1, opacity=0),
                        text=[f"FL{r['levels'][i]}" for i in vus], textposition="middle left", hoverinfo="skip",
                        textfont=dict(size=13, color=th.BLEU), showlegend=False))


def profil(c):
    """Profil vertical : niveau volé selon la distance, avec la météo des tronçons."""
    r, zones = c.res["result"], {z["id"]: z for z in c.res["zones"]}
    legs = {l["leg"]: l for l in c.legs_now}
    fig, x, xs, ys, vus = go.Figure(), 0.0, [], [], set()
    bornes, noms = [0.0], [c.iata[c.dep]]
    for leg, fl in zip(r["legs"], r["levels"]):
        x1 = x + legs[leg]["distance_nm"]
        for w in legs[leg]["weather"]:
            _, couleur, opacite, _ = _style_zone(zones[w["zone"]], [], c.sev_max)
            haut = min(w["fl_top"], 420)
            if haut <= 305:
                continue
            fig.add_shape(type="rect", x0=x, x1=x1, y0=max(w["fl_base"], 305), y1=haut, layer="below",
                          fillcolor=th.alpha(couleur, opacite), line=dict(width=0))
            if w["zone"] not in vus:
                vus.add(w["zone"])
                fig.add_annotation(x=x, y=haut, text=" " + zones[w["zone"]]["name"], showarrow=False,
                                   xanchor="left", yanchor="top", font=dict(size=12, color=th.TEXTE_2))
        xs, ys = xs + [x, x1], ys + [fl, fl]
        x = x1
        bout = leg.split("-")[1]
        bornes, noms = bornes + [x], noms + [c.iata.get(bout, bout)]
    fig.add_trace(go.Scatter(x=xs, y=ys, mode="lines", line=dict(color=th.BLEU, width=4),
                             hovertemplate="%{x:.0f} NM<br>FL%{y}<extra></extra>"))
    th.habiller(fig, height=240, showlegend=False, margin=dict(l=10, r=20, t=10, b=10))
    fig.update_xaxes(title_text="Points survolés, distance en NM", range=[0, x], tickvals=bornes,
                     ticktext=[f"{n}<br>{num(b)}" for n, b in zip(noms, bornes)])
    fig.update_yaxes(title_text="Niveau de vol (FL)", range=[305, 420], dtick=20, tick0=320)
    return fig


# --- Arbitrages -------------------------------------------------------------
CRITERES = [("fuel_kg", "Carburant (kg)", 0), ("time_min", "Durée (min)", 1), ("risk", "Risque météo", 2),
            ("comfort_min", "Turbulence (min)", 1)]


def _survol(s):
    return (f"{' > '.join(s['points'])}<br>FL {'/'.join(map(str, s['levels']))}<br>{num(s['fuel_kg'])} kg, "
            f"{num(s['time_min'], 1)} min<br>risque {num(s['risk'], 2)}, turbulence {num(s['comfort_min'], 1)} min")


def pareto(front, eps, autres, choix, critere="time_min"):
    """Nuage de points : les meilleurs compromis ressortent, les autres routes restent grises."""
    sols = front + eps

    def domine(s):
        """Une solution fait au moins aussi bien sur les deux critères tracés, et mieux sur l'un d'eux."""
        return any(o["fuel_kg"] <= s["fuel_kg"] + 1e-6 and o[critere] <= s[critere] + 1e-6
                   and (o["fuel_kg"] < s["fuel_kg"] - 1e-6 or o[critere] < s[critere] - 1e-6) for o in sols)
    autres = autres + [s for s in sols if domine(s)]
    front, eps = [s for s in front if not domine(s)], [s for s in eps if not domine(s)]
    fig = go.Figure()
    for nom, sols, style in [
        ("Autres routes possibles", autres, dict(color=th.GRIS_CLAIR, size=8)),
        ("Meilleur compromis trouvé par l'ε-contrainte seule", eps,
         dict(color=th.FOND, size=11, symbol="diamond", line=dict(color=th.AMBRE_TEXTE, width=2))),
        ("Meilleur compromis (somme pondérée)", front,
         dict(color=th.BLEU, size=13, line=dict(color=th.FOND, width=2))),
    ]:
        if sols:
            fig.add_trace(go.Scatter(x=[s[critere] for s in sols], y=[s["fuel_kg"] for s in sols], mode="markers",
                                     marker=style, name=nom, text=[_survol(s) for s in sols], hoverinfo="text"))
    fig.add_trace(go.Scatter(x=[choix[critere]], y=[choix["fuel_kg"]], mode="markers", hoverinfo="skip",
                             name="Route proposée", marker=dict(size=22, symbol="circle-open", color=th.BLEU_NUIT,
                                                                line=dict(width=2))))
    th.habiller(fig, height=460, legend=dict(orientation="h", y=-0.2, x=0, yanchor="top"))
    fig.update_xaxes(title_text=next(nom for k, nom, _ in CRITERES if k == critere))
    fig.update_yaxes(title_text="Carburant (kg)", tickformat=",.0f")
    return fig


def criteres_variables(sols):
    """Critères qui diffèrent d'une solution à l'autre (les autres n'ont rien à comparer)."""
    return [x for x in CRITERES if max(s[x[0]] for s in sols) - min(s[x[0]] for s in sols) > 10 ** -x[2] / 2]


def paralleles(front, eps, choix):
    """Coordonnées parallèles : une ligne par solution, un axe vertical par critère."""
    sols = front + eps
    axes = criteres_variables(sols)
    bornes = {k: (min(s[k] for s in sols), max(s[k] for s in sols)) for k, _, _ in axes}
    fig = go.Figure()
    retenue = [s for s in front if (s["legs"], s["levels"]) == (choix["legs"], choix["levels"])]
    for groupe, nom, couleur, largeur in [(eps, "ε-contrainte seule", th.AMBRE, 1.5),
                                          (front, "Somme pondérée", th.CIEL, 2.5),
                                          (retenue, "Route proposée", th.BLEU, 4)]:
        for i, s in enumerate(groupe):
            y = [(s[k] - bornes[k][0]) / (bornes[k][1] - bornes[k][0]) for k, _, _ in axes]
            fig.add_trace(go.Scatter(x=list(range(len(axes))), y=y, mode="lines+markers", name=nom, legendgroup=nom,
                                     showlegend=i == 0, line=dict(color=couleur, width=largeur),
                                     marker=dict(size=8, color=couleur), text=[_survol(s)] * len(axes),
                                     hoverinfo="text"))
    for i, (k, _, nd) in enumerate(axes):
        for val, y, ancre in ((bornes[k][0], -0.04, "top"), (bornes[k][1], 1.04, "bottom")):
            fig.add_annotation(x=i, y=y, text=num(val, nd), showarrow=False, yanchor=ancre,
                               font=dict(size=12, color=th.TEXTE_2))
    th.habiller(fig, height=460, legend=dict(orientation="h", y=-0.2, x=0, yanchor="top"))
    fig.update_xaxes(tickvals=list(range(len(axes))), ticktext=[n for _, n, _ in axes], gridcolor=th.GRIS_CLAIR,
                     range=[-0.3, len(axes) - 0.7], zeroline=False)
    fig.update_yaxes(visible=False, range=[-0.15, 1.15])
    return fig


# --- Autres onglets ---------------------------------------------------------
def barres_ecart(noms, valeurs, titre, unite, nd):
    """Écart au nominal : vert si c'est mieux, corail si c'est pire."""
    nul = 10 ** -nd / 2
    couleurs = [th.GRIS_CLAIR if abs(v) < nul else (th.CORAIL if v > 0 else th.VERT) for v in valeurs]
    textes = ["0" if abs(v) < nul else signe(v, nd) for v in valeurs]
    fig = go.Figure(go.Bar(x=noms, y=valeurs, text=textes, textposition="outside", cliponaxis=False, width=0.5,
                           marker=dict(color=couleurs, cornerradius=4), textfont=dict(color=th.TEXTE, size=12),
                           hovertemplate="%{x} : %{text} " + unite + "<extra></extra>"))
    bas, haut = min(0, *valeurs), max(0, *valeurs)
    marge = (haut - bas or 1) * 0.2
    th.habiller(fig, height=270, margin=dict(l=10, r=10, t=45, b=10),
                title=dict(text=f"{titre} ({unite})", font=dict(size=13, color=th.TEXTE)))
    fig.update_yaxes(range=[bas - (marge if bas < 0 else 0), haut + marge], zeroline=True, showticklabels=False)
    fig.update_xaxes(showgrid=False)
    return fig


def detours(surcouts, noms):
    fig = go.Figure(go.Bar(x=surcouts, y=noms, orientation="h", hovertemplate="%{y} : +%{x:.1f} %<extra></extra>",
                           marker=dict(color=[th.BLEU if v < 1e-6 else th.GRIS_CLAIR for v in surcouts],
                                       cornerradius=3)))
    # Un surcoût nul ne dessine aucune barre : un point bleu marque les points de la route
    nuls = [n for n, v in zip(noms, surcouts) if v < 1e-6]
    fig.add_trace(go.Scatter(x=[0] * len(nuls), y=nuls, mode="markers", marker=dict(size=10, color=th.BLEU),
                             hovertemplate="%{y} : sur la route proposée<extra></extra>", cliponaxis=False))
    th.habiller(fig, height=500, showlegend=False)
    fig.update_xaxes(title_text="Surcoût (% du coût optimal)", rangemode="tozero")
    fig.update_yaxes(showgrid=False, dtick=1, ticklabelstandoff=8, categoryorder="array", categoryarray=noms)
    return fig


def courbe(x, y, titre, axe_x, marche=False, hauteur=250, nd=0):
    """Une seule grandeur par graphique : jamais deux échelles superposées."""
    fig = go.Figure(go.Scatter(x=x, y=y, mode="lines" if marche else "lines+markers", marker=dict(size=8),
                               line=dict(color=th.BLEU, width=2, shape="hv" if marche else "linear"),
                               hovertemplate="%{x} : %{y:,." + str(nd) + "f}<extra></extra>"))
    th.habiller(fig, height=hauteur, margin=dict(l=10, r=10, t=40, b=10),
                title=dict(text=titre, font=dict(size=13, color=th.TEXTE)))
    fig.update_xaxes(title_text=axe_x)
    fig.update_yaxes(tickformat=f",.{nd}f")
    if max(y) - min(y) < 1e-9:     # valeur constante : échelle lisible, sans valeurs négatives absurdes
        fig.update_yaxes(range=[y[0] * 0.9, y[0] * 1.1] if y[0] else [0, 1])
    return fig


def repere_vertical(fig, x, texte):
    """Trait pointillé discret marquant une valeur de l'utilisateur sur l'axe horizontal."""
    fig.add_vline(x=x, line=dict(color=th.TEXTE_2, width=1.5, dash="dot"),
                  annotation=dict(text=texte, font=dict(size=11, color=th.TEXTE_2)), annotation_position="top right")
    return fig


def charge(nombre, capacite, secteurs, noms, debut, periode_min):
    """Grille secteur × demi-heure : vols entrants sur capacité."""
    n = max(p for _, p in nombre) + 1
    heures = [f"{debut + timedelta(minutes=periode_min * k):%H:%M}" for k in range(n)]
    valeurs = [[nombre.get((z, k), 0) for k in range(n)] for z in secteurs]
    part = [[v / max(capacite[z], 1) for v in ligne] for z, ligne in zip(secteurs, valeurs)]
    texte = [[f"{v} / {capacite[z]}" if v else "" for v in ligne] for z, ligne in zip(secteurs, valeurs)]
    fig = go.Figure(go.Heatmap(
        z=part, x=heures, y=[noms[z] for z in secteurs], text=texte, texttemplate="%{text}", zmin=0, zmax=1,
        colorscale=[[0, th.SURFACE], [0.01, th.CIEL_PALE], [0.999, th.CIEL], [0.999, th.CORAIL], [1, th.CORAIL]],
        textfont=dict(color=th.TEXTE), showscale=False, xgap=3, ygap=3,
        hovertemplate="%{y}, dès %{x}<br>%{text} vols<extra></extra>"))
    th.habiller(fig, height=44 * len(secteurs) + 60)
    fig.update_xaxes(showgrid=False, type="category", title_text="Début de la demi-heure")
    fig.update_yaxes(showgrid=False, autorange="reversed")
    return fig

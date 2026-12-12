"""Ce que montre le tableau de bord correspond au poster."""
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from ui import calculs, graphiques as gr  # noqa: E402
from model import LAMBDA  # noqa: E402


def test_quatre_compromis_du_poster():
    """Onglet Arbitrages, Tunis-Paris sous orage : les quatre points de la figure 3 du poster."""
    r = calculs.solve("A320", "DTTA", "LFPG", "ORAGE", LAMBDA, 3, 15, 114)
    eps, autres = calculs.compromis("A320", "DTTA", "LFPG", "ORAGE", 3, 15, LAMBDA, r["front"])
    fig = gr.pareto(r["front"], eps, autres, r["result"], "comfort_min")
    points = sorted((round(x), round(y)) for t in fig.data if "compromis" in t.name for x, y in zip(t.x, t.y))
    assert points == [(0, 5430), (13, 5426), (22, 5382), (35, 5347)]


def test_allongement_des_routes():
    for x in calculs.allongements():
        assert x["route"] >= x["direct"]     # aucune route plus courte que l'orthodromie
        assert x["pct"] < 11
    direct, route = (sum(x[k] for x in calculs.allongements()) for k in ("direct", "route"))
    assert round((route / direct - 1) * 100, 1) == 3.2     # valeur annoncée dans le guide

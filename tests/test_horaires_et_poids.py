"""Horaires prévus et calculés (arrondis cohérents), poids nuls, bouton « Reconnecter »."""
import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from kg import scenarios
from model import LAMBDA, build_network, evaluate, reference_values, solve_shortest_path, weighted_cost

APP = str(Path(__file__).resolve().parents[1] / "app.py")
T_OF = {s["id"]: s["t"] for s in scenarios()}


def _app(scenario="NOMINAL", vol="DTTA-LFPG"):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=180)
    at.query_params["scenario"], at.query_params["vol"] = scenario, vol
    at.run()
    assert not at.exception and not at.error
    return at


def _texte(at):
    return " ".join(m.value for m in [*at.markdown, *at.sidebar.markdown, *at.sidebar.caption])


# --- Arrondis ---------------------------------------------------------------------------------
def test_minute_la_plus_proche():
    from ui.horaires import hhmm
    h = datetime(2026, 12, 1, 9, 5)
    assert [hhmm(h + timedelta(seconds=s)) for s in (0, 29, 30, 47)] == ["09:05", "09:05", "09:06", "09:06"]


def test_arrivee_affichee_moins_prevue_egale_retard_affiche(kg):
    """Pour chaque vol faisable : heure d'arrivée affichée − heure prévue = retard affiché (ou « à l'heure »)."""
    from ui.format import num
    from ui.horaires import minute_proche
    vus = 0
    for f in kg.flights():
        net = build_network(kg, "A320", f["dep"], f["arr"], T_OF[f["scenario"]], 3, f["dep_delay_min"])
        try:
            _, arcs, _ = solve_shortest_path(net, weighted_cost(LAMBDA, *reference_values(net)))
        except Exception:
            continue                                          # vol infaisable : pas d'arrivée calculée
        prevu = (f["sta"] - f["std"]).total_seconds() / 60
        r = evaluate(net, arcs, f["dep_delay_min"], prevu)
        arrivee = f["std"] + timedelta(minutes=f["dep_delay_min"] + r["time_min"])
        ecart = (minute_proche(arrivee) - f["sta"]).total_seconds() / 60
        if r["delay_min"] < 0.5:
            assert ecart <= 0, f["id"]
        else:
            assert ecart == int(num(r["delay_min"])), f["id"]
        vus += 1
    assert vus == 11


def test_bandeau_et_tableau_des_horaires_orage_rome():
    at = _app("ORAGE", "DTTA-LIRF")                           # arrivée exacte 09:05:47, retard 15,79 min
    html = _texte(at)
    assert "arrivée 09:06" in html and "<div class='val'>09:06" in html and "16 min de retard" in html
    assert "arrivée 09:05" not in html
    assert "Horaires" in [h.value for h in at.subheader]
    for x in ("08:00", "08:15", "08:50", "09:06", "15 min", "16 min"):
        assert x in html


def test_horaires_vol_infaisable():
    at = _app("INFAISABLE", "DTTA-LIRF")
    assert "Horaires" in [h.value for h in at.subheader]


# --- Poids nuls -------------------------------------------------------------------------------
def test_avertissement_poids_nuls():
    from ui.barre_laterale import PROFILS, avertissement_poids_nuls
    assert avertissement_poids_nuls(LAMBDA) is None
    texte = avertissement_poids_nuls(PROFILS["Économique"][0])
    assert "« Turbulence »" in texte and "ce critère n’entre plus" in texte
    deux = avertissement_poids_nuls((0.5, 0.5, 0.0, 0.0))
    assert "« Risque météo » et « Turbulence »" in deux and "ces critères" in deux


def test_avertissement_affiche_sans_changer_les_poids():
    from ui.barre_laterale import CRITERES, PROFILS
    at = _app()
    assert not at.sidebar.warning
    at.radio(key="profil").set_value("Économique").run()
    assert not at.exception and not at.error
    assert any("Turbulence" in w.value for w in at.sidebar.warning)
    assert tuple(at.session_state[k] for k in CRITERES) == PROFILS["Économique"][0]


def test_risque_a_zero_garde_les_zones_interdites(kg):
    """λ3 = 0 : le risque ne pèse plus, mais aucun arc interdit (météo infranchissable) n'est emprunté."""
    f = next(f for f in kg.flights() if f["id"] == "SIM102_ORAGE")
    net = build_network(kg, "A320", f["dep"], f["arr"], T_OF["ORAGE"], 3, f["dep_delay_min"])
    _, arcs, _ = solve_shortest_path(net, weighted_cost((0.6, 0.4, 0.0, 0.0), *reference_values(net)))
    interdits = {(a["leg"], a["level"]) for a in net.blocked}
    assert interdits and not interdits & {(a["leg"], a["level"]) for a in arcs}


# --- Reconnexion Neo4j ------------------------------------------------------------------------
def test_bouton_reconnecter(monkeypatch):
    from ui import calculs
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:1")     # port fermé : Neo4j injoignable
    monkeypatch.setenv("NEO4J_PASSWORD", "inutile")
    calculs.graph.clear()
    try:
        at = _app()
        assert "Neo4j injoignable" in _texte(at)
        bouton = at.sidebar.button(key="reconnecter")
        monkeypatch.setenv("NEO4J_URI", "")                    # la source « revient » : ici les CSV
        bouton.click().run()
        assert not at.exception and not at.error
        legendes = " ".join(c.value for c in at.sidebar.caption)
        assert "Neo4j injoignable" not in legendes and not [b for b in at.sidebar.button if b.key == "reconnecter"]
        assert not calculs.graph().backend.startswith("CSV (Neo4j injoignable")
    finally:
        calculs.graph.clear()
        os.environ["NEO4J_URI"] = ""

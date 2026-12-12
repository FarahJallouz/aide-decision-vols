"""Carte « Risque évité » du bandeau : lue dans « Pourquoi cette route ? », jamais recalculée."""
import re
from pathlib import Path

import pytest

from explication import pourquoi, risque_evite
from kg import scenarios
from model import LAMBDA, evaluate, reference_values, solve_shortest_path, weighted_cost

APP = str(Path(__file__).resolve().parents[1] / "app.py")
T_OF = {s["id"]: s["t"] for s in scenarios()}


@pytest.fixture(scope="module")
def evite(kg, network):
    """evite("SIM102_ORAGE") -> (risque évité, explication, réseau)."""
    flights = {f["id"]: f for f in kg.flights()}

    def run(flight_id):
        f, net = flights[flight_id], network(flight_id)
        p = pourquoi(kg, net, T_OF[f["scenario"]], LAMBDA, kg.route_legs(f["route"]))
        return risque_evite(p), p, net
    return run


# --- Valeurs par scénario -------------------------------------------------------------------
def test_nominal_meme_route_risque_nul(evite):
    e, _, _ = evite("SIM101_NOMINAL")
    assert e["meme_route"] and e["valeur"] == 0 and str(e["valeur"]) == "0.0"     # pas de « −0,00 »


def test_orage_tunis_rome_053(evite):
    e, p, _ = evite("SIM102_ORAGE")
    assert round(e["valeur"], 2) == 0.53 and not e["meme_route"]
    assert e["valeur"] == pytest.approx(e["reference"] - e["retenue"])
    assert e["retenue"] == p["retenue"]["risk"] and e["reference"] == p["reference"]["risk"]


def test_fermeture_reference_interdite_masquee(evite):
    e, p, _ = evite("SIM101_FERMETURE")          # Tunis → Paris : référence interdite par REG_R_COR
    assert p is not None and not p["reference"]["faisable"] and e is None


def test_nuit_tunis_rome(evite):
    e, _, _ = evite("SIM102_NUIT")
    assert e is not None and e["valeur"] == 0


def test_non_calculable():
    assert risque_evite(None) is None                                   # vol infaisable
    assert risque_evite(dict(reference=None, retenue={})) is None       # pas de route de référence
    assert risque_evite(dict(reference=dict(faisable=False), retenue={})) is None


def test_vol_infaisable(kg, network):
    f = {f["id"]: f for f in kg.flights()}["SIM102_INFAISABLE"]
    p = pourquoi(kg, network(f["id"]), T_OF[f["scenario"]], LAMBDA, kg.route_legs(f["route"]))
    assert risque_evite(p) is None


# --- Lecture seule : ni les poids ni la solution ne bougent ---------------------------------
@pytest.mark.parametrize("flight", ["SIM101_NOMINAL", "SIM102_ORAGE", "SIM101_FERMETURE", "SIM102_NUIT"])
def test_poids_et_solution_inchanges(network, kg, flight):
    net, lam = network(flight), LAMBDA
    w = weighted_cost(lam, *reference_values(net))
    cout_avant, arcs, _ = solve_shortest_path(net, w)
    avant = evaluate(net, arcs)
    f = {f["id"]: f for f in kg.flights()}[flight]
    risque_evite(pourquoi(kg, net, T_OF[f["scenario"]], lam, kg.route_legs(f["route"])))
    cout_apres, arcs, _ = solve_shortest_path(net, weighted_cost(lam, *reference_values(net)))
    apres = evaluate(net, arcs)
    assert lam == LAMBDA == (0.45, 0.25, 0.20, 0.10)
    assert (apres["legs"], apres["levels"], cout_apres) == (avant["legs"], avant["levels"], cout_avant)


# --- Bandeau du tableau de bord --------------------------------------------------------------
def _bandeau(scenario, vol):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params["scenario"], at.query_params["vol"] = scenario, vol
    at.run()
    assert not at.exception and not at.error
    html = next((m.value for m in at.markdown if "class='kpis" in m.value), "")   # vol infaisable : pas de bandeau
    cartes = dict(re.findall(r"<div class='lbl'><span>([^<]+)</span>.*?<div class='val'>([^<]+?) ?<small>", html))
    return at, html, cartes


@pytest.mark.parametrize("scenario, vol, attendu", [
    ("NOMINAL", "DTTA-LFPG", "0,00"), ("ORAGE", "DTTA-LIRF", "0,53"),
    ("FERMETURE", "DTTA-LFPG", None), ("NUIT", "DTTA-LIRF", "0,00"), ("INFAISABLE", "DTTA-LIRF", None)])
def test_bandeau(scenario, vol, attendu):
    at, html, cartes = _bandeau(scenario, vol)
    assert cartes.get("Risque évité") == attendu                   # None : carte masquée
    assert "Risque évité" not in html if attendu is None else len(cartes) == 7 and "kpis sept" in html
    if scenario == "FERMETURE":
        assert len(cartes) == 6                                    # vol faisable, carte seule masquée
    if attendu:
        assert "Mettre le poids du risque à zéro" in html          # infobulle
    assert sum(e.label == "Pourquoi cette route ?" for e in at.expander) == 1


def test_bandeau_coherent_avec_l_encadre():
    from model import LAMBDA as L
    at, _, cartes = _bandeau("ORAGE", "DTTA-LIRF")
    import sys
    sys.path.insert(0, str(Path(APP).parent))
    from ui import calculs, pourquoi_route
    kg = calculs.graph()
    f = next(f for f in kg.flights() if f["id"] == "SIM102_ORAGE")
    p = pourquoi_route.explication("A320", f["dep"], f["arr"], "ORAGE", tuple(L), 3, f["dep_delay_min"],
                                   tuple(kg.route_legs(f["route"])))
    e = risque_evite(p)
    assert cartes["Risque évité"] == f"{e['valeur']:.2f}".replace(".", ",")
    assert cartes["Risque météo"] == f"{p['retenue']['risk']:.2f}".replace(".", ",")
    # les curseurs de l'utilisateur gardent leurs valeurs après un nouvel affichage
    poids = [at.session_state[k] for k in ("w_fuel", "w_time", "w_risk", "w_comf")]
    at.run()
    assert [at.session_state[k] for k in ("w_fuel", "w_time", "w_risk", "w_comf")] == poids

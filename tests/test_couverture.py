"""Couverture complémentaire : scénarios, explication, λ3 = 0, réglages, capacités, cas limites.

Scénarios Nominal, Orage, Orage sur Rome (INFAISABLE), Nuit ; trois liaisons. Les tests plus ciblés sont dans
test_explication, test_risque_evite, test_retards, test_horaires_et_poids et test_interface.
"""
import csv
import math
from pathlib import Path

import pytest

import retards as rt
import traffic
from explication import pourquoi, risque_evite
from kg import scenarios
from model import LAMBDA, reference_values, solve_shortest_path, weighted_cost

RACINE = Path(__file__).resolve().parents[1]
APP = str(RACINE / "app.py")
T_OF = {s["id"]: s["t"] for s in scenarios()}
SCENARIOS = ["NOMINAL", "ORAGE", "INFAISABLE", "NUIT"]          # INFAISABLE = « Orage sur Rome »
LIAISONS = ["DTTA-LFPG", "DTTA-LIRF", "LIRF-LFPG"]


def _vol(kg, scenario, liaison):
    return next(f for f in kg.flights() if f["scenario"] == scenario and f"{f['dep']}-{f['arr']}" == liaison)


def _resolu(net, lam):
    try:
        return solve_shortest_path(net, weighted_cost(lam, *reference_values(net)))
    except Exception:
        return None


# --- Explication des routes et comparaison des alternatives, dans les quatre scénarios ---------
@pytest.mark.parametrize("liaison", LIAISONS)
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_explication_et_alternatives(kg, network, scenario, liaison):
    f = _vol(kg, scenario, liaison)
    net = network(f["id"])
    p = pourquoi(kg, net, T_OF[scenario], LAMBDA, kg.route_legs(f["route"]))
    sol = _resolu(net, LAMBDA)
    assert (p is None) == (sol is None)                          # explication absente si et seulement si infaisable
    if p is None:
        assert risque_evite(p) is None
        return
    assert p["retenue"]["cost"] == pytest.approx(sol[0], abs=1e-12)
    couts = [a["cost"] for a in p["alternatives"]]
    assert couts == sorted(couts) and all(c >= p["retenue"]["cost"] - 1e-12 for c in couts)
    assert len({tuple(a["legs"]) for a in p["alternatives"]} | {tuple(p["retenue"]["legs"])}) == len(couts) + 1
    ref = p["reference"]
    if ref and ref["faisable"]:
        for k in ("fuel_kg", "time_min", "risk", "comfort_min"):
            assert ref["ecarts"][k] == pytest.approx(p["retenue"][k] - ref[k])
        assert risque_evite(p)["valeur"] == pytest.approx(ref["risk"] - p["retenue"]["risk"])


# --- Calcul avec λ3 = 0 --------------------------------------------------------------------------
@pytest.mark.parametrize("liaison", LIAISONS)
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_risque_a_zero(kg, network, scenario, liaison):
    lam = (0.5625, 0.3125, 0.0, 0.125)                            # proportions du profil Équilibré, λ3 = 0
    f = _vol(kg, scenario, liaison)
    net = network(f["id"])
    sol = _resolu(net, lam)
    if sol is None:
        assert _resolu(net, LAMBDA) is None                       # l'infaisabilité ne dépend pas des poids
        return
    interdits = {(a["leg"], a["level"]) for a in net.blocked}
    assert not interdits & {(a["leg"], a["level"]) for a in sol[1]}
    p = pourquoi(kg, net, T_OF[scenario], lam, kg.route_legs(f["route"]))
    ref = p["reference"]
    if ref and ref.get("contributions"):
        assert ref["contributions"]["risque"] == 0                # le risque ne pèse plus dans l'écart de coût


# --- Conservation des paramètres de l'utilisateur ------------------------------------------------
def test_reglages_conserves_quand_on_change_de_vol():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=180)
    at.query_params["scenario"], at.query_params["vol"] = "NOMINAL", "DTTA-LFPG"
    at.run()
    at.slider(key="w_risk").set_value(0.0)
    at.select_slider(key="sev_max").set_value(4)
    at.toggle(key="tiles").set_value(False)
    at.run()
    reglages = {k: at.session_state[k] for k in ("w_fuel", "w_time", "w_risk", "w_comf", "sev_max", "tiles",
                                                 "profil")}
    assert reglages["profil"] == "Personnalisé" and reglages["w_risk"] == 0.0
    for i, valeur in ((0, "DTTA-LIRF"), (1, "ORAGE"), (2, "A333"), (1, "NUIT")):
        at.sidebar.selectbox[i].set_value(valeur)
        at.run()
        assert not at.exception and not at.error
        assert {k: at.session_state[k] for k in reglages} == reglages
    assert [s.value for s in at.sidebar.selectbox] == ["DTTA-LIRF", "NUIT", "A333"]


# --- Capacités et retards ------------------------------------------------------------------------
@pytest.fixture(scope="module")
def courbes(kg):
    return {s: rt.courbe(kg, traffic.build_options(kg, T_OF[s], 36)[0]) for s in SCENARIOS}


def test_resultats_enregistres_reproductibles(courbes):
    """tests/reference/retards_multivols.csv est retrouvé à l'identique pour le scénario nominal."""
    with open(Path(__file__).resolve().parent / "reference" / "retards_multivols.csv", encoding="utf-8") as f:
        lignes = [l for l in csv.DictReader(f) if l["scenario"] == "NOMINAL"]
    assert len(lignes) == 8
    for l in lignes:
        p = next(x for x in courbes["NOMINAL"] if x["capacite"] == float(l["capacite"]))[l["methode"]]
        for k in ("depart_min", "arrivee_min", "allongement_min"):
            assert round(p[k], 2) == pytest.approx(float(l[k]))


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_deux_retards_coherents(courbes, scenario):
    for p in courbes[scenario]:
        for m in ("optimal", "regle"):
            r = p[m]
            if r is None:
                continue
            assert r["arrivee_min"] == pytest.approx(r["depart_min"] + r["allongement_min"])
            assert r["max_depart_min"] <= r["depart_min"] and r["max_arrivee_min"] <= r["arrivee_min"] + 1e-9
            if p["capacite"] == 1.0:
                assert r["depart_min"] == 0 == r["arrivee_min"]
    dep = [p["regle"]["depart_min"] for p in courbes[scenario] if p["regle"]]
    assert dep == sorted(dep)


@pytest.mark.parametrize("scenario, bloques", [("NOMINAL", 0), ("INFAISABLE", 24), ("NUIT", 24)])
def test_vols_sans_route_ecartes_du_trafic(kg, scenario, bloques):
    options, sans_route = traffic.build_options(kg, T_OF[scenario], 36)
    assert len(sans_route) == bloques and len({o.flight for o in options}) == 36 - bloques


# --- Solutions infaisables dans le tableau de bord -----------------------------------------------
def test_tableau_de_bord_vol_infaisable():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=180)
    at.query_params["scenario"], at.query_params["vol"] = "INFAISABLE", "DTTA-LIRF"
    at.run()
    assert not at.exception and not at.error
    html = " ".join(m.value for m in at.markdown)
    assert "Aucune route possible" in html and "class='kpis" not in html      # pas d'indicateurs inventés
    assert "<span>Risque évité</span>" not in html
    horaires = next(m.value for m in at.markdown if "Prévu" in m.value and "Calculé" in m.value)
    assert horaires.count("–") >= 2                                            # arrivée calculée et retard absents
    assert any("n'ont aucune route dans ce scénario" in i.value for i in at.info)   # onglet Plusieurs vols


# --- Données manquantes --------------------------------------------------------------------------
def test_metar_injoignable(monkeypatch):
    import urllib.request
    from ui import calculs

    def refuse(*a, **k):
        raise OSError("réseau coupé")
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    calculs.live_metar.clear()
    try:
        assert calculs.live_metar(("DTTA", "LIRF")) == {}
    finally:
        calculs.live_metar.clear()


@pytest.mark.parametrize("valeur", [math.nan, ""])
def test_q4_reglement_sans_appareil(valeur):
    from kg import CsvGraph
    g = CsvGraph()
    legs = g.route_legs("REF_DTTA_LFPG")
    g.t_reg.loc[g.t_reg.id == "REG_R_COR", "applies_to"] = valeur
    lignes = g.explain(legs, T_OF["FERMETURE"], "A320")         # ne plante pas
    # Règlement rattaché à aucun appareil : non cité ; la zone garde son nom, comme en Cypher sans APPLIES_TO
    assert [r["reason"] for r in lignes if r["zone"] == "R_COR"] == ["Zone restreinte ouest Corse (simulée)"]
    assert all(r["reason"] for r in lignes)


def test_q1_q3_reglement_sans_appareil():
    """Ancienne limite (xfail jusqu'à la correction de _rules_for) : détail dans test_applies_to.py."""
    from kg import CsvGraph
    g = CsvGraph()
    g.t_reg.loc[g.t_reg.id == "REG_R_COR", "applies_to"] = math.nan
    assert "REG_R_COR" not in {b["regulation"] for b in g.forbidden_bands("A320", T_OF["FERMETURE"])}
    assert g.compatible_airports("A320", T_OF["FERMETURE"])

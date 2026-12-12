"""« Pourquoi cette route ? » (src/explication.py) : chaque explication vient du solveur."""
from pathlib import Path

import networkx as nx
import pytest

from explication import INDICATEURS, compromis, pourquoi, route_de_reference
from kg import scenarios
from model import LAMBDA, evaluate, reference_values, solve_shortest_path, weighted_cost

T_OF = {s["id"]: s["t"] for s in scenarios()}


@pytest.fixture(scope="module")
def expliquer(kg, network):
    """expliquer("SIM102_ORAGE") -> (explication, réseau)."""
    flights = {f["id"]: f for f in kg.flights()}
    cache = {}

    def run(flight_id, lam=LAMBDA, ref_legs=None):
        key = (flight_id, lam, ref_legs)
        if key not in cache:
            f, net = flights[flight_id], network(flight_id)
            legs = kg.route_legs(f["route"]) if ref_legs is None else list(ref_legs)
            cache[key] = (pourquoi(kg, net, T_OF[f["scenario"]], lam, legs), net)
        return cache[key]
    return run


# --- Route retenue et route de référence --------------------------------------------------
@pytest.mark.parametrize("flight", ["SIM101_NOMINAL", "SIM101_ORAGE", "SIM102_ORAGE", "SIM103_FERMETURE",
                                    "SIM102_NUIT"])
def test_route_retenue_identique_au_solveur(expliquer, flight):
    p, net = expliquer(flight)
    w = weighted_cost(LAMBDA, *reference_values(net))
    cout, arcs, _ = solve_shortest_path(net, w)
    attendu = evaluate(net, arcs)
    assert p["retenue"]["legs"] == attendu["legs"] and p["retenue"]["levels"] == attendu["levels"]
    assert p["retenue"]["cost"] == pytest.approx(cout, abs=1e-12)
    assert p["retenue"]["fuel_kg"] == pytest.approx(attendu["fuel_kg"])


@pytest.mark.parametrize("flight", ["SIM101_NOMINAL", "SIM102_NOMINAL", "SIM103_NOMINAL"])
def test_nominal_garde_la_reference(expliquer, flight):
    p, _ = expliquer(flight)
    ref = p["reference"]
    assert ref["faisable"] and ref["meme_route"]
    assert all(abs(ref["ecarts"][k]) < 1e-9 for k, *_ in INDICATEURS)


def test_orage_tunis_rome_chiffres_du_poster(expliquer):
    """Contournement par Palerme : +191 kg, +4,6 min ; risque 0,53 et 16 min de turbulence évités."""
    p, _ = expliquer("SIM102_ORAGE")
    ref = p["reference"]
    assert p["retenue"]["points"] == ["DTTA", "PRS", "LIRF"] and not ref["meme_route"]
    assert ref["ecarts"]["fuel_kg"] == pytest.approx(191, abs=1)
    assert ref["ecarts"]["time_min"] == pytest.approx(4.6, abs=0.06)
    assert ref["ecarts"]["risk"] == pytest.approx(-0.53, abs=0.006)
    assert ref["ecarts"]["comfort_min"] == pytest.approx(-16.0, abs=0.06)


def test_contributions_egales_a_l_ecart_de_cout(expliquer):
    ref = expliquer("SIM102_ORAGE")[0]["reference"]
    assert sum(ref["contributions"].values()) == pytest.approx(ref["ecarts"]["cost"], abs=1e-12)
    assert min(ref["contributions"], key=ref["contributions"].get) == "risque"


def test_reference_interdite_en_fermeture(expliquer):
    ref = expliquer("SIM101_FERMETURE")[0]["reference"]
    assert not ref["faisable"]
    assert [c["id"] for c in ref["causes"]] == ["REG_R_COR"]


# --- Justification : contraintes bloquantes et pénalités ---------------------------------------
def test_orage_bloquante_et_penalite(expliquer):
    j = expliquer("SIM102_ORAGE")[0]["justification"]
    cb = next(b for b in j["bloquantes"] if b["id"] == "W_CB_TYR")
    assert cb["sur_reference"] and cb["effet"].startswith("évitée")
    turb = next(z for z in j["penalites"] if z["zone"] == "W_TURB_TYR")
    assert turb["statut"] == "évitée" and turb["min_retenue"] == 0
    assert turb["min_reference"] == pytest.approx(16.0, abs=0.06)
    assert all(z["severity"] < 3 for z in j["penalites"])        # une pénalité n'est jamais une interdiction


def test_orage_tunis_paris_changement_de_niveau(expliquer):
    j = expliquer("SIM101_ORAGE")[0]["justification"]
    assert [(c["point"], c["de"], c["vers"], c["sens"]) for c in j["changements"]] == [("STP", 340, 320, "descente")]
    jet = next(z for z in j["penalites"] if z["zone"] == "W_JET_FRA")
    assert jet["statut"] == "évitée en altitude"


def test_nuit_contournee_en_altitude(expliquer):
    j = expliquer("SIM102_NUIT")[0]["justification"]
    mil = next(b for b in j["bloquantes"] if b["id"] == "REG_TYR_MIL")
    assert mil["effet"] == "contournée en altitude : CAR-LIRF à FL330"
    assert j["niveaux_exclus"] == [320, 340, 360, 380]             # règle semi-circulaire, vol vers l'est


# --- Alternatives (k plus courts chemins) --------------------------------------------------
@pytest.mark.parametrize("flight", ["SIM101_NOMINAL", "SIM102_ORAGE", "SIM101_FERMETURE", "SIM102_NUIT"])
def test_alternatives_valides(expliquer, flight):
    p, net = expliquer(flight)
    alts = p["alternatives"]
    assert p["alternatives_fiables"] and len(alts) == 3
    permis = {(a["u"], a["v"], a["level"]) for a in net.arcs}
    couts = [a["cost"] for a in alts]
    assert couts == sorted(couts) and couts[0] >= p["retenue"]["cost"]
    cles = {tuple(a["legs"]) for a in alts}
    assert len(cles) == 3 and tuple(p["retenue"]["legs"]) not in cles
    for a in alts:
        assert all((x["u"], x["v"], x["level"]) in permis for x in a["arcs"])   # aucun arc interdit
        assert len(set(a["points"])) == len(a["points"])                         # pas de boucle


def test_alternatives_contre_enumeration_complete(kg, expliquer, network):
    """Tunis-Rome sous orage : on énumère toutes les suites de tronçons et on garde les 4 moins chères."""
    p, net = expliquer("SIM102_ORAGE")
    w = weighted_cost(LAMBDA, *reference_values(net))
    legs = {l["leg"]: l for l in kg.legs_with_weather(T_OF["ORAGE"])}
    g = nx.DiGraph([tuple(a["leg"].split("-")) for a in net.arcs])
    couts = []
    for chemin in nx.all_simple_paths(g, "DTTA", "LIRF", cutoff=5):
        suite = [f"{a}-{b}" for a, b in zip(chemin, chemin[1:])]
        r = route_de_reference(net, suite, legs, w)
        if r["faisable"]:
            couts.append((r["cost"], tuple(suite)))
    meilleures = sorted(couts)[:4]
    assert meilleures[0][1] == tuple(p["retenue"]["legs"])
    assert [c for c, _ in meilleures[1:]] == pytest.approx([a["cost"] for a in p["alternatives"]], abs=1e-12)


def test_compromis_construit_sur_les_ecarts():
    e = dict(distance_nm=-34, time_min=-4.6, fuel_kg=-191, co2_kg=-603, risk=0.53, comfort_min=16.0, cost=0.1)
    assert compromis(e) == ("Gagne : distance −34 NM, durée −4,6 min, carburant −191 kg. "
                            "Coûte : risque météo +0,53, turbulence +16,0 min.")
    pire = dict(e, distance_nm=11, time_min=1.4, fuel_kg=61, co2_kg=193, risk=0, comfort_min=0)
    assert compromis(pire).startswith("Aucun avantage")


# --- Cas limites ---------------------------------------------------------------------------
@pytest.mark.parametrize("flight", ["SIM102_INFAISABLE", "SIM101_NUIT", "SIM103_NUIT"])
def test_vol_infaisable(expliquer, flight):
    assert expliquer(flight)[0] is None


def test_sans_route_de_reference(expliquer):
    p, _ = expliquer("SIM101_NOMINAL", ref_legs=())
    assert p["reference"] is None and p["retenue"]["legs"]


def test_route_de_reference_inconnue(expliquer):
    ref = expliquer("SIM101_NOMINAL", ref_legs=("XXX-YYY",))[0]["reference"]
    assert not ref["faisable"] and ref["causes"] == []


def test_le_reseau_et_les_poids_ne_sont_pas_modifies(kg, network):
    net = network("SIM102_ORAGE")
    avant = (len(net.arcs), len(net.blocked), list(net.levels))
    lam = (0.45, 0.25, 0.20, 0.10)
    pourquoi(kg, net, T_OF["ORAGE"], lam, kg.route_legs("REF_DTTA_LIRF"))
    assert (len(net.arcs), len(net.blocked), list(net.levels)) == avant and lam == LAMBDA


def test_encadre_affiche_dans_l_onglet():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=120)
    at.query_params["scenario"], at.query_params["vol"] = "ORAGE", "DTTA-LIRF"
    at.run()
    assert not at.exception and not at.error
    assert "Pourquoi cette route ?" in [e.label for e in at.expander]


"""Plusieurs vols : retard cumulé au départ (attente au sol) et retard cumulé à l'arrivée, sans mélange."""
from pathlib import Path

import pytest

import retards as rt
import traffic
from kg import scenarios

APP = str(Path(__file__).resolve().parents[1] / "app.py")


@pytest.fixture(scope="module")
def poster(kg):
    """Périmètre du poster : scénario nominal, 36 vols, A320, poids par défaut."""
    t = next(s["t"] for s in scenarios() if s["id"] == "NOMINAL")
    return traffic.build_options(kg, t, 36)[0]


@pytest.fixture(scope="module")
def a60(kg, poster):
    cap = traffic.capacities(kg, 0.6)
    return {nom: rt.retards(plan, poster) for nom, plan in
            (("optimal", traffic.optimize(poster, cap)), ("regle", traffic.first_come(poster, cap)))}


def test_valeurs_du_poster_a_60(a60):
    assert (a60["regle"]["depart_min"], a60["optimal"]["depart_min"]) == (360, 40)
    assert (round(a60["regle"]["arrivee_min"], 1), round(a60["optimal"]["arrivee_min"], 1)) == (382.9, 81.3)


def test_depart_identique_a_traffic_summary(kg, poster):
    cap = traffic.capacities(kg, 0.6)
    for plan in (traffic.optimize(poster, cap), traffic.first_come(poster, cap)):
        k, r = traffic.summary(plan, poster), rt.retards(plan, poster)
        assert (r["depart_min"], r["max_depart_min"]) == (k["delay_min"], k["max_delay_min"])


def test_pas_de_melange(a60):
    for r in a60.values():
        assert r["arrivee_min"] == pytest.approx(r["depart_min"] + r["allongement_min"])
        assert r["allongement_min"] > 0 and r["arrivee_min"] != r["depart_min"]   # à 60 %, des vols sont déroutés
        assert r["depart_min"] % 10 == 0                                         # attente : pas de 10 min


def test_seul_sans_attente(poster):
    assert all(o.delay == 0 for o in rt.seuls(poster).values())


def test_courbe_capacite(kg, poster):
    pts = rt.courbe(kg, poster)
    assert [p["capacite"] for p in pts] == [1.0, 0.8, 0.6, 0.4]
    assert pts[0]["optimal"]["depart_min"] == pts[0]["optimal"]["arrivee_min"] == 0
    for m in ("optimal", "regle"):
        dep = [p[m]["depart_min"] for p in pts]
        assert dep == sorted(dep)                               # moins de capacité, plus d'attente
    assert (pts[2]["regle"]["depart_min"], pts[2]["optimal"]["depart_min"]) == (360, 40)


def test_onglet_plusieurs_vols():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=180)
    at.query_params["scenario"], at.query_params["vol"] = "NOMINAL", "DTTA-LFPG"
    at.run()
    assert not at.exception and not at.error
    html = " ".join(m.value for m in at.markdown)
    assert "Retard cumulé au départ (attente au sol)" in html and "Retard cumulé à l'arrivée" in html
    assert "Retard total" not in html
    assert "360 min" in html and "40 min" in html and "382,9 min" in html and "81,3 min" in html

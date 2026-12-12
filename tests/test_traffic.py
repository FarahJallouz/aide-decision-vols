"""Plusieurs vols : capacités respectées, optimum meilleur que la règle du premier arrivé."""
from datetime import datetime

import pytest

import traffic


@pytest.fixture(scope="module", params=[(1, 1.0), (1, 0.6), (1, 0.4), (2, 0.4), (3, 0.5)],
                ids=lambda p: f"jour{p[0]}-{p[1]:.0%}")
def case(request, kg):
    day, factor = request.param
    options, stuck = traffic.build_options(kg, datetime(2026, 12, day, 8), 36)
    assert not stuck
    return options, traffic.capacities(kg, factor)


def test_un_choix_par_vol_et_capacites_respectees(case):
    options, cap = case
    chosen = traffic.optimize(options, cap)["chosen"]
    assert [o.flight for o in chosen] == list(range(36))
    assert all(n <= cap[zone] for (zone, _), n in traffic.load(chosen).items())


def test_optimum_meilleur_que_premier_arrive(case):
    options, cap = case
    best, rule, bound = traffic.optimize(options, cap), traffic.first_come(options, cap), \
        traffic.optimize(options, cap, integer=False)
    assert bound["value"] - 1e-6 <= best["value"] <= rule["value"] + 1e-9


def test_dualite_avec_les_prix_des_creneaux(case):
    """Dualité forte : somme des u_f (vols) moins prix x capacité (créneaux) = optimum de la relaxation."""
    options, cap = case
    lp = traffic.optimize(options, cap, integer=False)
    cheapest = {}
    for o in options:
        c = o.cost + sum(lp["prices"].get(s, 0) for s in o.uses)
        cheapest[o.flight] = min(c, cheapest.get(o.flight, float("inf")))
    dual = sum(cheapest.values()) - sum(p * cap[z] for (z, _), p in lp["prices"].items())
    assert dual == pytest.approx(lp["value"], abs=1e-6)


def test_sans_contrainte_personne_n_attend(kg):
    options, _ = traffic.build_options(kg, datetime(2026, 12, 1, 8), 12)
    k = traffic.summary(traffic.optimize(options, traffic.capacities(kg)), options)
    assert k["delay_min"] == 0 and k["n_rerouted"] == 0


def test_chiffres_du_poster(kg):
    """36 vols, capacité 60 % : retard au départ (attente au sol) divisé par neuf."""
    options, _ = traffic.build_options(kg, datetime(2026, 12, 1, 8), 36)
    cap = traffic.capacities(kg, 0.6)
    best = traffic.summary(traffic.optimize(options, cap), options)
    rule = traffic.summary(traffic.first_come(options, cap), options)
    assert best["cost_pct"] == pytest.approx(2.50, abs=0.01)
    assert rule["cost_pct"] == pytest.approx(5.60, abs=0.01)
    assert (best["delay_min"], rule["delay_min"]) == (40, 360)

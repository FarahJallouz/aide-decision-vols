"""Chiffres imprimés sur le poster : si le code ou les données changent, ces tests échouent."""
from datetime import datetime

import pytest

from model import (LAMBDA, alternates, cut_certificate, evaluate, max_throughput, reference_values,
                   solve_eps_constraint, solve_shortest_path, weighted_cost)


def solve(network, flight, lam=LAMBDA):
    net = network(flight)
    w = weighted_cost(lam, *reference_values(net))
    return evaluate(net, solve_shortest_path(net, w)[1])


@pytest.mark.parametrize("flight, fuel, minutes", [
    ("SIM101_NOMINAL", 5233, 110.4), ("SIM102_NOMINAL", 2533, 46.2), ("SIM103_NOMINAL", 3949, 79.9)])
def test_nominal(network, flight, fuel, minutes):
    r = solve(network, flight)
    assert r["fuel_kg"] == pytest.approx(fuel, abs=1)
    assert r["time_min"] == pytest.approx(minutes, abs=0.06)


@pytest.mark.parametrize("flight, fuel, minutes", [
    ("SIM101_ORAGE", 197, -1.5), ("SIM101_FERMETURE", 197, 0.4),
    ("SIM102_ORAGE", 191, 4.6), ("SIM103_ORAGE", 142, -1.5)])
def test_ecarts_au_nominal(network, flight, fuel, minutes):
    r, ref = solve(network, flight), solve(network, flight[:6] + "_NOMINAL")
    assert r["fuel_kg"] - ref["fuel_kg"] == pytest.approx(fuel, abs=1)
    assert r["time_min"] - ref["time_min"] == pytest.approx(minutes, abs=0.11)


def test_rome_inaccessible(kg, network):
    cut = cut_certificate(network("SIM102_INFAISABLE"))
    assert cut["n_blocked"] == 70
    best = next(a for a in alternates(kg, "A320", "DTTA", "LIRF", datetime(2026, 12, 4, 8)) if a["ok"])
    assert (best["icao"], best["distance_nm"]) == ("LIRN", 107)


def test_orly_accepte_depuis_rome_refuse_depuis_tunis(kg):
    t = datetime(2026, 12, 5, 21, 30)

    def orly(dep):
        return next(a for a in alternates(kg, "A320", dep, "LFPG", t, dep_delay_min=15) if a["icao"] == "LFPO")
    rome, tunis = orly("LIRF"), orly("DTTA")
    assert rome["ok"] and rome["eta"].strftime("%H:%M") == "23:02"
    assert not tunis["ok"] and tunis["rules"] == ["REG_LFPO_NUIT"]


def test_eps_contrainte_trouve_les_compromis_manques(network):
    """Figure 3 : les deux compromis intermédiaires sont atteints par l'epsilon-contrainte."""
    net = network("SIM101_ORAGE")
    for minutes, fuel in [(0, 5430), (14, 5426), (22, 5382), (36, 5347)]:
        sol = solve_eps_constraint(net, eps=minutes / 60 + 1e-6, bounded="comfort")
        assert sol["fuel_kg"] == pytest.approx(fuel, abs=1)


@pytest.mark.parametrize("risk_weight, overflies", [(0.0, True), (0.05, False)])
def test_seuil_du_poids_du_risque(network, risk_weight, overflies):
    k = (1 - risk_weight) / 0.8        # les trois autres poids gardent leurs proportions
    lam = (0.45 * k, 0.25 * k, risk_weight, 0.10 * k)
    assert (solve(network, "SIM102_ORAGE", lam)["risk"] > 0) == overflies


def test_capacite_nulle_si_infaisable(kg):
    assert max_throughput(kg, "A320", "DTTA", "LIRF", datetime(2026, 12, 4, 8))["value"] == 0

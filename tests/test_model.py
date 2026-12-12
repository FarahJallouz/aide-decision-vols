"""Théorie : les trois méthodes concordent, la dualité tient, les contraintes sont respectées."""
import networkx as nx
import pytest

from model import (LAMBDA, S, T, check_duality, cut_certificate, evaluate, reference_values,
                   solve_eps_constraint, solve_lp, solve_shortest_path, weighted_cost)

FEASIBLE = [f"SIM{n}_{s}" for s in ("NOMINAL", "ORAGE", "FERMETURE") for n in (101, 102, 103)
            ] + ["SIM101_INFAISABLE"]
INFEASIBLE = ["SIM102_INFAISABLE", "SIM103_NUIT"]


def cost(net):
    return weighted_cost(LAMBDA, *reference_values(net))


@pytest.mark.parametrize("flight", FEASIBLE)
def test_trois_methodes_meme_valeur(network, flight):
    net = network(flight)
    w = cost(net)
    dijkstra = solve_shortest_path(net, w)[0]
    assert solve_shortest_path(net, w, "bellman-ford")[0] == pytest.approx(dijkstra, abs=1e-9)
    assert solve_lp(net, w)[0] == pytest.approx(dijkstra, abs=1e-7)


@pytest.mark.parametrize("flight", FEASIBLE)
def test_simplexe_entier(network, flight):
    """Unimodularité totale : le PL donne 0 ou 1 sans variable entière."""
    net = network(flight)
    flows = solve_lp(net, cost(net))[3]
    assert all(min(abs(x), abs(x - 1)) < 1e-7 for x in flows)


@pytest.mark.parametrize("flight", FEASIBLE)
def test_dualite(network, flight):
    net = network(flight)
    d = check_duality(net, cost(net))
    assert d["dual_feasible"] and d["strong_duality"] and d["complementary"]


@pytest.mark.parametrize("flight", FEASIBLE)
def test_chemin_continu_et_autorise(network, flight):
    net = network(flight)
    arcs = solve_shortest_path(net, cost(net))[1]
    assert arcs[0]["u"] == S and arcs[-1]["v"] == T
    assert all(a["v"] == b["u"] for a, b in zip(arcs, arcs[1:]))
    blocked = {(b["leg"], b["level"]) for b in net.blocked}
    assert not blocked & {(a["leg"], a["level"]) for a in arcs}


@pytest.mark.parametrize("flight", FEASIBLE)
def test_regle_semi_circulaire(network, flight):
    """Vers l'est (Tunis-Rome) : niveaux impairs ; vers l'ouest : niveaux pairs."""
    parity = 1 if flight.startswith("SIM102") else 0
    assert all(fl // 10 % 2 == parity for fl in network(flight).levels)


@pytest.mark.parametrize("flight", INFEASIBLE)
def test_vol_infaisable_prouve_par_une_coupe(network, flight):
    """Le chemin existe si l'on rouvre les arcs interdits : c'est bien la coupe qui bloque."""
    net = network(flight)
    cut = cut_certificate(net)
    assert cut and cut["causes"]
    g = nx.DiGraph((a["u"], a["v"]) for a in net.arcs)
    g.add_node(S)
    assert T not in nx.descendants(g, S)
    g.add_edges_from((b["u"], b["v"]) for b in net.blocked)
    assert T in nx.descendants(g, S)


def test_eps_contrainte_respecte_la_borne(network):
    net = network("SIM101_ORAGE")
    sol = solve_eps_constraint(net, eps=15 / 60, bounded="comfort")
    assert sol["comfort_min"] <= 15 + 1e-6 and not sol["fractional"]


def test_retard_calcule_apres_le_vol(network):
    net = network("SIM102_ORAGE")
    r = evaluate(net, solve_shortest_path(net, cost(net))[1], dep_delay_min=15, planned_min=50)
    assert r["delay_min"] == pytest.approx(15 + r["time_min"] - 50)

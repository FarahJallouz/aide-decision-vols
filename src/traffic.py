"""Plusieurs vols qui se partagent la capacité de l'espace aérien (extension).

Chaque vol choisit une route et un retard au départ. Dans chaque secteur, le nombre de vols qui
entrent par demi-heure est limité (capacités lues dans le graphe : requête Q9).

    min  somme des coûts c_fo y_fo             y_fo = 1 si le vol f prend l'option o
    s.c. somme_o y_fo = 1                      un seul choix par vol
         somme des entrées <= capacité         par secteur et par demi-heure
         y_fo binaire

Le coût d'une option est celui du modèle à un vol, avec le retard ajouté à la durée.
SIMULÉ : le trafic (vols réguliers, liaisons à tour de rôle), les secteurs et leurs capacités.

Usage : python src/traffic.py
"""
from collections import defaultdict
from dataclasses import dataclass
from math import floor

import networkx as nx
from ortools.linear_solver import pywraplp

from model import LAMBDA, S, T, build_network, cut_certificate, evaluate, reference_values, to_digraph, weighted_cost

PAIRS = [("DTTA", "LFPG"), ("DTTA", "LIRF"), ("LIRF", "LFPG")]
PERIOD_MIN = 30                                # durée d'une période de comptage
DELAYS = tuple(range(0, 121, 10))              # retards au départ possibles (minutes)


@dataclass
class Option:
    flight: int
    pair: tuple
    delay: int
    cost: float
    fuel_kg: float
    time_min: float
    points: list
    uses: frozenset                            # couples (secteur, période) occupés


def routes(net, lam=LAMBDA, k=5):
    """Les k meilleures routes distinctes : pour chaque nœud n, plus court chemin de s à t par n."""
    f0, t0 = reference_values(net)
    g = to_digraph(net, weighted_cost(lam, f0, t0))
    d_s, p_s = nx.single_source_dijkstra(g, S, weight="w")
    d_t, p_t = nx.single_source_dijkstra(g.reverse(copy=False), T, weight="w")
    best = {}
    for n in g.nodes:
        if n not in d_s or n not in d_t:
            continue
        path = p_s[n] + p_t[n][::-1][1:]
        places = [x[0] for x in path if x not in (S, T)]
        if len(set(places)) < len(places):     # ne repasse pas deux fois au même point
            continue
        arcs = [g[u][v]["arc"] for u, v in zip(path, path[1:])]
        key, cost = tuple(a["leg"] for a in arcs), d_s[n] + d_t[n]
        if key not in best or cost < best[key][0]:
            best[key] = (cost, arcs)
    return sorted(best.values(), key=lambda r: r[0])[:k], t0


def build_options(kg, t, n_flights, window_min=120, ac_type="A320", lam=LAMBDA, k=5):
    """Options de chaque vol. Renvoie (options, vols sans aucune route)."""
    sectors = defaultdict(list)
    for r in kg.sectors():
        sectors[r["leg"]].append(r["zone"])
    plans = {}
    for pair in PAIRS:
        net = build_network(kg, ac_type, *pair, t)
        plans[pair] = None if cut_certificate(net) else (*routes(net, lam, k), net)
    options, stuck = [], []
    for f in range(n_flights):
        pair = PAIRS[f % len(PAIRS)]
        if plans[pair] is None:
            stuck.append((f, pair))
            continue
        found, t0, net = plans[pair]
        for cost, arcs in found:
            r = evaluate(net, arcs)
            # Minute d'entrée dans chaque secteur : le premier tronçon qui le traverse
            entry, clock = {}, 0.0
            for a in arcs:
                for z in sectors[a["leg"]]:
                    entry.setdefault(z, clock)
                clock += a["time"] * 60
            for d in DELAYS:
                start = f * window_min / n_flights + d
                options.append(Option(
                    f, pair, d, cost + lam[1] * (d / 60) / t0, r["fuel_kg"], r["time_min"], r["points"],
                    frozenset((z, int((start + m) // PERIOD_MIN)) for z, m in entry.items())))
    return options, stuck


def capacities(kg, factor=1.0):
    """Nombre maximal d'entrées par secteur et par période. factor < 1 : espace aérien régulé."""
    return {r["zone"]: floor(r["capacity_per_h"] * factor * PERIOD_MIN / 60 + 1e-9) for r in kg.sectors()}


def optimize(options, cap, integer=True):
    """Choix simultané pour tous les vols. Avec integer=False : relaxation linéaire et prix duaux.

    Renvoie None si aucun plan ne respecte les capacités.
    """
    solver = pywraplp.Solver.CreateSolver("SCIP" if integer else "GLOP")
    y = [solver.BoolVar("") if integer else solver.NumVar(0, 1, "") for _ in options]
    by_flight, by_slot = defaultdict(list), defaultdict(list)
    for o, v in zip(options, y):
        by_flight[o.flight].append(v)
        for slot in o.uses:
            by_slot[slot].append(v)
    for vs in by_flight.values():
        solver.Add(sum(vs) == 1)
    limits = {slot: solver.Add(sum(vs) <= cap[slot[0]]) for slot, vs in by_slot.items()}
    solver.Minimize(sum(o.cost * v for o, v in zip(options, y)))
    if solver.Solve() != pywraplp.Solver.OPTIMAL:
        return None
    out = dict(value=solver.Objective().Value())
    if integer:
        out["chosen"] = sorted((o for o, v in zip(options, y) if v.solution_value() > 0.5), key=lambda o: o.flight)
    else:
        out["prices"] = {slot: -c.dual_value() for slot, c in limits.items() if c.dual_value() < -1e-9}
        out["fractional"] = any(1e-6 < v.solution_value() < 1 - 1e-6 for v in y)
    return out


def first_come(options, cap):
    """Règle du premier arrivé, premier servi : chaque vol prend son meilleur choix encore possible."""
    used, chosen = defaultdict(int), []
    by_flight = defaultdict(list)
    for o in options:
        by_flight[o.flight].append(o)
    for f in sorted(by_flight):
        ok = [o for o in by_flight[f] if all(used[s] < cap[s[0]] for s in o.uses)]
        if not ok:
            return None
        o = min(ok, key=lambda o: o.cost)
        chosen.append(o)
        for s in o.uses:
            used[s] += 1
    return dict(value=sum(o.cost for o in chosen), chosen=chosen)


def summary(result, options):
    """Indicateurs d'un plan, comparés au plan où chaque vol serait seul."""
    alone = {}
    for o in options:
        if o.flight not in alone or o.cost < alone[o.flight].cost:
            alone[o.flight] = o
    ch = result["chosen"]
    return dict(extra_fuel_kg=sum(o.fuel_kg - alone[o.flight].fuel_kg for o in ch),
                delay_min=sum(o.delay for o in ch), max_delay_min=max(o.delay for o in ch),
                n_delayed=sum(o.delay > 0 for o in ch),
                n_rerouted=sum(o.points != alone[o.flight].points for o in ch),
                cost_pct=100 * (result["value"] / sum(o.cost for o in alone.values()) - 1))


def load(chosen):
    """Nombre de vols par (secteur, période)."""
    out = defaultdict(int)
    for o in chosen:
        for s in o.uses:
            out[s] += 1
    return dict(out)


def main():
    from kg import open_graph, scenarios
    kg = open_graph()
    print("Source des données :", kg.backend)
    for s in scenarios():
        if s["id"] not in ("NOMINAL", "ORAGE", "FERMETURE"):
            continue
        for n in (24, 36, 48):
            options, _ = build_options(kg, s["t"], n)
            for factor in (1.0, 0.6, 0.5, 0.4, 0.3):
                cap = capacities(kg, factor)
                best, fcfs, lp = optimize(options, cap), first_come(options, cap), optimize(options, cap, False)
                if best is None:
                    print(f"{s['id']:10s} {n} vols, capacité {factor:.0%} : aucun plan (attente max "
                          f"{DELAYS[-1]} min)")
                    continue
                for name, r in (("optimum", best), ("premier arrivé", fcfs)):
                    if r is None:
                        print(f"{s['id']:10s} {n} vols, capacité {factor:.0%} {name:14s} : bloqué")
                        continue
                    k = summary(r, options)
                    print(f"{s['id']:10s} {n} vols, capacité {factor:.0%} {name:14s} : coût +{k['cost_pct']:5.2f} %, "
                          f"{k['extra_fuel_kg']:+5.0f} kg, retard {k['delay_min']:4d} min (max {k['max_delay_min']}), "
                          f"{k['n_delayed']} retardés, {k['n_rerouted']} déroutés")
                print(f"           relaxation {lp['value']:.5f} / entier {best['value']:.5f} ; "
                      f"fractionnaire {lp['fractional']} ; créneaux saturés payants {len(lp['prices'])}")
    kg.close()


if __name__ == "__main__":
    main()

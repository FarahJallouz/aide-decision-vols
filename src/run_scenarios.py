"""Résout tous les vols de démonstration et vérifie la cohérence des trois méthodes.

Usage : python src/run_scenarios.py
"""
from kg import open_graph, scenarios
from model import (LAMBDA, alternates, build_network, check_duality, cut_certificate, evaluate, pareto_front,
                   reference_values, solve_lp, solve_shortest_path, weighted_cost)


def main():
    kg = open_graph()
    print("Source des données :", kg.backend)
    t_of = {s["id"]: s["t"] for s in scenarios()}
    print(f"\n{'vol':18s} {'route':34s} {'niveaux':20s} {'carb.kg':>8s} {'min':>6s} "
          f"{'risque':>6s} {'CO2 kg':>7s} {'retard':>6s} {'Pareto':>6s}  contrôles")
    for f in kg.flights():
        t = t_of[f["scenario"]]
        net = build_network(kg, f["aircraft"], f["dep"], f["arr"], t, dep_delay_min=f["dep_delay_min"])
        cut = cut_certificate(net)
        if cut:
            causes = ", ".join(f"{c['id']} ({c['n_arcs']} arcs)" for c in cut["causes"])
            found = alternates(kg, f["aircraft"], f["dep"], f["arr"], t, dep_delay_min=f["dep_delay_min"])
            alt = [a["icao"] for a in found if a["ok"]]
            print(f"{f['id']:18s} INFAISABLE : coupe de {cut['n_blocked']} arcs, causes : {causes} ; "
                  f"dégagements atteignables : {alt}")
            continue
        f0, t0 = reference_values(net)
        w = weighted_cost(LAMBDA, f0, t0)
        planned = (f["sta"] - f["std"]).total_seconds() / 60
        c_dij, arcs, _ = solve_shortest_path(net, w, "dijkstra")
        c_bf, _, _ = solve_shortest_path(net, w, "bellman-ford")
        c_lp, arcs_lp, _, flows = solve_lp(net, w)
        dual = check_duality(net, w)
        # Les trois méthodes doivent donner la même valeur ; le PL doit être entier.
        same = abs(c_dij - c_bf) < 1e-9 and abs(c_dij - c_lp) < 1e-7
        integral = all(min(abs(x), abs(x - 1)) < 1e-7 for x in flows)
        checks = (f"3 méthodes={'OK' if same else 'ECART'} entier={'OK' if integral else 'NON'} "
                  f"dualité={'OK' if dual['strong_duality'] and dual['dual_feasible'] and dual['complementary'] else 'NON'}")
        r = evaluate(net, arcs, f["dep_delay_min"], planned)
        front = pareto_front(net, step=0.1)
        lv = "/".join(str(x) for x in r["levels"])
        print(f"{f['id']:18s} {'>'.join(r['points']):34s} {lv:20s} {r['fuel_kg']:8.0f} "
              f"{r['time_min']:6.1f} {r['risk']:6.2f} {r['co2_kg']:7.0f} {r['delay_min']:6.1f} "
              f"{len(front):6d}  {checks}")
    kg.close()


if __name__ == "__main__":
    main()

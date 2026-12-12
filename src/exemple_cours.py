"""Exemple miniature à refaire à la main : le même modèle que le projet, sur 5 nœuds.

Il sert à maîtriser le lien entre les notions du cours :
  Dijkstra  <->  programme linéaire de flot (simplexe)  <->  dual et complémentarité.
Usage : python src/exemple_cours.py
"""
import networkx as nx
from ortools.linear_solver import pywraplp

# Réseau : s = départ, t = arrivée, A, B, C = points de passage. Coût = carburant (centaines de kg).
ARCS = {("s", "A"): 4, ("s", "B"): 2, ("B", "A"): 1, ("A", "C"): 5, ("B", "C"): 9,
        ("A", "t"): 10, ("C", "t"): 3}
NODES = ["s", "A", "B", "C", "t"]


def dijkstra_table(arcs):
    """Dijkstra pas à pas : affiche le sommet fixé et les distances provisoires."""
    dist = {n: float("inf") for n in NODES}
    pred, done = {}, []
    dist["s"] = 0
    print("  fixé  | " + " | ".join(f"d[{n}]" for n in NODES))
    while len(done) < len(NODES):
        u = min((n for n in NODES if n not in done), key=lambda n: dist[n])
        if dist[u] == float("inf"):
            break
        done.append(u)
        for (a, b), c in arcs.items():        # relâchement des arcs sortants de u
            if a == u and dist[u] + c < dist[b]:
                dist[b], pred[b] = dist[u] + c, u
        print(f"  {u:5s} | " + " | ".join(f"{dist[n]:4.0f}" if dist[n] < 1e9 else "   ∞" for n in NODES))
    return dist, pred


def path_to(pred, node="t"):
    path = [node]
    while path[-1] in pred:
        path.append(pred[path[-1]])
    return path[::-1]


def solve_lp(arcs):
    """PL de flot résolu par le simplexe (GLOP). Renvoie valeur, flots, variables duales."""
    solver = pywraplp.Solver.CreateSolver("GLOP")
    x = {a: solver.NumVar(0, solver.infinity(), f"x_{a[0]}{a[1]}") for a in arcs}
    cons = {}
    for n in NODES:
        b = 1 if n == "s" else (-1 if n == "t" else 0)
        cons[n] = solver.Add(sum(x[a] for a in arcs if a[0] == n)
                             - sum(x[a] for a in arcs if a[1] == n) == b)
    solver.Minimize(sum(c * x[a] for a, c in arcs.items()))
    if solver.Solve() != pywraplp.Solver.OPTIMAL:
        return None
    return solver.Objective().Value(), {a: v.solution_value() for a, v in x.items()}


def study(title, arcs):
    print(f"\n=== {title} ===")
    print("Programme linéaire :")
    print("  min  " + " + ".join(f"{c}·x_{a}{b}" for (a, b), c in arcs.items()))
    for n in NODES:
        out = " + ".join(f"x_{a}{b}" for a, b in arcs if a == n) or "0"
        inn = " − ".join(f"x_{a}{b}" for a, b in arcs if b == n)
        rhs = 1 if n == "s" else (-1 if n == "t" else 0)
        print(f"  nœud {n} : {out}{' − ' + inn if inn else ''} = {rhs}")
    print("  x ≥ 0\n\nDijkstra :")
    dist, pred = dijkstra_table(arcs)
    if dist["t"] == float("inf"):
        reached = [n for n in NODES if dist[n] < float("inf")]
        print(f"\n  t est inatteignable. Ensemble atteint R = {reached} : aucun arc ne sort de R,")
        print("  donc le PL est infaisable (coupe vide = certificat d'infaisabilité).")
        print("  Simplexe :", "infaisable" if solve_lp(arcs) is None else "ERREUR")
        return None
    path = path_to(pred)
    print(f"\n  Plus court chemin : {' → '.join(path)}, coût {dist['t']:.0f}")
    value, flows = solve_lp(arcs)
    used = [f"x_{a}{b} = {v:.0f}" for (a, b), v in flows.items() if v > 1e-9]
    print(f"\nSimplexe : valeur {value:.0f} ; variables non nulles : {', '.join(used)}")
    print("  La solution est entière sans l'avoir imposé (matrice totalement unimodulaire).")
    print("\nDual : max π_t − π_s  sous  π_v − π_u ≤ c_uv. Solution duale : π = distances de Dijkstra.")
    print(f"  π = {{{', '.join(f'{n}: {dist[n]:.0f}' for n in NODES)}}}  →  π_t − π_s = {dist['t'] - dist['s']:.0f}"
          f" = valeur du primal (dualité forte)")
    print("  arc     coût  π_v − π_u  écart  flot")
    for (a, b), c in arcs.items():
        gap = c - (dist[b] - dist[a])
        note = "saturée, arc emprunté" if flows[(a, b)] > 0.5 else ("saturée" if gap == 0 else "")
        print(f"  {a} → {b}   {c:4.0f}  {dist[b] - dist[a]:9.0f}  {gap:5.0f}  {flows[(a, b)]:4.0f}  {note}")
    print("  Complémentarité : tout arc emprunté a un écart nul ; un arc d'écart positif n'est pas emprunté.")
    # Contrôle indépendant avec NetworkX
    g = nx.DiGraph()
    g.add_weighted_edges_from((a, b, c) for (a, b), c in arcs.items())
    assert abs(nx.dijkstra_path_length(g, "s", "t") - value) < 1e-9
    return value


if __name__ == "__main__":
    v0 = study("Cas nominal", ARCS)
    closed = {a: c for a, c in ARCS.items() if a != ("A", "C")}
    v1 = study("Zone fermée : l'arc A → C est interdit", closed)
    print(f"\nCoût de la fermeture = {v1:.0f} − {v0:.0f} = {v1 - v0:.0f} (variation de la valeur optimale).")
    study("Fermeture totale : A → C, B → C et A → t interdits",
          {a: c for a, c in ARCS.items() if a not in (("A", "C"), ("B", "C"), ("A", "t"))})

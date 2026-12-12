"""Vérifie que chaque requête Cypher renvoie le même résultat que la référence pandas (CSV).

Usage : python src/test_queries.py   (Neo4j démarré et chargé, fichier .env rempli)
"""
import math
from datetime import timedelta

from kg import CsvGraph, open_graph, scenarios


def norm(x):
    """Met les résultats sous une forme comparable (arrondis, ordre, NaN -> None)."""
    if hasattr(x, "item"):
        x = x.item()
    if isinstance(x, float):
        return None if math.isnan(x) else round(x, 6)
    if isinstance(x, dict):
        return {k: norm(v) for k, v in sorted(x.items())}
    if isinstance(x, (list, tuple)):
        return sorted((norm(v) for v in x), key=str)
    return x


def main():
    neo, ref = open_graph(), CsvGraph()
    assert neo.backend == "Neo4j", "Neo4j n'est pas configuré (fichier .env)"
    failures = 0

    def check(name, a, b):
        nonlocal failures
        ok = norm(a) == norm(b)
        failures += not ok
        print(f"{name:42s} {'OK' if ok else 'ECART'}  ({len(a)} lignes)")

    check("aéroports", neo.airports(), ref.airports())
    check("points de passage", neo.waypoints(), ref.waypoints())
    check("vols", neo.flights(), ref.flights())
    for ac in ("A320", "A333"):
        check(f"appareil {ac}", [neo.aircraft(ac)], [ref.aircraft(ac)])
    for s in scenarios():
        t, sid = s["t"], s["id"]
        for ac in ("A320", "A333"):
            check(f"{sid} Q1 aéroports compatibles {ac}",
                  neo.compatible_airports(ac, t), ref.compatible_airports(ac, t))
        check(f"{sid} Q2 tronçons et météo", neo.legs_with_weather(t), ref.legs_with_weather(t))
        check(f"{sid} Q3 bandes interdites",
              neo.forbidden_bands("A320", t), ref.forbidden_bands("A320", t))
        check(f"{sid} règles générales", neo.general_rules("A320", t), ref.general_rules("A320", t))
        check(f"{sid} Q5 zones de la route",
              neo.route_zones("REF_DTTA_LFPG", t), ref.route_zones("REF_DTTA_LFPG", t))
        check(f"{sid} zones actives", neo.zones(t), ref.zones(t))
    check("Q9 secteurs et capacités", neo.sectors(), ref.sectors())
    legs = ["ALG-STP", "CAR-LIRF", "GVA-LFPG"]
    check("Q4 explication d'alerte", neo.explain(legs), ref.explain(legs))
    for s in scenarios():                        # Q4 avec le filtre de validité à l'instant du scénario
        check(f"{s['id']} Q4 explication d'alerte à t", neo.explain(legs, s["t"]), ref.explain(legs, s["t"]))
        for ac in ("A320", "A333"):              # Q4 filtrée aussi par appareil
            check(f"{s['id']} Q4 explication d'alerte à t {ac}",
                  neo.explain(legs, s["t"], ac), ref.explain(legs, s["t"], ac))
    t_of = {s["id"]: s["t"] for s in scenarios()}
    for f in neo.flights():                      # sous-graphe affiché dans le tableau de bord
        extra = neo.route_legs(f["route"]) + ["DTTA-PRS", "PRS-LIRF", "CAR-BTA"]
        check(f"sous-graphe {f['id']}", neo.flight_subgraph(f["id"], "A320", t_of[f["scenario"]], extra),
              ref.flight_subgraph(f["id"], "A320", t_of[f["scenario"]], extra))
    codes = [a["icao"] for a in ref.airports()]
    for s in scenarios():                        # requêtes de déduction
        t, sid = s["t"], s["id"]
        for ac in ("A320", "A333"):
            check(f"{sid} Q8 impact des règlements {ac}", neo.rule_impact(ac, t), ref.rule_impact(ac, t))
            for h in (0, 1.9, 2.1):              # avant et après le début du couvre-feu
                when = [(c, t + timedelta(hours=h)) for c in codes]
                check(f"{sid} Q6 aéroports {ac} +{h} h", neo.airport_status(ac, when), ref.airport_status(ac, when))
    for f in neo.flights():
        args = (f["id"], "A320", t_of[f["scenario"]], [320, 330, 340, 350, 360, 370, 380, 390])
        check(f"Q7 niveaux {f['id']}", neo.level_compliance(*args), ref.level_compliance(*args))
    neo.close()
    print("\nTout concorde." if failures == 0 else f"\n{failures} écart(s).")


if __name__ == "__main__":
    main()

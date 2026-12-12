"""Accès aux données et appels au modèle, mis en cache. Aucune formule ici : tout vient de src/."""
import urllib.request
from itertools import islice

import networkx as nx
import pandas as pd
import streamlit as st

import kg as kgmod
from geo import distance_nm
from kg import open_graph, scenarios
from model import (LAMBDA, alternates, build_network, check_duality, cut_certificate, detour_costs, dominates, evaluate,
                   max_throughput, pareto_front, reference_values, solve_eps_constraint, solve_shortest_path,
                   to_digraph, weighted_cost)


@st.cache_resource(show_spinner="Ouverture du graphe de connaissances…")
def graph():
    try:
        return open_graph()
    except Exception as exc:  # Neo4j configuré mais injoignable : on bascule sur les CSV
        g = kgmod.CsvGraph()
        g.backend = f"CSV (Neo4j injoignable : {type(exc).__name__})"
        return g


@st.cache_data(show_spinner="Lecture du graphe de connaissances…")
def static_data():
    kg = graph()
    return kg.airports(), kg.waypoints(), kg.flights(), scenarios()


@st.cache_data(show_spinner="Lecture des tronçons et de la météo…")
def legs_at(t):
    return graph().legs_with_weather(t)


def time_of(scenario_id):
    return next(s["t"] for s in scenarios() if s["id"] == scenario_id)


@st.cache_data(show_spinner="Calcul de la route optimale…")
def solve(ac_type, dep, arr, scenario_id, lam, sev_max, dep_delay, planned):
    """Construit le réseau du vol et le résout. Renvoie un dictionnaire de résultats."""
    kg, t = graph(), time_of(scenario_id)
    net = build_network(kg, ac_type, dep, arr, t, sev_max, dep_delay)
    out = dict(n_nodes=len(net.nodes), n_arcs=len(net.arcs), n_blocked=len(net.blocked),
               levels=net.levels, rules=net.rules, aircraft=net.aircraft,
               zones=kg.zones(t), bands=kg.forbidden_bands(ac_type, t),
               compatible=kg.compatible_airports(ac_type, t),
               # zones et règlements qui interdisent au moins un arc de ce vol
               blocked_ids=sorted({x for b in net.blocked for r in b["reasons"] for x in (r["id"], r["zone"])}))
    cut = cut_certificate(net)
    if cut:
        out.update(feasible=False, cut=dict(n_blocked=cut["n_blocked"], causes=[
            dict(id=c["id"], kind=c["kind"], text=c["text"], n_arcs=c["n_arcs"])
            for c in cut["causes"]]))
        # Dégagements : aéroports compatibles encore atteignables
        out["alternates"] = alternates(kg, ac_type, dep, arr, t, sev_max, dep_delay)
        return out
    f0, t0 = reference_values(net)
    w = weighted_cost(lam, f0, t0)
    cost, arcs, _ = solve_shortest_path(net, w)
    res = evaluate(net, arcs, dep_delay, planned)
    weather = {l["leg"]: l["weather"] for l in legs_at(t)}
    res["weather"] = sorted({z["zone"] for a in arcs for z in weather[a["leg"]]
                             if z["fl_base"] <= a["level"] <= z["fl_top"]})
    # Durée et carburant de chaque tronçon, tels que le modèle les a calculés (plan de vol)
    res["steps"] = [dict(leg=a["leg"], level=a["level"], time_min=a["time"] * 60, fuel_kg=a["fuel"]) for a in arcs]
    front = pareto_front(net, step=0.1, dep_delay_min=dep_delay, planned_min=planned)
    for s in front:
        s.pop("arcs")
    out.update(feasible=True, result=res, cost=cost, front=front,
               duality=check_duality(net, w), detours=detour_costs(net, w))
    return out


@st.cache_data(show_spinner=False)
def allongements():
    """Longueur des routes nominales de l'A320, comparée au trajet direct (orthodromie)."""
    airports, _, flights, _ = static_data()
    pos = {a["icao"]: (a["lat"], a["lon"]) for a in airports}
    dist = {l["leg"]: l["distance_nm"] for l in legs_at(time_of("NOMINAL"))}
    sortie = []
    for f in flights:
        if f["scenario"] != "NOMINAL":
            continue
        net = build_network(graph(), "A320", f["dep"], f["arr"], time_of("NOMINAL"))
        _, arcs, _ = solve_shortest_path(net, weighted_cost(LAMBDA, *reference_values(net)))
        longueur = sum(dist[a["leg"]] for a in arcs)
        direct = distance_nm(*pos[f["dep"]], *pos[f["arr"]])
        sortie.append(dict(dep=f["dep"], arr=f["arr"], direct=direct, route=longueur,
                           pct=(longueur / direct - 1) * 100))
    return sortie


def _cle(s):
    return tuple(s["legs"]), tuple(s["levels"])


def _chemin(flows):
    """Remet dans l'ordre les arcs renvoyés par l'ε-contrainte."""
    suivant, chemin, u = {a["u"]: a for a, _ in flows}, [], "s"
    while u != "t":
        chemin.append(suivant[u])
        u = suivant[u]["v"]
    return chemin


@st.cache_data(show_spinner="Recherche des autres compromis…")
def compromis(ac_type, dep, arr, scenario_id, sev_max, dep_delay, lam, front):
    """Complète le front pour l'affichage, avec les fonctions existantes du modèle.

    Renvoie (solutions non dominées vues seulement par l'ε-contrainte, autres routes voisines).
    """
    net = build_network(graph(), ac_type, dep, arr, time_of(scenario_id), sev_max, dep_delay)
    trouvees = {}
    for borne, cle, echelle in (("risk", "risk", 1), ("comfort", "comfort_min", 60), ("time", "time_min", 60)):
        vals = [s[cle] / echelle for s in front]
        if max(vals) - min(vals) < 1e-9:
            continue                                  # critère constant : rien à balayer
        for k in range(8):
            r = solve_eps_constraint(net, min(vals) + (max(vals) - min(vals)) * k / 7 + 1e-6, "fuel", borne)
            if r:
                s = evaluate(net, _chemin(r["flows"]), dep_delay)
                trouvees[_cle(s)] = s
    g = to_digraph(net, weighted_cost(lam, *reference_values(net)))
    voisines = {}
    for p in islice(nx.shortest_simple_paths(g, "s", "t", weight="w"), 40):
        s = evaluate(net, [g[a][b]["arc"] for a, b in zip(p, p[1:])], dep_delay)
        voisines[_cle(s)] = s
    connues = {_cle(s) for s in front}
    tout = list(front) + list(trouvees.values()) + list(voisines.values())
    eps = {k: s for k, s in trouvees.items() if k not in connues and not any(dominates(o, s) for o in tout)}
    autres = [s for k, s in voisines.items() if k not in connues and k not in eps]
    return list(eps.values()), autres


@st.cache_data(show_spinner="Résolution de l’ε-contrainte…")
def eps_demo(ac_type, dep, arr, scenario_id, sev_max, eps):
    """Extension epsilon-contrainte : relaxation linéaire contre variables binaires."""
    net = build_network(graph(), ac_type, dep, arr, time_of(scenario_id), sev_max)
    rows = []
    for integer in (False, True):
        name = "Variables binaires" if integer else "Relaxation linéaire"
        r = solve_eps_constraint(net, eps, integer=integer)
        if r is None:
            rows.append({"Modèle": name, "Solution": "aucune"})
            continue
        rows.append({"Modèle": name, "Carburant (kg)": round(r["fuel_kg"]),
                     "Durée (min)": round(r["time_min"], 1), "Risque": round(r["risk"], 2),
                     "Solution": "fractionnaire" if r["fractional"] else "entière",
                     "Arcs empruntés": " + ".join(f"{f:.0%} {a['leg']} FL{a['level']}"
                                                  for a, f in r["flows"])})
    return pd.DataFrame(rows)


@st.cache_data(show_spinner="Calcul du flot maximum…")
def capacity(ac_type, dep, arr, scenario_id):
    """Extension flot maximum : débit maximal de vols par heure et zones goulots."""
    return max_throughput(graph(), ac_type, dep, arr, time_of(scenario_id))


@st.cache_data(ttl=600, show_spinner="Interrogation du service METAR…")
def live_metar(icaos):
    """METAR réels en direct (aviationweather.gov). Renvoie {} si le service est injoignable."""
    url = "https://aviationweather.gov/api/data/metar?format=raw&ids=" + ",".join(icaos)
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            lines = r.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return {}
    return {i: next((l for l in lines if i in l.split()[:2]), None) for i in icaos}


@st.cache_data(show_spinner="Lecture du sous-graphe…")
def flight_subgraph(flight_id, ac_type, scenario_id, legs):
    return graph().flight_subgraph(flight_id, ac_type, time_of(scenario_id), list(legs))


@st.cache_data(show_spinner="Vérification de l’aéroport…")
def airport_status(ac_type, icao, when):
    """Requête Q6 : l'aéroport est-il utilisable à cette heure ?"""
    return graph().airport_status(ac_type, [(icao, when)])[0]


@st.cache_data(show_spinner="Vérification des niveaux…")
def level_compliance(flight_id, ac_type, scenario_id, levels):
    """Requête Q7 : niveaux conformes sur la route de référence."""
    return graph().level_compliance(flight_id, ac_type, time_of(scenario_id), levels)


@st.cache_data(show_spinner="Déductions à partir du graphe…")
def deductions(ac_type, dep, arr, scenario_id, sev_max, dep_delay):
    """Portée des règlements (Q8) et aéroports de dégagement (Q6)."""
    kg, t = graph(), time_of(scenario_id)
    return kg.rule_impact(ac_type, t), alternates(kg, ac_type, dep, arr, t, sev_max, dep_delay)

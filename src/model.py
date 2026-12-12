"""Modèle de choix de route et de niveau de vol.

Graphe : un nœud par couple (point de passage, niveau de vol), plus la source 's' (aéroport
de départ) et le puits 't' (aéroport d'arrivée). Chaque arc porte trois coûts : carburant
(kg), durée (h) et risque météo (h pondérées par la sévérité).

Résolution du même problème par trois méthodes du cours :
  - Dijkstra et Bellman-Ford (plus court chemin, NetworkX) ;
  - programme linéaire de flot (simplexe, OR-Tools GLOP).
"""
from dataclasses import dataclass, field
from datetime import timedelta
from math import cos, radians

import networkx as nx
from ortools.linear_solver import pywraplp

from geo import bearing_deg, distance_nm, point_in_polygon

LAMBDA = (0.45, 0.25, 0.20, 0.10)  # poids par défaut : carburant, durée, risque, confort
CO2_PER_KG_FUEL = 3.16   # kg de CO2 par kg de kérosène (méthodologie OACI)
S, T = "s", "t"


@dataclass
class Network:
    dep: str
    arr: str
    aircraft: dict
    levels: list                      # niveaux autorisés pour ce vol
    arcs: list = field(default_factory=list)     # arcs autorisés
    blocked: list = field(default_factory=list)  # arcs interdits, avec leurs motifs
    rules: list = field(default_factory=list)    # règles générales appliquées

    @property
    def nodes(self):
        return sorted({a["u"] for a in self.arcs} | {a["v"] for a in self.arcs} | {S, T}, key=str)


# ----------------------------------------------------------------------------
# 1. Construction du réseau à partir du graphe de connaissances
# ----------------------------------------------------------------------------
def build_network(kg, ac_type, dep, arr, t, sev_max=3, dep_delay_min=0):
    """Interroge le graphe de connaissances et construit le réseau du vol dep -> arr.

    sev_max : une zone météo de sévérité >= sev_max est infranchissable (contrainte dure) ;
              en dessous, elle ajoute seulement du risque (coût).
    Un aéroport fermé par un règlement (requête Q6) interdit les arcs qui en partent ou y arrivent :
    le départ est testé à l'heure de départ, l'arrivée à une heure estimée en ligne directe.
    """
    ac = kg.aircraft(ac_type)
    airports = {a["icao"]: a for a in kg.airports()}
    rules = kg.general_rules(ac_type, t)

    # Niveaux autorisés : plafond de l'appareil, puis règle semi-circulaire si elle s'applique.
    perf = {fl: (tas, flow) for fl, tas, flow in zip(ac["levels"], ac["tas_kt"], ac["fuel_flow_kgh"])}
    levels = [fl for fl in ac["levels"] if fl <= ac["ceiling_fl"]]
    if any(r["kind"] == "SEMICIRCULAIRE" for r in rules):
        track = bearing_deg(airports[dep]["lat"], airports[dep]["lon"],
                            airports[arr]["lat"], airports[arr]["lon"])
        odd = track < 180  # vers l'est : niveaux impairs (FL330, FL350...)
        levels = [fl for fl in levels if (fl // 10) % 2 == (1 if odd else 0)]

    bands = {}
    for b in kg.forbidden_bands(ac_type, t):
        bands.setdefault(b["leg"], []).append(b)

    # Aéroports fermés : mêmes arcs interdits que pour une zone, avec le règlement comme motif
    takeoff = t + timedelta(minutes=dep_delay_min)
    direct = distance_nm(airports[dep]["lat"], airports[dep]["lon"], airports[arr]["lat"], airports[arr]["lon"])
    landing = takeoff + timedelta(hours=direct / max(ac["tas_kt"]))
    closed = {s["icao"]: [dict(kind="Regulation", id=i, zone=s["icao"], text=x)
                          for i, x in zip(s["closed_by"], s["reasons"])]
              for s in kg.airport_status(ac_type, [(dep, takeoff), (arr, landing)])}

    net = Network(dep, arr, ac, levels, rules=rules)
    kappa = ac["climb_penalty_kg"]  # surcoût carburant pour monter de 2 000 ft

    for leg in kg.legs_with_weather(t):
        u, v = leg["src"], leg["dst"]
        # Les autres aéroports ne sont pas des points de transit ; pas de retour au départ.
        if (u in airports and u != dep) or (v in airports and v != arr) or v == dep or u == arr:
            continue
        for fl in levels:
            reasons = [dict(kind="Regulation", id=b["regulation"], zone=b["zone"], text=b["text"])
                       for b in bands.get(leg["leg"], []) if b["fl_min"] <= fl <= b["fl_max"]]
            if u == dep:
                reasons += closed[dep]
            if v == arr:
                reasons += closed[arr]
            active = [w for w in leg["weather"] if w["fl_base"] <= fl <= w["fl_top"]]
            reasons += [dict(kind="WeatherZone", id=w["zone"], zone=w["zone"], text=w["phenomenon"])
                        for w in active if w["severity"] >= sev_max]

            tas, flow = perf[fl]
            # Vent : composante arrière = -V * cos(direction d'où vient le vent - cap)
            tail = sum(-w["wind_kt"] * cos(radians(w["wind_dir_deg"] - leg["bearing_deg"]))
                       * w["fraction"] for w in active)
            time_h = leg["distance_nm"] / (tas + tail)
            base = dict(leg=leg["leg"], level=fl, time=time_h, fuel=flow * time_h,
                        # Sévérité 1 : inconfort seul ; 2 : inconfort et risque ; 3 : infranchissable par défaut
                        risk=sum(w["severity"] * w["fraction"] for w in active if w["severity"] >= 2) * time_h,
                        comfort=min(1, sum(w["fraction"] for w in active if w["severity"] >= 1)) * time_h)

            if u == dep:      # montée initiale : surcoût proportionnel à l'altitude visée
                ends = [(S, (v, fl) if v != arr else T, kappa * fl * 100 / 2000)]
            else:             # arrivée au point u au niveau fl0, tronçon volé au niveau fl
                k = levels.index(fl)
                ends = [((u, levels[j]), (v, fl) if v != arr else T, kappa * max(0, k - j))
                        for j in (k - 1, k, k + 1) if 0 <= j < len(levels)]
            for a, b, extra in ends:
                arc = dict(base, u=a, v=b, fuel=base["fuel"] + extra)
                if reasons:
                    net.blocked.append(dict(arc, reasons=reasons))
                else:
                    net.arcs.append(arc)
    return net


# ----------------------------------------------------------------------------
# 2. Coûts, évaluation d'un chemin
# ----------------------------------------------------------------------------
def to_digraph(net, weight):
    """Graphe NetworkX ; `weight` est une fonction arc -> coût."""
    g = nx.DiGraph()
    g.add_nodes_from([S, T])
    for a in net.arcs:
        w = weight(a)
        # Arcs parallèles (même extrémités, niveaux différents) : on garde le moins cher.
        if not g.has_edge(a["u"], a["v"]) or w < g[a["u"]][a["v"]]["w"]:
            g.add_edge(a["u"], a["v"], w=w, arc=a)
    return g


def reference_values(net):
    """Valeurs de normalisation : F0 = carburant minimal, T0 = durée minimale."""
    f0 = nx.dijkstra_path_length(to_digraph(net, lambda a: a["fuel"]), S, T, weight="w")
    t0 = nx.dijkstra_path_length(to_digraph(net, lambda a: a["time"]), S, T, weight="w")
    return f0, t0


def weighted_cost(lam, f0, t0):
    """Coût scalaire c_a = l1*f/F0 + l2*t/T0 + l3*r/T0 + l4*q/T0 (sans dimension)."""
    l1, l2, l3, l4 = lam
    return lambda a: (l1 * a["fuel"] / f0 + l2 * a["time"] / t0
                      + l3 * a["risk"] / t0 + l4 * a["comfort"] / t0)


def evaluate(net, arcs, dep_delay_min=0, planned_min=None):
    """Indicateurs d'un chemin (liste d'arcs)."""
    fuel = sum(a["fuel"] for a in arcs)
    time_h = sum(a["time"] for a in arcs)
    ac = net.aircraft
    # Réserve (hypothèse simple) : 5 % du carburant d'étape + 30 min d'attente.
    reserve = 0.05 * fuel + 0.5 * max(ac["fuel_flow_kgh"])
    out = dict(
        fuel_kg=fuel, time_min=time_h * 60, risk=sum(a["risk"] for a in arcs),
        comfort_min=sum(a["comfort"] for a in arcs) * 60,   # minutes passées en turbulence
        co2_kg=CO2_PER_KG_FUEL * fuel, reserve_kg=reserve,
        fuel_ok=fuel + reserve <= ac["fuel_capacity_kg"],
        legs=[a["leg"] for a in arcs], levels=[a["level"] for a in arcs],
        points=[net.dep] + [a["leg"].split("-")[1] for a in arcs],
    )
    if planned_min is not None:  # retard à l'arrivée, calculé après résolution
        out["delay_min"] = max(0.0, dep_delay_min + out["time_min"] - planned_min)
    return out


# ----------------------------------------------------------------------------
# 3. Faisabilité : parcours en profondeur et coupe (certificat d'infaisabilité)
# ----------------------------------------------------------------------------
def reachable(net):
    """Ensemble des nœuds atteignables depuis s (parcours en profondeur itératif)."""
    succ = {}
    for a in net.arcs:
        succ.setdefault(a["u"], []).append(a["v"])
    seen, stack = {S}, [S]
    while stack:
        u = stack.pop()
        for v in succ.get(u, []):
            if v not in seen:
                seen.add(v)
                stack.append(v)
    return seen


def cut_certificate(net):
    """Si t est inatteignable, renvoie la coupe qui le prouve.

    Soit R l'ensemble atteignable depuis s. Tout arc sortant de R est interdit : aucun flot
    ne peut passer de s à t (c'est l'alternative du lemme de Farkas pour ce PL). Les motifs
    de ces arcs sont les zones et règles responsables. Renvoie None si le vol est faisable.
    """
    r = reachable(net)
    if T in r:
        return None
    crossing = [b for b in net.blocked if b["u"] in r and b["v"] not in r]
    causes = {}
    for b in crossing:
        for reason in b["reasons"]:
            c = causes.setdefault(reason["id"], dict(reason, n_arcs=0, legs=set()))
            c["n_arcs"] += 1
            c["legs"].add(b["leg"])
    return dict(reached=r, n_blocked=len(crossing),
                causes=sorted(causes.values(), key=lambda c: -c["n_arcs"]))


# ----------------------------------------------------------------------------
# 4. Résolution : Dijkstra, Bellman-Ford, programme linéaire
# ----------------------------------------------------------------------------
def solve_shortest_path(net, weight, method="dijkstra"):
    """Plus court chemin de s à t. Renvoie (coût, arcs, distances depuis s)."""
    g = to_digraph(net, weight)
    if method == "dijkstra":
        dist, paths = nx.single_source_dijkstra(g, S, weight="w")
    else:
        dist, paths = nx.single_source_bellman_ford(g, S, weight="w")
    if T not in dist:
        return None
    p = paths[T]
    return dist[T], [g[p[i]][p[i + 1]]["arc"] for i in range(len(p) - 1)], dist


def solve_lp(net, weight):
    """Programme linéaire de flot : min c.x sous conservation du flot, x >= 0.

    Aucune variable entière : la matrice d'incidence est totalement unimodulaire, donc la
    solution de base optimale renvoyée par le simplexe vaut 0 ou 1 sur chaque arc.
    Renvoie (valeur, arcs du chemin, variables duales par nœud, flots).
    """
    solver = pywraplp.Solver.CreateSolver("GLOP")
    keep = reachable(net)
    arcs = [a for a in net.arcs if a["u"] in keep]
    x = [solver.NumVar(0, solver.infinity(), f"x{i}") for i in range(len(arcs))]
    balance = {}
    for n in keep | {T}:
        b = 1 if n == S else (-1 if n == T else 0)
        balance[n] = solver.Constraint(b, b)          # sortants - entrants = b_n
    for i, a in enumerate(arcs):
        balance[a["u"]].SetCoefficient(x[i], 1)
        balance[a["v"]].SetCoefficient(x[i], -1)
    obj = solver.Objective()
    for i, a in enumerate(arcs):
        obj.SetCoefficient(x[i], weight(a))
    obj.SetMinimization()
    if solver.Solve() != pywraplp.Solver.OPTIMAL:
        return None
    flows = [v.solution_value() for v in x]
    duals = {n: c.dual_value() for n, c in balance.items()}
    used = {a["u"]: a for a, f in zip(arcs, flows) if f > 0.5}
    path, n = [], S
    while n != T:                                     # reconstruit le chemin de s à t
        path.append(used[n])
        n = used[n]["v"]
    return obj.Value(), path, duals, flows


def check_duality(net, weight, tol=1e-7):
    """Vérifie numériquement les théorèmes du cours 4 sur le problème courant.

    Solution duale utilisée : pi_v = distance de s à v (Dijkstra).
      - réalisabilité duale : pi_v - pi_u <= c_uv pour tout arc ;
      - dualité forte : valeur primale (PL) = pi_t - pi_s ;
      - complémentarité : x_uv > 0  =>  pi_v - pi_u = c_uv.
    """
    lp = solve_lp(net, weight)
    sp = solve_shortest_path(net, weight)
    if lp is None or sp is None:
        return None
    value, path, _, _ = lp
    dist = sp[2]
    slack = [weight(a) - (dist[a["v"]] - dist[a["u"]]) for a in net.arcs
             if a["u"] in dist and a["v"] in dist]
    return dict(
        primal=value, dual=dist[T] - dist[S],
        dual_feasible=min(slack) >= -tol,
        strong_duality=abs(value - dist[T]) <= tol * max(1, abs(value)),
        complementary=all(abs(weight(a) - (dist[a["v"]] - dist[a["u"]])) <= tol for a in path),
    )


def detour_costs(net, weight):
    """Surcoût d'un passage imposé par chaque point : d(s,u) + d(u,t) - d(s,t).

    Vaut 0 pour les points du chemin optimal. Sert d'indicateur de sensibilité : il dit
    combien coûterait une déviation par ce point (agrégé sur les niveaux : le meilleur).
    """
    g = to_digraph(net, weight)
    d_s = nx.single_source_dijkstra_path_length(g, S, weight="w")
    d_t = nx.single_source_dijkstra_path_length(g.reverse(copy=False), T, weight="w")
    if T not in d_s:
        return {}
    best = {}
    for n in g.nodes:
        if n in (S, T) or n not in d_s or n not in d_t:
            continue
        extra = d_s[n] + d_t[n] - d_s[T]
        best[n[0]] = min(extra, best.get(n[0], float("inf")))
    return best


def alternates(kg, ac_type, dep, arr, t, sev_max=3, dep_delay_min=0):
    """Aéroports de dégagement possibles, du plus proche au plus éloigné de la destination.

    Pour chaque aéroport : une route existe-t-elle, et l'aéroport est-il utilisable à l'heure où
    l'avion y arriverait (piste, couvre-feu, fermeture : requête Q6) ? Chaque refus est motivé.
    """
    ap = {a["icao"]: a for a in kg.airports()}
    takeoff, out = t + timedelta(minutes=dep_delay_min), []
    for icao, a in ap.items():
        if icao in (dep, arr):
            continue
        row = dict(icao=icao, name=a["name"], eta=None, ok=False, rules=[], distance_nm=round(
            distance_nm(a["lat"], a["lon"], ap[arr]["lat"], ap[arr]["lon"])))
        net = build_network(kg, ac_type, dep, icao, t, sev_max, dep_delay_min)
        cut = cut_certificate(net)
        when = takeoff
        if not cut:
            hours = solve_shortest_path(net, lambda x: x["time"])[0]
            when = row["eta"] = takeoff + timedelta(hours=hours)
        status = kg.airport_status(ac_type, [(icao, when)])[0]
        if not status["runway_ok"]:
            row["reason"] = "piste trop courte"
        elif status["closed_by"]:
            row.update(rules=status["closed_by"], reason=" ".join(status["reasons"]))
        elif cut:
            row.update(rules=[c["id"] for c in cut["causes"]],
                       reason=" ".join(c["text"] for c in cut["causes"]) or "aucune route")
        else:
            row.update(ok=True, reason="utilisable")
        out.append(row)
    return sorted(out, key=lambda r: r["distance_nm"])


# ----------------------------------------------------------------------------
# 5. Multi-objectif : somme pondérée et front de Pareto
# ----------------------------------------------------------------------------
def dominates(a, b, keys=("fuel_kg", "time_min", "risk", "comfort_min")):
    return all(a[k] <= b[k] + 1e-9 for k in keys) and any(a[k] < b[k] - 1e-9 for k in keys)


def pareto_front(net, step=0.05, **eval_kw):
    """Balaye les poids (l1, l2, l3, l4) sur une grille du simplexe et garde les solutions
    non dominées. Ne trouve que les points « supportés » (enveloppe convexe du front)."""
    f0, t0 = reference_values(net)
    n = round(1 / step)
    found = {}
    # Un critère nul sur tous les arcs n'a pas besoin d'être balayé
    use_r, use_q = (any(a[k] > 0 for a in net.arcs) for k in ("risk", "comfort"))
    for i in range(n + 1):
        for j in range(n + 1 - i):
            rest = n - i - j
            if use_r and use_q:
                tails = [(k, rest - k) for k in range(rest + 1)]
            elif use_r or use_q:
                tails = [(rest, 0) if use_r else (0, rest)]
            elif rest == 0:
                tails = [(0, 0)]
            else:
                continue
            for k, q in tails:
                lam = (i / n, j / n, k / n, q / n)
                _, arcs, _ = solve_shortest_path(net, weighted_cost(lam, f0, t0))
                key = tuple((a["leg"], a["level"]) for a in arcs)
                if key not in found:
                    found[key] = dict(evaluate(net, arcs, **eval_kw), lam=lam, arcs=arcs)
    sols = list(found.values())
    front = [s for s in sols if not any(dominates(o, s) for o in sols)]
    return sorted(front, key=lambda s: s["fuel_kg"])


# ----------------------------------------------------------------------------
# 6. Extension : epsilon-contrainte (hors cours fournis : variables binaires)
# ----------------------------------------------------------------------------
def solve_eps_constraint(net, eps, minimize="fuel", bounded="risk", integer=True):
    """min du critère `minimize` sous la contrainte : critère `bounded` <= eps.

    Les critères sont "fuel" (kg), "time" (h), "risk" (h pondérées) ou "comfort" (h en turbulence).
    La contrainte supplémentaire casse l'unimodularité : avec integer=False (relaxation
    linéaire), la solution peut être fractionnaire, c'est-à-dire un mélange de deux routes
    qu'aucun avion ne peut voler. Avec integer=True, les variables sont binaires (SCIP).
    Renvoie un dictionnaire (valeurs des trois critères, flots non nuls, fractionnaire ?).
    """
    solver = pywraplp.Solver.CreateSolver("SCIP" if integer else "GLOP")
    keep = reachable(net)
    arcs = [a for a in net.arcs if a["u"] in keep]
    x = [solver.BoolVar(f"x{i}") if integer else solver.NumVar(0, 1, f"x{i}")
         for i in range(len(arcs))]
    out_of, into = {}, {}
    for i, a in enumerate(arcs):
        out_of.setdefault(a["u"], []).append(x[i])
        into.setdefault(a["v"], []).append(x[i])
    for n in keep | {T}:
        b = 1 if n == S else (-1 if n == T else 0)
        solver.Add(sum(out_of.get(n, [])) - sum(into.get(n, [])) == b)
    solver.Add(sum(a[bounded] * x[i] for i, a in enumerate(arcs)) <= eps)
    solver.Minimize(sum(a[minimize] * x[i] for i, a in enumerate(arcs)))
    if solver.Solve() != pywraplp.Solver.OPTIMAL:
        return None
    flows = [(a, v.solution_value()) for a, v in zip(arcs, x) if v.solution_value() > 1e-6]
    total = lambda key: sum(a[key] * f for a, f in flows)
    return dict(fuel_kg=total("fuel"), time_min=total("time") * 60, risk=total("risk"),
                comfort_min=total("comfort") * 60,
                flows=flows, fractional=any(f < 1 - 1e-6 for _, f in flows))


# ----------------------------------------------------------------------------
# 7. Extension : capacité de l'espace aérien (flot maximum, coupe minimale)
# ----------------------------------------------------------------------------
def max_throughput(kg, ac_type, dep, arr, t):
    """Nombre maximal de vols par heure de dep vers arr, limité par la capacité des zones.

    Graphe des zones : chaque zone z est dédoublée en (z, 'in') -> (z, 'out') avec pour
    capacité celle de la zone ; un tronçon autorisé relie la zone de son origine à celle de
    sa destination (capacité infinie). Le théorème flot maximum / coupe minimale (cours
    « Flots », Ford-Fulkerson) donne les zones goulots : celles de la coupe minimale.
    Simplification : seules les zones des extrémités d'un tronçon sont comptées.
    """
    zones = [z for z in kg.zones(t) if z["zone_type"] == "AirspaceZone" and z["kind"] == "FIR"]
    pos = {w["id"]: (w["lat"], w["lon"]) for w in kg.waypoints()}
    airports = {a["icao"] for a in kg.airports()}

    def centre(z):
        return (sum(p[0] for p in z["polygon"]) / len(z["polygon"]),
                sum(p[1] for p in z["polygon"]) / len(z["polygon"]))

    def zone_of(point):
        """Zone contenant le point ; à défaut, la zone dont le centre est le plus proche."""
        lat, lon = pos[point]
        inside = [z["id"] for z in zones if point_in_polygon(lat, lon, z["polygon"])]
        if inside:
            return inside[0]
        return min(zones, key=lambda z: (centre(z)[0] - lat) ** 2 + (centre(z)[1] - lon) ** 2)["id"]

    # Tronçons volables à au moins un niveau (météo, règlements et fermetures d'aéroport compris)
    net = build_network(kg, ac_type, dep, arr, t)
    if cut_certificate(net):            # aucune route : aucun vol ne passe
        return dict(value=0, cut=[], usage={z["id"]: (0, z["capacity_per_h"]) for z in zones},
                    links=[], dep_zone=zone_of(dep), arr_zone=zone_of(arr))
    usable = {a["leg"] for a in net.arcs}
    g = nx.DiGraph()
    for z in zones:
        g.add_edge((z["id"], "in"), (z["id"], "out"), capacity=z["capacity_per_h"])
    for leg in kg.legs_with_weather(t):
        u, v = leg["src"], leg["dst"]
        if leg["leg"] not in usable or (u in airports and u != dep) or (v in airports and v != arr):
            continue
        a, b = zone_of(u), zone_of(v)
        if a != b:
            g.add_edge((a, "out"), (b, "in"))
    g.add_edge(S, (zone_of(dep), "in"))
    g.add_edge((zone_of(arr), "out"), T)
    value, flows = nx.maximum_flow(g, S, T)
    _, (side_s, side_t) = nx.minimum_cut(g, S, T)
    cut = sorted(z["id"] for z in zones if (z["id"], "in") in side_s and (z["id"], "out") in side_t)
    usage = {z["id"]: (flows[(z["id"], "in")][(z["id"], "out")], z["capacity_per_h"]) for z in zones}
    links = sorted({(a[0], b[0]) for a, b in g.edges if a not in (S, T) and b not in (S, T) and a[0] != b[0]})
    return dict(value=value, cut=cut, usage=usage, links=links,
                dep_zone=zone_of(dep), arr_zone=zone_of(arr))

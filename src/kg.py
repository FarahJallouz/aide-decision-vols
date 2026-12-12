"""Accès au graphe de connaissances.

Deux implémentations de la même interface :
  - Neo4jGraph : exécute les requêtes Cypher (mode normal du projet) ;
  - CsvGraph   : rejoue la même logique en pandas sur data/*.csv. Elle sert de secours
                 quand Neo4j n'est pas démarré, et de référence pour tester les requêtes.

open_graph() choisit Neo4j si la variable d'environnement NEO4J_URI est définie.
Les dates sont des `datetime` Python sans fuseau, en UTC par convention.
"""
import json
import os
from datetime import datetime
from pathlib import Path

import pandas as pd

DATA = Path(__file__).resolve().parents[1] / "data"

# ----------------------------------------------------------------------------
# Requêtes Cypher qui alimentent le modèle
# ----------------------------------------------------------------------------
Q_AIRCRAFT = "MATCH (ac:Aircraft {type: $type}) RETURN ac {.*} AS ac"

Q_AIRPORTS = """
MATCH (ap:Airport)
RETURN ap.icao AS icao, ap.iata AS iata, ap.name AS name, ap.lat AS lat, ap.lon AS lon,
       ap.longest_runway_m AS longest_runway_m, ap.role AS role, ap.source AS source
ORDER BY icao
"""

Q_WAYPOINTS = """
MATCH (w:Waypoint)
RETURN w.id AS id, w.name AS name, w.lat AS lat, w.lon AS lon, w:Airport AS is_airport
ORDER BY id
"""

# Q1 : aéroports compatibles avec l'appareil (piste suffisante, aucune interdiction active)
Q1_COMPATIBLE_AIRPORTS = """
MATCH (ac:Aircraft {type: $type}), (ap:Airport)
WHERE ap.longest_runway_m >= ac.min_runway_m
  AND NOT EXISTS {
    MATCH (ap)-[:SUBJECT_TO]->(r:Regulation)-[:APPLIES_TO]->(ac)
    WHERE r.kind = 'AIRPORT_BAN' AND r.valid_from <= $t < r.valid_to
  }
RETURN ap.icao AS icao
ORDER BY icao
"""

# Q2 : tronçons et météo active à l'instant $t (donne d_a, le vent, la sévérité)
Q2_LEGS_WEATHER = """
MATCH (a:Waypoint)<-[:FROM]-(l:Leg)-[:TO]->(b:Waypoint)
OPTIONAL MATCH (l)-[c:CROSSES]->(w:WeatherZone)
  WHERE w.valid_from <= $t < w.valid_to
RETURN l.id AS leg, a.id AS src, b.id AS dst,
       l.distance_nm AS distance_nm, l.bearing_deg AS bearing_deg,
       collect(CASE WHEN w IS NULL THEN null ELSE {
         zone: w.id, phenomenon: w.phenomenon, severity: w.severity,
         fl_base: w.fl_base, fl_top: w.fl_top,
         wind_dir_deg: w.wind_dir_deg, wind_kt: w.wind_kt, fraction: c.fraction
       } END) AS weather
ORDER BY leg
"""

# Q3 : bandes de niveaux interdites par la réglementation (donne A_int)
Q3_FORBIDDEN_BANDS = """
MATCH (ac:Aircraft {type: $type})<-[:APPLIES_TO]-(r:Regulation)
      <-[:SUBJECT_TO]-(z:AirspaceZone)<-[:CROSSES]-(l:Leg)
WHERE r.valid_from <= $t < r.valid_to AND r.fl_min IS NOT NULL
RETURN l.id AS leg, z.id AS zone, r.id AS regulation, r.scope AS scope,
       toInteger(r.fl_min) AS fl_min, toInteger(r.fl_max) AS fl_max, r.text AS text
ORDER BY leg, regulation
"""

# Règles générales (non rattachées à une zone), par exemple la règle semi-circulaire
Q_GENERAL_RULES = """
MATCH (ac:Aircraft {type: $type})<-[:APPLIES_TO]-(r:Regulation)
WHERE r.valid_from <= $t < r.valid_to AND NOT EXISTS { MATCH ()-[:SUBJECT_TO]->(r) }
RETURN r.id AS id, r.kind AS kind, r.scope AS scope, r.text AS text,
       r.source_ref AS source_ref
ORDER BY id
"""

# Q4 : explication d'une alerte (zones et règles associées à une liste de tronçons)
# Avec $t : seules les zones météo et les règlements actifs à l'instant $t sont cités
# (même règle de validité que Q1, Q2, Q3 : valid_from <= $t < valid_to). Sans $t : tout est cité.
# Avec $type : seuls les règlements qui s'appliquent à cet appareil (APPLIES_TO, comme Q1 et Q3).
Q4_EXPLAIN = """
UNWIND $legs AS legId
MATCH (l:Leg {id: legId})-[:CROSSES]->(z)
WHERE $t IS NULL OR NOT z:WeatherZone OR (z.valid_from <= $t < z.valid_to)
OPTIONAL MATCH (z)-[:SUBJECT_TO]->(r:Regulation)
  WHERE ($t IS NULL OR (r.valid_from <= $t < r.valid_to))
    AND ($type IS NULL OR EXISTS { MATCH (r)-[:APPLIES_TO]->(:Aircraft {type: $type}) })
RETURN legId AS leg, labels(z)[0] AS zone_type, z.id AS zone,
       coalesce(r.text, z.phenomenon, z.name) AS reason
ORDER BY leg, zone
"""

# Q5 : zones sensibles traversées par une route enregistrée
Q5_ROUTE_ZONES = """
MATCH (rt:Route {id: $route})-[h:HAS_LEG]->(l:Leg)-[c:CROSSES]->(z)
WHERE z:AirspaceZone
   OR (z:WeatherZone AND z.severity >= $min_severity AND z.valid_from <= $t < z.valid_to)
RETURN h.seq AS seq, l.id AS leg, labels(z)[0] AS zone_type, z.id AS zone,
       c.fraction AS fraction
ORDER BY seq, zone
"""

# Q9 : secteurs traversés par chaque tronçon, avec leur capacité (gestion de plusieurs vols)
Q9_SECTORS = """
MATCH (l:Leg)-[c:CROSSES]->(z:AirspaceZone {kind: 'FIR'})
WHERE c.fraction >= $min_fraction
RETURN l.id AS leg, z.id AS zone, z.name AS name, z.capacity_per_h AS capacity_per_h
ORDER BY leg, zone
"""

Q_ZONES = """
MATCH (z)
WHERE z:AirspaceZone OR (z:WeatherZone AND z.valid_from <= $t < z.valid_to)
RETURN labels(z)[0] AS zone_type, z.id AS id, coalesce(z.name, z.phenomenon) AS name,
       z.kind AS kind, z.severity AS severity, z.capacity_per_h AS capacity_per_h,
       coalesce(z.fl_lower, z.fl_base) AS fl_lower, coalesce(z.fl_upper, z.fl_top) AS fl_upper,
       z.polygon AS polygon, z.source AS source
ORDER BY zone_type, id
"""

Q_FLIGHTS = """
MATCH (f:Flight)-[:DEPARTS_FROM]->(d:Airport), (f)-[:ARRIVES_AT]->(a:Airport),
      (f)-[:OPERATED_BY]->(ac:Aircraft), (f)-[:FOLLOWS]->(rt:Route)
RETURN f.id AS id, f.callsign AS callsign, d.icao AS dep, a.icao AS arr, ac.type AS aircraft,
       rt.id AS route, f.std AS std, f.sta AS sta, f.dep_delay_min AS dep_delay_min,
       f.scenario AS scenario
ORDER BY id
"""

Q_ROUTE_LEGS = """
MATCH (rt:Route {id: $route})-[h:HAS_LEG]->(l:Leg)
RETURN l.id AS leg ORDER BY h.seq
"""

# Écriture : enregistre une route optimisée dans le graphe (remplace l'ancienne)
Q_SAVE_ROUTE = """
MERGE (rt:Route {id: $id})
SET rt.name = $name, rt.kind = 'optimisee', rt.source = 'calcule:modele'
WITH rt
OPTIONAL MATCH (rt)-[old:HAS_LEG]->()
DELETE old
WITH DISTINCT rt
MATCH (d:Airport {icao: $dep}), (a:Airport {icao: $arr})
MERGE (rt)-[:DEPARTS_FROM]->(d)
MERGE (rt)-[:ARRIVES_AT]->(a)
WITH rt
UNWIND range(0, size($legs) - 1) AS i
MATCH (l:Leg {id: $legs[i]})
MERGE (rt)-[:HAS_LEG {seq: i + 1}]->(l)
"""


def _node(v):
    """Projection Cypher d'un nœud : type, clé unique et nom affiché."""
    return (f"{{label: CASE WHEN {v}:Airport THEN 'Airport' ELSE labels({v})[0] END, "
            f"key: coalesce({v}.icao, {v}.id, {v}.type), "
            f"caption: coalesce({v}.callsign, {v}.icao, {v}.id, {v}.type)}}")


# Sous-graphe d'un vol, pour la vue du tableau de bord : le vol, ses aéroports, son avion,
# sa route de référence et ses tronçons ; pour les tronçons de $legs, les zones traversées
# (zones météo actives à $t), les règlements actifs de ces zones et l'avion qu'ils visent.
Q_FLIGHT_SUBGRAPH = f"""
MATCH (a:Flight {{id: $id}})-[r:DEPARTS_FROM|ARRIVES_AT|OPERATED_BY|FOLLOWS]->(b)
RETURN {_node('a')} AS a, type(r) AS rel, {_node('b')} AS b
UNION
MATCH (:Flight {{id: $id}})-[:FOLLOWS]->(a:Route)-[r:HAS_LEG]->(b:Leg)
RETURN {_node('a')} AS a, type(r) AS rel, {_node('b')} AS b
UNION
MATCH (a:Leg)-[r:CROSSES]->(b)
WHERE a.id IN $legs AND (b:AirspaceZone OR (b.valid_from <= $t < b.valid_to))
RETURN {_node('a')} AS a, type(r) AS rel, {_node('b')} AS b
UNION
MATCH (l:Leg)-[:CROSSES]->(a:AirspaceZone)-[r:SUBJECT_TO]->(b:Regulation)
WHERE l.id IN $legs AND b.valid_from <= $t < b.valid_to
  AND EXISTS {{ (b)-[:APPLIES_TO]->(:Aircraft {{type: $type}}) }}
RETURN {_node('a')} AS a, type(r) AS rel, {_node('b')} AS b
UNION
MATCH (l:Leg)-[:CROSSES]->(:AirspaceZone)-[:SUBJECT_TO]->(a:Regulation)-[r:APPLIES_TO]->(b:Aircraft {{type: $type}})
WHERE l.id IN $legs AND a.valid_from <= $t < a.valid_to
RETURN {_node('a')} AS a, type(r) AS rel, {_node('b')} AS b
UNION
MATCH (:Flight {{id: $id}})-[:DEPARTS_FROM|ARRIVES_AT]->(a:Airport)-[r:SUBJECT_TO]->(b:Regulation)
WHERE b.valid_from <= $t < b.valid_to AND EXISTS {{ (b)-[:APPLIES_TO]->(:Aircraft {{type: $type}}) }}
RETURN {_node('a')} AS a, type(r) AS rel, {_node('b')} AS b
"""

# ----------------------------------------------------------------------------
# Requêtes de déduction : elles tirent une conclusion qui n'est écrite nulle part dans le graphe
# ----------------------------------------------------------------------------
# Q6 : un aéroport est-il utilisable par l'appareil à une heure donnée, et sinon pourquoi ?
# $checks = liste de {icao, t} : chaque aéroport est testé à SON heure d'arrivée estimée.
Q6_AIRPORT_STATUS = """
UNWIND $checks AS c
MATCH (ap:Airport {icao: c.icao}), (ac:Aircraft {type: $type})
OPTIONAL MATCH (ap)-[:SUBJECT_TO]->(r:Regulation {kind: 'AIRPORT_BAN'})-[:APPLIES_TO]->(ac)
  WHERE r.valid_from <= c.t < r.valid_to
WITH ap, ac, r ORDER BY r.id
RETURN ap.icao AS icao, ap.name AS name,
       ap.longest_runway_m >= ac.min_runway_m AS runway_ok,
       collect(r.id) AS closed_by, collect(r.text) AS reasons
ORDER BY icao
"""

# Q7 : à quels niveaux la route de référence d'un vol est-elle conforme de bout en bout ?
Q7_LEVEL_COMPLIANCE = """
UNWIND $levels AS fl
MATCH (:Flight {id: $id})-[:FOLLOWS]->(:Route)-[:HAS_LEG]->(l:Leg)
OPTIONAL MATCH (l)-[:CROSSES]->(:AirspaceZone)-[:SUBJECT_TO]->(r:Regulation)
               -[:APPLIES_TO]->(:Aircraft {type: $type})
  WHERE r.valid_from <= $t < r.valid_to AND r.fl_min <= fl <= r.fl_max
WITH fl, l, r ORDER BY r.id
RETURN fl AS level, count(DISTINCT CASE WHEN r IS NOT NULL THEN l END) AS blocked_legs,
       collect(DISTINCT r.id) AS rules
ORDER BY level
"""

# Q8 : que touche chaque règlement actif (tronçons du réseau, routes de référence) ?
Q8_RULE_IMPACT = """
MATCH (r:Regulation)-[:APPLIES_TO]->(:Aircraft {type: $type})
WHERE r.valid_from <= $t < r.valid_to
OPTIONAL MATCH (s)-[:SUBJECT_TO]->(r)
OPTIONAL MATCH (s)<-[:CROSSES]-(l:Leg)
OPTIONAL MATCH (viaLeg:Route {kind: 'reference'})-[:HAS_LEG]->(l)
OPTIONAL MATCH (viaAirport:Route {kind: 'reference'})-[:DEPARTS_FROM|ARRIVES_AT]->(s)
RETURN r.id AS regulation, r.scope AS scope, r.kind AS kind, r.text AS text,
       coalesce(s.icao, s.id) AS subject, count(DISTINCT l) AS legs,
       collect(DISTINCT viaLeg.id) + collect(DISTINCT viaAirport.id) AS routes
ORDER BY regulation
"""


class Neo4jGraph:
    """Graphe de connaissances dans Neo4j."""
    backend = "Neo4j"

    def __init__(self, uri, user, password, database=None):
        from neo4j import GraphDatabase
        self.driver = GraphDatabase.driver(uri, auth=(user, password))
        self.database = database
        self.driver.verify_connectivity()

    def close(self):
        self.driver.close()

    def run(self, query, **params):
        records, _, _ = self.driver.execute_query(query, database_=self.database, **params)
        return [r.data() for r in records]

    def aircraft(self, ac_type):
        rows = self.run(Q_AIRCRAFT, type=ac_type)
        if not rows:
            raise KeyError(f"Appareil inconnu : {ac_type}")
        return rows[0]["ac"]

    def airports(self):
        return self.run(Q_AIRPORTS)

    def waypoints(self):
        return self.run(Q_WAYPOINTS)

    def compatible_airports(self, ac_type, t):
        return [r["icao"] for r in self.run(Q1_COMPATIBLE_AIRPORTS, type=ac_type, t=t)]

    def legs_with_weather(self, t):
        return self.run(Q2_LEGS_WEATHER, t=t)

    def forbidden_bands(self, ac_type, t):
        return self.run(Q3_FORBIDDEN_BANDS, type=ac_type, t=t)

    def general_rules(self, ac_type, t):
        return self.run(Q_GENERAL_RULES, type=ac_type, t=t)

    def explain(self, legs, t=None, ac_type=None):
        return self.run(Q4_EXPLAIN, legs=list(legs), t=t, type=ac_type)

    def route_zones(self, route_id, t, min_severity=1):
        return self.run(Q5_ROUTE_ZONES, route=route_id, t=t, min_severity=min_severity)

    def zones(self, t):
        rows = self.run(Q_ZONES, t=t)
        for r in rows:
            r["polygon"] = json.loads(r["polygon"])
        return rows

    def sectors(self, min_fraction=0.1):
        return self.run(Q9_SECTORS, min_fraction=min_fraction)

    def flights(self):
        rows = self.run(Q_FLIGHTS)
        for r in rows:  # LocalDateTime Neo4j -> datetime Python
            r["std"], r["sta"] = r["std"].to_native(), r["sta"].to_native()
        return rows

    def route_legs(self, route_id):
        return [r["leg"] for r in self.run(Q_ROUTE_LEGS, route=route_id)]

    def save_route(self, route_id, name, dep, arr, legs):
        self.run(Q_SAVE_ROUTE, id=route_id, name=name, dep=dep, arr=arr, legs=list(legs))

    def flight_subgraph(self, flight_id, ac_type, t, legs):
        """Relations du sous-graphe d'un vol : liste de {a, rel, b}, a et b étant des nœuds
        {label, key, caption}. `legs` : tronçons dont on veut les zones et les règlements."""
        return self.run(Q_FLIGHT_SUBGRAPH, id=flight_id, type=ac_type, t=t, legs=list(legs))

    def airport_status(self, ac_type, checks):
        """checks : liste de couples (code OACI, heure). Voir Q6."""
        return self.run(Q6_AIRPORT_STATUS, type=ac_type, checks=[dict(icao=i, t=t) for i, t in checks])

    def level_compliance(self, flight_id, ac_type, t, levels):
        return self.run(Q7_LEVEL_COMPLIANCE, id=flight_id, type=ac_type, t=t, levels=list(levels))

    def rule_impact(self, ac_type, t):
        return self.run(Q8_RULE_IMPACT, type=ac_type, t=t)

    def counts(self):
        """Nombre de nœuds par label et de relations par type."""
        nodes = self.run("MATCH (n) UNWIND labels(n) AS label "
                         "RETURN label, count(*) AS n ORDER BY label")
        rels = self.run("MATCH ()-[r]->() RETURN type(r) AS label, count(*) AS n ORDER BY label")
        return nodes, rels


class CsvGraph:
    """Même interface, calculée en pandas sur les fichiers CSV (secours et tests)."""
    backend = "CSV (secours, sans Neo4j)"

    def __init__(self, data_dir=DATA):
        rd = lambda name, **kw: pd.read_csv(Path(data_dir) / f"{name}.csv", **kw)
        self.t_airports, self.t_waypoints, self.t_legs = rd("airports"), rd("waypoints"), rd("legs")
        self.t_aircraft, self.t_air = rd("aircraft"), rd("airspace_zones")
        self.t_wx = rd("weather_zones", parse_dates=["valid_from", "valid_to"])
        self.t_reg = rd("regulations", parse_dates=["valid_from", "valid_to"])
        self.t_crosses, self.t_routes = rd("crosses"), rd("routes")
        self.t_route_legs = rd("route_legs")
        self.t_flights = rd("flights", parse_dates=["std", "sta"])
        self.saved_routes = {}

    def close(self):
        pass

    @staticmethod
    def _active(df, t):
        return df[(df.valid_from <= t) & (t < df.valid_to)]

    def _rules_for(self, ac_type, t):
        reg = self._active(self.t_reg, t)
        # applies_to vide ou absent (NaN) : règlement rattaché à aucun appareil, comme en Cypher (pas d'APPLIES_TO)
        return reg[reg.applies_to.apply(lambda s: isinstance(s, str) and ac_type in s.split(";"))]

    def aircraft(self, ac_type):
        rows = self.t_aircraft[self.t_aircraft.type == ac_type]
        if rows.empty:
            raise KeyError(f"Appareil inconnu : {ac_type}")
        ac = rows.iloc[0].to_dict()
        for k in ("levels", "tas_kt", "fuel_flow_kgh"):
            ac[k] = json.loads(ac[k])
        return ac

    def airports(self):
        cols = ["icao", "iata", "name", "lat", "lon", "longest_runway_m", "role", "source"]
        return self.t_airports[cols].to_dict("records")

    def waypoints(self):
        a = self.t_airports.rename(columns={"icao": "id"})[["id", "name", "lat", "lon"]]
        w = self.t_waypoints[["id", "name", "lat", "lon"]]
        out = pd.concat([a.assign(is_airport=True), w.assign(is_airport=False)])
        return out.sort_values("id").to_dict("records")

    def compatible_airports(self, ac_type, t):
        ac = self.aircraft(ac_type)
        reg = self._rules_for(ac_type, t)
        banned = set(reg[(reg.kind == "AIRPORT_BAN") & (reg.subject_type == "Airport")].subject_id)
        ok = self.t_airports[self.t_airports.longest_runway_m >= ac["min_runway_m"]]
        return sorted(set(ok.icao) - banned)

    def legs_with_weather(self, t):
        wx = self._active(self.t_wx, t).set_index("id")
        cr = self.t_crosses[(self.t_crosses.zone_type == "WeatherZone")
                            & self.t_crosses.zone.isin(wx.index)]
        by_leg = {}
        for c in cr.itertuples():
            w = wx.loc[c.zone]
            by_leg.setdefault(c.leg, []).append(dict(
                zone=c.zone, phenomenon=w.phenomenon, severity=int(w.severity),
                fl_base=int(w.fl_base), fl_top=int(w.fl_top),
                wind_dir_deg=float(w.wind_dir_deg), wind_kt=float(w.wind_kt),
                fraction=float(c.fraction)))
        return [dict(leg=l.id, src=l.src, dst=l.dst, distance_nm=l.distance_nm,
                     bearing_deg=l.bearing_deg, weather=by_leg.get(l.id, []))
                for l in self.t_legs.sort_values("id").itertuples()]

    def forbidden_bands(self, ac_type, t):
        reg = self._rules_for(ac_type, t)
        reg = reg[(reg.subject_type == "AirspaceZone") & reg.fl_min.notna()]
        cr = self.t_crosses[self.t_crosses.zone_type == "AirspaceZone"]
        m = cr.merge(reg, left_on="zone", right_on="subject_id")
        rows = [dict(leg=r.leg, zone=r.zone, regulation=r.id, scope=r.scope,
                     fl_min=int(r.fl_min), fl_max=int(r.fl_max), text=r.text)
                for r in m.itertuples()]
        return sorted(rows, key=lambda r: (r["leg"], r["regulation"]))

    def general_rules(self, ac_type, t):
        reg = self._rules_for(ac_type, t)
        reg = reg[reg.subject_id.isna()].sort_values("id")
        return reg[["id", "kind", "scope", "text", "source_ref"]].to_dict("records")

    def explain(self, legs, t=None, ac_type=None):
        cr = self.t_crosses[self.t_crosses.leg.isin(list(legs))]
        air, wx = self.t_air.set_index("id"), self.t_wx.set_index("id")
        reg = self.t_reg if t is None else self._active(self.t_reg, t)
        if ac_type is not None:   # comme _rules_for (Q1, Q3) ; vide ou absent : aucun appareil, comme en Cypher
            reg = reg[reg.applies_to.apply(lambda s: isinstance(s, str) and ac_type in s.split(";"))]
        actives = None if t is None else set(self._active(self.t_wx, t).id)
        rows = []
        for c in cr.itertuples():
            if c.zone_type == "WeatherZone":
                if actives is not None and c.zone not in actives:
                    continue
                rows.append(dict(leg=c.leg, zone_type=c.zone_type, zone=c.zone,
                                 reason=wx.loc[c.zone].phenomenon))
                continue
            regs = reg[reg.subject_id == c.zone]
            reasons = list(regs.text) or [air.loc[c.zone, "name"]]
            rows += [dict(leg=c.leg, zone_type=c.zone_type, zone=c.zone, reason=x) for x in reasons]
        return sorted(rows, key=lambda r: (r["leg"], r["zone"]))

    def route_legs(self, route_id):
        if route_id in self.saved_routes:
            return list(self.saved_routes[route_id])
        rl = self.t_route_legs[self.t_route_legs.route == route_id].sort_values("seq")
        return list(rl.leg)

    def route_zones(self, route_id, t, min_severity=1):
        active = self._active(self.t_wx, t)
        sensitive = set(active[active.severity >= min_severity].id)
        rows = []
        for seq, leg in enumerate(self.route_legs(route_id), start=1):
            for c in self.t_crosses[self.t_crosses.leg == leg].itertuples():
                if c.zone_type == "AirspaceZone" or c.zone in sensitive:
                    rows.append(dict(seq=seq, leg=leg, zone_type=c.zone_type, zone=c.zone,
                                     fraction=float(c.fraction)))
        return sorted(rows, key=lambda r: (r["seq"], r["zone"]))

    def zones(self, t):
        rows = []
        for z in self.t_air.sort_values("id").itertuples():
            rows.append(dict(zone_type="AirspaceZone", id=z.id, name=z.name, kind=z.kind,
                             severity=None, capacity_per_h=z.capacity_per_h,
                             fl_lower=z.fl_lower, fl_upper=z.fl_upper,
                             polygon=json.loads(z.polygon), source=z.source))
        for z in self._active(self.t_wx, t).sort_values("id").itertuples():
            rows.append(dict(zone_type="WeatherZone", id=z.id, name=z.phenomenon, kind=None,
                             severity=int(z.severity), capacity_per_h=None,
                             fl_lower=z.fl_base, fl_upper=z.fl_top,
                             polygon=json.loads(z.polygon), source=z.source))
        return rows

    def sectors(self, min_fraction=0.1):
        fir = self.t_air[self.t_air.kind == "FIR"].set_index("id")
        cr = self.t_crosses[(self.t_crosses.zone_type == "AirspaceZone") & self.t_crosses.zone.isin(fir.index)
                            & (self.t_crosses.fraction >= min_fraction)].sort_values(["leg", "zone"])
        return [dict(leg=c.leg, zone=c.zone, name=fir.loc[c.zone, "name"],
                     capacity_per_h=int(fir.loc[c.zone, "capacity_per_h"])) for c in cr.itertuples()]

    def flights(self):
        cols = ["id", "callsign", "dep", "arr", "aircraft", "route", "std", "sta",
                "dep_delay_min", "scenario"]
        rows = self.t_flights[cols].sort_values("id").to_dict("records")
        for r in rows:
            r["std"], r["sta"] = r["std"].to_pydatetime(), r["sta"].to_pydatetime()
        return rows

    def save_route(self, route_id, name, dep, arr, legs):
        self.saved_routes[route_id] = list(legs)  # en mémoire seulement

    def flight_subgraph(self, flight_id, ac_type, t, legs):
        """Équivalent pandas de Q_FLIGHT_SUBGRAPH."""
        node = lambda label, key, caption=None: dict(label=label, key=key, caption=caption or key)
        f = self.t_flights.set_index("id").loc[flight_id]
        fl = node("Flight", flight_id, f.callsign)
        rows = [dict(a=fl, rel="DEPARTS_FROM", b=node("Airport", f.dep)),
                dict(a=fl, rel="ARRIVES_AT", b=node("Airport", f.arr)),
                dict(a=fl, rel="OPERATED_BY", b=node("Aircraft", f.aircraft)),
                dict(a=fl, rel="FOLLOWS", b=node("Route", f.route))]
        rows += [dict(a=node("Route", f.route), rel="HAS_LEG", b=node("Leg", leg))
                 for leg in self.route_legs(f.route)]
        active_wx = set(self._active(self.t_wx, t).id)
        cr = self.t_crosses[self.t_crosses.leg.isin(list(legs))]
        cr = cr[(cr.zone_type == "AirspaceZone") | cr.zone.isin(active_wx)]
        rows += [dict(a=node("Leg", c.leg), rel="CROSSES", b=node(c.zone_type, c.zone))
                 for c in cr.itertuples()]
        reg = self._rules_for(ac_type, t)
        reg = reg[(reg.subject_type == "AirspaceZone")
                  & reg.subject_id.isin(set(cr[cr.zone_type == "AirspaceZone"].zone))]
        for r in reg.itertuples():
            rows.append(dict(a=node("AirspaceZone", r.subject_id), rel="SUBJECT_TO", b=node("Regulation", r.id)))
            if ac_type in r.applies_to.split(";"):
                rows.append(dict(a=node("Regulation", r.id), rel="APPLIES_TO", b=node("Aircraft", ac_type)))
        for r in self._rules_for(ac_type, t).itertuples():
            if r.subject_type == "Airport" and r.subject_id in (f.dep, f.arr):
                rows.append(dict(a=node("Airport", r.subject_id), rel="SUBJECT_TO", b=node("Regulation", r.id)))
        unique = {(r["a"]["key"], r["rel"], r["b"]["key"]): r for r in rows}   # comme UNION
        return list(unique.values())

    def airport_status(self, ac_type, checks):
        """Équivalent pandas de Q6."""
        ac, ap, rows = self.aircraft(ac_type), self.t_airports.set_index("icao"), []
        for icao, t in checks:
            reg = self._rules_for(ac_type, t)
            reg = reg[(reg.kind == "AIRPORT_BAN") & (reg.subject_id == icao)].sort_values("id")
            rows.append(dict(icao=icao, name=ap.loc[icao, "name"],
                             runway_ok=bool(ap.loc[icao, "longest_runway_m"] >= ac["min_runway_m"]),
                             closed_by=list(reg.id), reasons=list(reg.text)))
        return sorted(rows, key=lambda r: r["icao"])

    def level_compliance(self, flight_id, ac_type, t, levels):
        """Équivalent pandas de Q7."""
        legs = set(self.route_legs(self.t_flights.set_index("id").loc[flight_id].route))
        bands = [b for b in self.forbidden_bands(ac_type, t) if b["leg"] in legs]
        rows = []
        for fl in sorted(levels):
            hit = [b for b in bands if b["fl_min"] <= fl <= b["fl_max"]]
            rows.append(dict(level=fl, blocked_legs=len({b["leg"] for b in hit}),
                             rules=sorted({b["regulation"] for b in hit})))
        return rows

    def rule_impact(self, ac_type, t):
        """Équivalent pandas de Q8."""
        cr, rl, rt, rows = self.t_crosses, self.t_route_legs, self.t_routes, []
        for r in self._rules_for(ac_type, t).sort_values("id").itertuples():
            legs, routes, subject = set(), set(), None
            if r.subject_type == "AirspaceZone":
                subject = r.subject_id
                legs = set(cr[(cr.zone_type == "AirspaceZone") & (cr.zone == subject)].leg)
                routes = set(rl[rl.leg.isin(legs)].route)
            elif r.subject_type == "Airport":
                subject = r.subject_id
                routes = set(rt[(rt.dep == subject) | (rt.arr == subject)].id)
            rows.append(dict(regulation=r.id, scope=r.scope, kind=r.kind, text=r.text,
                             subject=subject, legs=len(legs), routes=sorted(routes)))
        return rows

    def counts(self):
        """Équivalent pandas des comptages du graphe (ce que Neo4j contiendrait)."""
        n_routes = len(self.t_routes) + len(self.saved_routes)
        n_has_leg = len(self.t_route_legs) + sum(map(len, self.saved_routes.values()))
        reg = self.t_reg
        nodes = dict(Aircraft=len(self.t_aircraft), Airport=len(self.t_airports),
                     AirspaceZone=len(self.t_air), Flight=len(self.t_flights),
                     Leg=len(self.t_legs), Regulation=len(reg), Route=n_routes,
                     Waypoint=len(self.t_waypoints) + len(self.t_airports),
                     WeatherZone=len(self.t_wx))
        rels = dict(APPLIES_TO=int(reg.applies_to.str.split(";").str.len().sum()),
                    ARRIVES_AT=len(self.t_flights) + n_routes, CROSSES=len(self.t_crosses),
                    DEPARTS_FROM=len(self.t_flights) + n_routes, FOLLOWS=len(self.t_flights),
                    FROM=len(self.t_legs), HAS_LEG=n_has_leg, OPERATED_BY=len(self.t_flights),
                    SUBJECT_TO=int(reg.subject_id.notna().sum()), TO=len(self.t_legs))
        as_rows = lambda d: [dict(label=k, n=v) for k, v in d.items()]
        return as_rows(nodes), as_rows(rels)


def open_graph():
    """Neo4j si NEO4J_URI est défini (fichier .env ou environnement), sinon CSV."""
    from settings import load_env
    load_env()
    uri = os.environ.get("NEO4J_URI")
    if uri:
        try:
            return Neo4jGraph(uri, os.environ.get("NEO4J_USER", "neo4j"),
                              os.environ["NEO4J_PASSWORD"], os.environ.get("NEO4J_DATABASE"))
        except Exception as exc:  # Neo4j arrêté ou injoignable : on bascule sur les CSV
            g = CsvGraph()
            g.backend = f"CSV (Neo4j injoignable : {type(exc).__name__})"
            return g
    return CsvGraph()


def scenarios():
    """Scénarios de démonstration : un scénario = un instant $t d'interrogation du graphe."""
    df = pd.read_csv(DATA / "scenarios.csv", parse_dates=["t"])
    rows = df.to_dict("records")
    for r in rows:
        r["t"] = r["t"].to_pydatetime()
    return rows


if __name__ == "__main__":
    g = open_graph()
    t = datetime(2026, 12, 3, 8)
    print("Backend :", g.backend)
    print("Aéroports compatibles A320 :", g.compatible_airports("A320", t))
    print("Aéroports compatibles A333 :", g.compatible_airports("A333", t))
    print("Bandes interdites (3 premières) :", g.forbidden_bands("A320", t)[:3])
    g.close()

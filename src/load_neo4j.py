"""Charge data/*.csv dans Neo4j (contraintes d'unicité, nœuds, relations).

Le script est idempotent : il peut être relancé sans créer de doublons (MERGE).
Connexion : fichier .env à la racine du projet (voir .env.example).
Usage : python src/load_neo4j.py [--reset]
"""
import json
import os
import sys
from pathlib import Path

import pandas as pd
from neo4j import GraphDatabase

DATA = Path(__file__).resolve().parents[1] / "data"

CONSTRAINTS = {
    "Aircraft": "type", "Airport": "icao", "Waypoint": "id", "Leg": "id", "Route": "id",
    "Flight": "id", "AirspaceZone": "id", "WeatherZone": "id", "Regulation": "id",
}

LOAD = [
    # (fichier, requête exécutée avec $rows = lignes du fichier)
    ("aircraft", """
        UNWIND $rows AS r MERGE (n:Aircraft {type: r.type})
        SET n += r"""),
    ("airports", """
        UNWIND $rows AS r MERGE (n:Airport {icao: r.icao})
        SET n += r, n:Waypoint, n.id = r.icao, n.kind = 'AEROPORT'"""),
    ("waypoints", """
        UNWIND $rows AS r MERGE (n:Waypoint {id: r.id})
        SET n += r"""),
    ("legs", """
        UNWIND $rows AS r
        MATCH (a:Waypoint {id: r.src}), (b:Waypoint {id: r.dst})
        MERGE (l:Leg {id: r.id})
        SET l.distance_nm = r.distance_nm, l.bearing_deg = r.bearing_deg, l.source = r.source
        MERGE (l)-[:FROM]->(a) MERGE (l)-[:TO]->(b)"""),
    ("airspace_zones", """
        UNWIND $rows AS r MERGE (n:AirspaceZone {id: r.id})
        SET n += r"""),
    ("weather_zones", """
        UNWIND $rows AS r MERGE (n:WeatherZone {id: r.id})
        SET n += r, n.valid_from = localdatetime(r.valid_from),
            n.valid_to = localdatetime(r.valid_to)"""),
    ("regulations", """
        UNWIND $rows AS r MERGE (n:Regulation {id: r.id})
        SET n.scope = r.scope, n.kind = r.kind, n.fl_min = r.fl_min, n.fl_max = r.fl_max,
            n.text = r.text, n.source_ref = r.source_ref, n.source = r.source,
            n.valid_from = localdatetime(r.valid_from), n.valid_to = localdatetime(r.valid_to)
        WITH n, r
        CALL (n, r) {
            UNWIND split(r.applies_to, ';') AS t
            MATCH (ac:Aircraft {type: t}) MERGE (n)-[:APPLIES_TO]->(ac)
        }
        CALL (n, r) {
            MATCH (z) WHERE r.subject_id IS NOT NULL AND
                  ((r.subject_type = 'AirspaceZone' AND z:AirspaceZone AND z.id = r.subject_id) OR
                   (r.subject_type = 'Airport' AND z:Airport AND z.icao = r.subject_id))
            MERGE (z)-[:SUBJECT_TO]->(n)
        }"""),
    ("crosses", """
        UNWIND $rows AS r
        MATCH (l:Leg {id: r.leg})
        MATCH (z) WHERE (r.zone_type = 'AirspaceZone' AND z:AirspaceZone AND z.id = r.zone)
                     OR (r.zone_type = 'WeatherZone' AND z:WeatherZone AND z.id = r.zone)
        MERGE (l)-[c:CROSSES]->(z) SET c.fraction = r.fraction"""),
    ("routes", """
        UNWIND $rows AS r
        MATCH (d:Airport {icao: r.dep}), (a:Airport {icao: r.arr})
        MERGE (n:Route {id: r.id})
        SET n.name = r.name, n.kind = r.kind, n.distance_nm = r.distance_nm, n.source = r.source
        MERGE (n)-[:DEPARTS_FROM]->(d) MERGE (n)-[:ARRIVES_AT]->(a)"""),
    ("route_legs", """
        UNWIND $rows AS r
        MATCH (rt:Route {id: r.route}), (l:Leg {id: r.leg})
        MERGE (rt)-[:HAS_LEG {seq: r.seq}]->(l)"""),
    ("flights", """
        UNWIND $rows AS r
        MATCH (d:Airport {icao: r.dep}), (a:Airport {icao: r.arr}),
              (ac:Aircraft {type: r.aircraft}), (rt:Route {id: r.route})
        MERGE (f:Flight {id: r.id})
        SET f.callsign = r.callsign, f.std = localdatetime(r.std), f.sta = localdatetime(r.sta),
            f.dep_delay_min = r.dep_delay_min, f.scenario = r.scenario, f.source = r.source
        MERGE (f)-[:DEPARTS_FROM]->(d) MERGE (f)-[:ARRIVES_AT]->(a)
        MERGE (f)-[:OPERATED_BY]->(ac) MERGE (f)-[:FOLLOWS]->(rt)"""),
]

JSON_LISTS = {"aircraft": ["levels", "tas_kt", "fuel_flow_kgh"]}  # colonnes stockées en listes
REQUIRED = {  # l'édition gratuite n'a pas de contrainte d'existence : on vérifie ici
    "airports": ["icao", "lat", "lon", "longest_runway_m"],
    "legs": ["id", "src", "dst", "distance_nm", "bearing_deg"],
    "aircraft": ["type", "min_runway_m", "levels", "tas_kt", "fuel_flow_kgh"],
}


def read_rows(name):
    df = pd.read_csv(DATA / f"{name}.csv")
    missing = [c for c in REQUIRED.get(name, []) if df[c].isna().any()]
    if missing:
        raise ValueError(f"{name}.csv : valeurs manquantes dans {missing}")
    rows = df.astype(object).where(df.notna(), None).to_dict("records")
    for r in rows:
        for col in JSON_LISTS.get(name, []):
            r[col] = json.loads(r[col])
    return rows


def main(reset=False):
    from settings import load_env
    load_env()
    driver = GraphDatabase.driver(
        os.environ.get("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.environ.get("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"]))
    db = os.environ.get("NEO4J_DATABASE")
    with driver:
        if reset:
            driver.execute_query("MATCH (n) DETACH DELETE n", database_=db)
        for label, key in CONSTRAINTS.items():
            driver.execute_query(
                f"CREATE CONSTRAINT {label.lower()}_{key} IF NOT EXISTS "
                f"FOR (n:{label}) REQUIRE n.{key} IS UNIQUE", database_=db)
        for name, query in LOAD:
            rows = read_rows(name)
            driver.execute_query(query, rows=rows, database_=db)
            print(f"{name:15s} {len(rows):4d} lignes chargées")
        counts, _, _ = driver.execute_query(
            "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY label", database_=db)
        print({r["label"]: r["n"] for r in counts})


if __name__ == "__main__":
    main(reset="--reset" in sys.argv)

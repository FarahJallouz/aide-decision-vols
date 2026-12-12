"""Construit le jeu de données de démonstration dans data/*.csv.

RÉEL    : aéroports, pistes, balises VOR (OurAirports) ; performances A320 (OpenAP).
CALCULÉ : distances et caps (orthodromie), part d'un tronçon dans une zone.
SIMULÉ  : tronçons (qui relie qui), zones d'espace aérien, météo, règlements, vols.

Chaque ligne porte une colonne `source` qui indique son statut.
Usage : python src/build_data.py
"""
import json
from pathlib import Path

import networkx as nx
import pandas as pd
from openap import FuelFlow, aero, prop

from geo import bearing_deg, cross_track_nm, distance_nm, fraction_inside

ROOT = Path(__file__).resolve().parents[1]
RAW, OUT = ROOT / "data" / "raw", ROOT / "data"

# ----------------------------------------------------------------------------
# Paramètres du jeu de données (hypothèses assumées)
# ----------------------------------------------------------------------------
MAIN = ["DTTA", "LFPG", "LIRF"]            # Tunis, Paris-CDG, Rome-Fiumicino
ALTERNATES = ["DTMB", "LFPO", "LIRN"]      # Monastir, Paris-Orly, Naples
PAIRS = [("DTTA", "LFPG"), ("DTTA", "LIRF"), ("LIRF", "LFPG")]
N_WAYPOINTS = 18        # nombre de balises VOR retenues
CORRIDOR_NM = 110       # demi-largeur du couloir autour de chaque liaison
MIN_DIST_AIRPORT_NM = 40
MAX_LEG_NM = 230        # deux points sont reliés s'ils sont à moins de cette distance
LEVELS = list(range(320, 400, 10))   # FL320 à FL390 (RVSM : pas de 1 000 ft)
REF_MASS_RATIO = 0.80   # masse de référence = 80 % de la masse max au décollage
JET_A1_KG_PER_L = 0.80  # masse volumique du kérosène (hypothèse)
# Longueur de piste minimale : ordre de grandeur, NON issu d'une donnée constructeur.
MIN_RUNWAY_M = {"A320": 2100, "A333": 2700}

# ----------------------------------------------------------------------------
# 1. Aéroports (réel)
# ----------------------------------------------------------------------------
def build_airports():
    ap = pd.read_csv(RAW / "airports.csv")
    rw = pd.read_csv(RAW / "runways.csv")
    ap = ap[ap.ident.isin(MAIN + ALTERNATES)]
    longest = rw[rw.closed == 0].groupby("airport_ident").length_ft.max() * 0.3048
    rows = []
    for _, a in ap.iterrows():
        rows.append(dict(
            icao=a.ident, iata=a.iata_code, name=a["name"], country=a.iso_country,
            lat=round(a.latitude_deg, 5), lon=round(a.longitude_deg, 5),
            elevation_ft=int(a.elevation_ft),
            longest_runway_m=int(round(longest[a.ident])),
            role="principal" if a.ident in MAIN else "degagement",
            source="reel:OurAirports",
        ))
    return pd.DataFrame(rows).sort_values("icao").reset_index(drop=True)


# ----------------------------------------------------------------------------
# 2. Points de passage : balises VOR réelles du couloir (sélection automatique)
# ----------------------------------------------------------------------------
def build_waypoints(airports):
    pos = {a.icao: (a.lat, a.lon) for a in airports.itertuples()}
    nv = pd.read_csv(RAW / "navaids.csv")
    nv = nv[nv.type.isin(["VOR", "VOR-DME", "VORTAC"])]
    nv = nv[nv.latitude_deg.between(35, 50) & nv.longitude_deg.between(0, 16)]

    def in_corridor(r):
        la, lo = r.latitude_deg, r.longitude_deg
        if min(distance_nm(la, lo, *p) for p in pos.values()) < MIN_DIST_AIRPORT_NM:
            return False
        for a, b in PAIRS:
            d_ab = distance_nm(*pos[a], *pos[b])
            if (cross_track_nm(la, lo, *pos[a], *pos[b]) < CORRIDOR_NM
                    and distance_nm(la, lo, *pos[a]) < d_ab
                    and distance_nm(la, lo, *pos[b]) < d_ab):
                return True
        return False

    cand = nv[nv.apply(in_corridor, axis=1)].drop_duplicates("ident")
    cand = cand.sort_values("ident").reset_index(drop=True)

    # Échantillonnage « point le plus éloigné » : répartit les balises dans le couloir.
    chosen, pts = [], [pos[k] for k in MAIN]
    for _ in range(N_WAYPOINTS):
        d = cand.apply(lambda r: min(distance_nm(r.latitude_deg, r.longitude_deg, *p)
                                     for p in pts), axis=1)
        i = d.idxmax()
        chosen.append(i)
        pts.append((cand.loc[i].latitude_deg, cand.loc[i].longitude_deg))
    sel = cand.loc[chosen]
    return pd.DataFrame(dict(
        id=sel.ident, name=sel["name"].str.strip(), kind=sel.type,
        lat=sel.latitude_deg.round(5), lon=sel.longitude_deg.round(5),
        country=sel.iso_country, source="reel:OurAirports",
    )).sort_values("id").reset_index(drop=True)


# ----------------------------------------------------------------------------
# 3. Tronçons (structure simulée, distances calculées)
# ----------------------------------------------------------------------------
def build_legs(airports, waypoints):
    pts = {a.icao: (a.lat, a.lon) for a in airports.itertuples()}
    is_airport = set(pts)
    pts.update({w.id: (w.lat, w.lon) for w in waypoints.itertuples()})
    rows = []
    for u in pts:
        for v in pts:
            if u == v or (u in is_airport and v in is_airport):
                continue  # pas de tronçon direct entre deux aéroports
            d = distance_nm(*pts[u], *pts[v])
            if d <= MAX_LEG_NM:
                rows.append(dict(
                    id=f"{u}-{v}", src=u, dst=v, distance_nm=round(d, 1),
                    bearing_deg=round(bearing_deg(*pts[u], *pts[v]), 1),
                    source="simule:regle_distance",
                ))
    return pd.DataFrame(rows), pts


# ----------------------------------------------------------------------------
# 4. Appareils : performances de croisière par niveau (modèle OpenAP)
# ----------------------------------------------------------------------------
def build_aircraft():
    rows = []
    for typ in ("A320", "A333"):
        ac = prop.aircraft(typ)
        ff = FuelFlow(ac=typ)
        mass = REF_MASS_RATIO * ac["mtow"]
        mach = ac["cruise"]["mach"]
        tas, flow, climb = [], [], []
        for fl in LEVELS:
            h_m = fl * 100 * aero.ft
            v_kt = aero.mach2tas(mach, h_m) / aero.kts
            cruise = ff.enroute(mass=mass, tas=v_kt, alt=fl * 100, vs=0)      # kg/s
            climbing = ff.enroute(mass=mass, tas=v_kt, alt=fl * 100, vs=1000)  # 1 000 ft/min
            tas.append(round(float(v_kt), 1))
            flow.append(round(float(cruise) * 3600))
            climb.append(float(climbing - cruise) * 120)  # 2 000 ft à 1 000 ft/min = 120 s
        rows.append(dict(
            type=typ, name=ac["aircraft"], mtow_kg=ac["mtow"],
            fuel_capacity_kg=round(ac["mfc"] * JET_A1_KG_PER_L),  # OpenAP donne des litres
            ceiling_fl=int(ac["ceiling"] / aero.ft / 100), cruise_mach=mach,
            ref_mass_kg=round(mass), min_runway_m=MIN_RUNWAY_M[typ],
            levels=json.dumps(LEVELS), tas_kt=json.dumps(tas),
            fuel_flow_kgh=json.dumps(flow),
            climb_penalty_kg=round(sum(climb) / len(climb)),  # surcoût moyen pour +2 000 ft
            source="reel:OpenAP (modele) ; min_runway_m = hypothese",
        ))
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
# 5. Zones, météo, règlements, scénarios (SIMULÉS)
# ----------------------------------------------------------------------------
def box(lat_min, lat_max, lon_min, lon_max):
    return [[lat_min, lon_min], [lat_min, lon_max], [lat_max, lon_max], [lat_max, lon_min]]


SCENARIOS = [
    dict(id="NOMINAL", label="Nominal", t="2026-12-01T08:00:00",
         description="Aucune météo significative, aucune zone activée."),
    dict(id="ORAGE", label="Orage", t="2026-12-02T08:00:00",
         description="Cumulonimbus en mer Tyrrhénienne (FL000-380), turbulence au-dessus, "
                     "courant-jet de nord-ouest sur le sud-est de la France et turbulence légère dessous."),
    dict(id="FERMETURE", label="Fermeture", t="2026-12-03T08:00:00",
         description="Zone restreinte activée à l'ouest de la Corse ; niveaux hauts régulés "
                     "sur le sud de la France."),
    dict(id="INFAISABLE", label="Orage sur Rome", t="2026-12-04T08:00:00",
         description="Orage sur la région de Rome à tous les niveaux : Fiumicino inaccessible."),
    dict(id="NUIT", label="Nuit", t="2026-12-05T21:30:00",
         description="Paris-CDG fermé pour la nuit, couvre-feu à Orly à 23 h 30, Monastir fermé, "
                     "exercice militaire en mer Tyrrhénienne au-dessus de FL350."),
]


def day(scenario_id):
    d = next(s["t"] for s in SCENARIOS if s["id"] == scenario_id)[:10]
    return f"{d}T00:00:00", f"{d}T23:59:00"


AIRSPACE = [  # id, nom, type, plancher, plafond, capacité (vols/h), polygone
    ("Z_TUN", "Tunisie nord (simulée)", "FIR", 0, 999, 60, box(35.0, 38.5, 7.0, 12.5)),
    ("Z_MED", "Méditerranée ouest (simulée)", "FIR", 0, 999, 20, box(38.5, 43.5, 6.0, 10.5)),
    ("Z_TYR", "Tyrrhénienne (simulée)", "FIR", 0, 999, 25, box(38.5, 43.5, 10.5, 15.0)),
    ("Z_ITA_N", "Italie nord (simulée)", "FIR", 0, 999, 35, box(43.5, 47.0, 8.0, 14.0)),
    ("Z_FRA_S", "France sud (simulée)", "FIR", 0, 999, 40, box(43.5, 46.5, 0.0, 8.0)),
    ("Z_FRA_N", "France nord (simulée)", "FIR", 0, 999, 50, box(46.5, 50.0, 0.0, 8.5)),
    ("R_COR", "Zone restreinte ouest Corse (simulée)", "RESTREINTE", 0, 999, 0,
     box(41.5, 43.0, 6.0, 8.3)),
]

WEATHER = [  # id, phénomène, sévérité, base, sommet, vent (direction d'où il vient, kt), scénario, polygone
    ("W_CB_TYR", "Cumulonimbus", 3, 0, 380, 0, 0, "ORAGE", box(38.5, 41.0, 9.8, 12.2)),
    ("W_TURB_TYR", "Turbulence modérée", 2, 381, 999, 0, 0, "ORAGE", box(38.5, 41.0, 9.8, 12.2)),
    ("W_JET_FRA", "Courant-jet", 0, 350, 999, 330, 100, "ORAGE", box(43.5, 47.5, 2.0, 8.0)),
    ("W_TURB_JET", "Turbulence légère", 1, 330, 349, 0, 0, "ORAGE", box(43.5, 47.5, 2.0, 8.0)),
    ("W_CB_ROME", "Cumulonimbus", 3, 0, 999, 0, 0, "INFAISABLE", box(40.8, 42.8, 11.2, 13.3)),
]

ALWAYS = ("2026-01-01T00:00:00", "2027-12-31T23:59:00")


def window(when):
    """Période de validité : None = permanente, identifiant de scénario = ce jour-là,
    couple (début, fin) = période explicite."""
    if when is None:
        return ALWAYS
    return day(when) if isinstance(when, str) else when


REGULATIONS = [
    # id, portée, type, fl_min, fl_max, période (voir window), texte, référence,
    # type et id de l'objet soumis, appareils concernés
    ("REG_SEMI", "internationale", "SEMICIRCULAIRE", None, None, None,
     "Niveaux impairs pour une route vers l'est (000-179), pairs vers l'ouest (180-359).",
     "OACI Annexe 2, appendice 3 (cadre reel, application simplifiee)", None, None, "A320;A333"),
    ("REG_R_COR", "espace aerien", "FERMETURE", 0, 999, "FERMETURE",
     "Zone restreinte ouest Corse activée : traversée interdite à tous les niveaux.",
     "simule", "AirspaceZone", "R_COR", "A320;A333"),
    ("REG_FRA_S_HAUT", "locale", "BANDE_INTERDITE", 360, 999, "FERMETURE",
     "Régulation de capacité : FL360 et au-dessus fermés sur la France sud.",
     "simule", "AirspaceZone", "Z_FRA_S", "A320;A333"),
    # --- Règles permanentes
    ("REG_RVSM", "internationale", "RVSM", None, None, None,
     "Entre FL290 et FL410, niveaux espacés de 1 000 ft (séparation verticale réduite).",
     "OACI, RVSM (cadre reel, application simplifiee)", None, None, "A320;A333"),
    ("REG_DTMB_GROS", "locale", "AIRPORT_BAN", None, None, None,
     "Monastir : gros-porteurs non admis (aire de stationnement insuffisante).",
     "simule", "Airport", "DTMB", "A333"),
    ("REG_MED_GROS", "espace aerien", "BANDE_INTERDITE", 380, 999, None,
     "Méditerranée ouest : FL380 et au-dessus interdits aux gros-porteurs.",
     "simule", "AirspaceZone", "Z_MED", "A333"),
    # --- Scénario Nuit : règles valables à certaines heures
    ("REG_LFPG_FERME", "locale", "AIRPORT_BAN", None, None, ("2026-12-05T21:00:00", "2026-12-06T06:00:00"),
     "Paris-CDG fermé pour travaux de nuit, de 21 h à 6 h.",
     "simule", "Airport", "LFPG", "A320;A333"),
    ("REG_LFPO_NUIT", "locale", "AIRPORT_BAN", None, None, ("2026-12-05T23:30:00", "2026-12-06T05:00:00"),
     "Paris-Orly : couvre-feu de 23 h 30 à 5 h.",
     "simule", "Airport", "LFPO", "A320;A333"),
    ("REG_DTMB_NUIT", "locale", "AIRPORT_BAN", None, None, ("2026-12-05T21:00:00", "2026-12-06T05:00:00"),
     "Monastir fermé la nuit, de 21 h à 5 h.",
     "simule", "Airport", "DTMB", "A320;A333"),
    ("REG_TYR_MIL", "espace aerien", "BANDE_INTERDITE", 350, 999, ("2026-12-05T18:00:00", "2026-12-06T02:00:00"),
     "Exercice militaire en mer Tyrrhénienne : FL350 et au-dessus interdits.",
     "simule", "AirspaceZone", "Z_TYR", "A320;A333"),
]


def build_zones_and_rules():
    air = pd.DataFrame([dict(id=i, name=n, kind=k, fl_lower=lo, fl_upper=up,
                             capacity_per_h=c, polygon=json.dumps(p), source="simule")
                        for i, n, k, lo, up, c, p in AIRSPACE])
    wx = pd.DataFrame([dict(id=i, phenomenon=ph, severity=s, fl_base=b, fl_top=t,
                            wind_dir_deg=wd, wind_kt=wk, valid_from=day(sc)[0],
                            valid_to=day(sc)[1], polygon=json.dumps(p), source="simule")
                       for i, ph, s, b, t, wd, wk, sc, p in WEATHER])
    reg = pd.DataFrame([dict(id=i, scope=sc, kind=k, fl_min=a, fl_max=b,
                             valid_from=window(scn)[0], valid_to=window(scn)[1],
                             text=txt, source_ref=ref, subject_type=st, subject_id=sid,
                             applies_to=ap,
                             source="simule" if ref == "simule" else "reel:cadre OACI")
                        for i, sc, k, a, b, scn, txt, ref, st, sid, ap in REGULATIONS])
    return air, wx, reg


def build_crosses(legs, pts, air, wx):
    """Part de chaque tronçon dans chaque zone (calcul géométrique fait une fois ici)."""
    rows = []
    for zone_type, zones in (("AirspaceZone", air), ("WeatherZone", wx)):
        for z in zones.itertuples():
            poly = json.loads(z.polygon)
            for l in legs.itertuples():
                f = fraction_inside(*pts[l.src], *pts[l.dst], poly)
                if f > 0:
                    rows.append(dict(leg=l.id, zone_type=zone_type, zone=z.id,
                                     fraction=round(f, 3)))
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------
# 6. Routes de référence et vols (simulés)
# ----------------------------------------------------------------------------
def build_routes_and_flights(legs, aircraft):
    g = nx.DiGraph()
    for l in legs.itertuples():
        g.add_edge(l.src, l.dst, w=l.distance_nm, id=l.id)
    transit_ok = lambda n: len(n) != 4  # les aéroports (4 lettres OACI) ne sont pas des points de transit
    a320 = aircraft.set_index("type").loc["A320"]
    tas = json.loads(a320.tas_kt)[len(LEVELS) // 2]
    routes, route_legs, flights = [], [], []
    num = 101
    for dep, arr in PAIRS:
        sub = g.subgraph([n for n in g if transit_ok(n) or n in (dep, arr)])
        path = nx.dijkstra_path(sub, dep, arr, weight="w")  # route la plus courte en distance
        dist = nx.path_weight(sub, path, weight="w")
        rid = f"REF_{dep}_{arr}"
        routes.append(dict(id=rid, name=f"Référence {dep}-{arr}", kind="reference",
                           dep=dep, arr=arr, distance_nm=round(dist, 1),
                           source="simule:plus_courte_distance"))
        for k in range(len(path) - 1):
            route_legs.append(dict(route=rid, seq=k + 1, leg=g[path[k]][path[k + 1]]["id"]))
        planned_min = 5 * round((dist / tas * 60 + 5) / 5)  # durée de la route de référence + 5 min de marge
        for sc in SCENARIOS:
            std = pd.Timestamp(sc["t"])
            flights.append(dict(
                id=f"SIM{num}_{sc['id']}", callsign=f"SIM{num}", dep=dep, arr=arr,
                aircraft="A320", route=rid, std=std.isoformat(),
                sta=(std + pd.Timedelta(minutes=planned_min)).isoformat(),
                dep_delay_min=0 if sc["id"] == "NOMINAL" else 15, scenario=sc["id"],
                source="simule"))
        num += 1
    return pd.DataFrame(routes), pd.DataFrame(route_legs), pd.DataFrame(flights)


def main():
    airports = build_airports()
    waypoints = build_waypoints(airports)
    legs, pts = build_legs(airports, waypoints)
    aircraft = build_aircraft()
    air, wx, reg = build_zones_and_rules()
    crosses = build_crosses(legs, pts, air, wx)
    routes, route_legs, flights = build_routes_and_flights(legs, aircraft)
    tables = dict(airports=airports, waypoints=waypoints, legs=legs, aircraft=aircraft,
                  airspace_zones=air, weather_zones=wx, regulations=reg, crosses=crosses,
                  routes=routes, route_legs=route_legs, flights=flights,
                  scenarios=pd.DataFrame(SCENARIOS))
    for name, df in tables.items():
        df.to_csv(OUT / f"{name}.csv", index=False, encoding="utf-8")
        print(f"{name:15s} {len(df):4d} lignes")


if __name__ == "__main__":
    main()

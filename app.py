"""Tableau de bord d'aide à la décision pour la gestion de vols.

Lancement : streamlit run app.py
Les données viennent de Neo4j si le fichier .env est rempli, sinon des fichiers CSV.
L'interface est dans ui/ ; les calculs sont dans src/.
"""
import logging
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import streamlit as st

RACINE = Path(__file__).resolve().parent
for dossier in (RACINE, RACINE / "src"):
    if str(dossier) not in sys.path:
        sys.path.insert(0, str(dossier))

from explication import risque_evite  # noqa: E402
from ui import barre_laterale, calculs, composants as ui, conformite, onglets, pourquoi_route, theme  # noqa: E402
from ui.horaires import hhmm  # noqa: E402
from ui.format import niveaux, num, route  # noqa: E402

TITRE = "Aide à la décision pour la gestion de vols"
st.set_page_config(page_title=TITRE, page_icon=":material/flight_takeoff:", layout="wide")


def contexte():
    """Rassemble tout ce que l'interface doit savoir du vol étudié."""
    airports, waypoints, flights, scen = calculs.static_data()
    ap_by = {a["icao"]: a for a in airports}
    flight, scenario, ac, lam, sev_max, tiles = barre_laterale.afficher(flights, scen, ap_by)
    dep, arr, retard = flight["dep"], flight["arr"], flight["dep_delay_min"]
    planned = (flight["sta"] - flight["std"]).total_seconds() / 60
    c = SimpleNamespace(flight=flight, scenario=scenario, ac=ac, lam=lam, sev_max=sev_max, tiles=tiles, dep=dep,
                        arr=arr, planned=planned, flights=flights, scen=scen, ap_by=ap_by,
                        iata={k: a["iata"] for k, a in ap_by.items()},
                        pos={w["id"]: (w["lat"], w["lon"]) for w in waypoints},
                        depart=flight["std"] + timedelta(minutes=retard))
    c.res = calculs.solve(ac, dep, arr, scenario["id"], lam, sev_max, retard, planned)
    c.nominal = calculs.solve(ac, dep, arr, "NOMINAL", lam, sev_max, 0, planned)
    c.legs_now = calculs.legs_at(scenario["t"])
    c.ref_legs = calculs.graph().route_legs(flight["route"])
    c.ref_points = [dep] + [l.split("-")[1] for l in c.ref_legs]
    optimale = c.res["result"]["legs"] if c.res["feasible"] else []
    c.sous_graphe = calculs.flight_subgraph(flight["id"], ac, scenario["id"],
                                            tuple(dict.fromkeys(c.ref_legs + optimale)))
    # « Pourquoi cette route ? » : un seul calcul (mis en cache), lu par le bandeau et par l'encadré
    c.pourquoi = explication_sure(c, retard) if c.res["feasible"] else None
    c.passages = heures_de_passage(c)
    c.verifs, c.alertes = conformite.verifications(c), conformite.alertes(c)
    return c


def explication_sure(c, retard):
    """En cas d'échec, l'explication est absente : l'encadré le dit et la carte « Risque évité » est masquée."""
    try:
        return pourquoi_route.explication(c.ac, c.dep, c.arr, c.scenario["id"], tuple(c.lam), c.sev_max, retard,
                                          tuple(c.ref_legs))
    except Exception:
        logging.getLogger("vols").exception("Explication de la route indisponible")
        return None


def heures_de_passage(c):
    """Heure à chaque point : départ réel plus les durées de tronçon calculées par le modèle."""
    if not c.res["feasible"]:
        return {}
    h, sortie = c.depart, {c.dep: c.depart}
    for s, p in zip(c.res["result"]["steps"], c.res["result"]["points"][1:]):
        h += timedelta(minutes=s["time_min"])
        sortie[p] = h
    return sortie


def entete(c):
    ui.entete(TITRE, [("Vol", f"{c.flight['callsign']} · {c.iata[c.dep]} → {c.iata[c.arr]}"),
                      ("Scénario", c.scenario["label"]), ("Appareil", barre_laterale.APPAREILS[c.ac])])


def synthese(c):
    """La réponse en une phrase : réalisable ou non, quelle route, conforme ou non."""
    niveau, titre = conformite.verdict(c)
    if not c.res["feasible"]:
        causes = [conformite.cause_claire(c, x) for x in c.res["cut"]["causes"]]
        texte = f"<div>Cause : {causes[0]}</div>" if len(causes) == 1 else \
            "Causes :<ul>" + "".join(f"<li>{x}</li>" for x in causes) + "</ul>"
        ui.verdict(niveau, titre, f"{texte}<div>{conformite.degagement(c)}</div>")
        return
    r, late = c.res["result"], c.flight["dep_delay_min"]
    corps = (f"<b>Route proposée : {route(r['points'])}</b>, {niveaux(r['levels'])}. Départ {hhmm(c.depart)}"
             f"{f' (retard de {late} min)' if late else ''}, arrivée {hhmm(conformite.heure_arrivee(c))}.")
    if c.scenario["id"] == "INFAISABLE":
        corps += " Ce scénario bloque l'accès à Rome ; ce vol reste réalisable."
    ui.verdict(niveau, titre, corps)


def indicateurs(c):
    """Les chiffres clés, avec leur écart au même vol sans perturbation ; « Risque évité » s'il est calculable."""
    r, n = c.res["result"], c.nominal.get("result")
    compare = n is not None and c.scenario["id"] != "NOMINAL"

    def ecart(k, unite="", nd=0, echelle=1):
        return ui.ecart((r[k] - n[k]) / echelle, unite, nd) if compare else "<span class='ecart'>valeur nominale</span>"
    retard = "<span class='ecart mieux'>à l'heure</span>" if r["delay_min"] < 0.5 else \
        f"<span class='ecart pire'>▲ {num(r['delay_min'])} min de retard</span>"
    cartes = [
        ("Carburant", num(r["fuel_kg"]), "kg", ecart("fuel_kg", "kg"),
         "Kérosène brûlé pendant le vol, sans compter la réserve."),
        ("Durée de vol", num(r["time_min"]), "min", ecart("time_min", "min", 1), "Temps de vol sur la route proposée."),
        ("CO₂", num(r["co2_kg"] / 1000, 1), "t", ecart("co2_kg", "t", 1, 1000),
         "Gaz carbonique émis : 3,16 kg par kg de kérosène."),
        ("Arrivée", hhmm(conformite.heure_arrivee(c)), "", retard, "Heure d'arrivée comparée à l'horaire prévu."),
        ("Risque météo", num(r["risk"], 2), "", ecart("risk", "", 2),
         "Heures passées en zone dangereuse, pondérées par la sévérité ; 0 = aucune."),
        ("Turbulence", num(r["comfort_min"]), "min", ecart("comfort_min", "min"),
         "Temps passé dans des zones agitées.")]
    evite = risque_evite(c.pourquoi)
    if evite is not None:                   # sinon la carte est masquée
        cartes.append(("Risque évité", num(evite["valeur"], 2), "", ligne_risque_evite(evite), AIDE_RISQUE_EVITE))
    ui.indicateurs(cartes)


AIDE_RISQUE_EVITE = ("Risque météo de la route de référence (tronçons enregistrés dans le graphe, meilleurs niveaux "
                     "permis) moins celui de la route proposée. Mettre le poids du risque à zéro ne supprime pas les "
                     "contraintes de sécurité : les zones infranchissables restent interdites.")


def ligne_risque_evite(e):
    if e["meme_route"] and abs(e["valeur"]) < 0.005:
        return "<span class='ecart'>= route de référence</span>"
    if abs(e["valeur"]) < 0.005:
        return "<span class='ecart'>= référence</span>"
    if e["valeur"] > 0:
        return f"<span class='ecart mieux'>▼ réf. {num(e['reference'], 2)} → {num(e['retenue'], 2)}</span>"
    return "<span class='ecart pire'>▲ risque pris en plus</span>"


@ui.zone_sure
def main():
    theme.appliquer()
    c = contexte()
    entete(c)
    synthese(c)
    if c.res["feasible"]:
        indicateurs(c)
    for onglet, (_, dessiner) in zip(st.tabs([nom for nom, _ in onglets.TOUS]), onglets.TOUS):
        with onglet:
            dessiner(c)


main()

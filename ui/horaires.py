"""Horaires du vol : prévu et calculé, au départ et à l'arrivée, avec une seule règle d'arrondi.

Règle : toute heure affichée est arrondie à la minute la plus proche (09:05:47 → 09:06), comme les retards
(15,79 min → 16 min). Ainsi « arrivée calculée − arrivée prévue » se lit sur l'écran et vaut le retard affiché.
Les calculs (conformité, aéroport ouvert à l'heure d'arrivée) gardent les heures exactes.
"""
from datetime import timedelta

import streamlit as st

from ui import composants as ui, conformite
from ui.format import num


def minute_proche(h):
    """Arrondi à la minute la plus proche, demi-minute vers le haut."""
    h = h + timedelta(seconds=30)
    return h.replace(second=0, microsecond=0)


def hhmm(h):
    return f"{minute_proche(h):%H:%M}"


def horaires(c):
    """Les six valeurs. Arrivée calculée et retard à l'arrivée : None si aucune route n'est possible."""
    ok = c.res["feasible"]
    return dict(depart_prevu=c.flight["std"], depart_calcule=c.depart, arrivee_prevue=c.flight["sta"],
                arrivee_calculee=conformite.heure_arrivee(c) if ok else None,
                retard_depart_min=c.flight["dep_delay_min"],
                retard_arrivee_min=c.res["result"]["delay_min"] if ok else None)


def _retard(x):
    if x is None:
        return "–"
    return "à l'heure" if x < 0.5 else f"{num(x)} min"


def tableau(c):
    h = horaires(c)
    st.subheader("Horaires")
    ui.tableau([("", "nw"), ("Prévu", "n"), ("Calculé", "n"), ("Retard", "n")], [
        ["Départ", hhmm(h["depart_prevu"]), hhmm(h["depart_calcule"]), _retard(h["retard_depart_min"])],
        ["Arrivée", hhmm(h["arrivee_prevue"]),
         hhmm(h["arrivee_calculee"]) if h["arrivee_calculee"] else "–", _retard(h["retard_arrivee_min"])]])
    st.caption("Départ calculé : départ prévu plus le retard du scénario. Arrivée calculée : départ calculé plus "
               "la durée de vol du modèle. Heures arrondies à la minute la plus proche, comme les retards.")

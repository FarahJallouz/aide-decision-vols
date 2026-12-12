"""Onglet « Plusieurs vols » : des vols se partagent la capacité de l'espace aérien (src/traffic.py)."""
import streamlit as st

import retards as rt
import traffic
from ui import calculs, composants as ui, graphiques as gr, graphiques_retards as gret
from ui.composants import zone_sure
from ui.format import num, route, signe, ville


@st.cache_data(show_spinner="Répartition des vols…")
def planifier(scenario_id, ac, lam, n_vols, capacite):
    """Plan optimal et plan « premier arrivé, premier servi », en types simples (mis en cache)."""
    kg, t = calculs.graph(), calculs.time_of(scenario_id)
    options, bloques = traffic.build_options(kg, t, n_vols, ac_type=ac, lam=lam)
    out = dict(bloques=len(bloques), liaisons=sorted({p for _, p in bloques}), optimal=None, regle=None)
    if not options:
        return out
    cap = traffic.capacities(kg, capacite)
    relaxe = traffic.optimize(options, cap, integer=False)
    seuls = rt.seuls(options)
    for cle, plan in (("optimal", traffic.optimize(options, cap)), ("regle", traffic.first_come(options, cap))):
        if plan:
            out[cle] = dict(traffic.summary(plan, options), **rt.retards(plan, options), valeur=plan["value"],
                            charge=traffic.load(plan["chosen"]),
                            vols=[(o.flight, o.pair, o.delay, rt.retard_arrivee(o, seuls[o.flight]), o.points,
                                   o.fuel_kg) for o in plan["chosen"]])
    out.update(cap=cap, noms={r["zone"]: r["name"].replace(" (simulée)", "") for r in kg.sectors()},
               borne=relaxe["value"] if relaxe else None)
    return out


@st.cache_data(show_spinner="Retards selon la capacité…")
def courbe_capacite(scenario_id, ac, lam, n_vols):
    """Retards cumulés des deux méthodes à 100, 80, 60 et 40 % de capacité (mis en cache)."""
    kg, t = calculs.graph(), calculs.time_of(scenario_id)
    options, _ = traffic.build_options(kg, t, n_vols, ac_type=ac, lam=lam)
    return rt.courbe(kg, options) if options else []


@zone_sure
def plusieurs_vols(c):
    ui.role("À quoi sert cet onglet : répartir plusieurs vols quand l'espace aérien ne peut pas tous les accueillir.")
    g, d = st.columns(2, gap="medium")
    n = g.slider("Nombre de vols en deux heures", 12, 48, 36, 3)
    pct = d.slider("Capacité disponible dans chaque secteur (%)", 30, 100, 60, 10)
    r = planifier(c.scenario["id"], c.ac, c.lam, n, pct / 100)
    if r["bloques"]:
        noms = ", ".join(f"{ville(a)} → {ville(b)}" for a, b in r["liaisons"])
        st.info(f"{r['bloques']} vols n'ont aucune route dans ce scénario et ne sont pas planifiés : {noms}.")
    opt, fcfs = r["optimal"], r["regle"]
    if opt is None:
        if r["bloques"] < n:
            st.warning(f"Aucun plan ne respecte les capacités, même en retardant les vols de {traffic.DELAYS[-1]} min.")
        return
    st.subheader("Décider ensemble ou chacun son tour")
    _comparaison(opt, fcfs)
    st.subheader("Charge des secteurs, plan optimal")
    secteurs = sorted(r["cap"], key=lambda z: r["noms"][z])
    fig = gr.charge(opt["charge"], r["cap"], secteurs, r["noms"], c.scenario["t"], traffic.PERIOD_MIN)
    st.plotly_chart(fig, width="stretch", theme=None, config=gr.CONFIG, key="charge")
    st.caption("Vols entrant dans le secteur par demi-heure, sur le maximum autorisé. Corail : secteur saturé.")
    _detail(c, opt)
    entier = r["borne"] is not None and abs(opt["valeur"] - r["borne"]) < 1e-6
    st.caption("Programme linéaire en variables binaires (SCIP) : un seul choix de route et de retard par vol. "
               + ("Ici, la relaxation linéaire donne la même valeur. " if entier else "")
               + "Trafic, secteurs et capacités simulés ; météo figée à l'heure du scénario.")
    _courbe(c, n)


def _comparaison(opt, fcfs):
    lignes = []
    for nom, p in (("Décision commune (optimum)", opt), ("Premier arrivé, premier servi", fcfs)):
        if p is None:
            lignes.append([nom, "<span class='pire'>Bloqué : un vol n'a plus de place</span>"] + ["–"] * 4)
            continue
        lignes.append([nom, f"+{num(abs(p['cost_pct']), 1)} %", f"{num(p['depart_min'])} min",
                       f"{num(p['arrivee_min'], 1)} min", f"{num(p['max_delay_min'])} min", num(p["n_rerouted"]),
                       f"{signe(p['extra_fuel_kg'])} kg"])
    ui.tableau([("Méthode", ""), ("Surcoût total", "n"), ("Retard cumulé au départ (attente au sol)", "n"),
                ("Retard cumulé à l'arrivée", "n"), ("Attente maximale au sol", "n"),
                ("Vols déroutés", "n"), ("Carburant en plus", "n")], lignes, 0)
    st.caption("Surcoût : écart avec la situation où chaque vol serait seul dans le ciel. "
               "Retard au départ : attente au sol imposée par la capacité. Retard à l'arrivée : cette attente plus "
               "l'allongement du vol quand il prend une route plus longue, par rapport au même vol seul.")


def _detail(c, opt):
    with st.expander(f"Détail des {len(opt['vols'])} vols"):
        ui.donnees([{"Vol": f + 1, "Liaison": f"{ville(p[0])} → {ville(p[1])}", "Attente au sol (min)": retard,
                     "Retard à l'arrivée (min)": round(arrivee, 1), "Route": route(points, c.iata),
                     "Carburant (kg)": round(fuel)}
                    for f, p, retard, arrivee, points, fuel in opt["vols"]])


def _courbe(c, n):
    st.subheader("Retards selon la capacité")
    points = courbe_capacite(c.scenario["id"], c.ac, c.lam, n)
    if not points:
        return
    g, d = st.columns(2, gap="medium")
    for col, cle, titre, k in ((g, "depart_min", "Retard cumulé au départ (attente au sol)", "dep"),
                               (d, "arrivee_min", "Retard cumulé à l'arrivée", "arr")):
        col.plotly_chart(gret.retards_selon_capacite(points, cle, titre), width="stretch", theme=None,
                         config=gr.CONFIG, key=f"retards_{k}")
    manque = [f"{p['capacite']:.0%}".replace("%", " %") for p in points if not (p["optimal"] and p["regle"])]
    st.caption(f"Même nombre de vols ({n}), même scénario. "
               + (f"Pas de point pour {', '.join(manque)} : aucun plan possible ou méthode bloquée. " if manque else "")
               + "Trafic, secteurs et capacités simulés.")

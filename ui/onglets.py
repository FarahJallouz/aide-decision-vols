"""Contenu des onglets. `c` : contexte du vol étudié (voir app.py)."""
import pandas as pd
import streamlit as st

import kg as kgmod
from ui import calculs, composants as ui, graphiques as gr, horaires, pourquoi_route, vue_graphe
from ui.composants import zone_sure
from ui.format import accents, num, route, unite, ville
from ui.plusieurs_vols import plusieurs_vols


def oui(b):
    return "oui" if b else "non"


def tracer(fig, cle, conteneur=st, config=gr.CONFIG):
    conteneur.plotly_chart(fig, width="stretch", theme=None, config=config, key=cle)


# ----------------------------------------------------------------------------
# 1. Vol et carte
# ----------------------------------------------------------------------------
@zone_sure
def vol_et_carte(c):
    ui.role("À quoi sert cet onglet : voir la route proposée, vérifier qu'elle est conforme et repérer les alertes.")
    gauche, droite = st.columns([1.6, 1], gap="medium")
    with gauche:
        reseau = st.checkbox("Afficher le réseau de tronçons (simulé)", True)
        tracer(gr.carte(c, reseau), "carte", config=gr.CONFIG_CARTE)
        if c.res["feasible"]:
            st.subheader("Profil vertical")
            tracer(gr.profil(c), "profil_vertical")
        pourquoi_route.encadre(c)
        _meteo_reelle(c)
        _detail_calcul(c)
    with droite:
        st.subheader("Conformité du vol")
        ui.liste(c.verifs)
        st.subheader("Alertes")
        ui.liste(c.alertes)
        horaires.tableau(c)
        if c.res["feasible"]:
            _plan_de_vol(c)


def _detail_calcul(c):
    with st.expander("Détail du calcul"):
        st.write(f"Réseau du vol : {c.res['n_nodes']} nœuds, {num(c.res['n_arcs'])} arcs autorisés, "
                 f"{num(c.res['n_blocked'])} arcs interdits. Niveaux étudiés : "
                 f"{', '.join(f'FL{x}' for x in c.res['levels'])}.")
        if not c.res["feasible"]:
            st.write(f"Preuve d'infaisabilité : les {c.res['cut']['n_blocked']} arcs qui sortent de la zone "
                     "atteignable sont tous interdits (coupe).")


def _plan_de_vol(c):
    r = c.res["result"]
    st.subheader("Plan de vol")
    dist = {l["leg"]: l["distance_nm"] for l in c.legs_now}

    def nom(p):
        return c.iata.get(p, p)
    lignes, cumul = [], 0.0
    for s, p in zip(r["steps"], r["points"][1:]):
        cumul += s["fuel_kg"]
        lignes.append([" → ".join(nom(x) for x in s["leg"].split("-")), f"FL{s['level']}", num(dist[s["leg"]]),
                       horaires.hhmm(c.passages[p]), num(cumul)])
    ui.tableau([("Tronçon", "nw"), ("Niveau", "nw"), ("Dist. (NM)", "n"), ("Passage", "n"),
                ("Carb. cumulé (kg)", "n")], lignes)
    st.caption("Passage : heure à la fin du tronçon. Carb. cumulé : carburant brûlé depuis le départ.")
    marge = c.res["aircraft"]["fuel_capacity_kg"] - r["fuel_kg"] - r["reserve_kg"]
    ui.html(f"<div class='marge'>Marge de carburant, réservoirs pleins et réserve déduite : "
            f"<b>{unite(marge, 'kg')}</b></div>")
    if st.button("Enregistrer la route dans le graphe", width="stretch"):
        rid = f"OPT_{c.flight['id']}"
        calculs.graph().save_route(rid, f"Optimisée {c.flight['callsign']} {c.scenario['id']}", c.dep, c.arr, r["legs"])
        st.success(f"Route {rid} enregistrée ({calculs.graph().backend}).")


def _meteo_reelle(c):
    with st.expander("Météo réelle aux aéroports"):
        st.caption("METAR du moment (aviationweather.gov), indépendant du scénario simulé.")
        if st.checkbox("Interroger le service"):
            metar = calculs.live_metar((c.dep, c.arr))
            for k in (c.dep, c.arr):
                st.code(metar.get(k) or f"{ville(k)} : METAR indisponible", wrap_lines=True, language=None)


# ----------------------------------------------------------------------------
# 2. Graphe Neo4j
# ----------------------------------------------------------------------------
@zone_sure
def graphe_neo4j(c):
    ui.role("À quoi sert cet onglet : voir comment le vol, les zones, la météo et les règlements sont reliés.")
    opt = tuple(c.res["result"]["legs"]) if c.res["feasible"] else ()
    gauche, droite = st.columns([3, 1], gap="medium")
    with gauche:
        st.iframe(vue_graphe.page(c.sous_graphe, opt, tuple(c.res["blocked_ids"])), height=600)
    with droite:
        st.subheader("Légende")
        ui.html(vue_graphe.legende())
        n = len({x["key"] for r in c.sous_graphe for x in (r["a"], r["b"])})
        st.caption(f"{n} nœuds et {len(c.sous_graphe)} relations, lus dans {calculs.graph().backend}. Faites glisser "
                   "les nœuds ; survolez-les pour le détail. La « route proposée » vient du modèle : elle n'entre dans "
                   "Neo4j qu'avec le bouton « Enregistrer la route dans le graphe ».")
    with st.expander("Requête Cypher utilisée"):
        st.code(kgmod.Q_FLIGHT_SUBGRAPH.strip(), language="cypher")
    st.header("Ce que le graphe permet de déduire")
    impact, aeroports = calculs.deductions(c.ac, c.dep, c.arr, c.scenario["id"], c.sev_max, c.flight["dep_delay_min"])
    _deductions(c, impact, aeroports)


def _deductions(c, impact, aeroports):
    q7 = calculs.level_compliance(c.flight["id"], c.ac, c.scenario["id"], tuple(c.res["levels"]))
    gauche, droite = st.columns([1, 1.6], gap="medium")
    with gauche:
        st.subheader("Niveaux conformes")
        ui.tableau([("Niveau", "nw"), ("Conforme", ""), ("Tronçons interdits", "n"), ("Règlement", "")],
                   [[f"FL{x['level']}", oui(not x["rules"]), x["blocked_legs"], ", ".join(x["rules"]) or "aucun"]
                    for x in q7])
        st.caption("Sur la route de référence, règlements seuls : la météo n'est pas comptée.")
    with droite:
        st.subheader("Aéroports de dégagement")
        ui.tableau([("Aéroport", "nw"), ("Utilisable", ""), ("Arrivée", "nw"), ("Distance (NM)", "n"), ("Motif", "")],
                   [[ville(a["icao"]), oui(a["ok"]), horaires.hhmm(a["eta"]) if a["eta"] else "impossible",
                     a["distance_nm"], a["reason"]] for a in aeroports])
        st.caption("Chaque aéroport est testé à l'heure où ce vol y arriverait. Distance à la destination prévue.")
    st.subheader("Portée des règlements actifs")
    ui.tableau([("Règlement", "nw"), ("Portée", ""), ("S'applique à", ""), ("Tronçons", "n"),
                ("Routes de référence", ""), ("Texte", "")],
               [[x["regulation"], accents(x["scope"]), x["subject"] or "tous les vols", x["legs"],
                 ", ".join(q.removeprefix("REF_").replace("_", " vers ") for q in sorted(x["routes"])) or "aucune",
                 x["text"]] for x in impact])
    with st.expander("Requêtes Cypher de déduction"):
        for titre, q in (("Q6, aéroport utilisable à une heure donnée", kgmod.Q6_AIRPORT_STATUS),
                         ("Q7, niveaux conformes d'une route", kgmod.Q7_LEVEL_COMPLIANCE),
                         ("Q8, portée des règlements", kgmod.Q8_RULE_IMPACT)):
            st.markdown(f"**{titre}**")
            st.code(q.strip(), language="cypher")


# ----------------------------------------------------------------------------
# 3. Arbitrages
# ----------------------------------------------------------------------------
@zone_sure
def arbitrages(c):
    ui.role("À quoi sert cet onglet : voir ce qu'on gagne et ce qu'on perd en changeant de route.")
    if not c.res["feasible"]:
        st.info("Aucune route n'est possible pour ce vol : il n'y a pas d'arbitrage à présenter.")
        return
    front, choix = c.res["front"], c.res["result"]
    eps, autres = calculs.compromis(c.ac, c.dep, c.arr, c.scenario["id"], c.sev_max, c.flight["dep_delay_min"],
                                    c.lam, front)
    gauche, droite = st.columns(2, gap="medium")
    with gauche:
        st.subheader("Carburant contre un autre critère")
        noms = {k: nom.split(" (")[0] for k, nom, _ in gr.CRITERES}
        utiles = [k for k, _, _ in reversed(gr.criteres_variables(front + eps)) if k != "fuel_kg"] or ["time_min"]
        critere = st.radio("Comparer le carburant à", utiles, format_func=noms.get, horizontal=True)
        tracer(gr.pareto(front, eps, autres, choix, critere), "pareto")
        st.caption("Plus bas et plus à gauche, c'est mieux. Les meilleurs compromis sont choisis sur ces deux critères "
                   "seulement ; la route proposée tient compte de tous.")
    with droite:
        st.subheader("Les critères ensemble")
        _paralleles(front, eps, choix)
    st.subheader("Les meilleurs compromis")
    _table_compromis(c, front, eps, choix)
    _eps_contrainte(c, front)


def _paralleles(front, eps, choix):
    axes = gr.criteres_variables(front + eps)
    if len(axes) < 2:
        st.info("Les solutions se valent sur presque tous les critères : rien à comparer ici.")
        return
    tracer(gr.paralleles(front, eps, choix), "paralleles")
    fixes = [x[1].split(" (")[0].lower() for x in gr.CRITERES if x not in axes]
    st.caption("Une ligne par solution ; plus bas sur chaque axe, c'est mieux."
               + (f" Non tracé car identique pour toutes : {', '.join(fixes)}." if fixes else ""))


def _table_compromis(c, front, eps, choix):
    sols = sorted([(s, "somme pondérée") for s in front] + [(s, "ε-contrainte") for s in eps],
                  key=lambda x: x[0]["fuel_kg"])
    actif = next((i for i, (s, _) in enumerate(sols)
                  if (s["legs"], s["levels"]) == (choix["legs"], choix["levels"])), None)
    ui.tableau([("Route", "nw"), ("Niveaux (FL)", "nw"), ("Carburant (kg)", "n"), ("Durée (min)", "n"), ("Risque", "n"),
                ("Turbulence (min)", "n"), ("CO₂ (kg)", "n"), ("Trouvée par", "nw")],
               [[route(s["points"], c.iata), "/".join(map(str, s["levels"])), num(s["fuel_kg"]), num(s["time_min"], 1),
                 num(s["risk"], 2), num(s["comfort_min"], 1), num(s["co2_kg"]), m] for s, m in sols], actif)
    st.caption("Ligne bleutée : la route proposée. La somme pondérée (poids balayés par pas de 0,1) ne trouve que "
               "l'enveloppe convexe du front ; l'ε-contrainte (8 seuils par critère) trouve aussi d'autres points.")


def _eps_contrainte(c, front):
    with st.expander("Extension : méthode ε-contrainte sur le risque météo"):
        risques = sorted({round(s["risk"], 3) for s in front})
        if len(risques) < 2:
            st.info("Toutes les solutions ont le même risque : la contrainte n'apporte rien ici. Essayez le scénario "
                    "Orage sur le vol Tunis → Rome.")
            return
        eps = st.slider("Risque maximal autorisé (ε)", 0.0, float(risques[-1]), float(round(risques[-1] / 2, 2)), 0.01)
        ui.donnees(calculs.eps_demo(c.ac, c.dep, c.arr, c.scenario["id"], c.sev_max, eps))
        st.caption("Minimiser le carburant sous la contrainte risque ≤ ε. La contrainte casse l'unimodularité : la "
                   "relaxation linéaire peut mélanger deux routes, ce qu'aucun avion ne peut voler ; les variables "
                   "binaires rétablissent une route.")


# ----------------------------------------------------------------------------
# 4. Scénarios
# ----------------------------------------------------------------------------
@zone_sure
def scenarios(c):
    ui.role("À quoi sert cet onglet : comparer le même vol, avec les mêmes préférences, dans les cinq situations.")
    cas = []
    for s in c.scen:
        f = next(x for x in c.flights if x["scenario"] == s["id"] and x["dep"] == c.dep and x["arr"] == c.arr)
        cas.append((s, calculs.solve(c.ac, c.dep, c.arr, s["id"], c.lam, c.sev_max, f["dep_delay_min"], c.planned)))
    base = next((r["result"] for s, r in cas if s["id"] == "NOMINAL" and r["feasible"]), None)
    st.subheader(f"{ville(c.dep)} → {ville(c.arr)}")
    _table_scenarios(c, cas, base)
    ok = [(s["label"], r["result"]) for s, r in cas if r["feasible"] and s["id"] != "NOMINAL"]
    if base and ok:
        st.subheader("Écart au nominal")
        for col, (k, titre, u, nd) in zip(st.columns(3), (("fuel_kg", "Carburant", "kg", 0),
                                                          ("time_min", "Durée", "min", 1),
                                                          ("delay_min", "Retard à l'arrivée", "min", 1))):
            fig = gr.barres_ecart([n for n, _ in ok], [r[k] - base[k] for _, r in ok], titre, u, nd)
            tracer(fig, f"ecart_{k}", col)
        st.caption("Vert : mieux que le nominal. Corail : moins bien. Les scénarios sans route possible n'y figurent pas.")
    _capacite(c)


def _table_scenarios(c, cas, base):
    lignes = []
    for s, r in cas:
        if not r["feasible"]:
            causes = ", ".join(x["id"] for x in r["cut"]["causes"])
            lignes.append([s["label"], f"<span class='pire'>Aucune route possible</span><small>{causes}</small>"]
                          + ["–"] * 6)
            continue
        x, compare = r["result"], base is not None and s["id"] != "NOMINAL"

        def cellule(k, nd, u):
            d = x[k] - base[k] if compare else 0
            return num(x[k], nd) + (f"<br>{ui.ecart(d, u, nd, '')}" if abs(d) >= 10 ** -nd / 2 else "")
        fl = "/".join(str(v) for v in dict.fromkeys(x["levels"]))
        lignes.append([s["label"], f"{route(x['points'], c.iata)}<small>FL {fl}</small>", cellule("fuel_kg", 0, "kg"),
                       cellule("time_min", 1, "min"), cellule("co2_kg", 0, "kg"), cellule("delay_min", 1, "min"),
                       cellule("risk", 2, ""), cellule("comfort_min", 1, "min")])
    actif = next(i for i, (s, _) in enumerate(cas) if s["id"] == c.scenario["id"])
    ui.tableau([("Scénario", "nw"), ("Route", ""), ("Carburant (kg)", "n"), ("Durée (min)", "n"), ("CO₂ (kg)", "n"),
                ("Retard à l'arrivée (min)", "n"), ("Risque", "n"), ("Turbulence (min)", "n")], lignes, actif)
    st.caption("Ligne bleutée : le scénario affiché. En couleur : l'écart au nominal.")


def _capacite(c):
    st.header("Capacité de l'espace aérien sur cette liaison")
    cap = calculs.capacity(c.ac, c.dep, c.arr, c.scenario["id"])
    noms = {z["id"]: z["name"].replace(" (simulée)", "") for z in c.res["zones"]}
    gauche, droite = st.columns([1, 2], gap="medium")
    with gauche:
        st.metric("Débit maximal", f"{cap['value']} vols/h", border=True)
        st.metric("Zones goulots", ", ".join(noms.get(z, z) for z in cap["cut"]) or "aucune", border=True)
    with droite:
        ui.tableau([("Zone", ""), ("Flot (vols/h)", "n"), ("Capacité (vols/h)", "n"), ("Saturée", "")],
                   [[noms.get(z, z), used, total, oui(used >= total)] for z, (used, total) in cap["usage"].items()])
    st.caption(f"Flot maximum de la zone {noms.get(cap['dep_zone'])} à la zone {noms.get(cap['arr_zone'])} "
               "(Ford-Fulkerson), égal à la capacité de la coupe minimale. Capacités simulées.")


# ----------------------------------------------------------------------------
# 5. Sensibilité
# ----------------------------------------------------------------------------
@zone_sure
def sensibilite(c):
    ui.role("À quoi sert cet onglet : mesurer ce que coûterait un détour, et vérifier que le calcul est exact.")
    if not c.res["feasible"]:
        st.info("Aucune route n'est possible pour ce vol : il n'y a pas de sensibilité à mesurer.")
        return
    gauche, droite = st.columns(2, gap="medium")
    with gauche:
        st.subheader("Coût d'un passage imposé par un point")
        det = pd.Series(c.res["detours"]).sort_values(ascending=False) / c.res["cost"] * 100
        tracer(gr.detours(list(det.values), list(det.index)), "detours")
        st.caption("Points bleus : la route proposée, dont le surcoût est nul (complémentarité). "
                   "Surcoût = d(s,u) + d(u,t) − d(s,t).")
    with droite:
        _dualite(c.res["duality"])
        _effet_risque(c)


def _dualite(du):
    st.subheader("Vérification de la dualité")

    def v(b):
        return "vérifiée" if b else "NON vérifiée"
    ui.tableau([("Propriété", ""), ("Résultat", "n")], [
        ["Valeur du primal (simplexe)", num(du["primal"], 6)], ["Valeur du dual (π_t − π_s)", num(du["dual"], 6)],
        ["Dualité forte", v(du["strong_duality"])], ["Réalisabilité duale (π_v − π_u ≤ c_uv)", v(du["dual_feasible"])],
        ["Complémentarité sur la route", v(du["complementary"])]])
    st.caption("Les potentiels π sont les distances de Dijkstra depuis le départ. Coût sans dimension.")


def _effet_risque(c):
    st.subheader("Effet du poids accordé au risque")
    xs, carb, risque = [], [], []
    for k in range(19):        # à 1, carburant et durée ne compteraient plus : la route serait arbitraire
        lr = k / 20
        lam = tuple(round((1 - lr) * x / 0.8, 4) for x in (0.45, 0.25)) + (lr, round((1 - lr) * 0.125, 4))
        r = calculs.solve(c.ac, c.dep, c.arr, c.scenario["id"], lam, c.sev_max, c.flight["dep_delay_min"],
                          c.planned)["result"]
        xs, carb, risque = xs + [lr], carb + [r["fuel_kg"]], risque + [r["risk"]]
    if max(carb) - min(carb) < 0.5 and max(risque) - min(risque) < 0.005:
        st.info("La route reste la même quel que soit ce poids. Pour le voir agir, essayez le scénario Orage sur le "
                "vol Tunis → Rome.")
        return
    actuel = c.lam[2] if _sur_la_courbe(c.lam) else None
    for nom, y, nd in (("Carburant (kg)", carb, 0), ("Risque météo", risque, 2)):
        fig = gr.courbe(xs, y, nom, "Poids du risque (λ₃)", marche=True, hauteur=200, nd=nd)
        if actuel is not None:
            gr.repere_vertical(fig, actuel, "votre réglage")
        tracer(fig, f"risque_{nd}")
    st.caption("Les autres poids gardent les proportions du profil Équilibré (45 : 25 : 10). "
               + (f"Trait pointillé : votre réglage actuel (λ₃ = {num(c.lam[2], 2)})." if actuel is not None else
                  "Votre réglage actuel n’a pas ces proportions : il n'est pas sur ces courbes."))


def _sur_la_courbe(lam):
    """Vrai si les poids de l'utilisateur appartiennent à la famille balayée (proportions du profil Équilibré)."""
    lr = lam[2]
    attendu = tuple(round((1 - lr) * x / 0.8, 4) for x in (0.45, 0.25)) + (lr, round((1 - lr) * 0.125, 4))
    return lr < 0.95 and all(abs(a - b) < 1e-3 for a, b in zip(attendu, lam))


# ----------------------------------------------------------------------------
# 6. Fiche appareil
# ----------------------------------------------------------------------------
@zone_sure
def fiche_appareil(c):
    ui.role("À quoi sert cet onglet : connaître l'avion utilisé et les aéroports où il peut se poser.")
    ac = c.res["aircraft"]
    st.subheader(ac["name"])
    valeurs = [("Masse max. au décollage", f"{num(ac['mtow_kg'] / 1000)} t"),
               ("Capacité carburant", f"{num(ac['fuel_capacity_kg'] / 1000, 1)} t"), ("Plafond", f"FL{ac['ceiling_fl']}"),
               ("Mach de croisière", num(ac["cruise_mach"], 2)), ("Piste minimale", f"{num(ac['min_runway_m'])} m")]
    for col, (nom, v) in zip(st.columns(5), valeurs):
        col.metric(nom, v, border=True, help="Hypothèse du projet, non issue d'une donnée constructeur."
                   if nom == "Piste minimale" else None)
    gauche, droite = st.columns(2, gap="medium")
    with gauche:
        for nom, cle in (("Débit carburant (kg/h)", "fuel_flow_kgh"), ("Vitesse propre (kt)", "tas_kt")):
            tracer(gr.courbe(ac["levels"], ac[cle], nom, "Niveau de vol (FL)"), f"perf_{cle}")
        st.caption(f"Modèle OpenAP, masse de référence {num(ac['ref_mass_kg'])} kg. Surcoût de montée de 2 000 ft : "
                   f"{ac['climb_penalty_kg']} kg.")
    with droite:
        st.subheader("Aéroports du réseau")
        ui.tableau([("Code", "nw"), ("Aéroport", ""), ("Piste (m)", "n"), ("Rôle", ""), ("Utilisable", "")],
                   [[a["icao"], a["name"], num(a["longest_runway_m"]), a["role"].replace("degagement", "dégagement"),
                     oui(a["icao"] in c.res["compatible"])] for a in c.ap_by.values()])
        st.subheader("Règles générales applicables")
        ui.tableau([("Règle", "nw"), ("Texte", ""), ("Source", "")],
                   [[r["id"], r["text"], accents(r["source_ref"])] for r in c.res["rules"]])


# ----------------------------------------------------------------------------
# 7. Graphe et données
# ----------------------------------------------------------------------------
PROVENANCE = [
    ("Aéroports : position, piste", "Réel", "OurAirports"), ("Balises VOR : position", "Réel", "OurAirports"),
    ("Distances et caps", "Calculé", "Orthodromie sur coordonnées réelles"),
    ("Performances de croisière", "Réel (modèle)", "OpenAP"),
    ("Facteur CO₂ : 3,16 kg par kg de kérosène", "Réel", "Méthodologie OACI"),
    ("METAR aux aéroports", "Réel, en direct", "aviationweather.gov"),
    ("Tronçons (qui relie qui)", "Simulé", "Règle de distance : moins de 230 NM"),
    ("Zones d'espace aérien, capacités", "Simulé", "Polygones du projet"),
    ("Météo en route, vent", "Simulé", "Scénarios du projet"),
    ("Règlements de zone", "Simulé", "Règles fictives ; cadre OACI réel"),
    ("Vols, horaires, piste minimale", "Simulé", "Hypothèses du projet")]


@zone_sure
def graphe_et_donnees(c):
    ui.role("À quoi sert cet onglet : savoir d'où viennent les données et distinguer le réel du simulé.")
    kg = calculs.graph()
    gauche, droite = st.columns([1.4, 1], gap="medium")
    with gauche:
        st.subheader("Ce qui est réel, ce qui est simulé")
        ui.tableau([("Élément", ""), ("Statut", "nw"), ("Source", "")], PROVENANCE)
    with droite:
        st.subheader("Contenu du graphe de connaissances")
        noeuds, rels = kg.counts()
        a, b = st.columns(2)
        with a:
            ui.tableau([("Nœud", ""), ("Nombre", "n")], [[x["label"], num(x["n"])] for x in noeuds])
        with b:
            ui.tableau([("Relation", ""), ("Nombre", "n")], [[x["label"], num(x["n"])] for x in rels])
        st.caption(f"Source : {kg.backend}. Un aéroport porte les deux labels Airport et Waypoint.")
    _realite()
    _requetes(c, kg)


def _realite():
    st.subheader("Le modèle face à la réalité")
    gauche, droite = st.columns([1.4, 1], gap="medium")
    lignes = calculs.allongements()
    direct, modele = (sum(x[k] for x in lignes) for k in ("direct", "route"))
    moyen = (modele / direct - 1) * 100
    with gauche:
        ui.tableau([("Liaison", "nw"), ("Trajet direct (NM)", "n"), ("Route du modèle (NM)", "n"), ("Allongement", "n")],
                   [[f"{ville(x['dep'])} → {ville(x['arr'])}", num(x["direct"]), num(x["route"]),
                     f"+{num(x['pct'], 1)} %"] for x in lignes]
                   + [["Ensemble", num(direct), num(modele), f"+{num(moyen, 1)} %"]])
        st.caption("Scénario nominal, A320. Trajet direct : orthodromie entre les deux aéroports.")
    with droite:
        st.markdown(f"Les routes du modèle sont en moyenne **{num(moyen, 1)} %** plus longues que le trajet direct. "
                    "Les vols réels en Europe l'étaient de **2,93 %** en moyenne en 2025 ([Eurocontrol]"
                    "(https://www.eurocontrol.int/performance/prb-monitoring/rp4/test/2025/ses-rp4/environment.html)"
                    ", indicateur KEA).")
        st.caption("Simple ordre de grandeur. Limite visible : Tunis → Rome fait un détour trop long par Cagliari, "
                   "car le réseau simulé y compte peu de points.")


def _requetes(c, kg):
    t = c.scenario["t"]
    st.subheader("Requêtes Cypher qui alimentent le modèle")
    st.caption(f"Résultats pour l'appareil {c.ac} à l'instant du scénario ({t:%d/%m/%Y %H:%M} UTC).")
    meteo = [l for l in c.legs_now if l["weather"]]
    for titre, requete, lignes in [
        ("Q1 · Aéroports compatibles avec l'appareil", kgmod.Q1_COMPATIBLE_AIRPORTS,
         pd.DataFrame({"icao": c.res["compatible"]})),
        ("Q2 · Tronçons touchés par la météo active", kgmod.Q2_LEGS_WEATHER,
         pd.DataFrame([dict(leg=l["leg"], distance_nm=l["distance_nm"],
                            zones=", ".join(w["zone"] for w in l["weather"])) for l in meteo])),
        ("Q3 · Bandes de niveaux interdites par la réglementation", kgmod.Q3_FORBIDDEN_BANDS,
         pd.DataFrame(c.res["bands"])),
        ("Q4 · Explication d'une alerte (route de référence)", kgmod.Q4_EXPLAIN, pd.DataFrame(kg.explain(c.ref_legs, c.scenario["t"], c.ac))),
        ("Q5 · Zones sensibles sur la route de référence", kgmod.Q5_ROUTE_ZONES,
         pd.DataFrame(kg.route_zones(c.flight["route"], t))),
        ("Q9 · Secteurs traversés et capacités (plusieurs vols)", kgmod.Q9_SECTORS.replace("$min_fraction", "0.1"),
         pd.DataFrame(kg.sectors())),
    ]:
        with st.expander(f"{titre} : {len(lignes)} ligne{'s' if len(lignes) > 1 else ''}"):
            st.code(requete.strip(), language="cypher")
            ui.donnees(lignes)


TOUS = [("Vol et carte", vol_et_carte), ("Graphe Neo4j", graphe_neo4j), ("Arbitrages", arbitrages),
        ("Scénarios", scenarios), ("Plusieurs vols", plusieurs_vols), ("Sensibilité", sensibilite),
        ("Fiche appareil", fiche_appareil), ("Graphe et données", graphe_et_donnees)]

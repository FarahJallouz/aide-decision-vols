"""Encadré « Pourquoi cette route ? » de l'onglet Vol et carte. Les calculs sont dans src/explication.py."""
import streamlit as st

from explication import INDICATEURS, compromis, pourquoi
from model import build_network
from ui import calculs, composants as ui
from ui.format import niveaux, num, route, signe, typo, ville

CRITERES = {"carburant": "au carburant", "duree": "à la durée", "risque": "au risque météo", "confort": "à la turbulence"}


@st.cache_data(show_spinner="Explication de la route…")
def explication(ac_type, dep, arr, scenario_id, lam, sev_max, dep_delay, ref_legs):
    """Même réseau et même coût que la route affichée (calculs.solve)."""
    kg, t = calculs.graph(), calculs.time_of(scenario_id)
    net = build_network(kg, ac_type, dep, arr, t, sev_max, dep_delay)
    return pourquoi(kg, net, t, lam, list(ref_legs), sev_max)


def _valeur(r, cle, nd):
    if cle == "co2_kg":
        return num(r[cle] / 1000, 2)
    return num(r[cle], nd)


def _ecart(d, cle, nd):
    if cle == "co2_kg":
        d, nd = d / 1000, 2
    if abs(d) < 10 ** -nd / 2:
        return "="
    return ui.ecart(d, "", nd, suffixe="")


def _resume(p):
    ref, ret = p["reference"], p["retenue"]
    if ref is None:
        return "Ce vol n'a pas de route de référence enregistrée dans le graphe."
    if not ref["faisable"]:
        causes = "; ".join(f"{c['text'].rstrip('.')} ({c['id']})" for c in ref["causes"]) or "aucun motif enregistré"
        return (f"La route de référence est <b>interdite</b> : {causes}. Le solveur retient la meilleure "
                "route permise.")
    if ref["meme_route"]:
        if [a["level"] for a in ref["arcs"]] == ret["levels"]:
            return "Le solveur garde la route de référence et ses meilleurs niveaux permis."
        return "Le solveur garde les tronçons de la route de référence ; il en change seulement les niveaux."
    contrib = ref["contributions"]
    gain = min(contrib, key=contrib.get)
    return (f"La route retenue coûte {num(-ref['ecarts']['cost'], 3)} de moins que la référence (coût du modèle, "
            f"sans unité), surtout grâce {CRITERES[gain]}.")


def _comparaison(p):
    ret, ref = p["retenue"], p["reference"]
    ok = ref is not None and ref["faisable"]
    lignes = [["Route", route(ret["points"]), route(ref["points"]) if ok else "—", ""],
              ["Niveaux", niveaux(ret["levels"]), niveaux(ref["levels"]) if ok else "—", ""]]
    for cle, lbl, u, nd in INDICATEURS:
        if cle == "co2_kg":
            u = "t"
        lignes.append([f"{lbl}{f' ({u})' if u else ''}", _valeur(ret, cle, nd),
                       _valeur(ref, cle, nd) if ok else "—",
                       _ecart(ref["ecarts"][cle], cle, nd) if ok else "—"])
    ui.tableau([("Indicateur", "nw"), ("Route retenue", ""), ("Référence", ""), ("Écart", "n")], lignes)
    st.caption("Référence : tronçons de la route enregistrée dans le graphe, aux meilleurs niveaux permis "
               "dans ce scénario. Écart = retenue − référence ; ▼ = mieux.")
    if ok and not ref["meme_route"]:
        c = ref["contributions"]
        st.caption("Écart de coût du modèle par critère (retenue − référence) : "
                   + ", ".join(f"{lbl} {signe(c[k], 3)}" for k, lbl in
                               (("carburant", "carburant"), ("duree", "durée"), ("risque", "risque"),
                                ("confort", "turbulence")))
                   + f" ; total {signe(ref['ecarts']['cost'], 3)}.")


def _justification(p):
    j, legs_ret = p["justification"], set(p["retenue"]["legs"])
    proches = [b for b in j["bloquantes"] if b["sur_reference"] or set(b["legs"]) & legs_ret]
    autres = len(j["bloquantes"]) - len(proches)
    lignes = [dict(niveau="alerte", titre=f"{b['text'].rstrip('.')} ({b['id']})",
                   texte=f"Contrainte bloquante : {num(b['n_arcs'])} arcs interdits, "
                         f"FL{b['levels'][0]}–FL{b['levels'][-1]}. "
                         f"{'Touche la route de référence ; ' if b['sur_reference'] else ''}{b['effet']}.")
              for b in proches]
    lignes += [dict(niveau="attention" if z["statut"] == "traversée" else "ok",
                    titre=f"{z['phenomenon']} ({z['zone']}) : {z['statut']}",
                    texte=f"Pénalité, pas une interdiction ({z['effet']}). Temps dans la zone : "
                          f"{num(z['min_retenue'], 1)} min sur la route retenue, "
                          f"{num(z['min_reference'], 1)} min sur la référence.")
               for z in j["penalites"]]
    st.markdown("**Contraintes et pénalités**")
    ui.liste(lignes, vide="Aucune zone ni aucun règlement actif sur ces routes.")
    n = j["n_arcs_interdits"]
    notes = [f"{num(n)} arc{'s' if n > 1 else ''} interdit{'s' if n > 1 else ''} dans tout le réseau du vol"]
    if autres:
        notes.append(f"dont {autres} motif{'s' if autres > 1 else ''} loin des deux routes")
    st.caption(typo(" ; ".join(notes) + "."))

    st.markdown("**Niveaux de vol**")
    texte = f"Niveaux permis : {', '.join(f'FL{x}' for x in j['niveaux_permis'])}"
    if j["niveaux_exclus"] and "SEMICIRCULAIRE" in j["regles"]:
        texte += f" (règle semi-circulaire : {', '.join(f'FL{x}' for x in j['niveaux_exclus'])} exclus)"
    chg = j["changements"]
    texte += ". " + ("Aucun changement de niveau en route." if not chg else
                     "Changements : " + " ; ".join(f"{c['sens']} de FL{c['de']} à FL{c['vers']} à {ville(c['point'])}"
                                                    for c in chg) + ".")
    ui.html(f"<p>{typo(texte)}</p>")


def _alternatives(p, codes):
    st.markdown("**Autres routes possibles**")
    if not p["alternatives_fiables"]:
        st.caption("Alternatives masquées : un contrôle de l'énumération a échoué.")
        return
    if not p["alternatives"]:
        st.caption("Aucune autre suite de tronçons n'est permise dans ce scénario.")
        return
    base = p["retenue"]["cost"]
    lignes = [[str(i + 2), route(a["points"], codes), niveaux(a["levels"]),
               f"+{num(100 * a['ecarts']['cost'] / base, 1)} %",
               signe(a["ecarts"]["fuel_kg"]), signe(a["ecarts"]["time_min"], 1), signe(a["ecarts"]["risk"], 2),
               typo(compromis(a["ecarts"]))]
              for i, a in enumerate(p["alternatives"])]
    ui.tableau([("Rang", "n"), ("Route", ""), ("Niveaux", ""), ("Coût", "n"), ("Carb. (kg)", "n"),
                ("Durée (min)", "n"), ("Risque", "n"), ("Compromis", "")], lignes)
    note = ("Rang selon le coût du modèle, parmi les routes aux tronçons différents (k plus courts chemins, "
            "algorithme de Yen) ; écarts par rapport à la route retenue.")
    if not p["alternatives_completes"]:
        note += " Moins de trois routes trouvées dans les 400 premiers chemins énumérés."
    st.caption(note)


@ui.zone_sure
def encadre(c):
    with st.expander("Pourquoi cette route ?", expanded=True):
        if not c.res["feasible"]:
            st.write("Aucune route n'est possible : la cause et la coupe qui la prouvent sont affichées "
                     "plus haut et dans « Détail du calcul ».")
            return
        p = c.pourquoi                      # calculé une fois dans app.contexte (aussi pour le bandeau)
        if p is None or p["retenue"]["legs"] != c.res["result"]["legs"]:
            st.warning("Explication indisponible : elle ne retrouve pas la route affichée.")
            return
        ui.html(f"<p class='role'>{typo(_resume(p))}</p>")
        _comparaison(p)
        _justification(p)
        _alternatives(p, c.iata)            # codes courts (TUN › CAR › FCO) : une ligne par route

"""Barre latérale : choix du vol, profil de préférences, réglages avancés."""
import streamlit as st

from ui import calculs
from ui.format import num

# Poids (carburant, durée, risque météo, turbulence). « Équilibré » = valeurs de référence du projet.
PROFILS = {
    "Équilibré": ((0.45, 0.25, 0.20, 0.10), "Réglage de référence du projet"),
    "Économique": ((0.90, 0.05, 0.05, 0.00), "Brûler le moins de carburant"),
    "Ponctuel": ((0.15, 0.65, 0.10, 0.10), "Arriver le plus tôt"),
    "Prudent": ((0.20, 0.10, 0.60, 0.10), "Éviter la météo dangereuse"),
    "Confort": ((0.20, 0.10, 0.10, 0.60), "Éviter la turbulence"),
}
PERSO = "Personnalisé"
CRITERES = {"w_fuel": "Carburant et CO₂", "w_time": "Durée", "w_risk": "Risque météo", "w_comf": "Turbulence"}
APPAREILS = {"A320": "Airbus A320", "A333": "Airbus A330-300"}


def _reinitialiser():
    st.session_state.update(profil="Équilibré", sev_max=3, tiles=True)
    _appliquer_profil()


def _appliquer_profil():
    if st.session_state.profil in PROFILS:
        st.session_state.update(zip(CRITERES, PROFILS[st.session_state.profil][0]))


def _curseur_bouge():
    """Un curseur déplacé à la main ne correspond plus à un profil, sauf coïncidence."""
    poids = tuple(round(st.session_state[k], 2) for k in CRITERES)
    st.session_state.profil = next((n for n, (p, _) in PROFILS.items() if p == poids), PERSO)


def _choix_vol(flights, scen, ap_by):
    """Vol, scénario, appareil ; l'adresse de la page reflète et présélectionne le cas étudié."""
    q = st.query_params
    ids, par_id = [s["id"] for s in scen], {s["id"]: s for s in scen}
    st.sidebar.header("Vol étudié")
    paires = list(dict.fromkeys(f"{f['dep']}-{f['arr']}" for f in flights))
    nom = {f"{f['dep']}-{f['arr']}": f["callsign"] for f in flights}

    def libelle(p):
        d, a = p.split("-")
        return f"{nom[p]} : {ap_by[d]['iata']} → {ap_by[a]['iata']}"
    types = list(APPAREILS)
    # L'adresse ne sert qu'à initialiser les listes, une fois par session. La relire à chaque affichage
    # recréait le widget (index différent) et faisait perdre le choix suivant de l'utilisateur.
    for cle, param, valeurs in (("choix_vol", "vol", paires), ("choix_scenario", "scenario", ids),
                                ("choix_avion", "avion", types)):
        if st.session_state.get(cle) not in valeurs:
            st.session_state[cle] = q[param] if q.get(param) in valeurs else valeurs[0]
    pair = st.sidebar.selectbox("Vol", paires, key="choix_vol", format_func=libelle)
    scen_id = st.sidebar.selectbox("Scénario", ids, key="choix_scenario", format_func=lambda i: par_id[i]["label"])
    st.sidebar.caption(par_id[scen_id]["description"])
    ac = st.sidebar.selectbox("Appareil", types, key="choix_avion", format_func=APPAREILS.get)
    st.query_params.update(scenario=scen_id, vol=pair, avion=ac)
    flight = next(f for f in flights if f["scenario"] == scen_id and f"{f['dep']}-{f['arr']}" == pair)
    return flight, par_id[scen_id], ac


def _poids_html(lam):
    return "<div class='poids'>" + "".join(
        f"<span>{n}</span><b>{num(x * 100)} %</b><div class='barre'><i style='width:{x * 100:.0f}%'></i></div>"
        for n, x in zip(CRITERES.values(), lam)) + "</div>"


def avertissement_poids_nuls(lam):
    """Texte d'avertissement si un critère a un poids effectif nul, sinon None."""
    nuls = [n for n, x in zip(CRITERES.values(), lam) if x == 0]
    if not nuls:
        return None
    noms = " et ".join(f"« {n} »" for n in nuls)
    pluriel = len(nuls) > 1
    return (f"Poids nul pour {noms} : {'ces critères n’entrent' if pluriel else 'ce critère n’entre'} plus dans "
            f"la fonction objectif. La route ne cherche plus à {'les' if pluriel else 'le'} réduire, mais "
            f"{'ils restent calculés' if pluriel else 'il reste calculé'} et affiché{'s' if pluriel else ''}. "
            "Les zones infranchissables restent interdites quel que soit le poids.")


def _reconnecter():
    """Oublie le graphe mis en cache (st.cache_resource) : le prochain affichage retente Neo4j."""
    calculs.graph.clear()


def _preferences():
    if "profil" not in st.session_state:
        _reinitialiser()
    st.sidebar.header("Préférences")
    noms = list(PROFILS) + ([PERSO] if st.session_state.profil == PERSO else [])
    st.sidebar.radio("Profil", noms, key="profil", on_change=_appliquer_profil,
                     captions=[PROFILS[n][1] if n in PROFILS else "Curseurs réglés à la main" for n in noms])
    avance = st.sidebar.expander("Réglages avancés")
    poids = [avance.slider(n, 0.0, 1.0, step=0.05, key=k, on_change=_curseur_bouge) for k, n in CRITERES.items()]
    total = sum(poids[1:], poids[0])
    lam = tuple(round(x / total, 4) for x in poids) if total else (0.25,) * 4
    if not total:
        avance.caption("Tous les curseurs sont à zéro : les quatre critères comptent autant.")
    sev_max = avance.select_slider("Météo infranchissable à partir de la sévérité", [2, 3, 4], key="sev_max",
                                   help="4 : aucune zone météo n'est interdite, elles ajoutent seulement du risque.")
    tiles = avance.toggle("Fond de carte détaillé", key="tiles",
                          help="Nécessite internet. À désactiver pour une carte hors connexion.")
    st.sidebar.markdown("**Poids effectifs**")
    st.sidebar.markdown(_poids_html(lam), unsafe_allow_html=True)
    if (texte := avertissement_poids_nuls(lam)):
        st.sidebar.warning(texte, icon=":material/info:")
    st.sidebar.button("Réinitialiser les préférences", on_click=_reinitialiser, width="stretch")
    return lam, sev_max, tiles


def afficher(flights, scen, ap_by):
    """Dessine la barre latérale et renvoie les choix de l'utilisateur."""
    flight, scenario, ac = _choix_vol(flights, scen, ap_by)
    lam, sev_max, tiles = _preferences()
    source = calculs.graph().backend
    st.sidebar.caption(f"Source des données : **{source}**")
    if source.startswith("CSV (Neo4j injoignable"):
        st.sidebar.caption("Démarrez Neo4j puis cliquez sur « Reconnecter » : recharger la page ne suffit pas, "
                           "la connexion est gardée en mémoire par le serveur.")
        st.sidebar.button("Reconnecter", icon=":material/refresh:", on_click=_reconnecter, width="stretch",
                          key="reconnecter")
    return flight, scenario, ac, lam, sev_max, tiles

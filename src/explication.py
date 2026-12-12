"""« Pourquoi cette route ? » : explication de la décision du solveur (extension).

Tout est recalculé avec les fonctions de model.py (même réseau, même coût, même solveur) ;
ce module n'invente aucune valeur et ne modifie pas le modèle.

  - route retenue : plus court chemin du modèle (Dijkstra), comme dans le tableau de bord ;
  - route de référence : les tronçons de la route enregistrée dans le graphe (Neo4j), avec les
    meilleurs niveaux permis, résolue par le même plus court chemin restreint à ces tronçons ;
  - justification : arcs interdits (contraintes bloquantes) et zones qui ajoutent du risque ou de
    l'inconfort (pénalités), lus dans le réseau construit à partir du graphe ;
  - alternatives : k plus courts chemins simples (algorithme de Yen, NetworkX
    shortest_simple_paths) sur le coût du modèle ; on garde la meilleure affectation de niveaux de
    chaque suite de tronçons distincte.
"""
from dataclasses import replace
from itertools import islice

import networkx as nx

from model import S, T, cut_certificate, evaluate, reference_values, solve_shortest_path, to_digraph, weighted_cost

# (clé, libellé, unité, décimales) — dans l'ordre d'affichage
INDICATEURS = [("distance_nm", "Distance", "NM", 0), ("time_min", "Durée", "min", 1),
               ("fuel_kg", "Carburant", "kg", 0), ("co2_kg", "CO₂", "kg", 0),
               ("risk", "Risque météo", "", 2), ("comfort_min", "Turbulence", "min", 1)]
TOL = 1e-9


def _mesures(net, arcs, legs, w):
    """Indicateurs du modèle, plus la distance et le coût scalaire du chemin."""
    r = evaluate(net, arcs)
    r["distance_nm"] = sum(legs[a["leg"]]["distance_nm"] for a in arcs)
    r["cost"] = sum(w(a) for a in arcs)
    return r


def _ecarts(a, b):
    return {k: a[k] - b[k] for k, *_ in INDICATEURS} | {"cost": a["cost"] - b["cost"]}


def _sur_legs(blocked, legs):
    return [b for b in blocked if b["leg"] in legs]


def route_de_reference(net, ref_legs, legs, w):
    """Meilleurs niveaux permis sur les tronçons de la route de référence."""
    garder = set(ref_legs)
    sous = replace(net, arcs=[a for a in net.arcs if a["leg"] in garder],
                   blocked=_sur_legs(net.blocked, garder))
    coupe = cut_certificate(sous)
    if coupe:
        return dict(faisable=False, legs=list(ref_legs),
                    causes=[dict(id=c["id"], kind=c["kind"], text=c["text"], legs=sorted(c["legs"]),
                                 n_arcs=c["n_arcs"]) for c in coupe["causes"]])
    _, arcs, _ = solve_shortest_path(sous, w)
    if [a["leg"] for a in arcs] != list(ref_legs):     # garde-fou : la référence doit être suivie telle quelle
        return dict(faisable=False, legs=list(ref_legs), causes=[], incoherent=True)
    return dict(faisable=True, arcs=arcs, **_mesures(net, arcs, legs, w))


def _changements_de_niveau(arcs, points):
    sortie = []
    for i in range(1, len(arcs)):
        a, b = arcs[i - 1]["level"], arcs[i]["level"]
        if a != b:
            sortie.append(dict(point=points[i], de=a, vers=b, sens="montée" if b > a else "descente"))
    return sortie


def _temps_en_zone(arcs, legs):
    """Minutes passées dans chaque zone météo active, au niveau volé (fraction × durée du tronçon)."""
    out = {}
    for a in arcs:
        for z in legs[a["leg"]]["weather"]:
            if z["fl_base"] <= a["level"] <= z["fl_top"]:
                out[z["zone"]] = out.get(z["zone"], 0.0) + z["fraction"] * a["time"] * 60
    return out


def justification(net, legs, retenue, reference, sev_max):
    """Contraintes bloquantes, pénalités et niveaux, construites à partir du réseau du vol."""
    arcs = retenue["arcs"]
    legs_ret = {a["leg"]: a["level"] for a in arcs}
    ref_legs = set(reference["legs"]) if reference else set()

    # 1. Contraintes bloquantes : motifs des arcs interdits, regroupés par règlement ou zone
    causes = {}
    for b in net.blocked:
        for r in b["reasons"]:
            c = causes.setdefault(r["id"], dict(id=r["id"], kind=r["kind"], zone=r["zone"], text=r["text"],
                                                n_arcs=0, legs=set(), levels=set()))
            c["n_arcs"] += 1
            c["legs"].add(b["leg"])
            c["levels"].add(b["level"])
    bloquantes = []
    for c in sorted(causes.values(), key=lambda c: -c["n_arcs"]):
        communs = sorted(c["legs"] & set(legs_ret))
        if communs:      # même tronçon emprunté, mais à un niveau permis
            effet = "contournée en altitude : " + ", ".join(f"{l} à FL{legs_ret[l]}" for l in communs)
        else:
            effet = "évitée : la route retenue n'emprunte aucun tronçon concerné"
        bloquantes.append(dict(c, legs=sorted(c["legs"]), levels=sorted(c["levels"]), effet=effet,
                               sur_reference=bool(c["legs"] & ref_legs)))

    # 2. Pénalités : zones météo actives non bloquantes (sévérité < seuil) — risque, confort ou vent
    t_ret = _temps_en_zone(arcs, legs)
    t_ref = _temps_en_zone(reference["arcs"], legs) if reference and reference.get("faisable") else {}
    info = {}
    for l in legs.values():
        for z in l["weather"]:
            if l["leg"] in legs_ret or l["leg"] in ref_legs:
                info.setdefault(z["zone"], z)
    penalites = []
    for zid, z in sorted(info.items()):
        if z["severity"] >= sev_max:
            continue                                  # déjà dans les contraintes bloquantes
        effet = {0: "vent : change la vitesse sol, donc durée et carburant",
                 1: "inconfort (turbulence) : pénalité λ4"}.get(z["severity"], "risque et inconfort : pénalités λ3 et λ4")
        sur_retenue = any(w["zone"] == zid for l in legs_ret for w in legs[l]["weather"])
        m_ret, m_ref = t_ret.get(zid, 0.0), t_ref.get(zid, 0.0)
        if m_ret > 0:
            statut = "traversée"
        elif sur_retenue:
            statut = "évitée en altitude"            # tronçon emprunté, mais hors des niveaux de la zone
        else:
            statut = "évitée"                        # la route retenue n'emprunte aucun tronçon concerné
        penalites.append(dict(zone=zid, phenomenon=z["phenomenon"], severity=z["severity"], effet=effet,
                              min_retenue=m_ret, min_reference=m_ref, statut=statut))

    # 3. Niveaux : règles générales et changements le long de la route
    tous = [fl for fl in net.aircraft["levels"] if fl <= net.aircraft["ceiling_fl"]]
    exclus = [fl for fl in tous if fl not in net.levels]
    return dict(bloquantes=bloquantes, penalites=penalites, n_arcs_interdits=len(net.blocked),
                niveaux_permis=list(net.levels), niveaux_exclus=exclus,
                regles=[r["kind"] for r in net.rules],
                changements=_changements_de_niveau(arcs, retenue["points"]))


def alternatives(net, legs, w, retenue, k=3, max_chemins=400):
    """Les k meilleures routes aux tronçons différents de la route retenue, dans l'ordre du coût.

    Renvoie (liste, fiable, complet). fiable = False si un contrôle échoue : la liste est alors vide.
    """
    g = to_digraph(net, w)
    vues, trouvees = {tuple(retenue["legs"])}, []
    premier, precedent = None, -1.0
    for p in islice(nx.shortest_simple_paths(g, S, T, weight="w"), max_chemins):
        arcs = [g[a][b]["arc"] for a, b in zip(p, p[1:])]
        cout = sum(w(a) for a in arcs)
        if premier is None:
            premier = cout
        if cout < precedent - TOL:                     # Yen doit énumérer par coût croissant
            return [], False, False
        precedent = cout
        lieux = [x[0] for x in p if x not in (S, T)]
        if len(set(lieux)) < len(lieux):               # repasse par un même point : pas une route
            continue
        cle = tuple(a["leg"] for a in arcs)
        if cle in vues:
            continue
        vues.add(cle)
        m = _mesures(net, arcs, legs, w)
        trouvees.append(dict(m, arcs=arcs, ecarts=_ecarts(m, retenue)))
        if len(trouvees) == k:
            break
    fiable = premier is not None and abs(premier - retenue["cost"]) <= TOL * max(1.0, abs(premier)) \
        and all(t["cost"] >= retenue["cost"] - TOL for t in trouvees)
    return (trouvees if fiable else []), fiable, len(trouvees) == k


def compromis(ecarts):
    """Phrase courte : ce que l'alternative gagne et ce qu'elle coûte, d'après les écarts calculés."""
    gains, pertes = [], []
    for cle, lbl, u, nd in INDICATEURS:
        if cle == "co2_kg":
            continue                                   # proportionnel au carburant
        d = ecarts[cle]
        if abs(d) < 10 ** -nd / 2:
            continue
        texte = f"{lbl.lower()} {'+' if d > 0 else '−'}{abs(d):.{nd}f}{(' ' + u) if u else ''}".replace(".", ",")
        (pertes if d > 0 else gains).append(texte)
    if not gains:
        return "Aucun avantage : " + (", ".join(pertes) or "seul le coût du modèle diffère") + "."
    return "Gagne : " + ", ".join(gains) + ". Coûte : " + (", ".join(pertes) or "rien de mesurable") + "."


def contributions(lam, f0, t0, ecarts):
    """Écart de coût (retenue − référence) décomposé par critère : λ1·Δf/F0, λ2·Δt/T0, λ3·Δr/T0, λ4·Δq/T0."""
    l1, l2, l3, l4 = lam
    return dict(carburant=l1 * ecarts["fuel_kg"] / f0, duree=l2 * ecarts["time_min"] / 60 / t0,
                risque=l3 * ecarts["risk"] / t0, confort=l4 * ecarts["comfort_min"] / 60 / t0)


def risque_evite(p):
    """Risque évité = risque de la route de référence − risque de la route retenue (déjà calculés).

    Lu dans le résultat de pourquoi(), sans nouveau calcul. None si la comparaison n'a pas de sens :
    vol infaisable, pas de route de référence, ou référence interdite dans ce scénario.
    """
    ref = p and p["reference"]
    if not ref or not ref["faisable"]:
        return None
    return dict(valeur=0.0 - ref["ecarts"]["risk"], reference=ref["risk"], retenue=p["retenue"]["risk"],
                meme_route=ref["meme_route"])


def pourquoi(kg, net, t, lam, ref_legs, sev_max=3, k=3):
    """Explication complète pour un réseau déjà construit (build_network). None si infaisable."""
    if cut_certificate(net):
        return None
    legs = {l["leg"]: l for l in kg.legs_with_weather(t)}
    f0, t0 = reference_values(net)
    w = weighted_cost(lam, f0, t0)
    _, arcs, _ = solve_shortest_path(net, w)
    retenue = dict(arcs=arcs, **_mesures(net, arcs, legs, w))
    reference = route_de_reference(net, ref_legs, legs, w) if ref_legs else None
    if reference and reference["faisable"]:
        reference["ecarts"] = _ecarts(retenue, reference)
        reference["meme_route"] = reference["legs"] == retenue["legs"]
        reference["contributions"] = contributions(lam, f0, t0, reference["ecarts"])
    alts, fiable, complet = alternatives(net, legs, w, retenue, k)
    return dict(retenue=retenue, reference=reference,
                justification=justification(net, legs, retenue, reference, sev_max),
                alternatives=alts, alternatives_fiables=fiable, alternatives_completes=complet)

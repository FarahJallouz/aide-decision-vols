"""Ce que l'on dit du vol : conformité, alertes, causes d'infaisabilité. Rien n'est affiché ici."""
from datetime import timedelta

from geo import bearing_deg
from ui import calculs
from ui.format import niveaux, num, unite, ville

SEUIL_RETARD = 15


def _hhmm(h):
    from ui.horaires import hhmm          # import local : horaires importe conformite
    return hhmm(h)


def heure_arrivee(c):
    """Arrivée calculée ; à défaut de route, l'heure prévue décalée du retard au départ."""
    if c.res["feasible"]:
        return c.depart + timedelta(minutes=c.res["result"]["time_min"])
    return c.flight["sta"] + timedelta(minutes=c.flight["dep_delay_min"])


def _ligne(ok, titre, texte, vol=True):
    """vol=False : la ligne informe sur la route de référence, elle ne pèse pas dans le verdict."""
    return dict(niveau="ok" if ok else "attention", titre=titre, texte=texte, vol=vol)


def _regles_generales(c):
    if not c.res["feasible"]:
        return []
    vols, sortie = c.res["result"]["levels"], []
    regles = {r["kind"] for r in c.res["rules"]}
    if "SEMICIRCULAIRE" in regles:
        a, b = c.ap_by[c.dep], c.ap_by[c.arr]
        est = bearing_deg(a["lat"], a["lon"], b["lat"], b["lon"]) < 180
        ok = all((fl // 10) % 2 == (1 if est else 0) for fl in vols)
        sortie.append(_ligne(ok, "Règle semi-circulaire",
                             f"Vol vers l'{'est' if est else 'ouest'}, niveaux {'impairs' if est else 'pairs'} "
                             f"exigés : {niveaux(vols)}, {'conforme' if ok else 'non conforme'}."))
    if "RVSM" in regles:
        ok = all(fl % 10 == 0 for fl in vols if 290 <= fl <= 410)
        sortie.append(_ligne(ok, "Espacement vertical (RVSM)", "Niveaux espacés de 1 000 ft entre FL290 et FL410 : "
                             f"{'conforme' if ok else 'non conforme'}."))
    return sortie


def _aeroport(c):
    """Requête Q6, à l'heure d'arrivée du vol."""
    h = heure_arrivee(c)
    s = calculs.airport_status(c.ac, c.arr, h)
    ok = s["runway_ok"] and not s["closed_by"]
    if ok:
        texte = f"Ouvert à {_hhmm(h)} et piste assez longue pour l'{c.ac}."
    else:
        texte = " ".join(s["reasons"]) or f"Piste trop courte pour l'{c.ac}."
    return _ligne(ok, f"Aéroport d'arrivée : {ville(c.arr)}", texte)


def _niveaux_reference(c):
    """Requête Q7 : elle porte sur la route de référence, pas sur la route proposée."""
    q7 = calculs.level_compliance(c.flight["id"], c.ac, c.scenario["id"], tuple(c.res["levels"]))
    if not q7:
        return []
    bons = [x["level"] for x in q7 if not x["rules"]]
    mauvais = [x["level"] for x in q7 if x["rules"]]
    regles = ", ".join(sorted({r for x in q7 for r in x["rules"]}))
    if not mauvais:
        texte = "Tous les niveaux étudiés y sont autorisés par les règlements."
    else:
        s = "s" if len(mauvais) > 1 else ""
        texte = f"{', '.join(f'FL{x}' for x in mauvais)} interdit{s} par {regles}."
        if c.res["feasible"]:
            texte += " La route proposée en tient compte."
    return [_ligne(bool(bons), "Niveaux sur la route de référence", texte, vol=False)]


def _statut_meteo(c, z, info, fl_de):
    dedans = any(w["zone"] == z and w["fl_base"] <= fl_de[l["leg"]] <= w["fl_top"]
                 for l in c.legs_now if l["leg"] in fl_de for w in l["weather"])
    if not dedans:
        return _ligne(True, f"Météo : {info['name']}", f"Évitée en altitude (zone {z}).")
    if info["severity"] >= 1:
        return _ligne(False, f"Météo : {info['name']}", f"Traversée, sévérité {info['severity']} (zone {z}).")
    return _ligne(True, f"Vent : {info['name']}", f"Traversé, sans danger (zone {z}).")


def _zones(c):
    """Zones traversées par la route proposée et leur statut au niveau volé."""
    if not c.res["feasible"]:
        return []
    r, infos = c.res["result"], {z["id"]: z for z in c.res["zones"]}
    fl_de = dict(zip(r["legs"], r["levels"]))
    traversees = list(dict.fromkeys(
        x["b"]["key"] for leg in r["legs"] for x in c.sous_graphe
        if x["rel"] == "CROSSES" and x["a"]["key"] == leg and x["b"]["key"] in infos))
    libres, sortie = [], []
    for z in traversees:
        info = infos[z]
        nom = info["name"].replace(" (simulée)", "")
        if info["zone_type"] == "WeatherZone":
            sortie.append(_statut_meteo(c, z, info, fl_de))
            continue
        bandes = [b for b in c.res["bands"] if b["zone"] == z and b["leg"] in fl_de]
        if any(b["fl_min"] <= fl_de[b["leg"]] <= b["fl_max"] for b in bandes):
            sortie.append(_ligne(False, f"Zone : {nom}", f"Niveau volé interdit ({z})."))
        elif bandes:
            b = bandes[0]
            sortie.append(_ligne(True, f"Zone : {nom}", f"Interdite à partir de FL{b['fl_min']:03d} "
                                 f"({b['regulation']}) ; le niveau volé est autorisé."))
        else:
            libres.append(nom + (" (restreinte, inactive)" if info["kind"] == "RESTREINTE" else ""))
    if libres:
        sortie.append(_ligne(True, "Zones libres traversées", ", ".join(libres) + "."))
    return sortie


def verifications(c):
    """Lignes de l'encadré « Conformité du vol »."""
    sans_route = [] if c.res["feasible"] else [
        _ligne(False, "Route jusqu'à la destination", "Aucune : toutes les routes sont bloquées.")]
    return sans_route + _regles_generales(c) + [_aeroport(c)] + _zones(c) + _niveaux_reference(c)


def cause_claire(c, cause):
    """Cause d'infaisabilité en langage courant, avec la zone ou le règlement responsable."""
    if cause["kind"] == "WeatherZone":
        orage = "Orage" if cause["text"] == "Cumulonimbus" else "Météo"
        z = next(z for z in c.res["zones"] if z["id"] == cause["id"])
        haut = "à tous les niveaux" if z["fl_upper"] >= 999 and z["fl_lower"] == 0 else \
            f"de FL{z['fl_lower']:03d} à FL{z['fl_upper']}"
        return f"{orage} infranchissable {haut} (zone {cause['id']})."
    return f"{cause['text'].rstrip('.')} (règlement {cause['id']})."


def _motif(a):
    """Motif de refus, sans répéter le nom de l'aéroport."""
    return a["reason"].rstrip(".").split(" : ")[-1]


def degagement(c):
    """Phrase sur l'aéroport de dégagement, et aéroports plus proches écartés."""
    ok = [a for a in c.res["alternates"] if a["ok"]]
    if not ok:
        return "<b>Aucun aéroport de dégagement utilisable</b> : le vol ne peut pas partir."
    b = ok[0]
    proches = [a for a in c.res["alternates"] if not a["ok"] and a["distance_nm"] < b["distance_nm"]]
    texte = (f"<b>Dégagement proposé : {ville(b['icao'])}</b>, à {b['distance_nm']} NM de la destination, "
             f"arrivée vers {_hhmm(b['eta'])}.")
    if proches:
        texte += " Plus proche mais écarté : " + " ; ".join(
            f"{ville(a['icao'])} ({_motif(a)})" for a in proches) + "."
    return texte


def alertes(c):
    """Alertes classées par gravité."""
    res, sortie = c.res, []

    def ajout(niveau, titre, texte):
        sortie.append(dict(niveau=niveau, titre=titre, texte=texte))
    mini = res["aircraft"]["min_runway_m"]
    for a in (c.dep, c.arr):
        if c.ap_by[a]["longest_runway_m"] < mini:
            ajout("alerte", f"Piste trop courte à {ville(a)}",
                  f"{c.ap_by[a]['longest_runway_m']} m pour un minimum de {mini} m : choisissez un autre appareil.")
    causes = set()
    if res["feasible"]:
        _alertes_route(c, ajout)
    else:
        causes = {x["id"] for x in res["cut"]["causes"]}
        for cause in res["cut"]["causes"]:
            ajout("alerte", "Route bloquée", cause_claire(c, cause))
    for b in {b["regulation"]: b for b in res["bands"]}.values():
        if b["regulation"] not in causes:
            gene = b["regulation"] in res["blocked_ids"]
            ajout("attention" if gene else "info", "Règlement actif" if gene else "Règlement actif, sans effet ici",
                  f"{b['text']} ({b['regulation']})")
    return sorted(sortie, key=lambda a: ["alerte", "attention", "info"].index(a["niveau"]))


def _alertes_route(c, ajout):
    r, cap = c.res["result"], c.res["aircraft"]["fuel_capacity_kg"]
    if not r["fuel_ok"]:
        ajout("alerte", "Autonomie insuffisante",
              f"{unite(r['fuel_kg'] + r['reserve_kg'], 'kg')} nécessaires avec la réserve, pour une capacité de "
              f"{unite(cap, 'kg')} : prévoyez une escale.")
    if r["delay_min"] > SEUIL_RETARD:
        ajout("attention", "Retard à l'arrivée",
              f"{num(r['delay_min'])} min de retard, au-delà du seuil de {SEUIL_RETARD} min.")
    for z in c.res["zones"]:
        if z["zone_type"] != "WeatherZone":
            continue
        if z["severity"] >= c.sev_max:
            ajout("attention" if z["id"] in c.res["blocked_ids"] else "info", f"Météo infranchissable : {z['name']}",
                  f"La route proposée n'y passe pas (zone {z['id']}, sévérité {z['severity']}).")
        elif z["id"] in r["weather"] and z["severity"] > 0:
            suite = f", exposition au risque de {num(r['risk'], 2)}" if z["severity"] >= 2 else \
                ", sans danger mais inconfortable"
            ajout("attention", f"Météo traversée : {z['name']}",
                  f"{num(r['comfort_min'])} min de turbulence{suite} (zone {z['id']}).")
        elif z["id"] in r["weather"]:
            ajout("info", f"Vent : {z['name']}", f"La route traverse la zone {z['id']}.")
    if r["points"] != c.ref_points:
        ajout("info", "Route déviée", f"La route de référence passe par {', '.join(c.ref_points[1:-1])} ; "
              f"la route proposée par {', '.join(r['points'][1:-1])}.")


def verdict(c):
    """(niveau, titre) du bandeau de synthèse."""
    if not c.res["feasible"]:
        return "alerte", f"Aucune route possible de {ville(c.dep)} à {ville(c.arr)}"
    if any(a["niveau"] == "alerte" for a in c.alertes):
        return "alerte", "Vol non réalisable en l'état"
    if any(v["niveau"] == "attention" and v["vol"] for v in c.verifs):
        return "attention", "Vol réalisable, avec des points d'attention"
    if c.res["result"]["delay_min"] > SEUIL_RETARD:
        return "attention", "Vol réalisable et conforme, mais en retard"
    return "ok", "Vol réalisable et conforme"

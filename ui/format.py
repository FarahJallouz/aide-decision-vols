"""Mise en forme des textes : nombres à la française, unités, noms courts."""
import re

FINE, INSEC = " ", " "    # espace fine (milliers), espace insécable (unités)
UNITES = r"(kg|t|min|NM|m|kt|vols/h|%)"
VILLES = {"DTTA": "Tunis", "LFPG": "Paris-CDG", "LIRF": "Rome-Fiumicino", "LFPO": "Paris-Orly",
          "DTMB": "Monastir", "LIRN": "Naples"}


def num(x, nd=0):
    texte = f"{x:,.{nd}f}".replace(",", FINE).replace(".", ",")
    return texte.replace("-", "−")


def unite(x, u, nd=0):
    return f"{num(x, nd)}{INSEC}{u}"


def signe(x, nd=0):
    return ("+" if x > 0 else "") + num(x, nd)


def typo(texte):
    """Apostrophes typographiques, unités insécables, codes protégés de la traduction automatique."""
    texte = texte.replace("'", "’")
    texte = re.sub(r"(\d) " + UNITES + r"\b", lambda m: m.group(1) + INSEC + m.group(2), texte)
    return re.sub(r"\b([A-Z][A-Z0-9_]*[0-9_][A-Z0-9_]*|[A-Z]{3,4})\b", r"<span translate='no'>\1</span>", texte)


def accents(texte):
    """Rétablit à l'affichage les accents absents des données du graphe."""
    for sans, avec in (("reel", "réel"), ("simplifiee", "simplifiée"), ("aerien", "aérien")):
        texte = texte.replace(sans, avec)
    return texte


def ville(icao):
    return VILLES.get(icao, icao)


def niveaux(liste):
    """FL340 puis FL320 : les niveaux volés, sans répétition consécutive."""
    vus = [x for i, x in enumerate(liste) if i == 0 or x != liste[i - 1]]
    return " puis ".join(f"FL{x}" for x in vus)


def route(points, noms=VILLES):
    """Tunis › CAR › … ; `noms` remplace certains codes par un nom plus parlant."""
    return " › ".join(noms.get(p, p) for p in points)

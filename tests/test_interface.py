"""Les indicateurs suivent chaque changement (vol, scénario, appareil, poids) ; corrections d'affichage."""
import re
from pathlib import Path

import pytest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def _cartes(at):
    html = next((m.value for m in at.markdown if "class='kpis" in m.value), "")
    return dict(re.findall(r"<div class='lbl'><span>([^<]+)</span>.*?<div class='val'>([^<]+?) ?<small>", html))


def _ok(at):
    assert not at.exception and not at.error
    return at


@pytest.fixture(scope="module")
def parcours():
    """Une même session : on change successivement le vol, le scénario, l'appareil et les poids."""
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=180)
    at.query_params["scenario"], at.query_params["vol"] = "NOMINAL", "DTTA-LFPG"
    etapes = {"depart": _cartes(_ok(at.run()))}
    vol, scenario, avion = (at.sidebar.selectbox[i] for i in range(3))
    vol.set_value("DTTA-LIRF")
    etapes["vol"] = _cartes(_ok(at.run()))
    at.sidebar.selectbox[1].set_value("ORAGE")
    etapes["scenario"] = _cartes(_ok(at.run()))
    at.sidebar.selectbox[2].set_value("A333")
    etapes["avion"] = _cartes(_ok(at.run()))
    at.sidebar.selectbox[2].set_value("A320")
    at.radio(key="profil").set_value("Économique")
    etapes["poids"] = _cartes(_ok(at.run()))
    return etapes, at


def test_changement_de_vol(parcours):
    e, _ = parcours
    assert e["depart"]["Carburant"] == "5\u202f233" and e["vol"]["Carburant"] == "2\u202f533"


def test_changement_de_scenario(parcours):
    e, _ = parcours
    assert e["scenario"]["Carburant"] == "2\u202f725" and e["scenario"]["Arrivée"] == "09:06"
    assert e["scenario"]["Risque évité"] == "0,53"                 # la carte apparaît avec le scénario


def test_changement_d_appareil(parcours):
    e, _ = parcours
    assert e["avion"]["Carburant"] != e["scenario"]["Carburant"]


def test_changement_de_poids(parcours):
    e, at = parcours
    assert e["poids"] != e["scenario"]                             # profil Économique : autre route
    assert e["poids"]["Carburant"] == "2\u202f533" and "Risque évité" in e["poids"]
    horaires = " ".join(m.value for m in at.markdown)
    assert "09:01" in horaires                                     # tableau Horaires recalculé


# --- Corrections d'affichage ----------------------------------------------------------------
def test_alternatives_en_codes_courts():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=180)
    at.query_params["scenario"], at.query_params["vol"] = "ORAGE", "DTTA-LIRF"
    _ok(at.run())
    html = " ".join(m.value for m in at.markdown)
    assert "TUN › PAN › PRS › FCO" in html and "Tunis › PAN" not in html
    assert "Retard à l'arrivée (min)" in html                     # onglet Scénarios
    legendes = " ".join(c.value for c in at.caption)
    assert "Trait pointillé : votre réglage actuel (λ₃ = 0,20)" in legendes


def test_sept_cartes_sur_une_ligne_jusqu_a_1420_px():
    css = (Path(APP).parent / "ui" / "styles.css").read_text(encoding="utf-8")
    assert "@media (max-width: 1420px) {.kpis.sept {grid-template-columns: repeat(4" in css


@pytest.mark.parametrize("lam, attendu", [((0.45, 0.25, 0.20, 0.10), True), ((0.9, 0.05, 0.05, 0.0), False),
                                          ((0.5625, 0.3125, 0.0, 0.125), True)])
def test_reglage_sur_la_courbe_de_sensibilite(lam, attendu):
    from ui.onglets import _sur_la_courbe
    assert _sur_la_courbe(lam) is attendu

"""Q1 et Q3 (mode CSV) : champ applies_to vide, absent ou listant un ou plusieurs appareils.

Règle (identique à Q4 et au chargement Neo4j) : un règlement s'applique aux appareils listés dans applies_to,
séparés par « ; » ; vide ou absent (NaN) = aucun appareil, donc aucun effet et aucune erreur.
"""
import math
from pathlib import Path

import pytest

from kg import CsvGraph, scenarios

T_OF = {s["id"]: s["t"] for s in scenarios()}
APPAREILS = ("A320", "A333")
# valeur de applies_to -> appareils concernés
CAS = [(math.nan, set()), ("", set()), ("A320", {"A320"}), ("A333", {"A333"}), ("A320;A333", {"A320", "A333"})]
IDS = ["NaN", "vide", "A320", "A333", "plusieurs"]


def _graphe(reg_id, valeur):
    g = CsvGraph()
    g.t_reg.loc[g.t_reg.id == reg_id, "applies_to"] = valeur
    return g


@pytest.mark.parametrize("valeur, concernes", CAS, ids=IDS)
def test_q3_bandes_interdites(valeur, concernes):
    """REG_R_COR (zone fermée, FL000-999) active en Fermeture."""
    g = _graphe("REG_R_COR", valeur)
    for ac in APPAREILS:
        cites = {b["regulation"] for b in g.forbidden_bands(ac, T_OF["FERMETURE"])}
        assert ("REG_R_COR" in cites) == (ac in concernes), ac


@pytest.mark.parametrize("valeur, concernes", CAS, ids=IDS)
def test_q1_aeroports_compatibles(valeur, concernes):
    """REG_LFPG_FERME (fermeture de Paris-CDG) active en Nuit ; la piste suffit aux deux appareils."""
    g = _graphe("REG_LFPG_FERME", valeur)
    for ac in APPAREILS:
        assert ("LFPG" in g.compatible_airports(ac, T_OF["NUIT"])) == (ac not in concernes), ac


@pytest.mark.parametrize("valeur, concernes", CAS, ids=IDS)
def test_regles_generales_et_q4_meme_regle(valeur, concernes):
    """Les autres lectures passant par _rules_for, et Q4, suivent la même règle."""
    g = _graphe("REG_SEMI", valeur)
    for ac in APPAREILS:
        assert ("REG_SEMI" in {r["id"] for r in g.general_rules(ac, T_OF["NOMINAL"])}) == (ac in concernes)
    g = _graphe("REG_R_COR", valeur)
    legs = g.route_legs("REF_DTTA_LFPG")
    for ac in APPAREILS:
        textes = {r["reason"] for r in g.explain(legs, T_OF["FERMETURE"], ac) if r["zone"] == "R_COR"}
        assert ("Zone restreinte ouest Corse (simulée)" in textes) != (ac in concernes)


def test_donnees_reelles_inchangees():
    """Aucun règlement des CSV n'a applies_to vide : les résultats d'avant la correction sont retrouvés."""
    g = CsvGraph()
    assert g.t_reg.applies_to.notna().all() and (g.t_reg.applies_to != "").all()
    assert g.compatible_airports("A320", T_OF["NOMINAL"]) == ["DTMB", "DTTA", "LFPG", "LFPO", "LIRF", "LIRN"]
    assert g.compatible_airports("A333", T_OF["NOMINAL"]) == ["DTTA", "LFPG", "LFPO", "LIRF"]
    assert g.compatible_airports("A320", T_OF["NUIT"]) == ["DTTA", "LFPO", "LIRF", "LIRN"]
    assert {b["regulation"] for b in g.forbidden_bands("A320", T_OF["NOMINAL"])} == set()
    assert {b["regulation"] for b in g.forbidden_bands("A333", T_OF["NOMINAL"])} == {"REG_MED_GROS"}
    assert {b["regulation"] for b in g.forbidden_bands("A320", T_OF["FERMETURE"])} == {"REG_R_COR", "REG_FRA_S_HAUT"}


# --- Concordance Cypher / pandas sur les données réelles (cas valides) ----------------------------
def _neo4j():
    """Connexion lue dans .env (les tests forcent NEO4J_URI="" ailleurs) ; None si Neo4j est injoignable."""
    env = Path(__file__).resolve().parents[1] / ".env"
    if not env.exists():
        return None
    v = {}
    for ligne in env.read_text(encoding="utf-8").splitlines():
        if "=" in ligne and not ligne.strip().startswith("#"):
            k, x = ligne.split("=", 1)
            v[k.strip()] = x.strip().strip('"').strip("'")
    if not v.get("NEO4J_URI"):
        return None
    try:
        from kg import Neo4jGraph
        return Neo4jGraph(v["NEO4J_URI"], v.get("NEO4J_USER", "neo4j"), v["NEO4J_PASSWORD"], v.get("NEO4J_DATABASE"))
    except Exception:
        return None


def test_concordance_cypher_pandas():
    neo = _neo4j()
    if neo is None:
        pytest.skip("Neo4j injoignable : concordance vérifiée par src/test_queries.py quand Neo4j tourne")
    from test_queries import norm
    ref = CsvGraph()
    try:
        for sid, t in T_OF.items():
            for ac in APPAREILS:
                assert neo.compatible_airports(ac, t) == ref.compatible_airports(ac, t), (sid, ac, "Q1")
                assert norm(neo.forbidden_bands(ac, t)) == norm(ref.forbidden_bands(ac, t)), (sid, ac, "Q3")
                assert norm(neo.general_rules(ac, t)) == norm(ref.general_rules(ac, t)), (sid, ac, "règles")
    finally:
        neo.close()

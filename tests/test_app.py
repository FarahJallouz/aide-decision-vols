"""Le tableau de bord s'affiche sans erreur pour chaque scénario et chaque vol."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")
SCENARIOS = ["NOMINAL", "ORAGE", "FERMETURE", "INFAISABLE", "NUIT"]


@pytest.mark.parametrize("flight", ["DTTA-LFPG", "DTTA-LIRF", "LIRF-LFPG"])
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_affichage(scenario, flight):
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params["scenario"], at.query_params["vol"] = scenario, flight
    at.run()
    assert not at.exception
    assert not at.error     # l'interface remplace les erreurs par un message : il ne doit jamais apparaître

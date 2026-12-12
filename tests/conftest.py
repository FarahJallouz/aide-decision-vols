"""Les tests tournent sans Neo4j, sur les CSV : mêmes données, même logique."""
import os
import sys
from pathlib import Path

import pytest

os.environ["NEO4J_URI"] = ""        # prioritaire sur .env : force le mode CSV
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture(scope="session")
def kg():
    from kg import CsvGraph
    return CsvGraph()


@pytest.fixture(scope="session")
def network(kg):
    """network("SIM101_ORAGE") -> réseau du vol."""
    from kg import scenarios
    from model import build_network
    t_of = {s["id"]: s["t"] for s in scenarios()}
    flights = {f["id"]: f for f in kg.flights()}

    def build(flight_id):
        f = flights[flight_id]
        return build_network(kg, f["aircraft"], f["dep"], f["arr"], t_of[f["scenario"]],
                             dep_delay_min=f["dep_delay_min"])
    return build

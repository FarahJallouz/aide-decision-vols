"""Télécharge les données brutes OurAirports (domaine public) dans data/raw/.

Inutile pour lancer le tableau de bord : les CSV de data/ suffisent. Sert seulement à relancer
src/build_data.py. OurAirports évolue : les chiffres peuvent alors différer de ceux du poster.

Usage : python src/download_raw.py [--force]
"""
import sys
import urllib.request
from pathlib import Path

URL = "https://davidmegginson.github.io/ourairports-data/{}.csv"
RAW = Path(__file__).resolve().parents[1] / "data" / "raw"


def main(force=False):
    RAW.mkdir(parents=True, exist_ok=True)
    for name in ("airports", "runways", "navaids"):
        path = RAW / f"{name}.csv"
        if path.exists() and not force:
            print(f"{path.name} : déjà présent")
            continue
        part = path.with_suffix(".part")      # une coupure réseau ne laisse pas de CSV tronqué
        urllib.request.urlretrieve(URL.format(name), part)
        part.replace(path)
        print(f"{path.name} : {path.stat().st_size // 1024} Ko")


if __name__ == "__main__":
    main("--force" in sys.argv)

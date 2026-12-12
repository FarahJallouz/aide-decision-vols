"""Lit le fichier .env à la racine du projet (connexion Neo4j) sans dépendance externe.

Le fichier .env n'est pas versionné ni partagé : il contient le mot de passe de la base locale.
Les variables déjà définies dans l'environnement gardent la priorité.
"""
import os
from pathlib import Path


def load_env():
    path = Path(__file__).resolve().parents[1] / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

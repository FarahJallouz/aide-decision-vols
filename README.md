# Aide à la décision pour la gestion de vols

**Tableau de bord en ligne : https://aide-decision-vols.streamlit.app**

Graphe de connaissances Neo4j et plus court chemin multi-objectif, pour un Airbus A320 sur le réseau
Tunis – Paris – Rome. Projet de recherche opérationnelle, ESSAI, 2026–2027. Farah Jallouz.

Le graphe de connaissances fournit les données et les contraintes : vols, zones, météo, règlements. Un
programme linéaire de flot en tire la route et les niveaux de vol. Le tableau de bord Streamlit présente
la décision, ses compromis et ses justifications.

## Lancer le tableau de bord

Il faut **Python 3.11 ou plus récent**. Neo4j n'est pas nécessaire : sans lui, le tableau de bord lit les
mêmes données dans les fichiers CSV de `data/`.

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m streamlit run app.py
```

Sous macOS ou Linux, remplacer `.venv\Scripts\python` par `.venv/bin/python`. Le tableau de bord s'ouvre
sur <http://localhost:8501>. Le fond de carte demande une connexion internet. L'adresse accepte un cas
précis, par exemple `?scenario=ORAGE&vol=DTTA-LIRF&avion=A320`.

## Avec Neo4j

1. Créer une instance locale dans Neo4j Desktop et la démarrer.
2. Copier `.env.example` sous le nom `.env` et y mettre le mot de passe de l'instance.
3. Charger le graphe, puis vérifier les requêtes :

```
.venv\Scripts\python src/load_neo4j.py
.venv\Scripts\python src/test_queries.py
```

Le second script compare chaque requête Cypher à un calcul de référence en pandas. Le tableau de bord
affiche alors « Source des données : Neo4j ». S'il a démarré sans Neo4j, le bouton « Reconnecter » de la
barre latérale retente la connexion.

## Le modèle

```
Graphe Neo4j  ──requêtes Cypher──>  réseau du vol  ──PL de flot──>  route et niveaux  ──>  tableau de bord
(vols, zones,                       (nœud = point                   (Dijkstra, Bellman-Ford
 météo, règlements)                  + niveau de vol)                et simplexe concordent)
```

- **Réseau** : un nœud par couple (point, niveau de vol), environ 74 nœuds et 1 100 arcs par vol.
- **Contraintes** : un règlement, un orage ou un aéroport fermé, lus dans le graphe, retirent des arcs.
- **Objectif** : c = λ1·carburant/F0 + λ2·durée/T0 + λ3·risque météo/T0 + λ4·turbulence/T0, avec
  λ = (0,45 ; 0,25 ; 0,20 ; 0,10) par défaut.
- **Validation** : Dijkstra, Bellman-Ford et le simplexe (GLOP) donnent le même coût ; la solution du PL
  est entière ; la dualité est vérifiée.
- **Compromis** : front de Pareto par balayage des poids, puis par ε-contrainte.
- **Vol impossible** : une coupe (lemme de Farkas) le prouve et désigne les règles responsables ; un
  aéroport de dégagement est proposé.
- **Plusieurs vols** : 36 vols se partagent la capacité des secteurs (programme en nombres entiers),
  comparés à la règle « premier arrivé, premier servi ».

## Le tableau de bord

| Onglet | Contenu |
|---|---|
| Vol et carte | Indicateurs et écart au vol nominal, « Risque évité », horaires prévus et calculés, encadré « Pourquoi cette route ? » (contraintes, écart de coût par critère, trois autres routes classées par l'algorithme de Yen), carte, profil vertical, alertes, plan de vol |
| Graphe Neo4j | Le vol dans le graphe de connaissances, en vue interactive |
| Arbitrages | Solutions non dominées et ε-contrainte |
| Scénarios | Le même vol dans les cinq scénarios ; capacité de l'espace aérien (flot maximum) |
| Plusieurs vols | Décision commune contre premier arrivé, premier servi ; retard au départ et retard à l'arrivée ; évolution quand la capacité passe de 100 % à 40 % |
| Sensibilité | Surcoût d'un passage par chaque point, dualité, effet du poids du risque |
| Fiche appareil | Caractéristiques, performances par niveau, aéroports compatibles |
| Graphe et données | Contenu du graphe, part réelle et simulée des données, requêtes Cypher et leurs résultats |

## Cas à regarder

| Scénario | Vol | Ce qui se passe |
|---|---|---|
| Orage | Tunis → Rome | Contournement : +191 kg de carburant, +4,6 min ; risque météo évité : 0,53 |
| Orage | Tunis → Paris | Onglet « Arbitrages » : le carburant contre la turbulence |
| Fermeture | Tunis → Paris | Une zone se ferme : la route de référence est interdite |
| Orage sur Rome | Tunis → Rome | Aucune route : le modèle le prouve et propose Naples |
| Nominal | Tous | Plusieurs vols, capacité à 60 % : retard au départ de 40 min au lieu de 360, retard à l'arrivée de 81 min au lieu de 383 |
| Nuit | Rome → Paris, puis Tunis → Paris | Paris-CDG fermé : Orly accepté depuis Rome (23 h 02), refusé depuis Tunis (23 h 32, couvre-feu à 23 h 30) |

## Ce qui est réel, ce qui est simulé

| Réel | Simulé |
|---|---|
| Aéroports, pistes, balises VOR ([OurAirports](https://ourairports.com/data/), domaine public) | Tronçons entre balises |
| Performances de croisière de l'A320 ([OpenAP](https://doi.org/10.3390/aerospace7080104)) | Zones d'espace aérien, météo, règlements |
| 3,16 kg de CO₂ par kg de kérosène (OACI) | Vols, horaires et trafic |

**Ne pas utiliser pour un vol réel.**

## Limites

- **Trafic simulé** : le modèle à plusieurs vols compte les entrées par secteur ; il ne représente pas
  les séparations minimales entre avions.
- **Masse et vitesse constantes** ; météo figée pendant le vol.
- **Seuil de 230 NM** entre deux points du réseau. C'est une hypothèse de construction, et elle influe
  sur les routes :
  - à 200 NM, Tunis–Rome fait un détour de 41,8 % au lieu de 10,5 % ;
  - à 260 NM, Tunis–Paris change de route et l'écart dû à l'orage passe de +197 à +192 kg.
- **Pas de comparaison à des vols réels** pris un par un ; seulement à la moyenne européenne d'allongement des routes.

## Organisation

| Chemin | Rôle |
|---|---|
| `app.py`, `ui/` | Tableau de bord Streamlit |
| `src/kg.py` | Requêtes Cypher, et leur équivalent pandas sur les CSV |
| `src/model.py` | Réseau, plus court chemin, PL, dualité, Pareto, ε-contrainte, flot maximum |
| `src/traffic.py` | Plusieurs vols et capacité des secteurs |
| `src/explication.py` | « Pourquoi cette route ? », autres routes, risque évité |
| `src/retards.py` | Retards au départ et à l'arrivée, courbe selon la capacité |
| `src/build_data.py`, `src/download_raw.py` | Construction des CSV de `data/` |
| `src/load_neo4j.py`, `src/test_queries.py` | Chargement de Neo4j, vérification des requêtes |
| `src/run_scenarios.py`, `src/validation.py` | Résolution des 15 vols ; tableaux et figures de `results/` |
| `src/exemple_cours.py` | L'exemple du cours à 5 nœuds, pas à pas |
| `tests/` | Tests automatiques |

## Tests

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

222 tests (environ 3 minutes). Ils couvrent :
- l'accord des trois méthodes et la dualité ;
- les chiffres publiés ;
- les explications et les deux retards ;
- les cas infaisables, les données manquantes et l'affichage du tableau de bord.

Ils n'ont pas besoin de Neo4j. Un test de concordance Cypher/pandas s'exécute si Neo4j est joignable ; sinon, il est ignoré.

Reconstruire les données est facultatif : `python src/download_raw.py`, puis `python src/build_data.py`.
OurAirports évoluant, les chiffres peuvent alors différer.

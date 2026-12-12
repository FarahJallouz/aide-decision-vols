"""Étape 7 : validation sur scénarios et analyse de sensibilité.

Produit des tableaux (results/*.csv) et des figures (results/figures/*.png) pour le poster.
Usage : python src/validation.py
"""
from pathlib import Path

import random

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from kg import open_graph, scenarios
from model import (LAMBDA, build_network, check_duality, cut_certificate, dominates, evaluate,
                   max_throughput, pareto_front, reference_values, solve_eps_constraint,
                   solve_lp, solve_shortest_path, weighted_cost)

OUT = Path(__file__).resolve().parents[1] / "results"
FIG = OUT / "figures"
STUDIED = ("NOMINAL", "ORAGE", "FERMETURE", "INFAISABLE")   # scénarios présentés sur le poster
BLUE, ORANGE, RED, GREY = "#1f6feb", "#e8710a", "#d1242f", "#8c959f"
NAMES = {"DTTA": "Tunis", "LFPG": "Paris", "LIRF": "Rome"}
plt.rcParams.update({"font.size": 11, "axes.spines.top": False, "axes.spines.right": False,
                     "figure.dpi": 200, "savefig.bbox": "tight"})


class Perturbed:
    """Enveloppe du graphe de connaissances qui modifie certaines données à la volée,
    pour l'analyse de sensibilité. Tout le reste est délégué au graphe d'origine."""

    def __init__(self, kg, wind_factor=1.0, fuel_factor=1.0, top_of=None):
        self.kg, self.wind_factor, self.fuel_factor = kg, wind_factor, fuel_factor
        self.top_of = top_of or {}   # {id de zone météo: nouveau sommet (FL)}

    def __getattr__(self, name):
        return getattr(self.kg, name)

    def aircraft(self, ac_type):
        ac = dict(self.kg.aircraft(ac_type))
        # fuel_factor : un nombre (même erreur à tous les niveaux) ou une liste (un par niveau)
        k = self.fuel_factor
        factors = k if isinstance(k, list) else [k] * len(ac["fuel_flow_kgh"])
        ac["fuel_flow_kgh"] = [f * x for f, x in zip(ac["fuel_flow_kgh"], factors)]
        return ac

    def legs_with_weather(self, t):
        legs = []
        for leg in self.kg.legs_with_weather(t):
            weather = [dict(w, wind_kt=w["wind_kt"] * self.wind_factor,
                            fl_top=self.top_of.get(w["zone"], w["fl_top"])) for w in leg["weather"]]
            legs.append(dict(leg, weather=weather))
        return legs


def best(kg, f, t, lam=LAMBDA, sev_max=3):
    """Solution de référence d'un vol : None si infaisable."""
    net = build_network(kg, f["aircraft"], f["dep"], f["arr"], t, sev_max)
    if cut_certificate(net):
        return net, None
    f0, t0 = reference_values(net)
    _, arcs, _ = solve_shortest_path(net, weighted_cost(lam, f0, t0))
    planned = (f["sta"] - f["std"]).total_seconds() / 60
    return net, evaluate(net, arcs, f["dep_delay_min"], planned)


def label(f):
    return f"{NAMES[f['dep']]}–{NAMES[f['arr']]}"


# ----------------------------------------------------------------------------
# 1. Tableau des scénarios, avec contrôles de cohérence
# ----------------------------------------------------------------------------
def table_scenarios(kg, flights, t_of):
    rows = []
    for f in flights:
        t = t_of[f["scenario"]]
        net, r = best(kg, f, t)
        row = dict(vol=label(f), scenario=f["scenario"], noeuds=len(net.nodes), arcs=len(net.arcs),
                   arcs_interdits=len(net.blocked))
        if r is None:
            cut = cut_certificate(net)
            row.update(route="INFAISABLE", causes=", ".join(c["id"] for c in cut["causes"]),
                       taille_coupe=cut["n_blocked"])
        else:
            f0, t0 = reference_values(net)
            w = weighted_cost(LAMBDA, f0, t0)
            c_dij = solve_shortest_path(net, w, "dijkstra")[0]
            c_bf = solve_shortest_path(net, w, "bellman-ford")[0]
            c_lp, _, _, flows = solve_lp(net, w)
            dual = check_duality(net, w)
            row.update(
                route=" > ".join(r["points"]), niveaux="/".join(map(str, r["levels"])),
                carburant_kg=round(r["fuel_kg"], 1), duree_min=round(r["time_min"], 2),
                turbulence_min=round(r["comfort_min"], 1),
                co2_kg=round(r["co2_kg"]), retard_min=round(r["delay_min"], 1),
                risque=round(r["risk"], 2), autonomie_ok=r["fuel_ok"],
                trois_methodes_egales=abs(c_dij - c_bf) < 1e-9 and abs(c_dij - c_lp) < 1e-7,
                pl_entier=all(min(abs(x), abs(x - 1)) < 1e-7 for x in flows),
                dualite_ok=dual["strong_duality"] and dual["dual_feasible"] and dual["complementary"])
        rows.append(row)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "scenarios.csv", index=False, encoding="utf-8-sig")
    return df


def fig_scenarios(df):
    ok = df[df.route != "INFAISABLE"]
    nominal = ok[ok.scenario == "NOMINAL"].set_index("vol")
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.6))
    for ax, col, title in zip(axes, ("carburant_kg", "duree_min", "retard_min"),
                              ("Carburant (kg)", "Durée de vol (min)", "Retard à l'arrivée (min)")):
        piv = ok.pivot(index="vol", columns="scenario", values=col)
        if col != "retard_min":
            piv = piv.sub(nominal[col], axis=0)
        piv = piv[[c for c in ("ORAGE", "FERMETURE") if c in piv]]
        piv.plot.bar(ax=ax, color=[ORANGE, RED], rot=0, width=0.7, legend=False)
        ax.set_title(title + ("" if col == "retard_min" else " : écart au nominal"))
        ax.set_xlabel("")
        ax.axhline(0, color="black", lw=0.8)
        for c in ax.containers:
            ax.bar_label(c, fmt={"carburant_kg": "%+.0f", "duree_min": "%+.1f", "retard_min": "%.0f"}[col], fontsize=9, padding=2)
    axes[0].legend(axes[0].containers, ["Orage", "Fermeture"], frameon=False)
    fig.savefig(FIG / "scenarios_ecarts.png")
    plt.close(fig)


# ----------------------------------------------------------------------------
# 2. Front de Pareto : somme pondérée contre epsilon-contrainte
# ----------------------------------------------------------------------------
def pareto_study(kg, f, t, sev_max=3, name="pareto"):
    net = build_network(kg, f["aircraft"], f["dep"], f["arr"], t, sev_max)
    supported = pareto_front(net, step=0.05)
    # Front exact (carburant, risque) par epsilon-contrainte en variables binaires
    exact, eps = [], max(s["risk"] for s in supported) + 1e-6
    while eps >= 0:
        r = solve_eps_constraint(net, eps, minimize="fuel", bounded="risk", integer=True)
        if r is None:
            break
        exact.append(r)
        eps = r["risk"] - 1e-4     # on impose strictement moins de risque
    relax = solve_eps_constraint(net, max(s["risk"] for s in supported) / 2, integer=False)
    key = lambda s: (round(s["fuel_kg"], 1), round(s["risk"], 3))
    sup_fr = {key(s) for s in supported if not any(
        o["fuel_kg"] <= s["fuel_kg"] and o["risk"] <= s["risk"] and key(o) != key(s) for o in supported)}
    pts = sorted({key(s) for s in exact})
    rows = [dict(carburant_kg=a, risque=b, trouve_par_somme_ponderee=(a, b) in sup_fr) for a, b in pts]
    pd.DataFrame(rows).to_csv(OUT / f"{name}_carburant_risque.csv", index=False, encoding="utf-8-sig")

    fig, ax = plt.subplots(figsize=(5.6, 4))
    ax.plot([p[1] for p in pts], [p[0] for p in pts], "-", color=GREY, lw=1, zorder=1)
    for a, b in pts:
        found = (a, b) in sup_fr
        ax.scatter(b, a, s=110, color=BLUE if found else ORANGE, zorder=3, edgecolor="black", lw=0.6)
    ax.scatter([], [], color=BLUE, label="trouvé par la somme pondérée")
    ax.scatter([], [], color=ORANGE, label="trouvé seulement par ε-contrainte")
    if relax and relax["fractional"]:
        ax.scatter(relax["risk"], relax["fuel_kg"], marker="x", s=90, color=RED, zorder=4,
                   label="relaxation linéaire (fractionnaire)")
    ax.set_xlabel("Exposition au risque météo")
    ax.set_ylabel("Carburant (kg)")
    ax.set_title(f"{label(f)}, orage : front de Pareto"
                 + (" (orage traversable)" if sev_max > 3 else ""))
    ax.legend(frameon=False, fontsize=9)
    fig.savefig(FIG / f"{name}.png")
    plt.close(fig)
    return rows, relax


# ----------------------------------------------------------------------------
# 3. Sensibilité
# ----------------------------------------------------------------------------
def sens_weights(kg, f, t):
    """Effet du poids du risque (les autres poids gardent leurs proportions)."""
    rows = []
    for k in range(0, 21):
        l3 = k / 20
        lam = tuple((1 - l3) * x / 0.8 for x in (0.45, 0.25)) + (l3, (1 - l3) * 0.10 / 0.8)
        _, r = best(kg, f, t, lam)
        rows.append(dict(poids_risque=l3, route=" > ".join(r["points"]),
                         niveaux="/".join(map(str, r["levels"])), carburant_kg=round(r["fuel_kg"]),
                         duree_min=round(r["time_min"], 1), risque=round(r["risk"], 3)))
    return pd.DataFrame(rows)


def sens_comfort(kg, f, t):
    """Effet du poids du confort (les autres poids gardent leurs proportions)."""
    rows = []
    for k in range(0, 41):
        l4 = k / 40
        lam = tuple((1 - l4) * x / 0.9 for x in (0.45, 0.25, 0.20)) + (l4,)
        _, r = best(kg, f, t, lam)
        rows.append(dict(poids_confort=l4, niveaux="/".join(map(str, r["levels"])),
                         route=" > ".join(r["points"]), carburant_kg=round(r["fuel_kg"], 1),
                         duree_min=round(r["time_min"], 1), turbulence_min=round(r["comfort_min"], 1)))
    return pd.DataFrame(rows)


def fuel_comfort_front(kg, f, t):
    """Front de Pareto exact (carburant, turbulence) par epsilon-contrainte en variables binaires."""
    net = build_network(kg, f["aircraft"], f["dep"], f["arr"], t)
    rows, eps = [], 99.0
    while eps >= 0:
        r = solve_eps_constraint(net, eps, bounded="comfort", integer=True)
        if r is None:
            break
        rows.append(dict(carburant_kg=round(r["fuel_kg"], 1), duree_min=round(r["time_min"], 1),
                         turbulence_min=round(r["comfort_min"], 1),
                         niveaux="/".join(str(a["level"]) for a, _ in r["flows"])))
        eps = r["comfort_min"] / 60 - 1e-4
    return pd.DataFrame(rows)


def fig_comfort_front(kg, f, t, front):
    """Figure du front (carburant, turbulence) : ce que trouve chaque méthode multi-objectif."""
    net = build_network(kg, f["aircraft"], f["dep"], f["arr"], t)
    swept = {(round(s["fuel_kg"], 1), round(s["comfort_min"], 1)) for s in pareto_front(net, step=0.05)}
    front["somme_ponderee"] = [(a, b) in swept for a, b in zip(front.carburant_kg, front.turbulence_min)]
    front.to_csv(OUT / "pareto_carburant_confort.csv", index=False, encoding="utf-8-sig")
    both, only = front[front.somme_ponderee], front[~front.somme_ponderee]
    fig, ax = plt.subplots(figsize=(9, 3.3))
    ax.plot(both.turbulence_min, both.carburant_kg, "--", color=GREY, lw=1.3, zorder=1,
            label="enveloppe convexe")
    ax.scatter(both.turbulence_min, both.carburant_kg, s=150, color=BLUE, zorder=3,
               label="somme pondérée et ε-contrainte")
    ax.scatter(only.turbulence_min, only.carburant_kg, s=150, color=ORANGE, marker="D", zorder=3,
               label="ε-contrainte seulement")
    for r in front.itertuples():
        ax.annotate(f"{r.carburant_kg:.0f} kg, {r.turbulence_min:.0f} min", (r.turbulence_min, r.carburant_kg),
                    textcoords="offset points", xytext=(11, 7), fontsize=11)
    ax.set_xlim(-2, 44)
    ax.set_ylim(5330, 5452)
    ax.set_xlabel("Temps en turbulence (min)")
    ax.set_ylabel("Carburant (kg)")
    ax.set_title(f"{label(f)}, scénario orage : 4 compromis carburant–confort")
    ax.legend(frameon=False, fontsize=10, loc="lower left")
    fig.savefig(FIG / "pareto_confort.png")
    plt.close(fig)


def sens_wind(kg, f, t):
    """Effet de l'intensité du courant-jet (facteur appliqué au vent du scénario)."""
    rows = []
    for k in range(0, 11):
        factor = k * 0.05
        _, r = best(Perturbed(kg, wind_factor=factor), f, t)
        rows.append(dict(vent_kt=round(100 * factor), route=" > ".join(r["points"]),
                         niveaux="/".join(map(str, r["levels"])), carburant_kg=round(r["fuel_kg"]),
                         duree_min=round(r["time_min"], 1)))
    return pd.DataFrame(rows)


def sens_storm_top(kg, f, t):
    """Effet du sommet du cumulonimbus : survol ou contournement ?"""
    rows = []
    for top in (320, 340, 360, 380, 400):
        _, r = best(Perturbed(kg, top_of={"W_CB_TYR": top}), f, t, lam=(0.625, 0.375, 0.0, 0.0))
        rows.append(dict(sommet_fl=top, route=" > ".join(r["points"]),
                         niveaux="/".join(map(str, r["levels"])), carburant_kg=round(r["fuel_kg"]),
                         duree_min=round(r["time_min"], 1), risque=round(r["risk"], 2)))
    return pd.DataFrame(rows)


def sens_performance(kg, flights, t_of, draws=20, spread=0.10, seed=1):
    """Robustesse aux erreurs du modèle de performance (simulation de Monte-Carlo).

    Une erreur identique à tous les niveaux ne change rien à la décision : le carburant est
    normalisé par F0. On tire donc une erreur indépendante par niveau, uniforme sur ±10 %,
    et on regarde si la route et les niveaux retenus restent ceux du cas de base.
    """
    rng = random.Random(seed)
    n_levels = len(kg.aircraft("A320")["levels"])
    samples = [[1 + rng.uniform(-spread, spread) for _ in range(n_levels)] for _ in range(draws)]
    rows = []
    for f in flights:
        t = t_of[f["scenario"]]
        _, base = best(kg, f, t)
        if base is None or f["scenario"] == "INFAISABLE":
            continue
        for factors in samples:
            _, r = best(Perturbed(kg, fuel_factor=factors), f, t)
            rows.append(dict(vol=label(f), scenario=f["scenario"],
                             meme_route=r["points"] == base["points"],
                             memes_niveaux=r["levels"] == base["levels"],
                             ecart_carburant_pct=100 * (r["fuel_kg"] / base["fuel_kg"] - 1)))
    return pd.DataFrame(rows)


def fig_sensitivity(weights, wind, storm):
    """Trois décisions : chaque figure oppose deux choix, en bleu et en orange."""
    fig, axes = plt.subplots(1, 3, figsize=(10, 3.6))

    def points(ax, x, y, blue, labels, xlabel, title):
        """labels : (choix orange, choix bleu), dans l'ordre de lecture."""
        for mask, color, marker, label in ((~blue, ORANGE, "D", labels[0]), (blue, BLUE, "o", labels[1])):
            ax.plot(x[mask], y[mask], marker, color=color, ms=8, label=label)
        ax.set_xlabel(xlabel, fontsize=15)
        ax.set_title(title, fontsize=16)
        ax.tick_params(labelsize=14)
        low, high = y.min(), y.max()
        ax.set_ylim(low - 0.25 * (high - low), high + 0.9 * (high - low))
        ax.legend(loc="upper left", fontsize=14, frameon=False, handletextpad=0.2)

    w = weights[weights.poids_risque <= 0.5]
    points(axes[0], w.poids_risque, w.carburant_kg, w.route.str.contains("PRS"),
           ("survol", "contournement"), "Poids du risque λ₃", "Tunis–Rome, orage")
    top_level = wind.niveaux.str.split("/").str[0].astype(int)
    points(axes[1], wind.vent_kt, wind.carburant_kg, top_level < 380,
           ("au niveau FL380", "sous le courant-jet"), "Vent (kt)", "Tunis–Paris, courant-jet")
    points(axes[2], storm.sommet_fl, storm.carburant_kg, storm.route.str.contains("PRS"),
           ("survol", "contournement"), "Sommet de l'orage (FL)", "Tunis–Rome, risque ignoré")
    axes[2].set_xticks(storm.sommet_fl)
    axes[0].set_ylabel("Carburant (kg)", fontsize=15)
    fig.tight_layout()
    fig.savefig(FIG / "sensibilite.png")
    plt.close(fig)


def main():
    FIG.mkdir(parents=True, exist_ok=True)
    kg = open_graph()
    print("Source des données :", kg.backend)
    t_of = {s["id"]: s["t"] for s in scenarios()}
    flights = [f for f in kg.flights() if f["scenario"] in STUDIED]
    pick = lambda dep, arr, sc: next(f for f in flights if (f["dep"], f["arr"], f["scenario"]) == (dep, arr, sc))
    pd.set_option("display.width", 250, "display.max_columns", 30)

    df = table_scenarios(kg, flights, t_of)
    fig_scenarios(df)
    cols = ["vol", "scenario", "route", "niveaux", "carburant_kg", "duree_min", "retard_min", "risque", "turbulence_min"]
    print("\n1. Scénarios\n", df[cols].to_string(index=False))
    ok = df[df.route != "INFAISABLE"]
    print(f"\nContrôles sur {len(ok)} vols faisables : trois méthodes égales = "
          f"{ok.trois_methodes_egales.all()}, PL entier = {ok.pl_entier.all()}, "
          f"dualité = {ok.dualite_ok.all()}, autonomie = {ok.autonomie_ok.all()}")
    print(df[df.route == "INFAISABLE"][["vol", "scenario", "causes", "taille_coupe"]].to_string(index=False))

    rome_orage = pick("DTTA", "LIRF", "ORAGE")
    rows, relax = pareto_study(kg, rome_orage, t_of["ORAGE"])
    print("\n2. Front de Pareto exact (carburant, risque), Tunis–Rome sous orage\n",
          pd.DataFrame(rows).to_string(index=False))
    rows4, _ = pareto_study(kg, rome_orage, t_of["ORAGE"], sev_max=4, name="pareto_orage_traversable")
    print("\n2 bis. Même front si l'orage est traversable (il ne coûte que du risque)\n",
          pd.DataFrame(rows4).to_string(index=False))
    if relax:
        print(f"Relaxation linéaire à mi-risque : {relax['fuel_kg']:.0f} kg, risque {relax['risk']:.2f}, "
              f"{'fractionnaire' if relax['fractional'] else 'entière'}")

    weights = sens_weights(kg, rome_orage, t_of["ORAGE"])
    wind = sens_wind(kg, pick("DTTA", "LFPG", "ORAGE"), t_of["ORAGE"])
    storm = sens_storm_top(kg, rome_orage, t_of["ORAGE"])
    paris_orage = pick("DTTA", "LFPG", "ORAGE")
    comfort = sens_comfort(kg, paris_orage, t_of["ORAGE"])
    front = fuel_comfort_front(kg, paris_orage, t_of["ORAGE"])
    comfort.to_csv(OUT / "sens_confort.csv", index=False, encoding="utf-8-sig")
    fig_comfort_front(kg, paris_orage, t_of["ORAGE"], front)
    print("\n5. Confort, Tunis–Paris sous orage : changements de solution selon le poids\n",
          comfort.drop_duplicates(["route", "niveaux"]).to_string(index=False))
    print("\n   Front exact (carburant, turbulence)\n", front.to_string(index=False))
    perf = sens_performance(kg, flights, t_of)
    for name, d in (("sens_poids", weights), ("sens_vent", wind), ("sens_sommet_orage", storm),
                    ("sens_performance", perf)):
        d.to_csv(OUT / f"{name}.csv", index=False, encoding="utf-8-sig")
    fig_sensitivity(weights, wind, storm)
    print("\n3a. Poids du risque (changements de solution)\n",
          weights.drop_duplicates(["route", "niveaux"]).to_string(index=False))
    print("\n3b. Intensité du vent, Tunis–Paris\n", wind.to_string(index=False))
    print("\n3c. Sommet de l'orage, Tunis–Rome (risque ignoré : λ₃ = 0)\n", storm.to_string(index=False))
    summary = perf.groupby(["vol", "scenario"]).agg(
        meme_route=("meme_route", "mean"), memes_niveaux=("memes_niveaux", "mean"),
        ecart_moyen_pct=("ecart_carburant_pct", "mean"),
        ecart_type_pct=("ecart_carburant_pct", "std")).round(2)
    summary.to_csv(OUT / "sens_performance_resume.csv", encoding="utf-8-sig")
    print(f"\n3d. Erreur de ±10 % par niveau sur le débit ({len(perf)} tirages) : même route dans "
          f"{perf.meme_route.mean():.0%} des cas, mêmes niveaux dans {perf.memes_niveaux.mean():.0%}\n",
          summary.to_string())

    print("\n4. Capacité de l'espace aérien (flot maximum, scénario nominal)")
    for dep, arr in (("DTTA", "LFPG"), ("DTTA", "LIRF"), ("LIRF", "LFPG")):
        r = max_throughput(kg, "A320", dep, arr, t_of["NOMINAL"])
        print(f"   {NAMES[dep]}–{NAMES[arr]} : {r['value']} vols/h, coupe minimale = {r['cut']}")
    kg.close()
    print(f"\nFichiers écrits dans {OUT.relative_to(OUT.parent)}/")


if __name__ == "__main__":
    main()

"""Retards de la simulation à plusieurs vols (src/traffic.py), séparés au départ et à l'arrivée.

Lecture seule des options et des plans de traffic.py : rien n'est recalculé ni modifié.
Référence de chaque vol : son option « seul dans le ciel », la moins chère (même règle que traffic.summary).

  retard au départ  d'un vol = o.delay                                (attente au sol)
  retard à l'arrivée d'un vol = o.delay + o.time_min − seul.time_min   (attente + allongement du vol)

Les retards cumulés sont les sommes sur les vols du plan.
"""
import traffic

FACTEURS = (1.0, 0.8, 0.6, 0.4)                 # capacités comparées dans la courbe


def seuls(options):
    """Option de chaque vol s'il était seul : la moins chère (comme traffic.summary)."""
    out = {}
    for o in options:
        if o.flight not in out or o.cost < out[o.flight].cost:
            out[o.flight] = o
    return out


def retard_arrivee(o, seul):
    return o.delay + o.time_min - seul.time_min


def retards(plan, options):
    """Retards cumulés et maximaux d'un plan, au départ et à l'arrivée (minutes)."""
    ref, ch = seuls(options), plan["chosen"]
    arrivee = [retard_arrivee(o, ref[o.flight]) for o in ch]
    return dict(depart_min=sum(o.delay for o in ch), arrivee_min=sum(arrivee),
                max_depart_min=max(o.delay for o in ch), max_arrivee_min=max(arrivee),
                allongement_min=sum(o.time_min - ref[o.flight].time_min for o in ch))


def courbe(kg, options, facteurs=FACTEURS):
    """Retards cumulés des deux méthodes pour plusieurs capacités. None : aucun plan possible."""
    out = []
    for f in facteurs:
        cap = traffic.capacities(kg, f)
        ligne = dict(capacite=f)
        for cle, plan in (("optimal", traffic.optimize(options, cap)), ("regle", traffic.first_come(options, cap))):
            ligne[cle] = retards(plan, options) if plan else None
        out.append(ligne)
    return out

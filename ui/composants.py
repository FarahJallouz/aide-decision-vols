"""Composants HTML : en-tête, verdict, indicateurs, listes, tableaux. Les styles sont dans styles.css."""
import functools
import logging

import pandas as pd
import streamlit as st

from ui.format import INSEC, signe, typo

ICONES = {"ok": ("✓", "Conforme"), "attention": ("!", "Attention"), "alerte": ("×", "Bloquant"),
          "info": ("i", "Information")}


def html(texte):
    st.markdown(texte, unsafe_allow_html=True)


def zone_sure(fonction):
    """En cas d'imprévu, affiche un message clair ; le détail technique va dans la console."""
    @functools.wraps(fonction)
    def enveloppe(*args, **kw):
        try:
            return fonction(*args, **kw)
        except Exception:
            logging.getLogger("vols").exception("Erreur d'affichage : %s", fonction.__name__)
            st.error("Cette partie n'a pas pu s'afficher. Rechargez la page ; si Neo4j vient d'être arrêté, "
                     "relancez l'application : elle utilisera alors les fichiers de secours.")
    return enveloppe


def role(texte):
    """Phrase « à quoi sert cet onglet »."""
    html(f"<p class='role'>{typo(texte)}</p>")


def icone(niveau):
    symbole, mot = ICONES[niveau]
    return f"<span class='ic {niveau}' aria-hidden='true'>{symbole}</span><span class='sr'>{mot} : </span>"


def entete(titre, pastilles):
    """Nom du projet à gauche, pastilles (libellé, valeur) à droite."""
    p = "".join(f"<span class='pastille' translate='no'><small>{k}</small>{v}</span>" for k, v in pastilles)
    html(f"<div class='entete'><div class='projet' role='heading' aria-level='1'>{titre}</div>"
         f"<div class='pastilles'>{p}</div></div>")


def verdict(niveau, titre, corps):
    html(f"<div class='verdict {niveau}' role='status'>{icone(niveau)}<div><div class='titre'>{titre}</div>"
         f"<div class='texte'>{corps}</div></div></div>")


def ecart(delta, unite="", nd=0, suffixe="vs nominal"):
    """Écart au nominal : flèche et couleur (une hausse est toujours défavorable ici)."""
    if abs(delta) < 10 ** -nd / 2:
        return f"<span class='ecart'>{'= identique' if suffixe else '='}</span>"
    sens, fleche = ("pire", "▲") if delta > 0 else ("mieux", "▼")
    u = f"{INSEC}{unite}" if unite else ""
    return f"<span class='ecart {sens}'>{fleche} {signe(delta, nd)}{u}{f' {suffixe}' if suffixe else ''}</span>"


def indicateurs(cartes):
    """cartes : liste de (libellé, valeur, unité, ligne d'écart en HTML, explication)."""
    html(f"<div class='kpis{' sept' if len(cartes) == 7 else ''}'>" + "".join(
        f"<div class='kpi'><div class='lbl'><span>{lbl}</span><span class='aide' tabindex='0' role='note'>?"
        f"<span class='bulle'>{aide}</span></span></div>"
        f"<div class='val'>{val} <small>{u}</small></div>{ligne}</div>"
        for lbl, val, u, ligne, aide in cartes) + "</div>")


def liste(lignes, vide="Aucune alerte pour ce vol."):
    """lignes : dictionnaires {niveau, titre, texte}."""
    if not lignes:
        lignes = [dict(niveau="ok", titre=vide, texte="")]
    html("<div class='conf' role='list'>" + "".join(
        f"<div class='ligne' role='listitem'>{icone(l['niveau'])}<div><div class='t'>{typo(l['titre'])}</div>"
        f"<div class='x'>{typo(l['texte'])}</div></div></div>" for l in lignes) + "</div>")


def tableau(colonnes, lignes, actif=None):
    """colonnes : (titre, classe CSS : '' texte, 'n' nombre, 'nw' insécable) ; lignes : cellules en HTML."""
    th = "".join(f"<th class='{c}'>{t}</th>" for t, c in colonnes)
    tr = "".join(f"<tr class='{'actif' if i == actif else ''}'>" + "".join(
        f"<td class='{c}'>{v}</td>" for v, (_, c) in zip(ligne, colonnes)) + "</tr>"
        for i, ligne in enumerate(lignes))
    html(f"<div class='tbl'><table translate='no'><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>")


def donnees(lignes):
    """Tableau de données standard ; `lignes` : DataFrame ou liste de dictionnaires."""
    df = lignes if isinstance(lignes, pd.DataFrame) else pd.DataFrame(lignes)
    if df.empty:
        st.caption("Aucun résultat dans ce scénario.")
    else:
        st.dataframe(df, hide_index=True, width="stretch")

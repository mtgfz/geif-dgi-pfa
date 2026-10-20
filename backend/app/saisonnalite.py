"""
Prévision saisonnière des volumes (pilier « Séries temporelles » du projet).

Deux moteurs, choisis automatiquement :
  * « statsmodels » : SARIMAX (time_series/forecast_volume.py), si pandas + statsmodels sont installés ET sains ;
  * « integre »     : Holt-Winters additif écrit en Python standard, SANS aucune dépendance.
Si les bibliothèques manquent ou sont corrompues (ex. « source code string cannot contain null bytes »),
on bascule sur le moteur intégré et la page l'indique : jamais d'erreur 500.

La série est SIMULÉE (le projet n'a pas l'historique réel de la DGI), reproductible (graine fixe),
arrêtée au dernier mois complet. L'interface l'indique toujours comme « série simulée ».
"""
import math
import os
import random
import sys
from datetime import date, timedelta

from .config import settings

IMPOTS = ("IS", "IR", "TVA")
DEBUT = (2024, 1)                      # première année de la série simulée
_resultats: dict = {}

# Profil saisonnier mensuel (janvier → décembre) et niveau moyen, par impôt.
_PROFILS = {
    # IS : clôture d'exercice (pic mars-avril) + acomptes en juin, septembre, décembre
    "IS": ([0.9, 0.9, 2.2, 2.0, 1.0, 1.4, 0.6, 0.6, 1.4, 0.9, 0.9, 1.3], 120),
    # IR : déclaration annuelle (pic février-mars)
    "IR": ([1.0, 1.8, 2.0, 1.1, 0.9, 0.9, 0.7, 0.7, 0.9, 0.9, 0.9, 0.9], 200),
    # TVA : déclaration mensuelle, saisonnalité faible
    "TVA": ([1.0, 0.96, 1.04, 1.0, 1.0, 1.04, 0.96, 0.92, 1.04, 1.0, 1.0, 1.04], 350),
}


# ----------------------------------------------------------------------------------------- série simulée
def _dernier_mois_complet() -> str:
    d = date.today().replace(day=1) - timedelta(days=1)
    return f"{d.year}-{d.month:02d}"


def _mois_suivants(dernier: str, n: int) -> list:
    a, m = int(dernier[:4]), int(dernier[5:7])
    sortie = []
    for _ in range(n):
        m += 1
        if m == 13:
            a, m = a + 1, 1
        sortie.append(f"{a}-{m:02d}")
    return sortie


def serie_simulee(tax: str):
    """(libellés 'AAAA-MM', valeurs entières) de 2024-01 au dernier mois complet.
    Chaque mois a sa propre graine : ajouter un mois ne modifie jamais les précédents."""
    profil, niveau = _PROFILS[tax]
    fin = _dernier_mois_complet()
    labels, a, m = [], DEBUT[0], DEBUT[1]
    while f"{a}-{m:02d}" <= fin:
        labels.append(f"{a}-{m:02d}")
        m += 1
        if m == 13:
            a, m = a + 1, 1
    valeurs = []
    for i, lab in enumerate(labels):
        bruit = max(-0.08, min(0.08, random.Random(f"{tax}-{i}").gauss(0, 0.04)))
        tendance = 1 + 0.03 * i / 12                       # +3 % par an
        valeurs.append(max(0, round(niveau * profil[int(lab[5:]) - 1] * tendance * (1 + bruit))))
    return labels, valeurs


# --------------------------------------------------------------------------------------- moteur intégré
def baseline_saisonnier(labels, valeurs, horizon):
    """Naïf saisonnier : chaque mois prévu = même mois un an plus tôt."""
    n = len(valeurs)
    return [float(valeurs[n - 12 + (h % 12)]) for h in range(horizon)]


def holt_winters(labels, valeurs, horizon, periode=12):
    """Holt-Winters additif (niveau + tendance + saisonnalité), paramètres choisis par grille sur l'erreur à un pas.
    Retourne [{mois, volume, bas, haut}] avec intervalle à 95 %. Exige au moins 2 saisons d'historique."""
    n = len(valeurs)
    if n < 2 * periode:
        raise ValueError(f"Holt-Winters exige au moins {2 * periode} mois d'historique ({n} fournis).")
    y = [float(v) for v in valeurs]
    m1, m2 = sum(y[:periode]) / periode, sum(y[periode:2 * periode]) / periode

    def ajuster(a, b, g):
        niveau, tend = m1, (m2 - m1) / periode
        sais = [y[i] - m1 for i in range(periode)]
        erreurs = []
        for t in range(periode, n):
            prevu = niveau + tend + sais[t % periode]
            e = y[t] - prevu
            erreurs.append(e)
            nouveau = a * (y[t] - sais[t % periode]) + (1 - a) * (niveau + tend)
            tend = b * (nouveau - niveau) + (1 - b) * tend
            sais[t % periode] = g * (y[t] - nouveau) + (1 - g) * sais[t % periode]
            niveau = nouveau
        return sum(e * e for e in erreurs), erreurs, niveau, tend, sais

    meilleur = None
    for a in (0.1, 0.2, 0.3, 0.5):
        for b in (0.0, 0.02, 0.05, 0.1):
            for g in (0.05, 0.1, 0.3, 0.5):
                r = ajuster(a, b, g)
                if meilleur is None or r[0] < meilleur[1][0]:
                    meilleur = ((a, b, g), r)
    (a, _b, _g), (_sse, erreurs, niveau, tend, sais) = meilleur
    sigma = math.sqrt(sum(e * e for e in erreurs) / max(1, len(erreurs)))
    sortie = []
    for h, mois in enumerate(_mois_suivants(_label_final(labels), horizon), start=1):
        valeur = max(0.0, niveau + h * tend + sais[(n + h - 1) % periode])
        demi = 1.96 * sigma * math.sqrt(1 + (h - 1) * a * a)
        sortie.append({"mois": mois, "volume": round(valeur, 1),
                       "bas": round(max(0.0, valeur - demi), 1), "haut": round(valeur + demi, 1)})
    return sortie


def _label_final(labels):
    return labels[-1]


def _mae(reel, prevu):
    return sum(abs(r - p) for r, p in zip(reel, prevu)) / len(reel)


# ------------------------------------------------------------------------------------- moteur SARIMAX
def _importer():
    """Importe pandas + le module SARIMAX du dépôt. Lève une exception si absent OU corrompu."""
    chemin = os.path.join(settings.ROOT_DIR, "time_series")
    if chemin not in sys.path:
        sys.path.append(chemin)
    import pandas as pd                                  # noqa: WPS433
    import forecast_volume as fv                         # noqa: WPS433 — module du dépôt (pilier 4)
    return fv, pd


def _sarimax(fv, pd, labels, valeurs, horizon):
    """Retourne (prévisions, a_convergé). Un avertissement de non-convergence = résultat peu fiable."""
    import warnings
    serie = pd.Series([float(v) for v in valeurs], index=pd.to_datetime([l + "-01" for l in labels]))
    serie.index.freq = "MS"
    with warnings.catch_warnings(record=True) as avis:
        warnings.simplefilter("always")
        moyenne, ic = fv.sarimax_forecast(serie, horizon)
    converge = not any("converge" in str(a.message).lower() for a in avis)
    prevu = [{"mois": d.strftime("%Y-%m"), "volume": round(float(v), 1),
              "bas": round(float(ic.iloc[i, 0]), 1), "haut": round(float(ic.iloc[i, 1]), 1)}
             for i, (d, v) in enumerate(moyenne.items())]
    return prevu, converge


# ------------------------------------------------------------------------------------------ assemblage
def _moteur_avance(labels, valeurs, horizon):
    """(nom_moteur, nom_modèle, fonction(labels, valeurs, h) -> (prévisions, a_convergé), note)."""
    note = None
    try:
        fv, pd = _importer()
        return "statsmodels", "SARIMAX", (lambda l, v, h: _sarimax(fv, pd, l, v, h)), None
    except ImportError as e:
        note = f"pandas / statsmodels ne sont pas installés ({e}) : modèle Holt-Winters intégré utilisé à la place de SARIMAX."
    except Exception as e:  # noqa: BLE001 — fichier corrompu (octets nuls…), version incompatible…
        note = f"pandas / statsmodels sont installés mais inutilisables ({type(e).__name__} : {e}) : modèle Holt-Winters intégré utilisé à la place de SARIMAX."
    return "integre", "Holt-Winters", (lambda l, v, h: (holt_winters(l, v, h), True)), note


def _calculer(tax: str, horizon: int) -> dict:
    if tax not in IMPOTS:
        return {"disponible": False, "message": f"Type d'impôt inconnu (attendu : {', '.join(IMPOTS)})."}
    cle = (tax, horizon, date.today().strftime("%Y-%m"))
    if cle in _resultats:
        return _resultats[cle]
    labels, valeurs = serie_simulee(tax)
    moteur, modele, avance, note = _moteur_avance(labels, valeurs, horizon)

    try:
        prevu, converge = avance(labels, valeurs, horizon)
    except Exception as e:  # noqa: BLE001 — SARIMAX peut échouer à l'exécution : on retombe sur le moteur intégré
        if moteur == "integre":
            raise
        note = f"SARIMAX a échoué ({type(e).__name__} : {e}) : modèle Holt-Winters intégré utilisé à la place."
        moteur, modele = "integre", "Holt-Winters"
        avance = lambda l, v, h: (holt_winters(l, v, h), True)  # noqa: E731
        prevu, converge = avance(labels, valeurs, horizon)
    converge_global = None if moteur == "integre" else converge

    base = baseline_saisonnier(labels, valeurs, horizon)
    mois_prevus = _mois_suivants(labels[-1], horizon)
    baseline = [{"mois": mo, "volume": round(v, 1)} for mo, v in zip(mois_prevus, base)]

    backtest = None
    try:
        test, entrainement, lab_ent = valeurs[-6:], valeurs[:-6], labels[:-6]
        mae_base = _mae(test, baseline_saisonnier(lab_ent, entrainement, 6))
        p_bt, conv_bt = avance(lab_ent, entrainement, 6)
        mae_av = _mae(test, [p["volume"] for p in p_bt])
        backtest = {"mois": 6, "modele_avance": modele, "mae_baseline": round(mae_base, 1), "mae_avance": round(mae_av, 1),
                    "avance_converge": bool(conv_bt),
                    # un modèle qui n'a pas convergé ne peut pas être déclaré « meilleur »
                    "meilleur": modele if (mae_av < mae_base and conv_bt) else "Baseline saisonnier"}
    except Exception as e:  # noqa: BLE001
        print(f"[PRÉVISION] Backtest indisponible ({e})")

    resultat = {
        "disponible": True, "tax": tax, "horizon": horizon, "serie_simulee": True, "unite": "réclamations par mois",
        "moteur": moteur, "modele_avance": modele, "note": note,
        "historique": [{"mois": l, "volume": int(v)} for l, v in zip(labels, valeurs)],
        "baseline": baseline, "avance": prevu, "avance_converge": converge_global, "backtest": backtest,
    }
    # Anciennes clés (page Prévisions d'avant le moteur intégré) : renseignées seulement si c'est vraiment SARIMAX.
    sarimax = moteur == "statsmodels"
    resultat["sarimax"] = prevu if sarimax else None
    resultat["sarimax_converge"] = converge_global if sarimax else None
    if backtest and sarimax:
        backtest["mae_sarimax"], backtest["sarimax_converge"] = backtest["mae_avance"], backtest["avance_converge"]
    _resultats[cle] = resultat
    return resultat


def previsions_saisonnieres(tax: str, horizon: int = 6) -> dict:
    """Prévision saisonnière. Ne lève JAMAIS d'exception : en dernier recours, un message clair s'affiche dans la page."""
    try:
        return _calculer(tax, horizon)
    except Exception as e:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        return {"disponible": False, "message": f"Prévision saisonnière indisponible ({type(e).__name__} : {e})."}

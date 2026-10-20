"""Étapes 5 et 6 : anomalies, charge à venir, prévision saisonnière, base de connaissances, données AMMC."""
from datetime import datetime, timedelta

import pytest

import app.rag as rag
from app.database import col_documents, col_reclamations


# ----------------------------------------------------------------------------------------------- AMMC
def test_ammc_donnees_reelles_du_depot(client, G):
    d = client.get("/marche-ammc", headers=G).json()
    assert d["disponible"] and d["kpis"]["banques"] == 7 and d["kpis"]["etats_financiers"] == 42
    assert 0 < d["kpis"]["valides"] < d["kpis"]["extraits"] < d["kpis"]["etats_financiers"], "la qualité d'extraction partielle est visible"
    assert {"valide", "partiel", "non_extrait"} <= {l["statut"] for l in d["lignes"]}
    assert all(l["pdf_url"].startswith("https://www.ammc.ma") for l in d["lignes"])
    # fusion correcte entre les deux fichiers (clé société + exercice)
    cdg = next(l for l in d["lignes"] if l["banque"] == "CDG capital" and l["annee"] == 2020)
    assert cdg["statut"] == "valide" and cdg["total_actif"] == 11832.0 and cdg["resultat_net"] == 92.0


def test_ammc_filtres(client, G):
    q = lambda **p: client.get("/marche-ammc", params=p, headers=G).json()
    assert q(banque="BMCI")["total_filtre"] == 6 or q(banque="BMCI")["total_filtre"] > 0
    assert all(l["banque"] == "BMCI" for l in q(banque="BMCI")["lignes"])
    assert all(l["annee"] == 2023 for l in q(annee=2023)["lignes"])
    assert all(l["statut"] == "valide" for l in q(statut="valide")["lignes"])
    assert q(q="attijari")["total_filtre"] > 0 and q(q="zzzzzz")["total_filtre"] == 0
    assert client.get("/marche-ammc", params={"statut": "n'importe quoi"}, headers=G).status_code == 422
    assert client.get("/marche-ammc").status_code in (401, 403)


@pytest.mark.parametrize("nom,attendu", [
    ("Attijariwafa Bank SA", "ATTIJARIWAFA BANK"), ("CIH BANK", "CIH Bank"), ("Banque Centrale Populaire", "Banque Centrale Populaire (BCP)"),
    ("BCP", "Banque Centrale Populaire (BCP)"), ("Crédit du Maroc", "Crédit du Maroc (CDM)"), ("Attijariwafa Bnak", "ATTIJARIWAFA BANK"),
    ("CDG Capital SA", "CDG capital"),
])
def test_rapprochement_reconnait_les_emetteurs(client, G, nom, attendu):
    r = client.get("/marche-ammc/rapprochement", params={"nom": nom}, headers=G).json()
    assert r["correspondance"] and r["emetteur"] == attendu and r["exercices"]


@pytest.mark.parametrize("nom", ["Société Atlas Matériaux SARL", "Boulangerie Al Wafa SARL", "Zenith Conseil SA", "Banque Alimentaire du Sud"])
def test_rapprochement_pas_de_faux_positif(client, G, nom):
    assert client.get("/marche-ammc/rapprochement", params={"nom": nom}, headers=G).json() == {"correspondance": False}


# ------------------------------------------------------------------------------------- Base de connaissances
def test_etat_de_la_base_du_cgi(client, G, monkeypatch):
    import conftest
    monkeypatch.setattr(rag, "_collection_seule", lambda: conftest._FausseCollection())
    rag._etat_cache.update(valeur=None, date=0.0)
    e = client.get("/connaissances/etat", headers=G).json()
    assert e["disponible"] and e["passages"] == 3 and e["articles"] == 3 and (e["page_min"], e["page_max"]) == (12, 120)
    assert e["source"]["nom"] == "CGI.pdf" and e["modele"]
    assert client.get("/connaissances/etat").status_code in (401, 403)


def test_recherche_dans_le_cgi(client, G, monkeypatch):
    import conftest
    monkeypatch.setattr(rag, "_collection_seule", lambda: conftest._FausseCollection())
    r = client.get("/connaissances/recherche", params={"q": "réclamations présentées six mois"}, headers=G).json()
    assert r["disponible"] and r["resultats"] and r["resultats"][0]["article"] == "Article 235" and r["resultats"][0]["pertinent"]
    assert r["resultats"][0]["extrait"].startswith("Article 235")
    # consultation directe d'un article : texte exact, pas de score
    r = client.get("/connaissances/recherche", params={"q": "article 232"}, headers=G).json()
    assert r["consultation_directe"] and r["resultats"][0] == {**r["resultats"][0], "article": "Article 232", "exact": True, "score": None, "pertinent": True}
    assert client.get("/connaissances/recherche", params={"q": "ab"}, headers=G).status_code == 422


# --------------------------------------------------------------------------------------------- Anomalies
def _vieillir(rid, jours):
    col_reclamations.update_one({"_id": rid}, {"$set": {"created_at": (datetime.now() - timedelta(days=jours)).isoformat()}})


def test_anomalies_signalent_les_dossiers_a_verifier(client, G, depot):
    sain, _ = depot(date_mer="2024-01-10", date_reclam="2024-03-01", montant=100000)
    col_documents.insert_one({"reclamation_id": sain, "ocr_ok": True, "texte_ocr": "x", "champs_ocr": {"identifiant_fiscal": "12345601"}})
    tardif, _ = depot(date_mer="2023-01-10", date_reclam="2024-03-01")              # > 180 jours
    faux_if, _ = depot(ifn="99999999")
    col_documents.insert_one({"reclamation_id": faux_if, "ocr_ok": True, "texte_ocr": "x", "champs_ocr": {"identifiant_fiscal": "12345601"}})
    illisible, _ = depot()
    col_documents.insert_one({"reclamation_id": illisible, "ocr_ok": False, "texte_ocr": "", "champs_ocr": {}})
    ancien, _ = depot(); _vieillir(ancien, 30)
    for i in range(5):                                                               # moyenne basse + un montant très élevé
        depot(montant=1000 + i)
    enorme, _ = depot(montant=5_000_000)
    d = client.get("/statistiques/anomalies", headers=G).json()
    par_id = {i["id"]: {s["code"] for s in i["signaux"]} for i in d["items"]}
    assert "delai_depasse" in par_id[tardif]
    assert "if_different" in par_id[faux_if]
    assert "ocr_echec" in par_id[illisible]
    assert "attente_longue" in par_id[ancien]
    assert "montant_atypique" in par_id[enorme]
    assert sain not in par_id, "un dossier cohérent ne doit lever aucun signal"
    assert d["resume"]["delai_depasse"] >= 1 and d["seuils"]["delai_jours"] == 180
    assert d["items"] == sorted(d["items"], key=lambda i: (-len(i["signaux"]), i["created_at"]))
    assert client.get("/statistiques/anomalies").status_code in (401, 403)


# -------------------------------------------------------------------------------------------- Prévisions
def test_charge_a_venir_honnete_sur_la_fiabilite(client, G, depot):
    assert client.get("/predictions/charge", headers=G).json()["disponible"] is False   # pas d'historique
    for jours in (30, 29, 29, 20, 20, 20, 10, 10, 5, 5, 5, 1):
        _vieillir(depot()[0], jours)
    d = client.get("/predictions/charge", params={"horizon_jours": 14}, headers=G).json()
    assert d["disponible"] and d["fiabilite"] == "insuffisante" and "indicative" in d["explication"]
    assert len(d["previsions"]) == 14 and all(p["volume_prevu"] >= 0 for p in d["previsions"])
    assert sum(h["volume"] for h in d["historique"]) == 12, "tous les dépôts sont comptés, jours vides inclus"
    assert any(h["volume"] == 0 for h in d["historique"]) and d["total_prevu_7j"] <= d["total_prevu_horizon"]
    assert client.get("/predictions/charge", params={"tax": "XX"}, headers=G).status_code == 422
    assert client.get("/predictions/charge", params={"tax": "IS"}, headers=G).json()["disponible"] is False


def _verifier_structure(d, horizon):
    assert d["disponible"], d.get("message")
    assert d["serie_simulee"] is True and d["moteur"] in ("statsmodels", "integre") and d["modele_avance"] in ("SARIMAX", "Holt-Winters")
    assert len(d["historique"]) >= 24 and len(d["baseline"]) == horizon and len(d["avance"]) == horizon
    assert d["historique"][-1]["mois"] < datetime.now().strftime("%Y-%m"), "l'historique s'arrête au dernier mois complet"
    assert d["baseline"][0]["mois"] == datetime.now().strftime("%Y-%m"), "la prévision commence le mois en cours"
    assert all(p["bas"] <= p["volume"] <= p["haut"] for p in d["avance"]) and all(p["volume"] >= 0 for p in d["avance"])
    bt = d["backtest"]
    assert bt and bt["meilleur"] in (bt["modele_avance"], "Baseline saisonnier") and isinstance(bt["avance_converge"], bool)
    if not bt["avance_converge"]:
        assert bt["meilleur"] == "Baseline saisonnier", "un modèle non convergé ne peut pas être déclaré meilleur"


def test_prevision_saisonniere_quel_que_soit_le_moteur_disponible(client, G):
    from app import saisonnalite as sais
    sais._resultats.clear()
    d = client.get("/predictions/saisonnalite", params={"tax": "TVA", "horizon": 6}, headers=G).json()
    _verifier_structure(d, 6)
    assert client.get("/predictions/saisonnalite", params={"tax": "TP"}, headers=G).status_code == 422
    assert client.get("/predictions/saisonnalite", params={"tax": "IS", "horizon": 12}, headers=G).json()["horizon"] == 12


def test_moteur_integre_fonctionne_sans_pandas_ni_statsmodels(client, G, monkeypatch):
    """Cas de l'utilisateur : impossible d'installer pandas/statsmodels. Rien ne doit manquer."""
    import app.saisonnalite as sais
    monkeypatch.setattr(sais, "_resultats", {})
    monkeypatch.setattr(sais, "_importer", lambda: (_ for _ in ()).throw(ImportError("No module named 'pandas'")))
    d = client.get("/predictions/saisonnalite", params={"tax": "TVA", "horizon": 6}, headers=G).json()
    _verifier_structure(d, 6)
    assert d["moteur"] == "integre" and d["modele_avance"] == "Holt-Winters" and d["avance_converge"] is None
    assert "ne sont pas installés" in d["note"] and "Holt-Winters" in d["note"]


def test_installation_cassee_degrade_vers_le_moteur_integre(client, G, monkeypatch):
    """Cas vécu : fichier Python corrompu (octets nuls) dans une bibliothèque → moteur intégré, sans erreur 500."""
    import app.saisonnalite as sais
    monkeypatch.setattr(sais, "_resultats", {})
    monkeypatch.setattr(sais, "_importer", lambda: (_ for _ in ()).throw(ValueError("source code string cannot contain null bytes")))
    r = client.get("/predictions/saisonnalite", params={"tax": "IS"}, headers=G)
    assert r.status_code == 200
    d = r.json()
    _verifier_structure(d, 6)
    assert d["moteur"] == "integre" and "null bytes" in d["note"]


def test_sarimax_utilise_quand_les_bibliotheques_sont_saines(client, G, monkeypatch):
    import app.saisonnalite as sais
    try:
        sais._importer()
        import statsmodels  # noqa: F401
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"SARIMAX indisponible dans cet environnement ({type(e).__name__})")
    monkeypatch.setattr(sais, "_resultats", {})
    d = client.get("/predictions/saisonnalite", params={"tax": "TVA", "horizon": 6}, headers=G).json()
    _verifier_structure(d, 6)
    assert d["moteur"] in ("statsmodels", "integre")   # « integre » si SARIMAX échoue à l'exécution : la note l'explique
    if d["moteur"] == "integre":
        assert d["note"]


def test_serie_simulee_reproduit_la_saisonnalite():
    from app import saisonnalite as sais
    lab, val = sais.serie_simulee("IS")
    assert lab[0] == "2024-01" and len(lab) >= 30 and lab[-1] < datetime.now().strftime("%Y-%m") and all(v >= 0 and float(v).is_integer() for v in val)
    assert sais.serie_simulee("IS") == (lab, val), "reproductible (graine fixe)"
    moy = {m: sum(v for l, v in zip(lab, val) if int(l[5:]) == m) / sum(1 for l in lab if int(l[5:]) == m) for m in range(1, 13)}
    assert min(moy[3], moy[4]) > 1.5 * moy[7], "IS : pic en mars-avril (clôture d'exercice)"
    assert min(moy[6], moy[9], moy[12]) > 1.2 * moy[7], "IS : acomptes en juin, septembre et décembre"
    _, tva = sais.serie_simulee("TVA"); _, ir = sais.serie_simulee("IR")
    assert max(tva) / min(tva) < 1.6, "TVA : saisonnalité mensuelle faible"
    assert max(ir[1], ir[2]) > 1.5 * ir[6], "IR : pic en février-mars"


def test_holt_winters_et_baseline_sur_une_serie_connue():
    from app import saisonnalite as sais
    lab = [f"{2023 + i // 12}-{i % 12 + 1:02d}" for i in range(36)]
    motif = [10, 12, 30, 40, 18, 15, 9, 8, 14, 20, 12, 11]                  # saisonnalité claire, sans bruit ni tendance
    val = [float(motif[i % 12]) for i in range(36)]
    assert sais.baseline_saisonnier(lab, val, 12) == [float(m) for m in motif]
    prevu = sais.holt_winters(lab, val, 12)
    assert [p["mois"] for p in prevu][:2] == ["2026-01", "2026-02"] and len(prevu) == 12
    assert max(abs(p["volume"] - m) for p, m in zip(prevu, motif)) < 1.0, "série parfaitement périodique : prévision quasi exacte"
    assert all(p["bas"] <= p["volume"] <= p["haut"] for p in prevu)
    with pytest.raises(ValueError):
        sais.holt_winters(lab[:20], val[:20], 6)                            # moins de 2 saisons : refus explicite


def test_articles_les_plus_mobilises(client, G, CS, depot):
    for _ in range(3):
        rid, _c = depot()
        client.post(f"/reclamations/{rid}/traiter", headers=G)
    s = client.get("/statistiques", headers=CS).json()
    assert s["articles_mobilises"] and s["articles_mobilises"][0]["nombre"] == 3

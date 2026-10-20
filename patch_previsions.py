"""Met à jour la page Prévisions pour afficher le bon nom de modèle (SARIMAX ou Holt-Winters).
Usage (depuis la racine du projet geif-dgi-pfa) :  python patch_previsions.py
Sans danger : s'arrête sans rien écrire si le fichier n'a pas la forme attendue, et peut être relancé."""
import sys
p = "frontend/app/js/previsions.js"
s = open(p, encoding="utf-8").read()
if "modele_avance" in s:
    print("Déjà à jour."); sys.exit(0)
rep = [
 ('sous: "Historique simulé, baseline saisonnier et SARIMAX (intervalle de confiance à 95 %)"', 'sous: "Historique simulé, baseline saisonnier et modèle avancé (intervalle de confiance à 95 %)"'),
 ('h("p", { class: "muted" }, "Modèle de séries temporelles : baseline saisonnier et SARIMAX.")', 'h("p", { class: "muted" }, "Baseline saisonnier et modèle avancé (SARIMAX si disponible, sinon Holt-Winters intégré).")'),
 ('      const sar = d.sarimax;', '      const sar = d.avance, nomAvance = d.modele_avance;'),
 ('{ label: "SARIMAX", data:', '{ label: nomAvance, data:'),
 ('[["Mois"], ["Baseline", 1], ["SARIMAX", 1], ["Intervalle 95 %", 1]]', '[["Mois"], ["Baseline", 1], [nomAvance, 1], ["Intervalle 95 %", 1]]'),
 ('h("div", { class: "fact" }, h("span", {}, "SARIMAX"), h("strong", {}, nombre(bt.mae_sarimax)))', 'h("div", { class: "fact" }, h("span", {}, nomAvance), h("strong", {}, nombre(bt.mae_avance)))'),
 ('bt.sarimax_converge === false ? h("div", { class: "alert warn", style: "margin-top:12px" }, icon("alert"), "SARIMAX n\'a pas convergé sur ce test : son erreur n\'est pas représentative de sa précision.") : null,', 'bt.avance_converge === false ? h("div", { class: "alert warn", style: "margin-top:12px" }, icon("alert"), `${nomAvance} n\'a pas convergé sur ce test : son erreur n\'est pas représentative de sa précision.`) : null,'),
 ('sar ? (d.sarimax_converge === false ? h("div", { class: "alert warn", style: "margin-top:14px" }, icon("alert"), "Sur la série complète, SARIMAX signale une convergence incomplète : prudence sur ses valeurs.") : null)\n                : h("div", { class: "alert warn", style: "margin-top:14px" }, icon("alert"), "SARIMAX n\'a pas pu être calculé : seule la baseline saisonnière est affichée."))));', 'd.avance_converge === false ? h("div", { class: "alert warn", style: "margin-top:14px" }, icon("alert"), `Sur la série complète, ${nomAvance} signale une convergence incomplète : prudence sur ses valeurs.`) : null)));'),
 ('      g.carte.querySelector(".chart-box").replaceChildren(g.canvas);\n      const recent = d.historique.slice(-24)', '      g.carte.querySelector(".chart-box").replaceChildren(g.canvas);\n      moteur.replaceChildren(d.note ? h("div", { class: "alert info", style: "margin-bottom:14px" }, icon("alert"), d.note) : null);\n      const recent = d.historique.slice(-24)'),
 ('  const resultats = h("div");\n\n  async function charger() {', '  const moteur = h("div");\n  const resultats = h("div");\n\n  async function charger() {'),
 ('h("div", { class: "chart-grid", style: "margin-bottom:16px" }, g.carte), resultats);', 'moteur, h("div", { class: "chart-grid", style: "margin-bottom:16px" }, g.carte), resultats);'),
]
manque = [a[:70] for a, _ in rep if s.count(a) != 1]
if manque:
    print("Fichier différent de celui attendu, RIEN modifié. Passages introuvables :"); [print(" -", m) for m in manque]; sys.exit(1)
for a, b in rep:
    s = s.replace(a, b)
open(p, "w", encoding="utf-8").write(s)
print("previsions.js mis à jour.")

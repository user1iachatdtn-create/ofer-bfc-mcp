---
title: OFER BFC MCP
emoji: 🏭
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
short_description: Interroger OFER BFC en langage naturel (serveur MCP)
---

# Serveur MCP OFER BFC

Serveur MCP qui permet à un assistant IA d'interroger en langage naturel les indicateurs de
l'Observatoire du foncier économique régional de Bourgogne-Franche-Comté (OFER BFC, millésime 2026,
données ouvertes sous Licence Ouverte 2.0, https://oferbfc.fr).

- Point d'accès MCP (Streamable HTTP) : `https://<votre-espace>.hf.space/mcp`
- Outils : `decrire_donnees`, `trouver_territoire`, `requete_sql` (SELECT en lecture seule)
- Accès protégé par le jeton défini dans le secret `MCP_TOKEN` de l'espace :
  en-tête `Authorization: Bearer <jeton>` ou paramètre `?token=<jeton>`.

Sécurité : base DuckDB ouverte en lecture seule, sans accès aux fichiers ni au réseau,
configuration verrouillée, 20 s et 200 lignes maximum par requête.

Prototype — Région Bourgogne-Franche-Comté, service Data, IA & Usages numériques.

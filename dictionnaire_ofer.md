# Couche sémantique OFER BFC — millésime 2026

Contexte donné au modèle avant toute requête. Source : https://oferbfc.fr/indicateurs-metadonnees
(liste complète des 182 champs : tableur « métadonnées 2026 » sur cette page).

## Tables
- `sites` : 1 ligne par site économique (3 581 lignes). Grain le plus fin.
- `epci` : 1 ligne par intercommunalité. `communes` : 1 ligne par commune. `region` : 1 ligne.
- Règle : pour un total par EPCI ou région, lire `epci` ou `region` (chiffres officiels).
  Pour un regroupement absent (département, SCoT, zone d'emploi, Territoire d'industrie,
  PETR), faire un SUM sur `sites`. Contrôle fait : les sommes sur `sites` = les tables officielles.

## Rattachements territoriaux (présents dans `sites`)
site_id, site_nom, insee_com / site_comm_nom, siren_epci, lib_epci, insee_dep, nom_dep,
ze2020 / libze2020 (zone d'emploi), lib_ti (Territoire d'industrie), scot,
siren_terrpr / nom_terrpr (Pays/PETR), nom_reg.
- Noms d'EPCI au format officiel : « CA du Grand Dole », « CU Le Creusot Montceau-les-Mines ».
  Toujours résoudre le nom donné par l'utilisateur via l'outil `trouver_territoire`.

## Typologie
- `notr` : '0 - non renseigné', '1 - ZAE', '2 - site historique', '3 - établissement isolé',
  '4 - réserve foncière' (zones AU des documents d'urbanisme).
- `nbse`, `nbsest01..04` : nombre de sites (par sous-type, même codes que notr).

## Surfaces (hectares sauf mention)
- `sfse` : surface des sites économiques (ha). **Utiliser `sfse` pour la surface totale d'un site.**
- `fesf` : surface totale du foncier économique. ⚠ dans `sites`, exprimée en **m²**
  (ha dans `epci`/`region`). Diviser par 10 000 dans `sites`.
- `fesfmf01/02/03` : maîtrise foncière publique / privée / mixte (00 = non renseigné).
- `fesfam01` non viabilisé, `fesfam04` viabilisation en cours, `fesfam05` viabilisé, `fesfam06` non aménageable.
- `fesfcom01` aucune commercialisation, `02` en vente, `03` réservé, `04` vendu, `05` non commercialisable.
- `fesfocc01` inoccupé, `02` friche, `04` transitoire, `05` occupé, `10` vacant, `00` inconnu.
- `fesfusa03` bâti productif, `01` voirie/parkings, `06` espace vert, `10` dépôt/stockage, `11` EnR, `12` terrain vague…

## Surface utile et disponibilités (ha)
- `insfsu` surface utile ; `insfsused` utilisée ; `insfsuable` non utilisée ; `insfsuva` vacante.
- `insusedtx` part d'utilisation de la surface utile (recalculer SUM(insfsused)/SUM(insfsu) pour un agrégat, ne jamais faire la moyenne des taux).
- **Disponibilité** — vocabulaire à respecter dans les réponses :
  - `indispo1c` : **disponible immédiatement à la vente** (public, viabilisé ou en cours, en vente).
  - `indispo1r` : viabilisé disponible mais **réservé / sous promesse**.
  - `indispo2` : **réserves publiques mobilisables à moyen terme** (non aménagées).
  - `indispo3` : réserves foncières des entreprises (`3u` dents creuses en surface utile, `3n` hors SU).
  - `indispo4` : mobilisable à long terme via droit de préemption. `indispo0` : non valorisable.
  - « Terrain disponible » sans précision = `indispo1c`, et le dire.

## Tènements (grands terrains d'un seul tenant)
Préfixe = gisement, suffixe = classe de taille ; `nbt` = nombre, `sft` = surface (ha).
- `i1c_` viabilisés disponibles immédiatement ; `i2_` réserves foncières publiques ; `isu_` terrains inoccupés de la surface utile.
- Classes : `10hap` ≥10 ha, `5_10ha`, `2_5ha`, `1_2ha`, `50a_1ha` (0,5–1 ha), `10a_50a` (0,1–0,5 ha), `1a_10a` (100–1000 m²).
  Ex. « terrains viabilisés d'au moins 5 ha » = i1c_nbt10hap + i1c_nbt5_10ha.

## Emplois et établissements
- `etab` établissements ; `emploi` estimation AER des emplois.
- Par secteur A17 : `etab*` / `emploi*` + az, c1..c5, de, fz, gz, hz, iz, jz, kz, lz, mn, oq, ru.
- `a17majorit` secteur majoritaire ; `spheredom` sphère dominante (productive/présentielle) ;
  `empprod` / `emppres` emplois sphère productive / présentielle.

## Artificialisation
- `ocsenaf_a` / `ocsenaf_b` : surface non artificialisée (OCS GE IGN) 2010-11 / 2017-18.

## Règles de requête
- Pour le portrait d'un territoire, utiliser d'abord l'outil `portrait_territoire` (indicateurs déjà libellés).
- Jamais de `SELECT *` : nommer les colonnes utiles (25 au plus). Chaque ligne revient en {colonne: valeur}.

## Règles de réponse
1. Citer le millésime (2026), l'échelle et la variable utilisée, avec son libellé en clair.
2. Montrer la requête exécutée.
3. Si la question sort du périmètre (prix, propriétaires, occupants nominatifs), le dire.

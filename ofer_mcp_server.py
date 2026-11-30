"""Serveur MCP « OFER BFC » — interroger l'observatoire du foncier économique en langage naturel.

Charge les 4 jeux d'indicateurs (millésime 2026) depuis l'API Data4Citizen d'oferbfc.fr
dans DuckDB, puis expose trois outils à un assistant IA (Claude, ou tout client MCP) :
  - decrire_donnees()        -> couche sémantique (dictionnaire_ofer.md)
  - trouver_territoire(nom)  -> résout « Grand Dole » en « CA du Grand Dole »
  - portrait_territoire(nom) -> indicateurs clés d'un territoire, libellés en clair
  - requete_sql(sql)         -> exécute un SELECT en lecture seule (25 colonnes au plus)

Installation : aucune si vous utilisez uv (voir la configuration Claude Desktop).
Diagnostic    : uv run --with "mcp>=2" --with duckdb --with httpx --with truststore python ofer_mcp_server.py --test
Données       : chargées à la première question, puis gardées dans ofer_cache.duckdb
                (rechargées si plus de 7 jours ; supprimer ce fichier pour forcer la mise à jour).

Mode HTTP (hébergement, ex. Hugging Face Spaces) :
  python ofer_mcp_server.py --http            -> écoute sur 0.0.0.0:$PORT (7860 par défaut), chemin /mcp
  Variables : MCP_TOKEN (jeton exigé des clients : en-tête « Authorization: Bearer … » ou ?token=…),
              OFER_CACHE_DIR (dossier du cache, par défaut celui du script).

Sécurité : la base est verrouillée en lecture seule, sans accès aux fichiers ni au réseau,
chaque requête est limitée à 20 secondes et 200 lignes.
"""
from __future__ import annotations

import difflib
import os
import threading
import re
import sys
import time
import urllib.request
from pathlib import Path

import duckdb
import httpx
from mcp.server.mcpserver import MCPServer

API = "https://oferbfc.fr/d4c/api/records/1.0/search/"
JEUX = {
    "sites": "ofer-bfc-indicateurs-du-foncier-conomique-par-site-conomique-millsime-2026_20261125103558",
    "communes": "ofer-bfc-indicateurs-du-foncier-conomique-par-commune-millsime-2026_20261125103701",
    "epci": "ofer-bfc-indicateurs-du-foncier-conomique-par-intercommunalit-epci-millsime-2026_20261125103839",
    "region": "ofer-bfc-indicateurs-du-foncier-conomique-lchelle-rgionale-millsime-2026_20261125103926",
}
# Champs texte : tout le reste est converti en nombre.
TEXTE = re.compile(
    r"^(layer|millesime|site_id|site_nom|site_comm_nom|insee_com|site_comm_insee|siren_epci|lib_epci|"
    r"insee_dep|nom_dep|ze2020|libze2020|lib_ze2020|insee_reg|nom_reg|siren_terrpr|nom_terrpr|"
    r"lib_ti|scot|notr|a17majorit|a17rang2|a17rang3|spheredom|sectdom|emploigdom|nom_com|lib_com)$"
)
DOSSIER = Path(__file__).resolve().parent
DICTIONNAIRE = (DOSSIER / "dictionnaire_ofer.md").read_text(encoding="utf-8")
CACHE = Path(os.environ.get("OFER_CACHE_DIR", DOSSIER)) / "ofer_cache.duckdb"
MAX_LIGNES = 200
MAX_COLONNES = 25
MAX_AGE_JOURS = 7
DELAI_REQUETE_S = 20
VERROU = threading.Lock()  # une requête à la fois sur la base

mcp = MCPServer("ofer-bfc")
db = None  # connexion DuckDB, ouverte à la première question


def log(msg: str) -> None:
    print(f"[ofer-bfc] {msg}", file=sys.stderr, flush=True)


def client_http() -> httpx.Client:
    """Client HTTP qui reprend le proxy et les certificats de Windows (réseau d'entreprise)."""
    kwargs: dict = {"timeout": 30}
    proxies = urllib.request.getproxies()  # lit la configuration proxy de Windows
    proxy = proxies.get("https") or proxies.get("http")
    if proxy:
        if "://" not in proxy:
            proxy = "http://" + proxy
        kwargs["proxy"] = proxy
        log(f"proxy utilisé : {proxy}")
    try:  # certificats du magasin Windows (inspection SSL du réseau)
        import ssl
        import truststore
        kwargs["verify"] = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        log("truststore absent : certificats Python par défaut")
    return httpx.Client(**kwargs)


def telecharger(dataset: str) -> list[dict]:
    lignes, start = [], 0
    with client_http() as c:
        while True:
            rep = c.get(API, params={"dataset": dataset, "rows": 1000, "start": start})
            rep.raise_for_status()
            r = rep.json()
            recs = r.get("records", [])
            for rec in recs:
                f = {k: v for k, v in rec["fields"].items() if k not in ("_full_text", "geo_shape", "_id")}
                lignes.append(f)
            start += 1000
            if len(recs) < 1000 or start >= r.get("nhits", 0):
                return lignes


def charger(table: str, lignes: list[dict]) -> None:
    """Charge les lignes dans une table typée (texte ou nombre), via un fichier JSON temporaire."""
    import json
    import tempfile
    cols = sorted({k for l in lignes for k in l})
    def val(c, v):
        if v is None or TEXTE.match(c):
            return v
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        for l in lignes:
            f.write(json.dumps({c: val(c, l.get(c)) for c in cols}, ensure_ascii=False) + "\n")
        chemin = f.name
    types = ", ".join(f"'{c}': '{'VARCHAR' if TEXTE.match(c) else 'DOUBLE'}'" for c in cols)
    db.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM "
               f"read_json('{Path(chemin).as_posix()}', format='newline_delimited', columns={{{types}}})")
    Path(chemin).unlink(missing_ok=True)


def initialiser(source=None, chemin: str | Path = ":memory:") -> None:
    """Télécharge les 4 jeux et les charge dans la base indiquée."""
    global db
    source = source or telecharger
    tables = {}
    for table, dataset in JEUX.items():
        log(f"téléchargement {table}…")
        tables[table] = source(dataset)  # tout télécharger avant d'écraser le cache
    db = duckdb.connect(str(chemin))
    db.execute("SET enable_progress_bar = false")
    for table, lignes in tables.items():
        charger(table, lignes)
        log(f"{table} : {len(lignes)} lignes")


def ouvrir_verrouille(chemin: Path) -> duckdb.DuckDBPyConnection:
    """Ouvre la base pour les requêtes : pas d'accès aux fichiers ni au réseau, configuration figée."""
    con = duckdb.connect(str(chemin), read_only=True, config={
        "enable_external_access": False, "memory_limit": "1GB", "threads": 2})
    con.execute("SET enable_progress_bar = false")
    con.execute("SET lock_configuration = true")
    return con


def cache_valide() -> bool:
    return CACHE.exists() and (time.time() - CACHE.stat().st_mtime) < MAX_AGE_JOURS * 86400


def pret() -> str | None:
    """Ouvre les données au premier appel. Renvoie un message d'erreur, ou None si tout va bien."""
    global db
    if db is not None:
        return None
    if cache_valide():
        db = ouvrir_verrouille(CACHE)
        log("données lues depuis le cache local")
        return None
    try:
        tmp = CACHE.with_suffix(".tmp.duckdb")
        tmp.unlink(missing_ok=True)
        initialiser(chemin=tmp)
        db.close()
        tmp.replace(CACHE)
        db = ouvrir_verrouille(CACHE)
        return None
    except Exception as e:  # réseau, proxy, certificat…
        log(f"échec du téléchargement : {e!r}")
        db = None
        if CACHE.exists():
            db = ouvrir_verrouille(CACHE)
            log("utilisation du cache local périmé")
            return None
        return (f"Impossible de télécharger les données OFER depuis oferbfc.fr ({type(e).__name__}: {e}). "
                "Vérifier l'accès réseau / proxy, puis réessayer.")


@mcp.tool()
def decrire_donnees() -> str:
    """Dictionnaire des tables et variables OFER BFC. À lire AVANT d'écrire une requête."""
    return DICTIONNAIRE


@mcp.tool()
def trouver_territoire(nom: str) -> list[dict]:
    """Retrouve le libellé exact d'un EPCI, département, commune, SCoT, zone d'emploi,
    Territoire d'industrie ou site à partir d'un nom approximatif (ex. « Grand Dole »)."""
    with VERROU:
        return _trouver(nom)


def _trouver(nom: str) -> list[dict]:
    if (err := pret()):
        return [{"erreur": err}]
    champs = ["lib_epci", "nom_dep", "scot", "libze2020", "lib_ti", "nom_terrpr", "site_nom"]
    presents = {c for (c,) in db.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = 'sites'").fetchall()}
    res = []
    for ch in (c for c in champs if c in presents):
        valeurs = [v for (v,) in db.execute(f"SELECT DISTINCT {ch} FROM sites WHERE {ch} IS NOT NULL").fetchall()]
        cible = nom.lower()
        trouves = [v for v in valeurs if cible in v.lower()]
        trouves += difflib.get_close_matches(nom, valeurs, n=3, cutoff=0.6)
        for v in dict.fromkeys(trouves):
            res.append({"champ": ch, "valeur": v})
    return res[:15]


@mcp.tool()
def requete_sql(sql: str) -> dict:
    """Exécute une requête SELECT (DuckDB) sur les tables sites, communes, epci, region.
    Nommer les colonnes voulues (pas de SELECT *, 25 colonnes au plus) ; au plus 200 lignes.
    Chaque ligne revient sous forme {colonne: valeur}. Pour un portrait d'un territoire,
    préférer l'outil portrait_territoire. Afficher la requête à l'utilisateur avec la réponse."""
    with VERROU:
        return _requete(sql)


def _requete(sql: str) -> dict:
    if (err := pret()):
        return {"erreur": err}
    s = sql.strip().rstrip(";")
    if not re.match(r"(?is)^\s*(with|select)\b", s) or re.search(
        r"(?i)\b(insert|update|delete|drop|create|alter|attach|copy|install|load|pragma|export)\b", s
    ):
        return {"erreur": "Seules les requêtes SELECT en lecture sont autorisées."}
    minuteur = threading.Timer(DELAI_REQUETE_S, db.interrupt)
    minuteur.start()
    try:
        cur = db.execute(f"SELECT * FROM ({s}) LIMIT {MAX_LIGNES + 1}")
        cols = [d[0] for d in cur.description]
        if len(cols) > MAX_COLONNES:
            return {"erreur": f"La requête renvoie {len(cols)} colonnes : en nommer {MAX_COLONNES} au plus "
                              "(pas de SELECT *). Voir decrire_donnees, ou utiliser portrait_territoire."}
        lignes = cur.fetchall()
    except duckdb.InterruptException:
        return {"erreur": f"Requête interrompue au bout de {DELAI_REQUETE_S} s : la simplifier."}
    except duckdb.Error as e:
        return {"erreur": str(e)}
    finally:
        minuteur.cancel()
    return {
        "lignes": [{c: arrondir(v) for c, v in zip(cols, l)} for l in lignes[:MAX_LIGNES]],
        "nb_lignes": min(len(lignes), MAX_LIGNES),
        "tronque": len(lignes) > MAX_LIGNES,
        "millesime": "2026",
    }


def arrondir(v):
    """Arrondit les nombres décimaux pour des réponses lisibles (2 décimales, 4 sous 1)."""
    if isinstance(v, float):
        if v == int(v) and abs(v) < 1e15:
            return int(v)
        return round(v, 2) if abs(v) >= 1 else round(v, 4)
    return v


# --- Portrait d'un territoire : les indicateurs clés, libellés en clair ---------------------
INDICATEURS = [  # (variable, libellé, unité)
    ("nbse", "Nombre de sites économiques", "sites"),
    ("nbsest01", "dont zones d'activités (ZAE)", "sites"),
    ("nbsest02", "dont sites historiques", "sites"),
    ("nbsest03", "dont établissements isolés", "sites"),
    ("nbsest04", "dont réserves foncières (zones AU)", "sites"),
    ("sfse", "Surface des sites économiques", "ha"),
    ("fesfmf01", "Surface en maîtrise foncière publique", "ha"),
    ("fesfmf02", "Surface en maîtrise foncière privée", "ha"),
    ("indispo1c", "Disponible immédiatement à la vente (viabilisé, public)", "ha"),
    ("indispo1r", "Viabilisé mais réservé ou sous promesse", "ha"),
    ("indispo2", "Réserves publiques mobilisables à moyen terme", "ha"),
    ("indispo3", "Réserves foncières des entreprises", "ha"),
    ("fesfocc02", "Friches", "ha"),
    ("fesfocc10", "Surface vacante", "ha"),
    ("insfsu", "Surface utile", "ha"),
    ("insfsused", "Surface utile utilisée", "ha"),
    ("insfsuva", "Surface utile vacante", "ha"),
    ("i1c_nbt10hap", "Tènements viabilisés disponibles de 10 ha ou plus", "nombre"),
    ("i1c_nbt5_10ha", "Tènements viabilisés disponibles de 5 à 10 ha", "nombre"),
    ("i1c_nbt2_5ha", "Tènements viabilisés disponibles de 2 à 5 ha", "nombre"),
    ("i1c_nbt1_2ha", "Tènements viabilisés disponibles de 1 à 2 ha", "nombre"),
    ("i2_nbt10hap", "Tènements en réserve publique de 10 ha ou plus", "nombre"),
    ("i2_nbt5_10ha", "Tènements en réserve publique de 5 à 10 ha", "nombre"),
    ("etab", "Établissements", "nombre"),
    ("emploi", "Emplois estimés (AER)", "emplois"),
]
ECHELLES = {  # échelle -> colonne de filtre dans sites
    "epci": "lib_epci", "departement": "nom_dep", "scot": "scot", "zone_emploi": "libze2020",
    "territoire_industrie": "lib_ti", "pays_petr": "nom_terrpr",
}


@mcp.tool()
def portrait_territoire(nom: str) -> dict:
    """Portrait foncier d'un territoire (EPCI, département, SCoT, zone d'emploi, Territoire
    d'industrie, Pays/PETR) : indicateurs clés libellés en clair et 5 sites à plus fort potentiel.
    Le nom peut être approximatif (« Grand Dole », « Doubs »). Renvoie aussi les requêtes SQL utilisées."""
    with VERROU:
        return _portrait(nom)


def _portrait(nom: str) -> dict:
    if (err := pret()):
        return {"erreur": err}
    trouves = [t for t in _trouver(nom) if t.get("champ") in ECHELLES.values()]
    if not trouves:
        return {"erreur": f"Aucun territoire trouvé pour « {nom} ». Essayer trouver_territoire."}
    exact = [t for t in trouves if t["valeur"].lower() == nom.lower()]
    choix = (exact or trouves)[0]
    echelle = next(e for e, c in ECHELLES.items() if c == choix["champ"])
    valeur = choix["valeur"]
    dispo = lambda table: {c for (c,) in db.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name = ?", [table]).fetchall()}
    if echelle == "epci" and "lib_epci" in dispo("epci"):
        cols = [v for v, _, _ in INDICATEURS if v in dispo("epci")]
        sql = f"SELECT {', '.join(cols)} FROM epci WHERE lib_epci = '{valeur}'"
        ligne = db.execute(f"SELECT {', '.join(cols)} FROM epci WHERE lib_epci = ?", [valeur]).fetchone()
    else:
        presents = dispo("sites")
        def expression(v):
            if v == "nbse":
                return "COUNT(*)"
            if v.startswith("nbsest"):  # compte par typologie de site (notr)
                return f"COUNT_IF(notr LIKE '{v[-1]} -%')"
            return f"SUM({v})"
        cols = [v for v, _, _ in INDICATEURS if v in presents or v.startswith("nbse")]
        expr = [expression(v) for v in cols]
        sql = (f"SELECT {', '.join(f'{e} AS {v}' for e, v in zip(expr, cols))} "
               f"FROM sites WHERE {choix['champ']} = '{valeur}'")
        ligne = db.execute(f"SELECT {', '.join(expr)} FROM sites WHERE {choix['champ']} = ?", [valeur]).fetchone()
    if ligne is None:
        return {"erreur": f"Pas de données pour {valeur}."}
    vals = dict(zip(cols, ligne))
    libelles = {v: (l, u) for v, l, u in INDICATEURS}
    indicateurs = [{"indicateur": libelles[c][0], "valeur": arrondir(vals[c]), "unite": libelles[c][1],
                    "variable": c} for c in cols]
    if vals.get("insfsu"):
        indicateurs.append({"indicateur": "Taux d'utilisation de la surface utile",
                            "valeur": round(100 * (vals.get("insfsused") or 0) / vals["insfsu"], 1),
                            "unite": "%", "variable": "insfsused / insfsu"})
    sql_sites = (f"SELECT site_nom, notr, sfse, indispo1c, indispo2, emploi FROM sites "
                 f"WHERE {choix['champ']} = '{valeur}' ORDER BY indispo1c + indispo2 DESC LIMIT 5")
    cur = db.execute(f"SELECT site_nom, notr, sfse, indispo1c, indispo2, emploi FROM sites "
                     f"WHERE {choix['champ']} = ? ORDER BY indispo1c + indispo2 DESC LIMIT 5", [valeur])
    noms = [d[0] for d in cur.description]
    sites = [{n: arrondir(v) for n, v in zip(noms, l)} for l in cur.fetchall()]
    autres = [t["valeur"] for t in trouves if t is not choix][:5]
    return {
        "territoire": valeur, "echelle": echelle, "millesime": "2026",
        "source": "epci (chiffres officiels)" if echelle == "epci" else "somme des sites",
        "indicateurs": indicateurs,
        "sites_plus_fort_potentiel": sites,
        "requetes_sql": [sql, sql_sites],
        "autres_territoires_proches": autres,
    }


class JetonRequis:
    """Middleware ASGI : exige le jeton MCP_TOKEN (en-tête Bearer ou paramètre ?token=)."""

    def __init__(self, app, jeton: str):
        self.app, self.jeton = app, jeton

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"] in ("/", "/sante"):
            corps = b"Serveur MCP OFER BFC : point d'acces /mcp"
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
            return await send({"type": "http.response.body", "body": corps})
        if self.jeton:
            import hmac
            from urllib.parse import parse_qs
            entetes = dict(scope.get("headers") or [])
            auth = entetes.get(b"authorization", b"").decode()
            fourni = auth[7:] if auth.lower().startswith("bearer ") else ""
            if not fourni:
                fourni = (parse_qs(scope.get("query_string", b"").decode()).get("token") or [""])[0]
            if not hmac.compare_digest(fourni, self.jeton):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain; charset=utf-8")]})
                return await send({"type": "http.response.body", "body": b"Jeton manquant ou invalide"})
        return await self.app(scope, receive, send)


def servir_http() -> None:
    import uvicorn
    jeton = os.environ.get("MCP_TOKEN", "")
    if not jeton:
        log("ATTENTION : MCP_TOKEN non défini, le serveur est ouvert à tous")
    app = mcp.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0")
    port = int(os.environ.get("PORT", "7860"))
    log(f"serveur HTTP sur le port {port}, chemin /mcp")
    uvicorn.run(JetonRequis(app, jeton), host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    if "--test" in sys.argv:  # diagnostic en ligne de commande
        CACHE.unlink(missing_ok=True)
        err = pret()
        if err:
            print(err)
            sys.exit(1)
        print(db.execute("SELECT lib_epci, nbse, sfse, indispo1c FROM epci "
                         "WHERE lib_epci = 'CA du Grand Dole'").fetchall())
        print("OK : données chargées dans", CACHE)
    elif "--http" in sys.argv:
        servir_http()
    else:
        log("serveur démarré (données chargées à la première question)")
        mcp.run()

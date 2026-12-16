"""Dossier des sauvegardes dans le seau S3 (phase 2 du stockage S3, ``espaces/stockage.py``) : quand les fichiers déposés
sont dans S3, les archives de chaque espace et du registre commun, et les petits états qui doivent survivre à un
redéploiement (restauration en cours, historique des restaurations, résultats du contrôle de la nuit, échec de la
sauvegarde automatique) vont aussi dans le seau, sous « <préfixe>/backups/ », avec le même chemin relatif que dans le
dossier des sauvegardes (``backup-….zip``, ``spaces/<code>/…``, ``shared/registry-….zip``). Le repère
« .probant-installation » s'applique (``StockageS3Espace._appel``).

- Archives : faites dans le dossier local comme aujourd'hui (même format, même signature), puis déposées dans le seau ;
  le seau fait foi pour la liste et la rotation. Une archive absente du disque (après un redéploiement) en est
  recopiée avant tout usage (``rapatrier`` : téléchargement, puis le code de toujours, contrôles compris). Une copie
  locale n'est qu'un cache : un nom d'archive ne change jamais de contenu.
- États : lus et écrits directement dans le seau (jamais une copie locale périmée d'un autre exemplaire).
- Le dossier des sauvegardes du disque garde seulement les fichiers de passage (archive en cours, dépôt d'une archive
  d'une autre installation) et la marque d'une base SQLite abîmée (SQLite : jamais sur une plateforme jetable).
"""
import hashlib
import os
import tempfile
from pathlib import Path

from espaces import contexte as ESP
from espaces import stockage as ST

DOSSIER = "backups"
LECTURE_MAX = 64 * 1024 ** 3


def actif():
    return ST.s3_actif()


def base():
    """Préfixe des sauvegardes dans le seau : « <préfixe>/backups/ »."""
    p = (ST.reglage_s3() or {}).get("prefixe", "").strip("/")
    return f"{p}/{DOSSIER}/" if p else f"{DOSSIER}/"


def rel(chemin):
    """Chemin relatif au dossier des sauvegardes (« » pour le dossier lui-même) ; ``ValueError`` s'il est ailleurs."""
    racine = ESP.dossier_sauvegardes(ESP.PRINCIPAL)  # le dossier des sauvegardes de l'installation (SAUVEGARDES_DIR)
    r = Path(chemin).resolve().relative_to(Path(racine).resolve()).as_posix()
    return "" if r == "." else r


def _appel(operation, fonction, sous=""):
    st = ST.stockage()

    def faire():
        with st.client(base() + sous) as c:
            return fonction(c)
    return st._appel(operation, faire)


def _empreinte(chemin):
    h, taille = hashlib.sha256(), 0
    with open(chemin, "rb") as f:
        for bloc in iter(lambda: f.read(1 << 20), b""):
            h.update(bloc)
            taille += len(bloc)
    return taille, h.hexdigest()


# ---------------------------------------------------------------- archives
def publier(chemin):
    """Dépose dans le seau l'archive locale ``chemin`` (jamais par-dessus une archive du même nom : un autre exemplaire
    qui l'a faite à la même seconde garde la sienne, équivalente). Renvoie vrai si elle a été déposée."""
    chemin = Path(chemin)
    r, (taille, sha) = rel(chemin), _empreinte(chemin)
    return _appel("backup write", lambda c: c.deposer(r, str(chemin), taille, sha, type_contenu="application/zip",
                                                      sans_ecraser=True))


def retirer(chemin):
    """Supprime du seau l'archive ``chemin`` (et sa copie locale)."""
    r = rel(chemin)
    _appel("backup delete", lambda c: c.supprimer(r))
    Path(chemin).unlink(missing_ok=True)


def lister(dossier):
    """[(nom, taille)] des objets rangés directement dans ``dossier`` (un dossier des sauvegardes), sans les sous-dossiers."""
    r = rel(dossier)
    sous = f"{r}/" if r else ""
    return [(n, t) for n, t in _appel("backup list", lambda c: c.lister(pages_max=10 ** 6), sous) if "/" not in n]


def rapatrier(chemin):
    """Archive recopiée du seau sur le disque local (fichier partiel puis renommé) si elle n'y est pas, ou si la copie
    locale n'a plus la taille et l'empreinte de l'objet du seau (objet changé depuis : la copie locale n'est qu'un
    cache, le seau fait foi). Vrai si elle est là ; faux si le seau ne l'a pas."""
    chemin = Path(chemin)
    r = rel(chemin)
    partiel = chemin.with_name(f".{chemin.name}.{os.getpid()}.download.partiel")

    def lire(c):
        infos = c.taille(r)
        if infos is None:
            return False
        if chemin.is_file():
            taille, sha = infos
            if chemin.stat().st_size == taille and (not sha or _empreinte(chemin)[1] == sha):
                return True
        chemin.parent.mkdir(parents=True, exist_ok=True)
        with open(partiel, "wb") as f:
            c.lire_vers(r, f, LECTURE_MAX)
        os.replace(partiel, chemin)
        return True

    try:
        return _appel("backup read", lire)
    finally:
        partiel.unlink(missing_ok=True)


# ---------------------------------------------------------------- petits états (lus et écrits dans le seau)
def lire_etat(chemin):
    """Texte de l'état ``chemin`` (dans le dossier des sauvegardes), lu dans le seau ; None s'il n'existe pas."""
    r = rel(chemin)
    try:
        return _appel("state read", lambda c: c.lire(r, maxi=16 * 1024 * 1024)).decode("utf-8")
    except ST.ErreurStockage as e:
        if e.code == "relecture":
            return None
        raise


def ecrire_etat(chemin, texte):
    """Écrit l'état ``chemin`` dans le seau, d'un seul envoi (jamais à moitié)."""
    r, contenu = rel(chemin), texte.encode("utf-8")
    with tempfile.NamedTemporaryFile(prefix="probant-etat-") as tmp:
        tmp.write(contenu)
        tmp.flush()
        _appel("state write", lambda c: c.deposer(r, tmp.name, len(contenu), hashlib.sha256(contenu).hexdigest(),
                                                   type_contenu="application/json"))


def effacer_etat(chemin):
    r = rel(chemin)
    _appel("state delete", lambda c: c.supprimer(r))


def tout_lister():
    """[(chemin relatif au dossier des sauvegardes, taille)] de tous les objets du seau sous « backups/ »."""
    return _appel("backup list", lambda c: c.lister(pages_max=10 ** 6))

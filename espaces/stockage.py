"""Fichiers déposés (preuves, logo, imports en cours, gros exports) de l'espace courant.

- Sur disque (``StockageEspace``, par défaut) : dans le dossier de l'espace courant, MEDIA_ROOT pour l'espace principal,
  spaces-data/<code>/files pour les autres (hors de MEDIA_ROOT : la sauvegarde et la restauration du principal ne les
  touchent jamais).
- Dans un stockage compatible S3 (``StockageS3Espace``, option de l'IT, variables ``FILES_S3_*``, choisie au démarrage
  par ``STORAGES``) : pour une plateforme où le dossier des données est jeté à chaque déploiement. Même nom relatif que
  sur disque, sous « <préfixe>/<code de l'espace>/ » (principal et autres espaces séparés). Le navigateur ne reçoit
  jamais une adresse du stockage : tout passe par l'outil, avec ses droits (``url`` n'existe pas). Client :
  ``parametres/copie_s3.py`` (bibliothèque standard, signature V4), celui de la copie externe.
"""
import email.utils
import errno
import functools
import hashlib
import logging
import mimetypes
import os
import posixpath
import re
import tempfile
import uuid

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.base import File
from django.core.files.storage import FileSystemStorage, Storage
from django.core.files.utils import validate_file_name
from django.utils import timezone
from django.utils.deconstruct import deconstructible

from . import contexte as E

journal = logging.getLogger("reporting.stockage")


class StockageEspace(FileSystemStorage):
    @property
    def base_location(self):
        return str(E.dossier_medias())

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def _save(self, name, content):
        """Écrit d'abord un fichier caché à côté (« .<nom>.<n>.part »), puis le met en place d'un coup : un dépôt
        interrompu (disque plein, arrêt brutal) ne laisse jamais de fichier tronqué sous le nom d'une preuve ; en cas
        d'erreur, le fichier caché est effacé."""
        chemin = self.path(name)
        dossier = os.path.dirname(chemin)
        os.makedirs(dossier, exist_ok=True)
        tmp = os.path.join(dossier, f".{os.path.basename(chemin)}.{uuid.uuid4().hex[:8]}.part")
        try:
            with open(tmp, "xb") as f:
                for morceau in content.chunks():
                    f.write(morceau if isinstance(morceau, bytes) else morceau.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            while True:
                try:
                    os.link(tmp, chemin)  # jamais d'écrasement : le nom pris par un autre dépôt en donne un autre
                    break
                except FileExistsError:
                    name = self.get_available_name(name)
                    chemin = self.path(name)
                except OSError as e:
                    if e.errno not in (errno.EPERM, errno.EXDEV, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EMLINK):
                        raise
                    if os.path.exists(chemin):  # système de fichiers sans liens : renommage, après contrôle
                        name = self.get_available_name(name)
                        chemin = self.path(name)
                        continue
                    os.replace(tmp, chemin)
                    break
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        if self.file_permissions_mode is not None:
            os.chmod(chemin, self.file_permissions_mode)
        return os.path.relpath(chemin, self.location).replace("\\", "/")


# ---------------------------------------------------------------- stockage compatible S3
class ErreurStockage(OSError):
    """Le stockage S3 des fichiers n'a pas répondu ou a refusé la demande. ``code`` : cause en clair de
    ``copie_reseau.ErreurCopie`` (« injoignable », « droits_ecrire »…), jamais le texte du service ni un secret. Erreur
    d'entrée-sortie (``OSError``, sans numéro) : le ménage qui tolère un disque en panne tolère aussi le service."""

    REFUS = {"identifiants", "acces", "compartiment", "region", "horloge", "autre_installation"}  # réglage, pas une panne

    def __init__(self, operation, code):
        self.operation, self.code = operation, code
        super().__init__(f"S3 file storage: {operation} failed ({code})")

    @property
    def refus(self):
        """Vrai si le service refuse (droits, identifiants, seau, préfixe d'une autre installation) : réessayer ne sert à
        rien, l'IT doit corriger le réglage ; faux pour une panne passagère (pas de réponse, service indisponible)."""
        return self.code in self.REFUS or self.code.startswith("droits_")


def reglage_s3():
    """Réglage du stockage S3 (``settings.STOCKAGE_S3``, dict) ou None : toujours None dans la version tout-en-un."""
    return getattr(settings, "STOCKAGE_S3", None) or None


def s3_actif():
    """Vrai si les fichiers déposés vont dans le stockage S3 (stockage par défaut choisi au démarrage)."""
    from django.core.files.storage import storages

    return reglage_s3() is not None and isinstance(storages["default"], StockageS3Espace)


def emplacement_fichiers(code=None):
    """Où sont les fichiers déposés de l'espace ``code``, pour l'IT : le dossier, ou le seau et le préfixe (jamais de
    secret)."""
    if not s3_actif():
        return str(E.dossier_medias(code))
    r = reglage_s3()
    return f'S3 bucket "{r["compartiment"]}", prefix "{stockage().base(code)}"'


def stockage():
    """Le stockage par défaut des fichiers déposés (disque ou S3)."""
    from django.core.files.storage import storages

    return storages["default"]


def _cle_relative(name):
    """Nom relatif contrôlé (comme ``safe_join`` sur disque) : ni chemin absolu, ni « .. », ni « \\ » (deux noms
    différents sur disque, « a\\b » et « a/b », donneraient la même clé ; l'outil n'en fabrique jamais)."""
    name = str(name or "")
    if "\\" in name:
        raise SuspiciousFileOperation(f"Backslash in the name '{name}'")
    validate_file_name(name, allow_relative_path=True)
    propre = posixpath.normpath(name)
    if propre in ("", ".") or propre.startswith(("../", "/")) or propre == "..":
        raise SuspiciousFileOperation(f"Detected path traversal attempt in '{name}'")
    return propre


def nom_sur(rel):
    """Vrai si ``rel`` (nom lu dans le seau) est un nom relatif sans « .. » ni chemin absolu."""
    try:
        return _cle_relative(rel) == rel
    except SuspiciousFileOperation:
        return False


@deconstructible
class StockageS3Espace(Storage):
    """Fichiers déposés dans un seau S3 privé, sous « <préfixe><code de l'espace>/ ».

    - Écriture : contenu copié d'abord dans un fichier temporaire (empreinte SHA-256), puis un seul envoi signé ; un objet
      S3 n'apparaît qu'entier (au-delà de 16 Mo : envoi en morceaux, annulé en cas d'échec). Jamais d'écrasement : nom
      libre cherché (``get_available_name``), puis envoi conditionnel « If-None-Match: * » ; un nom pris entre-temps
      par un autre exemplaire de l'outil en donne un autre.
    - Lecture : copiée dans un fichier temporaire (en mémoire jusqu'à 8 Mo), jamais d'adresse donnée au navigateur.
    - Erreur du service : ``ErreurStockage`` (page 503 claire, ``parametres/pannes.py``), journal sans secret.
    """

    LECTURE_MAX = 4 * 1024 ** 3  # plafond d'un fichier lu (gros exports compris)
    REPERE = ".probant-installation"  # à la racine du préfixe : installation à qui il appartient
    _proprietaires = {}  # (service, seau, préfixe) : identifiant de l'installation déjà vérifié par cet exemplaire

    # -------------------------------------------------- réglage et client
    def _reglage(self):
        r = reglage_s3()
        if r is None:
            raise ErreurStockage("configuration", "absente")
        return r

    def base(self, code=None):
        """Préfixe des objets d'un espace : « <préfixe>/<code>/ »."""
        r = self._reglage()
        code = code or E.code_courant()
        prefixe = r.get("prefixe", "").strip("/")
        return f"{prefixe}/{code}/" if prefixe else f"{code}/"

    def client(self, base=None):
        from parametres.copie_s3 import ClientS3

        r = self._reglage()
        return ClientS3(r["adresse"], r.get("region", ""), r["compartiment"], r.get("style", "auto"), r["identifiant"],
                        r["secret"], base=self.base() if base is None else base, delai=r.get("delai", 30),
                        essais=r.get("essais", 3), pause=r.get("pause", 1.0))

    def verifier_installation(self):
        """``_verifier_installation`` avec les erreurs du service traduites en ``ErreurStockage``."""
        self._appel("check", lambda: None)

    def _verifier_installation(self):
        """Le préfixe appartient-il à cette installation ? Au premier usage dans cet exemplaire : repère
        « <préfixe>/.probant-installation » lu ; absent, il est posé (envoi conditionnel) avec l'identifiant de
        l'installation ; celui d'une autre installation (recette clonée avec les mêmes variables, seau partagé) :
        ``ErreurStockage`` « autre_installation », rien n'est lu, écrit ni effacé. Registre pas encore lisible (premier
        démarrage) : vérifié à l'usage suivant."""
        import json

        r = self._reglage()
        cle = (r["adresse"], r["compartiment"], r.get("prefixe", "").strip("/"))
        if cle in self._proprietaires:
            return
        try:
            from parametres.sauvegardes import identifiant_de_l_installation

            ident = identifiant_de_l_installation()
        except Exception:  # noqa: BLE001 - registre pas encore créé ou injoignable : vérifié plus tard
            return
        if not ident:
            return
        repere = f"{cle[2]}/{self.REPERE}" if cle[2] else self.REPERE
        with self.client(base="") as c:
            for _ in range(2):
                if c.taille(repere) is None:
                    with tempfile.NamedTemporaryFile(prefix="probant-s3-") as tmp:
                        contenu = json.dumps({"installation": ident}).encode()
                        tmp.write(contenu)
                        tmp.flush()
                        if not c.deposer(repere, tmp.name, len(contenu), hashlib.sha256(contenu).hexdigest(),
                                         type_contenu="application/json", sans_ecraser=True):
                            continue  # posé au même instant par un autre exemplaire : relu
                    break
                try:
                    lu = json.loads(c.lire(repere, maxi=4096)).get("installation")
                except (ValueError, AttributeError):
                    lu = None
                if lu != ident:
                    journal.error("S3 file storage: the prefix \"%s\" of the bucket belongs to another installation (%s); "
                                  "nothing is read, written or deleted there. Give each installation its own bucket or "
                                  "prefix (FILES_S3_PREFIX).", cle[2], lu)
                    raise ErreurStockage("check", "autre_installation")
                break
        self._proprietaires[cle] = ident

    def _appel(self, operation, fonction):
        from parametres.copie_reseau import ErreurCopie

        try:
            self._verifier_installation()
            return fonction()
        except ErreurCopie as e:
            if e.code == "relecture":  # objet absent (404) : comme un fichier absent du disque, pas une panne
                raise ErreurStockage(operation, e.code) from None
            journal.error("S3 file storage: %s failed in space %s (%s: %s)", operation, E.code_courant(), e.code,
                          e.resume)
            raise ErreurStockage(operation, e.code) from None

    # -------------------------------------------------- opérations de Django
    def _open(self, name, mode="rb"):
        if "w" in mode or "a" in mode or "+" in mode:
            raise ValueError("S3 file storage: files are written with save(), never opened for writing")
        rel = _cle_relative(name)
        sortie = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)

        def lire():
            with self.client() as c:
                c.lire_vers(rel, sortie, self.LECTURE_MAX)

        try:
            self._appel("read", lire)
        except ErreurStockage as e:
            sortie.close()
            if e.code == "relecture":  # 404 : comme un fichier absent du disque
                raise FileNotFoundError(errno.ENOENT, "No such file in the S3 file storage", name) from None
            raise
        sortie.seek(0)
        return File(sortie, name=name)

    def _save(self, name, content):
        rel = _cle_relative(name)
        type_contenu = getattr(content, "content_type", None) or ""  # annoncé par le navigateur : contrôlé
        if not re.fullmatch(r"[A-Za-z0-9.+-]{1,60}/[A-Za-z0-9.+-]{1,60}", type_contenu):
            type_contenu = "application/octet-stream"
        with tempfile.NamedTemporaryFile(prefix="probant-s3-") as tmp:
            h, taille = hashlib.sha256(), 0
            for morceau in content.chunks():  # depuis le début (``File.chunks``)
                morceau = morceau if isinstance(morceau, bytes) else morceau.encode("utf-8")
                tmp.write(morceau)
                h.update(morceau)
                taille += len(morceau)
            tmp.flush()
            sha = h.hexdigest()
            for _ in range(20):
                def envoyer(rel=rel):
                    with self.client() as c:
                        return c.deposer(rel, tmp.name, taille, sha, type_contenu=type_contenu, sans_ecraser=True)

                if self._appel("write", envoyer):
                    return rel
                rel = _cle_relative(self.get_available_name(rel))  # nom pris entre-temps par un autre dépôt
        raise ErreurStockage("write", "nom_pris")

    def remplacer(self, name, chemin_local):
        """Dépose le fichier local ``chemin_local`` sous ``name``, à la place de l'objet de ce nom s'il existe
        (restauration d'une archive)."""
        rel = _cle_relative(name)
        h, taille = hashlib.sha256(), 0
        with open(chemin_local, "rb") as f:
            for morceau in iter(lambda: f.read(1024 * 1024), b""):
                h.update(morceau)
                taille += len(morceau)
        type_contenu = mimetypes.guess_type(rel)[0] or "application/octet-stream"

        def envoyer():
            with self.client() as c:
                c.deposer(rel, str(chemin_local), taille, h.hexdigest(), type_contenu=type_contenu)
        self._appel("write", envoyer)

    def delete(self, name):
        if not name:
            raise ValueError("The name must be given to delete().")
        rel = _cle_relative(name)
        self._appel("delete", functools.partial(self._supprimer, self.base(), rel))

    def _supprimer(self, base, rel):
        with self.client(base) as c:
            c.supprimer(rel)

    def effaceur(self, name):
        """Fonction qui efface ``name`` de l'espace courant, même appelée plus tard dans un autre espace (après la
        validation d'une transaction) ; une panne du service est notée au journal, jamais levée."""
        rel, base = _cle_relative(name), self.base()

        def effacer():
            try:
                self._appel("delete", functools.partial(self._supprimer, base, rel))
            except ErreurStockage:
                pass  # objet resté : signalé par le contrôle de la nuit (preuve orpheline)
        return effacer

    def _infos(self, name):
        rel = _cle_relative(name)

        def lire():
            with self.client() as c:
                return c.entetes(rel)
        return self._appel("exists", lire)

    def exists(self, name):
        """Objet présent ; pour un nom sans extension (« pending-imports », « exports »), dossier non vide, comme sur
        disque (S3 n'a pas de dossiers : un dossier existe tant qu'un objet porte son préfixe)."""
        if self._infos(name) is not None:
            return True
        if "." in name.rsplit("/", 1)[-1]:
            return False
        base = self.base() + _cle_relative(name) + "/"

        def lire():
            with self.client(base) as c:
                return c.lister(pages_max=1)
        return bool(self._appel("list", lire))

    _recents = {}  # (service, seau, préfixe de l'espace, nom) : (existe, instant) ; voir ``existe_recent``

    def existe_recent(self, name, duree=60):
        """``exists`` gardé ``duree`` secondes dans cet exemplaire (logo affiché en tête de chaque page)."""
        import time

        r = self._reglage()
        cle, maintenant = (r["adresse"], r["compartiment"], self.base(), name), time.monotonic()
        vu = self._recents.get(cle)
        if vu is not None and maintenant - vu[1] < duree:
            return vu[0]
        existe = self.exists(name)
        if len(self._recents) > 1000:
            self._recents.clear()
        self._recents[cle] = (existe, maintenant)
        return existe

    def size(self, name):
        infos = self._infos(name)
        if infos is None:
            raise FileNotFoundError(errno.ENOENT, "No such file in the S3 file storage", name)
        return int(infos.get("content-length", "0") or 0)

    def get_modified_time(self, name):
        infos = self._infos(name)
        if infos is None:
            raise FileNotFoundError(errno.ENOENT, "No such file in the S3 file storage", name)
        quand = email.utils.parsedate_to_datetime(infos.get("last-modified") or "")
        if settings.USE_TZ:
            return quand
        return timezone.make_naive(quand)

    def lister(self, dossier=""):
        """[(nom relatif à l'espace, taille)] de tous les objets de l'espace sous ``dossier`` (tout l'espace si vide)."""
        base = self.base() + (_cle_relative(dossier) + "/" if dossier else "")
        avant = len(self.base())

        def lire():
            with self.client(base) as c:
                return c.lister(pages_max=10 ** 6)
        return [((base + rel)[avant:], taille) for rel, taille in self._appel("list", lire)]

    def listdir(self, path):
        path = (path or "").strip("/")
        dossiers, fichiers = set(), []
        for rel, _ in self.lister(path):
            reste = rel[len(path) + 1:] if path else rel
            if "/" in reste:
                dossiers.add(reste.split("/", 1)[0])
            else:
                fichiers.append(reste)
        return sorted(dossiers), sorted(fichiers)

    def path(self, name):
        raise NotImplementedError("S3 file storage: files have no path on the disk")

    def url(self, name):
        raise NotImplementedError("S3 file storage: files are served by the tool only, never by an address of the storage")


def effaceur(stockage, name):
    """Fonction qui efface plus tard le fichier ``name`` de l'espace courant (après la validation d'une transaction,
    quand l'espace courant peut avoir changé) : chemin figé sur disque, nom complet figé dans S3."""
    if isinstance(stockage, StockageS3Espace):
        return stockage.effaceur(name)
    from pathlib import Path

    return functools.partial(Path(stockage.path(name)).unlink, missing_ok=True)

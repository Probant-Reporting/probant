"""Plusieurs exemplaires de l'outil avec les fichiers dans un stockage S3 (``espaces/stockage.py``) : un fichier d'import
déposé par un exemplaire est lu, gardé, purgé et retiré par un autre ; un gros export fabriqué par un exemplaire est
téléchargé depuis un autre. « Autre exemplaire » simulé : stockage recréé et dossier des données local vidé."""
import shutil
import time
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.files.storage import default_storage, storages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory
from django.urls import reverse
from django.utils.functional import empty

from parametres.aides_tests.stockage_s3 import AvecS3
from parametres.rangement import IMPORTS


from . import exports_arriere_plan as EAP
from . import imports_arriere_plan as AP
from . import vues_echanges as VE
from .aides_tests.lecture_seule import Base
from .models import TacheExport
from .test_expirer_fichiers_absents import Pret


def autre_exemplaire():
    """Comme un autre processus : aucun stockage déjà construit, dossier des données local vide."""
    storages._storages = {}
    default_storage._wrapped = empty
    racine = Path(settings.MEDIA_ROOT)
    shutil.rmtree(racine, ignore_errors=True)
    racine.mkdir(parents=True, exist_ok=True)


class ImportEnAttenteS3Tests(AvecS3, Base):
    def test_depose_ici_lu_garde_purge_et_retire_ailleurs(self):
        req = RequestFactory().post("/", {"fichier": SimpleUploadedFile("valeurs.xlsx", b"PK classeur")})
        req.session = {}
        chemin, erreur = VE.deposer_fichier(req, "import")
        self.assertEqual(erreur, "")
        self.assertIn(f"probant/principal/{chemin}", self.s3.objets)
        self.assertEqual(list(Path(settings.MEDIA_ROOT).rglob("*.xlsx")), [])
        autre_exemplaire()
        with VE.ouvrir_fichier(chemin) as f:
            self.assertEqual(f.read(), b"PK classeur")
        VE.garder_lecture(chemin, {"Feuille": [["a", 1]]})
        self.assertEqual(VE.lecture_gardee(chemin), {"Feuille": [["a", 1]]})
        # dépôt abandonné depuis plus d'un jour : purgé au dépôt suivant, celui d'un import en cours gardé
        vieux = default_storage.save(f"{IMPORTS}/vieux.xlsx", SimpleUploadedFile("vieux.xlsx", b"x"))
        self.s3.objets[f"probant/principal/{vieux}"].date = time.time() - 3 * 86400
        VE._purger()
        self.assertFalse(default_storage.exists(vieux))
        self.assertTrue(default_storage.exists(chemin))
        VE.oublier_fichier(req, "import")
        self.assertEqual(self.s3.objets, {})


@mock.patch.object(EAP, "BATTEMENT", 0)
@mock.patch.object(AP, "planificateur_actif", lambda: False)
@mock.patch.object(EAP, "demarrer_fil", lambda code: None)
class ExportS3Tests(AvecS3, Pret, Base):
    def test_fabrique_ici_telecharge_ailleurs(self):
        with mock.patch.object(EAP, "BATTEMENT", 0), mock.patch.object(AP, "planificateur_actif", lambda: False), \
                mock.patch.object(EAP, "demarrer_fil", lambda code: None):
            self.preparer()
        cle = f"probant/principal/{self.t.chemin}"
        self.assertTrue(self.t.chemin.startswith("exports/"))
        contenu = self.s3.objets[cle].contenu
        autre_exemplaire()
        rep = self.client.get(reverse("collecte:echanges_export_fichier", args=[self.t.pk]))
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(b"".join(rep.streaming_content), contenu)
        self.assertEqual(EAP.expirer_fichiers_absents(), 0)
        self.t.refresh_from_db()
        self.assertEqual(self.t.statut, TacheExport.Statut.PRET)




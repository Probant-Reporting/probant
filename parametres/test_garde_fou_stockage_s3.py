"""Garde-fou du stockage S3 (``sauvegardes.fichiers_restes_sur_disque``) : stockage S3 allumé alors que le dossier des
données garde des preuves ou un logo (posés avant) : jamais introuvables en silence. Le démarrage l'écrit dans son
résumé (ligne WARNING avec le nombre et quoi faire) et la page Paramètres › Santé le montre « À regarder » ; imports en
attente et gros exports ne comptent pas ; rien n'est déplacé ni effacé ; sans S3, rien ne change."""
import shutil
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings

from espaces import contexte as ESP
from espaces.stockage import reglage_s3
from parametres import sante_installation as SI
from parametres import sauvegardes as SV
from parametres.aides_tests.stockage_s3 import demarrer_s3
from parametres.libelles import libelle
from parametres.management.commands.demarrage import Command

DISQUE = {**settings.STORAGES, "default": {"BACKEND": "espaces.stockage.StockageEspace"}}


class GardeFouTests(TestCase):
    databases = {"default", "commun"}

    def setUp(self):
        self.media = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.media, True)
        r = override_settings(MEDIA_ROOT=self.media)
        r.enable()
        self.addCleanup(r.disable)
        for rel in ("evidence/2025/E1/EFF/facture.pdf", "settings/logo/logo.png", "pending-imports/a.xlsx", "exports/b.csv"):
            (self.media / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.media / rel).write_bytes(b"x")
        self.s3 = demarrer_s3(self)

    def ligne(self):
        return next(x for x in SI.constats(True, codes=[ESP.PRINCIPAL]) if x["cle"] == "fichiers")

    def test_fichiers_restes_signales_au_demarrage_et_dans_la_sante(self):
        self.assertEqual(SV.fichiers_restes_sur_disque(ESP.PRINCIPAL), 2)  # preuve et logo ; ni import ni export
        lignes = Command._stockage_s3([ESP.PRINCIPAL])
        self.assertTrue(lignes[0].startswith("Uploaded files: S3 storage"))
        alerte = [l for l in lignes if l.startswith("WARNING")]
        self.assertEqual(len(alerte), 1)
        self.assertIn("2 uploaded file(s)", alerte[0])
        self.assertIn(str(self.media), alerte[0])
        self.assertIn('"probant/principal/"', alerte[0])  # où les copier
        ligne = self.ligne()
        self.assertEqual(ligne["etat"], SI.A_REGARDER)
        self.assertEqual(ligne["constat"], libelle("admin.sante.fichiers.restes", n=2))
        self.assertEqual(ligne["quoi"], libelle("admin.sante.fichiers.restes_quoi"))
        self.assertIn(str(self.media), ligne["detail"])
        self.assertTrue((self.media / "evidence/2025/E1/EFF/facture.pdf").is_file())  # rien n'est déplacé ni effacé

    def test_rien_sur_le_disque(self):
        shutil.rmtree(self.media / "evidence")
        shutil.rmtree(self.media / "settings")
        self.assertEqual(SV.fichiers_restes_sur_disque(ESP.PRINCIPAL), 0)
        self.assertEqual([l for l in Command._stockage_s3([ESP.PRINCIPAL]) if l.startswith("WARNING")], [])
        self.assertEqual((self.ligne()["etat"], self.ligne()["constat"]), (SI.BON, libelle("admin.sante.fichiers.s3")))

    def test_service_injoignable_au_demarrage(self):
        self.s3.pannes = 1000
        with self.assertLogs("reporting.stockage", "ERROR"):
            lignes = Command._stockage_s3([])
        self.assertTrue(any(l.startswith("WARNING: the S3 file storage does not answer") for l in lignes))

    def test_sans_s3_rien_ne_change(self):
        with override_settings(STORAGES=DISQUE):
            self.assertEqual(SV.fichiers_restes_sur_disque(ESP.PRINCIPAL), 0)
            self.assertEqual(Command._stockage_s3([ESP.PRINCIPAL]), [])
            self.assertEqual((self.ligne()["etat"], self.ligne()["constat"]), (SI.BON, libelle("admin.sante.fichiers.bon")))


class SanteS3Tests(TestCase):
    """/sante/ (supervision de l'IT) : stockage S3 allumé et injoignable : 503, sans secret ni adresse du service."""

    databases = {"default", "commun"}

    def setUp(self):
        self.media = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.media, True)
        r = override_settings(MEDIA_ROOT=self.media)
        r.enable()
        self.addCleanup(r.disable)
        self.s3 = demarrer_s3(self)

    def test_sante_503_quand_le_seau_ne_repond_pas(self):
        self.assertEqual(self.client.get("/sante/").status_code, 200)
        self.s3.pannes = 1000
        with self.assertLogs("reporting.stockage", "ERROR"):
            rep = self.client.get("/sante/")
        self.assertEqual(rep.status_code, 503)
        texte = rep.content.decode()
        self.assertIn("S3", texte)
        r = reglage_s3()
        for secret in (r["secret"], r["identifiant"], r["adresse"]):
            self.assertNotIn(secret, texte)


class LigneFichiersSanteTests(TestCase):
    """Page Santé, ligne « Fichiers » : où sont les fichiers et les sauvegardes (détail pour l'IT, jamais de secret) ; seau
    injoignable : texte du stockage S3, pas celui du disque non modifiable."""

    databases = {"default", "commun"}

    def setUp(self):
        self.media = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.media, True)
        r = override_settings(MEDIA_ROOT=self.media)
        r.enable()
        self.addCleanup(r.disable)
        self.s3 = demarrer_s3(self)

    def ligne(self, permis=True):
        return next(x for x in SI.constats(permis, codes=[ESP.PRINCIPAL]) if x["cle"] == "fichiers")

    def test_emplacements_et_panne_du_seau(self):
        r = reglage_s3()
        ligne = self.ligne()
        self.assertEqual(ligne["etat"], SI.BON)
        self.assertIn('S3 bucket "fichiers", prefix "probant/principal/"', ligne["detail"])
        self.assertIn('prefix "probant/backups/"', ligne["detail"])
        self.assertEqual(self.ligne(permis=False)["detail"], "")
        self.s3.pannes = 10000
        with self.assertLogs("reporting.stockage", "ERROR"):
            ligne = self.ligne()
        self.assertEqual((ligne["etat"], ligne["constat"], ligne["quoi"]),
                         (SI.PANNE, libelle("admin.sante.fichiers.s3_panne"), libelle("admin.sante.fichiers.s3_panne_quoi")))
        for secret in (r["secret"], r["identifiant"]):
            self.assertNotIn(secret, str(ligne))

    def test_disque(self):
        with override_settings(STORAGES=DISQUE):
            ligne = self.ligne()
        self.assertEqual((ligne["etat"], ligne["constat"]), (SI.BON, libelle("admin.sante.fichiers.bon")))
        self.assertIn(str(self.media), ligne["detail"])
        self.assertIn(str(settings.SAUVEGARDES_DIR), ligne["detail"])

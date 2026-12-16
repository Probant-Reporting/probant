"""Sauvegarde et restauration avec les fichiers déposés dans un stockage S3 (``espaces/stockage.py``) : l'archive garde
le même format (fichiers lus dans S3, sous « files/ ») ; la restauration les réécrit dans S3 et efface ceux qui n'y
sont pas, en gardant imports en attente et gros exports, comme sur disque ; une archive faite sur disque se restaure dans
S3 et l'inverse ; S3 injoignable : sauvegarde refusée sans archive gardée, restauration ramenée à l'état d'avant."""
import zipfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TransactionTestCase, override_settings

from espaces import stockage as ST
from referentiel.models import Utilisateur

from . import sauvegardes as SV
from .aides_tests.hebergement import MDP, DossiersTemporaires
from .aides_tests.stockage_s3 import demarrer_s3
from .models import Instance

DISQUE = {**settings.STORAGES, "default": {"BACKEND": "espaces.stockage.StockageEspace"}}
DEPOSES = {"evidence/2026/E1/EFF/facture.pdf": b"%PDF facture", "settings/logo/logo.png": b"PNG logo"}
JAMAIS_SAUVEGARDES = {"pending-imports/abc.xlsx": b"import", "exports/def.xlsx": b"export"}


def dans_s3(faux, code="principal"):
    debut = f"probant/{code}/"
    return {k[len(debut):]: o.contenu for k, o in faux.objets.items() if k.startswith(debut)}


def sur_disque(racine):
    return {p.relative_to(racine).as_posix(): p.read_bytes() for p in Path(racine).rglob("*") if p.is_file()}


def fichiers_archive(chemin):
    with zipfile.ZipFile(chemin) as z:
        return {n[len(SV.FICHIERS_ARCHIVE):]: z.read(n) for n in z.namelist() if n.startswith(SV.FICHIERS_ARCHIVE)}


class SauvegardeS3Tests(DossiersTemporaires, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.s3 = demarrer_s3(self)
        Instance.objects.update_or_create(pk=1, defaults={"nom": "Essai"})
        Utilisateur.objects.create_user("garde", email="garde@exemple.test", password=MDP)
        self.media = Path(settings.MEDIA_ROOT)

    def deposer(self, fichiers):
        for rel, contenu in fichiers.items():
            self.assertEqual(default_storage.save(rel, ContentFile(contenu)), rel)

    def test_sauvegarde_lit_s3_puis_restauration_y_reecrit(self):
        self.deposer({**DEPOSES, **JAMAIS_SAUVEGARDES})
        archive = SV.creer("essai")
        self.assertEqual(fichiers_archive(archive.chemin), DEPOSES)  # même format qu'une archive faite sur disque
        self.assertEqual(SV.lire_descriptif(archive.chemin)["fichiers"], 2)
        # après la sauvegarde : un compte en moins, une preuve changée, une autre ajoutée
        Utilisateur.objects.filter(username="garde").delete()
        default_storage.delete("evidence/2026/E1/EFF/facture.pdf")
        self.deposer({"evidence/2026/E1/EFF/facture.pdf": b"%PDF autre", "evidence/2026/E1/EFF/nouvelle.pdf": b"%PDF n"})
        SV.restaurer(archive.chemin, par="essai")
        self.assertTrue(Utilisateur.objects.filter(username="garde").exists())
        self.assertEqual(dans_s3(self.s3), {**DEPOSES, **JAMAIS_SAUVEGARDES})
        self.assertEqual(sur_disque(self.media), {})  # dossier local : seulement le passage, vidé ensuite

    def test_archive_faite_sur_disque_restauree_dans_s3(self):
        with override_settings(STORAGES=DISQUE):
            self.assertFalse(ST.s3_actif())
            self.deposer(DEPOSES)
            archive = SV.creer("disque")
        disque = sur_disque(self.media)
        self.deposer({"evidence/vieux.pdf": b"%PDF vieux"})
        SV.restaurer(archive.chemin, par="essai")
        self.assertEqual(dans_s3(self.s3), DEPOSES)
        self.assertEqual(sur_disque(self.media), disque)  # le disque n'est pas touché en mode S3

    def test_archive_faite_dans_s3_restauree_sur_disque(self):
        self.deposer(DEPOSES)
        archive = SV.creer("s3")
        with override_settings(STORAGES=DISQUE):
            SV.restaurer(archive.chemin, par="essai")
            self.assertEqual(sur_disque(self.media), DEPOSES)
        self.assertEqual(dans_s3(self.s3), DEPOSES)  # S3 pas touché en mode disque

    def test_s3_injoignable_pendant_la_sauvegarde_rien_de_garde(self):
        self.deposer(DEPOSES)
        avant = SV.archives()
        self.s3.pannes = 100
        with self.assertLogs("reporting.stockage", "ERROR"), self.assertRaises(SV.ErreurSauvegarde) as e:
            SV.creer("essai")
        self.assertIn("S3", str(e.exception))
        self.s3.pannes = 0  # la liste vient du seau (phase 2) : relue une fois le service revenu
        self.assertEqual(SV.archives(), avant)
        self.assertEqual([p.name for p in SV.dossier().iterdir() if p.name.endswith(".partiel")], [])

    def test_s3_injoignable_pendant_l_echange_retour_a_l_etat_d_avant(self):
        self.deposer(DEPOSES)
        archive = SV.creer("essai")
        Utilisateur.objects.filter(username="garde").delete()
        self.deposer({"evidence/2026/E1/EFF/nouvelle.pdf": b"%PDF n"})
        avant = dans_s3(self.s3)
        vrai, appels = ST.StockageS3Espace.remplacer, []

        def coupe(stockage, name, chemin):
            appels.append(name)
            if len(appels) == 2:  # un fichier déjà réécrit, puis le service ne répond plus
                raise ST.ErreurStockage("write", "injoignable")
            return vrai(stockage, name, chemin)

        with mock.patch.object(ST.StockageS3Espace, "remplacer", coupe), \
                self.assertRaises(SV.ErreurApresRemplacement) as e:
            SV.restaurer(archive.chemin, par="essai")
        self.assertIn("before-restore", str(e.exception))
        self.assertFalse(Utilisateur.objects.filter(username="garde").exists())  # base revenue à l'état d'avant
        self.assertEqual(dans_s3(self.s3), avant)  # fichiers aussi
        self.assertIsNone(SV.restauration_en_cours())

    def test_objet_disparu_entre_la_liste_et_la_lecture(self):
        self.deposer(DEPOSES)
        vrai = ST.StockageS3Espace.lister

        def liste_puis_retrait(stockage, dossier=""):
            sortie = vrai(stockage, dossier)
            default_storage.delete("evidence/2026/E1/EFF/facture.pdf")  # preuve retirée pendant la sauvegarde
            return sortie

        with mock.patch.object(ST.StockageS3Espace, "lister", liste_puis_retrait):
            archive = SV.creer("essai")
        self.assertEqual(fichiers_archive(archive.chemin), {"settings/logo/logo.png": b"PNG logo"})

    def test_nom_avec_barre_oblique_inverse_dans_une_archive_forgee(self):
        self.deposer(DEPOSES)
        archive = SV.creer("essai")
        with zipfile.ZipFile(archive.chemin, "a") as z:
            z.writestr(SV.FICHIERS_ARCHIVE + "evidence/b.pdf", b"%PDF vrai")
            z.writestr(SV.FICHIERS_ARCHIVE + "evidence\\b.pdf", b"%PDF force")  # même clé une fois « \ » changé en « / »
        SV.restaurer(archive.chemin, par="essai")  # commande sans signature exigée : le reste est restauré
        self.assertEqual(dans_s3(self.s3), {**DEPOSES, "evidence/b.pdf": b"%PDF vrai"})  # « evidence\b.pdf » ignoré


class InstallationDuPrefixeTests(DossiersTemporaires, TransactionTestCase):
    """Un préfixe S3 appartient à une installation (repère « .probant-installation ») : une autre installation avec les
    mêmes variables (recette clonée) ne lit, n'écrit, n'efface ni ne restaure rien dans ce préfixe."""

    def setUp(self):
        super().setUp()
        from espaces.models import Installation

        Installation.objects.using("commun").all().delete()
        Installation.objects.using("commun").create(identifiant="installation-recette")
        ST.StockageS3Espace._proprietaires.clear()
        self.s3 = demarrer_s3(self)
        Instance.objects.update_or_create(pk=1, defaults={"nom": "Essai"})

    def test_premier_usage_pose_le_repere(self):
        default_storage.save("evidence/f.pdf", ContentFile(b"%PDF"))
        self.assertIn("installation-recette", self.s3.objets["probant/.probant-installation"].contenu.decode())

    def test_prefixe_d_une_autre_installation_refuse_sans_rien_effacer(self):
        from parametres.aides_tests.faux_s3 import Objet

        self.s3.objets["probant/.probant-installation"] = Objet(b'{"installation": "installation-production"}', "", 44, None)
        self.s3.objets["probant/principal/evidence/prod.pdf"] = Objet(b"%PDF production", "", 15, None)
        with self.assertLogs("reporting.stockage", "ERROR") as journal:
            with self.assertRaises(ST.ErreurStockage) as e:
                default_storage.save("evidence/f.pdf", ContentFile(b"%PDF"))
            self.assertEqual(e.exception.code, "autre_installation")
            with self.assertRaises(ST.ErreurStockage):
                default_storage.delete("evidence/prod.pdf")
            with self.assertRaises(ST.ErreurStockage):
                default_storage.open("evidence/prod.pdf")
        self.assertIn("another installation", "\n".join(journal.output))
        with override_settings(STORAGES=DISQUE):
            archive = SV.creer("disque")
        Utilisateur.objects.create_user("apres", email="apres@exemple.test", password=MDP)
        with self.assertLogs("reporting.stockage", "ERROR"), self.assertRaises(SV.ErreurSauvegarde):
            SV.restaurer(archive.chemin, par="essai")
        self.assertTrue(Utilisateur.objects.filter(username="apres").exists())  # rien de changé dans la base
        self.assertEqual(self.s3.objets["probant/principal/evidence/prod.pdf"].contenu, b"%PDF production")
        from parametres.management.commands.demarrage import Command
        from django.core.management.base import CommandError

        with self.assertLogs("reporting.stockage", "ERROR"), self.assertRaises(CommandError):
            Command._stockage_s3([])  # le démarrage s'arrête avec un message clair

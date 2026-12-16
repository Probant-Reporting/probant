"""Phase 2 du stockage S3 : les sauvegardes et les petits états du dossier des sauvegardes vont dans le seau
(``sauvegardes_s3``), sous « <préfixe>/backups/ ». Le dossier des données peut être vidé (redéploiement) à tout moment :
la liste, la rotation, le téléchargement, la restauration (contrôles de la 1.1.1 compris), la reprise d'une restauration
interrompue, l'historique, les résultats du contrôle de la nuit et l'échec de la sauvegarde automatique tiennent.
Les tests de la page Hébergement (droits par rôle compris) sont rejoués avec le stockage S3 (``PageHebergementS3``).
Mode disque : strictement inchangé, aucune requête au seau."""
import io
import shutil
import zipfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from referentiel.models import Utilisateur

from . import copie_externe as CE
from . import sauvegardes as SV
from .aides_tests.hebergement import MDP, DossiersTemporaires
from .aides_tests.stockage_s3 import demarrer_s3
from .models import Instance
from .test_hebergement import PageHebergement

DISQUE = {**settings.STORAGES, "default": {"BACKEND": "espaces.stockage.StockageEspace"}}


class Panne(BaseException):
    """Arrêt brutal simulé (redéploiement en pleine restauration)."""


def vider_le_dossier_des_sauvegardes():
    """Redéploiement : le dossier des sauvegardes local repart vide."""
    shutil.rmtree(settings.SAUVEGARDES_DIR, ignore_errors=True)


class AvecSeau:
    def setUp(self):
        self.s3 = demarrer_s3(self)
        super().setUp()

    def dans_le_seau(self, sous=""):
        debut = f"probant/backups/{sous}"
        return sorted(k[len(debut):] for k in self.s3.objets if k.startswith(debut) and "/" not in k[len(debut):])


class SauvegardesDansLeSeauTests(AvecSeau, DossiersTemporaires, TransactionTestCase):
    def setUp(self):
        super().setUp()
        Instance.objects.update_or_create(pk=1, defaults={"nom": "Essai"})
        Utilisateur.objects.create_user("garde", email="garde@exemple.test", password=MDP)
        default_storage.save("evidence/2026/E1/EFF/facture.pdf", ContentFile(b"%PDF facture"))

    def test_sauvegarde_dans_le_seau_liste_apres_un_redeploiement(self):
        a = SV.creer("manuelle")
        self.assertIn(a.nom, self.dans_le_seau())
        taille = a.taille
        vider_le_dossier_des_sauvegardes()
        liste = SV.archives()
        self.assertEqual([(x.nom, x.taille) for x in liste], [(a.nom, taille)])  # sans le disque
        b = SV.archive(a.nom)  # recopiée du seau
        self.assertTrue(b.chemin.is_file())
        self.assertTrue(SV.signature_valide(b.chemin))
        self.assertEqual(SV.lire_descriptif(b.chemin)["fichiers"], 1)

    def test_automatique_rotation_et_derniere(self):
        noms = [SV.creer("auto").nom for _ in range(3)]
        vider_le_dossier_des_sauvegardes()
        self.assertEqual(SV.derniere_auto(), SV.Archive(Path(noms[-1])).date)
        self.assertEqual(sorted(SV.tourner(1)), sorted(noms[:2]))
        self.assertEqual(self.dans_le_seau(), [noms[-1]])

    def test_restauration_depuis_le_seau_et_historique(self):
        a = SV.creer("manuelle")
        Utilisateur.objects.filter(username="garde").delete()
        vider_le_dossier_des_sauvegardes()
        SV.restaurer(SV.archive(a.nom).chemin, par="essai", exiger_signature=True)
        self.assertTrue(Utilisateur.objects.filter(username="garde").exists())
        self.assertTrue(any(n.endswith("-before-restore.zip") for n in self.dans_le_seau()))  # « before-restore » aussi
        vider_le_dossier_des_sauvegardes()
        self.assertEqual([h["archive"] for h in SV.historique_restaurations()], [a.nom])  # historique dans le seau
        self.assertIn("restores.jsonl", self.dans_le_seau())

    def test_archive_modifiee_dans_le_seau_refusee(self):
        a = SV.creer("manuelle")
        vider_le_dossier_des_sauvegardes()
        cle = f"probant/backups/{a.nom}"
        source, sortie = zipfile.ZipFile(io.BytesIO(self.s3.objets[cle].contenu)), io.BytesIO()
        with zipfile.ZipFile(sortie, "w") as z:
            for n in source.namelist():
                z.writestr(n, b"%PDF falsifie" if n.endswith("facture.pdf") else source.read(n))
        self.s3.objets[cle].contenu, self.s3.objets[cle].taille = sortie.getvalue(), len(sortie.getvalue())
        Utilisateur.objects.create_user("apres", email="apres@exemple.test", password=MDP)
        with self.assertRaises(SV.ErreurSauvegarde):
            SV.restaurer(SV.archive(a.nom).chemin, par="essai", exiger_signature=True)
        self.assertTrue(Utilisateur.objects.filter(username="apres").exists())  # rien de changé

    def test_restauration_interrompue_reprise_apres_un_redeploiement(self):
        a = SV.creer("manuelle")
        Utilisateur.objects.filter(username="garde").delete()
        with mock.patch.object(SV, "_echanger_fichiers", side_effect=Panne()), self.assertRaises(Panne):
            SV.restaurer(a.chemin, par="essai")
        self.assertIn(SV.EN_COURS, self.dans_le_seau())  # repère dans le seau
        vider_le_dossier_des_sauvegardes()
        shutil.rmtree(settings.MEDIA_ROOT, ignore_errors=True)
        self.assertEqual(SV.restauration_en_cours()["archive"].rsplit("/", 1)[-1], a.nom)  # vu après le redéploiement
        self.assertEqual(SV.reprendre_restauration(), (a.nom, ""))  # ce que fait le démarrage suivant
        self.assertIsNone(SV.restauration_en_cours())
        self.assertNotIn(SV.EN_COURS, self.dans_le_seau())
        self.assertTrue(Utilisateur.objects.filter(username="garde").exists())
        self.assertEqual(self.s3.objets["probant/principal/evidence/2026/E1/EFF/facture.pdf"].contenu, b"%PDF facture")

    def test_repere_d_un_autre_exemplaire_jamais_repris_par_le_planificateur(self):
        a = SV.creer("manuelle")
        with mock.patch.object(SV, "_echanger_fichiers", side_effect=Panne()), self.assertRaises(Panne):
            SV.restaurer(a.chemin, par="essai")
        with mock.patch.object(SV.socket, "gethostname", return_value="autre-exemplaire"), \
                mock.patch.object(SV.os, "kill", side_effect=ProcessLookupError):
            self.assertFalse(SV.restauration_abandonnee())  # son processus vit peut-être sur l'autre exemplaire
            self.assertIn("another copy", SV.reprendre_restauration()[1])  # ni le démarrage de l'autre exemplaire
        self.assertEqual(SV.reprendre_restauration(), (a.nom, ""))  # la machine qui restaurait la reprend

    def test_registre_dans_le_seau_jamais_liste(self):
        a = SV.creer("manuelle")
        chemin = SV.creer_registre("manuel")
        self.assertIn(chemin.name, self.dans_le_seau("shared/"))
        self.assertEqual([x.nom for x in SV.archives()], [a.nom])
        vider_le_dossier_des_sauvegardes()
        self.assertEqual([p.name for p in SV.archives_registre()], [chemin.name])
        self.assertTrue(SV.rapatrier(SV.archives_registre()[0]))  # « restore --shared » : recopiée avant usage
        admin = Utilisateur.objects.create_user("admin", email="admin@exemple.test", password=MDP, role=Utilisateur.Role.ADMIN)
        self.client.force_login(admin)
        self.assertNotContains(self.client.get(reverse("parametres:hebergement")), "registry-")
        self.assertEqual(self.client.get(reverse("parametres:sauvegarde_telecharger", args=[chemin.name])).status_code, 404)

    def test_etats_qui_survivent(self):
        from collecte import controle_donnees as CD

        SV.noter_echec_auto(RuntimeError("panne"))
        CD.enregistrer({"date": timezone.localtime().isoformat(), "errors": 0, "problems": []})
        vider_le_dossier_des_sauvegardes()
        self.assertIsNotNone(SV.echec_auto())
        self.assertEqual(len(CD.resultats()), 1)
        SV.effacer_echec_auto()
        self.assertIsNone(SV.echec_auto())

    def test_seau_en_panne_pendant_sauvegarde_et_restauration(self):
        a = SV.creer("manuelle")
        vider_le_dossier_des_sauvegardes()
        self.s3.pannes = 1000
        with self.assertLogs("reporting.stockage", "ERROR"):
            with self.assertRaises(SV.ErreurSauvegarde):
                SV.creer("manuelle")
            with self.assertRaises(SV.ErreurSauvegarde):
                SV.archive(a.nom)  # ni recopiée ni restaurée
        self.s3.pannes = 0
        self.assertEqual(self.dans_le_seau(), [a.nom])
        self.assertEqual([p.name for p in Path(settings.SAUVEGARDES_DIR).glob("*.zip")], [])
        # restauration : seau en panne au moment de la sauvegarde « before-restore » : refusée avant tout changement
        b = SV.archive(a.nom)
        Utilisateur.objects.create_user("apres", email="apres@exemple.test", password=MDP)
        self.s3.pannes = 1000
        with self.assertLogs("reporting.stockage", "ERROR"), self.assertRaises(SV.ErreurSauvegarde):
            SV.restaurer(b.chemin, par="essai")
        self.s3.pannes = 0
        self.assertTrue(Utilisateur.objects.filter(username="apres").exists())
        self.assertIsNone(SV.restauration_en_cours())

    def test_commande_backup_et_restore_par_le_nom(self):
        from django.core.management import call_command

        sortie = io.StringIO()
        call_command("backup", "--reason", "before-update", stdout=sortie)  # le chemin d'update.sh
        nom = next(n for n in self.dans_le_seau() if n.endswith("-before-update.zip"))
        self.assertIn("S3 bucket", sortie.getvalue())
        vider_le_dossier_des_sauvegardes()
        sortie = io.StringIO()
        call_command("backup", "--list", stdout=sortie)
        self.assertIn(nom, sortie.getvalue())
        Utilisateur.objects.filter(username="garde").delete()
        call_command("restore", nom, "--yes", stdout=io.StringIO())
        self.assertTrue(Utilisateur.objects.filter(username="garde").exists())

    def test_copie_externe_depuis_le_seau(self):
        a = SV.creer("manuelle")
        vider_le_dossier_des_sauvegardes()
        self.assertEqual(CE.archives_locales(), [(a.nom, Path(settings.SAUVEGARDES_DIR) / a.nom)])
        self.assertEqual(CE.en_attente(d=None), [(a.nom, Path(settings.SAUVEGARDES_DIR) / a.nom)])
        self.assertEqual(CE.dernieres_locales(), {a.nom})


class ModeDisqueInchangeTests(AvecSeau, DossiersTemporaires, TransactionTestCase):
    def test_aucune_requete_au_seau(self):
        with override_settings(STORAGES=DISQUE):
            Instance.objects.update_or_create(pk=1, defaults={"nom": "Essai"})
            a = SV.creer("manuelle")
            SV.creer_registre("manuel")
            SV.noter_echec_auto(RuntimeError("x"))
            self.assertTrue(a.chemin.is_file())
            self.assertEqual([x.nom for x in SV.archives()], [a.nom])
            self.assertTrue((Path(settings.SAUVEGARDES_DIR) / SV.ECHEC_AUTO).is_file())
        self.assertEqual(self.s3.requetes, [])


class PageHebergementS3(AvecSeau, PageHebergement):
    """Les tests de la page Hébergement (sauvegarder, télécharger, restaurer, droits par rôle) avec le stockage S3."""

    def test_telechargement_depuis_le_seau_apres_redeploiement(self):
        Instance.objects.update_or_create(pk=1, defaults={"nom": "Essai"})
        a = SV.creer("manuelle")
        vider_le_dossier_des_sauvegardes()
        rep = self.client.get(reverse("parametres:sauvegarde_telecharger", args=[a.nom]))
        self.assertEqual(b"".join(rep.streaming_content), self.s3.objets[f"probant/backups/{a.nom}"].contenu)


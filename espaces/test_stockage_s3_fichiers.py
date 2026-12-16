"""Fichiers déposés dans un stockage S3 (``espaces.stockage.StockageS3Espace``), contre un faux service local qui vérifie
la signature et l'empreinte de chaque requête : dépôt, lecture, suppression, nom en double (jamais d'écrasement, même
quand un autre exemplaire de l'outil prend le nom entre-temps), service indisponible au dépôt et à la lecture, deux
espaces séparés, fichier déposé par un exemplaire et lu par un autre (rien sur le disque local), liste et date, aucune
adresse du stockage ni chemin sur le disque."""
import shutil
import tempfile
from pathlib import Path

from django.core.exceptions import SuspiciousFileOperation
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage, storages
from django.test import SimpleTestCase, override_settings

from espaces import contexte as E
from espaces import stockage as ST
from parametres.aides_tests.stockage_s3 import demarrer_s3


class StockageS3Tests(SimpleTestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        r = override_settings(MEDIA_ROOT=self.media)
        r.enable()
        self.addCleanup(r.disable)
        self.s3 = demarrer_s3(self)

    def test_choisi_au_demarrage(self):
        self.assertIsInstance(storages["default"], ST.StockageS3Espace)
        self.assertTrue(ST.s3_actif())

    def test_deposer_lire_supprimer_sans_rien_sur_le_disque(self):
        nom = default_storage.save("evidence/2026/E1/EFF/facture.pdf", ContentFile(b"%PDF-1.4 un", name="facture.pdf"))
        self.assertEqual(nom, "evidence/2026/E1/EFF/facture.pdf")  # même nom relatif que sur disque
        self.assertIn("probant/principal/evidence/2026/E1/EFF/facture.pdf", self.s3.objets)
        self.assertTrue(default_storage.exists(nom))
        self.assertEqual(default_storage.size(nom), 11)
        with default_storage.open(nom, "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 un")
        self.assertEqual(list(Path(self.media).rglob("*")), [])  # rien d'écrit dans le dossier des données
        default_storage.delete(nom)
        self.assertFalse(default_storage.exists(nom))
        self.assertEqual(self.s3.objets, {})

    def test_nom_en_double_jamais_ecrase(self):
        a = default_storage.save("evidence/x/f.pdf", ContentFile(b"premier"))
        b = default_storage.save("evidence/x/f.pdf", ContentFile(b"second"))
        self.assertNotEqual(a, b)
        with default_storage.open(a) as f:
            self.assertEqual(f.read(), b"premier")
        with default_storage.open(b) as f:
            self.assertEqual(f.read(), b"second")

    def test_nom_pris_entre_temps_par_un_autre_exemplaire(self):
        # le nom était libre au contrôle, puis un autre exemplaire l'a pris : l'envoi conditionnel est refusé (412)
        default_storage.save("evidence/x/f.pdf", ContentFile(b"autre exemplaire"))
        nom = default_storage._save("evidence/x/f.pdf", ContentFile(b"le mien"))
        self.assertNotEqual(nom, "evidence/x/f.pdf")
        self.assertEqual(self.s3.objets["probant/principal/evidence/x/f.pdf"].contenu, b"autre exemplaire")
        self.assertEqual(self.s3.objets[f"probant/principal/{nom}"].contenu, b"le mien")

    def test_service_indisponible_au_depot_et_a_la_lecture(self):
        nom = default_storage.save("evidence/x/f.pdf", ContentFile(b"contenu"))
        self.s3.pannes = 100
        with self.assertLogs("reporting.stockage", "ERROR") as journal, self.assertRaises(ST.ErreurStockage) as e:
            default_storage.save("evidence/x/g.pdf", ContentFile(b"autre"))
        self.assertEqual(e.exception.code, "service")
        self.assertNotIn(ST.reglage_s3()["secret"], "\n".join(journal.output))  # journal sans secret
        with self.assertRaises(ST.ErreurStockage):
            default_storage.open(nom)
        self.s3.pannes = 0
        self.assertEqual(sorted(self.s3.objets), ["probant/principal/evidence/x/f.pdf"])  # rien d'écrit à moitié

    def test_refus_du_service(self):
        self.s3.refus = {"PUT"}
        with self.assertRaises(ST.ErreurStockage) as e:
            default_storage.save("evidence/x/f.pdf", ContentFile(b"contenu"))
        self.assertEqual(e.exception.code, "droits_ecrire")
        self.assertEqual(self.s3.objets, {})

    def test_fichier_absent(self):
        with self.assertRaises(FileNotFoundError):
            default_storage.open("evidence/absent.pdf")

    def test_deux_espaces_separes(self):
        default_storage.save("settings/logo/logo.png", ContentFile(b"principal"))
        with E.activer("essai"):
            self.assertFalse(default_storage.exists("settings/logo/logo.png"))
            default_storage.save("settings/logo/logo.png", ContentFile(b"essai"))
            with default_storage.open("settings/logo/logo.png") as f:
                self.assertEqual(f.read(), b"essai")
        self.assertEqual(sorted(self.s3.objets), ["probant/essai/settings/logo/logo.png",
                                                  "probant/principal/settings/logo/logo.png"])
        with default_storage.open("settings/logo/logo.png") as f:
            self.assertEqual(f.read(), b"principal")

    def test_depose_par_un_exemplaire_lu_par_un_autre(self):
        nom = default_storage.save("pending-imports/abc.xlsx", ContentFile(b"classeur"))
        shutil.rmtree(self.media, ignore_errors=True)  # dossier des données d'un autre exemplaire : vide
        autre = ST.StockageS3Espace()
        self.assertTrue(autre.exists(nom))
        with autre.open(nom) as f:
            self.assertEqual(f.read(), b"classeur")
        self.assertEqual(autre.listdir("pending-imports"), ([], ["abc.xlsx"]))
        self.assertIsNotNone(autre.get_modified_time(nom).tzinfo)
        autre.delete(nom)
        self.assertFalse(default_storage.exists(nom))

    def test_liste_par_dossier(self):
        for n in ("exports/a.xlsx", "exports/b.csv", "exports/sous/c.csv", "evidence/x/f.pdf"):
            default_storage.save(n, ContentFile(b"x"))
        self.assertEqual(default_storage.listdir("exports"), (["sous"], ["a.xlsx", "b.csv"]))
        self.assertEqual(default_storage.listdir(""), (["evidence", "exports"], []))
        self.assertTrue(default_storage.exists("exports"))  # dossier non vide, comme sur disque
        self.assertFalse(default_storage.exists("pending-imports"))

    def test_effaceur_garde_l_espace_du_moment(self):
        with E.activer("essai"):
            nom = default_storage.save("evidence/x/f.pdf", ContentFile(b"x"))
            effacer = ST.effaceur(default_storage, nom)
        effacer()  # appelé plus tard, dans un autre espace : efface bien l'objet de l'espace « essai »
        self.assertEqual(self.s3.objets, {})
        self.s3.pannes = 100
        with self.assertLogs("reporting.stockage", "ERROR"):
            ST.effaceur(default_storage, "evidence/y.pdf")()  # panne : notée, jamais levée

    def test_ni_adresse_ni_chemin_ni_sortie_du_prefixe(self):
        with self.assertRaises(NotImplementedError):
            default_storage.url("evidence/x/f.pdf")
        with self.assertRaises(NotImplementedError):
            default_storage.path("evidence/x/f.pdf")
        for nom in ("../principal/evidence/f.pdf", "/etc/passwd", "evidence/../../essai/f.pdf"):
            with self.assertRaises(SuspiciousFileOperation):
                default_storage.open(nom)


class EnvoiEnMorceauxEtServicesTests(SimpleTestCase):
    """Au-delà de ``MORCEAU`` (16 Mo, ramené ici à 1 Ko) : envoi en morceaux, conditionnel lui aussi ; service qui ne
    connaît pas « If-None-Match » (501) : le nom est contrôlé juste avant, puis envoi simple, avec un avertissement."""

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        r = override_settings(MEDIA_ROOT=self.media)
        r.enable()
        self.addCleanup(r.disable)
        self.s3 = demarrer_s3(self)
        from unittest import mock

        from parametres import copie_s3

        p = mock.patch.object(copie_s3, "MORCEAU", 1024)
        p.start()
        self.addCleanup(p.stop)

    def test_gros_fichier_jamais_ecrase(self):
        default_storage.save("evidence/x/f.pdf", ContentFile(b"petit original"))
        nom = default_storage._save("evidence/x/f.pdf", ContentFile(b"g" * 3000))  # nom pris entre le contrôle et l'envoi
        self.assertNotEqual(nom, "evidence/x/f.pdf")
        self.assertEqual(self.s3.objets["probant/principal/evidence/x/f.pdf"].contenu, b"petit original")
        self.assertEqual(self.s3.objets[f"probant/principal/{nom}"].contenu, b"g" * 3000)
        self.assertEqual(self.s3.envois, {})  # envoi refusé annulé : rien ne reste chez le service

    def test_service_sans_ecriture_conditionnelle(self):
        self.s3.sans_condition = True
        default_storage.save("evidence/x/f.pdf", ContentFile(b"original"))
        with self.assertLogs("reporting.stockage", "WARNING"):
            for contenu in (b"second", b"g" * 3000):  # en un envoi, puis en morceaux
                nom = default_storage._save("evidence/x/f.pdf", ContentFile(contenu))
                self.assertNotEqual(nom, "evidence/x/f.pdf")  # nom contrôlé juste avant : jamais écrasé
                self.assertEqual(self.s3.objets[f"probant/principal/{nom}"].contenu, contenu)
        self.assertEqual(self.s3.objets["probant/principal/evidence/x/f.pdf"].contenu, b"original")
        self.assertEqual(self.s3.envois, {})

"""Repère « restauration en cours » dans le seau S3 (relecture de la phase 2) : il est signé avec le secret de
l'installation (un repère forgé par quiconque écrit dans le seau n'est jamais repris, il est signalé) ; une reprise
passe au moins les contrôles de la restauration qu'elle reprend (avec S3 : signature de l'archive exigée) ; une
restauration terminée n'est jamais refaite, même si le seau tombe en panne juste après (marque « terminée » dans le
registre commun) ; un repère illisible n'est jamais lu comme « rien à reprendre » (démarrage : WARNING, /sante/ : 503) ;
un repère d'un autre exemplaire encore vivant n'est pas repris, seulement signalé ; une copie locale périmée d'une
archive est recopiée du seau ; /sante/ ne relit pas le repère à chaque appel."""
import io
import json
import zipfile
from unittest import mock

from django.core.cache import caches
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import TransactionTestCase
from django.utils import timezone

from referentiel.models import Utilisateur

from . import sante_installation as SI
from . import sauvegardes as SV
from . import sauvegardes_s3 as S3
from .aides_tests.hebergement import MDP, DossiersTemporaires
from .models import Instance
from .test_sauvegardes_dans_le_seau import AvecSeau, Panne, vider_le_dossier_des_sauvegardes

PREUVE = "probant/principal/evidence/2026/E1/EFF/facture.pdf"


class RepereDansLeSeauTests(AvecSeau, DossiersTemporaires, TransactionTestCase):
    def setUp(self):
        super().setUp()
        caches["connexion"].clear()
        Instance.objects.update_or_create(pk=1, defaults={"nom": "Essai"})
        Utilisateur.objects.create_user("garde", email="garde@exemple.test", password=MDP)
        default_storage.save("evidence/2026/E1/EFF/facture.pdf", ContentFile(b"%PDF facture"))

    def falsifier(self, nom):
        cle = f"probant/backups/{nom}"
        source, sortie = zipfile.ZipFile(io.BytesIO(self.s3.objets[cle].contenu)), io.BytesIO()
        with zipfile.ZipFile(sortie, "w") as z:
            for n in source.namelist():
                z.writestr(n, b"%PDF falsifie" if n.endswith("facture.pdf") else source.read(n))
        self.s3.objets[cle].contenu, self.s3.objets[cle].taille = sortie.getvalue(), len(sortie.getvalue())

    def interrompre(self, a):
        with mock.patch.object(SV, "_echanger_fichiers", side_effect=Panne()), self.assertRaises(Panne):
            SV.restaurer(a.chemin, par="essai")

    # 1. sécurité
    def test_repere_forge_jamais_repris(self):
        a = SV.creer("manuelle")
        vider_le_dossier_des_sauvegardes()
        self.falsifier(a.nom)
        S3.ecrire_etat(SV.dossier() / SV.EN_COURS, json.dumps({"archive": a.nom, "avant": "", "par": "x", "origine": "outil"}))
        self.assertTrue(SV.restauration_en_cours().get("invalide"))  # signalé (et bloque une autre restauration)
        nom, erreur = SV.reprendre_restauration()
        self.assertIn("signature", erreur)
        self.assertEqual(self.s3.objets[PREUVE].contenu, b"%PDF facture")

    def test_reprise_exige_la_signature_de_l_archive(self):
        a = SV.creer("manuelle")
        self.interrompre(a)  # repère signé, archive signée
        vider_le_dossier_des_sauvegardes()
        self.falsifier(a.nom)  # puis l'archive est changée dans le seau
        nom, erreur = SV.reprendre_restauration()
        self.assertTrue(erreur)
        self.assertEqual(self.s3.objets[PREUVE].contenu, b"%PDF facture")

    # 2. restauration terminée, seau en panne juste après
    def test_terminee_jamais_refaite(self):
        a = SV.creer("manuelle")
        Utilisateur.objects.filter(username="garde").delete()
        vrai = SV._expirer_exports_absents

        def puis_panne():
            vrai()
            self.s3.pannes = 100000

        with mock.patch.object(SV, "_expirer_exports_absents", side_effect=puis_panne), \
                mock.patch.object(SV.time, "sleep"), self.assertLogs("reporting.stockage", "ERROR"):
            SV.restaurer(a.chemin, par="essai")  # faite : pas d'erreur 503 pour une restauration réussie
        self.s3.pannes = 0
        self.assertTrue(Utilisateur.objects.filter(username="garde").exists())
        self.assertIsNone(SV.restauration_en_cours())  # repère resté dans le seau, mais marqué terminé
        Utilisateur.objects.create_user("saisie_du_lendemain", email="l@exemple.test", password=MDP)
        self.assertIsNone(SV.reprendre_restauration())  # jamais refaite
        self.assertTrue(Utilisateur.objects.filter(username="saisie_du_lendemain").exists())
        self.assertNotIn(SV.EN_COURS, self.dans_le_seau())  # effacé au passage suivant

    # 3. repère illisible
    def test_repere_illisible_jamais_lu_comme_rien(self):
        a = SV.creer("manuelle")
        self.interrompre(a)
        self.s3.pannes = 100000
        with self.assertLogs("reporting.stockage", "ERROR"):
            e = SV.restauration_en_cours()
            self.assertTrue(e and e.get("illisible"))
            nom, erreur = SV.reprendre_restauration()
            self.assertIn("unreadable", erreur)
            self.assertEqual(self.client.get("/sante/").status_code, 503)
            from parametres.management.commands.demarrage import Command

            c = Command(stdout=io.StringIO(), stderr=io.StringIO())
            c._reprendre("principal")
            self.assertIn("WARNING", c.stderr.getvalue())
        self.s3.pannes = 0
        self.assertEqual(SV.reprendre_restauration(), (a.nom, ""))

    # 4. plusieurs exemplaires
    def test_autre_exemplaire_vivant_pas_repris(self):
        a = SV.creer("manuelle")
        self.interrompre(a)
        with mock.patch.object(SV.socket, "gethostname", return_value="exemplaire-B"):
            self.assertFalse(SV.restauration_abandonnee())
            nom, erreur = SV.reprendre_restauration()  # démarrage de B pendant que A restaure
            self.assertIn("another copy", erreur)
            self.assertIsNotNone(SV.restauration_en_cours())
            # A s'est arrêté : plus de signe de vie depuis plus que le seuil : B la reprend
            plus_tard = timezone.now() + SV.datetime.timedelta(seconds=SV.VIE_MAX + 1)
            with mock.patch.object(SV.timezone, "now", return_value=plus_tard):
                self.assertTrue(SV.restauration_abandonnee())
                self.assertEqual(SV.reprendre_restauration(), (a.nom, ""))

    # 5. copie locale périmée
    def test_copie_locale_perimee_recopiee(self):
        a, b = SV.creer("manuelle"), SV.creer("manuelle")
        ka, kb = f"probant/backups/{a.nom}", f"probant/backups/{b.nom}"
        self.s3.objets[ka] = self.s3.objets[kb]
        self.assertEqual(SV.archive(a.nom).chemin.read_bytes(), self.s3.objets[kb].contenu)

    # 6. /sante/ : lecture du repère limitée
    def test_sante_ne_relit_pas_le_repere_a_chaque_appel(self):
        self.client.get("/sante/")
        avant = len([r for r in self.s3.requetes if r[1].endswith(SV.EN_COURS)])
        self.client.get("/sante/")
        self.assertEqual(len([r for r in self.s3.requetes if r[1].endswith(SV.EN_COURS)]), avant)

    # 7. seau en panne : l'état de la sauvegarde n'est pas « bon »
    def test_sauvegarde_inconnue_seau_en_panne(self):
        SV.creer("manuelle")
        self.s3.pannes = 100000
        with self.assertLogs("reporting.stockage", "ERROR"):
            ligne = next(x for x in SI.constats(True, codes=["principal"]) if x["cle"] == "sauvegarde")
        self.assertEqual(ligne["etat"], SI.PANNE)

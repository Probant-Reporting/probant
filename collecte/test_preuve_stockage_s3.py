"""Preuves et logo dans un stockage S3 (``espaces/stockage.py``) : servis par l'outil seulement, avec les mêmes droits
par rôle et les mêmes en-têtes que sur disque (refus compris) ; S3 injoignable au dépôt : page 503 claire et aucune
ligne de preuve sans fichier ; à la lecture : 503 ; retrait d'une preuve et conservation des preuves sensibles :
l'objet est effacé du seau après l'enregistrement seulement."""
from django.conf import settings
from django.core.files.storage import default_storage
from django.utils.html import escape
from django.core.files.base import ContentFile
from django.test import override_settings
from django.urls import reverse

from collecte import conservation as CV
from collecte import saisie as S
from collecte.aides_tests.lecture_seule import Base
from collecte.aides_tests.saisie import fichier
from collecte.models import Preuve, Reponse
from parametres.aides_tests.stockage_s3 import AvecS3
from parametres.libelles import libelle
from parametres.models import Instance
from referentiel.models import KPI, Attribution, Utilisateur

DISQUE = {**settings.STORAGES, "default": {"BACKEND": "espaces.stockage.StockageEspace"}}
ENTETES = ("Content-Type", "Content-Disposition", "Cache-Control", "X-Content-Type-Options", "Content-Length")
FETCH = {"HTTP_X_REQUESTED_WITH": "fetch"}


class PreuvesS3Tests(AvecS3, Base):
    def setUp(self):
        super().setUp()
        self.valid = Utilisateur.objects.create(username="valid", email="valid@exemple.test",
                                                role=Utilisateur.Role.VALIDATEUR)
        Attribution.objects.create(kpi=self.eff, organisation=self.p, utilisateur=self.valid,
                                   role=Attribution.Role.VALIDATEUR)
    def deposer(self, nom="preuve.pdf", contenu=b"%PDF-1.4 essai", type_="application/pdf"):
        self.client.force_login(self.contrib)
        rep = self.client.post(self.cellule(), {"action": "preuve", "fichier": fichier(nom, contenu, type_)}, **FETCH)
        self.client.logout()
        return rep

    def lectures(self, p):
        """{compte: (statut, en-têtes, contenu si 200)} pour chaque rôle."""
        sortie = {}
        for u in (self.contrib, self.autre, self.valid, self.admin, self.lecteur, self.auditeur, None):
            if u is not None:
                self.client.force_login(u)
            rep = self.client.get(reverse("collecte:preuve", args=[p.pk]))
            sortie[u.username if u else "anonyme"] = (
                rep.status_code, {h: rep.get(h) for h in ENTETES} if rep.status_code == 200 else None,
                b"".join(rep.streaming_content) if rep.status_code == 200 else None)
            self.client.logout()
        return sortie

    def test_droits_et_entetes_identiques_au_disque(self):
        for nom, contenu, type_ in (("preuve.pdf", b"%PDF-1.4 essai", "application/pdf"),
                                    ("photo.png", b"\x89PNG\r\n\x1a\n" + b"\0" * 32, "image/png")):
            self.assertEqual(self.deposer(nom, contenu, type_).status_code, 200)
            p = Preuve.objects.latest("pk")
            self.assertIn(f"probant/principal/{p.fichier.name}", self.s3.objets)
            s3 = self.lectures(p)
            with override_settings(STORAGES=DISQUE):
                self.deposer(nom, contenu, type_)
                disque = self.lectures(Preuve.objects.latest("pk"))
            self.assertEqual(s3, disque)
            self.assertEqual(s3["contrib"][0], 200)
            self.assertEqual(s3["contrib"][2], contenu)
            self.assertEqual(s3["autre"][0], 403)  # hors de son périmètre : refusé, comme sur disque
            self.assertEqual(s3["anonyme"][0], 302)

    def test_depot_s3_injoignable_rien_d_enregistre(self):
        self.s3.pannes = 100
        with self.assertLogs("reporting.stockage", "ERROR"):
            rep = self.deposer()
        self.assertFalse(rep.json()["ok"])
        self.assertIn(escape(libelle("saisie.erreur.preuve_s3")), rep.json()["html"])  # message clair, pas « disque plein »
        self.assertFalse(Preuve.objects.exists())
        self.s3.pannes = 0
        self.assertEqual(self.s3.objets, {})

    def test_depot_refuse_par_le_service_message_distinct(self):
        self.s3.refus = {"PUT"}
        with self.assertLogs("reporting.stockage", "ERROR"):
            rep = self.deposer()
        self.assertIn(escape(libelle("saisie.erreur.preuve_s3_refus")), rep.json()["html"])  # pas « réessayez »
        self.assertFalse(Preuve.objects.exists())

    def test_lecture_s3_injoignable(self):
        self.deposer()
        p = Preuve.objects.get()
        self.s3.pannes = 100
        self.client.force_login(self.contrib)
        with self.assertLogs("reporting.stockage", "ERROR"):
            rep = self.client.get(reverse("collecte:preuve", args=[p.pk]))
        self.assertContains(rep, libelle("cadre.erreur.503.s3.titre"), status_code=503)

    def test_retrait_efface_l_objet_apres_l_enregistrement(self):
        self.deposer()
        p = Preuve.objects.get()
        cle = f"probant/principal/{p.fichier.name}"
        S.retirer_preuve(self.contrib, p)  # transaction du test : pas encore enregistrée
        self.assertIn(cle, self.s3.objets)
        self.deposer()
        p = Preuve.objects.get()
        with self.captureOnCommitCallbacks(execute=True):
            S.retirer_preuve(self.contrib, p)
        self.assertNotIn(f"probant/principal/{p.fichier.name}", self.s3.objets)

    def test_conservation_des_preuves_sensibles_efface_l_objet(self):
        reponse = Reponse.objects.get(periode=self.c0.periode, kpi=self.eff, organisation=self.e1)
        p = Preuve.objects.create(reponse=reponse, fichier=ContentFile(b"%PDF-1.4 essai", name="paie.pdf"),
                                  nom_fichier="paie.pdf", depose_par=self.contrib)
        cle = f"probant/principal/{p.fichier.name}"
        self.assertIn(cle, self.s3.objets)
        KPI.objects.filter(code="EFF").update(confidentialite=KPI.Confidentialite.RESTREINT)
        i = Instance.courante()
        i.preuves_sensibles_mois = 1
        i.save()
        CV.supprimer(self.admin, [p.pk])  # transaction du test : pas encore enregistrée, l'objet reste
        self.assertIn(cle, self.s3.objets)
        p = Preuve.objects.create(reponse=reponse, fichier=ContentFile(b"%PDF-1.4 essai", name="paie.pdf"),
                                  nom_fichier="paie.pdf", depose_par=self.contrib)
        cle = f"probant/principal/{p.fichier.name}"
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(CV.supprimer(self.admin, [p.pk]), (1, 0))
        self.assertNotIn(cle, self.s3.objets)

    def test_logo_servi_comme_sur_disque(self):
        png = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
        resultats = []
        for reglage in ({}, {"STORAGES": DISQUE}):
            with override_settings(**reglage):
                i = Instance.courante()
                i.logo.save("logo.png", ContentFile(png), save=True)
                i = Instance.courante()
                self.assertTrue(i.logo_disponible)
                rep = self.client.get(reverse("parametres:logo"))  # sans connexion : page de connexion
                resultats.append((rep.status_code, {h: rep.get(h) for h in ENTETES}, b"".join(rep.streaming_content)))
        self.assertEqual(resultats[0], resultats[1])
        self.assertEqual(resultats[0][0], 200)
        self.assertTrue(any(k.startswith("probant/principal/settings/logo/") for k in self.s3.objets))



class ControleDeLaNuitS3Tests(AvecS3, Base):
    """Contrôle de la nuit (``controle_donnees._preuves``) : preuves cherchées dans le seau, pas sur le disque."""

    def constats(self):
        from collecte import controle_donnees as CD

        sortie = []
        CD._preuves(sortie)
        return {c["check"]: c for c in sortie}

    def test_preuve_presente_manquante_et_orpheline(self):
        reponse = Reponse.objects.get(periode=self.c0.periode, kpi=self.eff, organisation=self.e1)
        p = Preuve.objects.create(reponse=reponse, fichier=ContentFile(b"%PDF-1.4", name="a.pdf"), nom_fichier="a.pdf")
        self.assertEqual(self.constats(), {})  # rien sur le disque, mais tout est dans le seau
        default_storage.save("evidence/vieux/reste.pdf", ContentFile(b"%PDF"))
        default_storage.delete(p.fichier.name)
        c = self.constats()
        self.assertEqual(set(c), {"evidence_missing", "evidence_orphan_files"})
        self.assertIn("evidence/vieux/reste.pdf", c["evidence_orphan_files"]["examples"])

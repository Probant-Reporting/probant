"""Fiche KPI : passer un KPI de « calculé » à « saisi » réussit en une fois. La formule, cachée dans la fiche dès qu'on
choisit un autre type, est retirée à l'enregistrement. Avant, l'enregistrement était refusé (« Seul un KPI calculé peut
avoir une formule ») avec un message affiché dans le bloc caché : rien ne se passait à l'écran."""
from django.urls import reverse

from referentiel.models import KPI, KPIFormule

from .aides_tests.arbre_france import Arbre
from .test_motif_unite_figee import donnees_fiche


class CalculeVersSaisiTests(Arbre):

    def setUp(self):
        super().setUp()
        self.kpi("A")
        self.kpi("B")
        self.r = self.kpi("R", t="Calculé", f="[A] + [B]", agg="Somme")
        self.client.force_login(self.admin)

    def envoyer(self, **changes):
        url = reverse("collecte:referentiel_kpi", args=["R"])
        return self.client.post(url, donnees_fiche(self.r, **changes), HTTP_X_REQUESTED_WITH="fetch")

    def test_passage_en_saisi_retire_la_formule(self):
        self.assertTrue(KPIFormule.objects.filter(kpi_calcule="R").exists())
        rep = self.envoyer(type_saisie="Saisi", confirmer="on")
        self.assertEqual(rep.status_code, 200)
        self.assertNotContains(rep, "Seul un KPI calculé peut avoir une formule")
        r = KPI.objects.get(pk="R")
        self.assertEqual(r.type_saisie_id, "Saisi")
        self.assertEqual(r.formule, "")
        self.assertFalse(KPIFormule.objects.filter(kpi_calcule="R").exists())  # A et B ne sont plus ses sources

    def test_reste_calcule_garde_la_formule(self):
        self.envoyer(confirmer="on")
        self.assertEqual(KPI.objects.get(pk="R").formule, "[A] + [B]")

    def test_formule_sur_un_kpi_saisi_retiree_aussi(self):
        """Une formule envoyée avec un type « saisi » (bloc caché) ne bloque plus l'enregistrement : elle est ignorée."""
        a = KPI.objects.get(pk="A")
        url = reverse("collecte:referentiel_kpi", args=["A"])
        self.client.post(url, donnees_fiche(a, formule="[B] * 2", decimales=3, confirmer="on"), HTTP_X_REQUESTED_WITH="fetch")
        a = KPI.objects.get(pk="A")
        self.assertEqual((a.formule, a.decimales), ("", 3))  # enregistré, sans la formule

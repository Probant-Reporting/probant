"""Dans un vrai navigateur (Playwright, Chromium ; ignoré s'il manque) : panneau d'un champ de filtre
(``select[data-panneau-filtre]``). Cliquer sur le nom d'un choix fait exactement ce que fait le clic sur la case ou le
rond, et ne ferme jamais le panneau par surprise (avant : le clic sur le texte donnait le focus à la page, le panneau
croyait que le focus l'avait quitté et se fermait avant que le choix soit pris en compte). Clavier et noms accessibles
vérifiés dans le même parcours."""
import datetime
import re
from unittest import mock

from django.utils import timezone

from . import administration as A
from .models import Campagne

from .aides_tests.navigateur import NavigateurBase


class FiltreClicSurLeNomTests(NavigateurBase):
    def test_choix_multiple_le_nom_coche_sans_fermer(self):
        page = self.page()
        self.aller(page, "/administration/comptes/")
        bouton = page.locator("select[data-panneau-filtre][multiple] ~ button.liste-filtre, .champ-filtre button.liste-filtre").first
        bouton.click()
        panneau = page.locator(".panneau-filtre")
        self.assertEqual(panneau.count(), 1)
        ligne = panneau.locator(".choix-panneau label:not(.tout-panneau)").first
        case = ligne.locator("input")
        self.assertFalse(case.is_checked())
        ligne.locator(".nom-choix").click()
        self.assertEqual(page.locator(".panneau-filtre").count(), 1, "le clic sur le nom a fermé le panneau")
        self.assertTrue(case.is_checked())
        # un second clic sur la marge de la ligne (hors texte) décoche, toujours sans fermer
        ligne.click(position={"x": 2, "y": 2})
        self.assertEqual(page.locator(".panneau-filtre").count(), 1)
        self.assertFalse(case.is_checked())
        # le nom accessible de la case est celui du choix ; le clavier fonctionne comme avant
        self.assertTrue(re.search(r"\S", case.evaluate("(c) => c.labels[0].textContent")))
        case.focus()
        page.keyboard.press("Space")
        self.assertTrue(case.is_checked())
        page.keyboard.press("Escape")
        self.assertEqual(page.locator(".panneau-filtre").count(), 0)
        self.assertEqual(page.erreurs, [])

    def test_choix_unique_le_nom_choisit_puis_ferme(self):
        with mock.patch.object(A, "MAX_COLONNES_ATTRIBUTIONS", 1):
            page = self.page()
            self.aller(page, "/administration/attributions/?niveau=Entity")
            page.locator("#filtre-groupe-bouton").click()
            panneau = page.locator(".panneau-filtre")
            self.assertEqual(panneau.count(), 1)
            panneau.locator(".nom-choix", has_text="Lyon").click()
            page.wait_for_url("**groupe=*")
            self.assertEqual(page.erreurs, [])


class OrdreDuPanneauDeSaisieTests(NavigateurBase):
    """Panneau d'une case (pleine page, même gabarit) : titre, saisie de la valeur (ou résultat d'une valeur calculée),
    définition, puis tout en bas les référentiels où le KPI figure ; la définition est en petits caractères (taille des
    aides), sans fond."""

    def test_saisie_puis_definition_puis_referentiels(self):
        from parametres.models import CategorieDescription
        from referentiel.composition import composer
        from referentiel.models import Description, Referentiel
        cat = CategorieDescription.objects.first() or CategorieDescription.objects.create(code="description", libelle="Description")
        Description.objects.create(kpi=self.eff, categorie=cat, langue="fr", texte="Personnes présentes au 31/12")
        ref = Referentiel.objects.create(code="REF", nom="Reporting", ordre=1)
        composer({"EFF": ["Social"]}, ref)
        campagne = Campagne.objects.create(referentiel=ref, exercice=2027, statut=Campagne.Statut.OUVERTE,
                                           date_fin_saisie=timezone.localdate() + datetime.timedelta(days=30))
        page = self.page()
        self.aller(page, f"/saisie/{campagne.pk}/EFF/{self.e1.pk}/")
        y = lambda sel: page.locator(sel).first.bounding_box()["y"]  # noqa: E731
        self.assertLess(y(".titre-cellule"), y("#valeur"))
        self.assertLess(y("#valeur"), y("details.definition"))
        self.assertLess(y("details.definition"), y(".bloc-places"))
        self.assertGreater(y(".bloc-places"), y(".histo"))  # tout en bas, après l'historique
        taille_definition = page.locator("details.definition p").first.evaluate("(e) => parseFloat(getComputedStyle(e).fontSize)")
        taille_corps = page.locator("body").evaluate("(e) => parseFloat(getComputedStyle(e).fontSize)")
        self.assertLess(taille_definition, taille_corps)
        self.assertEqual(page.locator("details.definition").evaluate("(e) => getComputedStyle(e).backgroundColor"),
                         "rgba(0, 0, 0, 0)")
        # valeur calculée (total du pays) : la définition juste sous le résultat, avant le détail de l'agrégation
        self.aller(page, f"/saisie/{campagne.pk}/EFF/{self.p.pk}/")
        self.assertLess(y(".titre-cellule"), y("details.definition"))
        self.assertLess(y("details.definition"), y("details.bloc-agregat"))
        self.assertLess(y("details.bloc-agregat"), y(".bloc-places"))
        self.assertEqual(page.locator(".bloc-places").count(), 1)
        self.assertEqual(page.erreurs, [])

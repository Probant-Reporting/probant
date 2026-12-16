"""Dans un vrai navigateur (Playwright, Chromium ; ignoré s'il manque) : « Voir en tant que » commencé depuis la fiche du
compte ; le nom en haut à droite dit « Vu en tant que X » à toutes les largeurs où il tient (aussi sous 1 600 px, où le
nom du compte est d'ordinaire caché), sinon infobulle et texte pour les lecteurs d'écran ; jamais de défilement
horizontal, téléphone compris ; « Revenir à mon compte » ramène à la fiche."""
from parametres.libelles import libelle

from .aides_tests.navigateur import NavigateurBase


class NomEnHautADroiteTests(NavigateurBase):
    def test_nom_de_la_personne_vue_a_toutes_les_largeurs(self):
        page = self.page(largeur=1280)
        self.aller(page, f"/administration/comptes/{self.lecteur.pk}/")
        with page.expect_navigation():
            page.locator(".voir-en-tant-que button").click()
        attendu = libelle("cadre.vue.nom", nom=str(self.lecteur))
        for largeur in (1680, 1280, 1024, 800, 600, 390):
            page.set_viewport_size({"width": largeur, "height": 900})
            self.aller(page, "/tableau-de-bord/")
            moi = page.locator(".compte-haut .moi.vue-en-tant-que")
            self.assertEqual(moi.get_attribute("title"), attendu, largeur)
            nom = moi.locator(".nom-compte")
            self.assertIn(attendu, nom.text_content(), largeur)  # lu par les lecteurs d'écran à toutes les largeurs
            if largeur > 560:
                self.assertTrue(nom.is_visible(), largeur)
                self.assertGreater(nom.bounding_box()["width"], 60, largeur)
            defile = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            self.assertLessEqual(defile, 0, f"défilement horizontal à {largeur} px")
            self.assertTrue(page.locator(".bandeau-vue").is_visible(), largeur)
        with page.expect_navigation():
            page.locator(".bandeau-vue button").click()
        self.assertIn(f"/administration/comptes/{self.lecteur.pk}/", page.url)
        self.assertEqual(page.locator(".bandeau-vue").count(), 0)
        self.assertEqual(page.erreurs, [])

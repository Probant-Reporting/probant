"""Page Saisie : une ligne « Consolidé · saisissable » (KPI saisissable au-dessus de sa granularité, rien saisi à ce
niveau) est un total. Elle ne s'affiche qu'avec « Afficher les KPI calculés et consolidés », comme les autres totaux.
Une ligne « Saisi ici » (valeur saisie à ce niveau) reste toujours affichée. Le fichier à remplir garde ces lignes."""
from django.urls import reverse

from . import saisie as S
from .aides_tests.saisie import Base


class AffichageAuDessusTests(Base):
    def setUp(self):
        super().setUp()
        self.eff.saisie_au_dessus = True
        self.eff.save()
        self.client.force_login(self.admin)
        self.cle = f'data-cle="EFF|{self.p.id}"'

    def page(self, calc):
        return self.client.get(reverse("collecte:saisie"), {"campagne": self.c.pk, "org": self.p.id, "calc": calc})

    def test_cachee_sans_les_calcules(self):
        self.assertNotContains(self.page("0"), self.cle)
        self.assertContains(self.page("1"), self.cle)

    def test_saisi_ici_toujours_affichee(self):
        self.enregistrer("100", user=self.admin, org=self.p)
        rep = self.page("0")
        self.assertContains(rep, self.cle)
        self.assertContains(rep, "Saisi ici")

    def test_lignes_gardent_la_case(self):
        """Le fichier à remplir et les autres usages de ``saisie.lignes`` gardent la case saisissable."""
        lignes = S.lignes(self.admin, self.c, org=self.p)
        self.assertTrue(any(l.kpi.code == "EFF" and l.au_dessus for l in lignes))

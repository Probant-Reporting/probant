"""« Voir en tant que » et espaces : la vue vaut dans l'espace où elle a commencé ; changer d'espace l'arrête (vers un
espace où l'administrateur a accès, ou non), avec la ligne d'historique de fin dans l'espace de la vue ; une vue dans un
autre espace que le principal (adresses préfixées)."""
from django.utils.html import escape

from espaces import contexte as E
from espaces.aides_tests import creer
from espaces.essais import EspacesTestCase
from parametres.libelles import libelle
from referentiel.models import Utilisateur

from . import vue_en_tant_que as VET
from .models import Journal


class VueEtEspacesTests(EspacesTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = creer("admin@exemple.example", "admin")
        creer("admin@exemple.example", "admin", "essai")
        cls.admin_seul = creer("admin.seul@exemple.example", "admin")  # administrateur de l'espace principal seulement
        cls.contrib = creer("contrib@exemple.example", "contributeur")
        cls.acheteur = creer("acheteur@exemple.example", "contributeur", "essai")

    def actions(self, espace="principal"):
        with E.activer(espace):
            return list(Journal.objects.filter(action__in=("vue_en_tant_que", "fin_vue_en_tant_que"))
                        .order_by("pk").values_list("action", "utilisateur_id", "objet_id"))

    def test_changer_d_espace_arrete_la_vue(self):
        self.client.force_login(Utilisateur.objects.get(pk=self.admin.pk))
        self.client.post(f"/administration/comptes/{self.contrib.pk}/voir-en-tant-que/")
        self.assertIn('class="bandeau-vue"', self.client.get("/tableau-de-bord/").content.decode())
        r = self.client.get("/espace/essai/tableau-de-bord/")
        self.assertEqual((r.status_code, r.context["user"].pk), (200, self.admin.pk))
        self.assertNotIn('class="bandeau-vue"', r.content.decode())
        self.assertIn(escape(libelle("cadre.vue.terminee_espace")), r.content.decode())
        self.assertNotIn(VET.CLE, self.client.session)
        attendu = [("vue_en_tant_que", self.admin.pk, str(self.contrib.pk)), ("fin_vue_en_tant_que", self.admin.pk, str(self.contrib.pk))]
        self.assertEqual(self.actions(), attendu)  # dans l'espace de la vue
        self.assertEqual(self.actions("essai"), [])
        r = self.client.get("/tableau-de-bord/")  # retour dans l'espace principal : la vue ne reprend pas
        self.assertEqual(r.context["user"].pk, self.admin.pk)

    def test_espace_sans_acces_arrete_la_vue(self):
        self.client.force_login(Utilisateur.objects.get(pk=self.admin_seul.pk))
        self.client.post(f"/administration/comptes/{self.contrib.pk}/voir-en-tant-que/")
        self.client.get("/espace/essai/tableau-de-bord/")  # page « pas d'accès »
        self.assertNotIn(VET.CLE, self.client.session)
        self.assertEqual(self.actions()[-1], ("fin_vue_en_tant_que", self.admin_seul.pk, str(self.contrib.pk)))
        self.assertEqual(self.client.get("/tableau-de-bord/").context["user"].pk, self.admin_seul.pk)

    def test_vue_dans_un_autre_espace(self):
        self.client.force_login(Utilisateur.objects.get(pk=self.admin.pk))
        r = self.client.post(f"/espace/essai/administration/comptes/{self.acheteur.pk}/voir-en-tant-que/")
        self.assertEqual(r["Location"], "/espace/essai/")
        r = self.client.get("/espace/essai/tableau-de-bord/")
        self.assertEqual(r.context["user"].pk, self.acheteur.pk)
        self.assertIn('action="/espace/essai/vue-en-tant-que/fin/"', r.content.decode())
        self.assertNotIn('id="bouton-espace"', r.content.decode())  # pas de sélecteur d'espace pendant la vue
        r = self.client.get("/espace/essai/mon-compte/")  # refus : l'accueil proposé est celui de l'espace de la vue
        self.assertEqual(r.status_code, 403)
        self.assertIn('href="/espace/essai/"', r.content.decode())
        self.client.post("/espace/essai/vue-en-tant-que/fin/")
        self.assertEqual([a for a, *_ in self.actions("essai")], ["vue_en_tant_que", "fin_vue_en_tant_que"])
        self.assertEqual(self.actions(), [])
        # un compte de l'espace « essai » seulement ne se voit pas depuis l'espace principal
        r = self.client.post(f"/administration/comptes/{self.acheteur.pk}/voir-en-tant-que/")
        self.assertEqual(r.status_code, 404)

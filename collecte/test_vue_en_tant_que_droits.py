"""« Voir en tant que » (collecte/vue_en_tant_que.py) : qui peut, qui peut être vu, ce qui est montré (bandeau, nom en
haut à droite, menus et droits de la personne vue, langue de l'administrateur), lecture seule stricte (tout envoi refusé
sur toutes les adresses, aucune écriture même en lecture), historique au début et à la fin, fin de la vue (retour,
déconnexion, droits perdus, compte désactivé)."""
from django.urls import reverse
from django.utils.html import escape

from espaces.models import Compte
from parametres.libelles import libelle
from referentiel.models import HistoriqueConnexion, Utilisateur

from . import vue_en_tant_que as VET
from .models import Journal
from .test_droits_balayage import Balayage, instantane, routes

ACTIONS = ("vue_en_tant_que", "fin_vue_en_tant_que")


def tout():
    """Toutes les tables de l'outil, préférences personnelles comprises (instantané du balayage des droits, élargi)."""
    from django.apps import apps

    etat = {}
    for app in ("collecte", "referentiel", "parametres", "serveur_mcp"):
        for m in apps.get_app_config(app).get_models():
            champs = [f.attname for f in m._meta.concrete_fields]
            etat[f"{app}.{m.__name__}"] = sorted(map(repr, m.objects.values_list(*champs)))
    etat["registre"] = sorted(map(repr, Compte.objects.values_list()))
    return etat


class AvecVue(Balayage):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def commencer(self, cible):
        return self.client.post(reverse("collecte:admin_vue_en_tant_que", args=[cible.pk]))

    def lignes(self):
        return list(Journal.objects.filter(action__in=ACTIONS).order_by("pk").values_list("action", "utilisateur_id", "objet", "objet_id"))


class VueEnTantQueTests(AvecVue):

    # ---------------------------------------------------------------- début, ce qui est montré, fin
    def test_debut_bandeau_nom_et_fin(self):
        r = self.commencer(self.contrib)
        self.assertRedirects(r, reverse("collecte:accueil"), fetch_redirect_response=False)
        self.assertEqual(self.lignes(), [("vue_en_tant_que", self.admin.pk, "Utilisateur", str(self.contrib.pk))])
        r = self.client.get(reverse("collecte:saisie"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["user"].pk, self.contrib.pk)
        html = r.content.decode()
        self.assertIn('class="bandeau-vue"', html)
        self.assertIn(libelle("cadre.vue.nom", nom=str(self.contrib)), html)  # nom en haut à droite
        self.assertNotIn(f'href="{reverse("collecte:mon_compte")}"', html)  # plus de lien vers « Mon compte »
        self.assertIn(f'action="{reverse("collecte:vue_en_tant_que_fin")}"', html)
        self.assertNotIn(f'href="{reverse("collecte:admin_accueil")}"', html)  # menus du contributeur : pas d'Administration
        self.assertEqual(self.client.get(reverse("collecte:admin_comptes")).status_code, 403)  # ses droits, pas ceux de l'admin
        r = self.client.post(reverse("collecte:vue_en_tant_que_fin"))
        self.assertRedirects(r, reverse("collecte:admin_compte", args=[self.contrib.pk]), fetch_redirect_response=False)
        self.assertEqual(self.lignes()[-1], ("fin_vue_en_tant_que", self.admin.pk, "Utilisateur", str(self.contrib.pk)))
        r = self.client.get(reverse("collecte:admin_comptes"))
        self.assertEqual((r.status_code, r.context["user"].pk), (200, self.admin.pk))
        self.assertNotIn('class="bandeau-vue"', r.content.decode())
        self.assertNotIn(VET.CLE, self.client.session)

    def test_fiche_propose_la_vue(self):
        html = self.client.get(reverse("collecte:admin_compte", args=[self.contrib.pk])).content.decode()
        self.assertIn(f'action="{reverse("collecte:admin_vue_en_tant_que", args=[self.contrib.pk])}"', html)
        html = self.client.get(reverse("collecte:admin_compte", args=[self.admin.pk])).content.decode()
        self.assertNotIn("voir-en-tant-que", html)  # soi-même : rien

    def test_lecteur_vu_avec_ses_droits(self):
        self.commencer(self.lecteur)
        self.assertEqual(self.client.get(reverse("collecte:saisie")).status_code, 403)  # pas pour un lecteur
        self.assertEqual(self.client.get(reverse("collecte:visu")).status_code, 200)
        r = self.client.post(reverse("collecte:visu_donnees"), '{"visuels": []}', content_type="application/json")
        self.assertNotEqual(r.status_code, 403)  # lecture par envoi : permise

    def test_langue_de_l_administrateur(self):
        Utilisateur.objects.filter(pk=self.admin.pk).update(langue="en")
        Utilisateur.objects.filter(pk=self.contrib.pk).update(langue="fr")
        self.client.post(reverse("langue"), {"langue": "en", "suivant": "/"})
        self.commencer(self.contrib)
        html = self.client.get(reverse("collecte:accueil"), follow=True).content.decode()
        self.assertIn("Back to my account", html)
        self.assertIn("Viewing as", html)

    # ---------------------------------------------------------------- qui
    def test_refus(self):
        inactif = Utilisateur.objects.create(username="parti", email="parti@exemple.test", is_active=False)
        for cible in (self.admin, inactif):
            r = self.commencer(cible)
            self.assertRedirects(r, reverse("collecte:admin_compte", args=[cible.pk]), fetch_redirect_response=False)
            self.assertNotIn(VET.CLE, self.client.session)
        self.assertEqual(self.lignes(), [])
        # un gestionnaire des espaces ne se voit qu'entre gestionnaires ; un superutilisateur qu'entre superutilisateurs
        adm2 = Utilisateur.objects.create(username="adm2", email="adm2@exemple.test", role=Utilisateur.Role.ADMIN)
        su = Utilisateur.objects.create(username="su", email="su@exemple.test", role=Utilisateur.Role.ADMIN, is_superuser=True)
        Compte.objects.filter(pk=self.admin.pk).update(gestionnaire=False)
        Compte.objects.filter(pk=adm2.pk).update(gestionnaire=True)
        self.assertTrue(VET.motif_refus_cible(self.admin, adm2))
        self.assertTrue(VET.motif_refus_cible(self.admin, su))
        self.assertEqual(VET.motif_refus_cible(su, self.admin), "")
        self.commencer(adm2)
        self.assertNotIn(VET.CLE, self.client.session)
        # contributeur, validateur, lecteur, auditeur : refusé, rien de commencé
        for u in (self.contrib, self.validateur, self.lecteur, self.auditeur):
            self.client.force_login(u)
            self.assertEqual(self.commencer(self.autre).status_code, 403, u.role)
            self.assertEqual(self.client.get(reverse("collecte:admin_vue_en_tant_que", args=[self.autre.pk])).status_code,
                             403 if u.lecture_seule else 405, u.role)
            self.assertNotIn(VET.CLE, self.client.session)
        self.assertEqual(self.lignes(), [])

    # ---------------------------------------------------------------- lecture seule stricte
    def test_pages_propres_a_la_personne_refusees(self):
        self.commencer(self.contrib)
        for url in (reverse("collecte:mon_compte"), reverse("serveur_mcp:reglages"), "/admin/"):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.commencer(self.autre).status_code, 403)  # pas de vue dans la vue

    def test_tout_envoi_refuse_partout(self):
        """Toutes les adresses de l'outil, envoyées pendant la vue (contributeur, validateur, lecteur, administrateur) :
        refusées (403), sauf la fin de la vue, la déconnexion et les lectures permises ; rien n'a changé dans aucune
        table, préférences personnelles et registre commun compris, sauf la ligne d'historique du début."""
        adm2 = Utilisateur.objects.create(username="adm2", email="adm2@exemple.test", role=Utilisateur.Role.ADMIN)
        for cible in (self.contrib, self.validateur, self.lecteur, adm2):
            self.commencer(cible)
            avant = tout()
            for ns, nom, motif in routes():
                if (ns or "", nom) in VET.POUR_L_ADMINISTRATEUR:
                    continue
                rep = self.client.post(self.url(motif), {"action": "enregistrer", "valeur": "999", "nom": "Essai"})
                if ns == "collecte" and nom in VET.LECTURES_PAR_ENVOI:
                    continue
                self.assertEqual(rep.status_code, 403, f"{cible.username} POST {ns}:{nom}")
            self.assertEqual(tout(), avant, cible.username)
            self.assertIn(VET.CLE, self.client.session)
            self.client.post(reverse("collecte:vue_en_tant_que_fin"))

    def test_pages_ouvertes_sans_trace(self):
        """Toutes les pages ouvertes pendant la vue (lecture) : aucune erreur, aucune écriture refusée, rien n'a changé
        (aucune dernière connexion, aucun historique de connexion, aucune préférence de la personne vue)."""
        adm2 = Utilisateur.objects.create(username="adm2", email="adm2@exemple.test", role=Utilisateur.Role.ADMIN)
        refus = escape(libelle("cadre.vue.refus.ecriture"))
        connexions = HistoriqueConnexion.objects.count()
        for cible in (self.contrib, self.validateur, self.lecteur, self.auditeur, adm2):
            self.commencer(cible)
            avant = tout()
            for ns, nom, motif in routes():
                if (ns or "", nom) in VET.POUR_L_ADMINISTRATEUR:
                    continue
                rep = self.client.get(self.url(motif))
                self.assertLess(rep.status_code, 500, f"{cible.username} GET {ns}:{nom}")
                self.assertNotIn(refus, rep.content.decode(errors="ignore"), f"{cible.username} GET {ns}:{nom}")
            self.assertEqual(tout(), avant, cible.username)
            self.client.post(reverse("collecte:vue_en_tant_que_fin"))
        self.assertEqual(HistoriqueConnexion.objects.count(), connexions)

    def test_garde_des_ecritures(self):
        """Seconde barrière : une écriture faite par une page en lecture (GET) est refusée pendant la vue."""
        from unittest import mock

        from . import saisie as S

        self.commencer(self.contrib)
        lire = S.referentiels_de

        appels = []

        def ecrit(u):
            appels.append(u)
            if len(appels) == 1:  # la page (le premier appel) écrit en lecture ; la page d'erreur, ensuite, non
                Journal.ecrire(u, "essai", u)
            return lire(u)

        with mock.patch.object(S, "referentiels_de", side_effect=ecrit):
            r = self.client.get(reverse("collecte:choix_reponse"))
        self.assertEqual(r.status_code, 403)
        self.assertFalse(Journal.objects.filter(action="essai").exists())
        self.client.post(reverse("collecte:vue_en_tant_que_fin"))
        appels.clear()
        with mock.patch.object(S, "referentiels_de", side_effect=ecrit):  # hors de la vue : la page écrit
            self.assertEqual(self.client.get(reverse("collecte:choix_reponse")).status_code, 200)
        self.assertTrue(Journal.objects.filter(action="essai").exists())
        # appel direct de la garde : toute instruction qui écrit est refusée
        with self.assertRaises(VET.EcritureRefusee):
            VET._garde_ecriture(lambda *a: None, "UPDATE collecte_journal SET action = 'x'", (), False, {})
        with self.assertRaises(VET.EcritureRefusee):
            VET._garde_ecriture(lambda *a: None, "  insert into x values (1)", (), False, {})
        self.assertEqual(VET._garde_ecriture(lambda *a: "lu", "SELECT 1", (), False, {}), "lu")

    def test_session_propre_a_la_vue(self):
        """Clés de l'outil (campagne choisie…) propres à la vue, effacées à la fin : celles de l'admin restent."""
        s = self.client.session
        s["campagne"] = self.c0.pk
        s.save()
        self.commencer(self.contrib)
        self.client.get(reverse("collecte:choisir_campagne", args=[self.c.pk]))
        self.assertEqual(self.client.session.get("vue:campagne"), self.c.pk)
        self.assertEqual(self.client.session.get("campagne"), self.c0.pk)
        self.client.post(reverse("collecte:vue_en_tant_que_fin"))
        self.assertNotIn("vue:campagne", self.client.session)
        self.assertEqual(self.client.session.get("campagne"), self.c0.pk)

    # ---------------------------------------------------------------- fin de la vue
    def test_deconnexion_arrete_la_vue(self):
        self.commencer(self.contrib)
        self.client.post(reverse("logout"))
        self.assertEqual([a for a, *_ in self.lignes()], ["vue_en_tant_que", "fin_vue_en_tant_que"])
        self.assertEqual(self.lignes()[-1][1], self.admin.pk)  # l'administrateur se déconnecte, pas la personne vue

    def test_vue_relue_a_chaque_requete(self):
        for changer in (lambda: Utilisateur.objects.filter(pk=self.contrib.pk).update(is_active=False),
                        lambda: Utilisateur.objects.filter(pk=self.admin.pk).update(role=Utilisateur.Role.VALIDATEUR)):
            Utilisateur.objects.filter(pk=self.contrib.pk).update(is_active=True)
            Utilisateur.objects.filter(pk=self.admin.pk).update(role=Utilisateur.Role.ADMIN)
            self.client.force_login(Utilisateur.objects.get(pk=self.admin.pk))
            self.commencer(self.contrib)
            changer()
            r = self.client.get(reverse("collecte:accueil"), follow=True)
            self.assertNotIn('class="bandeau-vue"', r.content.decode())
            self.assertEqual(r.context["user"].pk, self.admin.pk)
            self.assertNotIn(VET.CLE, self.client.session)
            self.assertEqual(self.lignes()[-1][0], "fin_vue_en_tant_que")

    def test_refus_montre_le_retour(self):
        self.commencer(self.contrib)
        r = self.client.post(reverse("collecte:cellule", args=[self.c.pk, "EFF", self.e1.pk]), {"valeur": "1"})
        self.assertEqual(r.status_code, 403)
        html = r.content.decode()
        self.assertIn(escape(libelle("cadre.vue.refus.ecriture")), html)
        self.assertIn(f'action="{reverse("collecte:vue_en_tant_que_fin")}"', html)


class BalayageDesDroitsTests(Balayage):
    def test_adresses_dans_le_balayage(self):
        """Les deux adresses de la vue sont dans le balayage des droits : commencer est une page d'administration
        (refusée au contributeur et au validateur, à tout envoi du lecteur et de l'auditeur) ; la fin n'est ouverte à
        aucun rôle en lecture seule hors d'une vue."""
        noms = {f"{ns}:{nom}" for ns, nom, _ in routes()}
        self.assertTrue({"collecte:admin_vue_en_tant_que", "collecte:vue_en_tant_que_fin"} <= noms)
        from . import lecture_seule as LS

        self.assertFalse({"admin_vue_en_tant_que", "vue_en_tant_que_fin"} & (LS.PAGES_AUDITEUR | LS.ECRITURES_PERMISES))
        avant = instantane()
        for u in (self.contrib, self.validateur):
            self.client.force_login(u)
            self.assertEqual(self.client.post(reverse("collecte:admin_vue_en_tant_que", args=[self.autre.pk])).status_code, 403)
        self.assertEqual(instantane(), avant)


class TachesDeFondPendantLaVueTests(AvecVue):
    """Imports et exports en arrière-plan de la personne vue : les pages s'affichent sans les écritures « d'affichage »
    (tâche marquée vue, fichier retiré pour droits changés, entretien) et sans lancer de fil de fond (la garde SQL ne
    couvre que le fil de la requête)."""

    def taches(self):
        import datetime

        from django.utils import timezone

        from .models import TacheExport, TacheImport

        T, I = TacheExport.Statut, TacheImport.Statut
        maintenant = timezone.now()
        for u in (self.contrib, self.auditeur):
            TacheExport.objects.create(utilisateur=u, titre="Échec", statut=T.ECHEC, fin=maintenant, empreinte="x")
            TacheExport.objects.create(utilisateur=u, titre="Vide", statut=T.VIDE, fin=maintenant, empreinte="x")
            TacheExport.objects.create(utilisateur=u, titre="Prêt", statut=T.PRET, fin=maintenant, empreinte="droits d'avant",
                                       chemin="exports/x.csv", nom_fichier="x.csv",
                                       expire_le=maintenant + datetime.timedelta(days=3))
        return TacheImport.objects.create(utilisateur=self.contrib, nom_fichier="v.xlsx", chemin="imports/v.xlsx",
                                          statut=I.TERMINEE, fin=maintenant, resultat={"comptes": {}})

    def test_pages_des_taches_sans_ecriture(self):
        ti = self.taches()
        importer = f"{reverse('collecte:echanges_importer')}?tache={ti.pk}"
        for cible, url in ((self.auditeur, reverse("collecte:echanges")), (self.contrib, importer)):
            self.commencer(cible)
            avant = tout()
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, (cible.username, url))
            self.assertEqual(tout(), avant, cible.username)
            self.client.post(reverse("collecte:vue_en_tant_que_fin"))
        # hors de la vue, la personne elle-même : les mêmes pages écrivent (le test passe bien par ces écritures)
        from .models import TacheExport, TacheImport

        self.client.force_login(self.auditeur)
        self.client.get(reverse("collecte:echanges"))
        self.assertTrue(TacheExport.objects.filter(utilisateur=self.auditeur, statut=TacheExport.Statut.ECHEC, vu=True).exists())
        self.assertTrue(TacheExport.objects.filter(utilisateur=self.auditeur, statut=TacheExport.Statut.EXPIRE).exists())
        self.client.force_login(self.contrib)
        self.client.get(importer)
        self.assertTrue(TacheImport.objects.get(pk=ti.pk).vu)

    def test_aucun_fil_de_fond_pendant_la_vue(self):
        from unittest import mock

        from . import exports_arriere_plan as EAP
        from . import imports_arriere_plan as IAP
        from .models import TacheExport, TacheImport

        te = TacheExport.objects.create(utilisateur=self.auditeur, titre="Gros", statut=TacheExport.Statut.ATTENTE, empreinte="x")
        ti = TacheImport.objects.create(utilisateur=self.auditeur, nom_fichier="v.xlsx", chemin="imports/v.xlsx")
        TacheImport.objects.filter(pk=ti.pk).update(utilisateur=self.contrib)
        sans_planificateur = mock.patch.object(IAP, "planificateur_actif", return_value=False)
        self.commencer(self.auditeur)
        # un seul module « threading » pour les deux fils ; leurs registres remis en place à la fin
        with sans_planificateur, mock.patch.object(EAP.threading, "Thread") as fil, \
                mock.patch.dict(EAP._fils, clear=True), mock.patch.dict(IAP._fils, clear=True):
            self.assertEqual(self.client.get(reverse("collecte:echanges_export_etat", args=[te.pk])).status_code, 200)
            self.assertEqual(self.client.get(reverse("collecte:echanges")).status_code, 200)
            self.client.post(reverse("collecte:vue_en_tant_que_fin"))
            self.commencer(self.contrib)
            self.assertEqual(self.client.get(reverse("collecte:echanges_tache_etat", args=[ti.pk])).status_code, 200)
            jeton = VET._vue.set(True)
            try:  # au plus près : les deux fils de fond refusent de partir pendant une vue
                EAP.demarrer_fil("principal")
                IAP.demarrer_fil("principal")
            finally:
                VET._vue.reset(jeton)
            fil.assert_not_called()
            self.client.post(reverse("collecte:vue_en_tant_que_fin"))
            self.client.force_login(self.auditeur)  # hors de la vue : le suivi lance bien le fil (chemin du test)
            self.client.get(reverse("collecte:echanges_export_etat", args=[te.pk]))
            fil.assert_called()


class PointsDeLaRelectureTests(AvecVue):
    def test_mode_expert_jamais_pour_l_administrateur_pendant_la_vue(self):
        """/admin/login/ et /admin/logout/ portent les mêmes noms que la connexion et la déconnexion de l'outil : pendant
        la vue, ils sont refusés comme tout le mode expert (comparaison par espace de noms et nom)."""
        self.commencer(self.contrib)
        self.assertEqual(self.client.get("/admin/login/").status_code, 403)
        self.assertEqual(self.client.post("/admin/logout/").status_code, 403)
        self.assertIn(VET.CLE, self.client.session)  # la vue continue

    def test_garde_sur_une_base_declaree_en_route(self):
        from unittest import mock

        from django.db import connections

        from espaces import contexte as ESP
        from espaces.aides_tests import oublier_alias

        from . import saisie as S

        vus = []
        with ESP.a_chaque_base(vus.append):
            alias = ESP.declarer("zzvue")
        self.assertEqual(vus, [alias])
        self.addCleanup(oublier_alias, alias)
        gardee = []
        lire = S.referentiels_de

        def declarer(u):
            a = ESP.declarer("zzvue2")
            gardee.append(VET._garde_ecriture in connections[a].execute_wrappers)
            return lire(u)

        self.addCleanup(oublier_alias, ESP.alias_de("zzvue2"))
        self.commencer(self.contrib)
        with mock.patch.object(S, "referentiels_de", side_effect=declarer):
            self.assertEqual(self.client.get(reverse("collecte:choix_reponse")).status_code, 200)
        self.assertTrue(gardee and all(gardee))
        self.assertEqual(connections[ESP.alias_de("zzvue2")].execute_wrappers, [])  # retirée à la fin de la requête

    def test_motif_neutre_pour_un_superutilisateur(self):
        su = Utilisateur.objects.create(username="su", email="su@exemple.test", role=Utilisateur.Role.ADMIN, is_superuser=True)
        motif = VET.motif_refus_cible(self.admin, su)
        self.assertEqual(motif, libelle("cadre.vue.refus.plus_de_droits", nom=su))
        self.assertNotIn(libelle("espaces.personnes.gestionnaire").lower(), motif.lower())

    def test_page_403_donne_le_motif_et_l_accueil(self):
        self.commencer(self.contrib)
        html = self.client.get(reverse("collecte:mon_compte")).content.decode()
        self.assertIn(escape(libelle("cadre.vue.refus.page")), html)
        self.assertNotIn(escape(libelle("cadre.erreur.403.texte")), html)
        self.assertIn(f'href="{reverse("collecte:accueil")}"', html)

    def test_requete_lente_ne_ramene_pas_la_vue(self):
        """Une requête de la vue partie avant « Revenir à mon compte », qui réenregistre la session après : refusée
        (clé de session renouvelée à la fin de la vue), la vue ne revient pas."""
        from importlib import import_module

        from django.conf import settings
        from django.contrib.sessions.backends.base import UpdateError

        self.commencer(self.contrib)
        cle = self.client.session.session_key
        lente = import_module(settings.SESSION_ENGINE).SessionStore(session_key=cle)
        self.assertIn(VET.CLE, lente)  # lue avant la fin
        self.client.post(reverse("collecte:vue_en_tant_que_fin"))
        self.assertNotEqual(self.client.session.session_key, cle)
        lente["vue:campagne"] = self.c.pk
        with self.assertRaises(UpdateError):
            lente.save()
        r = self.client.get(reverse("collecte:admin_comptes"))
        self.assertEqual(r.context["user"].pk, self.admin.pk)
        self.assertNotIn(VET.CLE, self.client.session)

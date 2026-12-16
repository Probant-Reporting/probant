"""Compteur des essais de connexion manqués dans la base (registre commun), plus dans le dossier des données : sur une
plateforme où ce dossier est jeté à chaque déploiement, le blocage (20 échecs sur un compte, 15 minutes) tient quand
même, et il est partagé par tous les exemplaires de l'outil. Réglage réel (``CACHE_CONNEXION``) essayé dans le
processus de test ; le partage entre processus est prouvé par ``test_connexion_partagee``."""
import shutil
from pathlib import Path

from django.conf import settings
from django.core.cache import caches
from django.db import connections
from django.test import TestCase, override_settings

from espaces import contexte as ESP
from referentiel import connexion as C


class CompteurDansLaBaseTests(TestCase):
    databases = {"default", "commun"}

    def setUp(self):
        r = override_settings(CACHES={**settings.CACHES, "connexion": settings.CACHE_CONNEXION})
        r.enable()
        self.addCleanup(r.disable)

    def test_blocage_garde_quand_le_dossier_des_donnees_est_vide(self):
        self.assertEqual(settings.CACHE_CONNEXION["BACKEND"], "django.core.cache.backends.db.DatabaseCache")
        for _ in range(C.ESSAIS_MAX_COMPTE):
            C.noter_echec("contrib@exemple.test", None)
        self.assertTrue(C.bloquee("contrib@exemple.test", None))
        shutil.rmtree(Path(settings.DOSSIER_DONNEES) / "sign-in-attempts", ignore_errors=True)  # nouveau déploiement
        caches["connexion"].close()
        self.assertTrue(C.bloquee("contrib@exemple.test", None))
        table = settings.CACHE_CONNEXION["LOCATION"]
        self.assertIn(table, connections[ESP.COMMUN].introspection.table_names())  # dans le registre commun
        with connections[ESP.COMMUN].cursor() as c:
            c.execute(f"SELECT count(*) FROM {connections[ESP.COMMUN].ops.quote_name(table)}")
            self.assertGreater(c.fetchone()[0], 0)
        self.assertNotIn(table, connections["default"].introspection.table_names())

    def test_oublier_et_duree(self):
        for _ in range(C.ESSAIS_MAX):
            C.noter_echec("autre@exemple.test", None)
        self.assertTrue(C.bloquee("autre@exemple.test", None))
        C.oublier("autre@exemple.test", None)
        self.assertFalse(C.bloquee("autre@exemple.test", None))

"""Réglage du stockage S3 des fichiers (``config.settings._stockage_s3``), lu dans un autre processus : variables
complètes, stockage S3 choisi ; adresse sans « https:// » ou variable manquante : refus clair au démarrage
(``ImproperlyConfigured`` qui nomme la variable), jamais une trace obscure ; version tout-en-un : jamais de S3."""
import tempfile

from django.test import SimpleTestCase

from .aides_tests.hebergement import reglages

LIRE = ('print(json.dumps({"s3": s.STOCKAGE_S3 and {k: v for k, v in s.STOCKAGE_S3.items() if k != "secret"}, '
        '"stockage": s.STORAGES["default"]["BACKEND"]}))')


class ReglageS3Tests(SimpleTestCase):
    def env(self, **k):
        base = {"DATA_DIR": tempfile.mkdtemp(), "FILES_S3_BUCKET": "fichiers", "FILES_S3_ENDPOINT": "https://s3.exemple.test",
                "FILES_S3_ACCESS_KEY_ID": "ID", "FILES_S3_SECRET_ACCESS_KEY": "secret-de-test", "FILES_S3_PREFIX": "/probant/"}
        return {**base, **k}

    def test_variables_completes(self):
        r = reglages(self.env(), LIRE)
        self.assertEqual(r["stockage"], "espaces.stockage.StockageS3Espace")
        self.assertEqual((r["s3"]["compartiment"], r["s3"]["prefixe"], r["s3"]["style"]), ("fichiers", "probant", "auto"))

    def test_adresse_sans_https_refusee_clairement(self):
        for adresse in ("s3.exemple.test", "ftp://s3.exemple.test", "https://id:mdp@s3.exemple.test"):
            with self.assertRaises(AssertionError) as e:
                reglages(self.env(FILES_S3_ENDPOINT=adresse), LIRE)
            self.assertIn("ImproperlyConfigured: FILES_S3_ENDPOINT", str(e.exception), adresse)
            self.assertNotIn("secret-de-test", str(e.exception))

    def test_variable_manquante(self):
        with self.assertRaises(AssertionError) as e:
            reglages(self.env(FILES_S3_SECRET_ACCESS_KEY=""), LIRE)
        self.assertIn("FILES_S3_SECRET_ACCESS_KEY", str(e.exception))

    def test_version_tout_en_un(self):
        r = reglages(self.env(PROBANT_ALL_IN_ONE="1"), LIRE)
        self.assertEqual((r["s3"], r["stockage"]), (None, "espaces.stockage.StockageEspace"))

"""Fichiers déposés dans un stockage S3 pendant un test (``espaces.stockage.StockageS3Espace``) : faux service local
(``faux_s3.FauxS3``, signature et empreinte vérifiées, aucun réseau), réglage ``STOCKAGE_S3`` et stockage par défaut
remplacés, proxy ignoré. ``AvecS3`` : à mettre AVANT la classe de base du test (``class T(AvecS3, Base)``)."""
import os
from unittest import mock

from django.conf import settings
from django.test import override_settings

from .faux_s3 import ID, SECRET, FauxS3

SANS_PROXY = {k: "" for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")}


def reglage(faux, prefixe="probant"):
    return {"adresse": faux.adresse, "region": "", "compartiment": faux.compartiment, "prefixe": prefixe, "style": "path",
            "identifiant": ID, "secret": SECRET, "delai": 5, "essais": 2, "pause": 0.01}


def demarrer_s3(test, prefixe="probant"):
    """Faux service démarré et branché pour la durée du test ``test`` ; renvoie le faux service."""
    faux = FauxS3(compartiment="fichiers")
    test.addCleanup(faux.fermer)
    for r in (mock.patch.dict(os.environ, SANS_PROXY),
              override_settings(STOCKAGE_S3=reglage(faux, prefixe), COPIE_EXTERNE_LOCAL=True,
                                STORAGES={**settings.STORAGES, "default": {"BACKEND": "espaces.stockage.StockageS3Espace"}})):
        r.start() if hasattr(r, "start") else r.enable()
        test.addCleanup(r.stop if hasattr(r, "stop") else r.disable)
    return faux


class AvecS3:
    def setUp(self):
        self.s3 = demarrer_s3(self)
        super().setUp()

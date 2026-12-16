"""« Voir en tant que » : un administrateur voit l'outil exactement comme une autre personne de son espace, sans rien
pouvoir changer (Administration › Comptes, fiche du compte ; docs/guides/administrator.md).

Règles :
- Qui : un administrateur actif de l'espace courant ; cible : un autre compte actif de cet espace (copie active et compte
  du registre commun actif). Jamais de quoi voir plus que soi-même : un gestionnaire des espaces ne se voit qu'entre
  gestionnaires, un superutilisateur qu'entre superutilisateurs (``motif_refus_cible``).
- Ce qui est montré : ``request.user`` devient la personne vue (menus, pages, périmètre, rôles en lecture seule…), après
  tous les contrôles de la connexion (mot de passe provisoire, règle de connexion, accès à l'espace), qui restent ceux de
  l'administrateur ; ``espaces.contexte.acteur`` reste son numéro. La langue de l'interface reste la sienne (choisie
  avant, par ``LangueMiddleware``).
- Lecture seule stricte, en deux barrières : (1) tout envoi (POST…) est refusé sauf les lectures de ``LECTURES_PAR_ENVOI``
  et la fin de la vue ; Mon compte, les assistants (jetons) et le mode expert sont refusés ; (2) pendant la requête,
  toute instruction SQL qui écrit, dans n'importe quelle base (aussi celle d'un espace déclaré en cours de route), est
  refusée (``EcritureRefusee``, page 403) : aucune trace ne peut être attribuée à la personne vue (dernière connexion,
  historique des connexions, vues, préférences…). Cette garde ne vaut que pour le FIL DE LA REQUÊTE : pendant une vue
  (``en_vue``), aucun fil de fond n'est lancé (imports et exports : ``demarrer_fil``), et les écritures « d'affichage »
  des pages (tâche marquée vue, entretien des tâches, fichier d'export retiré, date de téléchargement) ne se font pas.
- « Revenir à mon compte » (et toute fin de vue) renouvelle la clé de la session : une requête lente de la vue ne peut
  plus réenregistrer l'ancienne session avec la vue.
- Les clés de session de l'outil (campagne choisie, filtres…) sont propres à la vue (préfixe « vue: ») et effacées à la
  fin : la vue part de zéro, comme une nouvelle session de la personne, et ne laisse rien dans celle de l'administrateur.
- La vue est relue à chaque requête : elle s'arrête si l'administrateur n'est plus administrateur actif, si la personne
  n'est plus un compte actif de l'espace (``VueEnTantQueMiddleware``), à un changement d'espace, même vers un espace sans
  accès (``FinDeVueMiddleware``, avant la page « pas d'accès »), et à la déconnexion (fin de session : la clé disparaît
  avec elle). Une ligne d'historique au début et à la fin (« vue_en_tant_que », « fin_vue_en_tant_que »).
"""
import contextvars
import datetime
import logging
import re
from contextlib import ExitStack

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import connections, transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import Resolver404, resolve, reverse
from django.views.decorators.http import require_POST

from espaces import contexte as ESP
from espaces.session import SessionEspace
from parametres.libelles import libelle

journal = logging.getLogger("collecte.vue_en_tant_que")

CLE = "_vue_en_tant_que"  # commune à tous les espaces (« _ ») : {"espace", "admin", "cible"}
PREFIXE = "vue:"  # clés de session de l'outil pendant la vue

# envois permis pendant la vue : ils ne font que lire (et la garde SQL le vérifie) ; tout autre envoi est refusé
LECTURES_PAR_ENVOI = {"visu_donnees", "visu_excel", "echanges_resume"}
# pages refusées pendant la vue, quel que soit le rôle de la personne : ce qui lui est propre (mot de passe, jetons)
PAGES_REFUSEES = {("collecte", "mon_compte")}
ESPACES_DE_NOMS_REFUSES = {"admin", "serveur_mcp"}
# adresses traitées pour l'administrateur lui-même, sans changer de personne : fin de la vue, déconnexion (la vue
# s'arrête d'abord), langue de l'interface (la sienne), connexion
POUR_L_ADMINISTRATEUR = {("collecte", "vue_en_tant_que_fin"), ("", "logout"), ("", "login"), ("", "langue"),
                         ("", "entreprise_debut"), ("", "entreprise_retour")}  # (espace de noms, nom de l'adresse)

ECRITURE_SQL = re.compile(r"^\s*(INSERT|UPDATE|DELETE|REPLACE|UPSERT|MERGE|CREATE|DROP|ALTER|TRUNCATE)\b", re.IGNORECASE)


_vue = contextvars.ContextVar("vue_en_tant_que", default=False)  # vrai pendant la requête d'une vue (ce fil seulement)


def en_vue():
    """Vrai pendant une requête d'une vue « en tant que » (fil de la requête). Les écritures « d'affichage » (tâche vue,
    entretien des tâches de fond, fichier retiré) ne se font pas, et aucun fil de fond n'est lancé : la garde SQL ne
    couvre que le fil de la requête (``demarrer_fil`` des imports et des exports le vérifie)."""
    return _vue.get()


class EcritureRefusee(PermissionDenied):
    """Instruction SQL qui écrit pendant une vue « en tant que » : refusée (page 403), rien n'est écrit."""


# ---------------------------------------------------------------- règles
def motif_refus_cible(admin, cible):
    """Motif du refus de voir l'outil en tant que ``cible``, ou « » si c'est permis à ``admin``."""
    from espaces import comptes as EC
    from espaces.models import Compte

    if admin is None or not admin.is_authenticated or not admin.is_active or not admin.est_admin:
        return libelle("saisie.erreur.reserve_admin")
    if cible is None or not cible.pk:
        return libelle("cadre.vue.refus.inconnu")
    if cible.pk == admin.pk:
        return libelle("cadre.vue.refus.soi")
    if not cible.is_active or not Compte.objects.filter(pk=cible.pk, actif=True).exists():
        return libelle("cadre.vue.refus.inactif", nom=cible)
    # jamais plus que soi-même : réglages de toute l'installation, mode expert
    if (cible.is_superuser and not admin.is_superuser) or (EC.est_gestionnaire(cible) and not EC.est_gestionnaire(admin)):
        return libelle("cadre.vue.refus.plus_de_droits", nom=cible)
    return ""


def en_cours(request):
    """{"admin", "cible"} de la vue de cette requête (posé par le middleware), ou None."""
    return getattr(request, "vue_en_tant_que", None)


# ---------------------------------------------------------------- session
def _brute(session):
    while isinstance(session, SessionEspace):
        session = object.__getattribute__(session, "_s")
    return session


class SessionVue(SessionEspace):
    """Clés de l'outil propres à la vue (« vue: » devant, après celui de l'espace) ; « _… » et la langue restent communes."""

    def __init__(self, session):
        object.__setattr__(self, "_s", session)
        object.__setattr__(self, "_p", PREFIXE)


def _effacer_cles_vue(session):
    brute = _brute(session)
    motif = re.compile(rf"^(espace:[^:]+:)?{re.escape(PREFIXE)}")
    for k in [k for k in list(brute.keys()) if motif.match(k)]:
        del brute[k]


# ---------------------------------------------------------------- journal
def _noter(debut, admin_pk, cible_pk):
    """Ligne d'historique : l'administrateur a commencé (``debut``) ou arrêté de voir l'outil en tant que la personne."""
    from referentiel.models import Utilisateur

    from .models import Journal

    auteur = Utilisateur.objects.filter(pk=admin_pk).first()
    cible = Utilisateur.objects.filter(pk=cible_pk).first() or Utilisateur(pk=cible_pk)
    Journal.ecrire(auteur, "vue_en_tant_que" if debut else "fin_vue_en_tant_que", cible)


def _terminer(request, donnees, message=None):
    """Arrête la vue : clé et clés de session de la vue effacées, ligne d'historique dans l'espace de la vue."""
    session = request.session
    brute = _brute(session)
    brute.pop(CLE, None)
    _effacer_cles_vue(session)
    # nouvelle clé de session : une requête lente de la vue, partie avant la fin, ne peut plus réenregistrer l'ancienne
    # session (et la vue avec elle) ; Django la refuse (« session supprimée pendant la requête »)
    if getattr(brute, "session_key", None):
        brute.cycle_key()
    if not isinstance(donnees, dict):
        return
    try:
        espace = donnees.get("espace") or ESP.PRINCIPAL
        if espace == ESP.code_courant():
            _noter(False, donnees.get("admin"), donnees.get("cible"))
        else:  # changement d'espace : la ligne va dans l'espace de la vue
            with ESP.activer(espace), ESP.acteur(donnees.get("admin")):
                _noter(False, donnees.get("admin"), donnees.get("cible"))
    except Exception:  # espace fermé entre-temps, base indisponible : la vue s'arrête quand même
        journal.warning("Fin de la vue « en tant que » non notée à l'historique.", exc_info=True)
    if message:
        messages.info(request, message)


class FinDeVueMiddleware:
    """Juste après l'authentification, avant la page « pas d'accès » d'un espace : la vue s'arrête à un changement
    d'espace (même vers un espace où l'administrateur n'a pas accès), quand plus personne n'est connecté, ou quand une
    autre personne s'est connectée dans la session. Le message est montré par ``VueEnTantQueMiddleware`` (après les
    messages de Django)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        session = getattr(request, "session", None)
        donnees = _brute(session).get(CLE) if session is not None else None
        if donnees is not None and not request.path.startswith(("/static/", "/media/")):
            u = getattr(request, "user", None)
            if not isinstance(donnees, dict) or u is None or not u.is_authenticated:
                _terminer(request, donnees if isinstance(donnees, dict) else None)
            elif donnees.get("admin") != u.pk:
                _terminer(request, None)  # autre personne connectée dans cette session : rien à noter pour elle
            elif donnees.get("espace") != ESP.code_courant():
                _terminer(request, donnees)
                request.vue_terminee = libelle("cadre.vue.terminee_espace")
        return self.get_response(request)


# ---------------------------------------------------------------- garde des écritures
def _garde_ecriture(execute, sql, params, many, context):
    if ECRITURE_SQL.match(str(sql)):
        raise EcritureRefusee(libelle("cadre.vue.refus.ecriture"))
    return execute(sql, params, many, context)


class VueEnTantQueMiddleware:
    """Après les contrôles de la connexion et avant ``LectureSeuleMiddleware`` (qui s'applique alors à la personne vue)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(request, "vue_terminee", None):  # arrêtée par ``FinDeVueMiddleware`` (changement d'espace)
            messages.info(request, request.vue_terminee)
        session = getattr(request, "session", None)
        if session is None or request.path.startswith(("/static/", "/media/")):
            return self.get_response(request)
        donnees = _brute(session).get(CLE)
        u = getattr(request, "user", None)
        if donnees is None or u is None or not u.is_authenticated:
            return self.get_response(request)
        try:
            r = resolve(request.path_info)
            namespace, nom = r.namespace, r.url_name or ""
        except Resolver404:
            namespace, nom = "", ""
        cible = self._cible(request, u, donnees)
        if cible is None:
            return self.get_response(request)
        if (namespace, nom) == ("", "logout"):
            _terminer(request, donnees)
            return self.get_response(request)
        if (namespace, nom) in POUR_L_ADMINISTRATEUR:
            return self.get_response(request)
        # la personne vue
        request.vue_en_tant_que = {"admin": u, "cible": cible}
        request.user = cible
        request.session = SessionVue(session)
        if namespace in ESPACES_DE_NOMS_REFUSES or (namespace, nom) in PAGES_REFUSEES:
            raise PermissionDenied(libelle("cadre.vue.refus.page"))
        if request.method not in ("GET", "HEAD", "OPTIONS") and not (namespace == "collecte" and nom in LECTURES_PAR_ENVOI):
            raise PermissionDenied(libelle("cadre.vue.refus.ecriture"))
        # garde sur toute la requête (la page, puis ce qui l'entoure, page d'erreur comprise), sur chaque base connue et
        # sur celle d'un espace déclaré en cours de route (``ESP.a_chaque_base``) ; fil de la requête seulement
        with ExitStack() as pile:
            gardees = set()

            def garder(alias):
                if alias not in gardees:
                    gardees.add(alias)
                    pile.enter_context(connections[alias].execute_wrapper(_garde_ecriture))

            for alias in list(connections.settings):
                garder(alias)
            pile.enter_context(ESP.a_chaque_base(garder))
            jeton = _vue.set(True)
            pile.callback(_vue.reset, jeton)
            return self.get_response(request)

    def process_view(self, request, vue, args, kwargs):
        """La page de la vue (sous la garde posée par ``__call__``) dans une transaction toujours annulée (base de
        l'espace et registre commun) : une écriture refusée laisse la base telle quelle, et la page 403 s'affiche hors
        de cette transaction. Une réponse à rendre plus tard (``TemplateResponse``) est rendue ici."""
        if en_cours(request) is None:
            return None
        bases = list(dict.fromkeys([ESP.alias_courant(), ESP.COMMUN]))
        try:
            with ExitStack() as pile:
                for alias in bases:
                    pile.enter_context(transaction.atomic(using=alias))
                reponse = vue(request, *args, **kwargs)
                if callable(getattr(reponse, "render", None)) and not getattr(reponse, "is_rendered", True):
                    reponse = reponse.render()
                for alias in bases:
                    transaction.set_rollback(True, using=alias)
        except EcritureRefusee as x:
            raise PermissionDenied(str(x)) from None
        return reponse

    @staticmethod
    def _cible(request, admin, donnees):
        """La personne vue si la vue tient encore (relue à chaque requête), sinon None (vue arrêtée, avec un message)."""
        from referentiel.models import Utilisateur

        if not isinstance(donnees, dict) or donnees.get("admin") != admin.pk or donnees.get("espace") != ESP.code_courant():
            _terminer(request, None)  # déjà traité par ``FinDeVueMiddleware`` ; par prudence
            return None
        cible = Utilisateur.objects.filter(pk=donnees.get("cible")).first()
        motif = motif_refus_cible(admin, cible)
        if motif:
            _terminer(request, donnees, libelle("cadre.vue.terminee", motif=motif))
            return None
        cible.vue_par = admin  # repère pour qui voudrait savoir (jamais un droit)
        return cible


def contexte(request):
    """Gabarits : ``vue_en_tant_que`` ({"admin", "cible"}) pendant une vue."""
    return {"vue_en_tant_que": en_cours(request)}


# ---------------------------------------------------------------- pages
@login_required
@require_POST
def commencer(request, user_id):
    """Administration › Comptes › fiche : « Voir en tant que ». Ligne d'historique, puis l'accueil de la personne."""
    from referentiel.models import Utilisateur

    from .vues_communes import exiger_admin

    exiger_admin(request)
    cible = get_object_or_404(Utilisateur, pk=user_id)
    motif = motif_refus_cible(request.user, cible)
    if motif:
        messages.error(request, motif)
        return redirect("collecte:admin_compte", user_id)
    session = request.session
    _effacer_cles_vue(session)
    _brute(session)[CLE] = {"espace": ESP.code_courant(), "admin": request.user.pk, "cible": cible.pk,
                            "debut": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    _noter(True, request.user.pk, cible.pk)
    return redirect("collecte:accueil")


@login_required
@require_POST
def terminer(request):
    """« Revenir à mon compte » : la vue s'arrête, retour à la fiche de la personne vue."""
    donnees = _brute(request.session).get(CLE)
    if not isinstance(donnees, dict):
        return redirect("collecte:accueil")
    _terminer(request, donnees)
    if request.user.est_admin and donnees.get("cible"):
        return redirect(reverse("collecte:admin_compte", args=[donnees["cible"]]))
    return redirect("collecte:accueil")

# Import optionnel de Flask-Mail
try:
    from flask_mail import Mail, Message as MailMessage
except ImportError:
    Mail = None
    MailMessage = None

if Mail:
    class MailAvecAdressesBloquees(Mail):
        """Retire les adresses de MAIL_ADRESSES_BLOQUEES de tout courriel avant envoi ; ignore le courriel s'il n'a plus de destinataire."""

        def send(self, message):
            bloquees = {a.lower() for a in current_app.config.get("MAIL_ADRESSES_BLOQUEES", [])}
            if bloquees:
                message.recipients = [a for a in message.recipients if a.lower() not in bloquees]
                message.cc = [a for a in message.cc if a.lower() not in bloquees]
                message.bcc = [a for a in message.bcc if a.lower() not in bloquees]
                if not (message.recipients or message.cc or message.bcc):
                    current_app.logger.info("[MAIL] Courriel ignoré : destinataires bloqués")
                    return
            return super().send(message)
# Import optionnel de Flask-Talisman
try:
    from flask_talisman import Talisman
except ImportError:
    Talisman = None
import sys

print("=" * 70)
print("🚀 DÉMARRAGE APP.PY")
print("=" * 70)
print("PYTHON EXE:", sys.executable)
print("PYTHON VERSION:", sys.version)

from sqlalchemy import and_, or_
from sqlalchemy.orm import joinedload, load_only, Session as SASession
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Tuple
import random
import functools
import os
import logging
from logging.handlers import RotatingFileHandler
import unicodedata
import re
import socket
import time
import threading

# Timeout global pour les connexions réseau (SMTP, etc.)
# Évite les crashs worker gunicorn quand le serveur mail ne répond pas
socket.setdefaulttimeout(15)

print("✓ Imports standards OK")

import uuid
import secrets
import hashlib
import base64
import io
import html
import json
import requests  # Pour l'API de géolocalisation
import pyotp
import qrcode

# Import global de boto3 pour éviter NameError
try:
    import boto3
except ImportError:
    boto3 = None

# Import optionnel de Flask-Compress
try:
    from flask_compress import Compress
except ImportError:
    Compress = None

print("✓ Imports optionnels OK (boto3, Compress)")

# Charger les variables d'environnement du fichier .env
from dotenv import load_dotenv
load_dotenv()

print("✓ Dotenv chargé")

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    send_from_directory,
    current_app,
    abort,
    jsonify
)

print("✓ Flask importé")

from config import Config
from models import db
from models.models import (
    User, Show, PageVisit, VisitorLog, VisitorDailyStat, Review, Conversation, Message, ShowView,
    Notification, PresignedUrlCache, Adhesion, AppareilConfiance, DemandeDevis, FORMULES_ABONNEMENT,
    FORMULE_ABO_DEFAUT, FORMULE_ABO_AVEC_TELEPHONE, FORMULE_ABO_SANS_TELEPHONE,
)
from seo_cities import FRENCH_CITIES, get_city_by_slug, get_all_city_slugs, get_neighbor_cities, get_city_seo_data, get_category_seo_data
from seo_departments import FRENCH_DEPARTMENTS, get_department_by_slug, get_all_department_slugs

# Imports refactorisés — utils/
from utils.files import (
    ALLOWED_EXTENSIONS, ALLOWED_MIMETYPES, allowed_file,
    secure_upload_filename, validate_file_size, optimize_image_to_webp,
    delete_file_s3, upload_file_to_s3, upload_file_local,
    generate_thumbnail,
)
from utils.security import (
    current_user, login_required, admin_required,
    generate_password as _generate_password,
    is_suspicious_request as _is_suspicious_request,
    is_bot_visitor as _is_bot_visitor_standalone,
    fix_mojibake,
)
from utils.search import normalize_search_text, generate_search_patterns
from utils.seo import SEO_CATEGORIES, optimize_title_seo, company_slug, company_id_from_slug, show_slug, show_id_from_slug
from utils.animations import animations_visibles_demandeurs, autre_secteur, contains_animation, fiche_reprise_depuis, reprise_depuis, sector_of, MSG_DEMANDE_MIXTE, MSG_FICHE_MIXTE
from constants import SPECIALITES, ANIMATIONS, ANIMATIONS_DOSSIERS_PETIT_BUDGET, ANIMATIONS_MENTIONS_PRIX, BUDGETS_ANIMATION, BUDGETS_SPECTACLE, EVENEMENTS, LIEUX, LIEUX_ORGANISATEUR, REGIONS_FRANCE, REGIONS_VOISINES, PUBLICS, PUBLIC_CIBLE_CATEGORIES, PUBLIC_CIBLE_ORGANISATEUR, PUBLIC_CIBLE_ADMIN, PUBLIC_CIBLE_INCOMPATIBLES, PUBLIC_CIBLE_CODES_VALIDES, LABELS_QUALITE, LABELS_QUALITE_CODES, LABELS_QUALITE_NEUTRES, LABELS_QUALITE_LABELS, LABELS_QUALITE_DESCRIPTIONS, MASQUER_COORDONNEES_DIRECTES, MAX_DESCRIPTION_WORDS, normalize_lieux_csv

print("✓ Config, models et utils importés")

LIMITE_CARTES_ABONNE = 10
LIMITE_CARTES_NON_ABONNE = 6

def _limite_cartes_compagnie(user) -> int:
    """Nombre maximal de cartes pour un compte compagnie, selon son abonnement."""
    abonne = bool(user.is_subscribed) and (user.subscribed_until is None or user.subscribed_until > datetime.utcnow())
    return LIMITE_CARTES_ABONNE if abonne else LIMITE_CARTES_NON_ABONNE

# -----------------------------------------------------
# Logging
# -----------------------------------------------------
def configure_logging(app: Flask) -> None:
    """Configure le système de logging pour l'application"""
    # Créer le dossier logs s'il n'existe pas
    log_dir = Path("logs")
    log_dir.mkdir(exist_ok=True)
    
    # Niveau de log selon l'environnement
    if os.environ.get("FLASK_ENV") == "production":
        log_level = logging.INFO
    else:
        log_level = logging.DEBUG
    
    app.logger.setLevel(log_level)
    
    # Handler pour fichier (rotation automatique)
    file_handler = RotatingFileHandler(
        log_dir / "flask-spectacles.log",
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=10
    )
    file_handler.setLevel(log_level)
    
    # Format des logs
    formatter = logging.Formatter(
        '[%(asctime)s] %(levelname)s in %(module)s: %(message)s'
    )
    file_handler.setFormatter(formatter)
    
    # Handler pour console
    console_handler = logging.StreamHandler()
    console_handler.setLevel(log_level)
    console_handler.setFormatter(formatter)
    
    # Ajouter les handlers
    app.logger.addHandler(file_handler)
    app.logger.addHandler(console_handler)
    
    app.logger.info("Système de logging initialisé")

# -----------------------------------------------------
# Factory
# -----------------------------------------------------
def _validate_production_config(app: Flask) -> None:
    """Validate critical environment variables in production."""
    import os
    is_production = os.environ.get("FLASK_ENV") == "production"
    
    warnings = []
    errors = []
    
    # Critical: SECRET_KEY must not be the default (TOUJOURS)
    secret_key = app.config.get("SECRET_KEY")
    if not secret_key or secret_key == "dev-secret-key":
        if is_production:
            errors.append("SECRET_KEY is not set or using default value. Set it in environment variables!")
        else:
            warnings.append("SECRET_KEY using default value. Set SECRET_KEY in .env for security.")
    
    # Critical: ADMIN_PASSWORD must be set
    admin_pwd = app.config.get("ADMIN_PASSWORD")
    if not admin_pwd:
        if is_production:
            errors.append("ADMIN_PASSWORD is not set. Set it in environment variables!")
        else:
            warnings.append("ADMIN_PASSWORD not set. Define ADMIN_PASSWORD in .env file.")
    
    # Critical: Database should be PostgreSQL in production
    if is_production:
        db_uri = app.config.get("SQLALCHEMY_DATABASE_URI", "")
        if "sqlite" in db_uri.lower():
            errors.append("DATABASE_URL not set. Using ephemeral SQLite! Set DATABASE_URL in Render.")
    
    # Warning: Admin credentials using defaults
    if app.config.get("ADMIN_USERNAME") == "admin":
        warnings.append("ADMIN_USERNAME using default 'admin'. Consider setting a custom value.")
    
    # Warning: S3 not fully configured
    s3_vars = ["S3_BUCKET", "S3_KEY", "S3_SECRET", "S3_REGION"]
    missing_s3 = [v for v in s3_vars if not app.config.get(v)]
    if missing_s3:
        warnings.append(f"S3 not fully configured (missing: {', '.join(missing_s3)}). Uploads will use local disk (ephemeral!).")
    
    # Log warnings
    for w in warnings:
        app.logger.warning(f"[CONFIG] ⚠️  {w}")
    
    # Log errors and optionally fail
    for e in errors:
        app.logger.error(f"[CONFIG] ❌ {e}")
    
    if errors:
        app.logger.error("[CONFIG] ❌ CRITICAL CONFIGURATION ERRORS DETECTED. App may not work correctly!")


def _turnstile_verifie(secret: str, token: str, ip: str | None) -> bool:
    """Valide un jeton Cloudflare Turnstile auprès de l'API siteverify (échec = refus)."""
    if not token:
        return False
    try:
        reponse = requests.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={"secret": secret, "response": token, "remoteip": ip or ""},
            timeout=5,
        )
        return bool(reponse.json().get("success"))
    except (requests.RequestException, ValueError) as e:
        print("[TURNSTILE] Vérification impossible:", e)
        return False


def _user_is_edition_libre_only(user) -> bool:
    """Verrou « édition libre » désactivé : les compagnies en accès libre
    accèdent désormais aux appels d'offres comme les autres, et voient les
    liens correspondants dans le menu. Retourne donc toujours False.
    (Restaurer l'ancienne logique basée sur le label « edition_libre » pour
    réactiver le blocage.)
    """
    return False


def _user_offres_bloquees(user) -> bool:
    """Vrai si l'admin a explicitement bloqué l'accès aux appels d'offres pour
    ce compte (interrupteur sur /admin/users). Utilisé pour verrouiller
    certaines compagnies « Édition libre » au cas par cas.
    Les admins et les non-connectés ne sont jamais bloqués ici.
    """
    if not user or getattr(user, "is_admin", False):
        return False
    return bool(getattr(user, "bloque_appels_offres", False))


# ---------------------------------------------------------------------------
# Cache d'URLs S3 presigned STABLES → chargement instantané des images
# ---------------------------------------------------------------------------
# Une URL presigned régénérée à chaque affichage change de signature, donc le
# navigateur re-télécharge l'image au lieu de la garder en cache. Ici on
# réutilise la MÊME URL pendant plusieurs jours (cache partagé entre requêtes)
# et on force un Cache-Control long via ResponseCacheControl. On reste 100% en
# mode presigned (bucket privé) : impossible de casser l'affichage.
_PRESIGNED_URL_CACHE = {}                 # clé S3 -> (url, expires_at_epoch)
_PRESIGNED_URL_LOCK = threading.Lock()
_PRESIGNED_TTL = 7 * 24 * 3600            # 7 jours = durée max d'une URL SigV4
_PRESIGNED_REFRESH_BEFORE = 24 * 3600     # régénère quand il reste < 1 jour
_PRESIGNED_CACHE_CONTROL = "public, max-age=31536000, immutable"


def _presigned_db_get(key):
    """Lit une URL presigned persistée en base. Retourne (url, expires_at) ou None.
    Session isolée + erreurs silencieuses : ne casse jamais l'affichage des images."""
    try:
        with SASession(db.engine) as s:
            row = s.get(PresignedUrlCache, key)
            if row:
                return (row.url, row.expires_at)
    except Exception:
        pass
    return None


def _presigned_db_set(key, url, expires_at):
    """Persiste une URL presigned en base (upsert) via une session isolée.
    N'affecte pas la session de la requête en cours ; erreurs silencieuses."""
    try:
        with SASession(db.engine) as s:
            row = s.get(PresignedUrlCache, key)
            if row:
                row.url = url
                row.expires_at = expires_at
            else:
                s.add(PresignedUrlCache(s3_key=key, url=url, expires_at=expires_at))
            s.commit()
    except Exception:
        pass


def _cached_presigned_url(client, bucket, key):
    """Renvoie une URL presigned STABLE (mise en cache mémoire + base) pour une clé S3.

    La même URL est retournée à toutes les requêtes tant qu'elle reste valide,
    ce qui permet la mise en cache navigateur (images instantanées). Les noms de
    fichiers étant des UUID, chaque clé est immuable → Cache-Control immutable OK.

    Le cache base (L2) garde l'URL stable entre les redéploiements, le recyclage
    des workers gunicorn (max_requests) et les différents workers ; sans lui,
    l'URL changerait à chaque restart et le navigateur re-téléchargerait l'image.
    """
    now = time.time()
    # L1 : cache mémoire (le plus rapide, propre à chaque worker)
    cached = _PRESIGNED_URL_CACHE.get(key)
    if cached and cached[1] - _PRESIGNED_REFRESH_BEFORE > now:
        return cached[0]

    # L2 : cache base de données (survit aux redéploiements et au recyclage worker)
    row = _presigned_db_get(key)
    if row and row[1] - _PRESIGNED_REFRESH_BEFORE > now:
        with _PRESIGNED_URL_LOCK:
            _PRESIGNED_URL_CACHE[key] = row  # réchauffe le L1
        return row[0]

    # Génération d'une nouvelle URL (uniquement si aucune URL valide en cache)
    url = client.generate_presigned_url(
        'get_object',
        Params={
            'Bucket': bucket,
            'Key': key,
            'ResponseCacheControl': _PRESIGNED_CACHE_CONTROL,
        },
        ExpiresIn=_PRESIGNED_TTL,
    )
    expires_at = now + _PRESIGNED_TTL
    with _PRESIGNED_URL_LOCK:
        _PRESIGNED_URL_CACHE[key] = (url, expires_at)
    _presigned_db_set(key, url, expires_at)
    return url


def create_app() -> Flask:
    print("\n📦 Entrée dans create_app()")
    
    app = Flask(__name__, instance_relative_config=True)
    
    print("✓ Instance Flask créée")

    app.config.from_object(Config)
    import os
    
    # Validate production configuration
    _validate_production_config(app)
    
    app.logger.info("ENV UPLOAD_DIR=%s", os.environ.get("UPLOAD_DIR"))
    app.logger.info("ENV UPLOAD_FOLDER=%s", os.environ.get("UPLOAD_FOLDER"))
    app.logger.info("CONFIG UPLOAD_FOLDER=%s", app.config.get("UPLOAD_FOLDER"))
    app.logger.info("UPLOAD_FOLDER exists? %s", os.path.isdir(app.config.get("UPLOAD_FOLDER", "")))

    # Dossiers nécessaires
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    
    # === LOGGING ===
    configure_logging(app)
    
    # === COMPRESSION ===
    if Compress:
        Compress(app)
        app.logger.info("Compression Gzip activée")

    # DB
    db.init_app(app)

    # === MIGRATION AUTOMATIQUE DES COLONNES MANQUANTES ===
    # Note: Cette migration est désactivée au démarrage pour éviter de bloquer
    # le lancement si la DB n'est pas encore prête. À exécuter manuellement si nécessaire.
    # with app.app_context():
    #     try:
    #         # Vérifier et ajouter les colonnes manquantes pour les photos multiples
    #         columns_to_add = [
    #             ("file_name2", "VARCHAR(255)"),
    #             ("file_mimetype2", "VARCHAR(100)"),
    #             ("file_name3", "VARCHAR(255)"),
    #             ("file_mimetype3", "VARCHAR(100)"),
    #         ]
    #         
    #         for col_name, col_type in columns_to_add:
    #             try:
    #                 # Vérifier si la colonne existe
    #                 db.session.execute(db.text(f"SELECT {col_name} FROM shows LIMIT 1"))
    #             except Exception:
    #                 # La colonne n'existe pas, l'ajouter
    #                 try:
    #                     db.session.rollback()
    #                     db.session.execute(db.text(f"ALTER TABLE shows ADD COLUMN {col_name} {col_type}"))
    #                     db.session.commit()
    #                     app.logger.info(f"Colonne {col_name} ajoutée à la table shows")
    #                 except Exception as e:
    #                     db.session.rollback()
    #                     app.logger.warning(f"Impossible d'ajouter la colonne {col_name}: {e}")
    #     except Exception as e:
    #         app.logger.warning(f"Migration automatique échouée: {e}")

    # === SÉCURITÉ ===
    
    # 1. Protection CSRF (Flask-WTF)
    try:
        from flask_wtf.csrf import CSRFProtect
        csrf = CSRFProtect(app)
        app.csrf = csrf  # type: ignore
        app.logger.info("Protection CSRF activée")
    except Exception as e:
        app.logger.warning(f"Protection CSRF non activée: {e}")
        app.csrf = None  # type: ignore
    
    # 2. Rate Limiting (protection contre attaques brute force)
    # Derrière le proxy Render, remote_addr est l'IP du proxy : on prend l'IP cliente
    # (dernière entrée de X-Forwarded-For ajoutée par le proxy), sinon toutes les limites seraient partagées.
    def _client_ip():
        xff = request.headers.get("X-Forwarded-For", "")
        if xff:
            return xff.split(",")[-1].strip()
        return request.remote_addr or "inconnu"

    try:
        from flask_limiter import Limiter
        
        # Limites plus raisonnables et différentes selon l'environnement
        is_production = os.environ.get("FLASK_ENV") == "production"
        
        if is_production:
            # En production : limites strictes
            default_limits = ["10000 per day", "500 per hour", "100 per minute"]
        else:
            # En développement : limites très souples
            default_limits = ["100000 per day", "10000 per hour", "1000 per minute"]
        
        limiter = Limiter(
            app=app,
            key_func=_client_ip,
            default_limits=default_limits,
            storage_uri="memory://",
            strategy="moving-window"  # Plus précis que fixed-window
        )
        app.limiter = limiter  # type: ignore
        app.logger.info(f"Rate limiting activé: {', '.join(default_limits)}")
    except Exception as e:
        app.logger.warning(f"Rate limiting non activé: {e}")
        app.limiter = None  # type: ignore
    

    # 3. Headers de sécurité (HTTPS, XSS, etc.)
    if Talisman and os.environ.get("FLASK_ENV") == "production":
        Talisman(
            app,
            force_https=True,
            strict_transport_security=True,
            content_security_policy={
                'default-src': "'self'",
                'img-src': ["'self'", "data:", "blob:", "https://cdn.jsdelivr.net"],
                'style-src': ["'self'", "'unsafe-inline'", "https://cdn.jsdelivr.net"],
                'script-src': ["'self'", "'unsafe-inline'", "https://cdn.jsdelivr.net"],
                'font-src': ["'self'", "https://cdn.jsdelivr.net", "data:"],
                # jsdelivr requis : TinyMCE telecharge en fetch() ses skins / packs de langue
                'connect-src': ["'self'", "https://geo.api.gouv.fr", "https://cdn.jsdelivr.net"],
                # iframe interne de l'editeur TinyMCE (about:blank / blob:)
                'frame-src': ["'self'", "blob:"],
                'worker-src': ["'self'", "blob:"],
            },
        )
    
    # 4. Configuration cookies de session (sécurité)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.permanent_session_lifetime = _DUREE_SESSION
    if os.environ.get("FLASK_ENV") == "production":
        app.config["SESSION_COOKIE_SECURE"] = True  # HTTPS uniquement

    # Fichiers statiques revalidés à chaque chargement : un JS modifié n'est plus servi depuis le cache du navigateur
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    
    # Fonction de détection des robots/crawlers
    def is_bot_visitor(user_agent: str, isp: str = None) -> bool:
        """Détecte si un visiteur est un robot/crawler basé sur le User-Agent et l'ISP
        
        Retourne True si c'est un robot, False sinon.
        
        Amélioration v3 : LISTE BLANCHE (whitelist) - Plus restrictif mais infaillible
        Seuls les FAI français résidentiels sont considérés humains
        """
        if not user_agent:
            return False
        
        user_agent_lower = user_agent.lower()
        
        # Liste des patterns de robots connus dans User-Agent
        bot_patterns = [
            'bot', 'crawler', 'spider', 'scraper', 'slurp', 'mediapartners',
            'googlebot', 'bingbot', 'yandexbot', 'baiduspider', 'facebookexternalhit',
            'twitterbot', 'linkedinbot', 'whatsapp', 'telegrambot', 'discordbot',
            'slackbot', 'pinterestbot', 'applebot', 'duckduckbot', 'ahrefsbot',
            'semrushbot', 'mj12bot', 'dotbot', 'rogerbot', 'exabot', 'sogou', 
            'archive.org', 'wget', 'curl', 'python-requests', 'java/', 'go-http',
            'phantom', 'headless', 'selenium', 'webdriver', 'prerender'
        ]
        
        # Vérifier si un pattern de bot est présent dans le User-Agent
        for pattern in bot_patterns:
            if pattern in user_agent_lower:
                return True
        
        # APPROCHE LISTE BLANCHE : Si pas d'ISP ou ISP inconnu = BOT
        if not isp or isp == 'N/A':
            return True  # Pas d'ISP identifié = suspect
        
        isp_lower = isp.lower()
        
        # Détection des IPs brutes (non résolues) → TOUJOURS des bots
        import re
        if re.match(r'^\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}$', isp.strip()):
            return True  # IP non résolue = bot/proxy/datacenter
        
        # LISTE BLANCHE : FAI français résidentiels UNIQUEMENT
        # Tout ce qui n'est PAS dans cette liste = BOT
        trusted_french_isps = [
            # Opérateurs principaux
            'orange',
            'proxad',  # Free
            'free sas',
            'free telecom',
            'sfr',
            'societe francaise du radiotelephone',
            'bouygues',
            'numericable',
            
            # Opérateurs secondaires français
            'la poste mobile',
            'transatel',
            'lycamobile',
            'nrj mobile',
            'coriolis',
            'completel',
            'neuf',
            'cegetel',
            'iliad',  # Maison-mère de Free
            'outremer telecom',
            
            # FAI régionaux français
            'alsatis',
            'auchan telecom',
            'adista',
            'netissime',
            'ielo',
            'k-net',
            
            # Internet satellite
            'space exploration technologies',  # Starlink
            'starlink'
        ]
        
        # Vérifier si l'ISP est dans la liste blanche
        for trusted_isp in trusted_french_isps:
            if trusted_isp in isp_lower:
                return False  # ISP français reconnu = HUMAIN
        
        # Si on arrive ici : ISP inconnu/étranger = BOT
        return True
    
    # Cache en mémoire pour la géolocalisation (évite les appels HTTP répétés)
    _geo_cache = {}  # {ip: {'data': {...}, 'timestamp': float}}
    _GEO_CACHE_TTL = 3600  # 1 heure de cache par IP
    _GEO_CACHE_MAX_SIZE = 5000  # Limite mémoire

    # Cache en mémoire pour les catégories/locations DISTINCT (catalogue)
    _catalogue_cache = {'categories': None, 'locations': None, 'timestamp': 0}
    _CATALOGUE_CACHE_TTL = 300  # 5 minutes

    # Fonction de géolocalisation IP (API gratuite ip-api.com) — AVEC CACHE
    def get_ip_geolocation(ip_address):
        """
        Récupère les informations géographiques d'une IP via l'API ip-api.com
        Retourne un dict avec city, region, country, isp
        Utilise un cache en mémoire pour éviter les appels répétés.
        """
        import time as _time

        # Vérifier le cache
        cached = _geo_cache.get(ip_address)
        if cached and (_time.time() - cached['timestamp']) < _GEO_CACHE_TTL:
            return cached['data']

        try:
            # API gratuite : 45 requêtes/minute sans clé
            response = requests.get(
                f"http://ip-api.com/json/{ip_address}",
                params={"fields": "city,regionName,country,isp,status"},
                timeout=2  # 2 secondes max
            )
            
            if response.status_code == 200:
                data = response.json()
                if data.get('status') == 'success':
                    result = {
                        'city': data.get('city', ''),
                        'region': data.get('regionName', ''),
                        'country': data.get('country', ''),
                        'isp': data.get('isp', '')
                    }
                    # Stocker en cache (avec nettoyage si trop gros)
                    if len(_geo_cache) >= _GEO_CACHE_MAX_SIZE:
                        _geo_cache.clear()
                    _geo_cache[ip_address] = {'data': result, 'timestamp': _time.time()}
                    return result
        except Exception as e:
            app.logger.warning(f"[GEO] Erreur géolocalisation pour {ip_address}: {e}")
        
        # En cas d'erreur, retourner des valeurs vides (et cacher pour éviter de re-tenter en boucle)
        fallback = {'city': None, 'region': None, 'country': None, 'isp': None}
        _geo_cache[ip_address] = {'data': fallback, 'timestamp': _time.time()}
        return fallback
    
    # 6. Tracking des visiteurs (anonymisé, conforme RGPD) — OPTIMISÉ
    @app.before_request
    def track_visitor():
        """Enregistre chaque visite de manière anonymisée (conforme RGPD)"""
        # Ne pas tracker les fichiers statiques, robots et pages admin
        if (request.path.startswith('/static/') or 
            request.path.startswith('/robots.txt') or 
            request.path.startswith('/admin') or
            request.path.startswith('/favicon')):
            return

        # Ne pas tracker les visites de l'admin connecte (evite de polluer les stats)
        try:
            uid = session.get('user_id')
            if uid:
                u = User.query.get(uid)
                if u and getattr(u, 'is_admin', False):
                    return
        except Exception:
            pass

        try:
            # Récupérer la vraie IP du visiteur (derrière proxy/load balancer)
            ip = None
            
            # 1. X-Forwarded-For (standard proxy/load balancer)
            forwarded_for = request.headers.get('X-Forwarded-For')
            if forwarded_for:
                ip = forwarded_for.split(',')[0].strip()
            
            # 2. X-Real-IP (utilisé par Nginx et certains proxies)
            if not ip or ip.startswith('10.') or ip.startswith('192.168.') or ip.startswith('172.'):
                real_ip = request.headers.get('X-Real-IP')
                if real_ip:
                    ip = real_ip.strip()
            
            # 3. CF-Connecting-IP (Cloudflare)
            if not ip or ip.startswith('10.') or ip.startswith('192.168.') or ip.startswith('172.'):
                cf_ip = request.headers.get('CF-Connecting-IP')
                if cf_ip:
                    ip = cf_ip.strip()
            
            # 4. Fallback sur remote_addr
            if not ip or ip.startswith('10.') or ip.startswith('192.168.') or ip.startswith('172.'):
                ip = request.remote_addr or '0.0.0.0'
            
            # Anonymiser l'IP (garder seulement les 2 premiers octets) - RGPD compliant
            ip_parts = ip.split('.')
            if len(ip_parts) == 4:
                ip_anonymized = f"{ip_parts[0]}.{ip_parts[1]}.0.0"
            else:
                ip_anonymized = "0.0.0.0"
            
            # Créer ou récupérer un identifiant de session anonyme
            if 'visitor_id' not in session:
                session['visitor_id'] = str(uuid.uuid4())
                app.logger.info(f"[TRACKING] Nouveau visiteur - IP: {ip_anonymized}")
            
            # Récupérer l'utilisateur connecté (si applicable)
            user_id = session.get('user_id')
            
            # Géolocaliser l'IP (AVEC CACHE — pas d'appel HTTP si déjà connu)
            geo_data = get_ip_geolocation(ip)
            
            # Détecter si c'est un robot/crawler
            user_agent_str = request.headers.get('User-Agent', '')[:300]
            is_bot = is_bot_visitor(user_agent_str, geo_data['isp'])
            
            # Utiliser la session pour anti-refresh (évite une requête DB)
            session_id = session.get('visitor_id')
            last_track_page = session.get('_last_track_page')
            last_track_time = session.get('_last_track_time', 0)
            now_ts = datetime.utcnow().timestamp()
            
            # Si même page visitée il y a moins de 10 secondes : c'est un refresh
            if (last_track_page == request.path and 
                (now_ts - last_track_time) < 10):
                return
            
            # Détection par comportement : >10 pages visitées = bot (scraper)
            # Utiliser un compteur en session au lieu d'un COUNT(*) en DB
            page_count = session.get('_page_count', 0) + 1
            session['_page_count'] = page_count
            
            if session_id and not is_bot and page_count >= 10:
                is_bot = True
                app.logger.info(f"[TRACKING] Session {session_id[:20]}... marquée BOT - {page_count} pages")
            
            # Mettre à jour la session pour l'anti-refresh
            session['_last_track_page'] = request.path
            session['_last_track_time'] = now_ts
            
            # Enregistrer la visite
            visitor_log = VisitorLog(
                page_url=request.path[:300],
                referrer=request.referrer[:300] if request.referrer else None,
                user_agent=user_agent_str,
                ip_anonymized=ip_anonymized,
                session_id=session_id,
                user_id=user_id,
                city=geo_data['city'],
                region=geo_data['region'],
                country=geo_data['country'],
                isp=geo_data['isp'],
                is_bot=is_bot
            )
            db.session.add(visitor_log)
            db.session.commit()
        except Exception as e:
            # Ne pas bloquer le site si le tracking échoue
            app.logger.warning(f"[TRACKING] Erreur lors de l'enregistrement: {e}")
            db.session.rollback()
    
    # 7. Headers de sécurité additionnels
    @app.after_request
    def set_security_headers(response):
        """Ajoute des headers de sécurité à toutes les réponses"""
        # Protection contre le clickjacking
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        
        # Protection contre le sniffing MIME
        response.headers['X-Content-Type-Options'] = 'nosniff'
        
        # Protection XSS pour les anciens navigateurs
        response.headers['X-XSS-Protection'] = '1; mode=block'
        
        # Politique de référent
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        
        # Permissions-Policy (anciennement Feature-Policy)
        response.headers['Permissions-Policy'] = 'geolocation=(), microphone=(), camera=()'

        # HSTS: force HTTPS pendant 1 an sur tous les sous-domaines (uniquement en prod HTTPS)
        if request.is_secure or request.headers.get('X-Forwarded-Proto') == 'https':
            response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
        
        # Cache HTTP pour les images uploadées (1 jour)
        if request.path.startswith('/uploads/'):
            response.headers['Cache-Control'] = 'public, max-age=86400'
        
        return response

    # Mail (optionnel)
    if Mail:
        try:
            app.mail = MailAvecAdressesBloquees(app)  # type: ignore[attr-defined]
            # NOTE: éviter toute connexion réseau au démarrage (fragilise le déploiement/CI).
            # Si vous voulez tester SMTP, activer explicitement:
            # MAIL_SMTP_TEST_ON_STARTUP=1 (idéalement uniquement en production)
            if os.environ.get("MAIL_SMTP_TEST_ON_STARTUP") == "1":
                if app.config.get("MAIL_USERNAME") and app.config.get("MAIL_PASSWORD"):
                    try:
                        import smtplib
                        server = smtplib.SMTP(app.config.get("MAIL_SERVER"), app.config.get("MAIL_PORT"))
                        if app.config.get("MAIL_USE_TLS"):
                            server.starttls()
                        server.login(app.config.get("MAIL_USERNAME"), app.config.get("MAIL_PASSWORD"))
                        server.quit()
                        print("[MAIL] Connexion SMTP réussie.")
                    except Exception as smtp_error:
                        print(f"[MAIL] Erreur de connexion SMTP: {smtp_error}")
                else:
                    print("[MAIL] Configuration email incomplète : MAIL_USERNAME ou MAIL_PASSWORD manquant.")
        except Exception as e:  # pragma: no cover
            app.mail = None  # type: ignore[attr-defined]
            print("[MAIL] non initialisé:", e)
    else:
        app.mail = None  # type: ignore[attr-defined]

    with app.app_context():
        db.create_all()
        _run_critical_migrations(app)
        _bootstrap_admin(app)

    # Filtre Jinja2 : normalise une chaîne CSV de lieux (anciens libellés) vers
    # les 3 buckets simplifiés, pour pré-cocher correctement les formulaires d'édition.
    @app.template_filter('normalize_lieux')
    def _normalize_lieux_filter(csv_value):
        return normalize_lieux_csv(csv_value)

    # Filtre Jinja2 : produit un extrait propre pour meta description / og:description.
    # - Décode les entités HTML (&nbsp;, &amp;…)
    # - Compresse les espaces
    # - Coupe au dernier mot avant la limite + ellipse "…"
    @app.template_filter('meta_excerpt')
    def _meta_excerpt(text, length: int = 160):
        if not text:
            return ""
        import html as _html
        import re as _re
        s = _html.unescape(str(text))
        s = _re.sub(r"\s+", " ", s).strip()
        if len(s) <= length:
            return s
        cut = s[:length].rsplit(" ", 1)[0].rstrip(",;:—-·.")
        return (cut or s[:length]) + "…"

    # Filtre Jinja2 : retire de la description HTML les blocs contenant des coordonnées
    # (e-mail, téléphone, icône de contact), déjà affichées dans la carte Contact.
    # Le HTML est découpé aux fins de bloc / <br>, puis chaque morceau de texte
    # qui contient une coordonnée est supprimé avec son séparateur.
    _CONTACT_TEXT_RE = re.compile(
        r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
        r"|(?:\+33\s?|0)[1-9](?:[\s.\-]?\d{2}){4}"
        r"|[📞📱☎📧✉📩📇📲]"
    )
    _HTML_BREAK_RE = re.compile(r"(</p>|</div>|</li>|</h[1-6]>|<br\s*/?>)", re.IGNORECASE)

    @app.template_filter('strip_contact_info')
    def strip_contact_info(html_text):
        if not html_text:
            return html_text
        import html as _html
        parts = _HTML_BREAK_RE.split(str(html_text))
        out = []
        i = 0
        while i < len(parts):
            chunk = parts[i]
            delim = parts[i + 1] if i + 1 < len(parts) else ""
            text = _html.unescape(re.sub(r"<[^>]+>", " ", chunk))
            if _CONTACT_TEXT_RE.search(text):
                i += 2
                continue
            out.append(chunk)
            out.append(delim)
            i += 2
        return "".join(out)

    # Filtre Jinja2 pour formater les âges
    @app.template_filter('format_age')
    def format_age(value):
        """Affiche un libellé court et lisible pour la valeur age_range.

        Utilise d'abord PUBLICS (nouveaux codes) puis PUBLICS_LEGACY_LABELS,
        sinon fallback sur l'ancien comportement (regex)."""
        if not value:
            return value
        v = str(value).strip().lower()
        # Libellés courts pour l'affichage compact des cartes
        short_labels = {
            "jp_0_3":   "Jeune public 0/3 ans",
            "jp_4_8":   "Jeune public 4/8 ans",
            "jp_7_11":  "Jeune public 7/11 ans",
            "jp_8_11":  "Jeune public 5/11 ans",
            "jp_des_3": "Jeune public dès 3 ans",
            "anim_div": "Animations diverses",
            "ad_12":    "Adulte 12 ans+",
            "ad_16":    "Adulte 16 ans+",
            "fam_2":    "Famille dès 2 ans",
            "fam_3":    "Familial dès 3 ans",
            "fam_8":    "Familial dès 8 ans",
        }
        if v in short_labels:
            return short_labels[v]
        # Fallback ancien (enfant_2_10 → enfant 2/10ans)
        import re
        out = re.sub(r'_(\d+)_(\d+)(ans)?', r' \1/\2', value)
        out = re.sub(r's_(\d+)_(\d+)(ans)?', r's \1/\2', out)
        out = out.replace('_', ' ')
        if re.search(r'\d', out) and not out.endswith('ans'):
            out += 'ans'
        return out

    # Filtre Public Cible v2 : produit un texte court à partir des CSV
    # public_categories + public_sous_options. Fallback sur format_age si vide.
    _PC_CAT_LABELS = {cat["code"]: cat["label"] for cat in PUBLIC_CIBLE_CATEGORIES}
    _PC_SUB_LABELS = {}
    for _cat in PUBLIC_CIBLE_CATEGORIES:
        for _code, _label in _cat["sous_options"]:
            _PC_SUB_LABELS[_code] = _label

    # Libellés courts par code de catégorie (pour affichage compact sur les cartes)
    _PC_SHORT = {
        "enfants": "Enfants",
        "famille": "Famille",
        "adultes": "Adultes",
    }

    @app.template_filter('format_public_cible')
    def format_public_cible(show):
        """Retourne un libellé compact du public ciblé, ex.:
        'Famille (dès 3 ans)' ou 'Enfants (Maternelle, Élémentaire) · Famille (dès 3 ans)'.
        Si aucune donnée v2, retourne le format_age sur show.age_range.
        """
        cats_csv = getattr(show, 'public_categories', None)
        subs_csv = getattr(show, 'public_sous_options', None)
        if not cats_csv:
            return format_age(getattr(show, 'age_range', None))
        cats = [c.strip() for c in cats_csv.split(',') if c.strip()]
        subs = set(s.strip() for s in (subs_csv or '').split(',') if s.strip())
        parts = []
        for cat_code in cats:
            short = _PC_SHORT.get(cat_code, cat_code.capitalize())
            cat_subs = []
            for sub_code, sub_label in [(s, _PC_SUB_LABELS.get(s)) for s in subs]:
                if sub_label and sub_code in [c[0] for c in next((cat["sous_options"] for cat in PUBLIC_CIBLE_CATEGORIES if cat["code"] == cat_code), [])]:
                    # Sous-libellé court : enlever préfixes "Dès X ans" reste, mais "Spectacle adulte à partir de" → "Dès X ans"
                    short_sub = sub_label.replace("Spectacle adulte à partir de ", "Dès ").replace("Toute la famille à partir de ", "Famille dès ")
                    cat_subs.append(short_sub)
            if cat_subs:
                parts.append(f"{short} ({', '.join(cat_subs)})")
            else:
                parts.append(short)
        return " · ".join(parts)

    # Context processor pour les spectacles à la une (diaporama header)
    @app.context_processor
    def inject_featured_shows():
        """Injecte les spectacles à la une avec images pour le diaporama header"""
        try:
            # Uniquement les spectacles de la catégorie "à la une" OU avec is_featured=True
            featured = Show.query.filter(
                Show.approved.is_(True),
                Show.file_mimetype.ilike("image/%"),
                or_(
                    Show.category.ilike('%à la une%'),
                    Show.category.ilike('%a la une%'),
                    Show.is_featured.is_(True)
                )
            ).order_by(Show.created_at.desc()).all()
            
            return {'header_featured_shows': featured}
        except Exception:
            db.session.rollback()
            return {'header_featured_shows': []}

    @app.context_processor
    def inject_thumbnail_url():
        """Fournit thumbnail_url() et original_url() — URLs S3 directes dans le HTML."""
        _state = {}
        _cache = {}

        def _ensure_s3():
            if 'done' not in _state:
                s3_bucket = current_app.config.get("S3_BUCKET")
                if s3_bucket and current_app.config.get("S3_KEY") and boto3:
                    from utils.files import _s3_client
                    _state['client'] = _s3_client()
                    _state['bucket'] = s3_bucket
                _state['done'] = True

        def thumbnail_url(filename):
            if not filename:
                return ''
            if filename in _cache:
                return _cache[filename]
            ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            if ext not in ("png", "jpg", "jpeg", "gif", "webp"):
                r = url_for('uploaded_file', filename=filename)
                _cache[filename] = r
                return r
            _ensure_s3()
            client = _state.get('client')
            bucket = _state.get('bucket')
            if client and bucket:
                thumb_key = "thumb_" + filename.rsplit(".", 1)[0] + ".webp"
                try:
                    r = _cached_presigned_url(client, bucket, thumb_key)
                    _cache[filename] = r
                    return r
                except Exception:
                    pass
            r = url_for('thumbnail_file', filename=filename)
            _cache[filename] = r
            return r

        def original_url(filename):
            if not filename:
                return ''
            _ensure_s3()
            client = _state.get('client')
            bucket = _state.get('bucket')
            if client and bucket:
                try:
                    return _cached_presigned_url(client, bucket, filename)
                except Exception:
                    pass
            return url_for('uploaded_file', filename=filename)

        return {'thumbnail_url': thumbnail_url, 'original_url': original_url}

    @app.context_processor
    def inject_user_has_show():
        """Indique si l'utilisateur connecté a au moins un spectacle approuvé."""
        u = current_user()
        if not u:
            return {'user_has_show': False}
        if u.is_admin:
            return {'user_has_show': True}
        has = Show.query.filter(
            Show.user_id == u.id,
            Show.approved.is_(True)
        ).count() > 0
        return {'user_has_show': has}

    @app.context_processor
    def inject_user_edition_libre_only():
        """Indique si la compagnie connectée est « en édition libre stricte » :
        au moins un spectacle approuvé, et TOUS ses spectacles approuvés
        portent le label « edition_libre » (aucune fiche validée qualitativement).
        Utilisé pour masquer certains liens (ex. Appels d'offres) dans le menu.
        """
        return {'user_edition_libre_only': _user_is_edition_libre_only(current_user())}


    @app.context_processor
    def inject_public_cible():
        return {
            'PUBLIC_CIBLE_CATEGORIES': PUBLIC_CIBLE_CATEGORIES,
            'PUBLIC_CIBLE_ORGANISATEUR': PUBLIC_CIBLE_ORGANISATEUR,
            'PUBLIC_CIBLE_ADMIN': PUBLIC_CIBLE_ADMIN,
            'PUBLIC_CIBLE_INCOMPATIBLES': PUBLIC_CIBLE_INCOMPATIBLES,
            'LABELS_QUALITE_LABELS': LABELS_QUALITE_LABELS,
            'LABELS_QUALITE_DESCRIPTIONS': LABELS_QUALITE_DESCRIPTIONS,
            'MASQUER_COORDONNEES_DIRECTES': MASQUER_COORDONNEES_DIRECTES,
        }

    @app.context_processor
    def inject_animations():
        """Secteur Animations : listes, mentions de prix, tarifs et interrupteur d'ouverture aux demandeurs."""
        return {
            'animations_data': ANIMATIONS,
            'animations_petit_budget': list(ANIMATIONS_DOSSIERS_PETIT_BUDGET),
            'animations_mentions_prix': ANIMATIONS_MENTIONS_PRIX,
            'budgets_spectacle': BUDGETS_SPECTACLE,
            'budgets_animation': BUDGETS_ANIMATION,
            'animations_visibles_demandeurs': animations_visibles_demandeurs(current_app.config, current_user()),
            'has_animation_labels': contains_animation,
            'sector_of': sector_of,
            'autre_secteur': autre_secteur,
        }

    @app.context_processor
    def inject_company_slug():
        """Expose la fonction company_slug() dans tous les templates.
        Usage : {{ url_for('compagnie_profile', slug=company_slug(show.user)) }}"""
        return {'company_slug': company_slug}

    @app.context_processor
    def inject_show_url():
        """Expose une fonction show_url(show) qui renvoie l'URL SEO canonique
        d'une fiche spectacle (``/spectacle/<slug>``). Utilisée dans les templates
        à la place de ``url_for('show_detail', show_id=...)`` pour éviter le
        redirect 301 à chaque clic interne."""
        def show_url(show, _external: bool = False) -> str:
            try:
                return url_for("show_detail_seo", slug=show_slug(show), _external=_external)
            except Exception:
                return url_for("show_detail", show_id=show.id, _external=_external)
        return {'show_url': show_url, 'show_slug': show_slug}

    @app.context_processor
    def inject_seo_event_dates():
        """Dates par défaut pour les Schema.org Event (rich snippets Google).
        Utilisées quand un spectacle n'a pas de date précise (catalogue permanent)
        pour satisfaire les champs obligatoires startDate/endDate."""
        today = datetime.utcnow().date()
        return {
            'seo_today': today,
            'seo_one_year_ahead': today + timedelta(days=365),
        }

    register_routes(app)
    register_error_handlers(app)
    return app

# -----------------------------------------------------------------
# NOTE : Les utilitaires ci-dessous ont été extraits dans utils/.
# Les imports en haut du fichier (utils.files, utils.security,
# utils.search, utils.seo) rendent ces fonctions disponibles
# dans tout le code applicatif.
# -----------------------------------------------------------------
def _run_critical_migrations(app: Flask) -> None:
    """
    Exécute les migrations critiques nécessaires au démarrage.
    Utilise du SQL brut pour éviter les problèmes avec les modèles SQLAlchemy.
    db.create_all() ne crée PAS les colonnes manquantes sur des tables existantes,
    donc on le fait manuellement ici.
    """
    from sqlalchemy import text

    # Colonnes à garantir : (table, colonne, type_postgres, type_sqlite, default)
    REQUIRED_COLUMNS = [
        # ── users ──
        ("users", "site_internet", "VARCHAR(255)", "VARCHAR(255)", None),
        ("users", "code_postal", "VARCHAR(10)", "VARCHAR(10)", None),
        ("users", "ville", "VARCHAR(150)", "VARCHAR(150)", None),
        ("users", "departement", "VARCHAR(100)", "VARCHAR(100)", None),
        # ── shows ──
        ("shows", "file_name2", "VARCHAR(255)", "VARCHAR(255)", None),
        ("shows", "file_mimetype2", "VARCHAR(120)", "VARCHAR(120)", None),
        ("shows", "file_name3", "VARCHAR(255)", "VARCHAR(255)", None),
        ("shows", "file_mimetype3", "VARCHAR(120)", "VARCHAR(120)", None),
        ("shows", "is_featured", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("shows", "is_event", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("shows", "display_order", "INTEGER DEFAULT 0", "INTEGER DEFAULT 0", "0"),
        ("shows", "site_internet", "VARCHAR(255)", "VARCHAR(255)", None),
        ("shows", "lien_youtube", "VARCHAR(500)", "VARCHAR(500)", None),
        ("shows", "specialites", "TEXT", "TEXT", None),
        ("shows", "evenements", "TEXT", "TEXT", None),
        ("shows", "lieux_intervention", "TEXT", "TEXT", None),
        ("shows", "regions_intervention", "TEXT", "TEXT", None),
        ("shows", "public_categories", "TEXT", "TEXT", None),
        ("shows", "public_sous_options", "TEXT", "TEXT", None),
        ("shows", "labels", "TEXT", "TEXT", None),
        ("shows", "pro_verifie_niveau", "INTEGER DEFAULT 0", "INTEGER DEFAULT 0", "0"),
        # ── Fourchette prix privée (matching uniquement) ──
        ("shows", "prix_min", "INTEGER", "INTEGER", None),
        ("shows", "prix_max", "INTEGER", "INTEGER", None),
        # ── Intervenants / régie technique ──
        ("shows", "nb_comediens", "INTEGER", "INTEGER", None),
        ("shows", "regisseur_son", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("shows", "regisseur_lumiere", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        # ── Coord. géographiques (auto-géocodage pour matching sans appel API) ──
        ("shows", "latitude", "DOUBLE PRECISION", "REAL", None),
        ("shows", "longitude", "DOUBLE PRECISION", "REAL", None),
        ("users", "latitude", "DOUBLE PRECISION", "REAL", None),
        ("users", "longitude", "DOUBLE PRECISION", "REAL", None),
        # ── demande_animation ──
        ("demande_animation", "is_private", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("demande_animation", "approved", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("demande_animation", "portee_nationale", "BOOLEAN DEFAULT TRUE", "BOOLEAN DEFAULT 1", "TRUE"),
        ("demande_animation", "civilite", "VARCHAR(10)", "VARCHAR(10)", None),
        ("demande_animation", "specialites_recherchees", "TEXT", "TEXT", None),
        ("demande_animation", "evenements_contexte", "TEXT", "TEXT", None),
        ("demande_animation", "lieux_souhaites", "TEXT", "TEXT", None),
        ("demande_animation", "date_debut", "VARCHAR(20)", "VARCHAR(20)", None),
        ("demande_animation", "date_fin", "VARCHAR(20)", "VARCHAR(20)", None),
        ("demande_animation", "public_categories", "TEXT", "TEXT", None),
        ("demande_animation", "public_sous_options", "TEXT", "TEXT", None),
        ("demande_animation", "user_id", "INTEGER", "INTEGER", None),
        ("demande_animation", "desactivee_at", "TIMESTAMP", "DATETIME", None),
        ("demande_animation", "latitude", "DOUBLE PRECISION", "REAL", None),
        ("demande_animation", "longitude", "DOUBLE PRECISION", "REAL", None),
        ("demande_animation", "consultations_count", "INTEGER DEFAULT 0", "INTEGER DEFAULT 0", "0"),
        ("demande_animation", "access_token", "VARCHAR(64)", "VARCHAR(64)", None),
        # ── users ──
        ("users", "pending_deletion_at", "TIMESTAMP", "DATETIME", None),
        ("users", "is_organisateur", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("users", "bloque_appels_offres", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("users", "subscribed_until", "TIMESTAMP", "DATETIME", None),
        ("users", "formule_abonnement", "VARCHAR(4)", "VARCHAR(4)", None),
        # ── Tracking des rappels d'expiration abonnement (idempotence du cron quotidien) ──
        ("users", "renewal_j30_sent_for", "TIMESTAMP", "DATETIME", None),
        ("users", "renewal_j7_sent_for", "TIMESTAMP", "DATETIME", None),
        ("users", "renewal_expired_sent_for", "TIMESTAMP", "DATETIME", None),
        ("users", "fin_gratuite_alerte_sent_for", "TIMESTAMP", "DATETIME", None),
        ("users", "cadeaux_offerts_count", "INTEGER DEFAULT 0", "INTEGER DEFAULT 0", "0"),
        ("users", "apercus_envoyes_count", "INTEGER DEFAULT 0", "INTEGER DEFAULT 0", "0"),
        # ── Facturation Adhésions (envoi auto facture + PayPal) ──
        ("adhesion", "invoice_number", "VARCHAR(50)", "VARCHAR(50)", None),
        ("adhesion", "invoice_sent_at", "TIMESTAMP", "DATETIME", None),
        ("adhesion", "invoice_amount", "INTEGER", "INTEGER", None),
        ("adhesion", "formule_abonnement", "VARCHAR(4)", "VARCHAR(4)", None),
        ("adhesion", "is_midterm_upgrade", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("adhesion", "upgrade_until", "TIMESTAMP", "DATETIME", None),
        ("adhesion", "stripe_payment_url", "TEXT", "TEXT", None),
        ("adhesion", "stripe_idempotency_token", "VARCHAR(64)", "VARCHAR(64)", None),
        ("adhesion", "relance_j3_sent_for", "TIMESTAMP", "DATETIME", None),
        ("adhesion", "relance_j7_sent_for", "TIMESTAMP", "DATETIME", None),
        ("adhesion", "alerte_admin_j10_sent_for", "TIMESTAMP", "DATETIME", None),
        # ── Infos légales (privées, auto-attribution Cie Pro) ──
        ("users", "siret", "VARCHAR(14)", "VARCHAR(14)", None),
        ("users", "licence_spectacle", "VARCHAR(100)", "VARCHAR(100)", None),
        ("users", "pro_verifie_auto_at", "TIMESTAMP", "DATETIME", None),
        # ── Double authentification admin (TOTP) ──
        ("users", "totp_secret", "VARCHAR(64)", "VARCHAR(64)", None),
        ("users", "totp_actif", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0", "FALSE"),
        ("users", "codes_secours", "TEXT", "TEXT", None),
    ]

    is_pg = 'postgresql' in str(db.engine.url)

    try:
        with db.engine.connect() as conn:
            for table, column, pg_type, sqlite_type, _default in REQUIRED_COLUMNS:
                try:
                    if is_pg:
                        result = conn.execute(text(
                            "SELECT column_name FROM information_schema.columns "
                            "WHERE table_name = :t AND column_name = :c"
                        ), {"t": table, "c": column})
                        if not result.fetchone():
                            col_def = pg_type
                            conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {col_def}'))
                            conn.commit()
                            app.logger.info(f"[MIGRATION] ✓ {table}.{column} ajoutée (PG)")
                    else:
                        result = conn.execute(text(f'PRAGMA table_info("{table}")'))
                        columns = [row[1] for row in result.fetchall()]
                        if column not in columns:
                            col_def = sqlite_type
                            conn.execute(text(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {col_def}'))
                            conn.commit()
                            app.logger.info(f"[MIGRATION] ✓ {table}.{column} ajoutée (SQLite)")
                except Exception as col_err:
                    app.logger.warning(f"[MIGRATION] {table}.{column}: {col_err}")

            # Lien privé pour les demandes déjà publiées avant l'existence du jeton
            for demande_id, approved in conn.execute(text(
                "SELECT id, approved FROM demande_animation WHERE access_token IS NULL"
            )).fetchall():
                if approved:
                    conn.execute(text(
                        "UPDATE demande_animation SET access_token = :t WHERE id = :i"
                    ), {"t": secrets.token_urlsafe(32), "i": demande_id})
            conn.commit()

    except Exception as e:
        app.logger.warning(f"[MIGRATION] Erreur générale: {e}")

def _bootstrap_admin(app: Flask) -> None:
    """
    Creates an admin user on first startup if the users table is empty.
    Credentials come from ADMIN_USERNAME and ADMIN_PASSWORD environment variables.
    """
    if User.query.count() == 0:
        username = app.config["ADMIN_USERNAME"]
        password = app.config["ADMIN_PASSWORD"]
        
        admin = User(username=username, is_admin=True)
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        
        # Clear log message so operator knows what credentials to use
        app.logger.info("=" * 60)
        app.logger.info("[BOOTSTRAP] Admin user created!")
        app.logger.info(f"[BOOTSTRAP]   Username: {username}")
        if password == "admin":
            app.logger.warning("[BOOTSTRAP]   Password: admin (DEFAULT - CHANGE IN RENDER!)")
        else:
            app.logger.info("[BOOTSTRAP]   Password: (set via ADMIN_PASSWORD env var)")
        app.logger.info("=" * 60)

def register_error_handlers(app: Flask) -> None:
    """Enregistre les gestionnaires d'erreurs personnalisés pour l'application"""
    from werkzeug.exceptions import HTTPException

    @app.errorhandler(404)
    def page_not_found(e):
        return render_template("404.html", user=current_user()), 404

    @app.errorhandler(405)
    def method_not_allowed(e):
        # Reponse minimale pour eviter d'envoyer la page 500 de 68 Ko aux bots qui POSTent sur /
        return "Method Not Allowed", 405

    @app.errorhandler(500)
    def internal_server_error(e):
        # Rollback en cas d'erreur pour libérer la transaction PostgreSQL
        try:
            db.session.rollback()
        except Exception:
            pass
        return render_template("500.html", user=current_user()), 500

    @app.errorhandler(413)
    def request_entity_too_large(e):
        max_mb = (app.config.get("MAX_CONTENT_LENGTH") or 0) // (1024 * 1024)
        flash(
            f"📦 Fichier(s) trop volumineux : la taille totale de votre envoi dépasse {max_mb} Mo. "
            f"Compressez vos photos (par ex. via https://squoosh.app) puis réessayez.",
            "danger",
        )
        # Tenter de revenir à la page précédente, sinon dashboard
        try:
            ref = request.referrer
            if ref:
                return redirect(ref)
        except Exception:
            pass
        return redirect(url_for("home"))
    
    # Gestionnaire d'erreur CSRF
    try:
        from flask_wtf.csrf import CSRFError
        
        @app.errorhandler(CSRFError)
        def handle_csrf_error(e):
            """Gère les erreurs CSRF (token expiré ou invalide) de manière conviviale"""
            app.logger.warning(f"Erreur CSRF: {e.description}")
            # Redirection vers la page précédente avec un message flash
            flash("Votre session a expiré. Veuillez réessayer.", "warning")
            # Rediriger vers la page de provenance ou vers l'accueil
            referrer = request.referrer or url_for('home')
            return redirect(referrer)
    except ImportError:
        app.logger.warning("CSRFError non disponible - gestionnaire CSRF non enregistré")
    
    @app.errorhandler(Exception)
    def handle_exception(e):
        # Laisser les erreurs HTTP (404, 405, 413...) suivre leurs handlers dedies plutot que de tout renvoyer en 500
        if isinstance(e, HTTPException):
            return e
        # Rollback global pour toute exception non gérée
        try:
            db.session.rollback()
        except Exception:
            pass
        app.logger.exception("Erreur non gérée: %s", e)
        return render_template("500.html", user=current_user()), 500


def _format_age_label(value):
    """Convertit un code age_range (ex: 'jp_des_3') en libellé lisible.
    Utilisé dans les emails où le filtre Jinja format_age n'est pas disponible."""
    if not value:
        return "Non précisé"
    v = str(value).strip().lower()
    labels = {
        "jp_0_3":   "Jeune public 0/3 ans",
        "jp_4_8":   "Jeune public 4/8 ans",
        "jp_7_11":  "Jeune public 7/11 ans",
        "jp_8_11":  "Jeune public 5/11 ans",
        "jp_des_3": "Jeune public dès 3 ans",
        "anim_div": "Animations diverses",
        "ad_12":    "Adulte 12 ans+",
        "ad_16":    "Adulte 16 ans+",
        "fam_2":    "Famille dès 2 ans",
        "fam_3":    "Familial dès 3 ans",
        "fam_8":    "Familial dès 8 ans",
    }
    return labels.get(v, value)


def _user_recoit_cadeau(user) -> bool:
    """Compagnie éligible au choix aperçu/cadeau (>= 12/09/2026, non abonnée)."""
    from utils.offres import needs_offer_subscription
    return needs_offer_subscription(user)


def _departement_actif(user, departement: str) -> str:
    """Code département à filtrer ; vide si code inconnu ou compte cadeau (ville masquée)."""
    from utils.geo import DEPT_LABELS
    code = (departement or "").strip().upper()
    if code not in DEPT_LABELS or _user_recoit_cadeau(user):
        return ""
    return code


def _demandes_departement_clause(code: str):
    from models.models import DemandeAnimation
    return or_(
        DemandeAnimation.departement.ilike(f"%({code})%"),
        DemandeAnimation.code_postal.startswith(code),
    )


# Envoi des appels d'offres en arrière-plan (voir _lancer_envoi_arriere_plan)
_SEND_BATCH_SIZE = 10
# OVH limite une boîte MX Plan à ~200 mails/heure : 1 mail toutes les 20 s reste sous ce plafond
_SEND_PACE_SECONDS = 20
_envois_en_cours = set()
_envois_verrou = threading.Lock()


def _record_appel_offre_delivery(user, demande, gift=False):
    from sqlalchemy.exc import SQLAlchemyError
    from utils.offres import record_offer_delivery
    try:
        record_offer_delivery(user, demande, gift=gift)
        return True
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Email transmis mais accès à l'offre non enregistré")
        return False


def _lancer_envoi_arriere_plan(app, cle, demande_id, jobs, recap, base_url):
    """Lance l'envoi d'un appel d'offre dans un thread.

    Retourne False si un envoi est déjà en cours pour cette clé (évite les doubles envois).
    """
    with _envois_verrou:
        if cle in _envois_en_cours:
            return False
        _envois_en_cours.add(cle)
    try:
        threading.Thread(
            target=_envoyer_lots,
            args=(app, cle, demande_id, jobs, recap, base_url),
            name=f"envoi-{cle}",
            daemon=True,
        ).start()
    except Exception:
        with _envois_verrou:
            _envois_en_cours.discard(cle)
        raise
    return True


def _envoyer_lots(app, cle, demande_id, jobs, recap, base_url):
    """Envoie les mails par lots, espacés de _SEND_PACE_SECONDS, puis appelle recap.

    Tourne hors requête HTTP : le worker gunicorn coupe les requêtes au bout de 300 s.
    Les jobs ne contiennent que des valeurs simples ; les objets ORM sont rechargés ici.
    """
    from models.models import DemandeAnimation
    from utils.offres import delivery_recap_entry
    succes = 0
    erreurs = []
    envois = []
    traites = 0
    try:
        with app.app_context(), app.test_request_context(base_url=base_url):
            demande = db.session.get(DemandeAnimation, demande_id)
            for debut in range(0, len(jobs), _SEND_BATCH_SIZE):
                lot = jobs[debut:debut + _SEND_BATCH_SIZE]
                avant = traites
                try:
                    with app.mail.connect() as conn:
                        for job in lot:
                            if traites:
                                time.sleep(_SEND_PACE_SECONDS)
                            traites += 1
                            try:
                                user = db.session.get(User, job["user_id"]) if job["user_id"] else None
                                show = db.session.get(Show, job["show_id"]) if job["show_id"] else None
                                msg = MailMessage(subject=job["subject"], recipients=[job["email"]])
                                msg.html = job["body_html"]
                                conn.send(msg)
                                succes += 1
                                suivi = _record_appel_offre_delivery(user, demande, gift=job["gift"])
                                envois.append(delivery_recap_entry(
                                    user, job["email"], job["title"],
                                    gift=job["gift"], show=show, tracked=suivi,
                                ))
                                print(f"[DEBUG] ✅ Email envoyé à {job['email']} ({succes}/{len(jobs)})")
                            except Exception as e:
                                erreurs.append(f"{job['email']}: {str(e)[:100]}")
                                print(f"[MAIL] ❌ Erreur envoi à {job['email']}: {e}")
                except Exception as e:
                    print(f"[MAIL] ❌ Erreur connexion SMTP lot : {e}")
                    erreurs.append(f"Connexion SMTP : {str(e)[:120]}")
                    for job in lot[traites - avant:]:
                        erreurs.append(f"{job['email']}: non envoyé (connexion SMTP, à relancer)")
                    traites = avant + len(lot)
            try:
                recap(demande, succes, envois, erreurs)
            except Exception as e:
                print(f"[MAIL] ⚠️ Récapitulatif admin non envoyé : {e}")
    except Exception:
        app.logger.exception("Envoi d'appel d'offre interrompu (demande %s)", demande_id)
    finally:
        with _envois_verrou:
            _envois_en_cours.discard(cle)


def _recap_appel_offre(demande, succes, envois, erreurs, admin_email, copie):
    """Copie admin et copie artiste à la fin d'un envoi d'appel d'offre (hors requête)."""
    if not admin_email:
        return
    try:
        delivery_summary = render_template(
            "_admin_offre_envois_recap.html",
            deliveries=envois,
            errors=erreurs,
        )
        admin_body = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"></head><body style="font-family:Arial,sans-serif;max-width:650px;margin:0 auto;color:#333;">
<div style="text-align:center;margin:16px 0;"><img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Logo" style="max-width:180px;"></div>
<div style="background:#1b2a4e;color:#fff;padding:14px 20px;border-radius:8px 8px 0 0;text-align:center;font-weight:700;font-size:1.1em;">COPIE ADMIN — Auto-matching envoyé à {succes} compagnie(s)</div>
<div style="background:#f9f9f9;padding:18px;border-radius:0 0 8px 8px;">
<h3 style="margin:0 0 10px 0;color:#6a1b9a;">{demande.genre_recherche} à {demande.lieu_ville}</h3>
<table style="width:100%;font-size:0.9em;margin:8px 0;" cellpadding="0" cellspacing="0">
<tr><td style="padding:3px 0;"><strong>Intitulé :</strong></td><td>{demande.intitule or 'Non précisé'}</td></tr>
<tr><td style="padding:3px 0;"><strong>Dates :</strong></td><td>{demande.dates_horaires}</td></tr>
<tr><td style="padding:3px 0;"><strong>Structure :</strong></td><td>{demande.structure}</td></tr>
<tr><td style="padding:3px 0;"><strong>Contact :</strong></td><td>{demande.nom} — {demande.telephone}</td></tr>
<tr><td style="padding:3px 0;"><strong>Email :</strong></td><td>{demande.contact_email}</td></tr>
<tr><td style="padding:3px 0;"><strong>Jauge :</strong></td><td>{demande.jauge}</td></tr>
<tr><td style="padding:3px 0;"><strong>Budget :</strong></td><td>{demande.budget}</td></tr>
<tr><td style="padding:3px 0;"><strong>Public :</strong></td><td>{_format_age_label(demande.age_range)}</td></tr>
<tr><td style="padding:3px 0;"><strong>Espace :</strong></td><td>{demande.type_espace}</td></tr>
<tr><td style="padding:3px 0;"><strong>Région :</strong></td><td>{demande.region or '—'}</td></tr>
</table>
{delivery_summary}
<p style="text-align:center;margin-top:16px;color:#888;font-size:0.85em;">Spectacle'ment Vôtre — laureline@spectacleanimation.fr</p>
</div></body></html>"""
        admin_msg = MailMessage(
            subject=f"[ADMIN] Appel d'offre envoyé : {demande.genre_recherche} à {demande.lieu_ville} ({succes} cie)",
            recipients=[admin_email]
        )
        admin_msg.html = admin_body
        current_app.mail.send(admin_msg)
        if copie:
            sample_show = db.session.get(Show, copie["show_id"])
            artist_copy = MailMessage(
                subject=f"[ADMIN COPIE ARTISTE] Nouvelle Opportunité - {demande.genre_recherche} à {demande.lieu_ville}",
                recipients=[admin_email]
            )
            artist_copy.html = _build_appel_offre_email(demande, sample_show, gift=copie["gift"])
            current_app.mail.send(artist_copy)
    except Exception as e:
        print(f"[MAIL] ⚠️ Erreur copie admin: {e}")


def _recap_region_offre(demande, succes, envois, erreurs, admin_email):
    """Copie admin et récap organisateur à la fin d'un envoi régional (hors requête)."""
    if admin_email:
        try:
            delivery_summary = render_template(
                "_admin_offre_envois_recap.html",
                deliveries=envois,
                errors=erreurs,
            )
            admin_body_html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; }}
        .logo {{ text-align: center; margin: 20px 0; }}
        .logo img {{ max-width: 200px; height: auto; }}
        .content {{ padding: 20px; background-color: #f9f9f9; border-radius: 8px; }}
        h2 {{ color: #1b2a4e; margin-top: 0; }}
        .admin-notice {{ background: linear-gradient(135deg, #1b2a4e 0%, #355c7d 100%); color: white; padding: 15px; border-radius: 8px; margin: 20px 0; text-align: center; font-weight: bold; }}
        .opportunity-box {{ background: #e8f5e9; border: 1px solid #a5d6a7; color: #1b5e20; padding: 20px; border-radius: 8px; margin: 20px 0; }}
        .opportunity-box h3 {{ margin-top: 0; color: white; }}
        .info-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 15px 0; }}
        .info-item {{ background-color: rgba(255,255,255,0.1); padding: 10px; border-radius: 5px; }}
        .info-label {{ font-weight: bold; font-size: 0.9em; }}
        .footer {{ text-align: center; margin-top: 20px; color: #666; font-size: 0.9em; }}
    </style>
</head>
<body>
    <div class="logo">
        <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment Vôtre">
    </div>
    <div class="content">
        <div class="admin-notice">
            COPIE ADMIN - Appel d'offre envoyé à {succes} compagnie(s)
        </div>
        {delivery_summary}
        <p style="font-size:0.95em; color:#444; margin:0 0 16px 0;"><strong>Appel d'offre :</strong> {demande.intitule or 'Demande d\'animation'}</p>

        <div class="opportunity-box">
            <h3>{demande.genre_recherche} à {demande.lieu_ville}</h3>
            <div class="info-grid">
                <div class="info-item">
                    <div class="info-label">Lieu</div>
                    {demande.lieu_ville}
                </div>
                <div class="info-item">
                    <div class="info-label">Date(s)</div>
                    {demande.dates_horaires}
                </div>
                <div class="info-item">
                    <div class="info-label">Type recherché</div>
                    {demande.genre_recherche}
                </div>
                <div class="info-item">
                    <div class="info-label">Spécialités</div>
                    {demande.specialites_recherchees.replace(',', ', ') if demande.specialites_recherchees else 'Non précisées'}
                </div>
                <div class="info-item">
                    <div class="info-label">Jauge</div>
                    {demande.jauge}
                </div>
                <div class="info-item">
                    <div class="info-label">Budget</div>
                    {demande.budget} €
                </div>
                <div class="info-item">
                    <div class="info-label">Public</div>
                    {_format_age_label(demande.age_range)}
                </div>
            </div>
            <p><strong>Type d'espace :</strong> {demande.type_espace}</p>
            <p style="color: #333;"><strong>Intitulé de la mission :</strong> {demande.intitule or 'Non précisé'}</p>
            <p><strong>Accessibilité :</strong> {demande.accessibilite or 'Non précisée'}</p>
        </div>

        <p><strong>Structure :</strong> {demande.structure}<br>
        <strong>Contact :</strong> {demande.nom}<br>
        <strong>Email :</strong> {demande.contact_email}<br>
        <strong>Téléphone :</strong> {demande.telephone}</p>

        <div class="footer">
            <p><strong>L'équipe Spectacle'ment Vôtre</strong></p>
        </div>
    </div>
</body>
</html>
"""
            admin_msg = MailMessage(
                subject=f"[ADMIN] Appel d'offre envoyé : {demande.genre_recherche} à {demande.lieu_ville}",
                recipients=[admin_email]
            )
            admin_msg.html = admin_body_html
            current_app.mail.send(admin_msg)
            print(f"[DEBUG] ✅ Copie admin envoyée à {admin_email}")
        except Exception as e:
            print(f"[MAIL] ⚠️ Erreur envoi copie admin à {admin_email}: {e}")
    else:
        print("[WARNING] Aucun email admin configuré - pas de copie envoyée")

    if succes > 0:
        shows_recap = [e['show'] for e in envois if e.get('show')]
        recap_ok, recap_err = _send_recap_to_organisateur(demande, shows_recap, admin_email_extra=admin_email)
        if not recap_ok:
            print(f"[MAIL] ⚠️ Récap non transmis à l'organisateur : {recap_err or 'voir logs.'}")


def _record_offer_consultation(demande, user):
    from sqlalchemy.exc import SQLAlchemyError
    from utils.offres import record_offer_consultation
    try:
        record_offer_consultation(demande, user)
        return True
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Consultation d'appel d'offres non enregistrée")
        return False


def _reference_appel_offre(demande_id, user_id):
    """Référence discrète, propre à chaque destinataire : permet de retrouver qui a
    transmis un contenu copié (voir retrouver_destinataire_appel_offre)."""
    import hashlib
    import hmac
    cle = current_app.config["SECRET_KEY"].encode()
    empreinte = hmac.new(cle, f"{demande_id}:{user_id}".encode(), hashlib.sha256).hexdigest()[:8].upper()
    return f"{empreinte[:4]}-{empreinte[4:]}"


def retrouver_destinataire_appel_offre(demande_id, reference):
    """Renvoie l'utilisateur destinataire de cette référence pour cet appel d'offre, ou None."""
    import hmac
    from models.models import AppelOffreEnvoi
    reference = (reference or "").strip().upper()
    for envoi in AppelOffreEnvoi.query.filter_by(demande_id=demande_id).all():
        if hmac.compare_digest(_reference_appel_offre(demande_id, envoi.user_id), reference):
            return envoi.user
    return None


def _appel_offre_apercu(demande, user=None):
    reference = _reference_appel_offre(demande.id, user.id) if user else None
    return render_template(
        "email_appel_offre_apercu.html", demande=demande, reference=reference,
        offer_url=f"https://www.spectacleanimation.fr/appels-offres/{demande.id}",
        subscription_url="https://www.spectacleanimation.fr/adhesion",
    )


def _appel_offre_subject(demande, user, gift=False):
    if _user_recoit_cadeau(user) and not gift:
        return f"Un appel d'offres correspond à votre profil - {demande.genre_recherche}"
    return f"Nouvelle Opportunité - {demande.genre_recherche} à {demande.lieu_ville}"


def _bloc_cadeau_html(user):
    """Bloc HTML « cadeau » injecté dans l'email d'appel d'offre uniquement pour
    les compagnies inscrites après MODELE_PAYANT_DEBUT (12/09/2026) qui ne sont
    PAS encore abonnées. Retourne chaîne vide dans tous les autres cas."""
    if not _user_recoit_cadeau(user):
        return ""
    return (
        '<div style="background:#fff8e1;border:2px solid #ffb300;border-radius:10px;'
        'padding:14px 18px;margin:16px 0;text-align:center;">'
        '<div style="font-size:1.15em;font-weight:700;color:#e65100;margin-bottom:6px;">'
        "Un petit cadeau pour vous !"
        '</div>'
        '<div style="font-size:0.95em;color:#5d4037;line-height:1.5;">'
        "Cet appel d'offres vous est offert avec le sourire de toute l'équipe. "
        "Si vous souhaitez en recevoir régulièrement, l'abonnement est à "
        "<strong>49&nbsp;€ TTC</strong> la 1<sup>re</sup>&nbsp;année, puis 99&nbsp;€/an.<br>"
        '<a href="mailto:laureline@spectacleanimation.fr?subject=Abonnement%20compagnie" '
        'style="display:inline-block;margin-top:8px;background:#e65100;color:#fff;padding:10px 20px;'
        'border-radius:8px;text-decoration:none;font-weight:700;">'
        "Découvrir l'abonnement</a>"
        '</div>'
        '<div style="font-size:0.9em;color:#5d4037;margin-top:10px;">'
        "Spectacle'ment Vôtre, c'est <strong>1000 appels d'offres</strong> par an, "
        "<strong>2000 demandes de devis</strong> et <strong>50000 visites</strong>."
        '</div>'
        '</div>'
    )


def _build_appel_offre_email(demande, show, gift=False):
    """Génère le HTML d'email pour un appel d'offre envoyé à un artiste."""
    if _user_recoit_cadeau(show.user if show else None) and not gift:
        return _appel_offre_apercu(demande, show.user if show else None)
    reference = _reference_appel_offre(demande.id, show.user.id) if show and show.user else None
    ref_html = f'<br><span style="font-size:11px;color:#999;">Réf. {reference}</span>' if reference else ""
    from utils.offres import telephone_visible
    telephone_html = (
        f"<br>\n        <strong>Téléphone :</strong> {demande.telephone}"
        if demande.telephone and telephone_visible(show.user if show else None) else ""
    )
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8">
<style>
body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; }}
.content {{ padding: 20px; background-color: #f9f9f9; border-radius: 8px; }}
h2 {{ color: #1b2a4e; margin-top: 0; }}
.opportunity-box {{ background: #e8f5e9; border: 1px solid #a5d6a7; color: #1b5e20; padding: 20px; border-radius: 8px; margin: 20px 0; }}
.opportunity-box h3 {{ margin-top: 0; color: #1b5e20; }}
.info-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 15px 0; }}
.info-item {{ background-color: rgba(255,255,255,0.6); padding: 10px; border-radius: 5px; }}
.info-label {{ font-weight: bold; font-size: 0.9em; }}
.contact-box {{ background-color: #fff; padding: 15px; border-left: 4px solid #2e7d32; margin: 15px 0; }}
.footer {{ text-align: center; margin-top: 20px; color: #666; font-size: 0.9em; }}
.btn {{ display: inline-block; padding: 12px 24px; background-color: #1b5e20; color: white; text-decoration: none; border-radius: 5px; margin: 10px 0; }}
</style>
</head>
<body>
<div style="text-align:center;margin:20px 0;">
    <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment Vôtre" style="max-width:200px;">
</div>
<div class="content">
    <h2>Nouvelle Opportunité à {demande.lieu_ville}</h2>
    <p>Bonjour,</p>
    <p>Bonne nouvelle ! Nous avons reçu une demande d'animation pour <strong>{demande.genre_recherche}</strong> qui correspond à votre profil :</p>
    {_bloc_cadeau_html(show.user if show else None)}
    <div class="opportunity-box">
        <h3>{demande.genre_recherche} à {demande.lieu_ville}</h3>
        <div class="info-grid">
            <div class="info-item"><div class="info-label">Lieu</div>{demande.lieu_ville}</div>
            <div class="info-item"><div class="info-label">Département</div>{demande.departement or 'Non précisé'}</div>
            <div class="info-item"><div class="info-label">Région</div>{demande.region or 'Non précisée'}</div>
            <div class="info-item"><div class="info-label">Date(s)</div>{demande.dates_horaires}</div>
            <div class="info-item"><div class="info-label">Type recherché</div>{demande.genre_recherche}</div>
            <div class="info-item"><div class="info-label">Spécialités</div>{demande.specialites_recherchees.replace(',', ', ') if demande.specialites_recherchees else 'Non précisées'}</div>
            <div class="info-item"><div class="info-label">Jauge</div>{demande.jauge}</div>
            <div class="info-item"><div class="info-label">Budget</div>{demande.budget}</div>
            <div class="info-item"><div class="info-label">Public</div>{_format_age_label(demande.age_range)}</div>
        </div>
        <p><strong>Type d'espace :</strong> {demande.type_espace}</p>
        <p style="color:#333;"><strong>Intitulé :</strong> {demande.intitule or 'Non précisé'}</p>
        <p><strong>Accessibilité :</strong> {demande.accessibilite or 'Non précisée'}</p>
    </div>
    <div class="contact-box">
        <h3>Coordonnées du demandeur</h3>
        <p><strong>Structure :</strong> {demande.structure}<br>
        <strong>Contact :</strong> {demande.nom}<br>
        <strong>Email :</strong> <a href="mailto:{demande.contact_email}" style="color:#1b5e20;">{demande.contact_email}</a>{telephone_html}</p>
        <p style="text-align:center;"><a href="mailto:{demande.contact_email}" class="btn">Contacter le demandeur</a></p>
        <p style="text-align:center;margin-top:8px;"><a href="https://www.spectacleanimation.fr/appels-offres/{demande.id}" style="display:inline-block;padding:10px 24px;background:#1b5e20;color:white;text-decoration:none;border-radius:5px;font-weight:bold;">Voir l'appel d'offre</a></p>
    </div>
    <div style="background-color:#e8eaf6;padding:15px;border-radius:8px;margin:15px 0;">
        <p><strong>Votre spectacle concerné :</strong><br>{show.title} - {show.category}</p>
    </div>
    <div style="background-color:#e3f2fd;padding:15px;border-radius:8px;margin:15px 0;text-align:center;">
        <p><strong>Publiez vos spectacles GRATUITEMENT toute l'année !</strong><br>
        <a href="https://www.spectacleanimation.fr/submit" style="color:#1b5e20;font-weight:bold;">Publier un spectacle</a></p>
    </div>
    <div style="background:linear-gradient(135deg,#d32f2f 0%,#c62828 100%);color:white;padding:20px;border-radius:8px;margin:15px 0;">
        <p style="margin:0 0 10px 0;font-size:1.1em;"><strong>SPECTACLE'MENT VÔTRE VOUS ACCOMPAGNE</strong></p>
        <p style="margin:0 0 15px 0;font-size:0.95em;">Accompagnement de votre secrétariat en édition et suivi de vos contrats de cession, contrats de travail, facturation, feuilles de route et suivi des dates.</p>
        <p style="text-align:center;margin:0;"><a href="https://spectacleanimation.fr/abonnement-compagnie" style="display:inline-block;background-color:white;color:#d32f2f;padding:12px 28px;border-radius:25px;text-decoration:none;font-weight:bold;">Découvrir nos services</a></p>
    </div>
    <div class="footer"><p><strong>L'équipe Spectacle'ment VØtre</strong><br>laureline@spectacleanimation.fr{ref_html}</p></div>
</div>
</body>
</html>"""


def _send_recap_to_organisateur(demande, shows_contactes, admin_email_extra=None):
    """Envoie un email récap court à l'organisateur de la demande, avec les liens
    des fiches des artistes/spectacles qui ont été contactés.

    - shows_contactes : liste d'objets Show réellement ciblés par l'envoi
    - admin_email_extra : email supplémentaire à copier (typiquement l'admin
      connecté qui déclenche l'envoi). En plus de MAIL_USERNAME, on lui envoie
      aussi une copie du récap.
    - Silencieux en cas d'erreur (ne doit jamais bloquer l'envoi principal).

    Retourne un tuple (ok: bool, err_msg: str|None) : err_msg contient la
    raison exacte en cas d'échec (ex. erreur SMTP), pour affichage flash admin.
    """
    try:
        if not demande or not getattr(demande, "contact_email", None):
            print("[RECAP] Pas d'email organisateur, recap ignoré")
            return (False, "Pas d'email organisateur.")
        if not getattr(current_app, "mail", None):
            print("[RECAP] Mail non configuré, recap ignoré")
            return (False, "Service email non configuré.")
        # Dédoublonnage par show.id
        unique_shows = []
        seen_ids = set()
        for s in (shows_contactes or []):
            if s and s.id not in seen_ids:
                seen_ids.add(s.id)
                unique_shows.append(s)
        if not unique_shows:
            print("[RECAP] Aucun show à lister, recap ignoré")
            return (False, "Aucune fiche à lister.")

        # Construire les lignes de fiches.
        # IMPORTANT anti-spam / anti-phishing :
        #  - on échappe les données (titre, compagnie) -> évite le HTML cassé (ex. </li>
        #    parasite) qui fait flagger le mail comme frauduleux ;
        #  - on n'affiche JAMAIS l'URL brute comme texte du lien (signal n°1 de phishing
        #    pour Thunderbird/Outlook) -> on met un libellé « Voir la fiche ».
        from markupsafe import escape
        from utils.geo import distance_km
        # CP + ville de la demande, pour estimer la distance a chaque compagnie
        dem_cp = (getattr(demande, "code_postal", None) or "").strip()
        dem_ville = (getattr(demande, "lieu_ville", None) or "").strip()
        rows_html = ""
        for s in unique_shows:
            try:
                show_url = url_for("show_detail_seo", slug=show_slug(s), _external=True)
            except Exception:
                show_url = f"https://www.spectacleanimation.fr/spectacle/{show_slug(s)}"
            cie_name = ""
            if getattr(s, "user", None):
                cie_name = (s.user.company_name or s.user.email or "") if hasattr(s.user, "company_name") else ""
            cie_html = f' <span style="color:#777;font-size:0.9em;">— {escape(cie_name)}</span>' if cie_name else ""
            # Distance a vol d'oiseau via CP -> coord (cache Haversine, cf utils/geo.py)
            cie_cp = (getattr(s, "code_postal", None) or "").strip()
            if not cie_cp and getattr(s, "user", None):
                cie_cp = (getattr(s.user, "code_postal", None) or "").strip()
            dist_html = ""
            if dem_cp and cie_cp:
                dist_km = distance_km(dem_cp, cie_cp)
                if dist_km is not None:
                    dist_arr = int(round(dist_km))
                    lieu_ref = f" de {escape(dem_ville)}" if dem_ville else ""
                    dist_html = (
                        f'<span style="color:#666;font-size:0.85em;">'
                        f'À environ {dist_arr} km{lieu_ref} (à vol d\'oiseau)'
                        f'</span><br>'
                    )
            rows_html += (
                f'<li style="margin:8px 0;">'
                f'<a href="{show_url}" style="color:#8b1e1e;font-weight:700;text-decoration:none;">'
                f'{escape(s.title)}</a>{cie_html}<br>'
                f'{dist_html}'
                f'<a href="{show_url}" style="color:#8b1e1e;font-size:0.85em;text-decoration:none;">Voir la fiche</a> <em style="color:#888;font-size:0.8em;">(devis, renseignements directement avec la cie)</em>'
                f'</li>'
            )

        nb = len(unique_shows)
        intitule = (demande.intitule or demande.genre_recherche or "Votre demande d'animation")
        lieu = demande.lieu_ville or ""
        dates = demande.dates_horaires or ""
        _civ = (demande.civilite or "").strip()
        nom_affiche = (demande.nom or "").strip().title()
        if _civ:
            nom_affiche = f"{_civ} {nom_affiche}".strip()

        body_html = f"""<!DOCTYPE html>
<html>
<head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;max-width:620px;margin:0 auto;color:#333;background:#fafafa;">
  <div style="text-align:center;margin:18px 0;">
    <span style="font-family:Georgia,'Times New Roman',serif;font-size:1.4em;font-weight:700;color:#8b1e1e;letter-spacing:0.5px;">Spectacle'ment Vôtre</span>
  </div>
  <div style="background:linear-gradient(135deg,#1a0a0a 0%,#3d1a1a 50%,#1a0a0a 100%);color:#ffc107;padding:18px 22px;border-radius:10px 10px 0 0;text-align:center;">
    <h2 style="margin:0;font-size:1.25em;">Votre demande a été transmise</h2>
  </div>
  <div style="background:#fff;padding:22px;border-radius:0 0 10px 10px;border:1px solid #eee;border-top:none;">
    <p>Bonjour {nom_affiche},</p>
    <p>Bonne nouvelle&nbsp;! Votre appel d'offre a été <strong>transmis à {nb} artiste{'s' if nb > 1 else ''}</strong> correspondant à vos critères.</p>

    <div style="background:#fdf6e3;border-left:4px solid #ffc107;padding:12px 14px;border-radius:6px;margin:16px 0;font-size:0.92em;">
      <strong>Récap de votre demande :</strong><br>
      {intitule}<br>
      {lieu}{(' — ' + dates) if dates else ''}
    </div>

    <h3 style="color:#8b1e1e;margin:18px 0 8px 0;font-size:1.05em;">Artistes contactés ({nb})</h3>
    <p style="font-size:0.9em;color:#555;margin:0 0 8px 0;">
      Nous avons le plaisir de vous présenter la <strong>sélection Spectacle'ment Vôtre</strong> : les
      compagnies de notre catalogue qui nous paraissent les mieux adaptées à votre demande. Notre rôle est
      précisément de <strong>trier et de filtrer</strong> pour vous — vous éviter un trop-plein de choix et
      une boîte mail encombrée de messages. C'est justement ce travail de sélection qui fait toute l'utilité
      de notre plateforme.
    </p>
    <p style="font-size:0.9em;color:#555;margin:10px 0 0 0;">
      N'hésitez pas à échanger avec un membre de notre équipe, <strong>par téléphone ou par email</strong> :
      cela nous permettra de mieux cerner votre demande et d'affiner encore notre sélection.
    </p>
    <ul style="list-style:none;padding-left:0;margin:10px 0;">
      {rows_html}
    </ul>

    <div style="background:#fdf6e3;border-left:4px solid #ffc107;padding:14px 16px;border-radius:6px;margin-top:18px;font-size:0.92em;color:#444;">
      <strong style="display:block;font-size:1.05em;color:#8b1e1e;margin-bottom:10px;">Comment ça se passe ?</strong>

      <div style="margin:10px 0;">
        <div style="font-weight:700;color:#222;margin-bottom:2px;">🎯 Notre sélection curée</div>
        <div style="color:#555;">Vous recevez aujourd'hui une <strong>sélection de compagnies triées à la main</strong> par notre équipe, adaptées à votre projet. Toutes portent notre <strong>badge qualité</strong> ✅.</div>
      </div>

      <div style="margin:10px 0;">
        <div style="font-weight:700;color:#222;margin-bottom:2px;">Contact direct avec les compagnies</div>
        <div style="color:#555;">Vous échangez <strong>directement avec les compagnies</strong> pour vos demandes de renseignements, disponibilités, devis et contrat. <strong>Notre équipe s'arrête à la sélection premium : la suite se joue entre vous et les artistes, sans intermédiaire.</strong></div>
      </div>

      <div style="margin:10px 0;">
        <div style="font-weight:700;color:#222;margin-bottom:2px;">🌍 Annonce active 10 jours</div>
        <div style="color:#555;">Par ailleurs, vous recevrez d'autres propositions spontanées, en plus de notre sélection — mais celles-ci <strong>ne sont pas filtrées par nos services</strong> et ne portent pas forcément notre <strong>badge qualité</strong>.</div>
      </div>

      <div style="margin:10px 0 0 0;">
        <div style="font-weight:700;color:#222;margin-bottom:2px;">⏱️ Désactivation automatique</div>
        <div style="color:#555;">Après ces 10 jours, votre annonce se désactive pour vous éviter tout mail intempestif.</div>
      </div>
    </div>

    <div style="background:#f5f5f5;padding:12px 14px;border-radius:6px;margin-top:18px;font-size:0.88em;color:#555;">
      <strong>Astuce :</strong> n'hésitez pas à contacter directement les artistes qui vous intéressent
      pour échanger sur les détails (devis, disponibilités, options). Il est aussi préférable d'<strong>ouvrir un compte</strong>
      sur la plateforme : cela vous permet de gérer vos annonces bien plus facilement (rectification, duplication, historique, extinction).
    </div>

    <div style="background:#eef7ee;border-left:4px solid #4caf50;padding:12px 14px;border-radius:6px;margin-top:14px;font-size:0.9em;color:#2e5d2e;">
      <strong>Vous avez choisi une compagnie ?</strong> Répondez simplement à cet email en nous indiquant
      laquelle&nbsp;: nous retirerons aussitôt votre annonce afin de ne plus vous solliciter inutilement.
    </div>

    <p style="margin-top:20px;font-size:0.95em;color:#333;">
      Nous vous souhaitons une <strong>belle réussite pour vos festivités</strong>, en espérant y avoir contribué.
    </p>
    <p style="margin-top:14px;font-size:0.95em;color:#333;">
      Bien à vous,<br>
      <strong>Jean</strong>
    </p>

    <p style="text-align:center;margin-top:22px;color:#888;font-size:0.85em;">
      Spectacle'ment Vôtre<br>
      <a href="https://www.spectacleanimation.fr" style="color:#8b1e1e;text-decoration:none;">spectacleanimation.fr</a>
      &nbsp;·&nbsp;<a href="mailto:laureline@spectacleanimation.fr" style="color:#8b1e1e;text-decoration:none;">laureline@spectacleanimation.fr</a>
    </p>
  </div>
</body>
</html>"""

        admin_email = current_app.config.get("MAIL_USERNAME", "laureline@spectacleanimation.fr")
        msg = MailMessage(
            subject=f"Votre demande a été transmise à {nb} artiste{'s' if nb > 1 else ''}",
            recipients=[demande.contact_email],
        )
        msg.html = body_html
        current_app.mail.send(msg)
        print(f"[RECAP] ✅ Récap envoyé à organisateur {demande.contact_email} ({nb} fiches)")
        # Copie admin : MAIL_USERNAME + admin connecté (si fourni et différent)
        # Dédoublonnage + on ne renvoie pas au demandeur.
        admin_targets = []
        for candidate in (admin_email, admin_email_extra):
            if not candidate:
                continue
            c = candidate.strip().lower()
            if not c or c == (demande.contact_email or "").strip().lower():
                continue
            if c not in [t.lower() for t in admin_targets]:
                admin_targets.append(candidate.strip())
        for target in admin_targets:
            try:
                admin_copy = MailMessage(
                    subject=f"[COPIE ADMIN] Récap transmis à {demande.contact_email} — {nb} fiche(s)",
                    recipients=[target],
                )
                admin_copy.html = body_html
                current_app.mail.send(admin_copy)
                print(f"[RECAP] ✅ Copie admin envoyée à {target}")
            except Exception as ae:
                print(f"[RECAP] ⚠️ Copie admin à {target} échouée (non bloquant): {ae}")
        return (True, None)
    except Exception as e:
        err = str(e)
        print(f"[RECAP] ⚠️ Erreur envoi récap organisateur: {err}")
        # Message court, orienté diagnostic pour l'admin
        if "535" in err or "Authentication failed" in err or "authentification" in err.lower():
            return (False, "Authentification SMTP refusée (535). Vérifier MAIL_USERNAME / MAIL_PASSWORD.")
        if "550" in err or "554" in err:
            return (False, f"Serveur SMTP a refusé le mail : {err[:160]}")
        return (False, f"Erreur envoi : {err[:200]}")


def notify_admin_show_deletion(reason, items, owner_info=None):
    """Envoie un e-mail d'alerte à l'admin quand une ou plusieurs fiches (ou un
    compte et ses fiches) sont supprimées.

    - reason : texte court décrivant le contexte (ex. "Fiche supprimée (admin)").
    - items  : liste de dict {id, title, raison_sociale, category, region}.
    - owner_info : dict {username, email} du propriétaire, ou None.

    Doit être appelée DANS un contexte d'application (current_app disponible).
    Les données doivent être capturées AVANT la suppression effective en base.
    Ne lève jamais d'exception (échec d'envoi non bloquant).
    """
    try:
        if MailMessage is None:
            return False
        if not getattr(current_app, "mail", None):
            return False
        if not current_app.config.get("MAIL_USERNAME") or not current_app.config.get("MAIL_PASSWORD"):
            return False
        admin_email = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
        if not admin_email:
            return False

        from markupsafe import escape

        items = items or []
        nb = len(items)
        rows = ""
        for it in items:
            sid = escape(str(it.get("id", "") or ""))
            titre = escape(it.get("title") or "(sans titre)")
            rs = escape(it.get("raison_sociale") or "")
            cat = escape(it.get("category") or "")
            reg = escape(it.get("region") or "")
            rows += (
                "<tr>"
                f"<td style='padding:6px 10px;border:1px solid #eee;'>#{sid}</td>"
                f"<td style='padding:6px 10px;border:1px solid #eee;'><strong>{titre}</strong></td>"
                f"<td style='padding:6px 10px;border:1px solid #eee;'>{rs}</td>"
                f"<td style='padding:6px 10px;border:1px solid #eee;'>{cat} · {reg}</td>"
                "</tr>"
            )
        table_block = ""
        if rows:
            table_block = (
                "<table style='border-collapse:collapse;width:100%;margin-top:8px;font-size:14px;'>"
                "<tr style='background:#f5f5f5;'>"
                "<th style='padding:6px 10px;border:1px solid #eee;text-align:left;'>ID</th>"
                "<th style='padding:6px 10px;border:1px solid #eee;text-align:left;'>Titre</th>"
                "<th style='padding:6px 10px;border:1px solid #eee;text-align:left;'>Compagnie</th>"
                "<th style='padding:6px 10px;border:1px solid #eee;text-align:left;'>Catégorie · Région</th>"
                "</tr>"
                f"{rows}</table>"
            )
        else:
            table_block = "<p style='color:#666;margin:8px 0 0;'>Aucune fiche associée.</p>"

        owner_block = ""
        if owner_info:
            uname = escape(owner_info.get("username") or "")
            uemail = escape(owner_info.get("email") or "")
            owner_block = (
                f"<p style='margin:0 0 12px;'>Compte concerné : "
                f"<strong>{uname}</strong>"
                + (f" — {uemail}" if uemail else "")
                + "</p>"
            )

        reason_safe = escape(reason or "Suppression de fiche")
        now_str = datetime.utcnow().strftime("%d/%m/%Y %H:%M UTC")
        # Si aucune fiche (ex. compte inactif jamais utilisé), l'e-mail parle
        # du compte supprimé et n'affiche pas de tableau "0 fiche".
        if nb == 0:
            fiches_block = (
                "<p style='margin:0 0 4px;color:#666;'>"
                "Ce compte ne possédait <strong>aucune fiche publiée</strong>.</p>"
            )
            subject = f"{reason_safe} (compte sans fiche)"
        else:
            fiches_block = (
                f"<p style='margin:0 0 4px;'><strong>Fiche(s) supprimée(s) ({nb}) :</strong></p>"
                f"{table_block}"
            )
            subject = f"{reason_safe} ({nb} fiche{'s' if nb != 1 else ''})"
        body_html = f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;color:#333;max-width:640px;margin:0 auto;">
  <div style="background:linear-gradient(135deg,#b71c1c,#e53935);padding:20px;text-align:center;border-radius:8px 8px 0 0;">
    <h2 style="color:#fff;margin:0;">Suppression sur Spectacle'ment VØtre</h2>
  </div>
  <div style="background:#f9f9f9;padding:24px;border-radius:0 0 8px 8px;border:1px solid #e0e0e0;">
    <p style="margin:0 0 12px;"><strong>Motif :</strong> {reason_safe}</p>
    {owner_block}
    {fiches_block}
    <p style="color:#999;font-size:12px;margin-top:20px;">Notification automatique — {now_str}</p>
  </div>
</body></html>"""

        msg = MailMessage(subject=subject, recipients=[admin_email])
        msg.html = body_html
        current_app.mail.send(msg)
        print(f"[NOTIF ADMIN] ✅ Alerte suppression envoyée à {admin_email} ({reason})")
        return True
    except Exception as e:
        print(f"[NOTIF ADMIN] ⚠️ Alerte suppression non envoyée (non bloquant): {e}")
        return False


def notify_admin_self_deletion(user_snapshot, shows_info, stats=None):
    """Alerte e-mail dédiée à l'admin quand un utilisateur supprime lui-même
    son compte via /mon-compte/supprimer (design distinct de la suppression admin).

    - user_snapshot : dict avec username, email, raison_sociale, ville,
      code_postal, region, is_organisateur, created_at (str formatée).
    - shows_info : liste des fiches supprimées [{id, title, category, region}, ...].
    - stats : dict optionnel {nb_shows, nb_messages, nb_conversations, nb_demandes}.

    Doit être appelée DANS un contexte d'application. Ne lève jamais.
    """
    try:
        if MailMessage is None:
            return False
        if not getattr(current_app, "mail", None):
            return False
        if not current_app.config.get("MAIL_USERNAME") or not current_app.config.get("MAIL_PASSWORD"):
            return False
        admin_email = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
        if not admin_email:
            return False

        from markupsafe import escape

        u = user_snapshot or {}
        username = escape(u.get("username") or "?")
        email = escape(u.get("email") or "—")
        raison_sociale = escape(u.get("raison_sociale") or "—")
        ville = escape(u.get("ville") or "—")
        cp = escape(u.get("code_postal") or "")
        region = escape(u.get("region") or "—")
        is_orga = bool(u.get("is_organisateur"))
        created_at = escape(u.get("created_at") or "—")

        type_compte = "Organisateur" if is_orga else "Compagnie / Artiste"
        localisation = f"{ville}" + (f" ({cp})" if cp else "") + f" — {region}"

        stats = stats or {}
        nb_shows = int(stats.get("nb_shows") or 0)
        nb_messages = int(stats.get("nb_messages") or 0)
        nb_conversations = int(stats.get("nb_conversations") or 0)
        nb_demandes = int(stats.get("nb_demandes") or 0)

        # Tableau des spectacles supprimés
        shows_info = shows_info or []
        rows = ""
        for it in shows_info:
            sid = escape(str(it.get("id") or ""))
            titre = escape(it.get("title") or "(sans titre)")
            cat = escape(it.get("category") or "")
            reg = escape(it.get("region") or "")
            rows += (
                "<tr>"
                f"<td style='padding:6px 10px;border:1px solid #eee;'>#{sid}</td>"
                f"<td style='padding:6px 10px;border:1px solid #eee;'><strong>{titre}</strong></td>"
                f"<td style='padding:6px 10px;border:1px solid #eee;'>{cat} · {reg}</td>"
                "</tr>"
            )
        if rows:
            shows_block = (
                f"<p style='margin:14px 0 6px;'><strong>Spectacles supprimés ({nb_shows}) :</strong></p>"
                "<table style='border-collapse:collapse;width:100%;font-size:14px;'>"
                "<tr style='background:#fff3e0;'>"
                "<th style='padding:6px 10px;border:1px solid #eee;text-align:left;'>ID</th>"
                "<th style='padding:6px 10px;border:1px solid #eee;text-align:left;'>Titre</th>"
                "<th style='padding:6px 10px;border:1px solid #eee;text-align:left;'>Catégorie · Région</th>"
                "</tr>"
                f"{rows}</table>"
            )
        else:
            shows_block = (
                "<p style='margin:14px 0 6px;color:#666;'>"
                "Ce compte ne possédait <strong>aucun spectacle publié</strong>.</p>"
            )

        now_str = datetime.utcnow().strftime("%d/%m/%Y %H:%M UTC")
        subject = f"Auto-suppression : le compte « {u.get('username') or '?'} » a quitté la plateforme"

        body_html = f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;color:#333;max-width:640px;margin:0 auto;background:#f4f6fa;padding:20px;">
  <div style="background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,0.08);">
    <div style="background:linear-gradient(135deg,#ef6c00,#f57c00);padding:22px;text-align:center;color:#fff;">
      <h2 style="margin:0;font-size:1.3em;">Un utilisateur a supprimé son compte</h2>
      <p style="margin:6px 0 0 0;font-size:0.95em;opacity:0.95;">Action volontaire à l'initiative de l'utilisateur</p>
    </div>
    <div style="padding:22px 26px;">
      <div style="background:#fff8e1;border-left:4px solid #ef6c00;padding:14px 16px;border-radius:6px;margin:0 0 16px 0;">
        <p style="margin:0 0 6px 0;"><strong>Type de compte :</strong> {type_compte}</p>
        <p style="margin:0 0 6px 0;"><strong>Nom d'utilisateur :</strong> {username}</p>
        <p style="margin:0 0 6px 0;"><strong>Raison sociale :</strong> {raison_sociale}</p>
        <p style="margin:0 0 6px 0;"><strong>Email :</strong> {email}</p>
        <p style="margin:0 0 6px 0;"><strong>Localisation :</strong> {localisation}</p>
        <p style="margin:0;"><strong>Inscrit le :</strong> {created_at}</p>
      </div>

      <table style="width:100%;border-collapse:collapse;margin:6px 0 10px 0;font-size:14px;">
        <tr>
          <td style="padding:8px 10px;background:#f5f5f5;border:1px solid #eee;text-align:center;width:25%;">
            <div style="font-size:1.3em;font-weight:700;color:#ef6c00;">{nb_shows}</div>
            <div style="color:#666;font-size:0.85em;">Spectacle{'s' if nb_shows > 1 else ''}</div>
          </td>
          <td style="padding:8px 10px;background:#f5f5f5;border:1px solid #eee;text-align:center;width:25%;">
            <div style="font-size:1.3em;font-weight:700;color:#ef6c00;">{nb_conversations}</div>
            <div style="color:#666;font-size:0.85em;">Conversation{'s' if nb_conversations > 1 else ''}</div>
          </td>
          <td style="padding:8px 10px;background:#f5f5f5;border:1px solid #eee;text-align:center;width:25%;">
            <div style="font-size:1.3em;font-weight:700;color:#ef6c00;">{nb_messages}</div>
            <div style="color:#666;font-size:0.85em;">Message{'s' if nb_messages > 1 else ''}</div>
          </td>
          <td style="padding:8px 10px;background:#f5f5f5;border:1px solid #eee;text-align:center;width:25%;">
            <div style="font-size:1.3em;font-weight:700;color:#ef6c00;">{nb_demandes}</div>
            <div style="color:#666;font-size:0.85em;">Demande{'s' if nb_demandes > 1 else ''}</div>
          </td>
        </tr>
      </table>

      {shows_block}

      <p style="color:#666;font-size:12px;margin-top:20px;border-top:1px solid #eee;padding-top:12px;">
        Cette suppression est <strong>définitive et volontaire</strong>. Les données du compte
        ont été effacées ; les demandes d'animation éventuelles ont été anonymisées.<br>
        Notification automatique — {now_str}
      </p>
    </div>
  </div>
</body></html>"""

        msg = MailMessage(subject=subject, recipients=[admin_email])  # type: ignore[arg-type]
        msg.html = body_html  # type: ignore[assignment]
        current_app.mail.send(msg)  # type: ignore[attr-defined]
        print(f"[NOTIF ADMIN] ✅ Alerte auto-suppression envoyée à {admin_email} ({u.get('username')})")
        return True
    except Exception as e:
        print(f"[NOTIF ADMIN] ⚠️ Alerte auto-suppression non envoyée (non bloquant): {e}")
        return False


# -----------------------------------------------------
# Routes
# -----------------------------------------------------
def _limite_pages_publiques(app: Flask, regle: str):
    """Limite par IP pour les pages de listing/recherche (anti-aspiration). No-op si le limiteur est inactif."""
    limiter_actif = getattr(app, "limiter", None)
    if limiter_actif is None:
        return lambda f: f
    return limiter_actif.limit(regle)


_TENTATIVES_CONNEXION_MAX = 5
_DUREE_BLOCAGE_CONNEXION = 15 * 60
_DUREE_SESSION = timedelta(hours=8)


def _echecs_recents(username: str) -> list:
    """Échecs de connexion d'un compte dans la fenêtre de blocage (les plus anciens sont purgés)."""
    echecs = current_app.extensions.setdefault("echecs_connexion", {})
    cle = username.lower()
    maintenant = time.time()
    recents = [t for t in echecs.get(cle, []) if maintenant - t < _DUREE_BLOCAGE_CONNEXION]
    if recents:
        echecs[cle] = recents
    else:
        echecs.pop(cle, None)
    return recents


def _compte_bloque(username: str) -> bool:
    return len(_echecs_recents(username)) >= _TENTATIVES_CONNEXION_MAX


def _enregistrer_echec_connexion(username: str) -> None:
    current_app.extensions.setdefault("echecs_connexion", {})[username.lower()] = _echecs_recents(username) + [time.time()]


def _effacer_echecs_connexion(username: str) -> None:
    current_app.extensions.setdefault("echecs_connexion", {}).pop(username.lower(), None)


_DUREE_ATTENTE_2FA = 5 * 60
_DUREE_APPAREIL_CONFIANCE = timedelta(days=30)
_NOM_COOKIE_APPAREIL = "appareil_confiance"


def _hash_jeton(jeton: str) -> str:
    return hashlib.sha256(jeton.encode()).hexdigest()


def _utilisateur_2fa_en_attente():
    """Utilisateur dont le mot de passe est valide et qui doit encore saisir son code 2FA (expire après 5 min)."""
    user_id = session.get("2fa_user_id")
    if not user_id or time.time() - session.get("2fa_debut", 0) > _DUREE_ATTENTE_2FA:
        for cle in ("2fa_user_id", "2fa_debut", "2fa_next"):
            session.pop(cle, None)
        return None
    return db.session.get(User, user_id)


def _appareil_de_confiance(user) -> bool:
    jeton = request.cookies.get(_NOM_COOKIE_APPAREIL)
    if not jeton:
        return False
    appareil = AppareilConfiance.query.filter_by(user_id=user.id, token_hash=_hash_jeton(jeton)).first()
    return bool(appareil and appareil.expires_at > datetime.utcnow())


def _memoriser_appareil(response, user) -> None:
    """Pose un cookie d'appareil de confiance ; seul son hash est enregistré en base."""
    jeton = secrets.token_urlsafe(32)
    maintenant = datetime.utcnow()
    AppareilConfiance.query.filter(AppareilConfiance.expires_at < maintenant).delete()
    db.session.add(AppareilConfiance(
        user_id=user.id,
        token_hash=_hash_jeton(jeton),
        expires_at=maintenant + _DUREE_APPAREIL_CONFIANCE,
    ))
    db.session.commit()
    response.set_cookie(
        _NOM_COOKIE_APPAREIL,
        jeton,
        max_age=int(_DUREE_APPAREIL_CONFIANCE.total_seconds()),
        httponly=True,
        samesite="Lax",
        secure=current_app.config.get("SESSION_COOKIE_SECURE", False),
    )


def _revoquer_appareils_confiance(user) -> None:
    """Supprime les appareils de confiance (à appeler avant commit lors d'un changement de mot de passe ou de 2FA)."""
    AppareilConfiance.query.filter_by(user_id=user.id).delete()


def _url_suivante_sure(next_url):
    """Accepte uniquement une URL relative au site (protection contre l'open redirect)."""
    from urllib.parse import urlparse
    if not next_url:
        return None
    parsed = urlparse(next_url)
    if not parsed.netloc and next_url.startswith('/') and '//' not in next_url:
        return next_url
    return None


def _redirection_apres_connexion(user, next_url=None):
    if next_url:
        return redirect(next_url)
    if user.is_admin:
        return redirect(url_for("admin_dashboard"))
    if getattr(user, "is_organisateur", False):
        return redirect(url_for("mes_demandes"))
    return redirect(url_for("company_dashboard"))


def _qr_code_base64(contenu: str) -> str:
    image = qrcode.make(contenu)
    tampon = io.BytesIO()
    image.save(tampon, format="PNG")
    return base64.b64encode(tampon.getvalue()).decode()


_FICHES_PIEGE = (
    "Compagnie Les Lanternes Imaginaires",
    "Théâtre du Pont Suspendu Fictif",
    "Les Marionnettes de la Lune Basse",
    "Atelier Clown Sans Frontière Inventée",
    "Cirque du Vent Figuré",
)


def _adresse_visiteur() -> str:
    xff = request.headers.get("X-Forwarded-For", "")
    if xff:
        return xff.split(",")[-1].strip()
    return request.remote_addr or "inconnu"


def _jeton_piege(adresse: str, user_agent: str) -> str:
    """Jeton propre à un visiteur et à un jour : inscrit dans la page piège et dans les logs."""
    import hashlib
    import hmac
    from datetime import datetime as _dt
    cle = current_app.config["SECRET_KEY"].encode()
    message = f"{adresse}|{user_agent}|{_dt.utcnow():%Y-%m-%d}".encode()
    empreinte = hmac.new(cle, b"piege|" + message, hashlib.sha256).hexdigest()[:8].upper()
    return f"{empreinte[:4]}-{empreinte[4:]}"


_JOURS_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MOIS_FR = [
    "janvier", "février", "mars", "avril", "mai", "juin", "juillet",
    "août", "septembre", "octobre", "novembre", "décembre",
]


def _date_en_lettres(d: datetime) -> str:
    """Date française en toutes lettres pour le mois et le jour, ex. « mardi 15 décembre 2026 »."""
    return f"{_JOURS_FR[d.weekday()]} {d.day} {_MOIS_FR[d.month - 1]} {d.year}"


def register_routes(app: Flask) -> None:
    limite_pages_publiques = functools.partial(_limite_pages_publiques, app)

    # ---------------------------
    # API - Suggestions SEO Intelligence Artificielle
    # ---------------------------
    @app.route("/api/seo-suggest", methods=["POST"])
    def api_seo_suggest():
        """API endpoint pour obtenir des suggestions SEO intelligentes en temps réel."""
        try:
            data = request.get_json() or {}
            title = data.get("title", "").strip()
            category = data.get("category", "").strip()
            location = data.get("location", "").strip()
            age_range = data.get("age_range", "").strip()
            
            if not title:
                return jsonify({"error": "Titre requis"}), 400
            
            # Obtenir les suggestions SEO optimisées
            result = optimize_title_seo(title, category, location, age_range)
            
            return jsonify({
                "success": True,
                "data": result
            }), 200
            
        except Exception as e:
            app.logger.exception(f"Erreur API SEO: {e}")
            return jsonify({"error": "Erreur serveur"}), 500
    
    # ---------------------------
    # API - Communes d'un code postal (auto-remplissage ville/dept/region)
    # ---------------------------
    @app.route("/api/cp-communes", methods=["GET"])
    def api_cp_communes():
        from utils.geo import communes_from_cp
        cp = (request.args.get("cp") or "").strip()
        if len(cp) != 5 or not cp.isdigit():
            return jsonify({"error": "Code postal invalide"}), 400
        communes = communes_from_cp(cp)
        if communes is None:
            return jsonify({"error": "Service géographique indisponible"}), 503
        return jsonify({"communes": communes}), 200

    # ---------------------------
    # Route de test d'envoi de mail (à la fin pour éviter les erreurs)
    # ---------------------------
    @app.route("/test-mail")
    def test_mail():
        if not hasattr(app, "mail") or not app.mail:
            return "Mail non configuré.", 500
        try:
            msg = MailMessage(
                subject="Test d'envoi de mail",
                recipients=[app.config.get("MAIL_DEFAULT_SENDER")],
                body="Ceci est un test d'envoi de mail depuis Flask-Spectacles."
            )
            app.mail.send(msg)
            print("[MAIL] Test d'envoi réussi vers :", app.config.get("MAIL_DEFAULT_SENDER"))
            return f"Mail de test envoyé à {app.config.get('MAIL_DEFAULT_SENDER')} !", 200
        except Exception as e:
            print("[MAIL] Test d'envoi échoué :", e)
            return f"Erreur lors de l'envoi du mail : {e}", 500
    # ---------------------------
    # Auth
    # ---------------------------
    @app.route("/register", methods=["GET", "POST"])
    def register():
        # Protection anti-bot
        if _is_suspicious_request():
            flash("Requête suspecte détectée.", "danger")
            return redirect(url_for("home"))
            
        if request.method == "POST":
            # Honeypot anti-bot : si le champ "website" est rempli, c'est un bot
            if request.form.get("website", ""):
                # Simuler un succès pour ne pas alerter le bot
                flash("Votre compte a été créé avec succès.", "success")
                return redirect(url_for("login"))

            username = request.form.get("username", "").strip()
            password = request.form.get("password", "").strip()
            email = request.form.get("email", "").strip()
            telephone = request.form.get("telephone", "").strip()
            raison_sociale = request.form.get("raison_sociale", "").strip()
            region = fix_mojibake(request.form.get("region", "").strip())
            code_postal = request.form.get("code_postal", "").strip()
            ville = fix_mojibake(request.form.get("ville", "").strip())
            departement = fix_mojibake(request.form.get("departement", "").strip())
            site_internet = request.form.get("site_internet", "").strip()

            if not username or not password or not email:
                flash("Veuillez remplir tous les champs obligatoires.", "danger")
                return render_template("register.html")

            if not raison_sociale:
                flash("La raison sociale est obligatoire.", "danger")
                return render_template("register.html")

            if not region:
                flash("La région est obligatoire.", "danger")
                return render_template("register.html")

            # Validation du mot de passe (minimum 6 caractères)
            if len(password) < 6:
                flash("Le mot de passe doit contenir au moins 6 caractères.", "danger")
                return render_template("register.html")

            # Vérifier si le nom d'utilisateur existe déjà
            existing_user = User.query.filter_by(username=username).first()
            if existing_user:
                flash("Ce nom d'utilisateur est déjà utilisé. Si c'est votre compte, essayez de vous connecter ou utilisez 'Mot de passe oublié'.", "warning")
                return render_template("register.html")
            
            # Vérifier si l'email existe déjà
            if email:
                existing_email = User.query.filter_by(email=email).first()
                if existing_email:
                    flash("Cette adresse email est déjà utilisée. Si c'est votre compte, essayez de vous connecter ou utilisez 'Mot de passe oublié'.", "warning")
                    return render_template("register.html")

            try:
                user = User(
                    username=username,
                    email=email or None,
                    raison_sociale=raison_sociale or None,
                    region=region or None,
                    code_postal=code_postal or None,
                    ville=ville or None,
                    departement=departement or None,
                    telephone=telephone or None,
                    site_internet=site_internet or None,
                )
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                # Infos légales optionnelles → attribution auto du badge Cie Pro
                _try_grant_cie_pro(
                    user,
                    request.form.get("siret", ""),
                    request.form.get("licence_spectacle", ""),
                    context_show=None,
                    trigger_source="Inscription (/register)",
                )
                db.session.commit()

                # Envoi d'un email à l'admin avec le pédigrée du nouvel utilisateur
                if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
                    try:
                        to_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                        body = (
                            f"Nouvelle inscription utilisateur :\n\n"
                            f"Nom d'utilisateur : {username}\n"
                            f"Email : {email}\n"
                            f"Téléphone : {telephone}\n"
                            f"Raison sociale : {raison_sociale}\n"
                            f"Région : {region}\n"
                            f"Site internet : {site_internet}\n"
                        )
                        msg = MailMessage(subject="Nouvelle inscription utilisateur", recipients=[to_addr])  # type: ignore[arg-type]
                        msg.body = body  # type: ignore[assignment]
                        current_app.mail.send(msg)  # type: ignore[attr-defined]
                        current_app.logger.info(f"[MAIL] ✓ Email envoyé à l'admin pour inscription de {username}")
                    except Exception as e:
                        current_app.logger.error(f"[MAIL] ✗ Envoi impossible (inscription admin): {e}")
                        print("[MAIL] envoi impossible (inscription admin):", e)
                    
                    # Envoi d'un email de bienvenue à l'utilisateur
                    if email:
                        try:
                            body_html = f"""
<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta http-equiv="X-UA-Compatible" content="IE=edge">
    <title>Bienvenue sur Spectacle'ment VØtre</title>
    <style>
        body {{ margin:0; padding:0; background-color:#eef0f4; -webkit-text-size-adjust:100%; -ms-text-size-adjust:100%; }}
        table {{ border-collapse:collapse; mso-table-lspace:0pt; mso-table-rspace:0pt; }}
        img {{ border:0; height:auto; line-height:100%; outline:none; text-decoration:none; -ms-interpolation-mode:bicubic; }}
        a {{ text-decoration:none; }}
        @media only screen and (max-width:600px) {{
            .container {{ width:100% !important; border-radius:0 !important; }}
            .px {{ padding-left:22px !important; padding-right:22px !important; }}
            .btn-stack {{ display:block !important; width:100% !important; }}
            .btn-stack a {{ display:block !important; }}
            .hero-h1 {{ font-size:24px !important; }}
        }}
    </style>
</head>
<body style="margin:0; padding:0; background-color:#eef0f4; font-family:'Segoe UI',Arial,Helvetica,sans-serif; color:#2d2d2d;">
    <div style="display:none; max-height:0; overflow:hidden; mso-hide:all; opacity:0; color:#eef0f4;">Votre compte est créé — publiez vos spectacles gratuitement sur Spectacle'ment VØtre.</div>

    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#eef0f4;">
        <tr>
            <td align="center" style="padding:26px 12px;">

                <table role="presentation" class="container" width="600" cellpadding="0" cellspacing="0" border="0" style="width:600px; max-width:600px; background-color:#ffffff; border-radius:16px; overflow:hidden;">

                    <!-- Header -->
                    <tr>
                        <td bgcolor="#1b2a4e" style="background-color:#1b2a4e; background-image:linear-gradient(135deg,#1b2a4e 0%,#4a1d6e 55%,#6a1b9a 100%); padding:36px 30px 34px 30px; text-align:center;">
                            <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment VØtre" width="200" style="width:200px; max-width:200px; height:auto; display:inline-block;">
                        </td>
                    </tr>
                    <tr><td style="height:5px; background-color:#f57f17; font-size:0; line-height:0;">&nbsp;</td></tr>

                    <!-- Hero -->
                    <tr>
                        <td class="px" style="padding:34px 44px 6px 44px; text-align:center;">
                            <h1 class="hero-h1" style="margin:0 0 8px 0; font-size:28px; line-height:1.25; color:#1b2a4e; font-weight:800;">Bonjour {username},</h1>
                            <p style="margin:0; font-size:16px; font-weight:700; color:#6a1b9a;">Bienvenue sur Spectacle'ment VØtre !</p>
                        </td>
                    </tr>

                    <!-- Intro -->
                    <tr>
                        <td class="px" style="padding:18px 44px 0 44px; font-size:15px; line-height:1.65; color:#3a3a3a; text-align:center;">
                            <p style="margin:0;">Votre compte a été créé avec succès. Vous pouvez maintenant vous connecter et, <strong>après publication de votre spectacle</strong>&nbsp;:</p>
                        </td>
                    </tr>

                    <!-- Info block (aligné mail validation spectacle) -->
                    <tr>
                        <td class="px" style="padding:20px 44px 4px 44px;">
                            <div style="background:#f8f9fa; border-left:4px solid #667eea; padding:18px 22px; border-radius:8px;">
                                <p style="margin:0 0 10px 0; font-size:15px; color:#333; line-height:1.6;">Vous bénéficiez désormais&nbsp;:</p>
                                <ul style="margin:0 0 14px 20px; padding:0; font-size:14px; color:#333; line-height:1.7;">
                                    <li>d'une visibilité auprès de nos <strong>partenaires</strong> (mairies, écoles, CSE, centres culturels…)</li>
                                    <li>de la promotion via nos <strong>envois de plus de 10&nbsp;000 emails annuels</strong></li>
                                    <li>de la promotion <strong>quotidienne</strong> sur les <strong>réseaux sociaux</strong> de la plateforme</li>
                                    <li>de nos <strong>campagnes publicitaires mensuelles et annuelles</strong></li>
                                    <li>de <strong>demandes de devis en direct</strong>, sans commission, de nos partenaires</li>
                                </ul>
                                <p style="margin:0 0 12px 0; font-size:15px; color:#333; line-height:1.6;"><strong>Au niveau national</strong>, votre compagnie bénéficie également d'une <strong>visibilité accrue</strong> sur toute la France.</p>
                                <p style="margin:0; font-size:13px; color:#666; line-height:1.6; font-style:italic;">C'est en accompagnant les compagnies qui le souhaitent dans l'édition des contrats de cession, des feuilles de route, des contrats de travail et des factures, ainsi que dans le suivi de vos contrats dans leur intégralité, et grâce à nos services optionnels annexes que nous pérennisons ce modèle et assurons l'entretien du site.</p>
                            </div>
                        </td>
                    </tr>

                    <!-- CTA -->
                    <tr>
                        <td class="px" style="padding:24px 44px 8px 44px; text-align:center;">
                            <table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center" style="margin:0 auto;">
                                <tr>
                                    <td class="btn-stack" style="padding:6px;">
                                        <a href="https://www.spectacleanimation.fr/submit" style="display:inline-block; background-color:#6a1b9a; color:#ffffff; font-size:15px; font-weight:700; line-height:1; padding:15px 30px; border-radius:8px;">Publiez votre spectacle</a>
                                    </td>
                                    <td class="btn-stack" style="padding:6px;">
                                        <a href="https://www.spectacleanimation.fr/login" style="display:inline-block; background-color:#ffffff; color:#6a1b9a; font-size:15px; font-weight:700; line-height:1; padding:13px 28px; border-radius:8px; border:2px solid #6a1b9a;">Se connecter</a>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Username chip -->
                    <tr>
                        <td class="px" style="padding:10px 44px 4px 44px; text-align:center;">
                            <table role="presentation" cellpadding="0" cellspacing="0" border="0" align="center" style="margin:0 auto;">
                                <tr>
                                    <td style="background-color:#f3eef8; border:1px solid #e2d6ef; border-radius:8px; padding:10px 18px; font-size:14px; color:#4a4a4a;">
                                        <strong style="color:#6a1b9a;">Nom d'utilisateur :</strong> {username}
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Green card -->
                    <tr>
                        <td class="px" style="padding:16px 44px 0 44px;">
                            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#e8f5e9; border-radius:10px;">
                                <tr>
                                    <td width="6" bgcolor="#2e7d32" style="background-color:#2e7d32; font-size:0; line-height:0;">&nbsp;</td>
                                    <td style="padding:18px 22px;">
                                        <p style="margin:0 0 10px 0; color:#2e7d32; font-size:16px; font-weight:700;">Pourquoi c'est efficace ?</p>
                                        <p style="margin:0 0 10px 0; font-size:14px; color:#4a4a4a; line-height:1.65;">Spectacle'ment VØtre fonctionne comme un <strong>annuaire national de référence</strong> : plus il y a de spectacles publiés, plus les <strong>mairies, écoles, CSE, agences et organisateurs</strong> prennent l'habitude d'y chercher leurs animations.</p>
                                        <p style="margin:0; font-size:14px; color:#4a4a4a; line-height:1.65;"><strong>Au niveau local</strong>, votre département gagne en visibilité à mesure que des compagnies de la région s'y inscrivent : les acteurs culturels de chez vous tombent alors sur <strong>votre profil en priorité</strong>.</p>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Admin card -->
                    <tr>
                        <td class="px" style="padding:16px 44px 0 44px;">
                            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#faf7fd; border:1px solid #ece2f6; border-radius:10px;">
                                <tr>
                                    <td style="padding:20px 24px;">
                                        <p style="margin:0 0 10px 0; color:#6a1b9a; font-size:16px; font-weight:700;">Besoin d'aide pour votre administration ?</p>
                                        <p style="margin:0 0 12px 0; font-size:14px; color:#4a4a4a; line-height:1.65;">Spectacle'ment VØtre ne se limite pas à la visibilité ! Depuis plus de 30 ans, nous accompagnons les compagnies de spectacle vivant dans leur administration artistique :</p>
                                        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                                            <tr><td width="26" valign="top" style="padding:3px 0; font-size:15px; color:#6a1b9a;"></td><td style="padding:3px 0; font-size:14px; color:#4a4a4a; line-height:1.5;">Contrats de cession et contrats de travail</td></tr>
                                            <tr><td width="26" valign="top" style="padding:3px 0; font-size:15px; color:#6a1b9a;"></td><td style="padding:3px 0; font-size:14px; color:#4a4a4a; line-height:1.5;">Feuilles de route et suivi des documents</td></tr>
                                            <tr><td width="26" valign="top" style="padding:3px 0; font-size:15px; color:#6a1b9a;"></td><td style="padding:3px 0; font-size:14px; color:#4a4a4a; line-height:1.5;">Accompagnement en interne, sans paie ni déclarations sociales</td></tr>
                                        </table>
                                        <p style="margin:16px 0 2px 0; text-align:center;">
                                            <a href="https://spectacleanimation.fr/abonnement-compagnie" style="display:inline-block; background-color:#6a1b9a; color:#ffffff; font-size:14px; font-weight:700; line-height:1; padding:13px 26px; border-radius:8px;">Découvrez nos services</a>
                                        </p>
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Closing -->
                    <tr>
                        <td class="px" style="padding:24px 44px 0 44px; font-size:15px; line-height:1.6; color:#3a3a3a; text-align:center;">
                            <p style="margin:0;">À très bientôt ! </p>
                        </td>
                    </tr>

                    <!-- RGPD -->
                    <tr>
                        <td class="px" style="padding:18px 44px 26px 44px;">
                            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:#f3f4f7; border-radius:8px;">
                                <tr>
                                    <td style="padding:14px 18px; font-size:12.5px; color:#5a5a5a; line-height:1.55; text-align:center;">
                                        <strong>RGPD :</strong> Vous pouvez modifier vos informations ou <strong>supprimer définitivement votre compte à tout moment</strong> depuis votre <a href="https://www.spectacleanimation.fr/profil" style="color:#6a1b9a; font-weight:700;">espace personnel</a> (rubrique « Mes informations »).
                                    </td>
                                </tr>
                            </table>
                        </td>
                    </tr>

                    <!-- Footer -->
                    <tr>
                        <td bgcolor="#1b2a4e" style="background-color:#1b2a4e; padding:24px 30px; text-align:center;">
                            <p style="margin:0 0 4px 0; font-size:15px; font-weight:700; color:#ffffff;">L'équipe Spectacle'ment VØtre</p>
                            <p style="margin:0; font-size:13px;"><a href="mailto:laureline@spectacleanimation.fr" style="color:#c9b6e4; font-weight:600;">laureline@spectacleanimation.fr</a></p>
                        </td>
                    </tr>

                </table>

                <p style="margin:16px auto 0 auto; font-size:11px; color:#9aa0ab; max-width:600px; text-align:center; line-height:1.5;">© Spectacle'ment VØtre — Vous recevez cet email car un compte a été créé avec cette adresse.</p>

            </td>
        </tr>
    </table>
</body>
</html>
"""
                            msg_user = MailMessage(subject="Bienvenue sur Spectacle'ment VØtre !", recipients=[email])  # type: ignore[arg-type]
                            msg_user.html = body_html  # type: ignore[assignment]
                            current_app.mail.send(msg_user)  # type: ignore[attr-defined]
                            current_app.logger.info(f"[MAIL] ✓ Email de bienvenue envoyé à {email}")
                        except Exception as e:
                            current_app.logger.error(f"[MAIL] ✗ Envoi impossible (inscription utilisateur): {e}")
                            print("[MAIL] envoi impossible (inscription utilisateur):", e)
                else:
                    if not getattr(current_app, "mail", None):
                        current_app.logger.warning("[MAIL] ⚠ Flask-Mail non initialisé")
                    elif not current_app.config.get("MAIL_USERNAME"):
                        current_app.logger.warning("[MAIL] ⚠ MAIL_USERNAME non défini")
                    elif not current_app.config.get("MAIL_PASSWORD"):
                        current_app.logger.warning("[MAIL] ⚠ MAIL_PASSWORD non défini")

                # Connexion automatique après inscription
                session["username"] = username
                flash("Bienvenue ! Votre compte a été créé avec succès.", "success")
                return redirect(url_for("company_dashboard"))
            except Exception as e:
                db.session.rollback()
                current_app.logger.error(f"[INSCRIPTION] Erreur lors de la création du compte pour {username}: {e}")
                print(f"[INSCRIPTION] Erreur: {e}")
                flash("Erreur lors de la création du compte. Veuillez réessayer.", "danger")
                return render_template("register.html")

        return render_template("register.html")

    # ---------------------------
    # Inscription organisateur (compte demandeur)
    # ---------------------------
    @app.route("/inscription-organisateur", methods=["GET", "POST"])
    def inscription_organisateur():
        """Formulaire minimal d'inscription pour les demandeurs d'animation
        (mairies, écoles, associations, particuliers).
        Différent de /register (qui cible les compagnies/artistes)."""
        if _is_suspicious_request():
            flash("Requête suspecte détectée.", "danger")
            return redirect(url_for("home"))

        if request.method == "POST":
            # Honeypot anti-bot
            if request.form.get("website", ""):
                flash("Votre compte a été créé avec succès.", "success")
                return redirect(url_for("login"))

            username = request.form.get("username", "").strip()
            email = request.form.get("email", "").strip()
            password = request.form.get("password", "").strip()

            if not username or not email or not password:
                flash("Veuillez remplir tous les champs obligatoires.", "danger")
                return render_template("inscription_organisateur.html")

            if len(password) < 6:
                flash("Le mot de passe doit contenir au moins 6 caractères.", "danger")
                return render_template("inscription_organisateur.html")

            if User.query.filter_by(username=username).first():
                flash("Ce pseudo est déjà utilisé.", "warning")
                return render_template("inscription_organisateur.html")

            if User.query.filter_by(email=email).first():
                flash("Cette adresse email est déjà utilisée.", "warning")
                return render_template("inscription_organisateur.html")

            try:
                user = User(
                    username=username,
                    email=email,
                    is_organisateur=True,
                )
                user.set_password(password)
                db.session.add(user)
                db.session.commit()

                # Notification admin d'une nouvelle inscription organisateur
                if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
                    try:
                        to_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                        body = (
                            f"Nouvelle inscription ORGANISATEUR (demandeur d'animation) :\n\n"
                            f"Nom d'utilisateur : {username}\n"
                            f"Email : {email}\n"
                            f"Type de compte : Organisateur / demandeur\n"
                        )
                        msg = MailMessage(subject="Nouvelle inscription organisateur", recipients=[to_addr])  # type: ignore[arg-type]
                        msg.body = body  # type: ignore[assignment]
                        current_app.mail.send(msg)  # type: ignore[attr-defined]
                        current_app.logger.info(f"[MAIL] ✓ Email envoyé à l'admin pour inscription organisateur de {username}")
                    except Exception as e:
                        current_app.logger.error(f"[MAIL] ✗ Envoi impossible (inscription organisateur admin): {e}")

                session["username"] = username
                flash("✅ Bienvenue ! Votre compte demandeur a été créé.", "success")
                return redirect(url_for("mes_demandes"))
            except Exception as e:
                db.session.rollback()
                current_app.logger.error(f"[INSCRIPTION ORG] Erreur {username}: {e}")
                flash("Erreur lors de la création du compte. Veuillez réessayer.", "danger")
                return render_template("inscription_organisateur.html")

        return render_template("inscription_organisateur.html")

    # ---------------------------
    # Proposition de compte après création anonyme d'une demande (option hybride)
    # ---------------------------
    @app.route("/demande/proposition-compte", methods=["GET", "POST"])
    def demande_proposition_compte():
        """Écran intermédiaire après création anonyme d'une demande.
        Propose : (a) créer un compte rapide et lier la demande, (b) se connecter, (c) continuer sans compte.

        Sécurité : ne fonctionne que si session['pending_demande_id'] a été posé
        juste avant par demande_animation(). Empêche de détourner une demande d'autrui.
        """
        from models.models import DemandeAnimation
        pending_id = session.get("pending_demande_id")
        if not pending_id:
            # Pas de demande en attente → parcours obsolète ou tentative directe
            return redirect(url_for("home"))
        demande = DemandeAnimation.query.get(pending_id)
        if not demande:
            session.pop("pending_demande_id", None)
            return redirect(url_for("home"))
        # Si la demande a déjà un propriétaire, ne pas la réassigner
        if demande.user_id is not None:
            session.pop("pending_demande_id", None)
            flash("✅ Votre demande a bien été envoyée.", "success")
            return redirect(url_for("home"))

        if request.method == "POST":
            action = request.form.get("action", "create")

            # Skip : l'utilisateur choisit de ne pas créer de compte
            if action == "skip":
                session.pop("pending_demande_id", None)
                flash("✅ Votre demande a bien été envoyée ! Elle sera publiée après validation par notre équipe (sous 24h).", "success")
                return redirect(url_for("home"))

            # Créer un compte rapide et lier la demande
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "").strip()
            # L'email est celui de la demande (pré-rempli, non modifiable ici)
            email = (demande.contact_email or "").strip()

            if not username or not password:
                flash("Veuillez remplir le pseudo et le mot de passe.", "danger")
                return render_template("demande_proposition_compte.html", demande=demande)
            if len(password) < 6:
                flash("Le mot de passe doit contenir au moins 6 caractères.", "danger")
                return render_template("demande_proposition_compte.html", demande=demande)
            if User.query.filter_by(username=username).first():
                flash("Ce pseudo est déjà utilisé. Choisissez-en un autre.", "warning")
                return render_template("demande_proposition_compte.html", demande=demande)
            if email and User.query.filter_by(email=email).first():
                flash("Cette adresse email est déjà utilisée. Connectez-vous plutôt.", "warning")
                return render_template("demande_proposition_compte.html", demande=demande)

            try:
                new_user = User(
                    username=username,
                    email=email or None,
                    telephone=demande.telephone or None,
                    raison_sociale=demande.structure or None,
                    region=demande.region or None,
                    code_postal=demande.code_postal or None,
                    ville=demande.lieu_ville or None,
                    departement=demande.departement or None,
                    is_organisateur=True,
                )
                new_user.set_password(password)
                db.session.add(new_user)
                db.session.commit()
                # Lier la demande au nouveau compte
                demande.user_id = new_user.id
                db.session.commit()

                # Notification admin d'une nouvelle inscription organisateur (via proposition post-demande)
                if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
                    try:
                        to_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                        body = (
                            f"Nouvelle inscription ORGANISATEUR (via demande d'animation) :\n\n"
                            f"Nom d'utilisateur : {username}\n"
                            f"Email : {email or '(non fourni)'}\n"
                            f"Téléphone : {demande.telephone or '(non fourni)'}\n"
                            f"Structure : {demande.structure or '(non fournie)'}\n"
                            f"Ville : {demande.lieu_ville or ''} ({demande.code_postal or ''})\n"
                            f"Région : {demande.region or ''}\n"
                            f"Demande liée : #{demande.id} - {demande.intitule or ''}\n"
                        )
                        msg = MailMessage(subject="Nouvelle inscription organisateur (via demande)", recipients=[to_addr])  # type: ignore[arg-type]
                        msg.body = body  # type: ignore[assignment]
                        current_app.mail.send(msg)  # type: ignore[attr-defined]
                        current_app.logger.info(f"[MAIL] ✓ Email envoyé à l'admin pour inscription organisateur (proposition) de {username}")
                    except Exception as e:
                        current_app.logger.error(f"[MAIL] ✗ Envoi impossible (inscription organisateur proposition admin): {e}")

                # Nettoyer la session et connecter automatiquement
                session.pop("pending_demande_id", None)
                session["username"] = new_user.username
                flash(f"✅ Compte créé et demande liée. Retrouvez-la ci-dessous.", "success")
                return redirect(url_for("mes_demandes"))
            except Exception as e:
                db.session.rollback()
                current_app.logger.error(f"[PROPOSITION COMPTE] Erreur {username}: {e}")
                flash("Erreur lors de la création du compte. Veuillez réessayer.", "danger")
                return render_template("demande_proposition_compte.html", demande=demande)

        return render_template("demande_proposition_compte.html", demande=demande)

    @app.route("/login", methods=["GET", "POST"])
    @_limite_pages_publiques(app, "10 per minute; 60 per hour")
    def login():
        if "username" in session:
            u = current_user()
            if u and u.is_admin:
                return redirect(url_for("admin_dashboard"))
            if u and getattr(u, "is_organisateur", False):
                return redirect(url_for("mes_demandes"))
            return redirect(url_for("company_dashboard"))
        
        # Protection anti-bot
        if _is_suspicious_request():
            flash("Requête suspecte détectée.", "danger")
            return redirect(url_for("home"))

        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "").strip()

            if _compte_bloque(username):
                flash("Trop de tentatives échouées. Réessayez dans quelques minutes.", "danger")
                return render_template("login.html", user=current_user())

            user = User.query.filter_by(username=username).first()
            if user and user.check_password(password):
                _effacer_echecs_connexion(username)
                next_url = _url_suivante_sure(request.args.get("next"))
                if user.totp_actif and not _appareil_de_confiance(user):
                    session["2fa_user_id"] = user.id
                    session["2fa_debut"] = time.time()
                    session["2fa_next"] = next_url
                    return redirect(url_for("login_2fa"))

                session["username"] = user.username
                session.permanent = True
                flash("Bienvenue, vous êtes connecté !", "success")
                if user.is_admin and not user.totp_actif:
                    flash("Conseil de sécurité : activez la double authentification depuis « Sécurité du compte ».", "info")
                return _redirection_apres_connexion(user, next_url)

            _enregistrer_echec_connexion(username)
            app.logger.warning("Échec de connexion pour le compte %s", username)
            flash("Nom d'utilisateur ou mot de passe incorrect. Vérifiez vos identifiants.", "danger")

        return render_template("login.html", user=current_user())

    @app.route("/login/2fa", methods=["GET", "POST"])
    @_limite_pages_publiques(app, "10 per minute; 60 per hour")
    def login_2fa():
        user = _utilisateur_2fa_en_attente()
        if user is None:
            flash("La session de connexion a expiré. Reconnectez-vous.", "warning")
            return redirect(url_for("login"))

        if request.method == "POST":
            if _compte_bloque(user.username):
                flash("Trop de tentatives échouées. Réessayez dans quelques minutes.", "danger")
                return render_template("login_2fa.html", user=None)

            code = request.form.get("code", "")
            valide = user.verifier_totp(code)
            if not valide and user.consommer_code_secours(code):
                valide = True
                db.session.commit()

            if valide:
                _effacer_echecs_connexion(user.username)
                next_url = session.pop("2fa_next", None)
                session.pop("2fa_user_id", None)
                session.pop("2fa_debut", None)
                session["username"] = user.username
                session.permanent = True
                flash("Bienvenue, vous êtes connecté !", "success")
                reponse = _redirection_apres_connexion(user, next_url)
                if request.form.get("se_souvenir"):
                    _memoriser_appareil(reponse, user)
                return reponse

            _enregistrer_echec_connexion(user.username)
            app.logger.warning("Échec de vérification 2FA pour le compte %s", user.username)
            flash("Code incorrect. Saisissez le code de votre application ou un code de secours.", "danger")

        return render_template("login_2fa.html", user=None)

    @app.route("/admin/securite", methods=["GET", "POST"])
    @login_required
    @admin_required
    @_limite_pages_publiques(app, "20 per minute")
    def admin_securite():
        user = current_user()
        codes_affiches = None

        if request.method == "POST":
            action = request.form.get("action")
            if action == "activer":
                secret = session.get("totp_setup")
                code = request.form.get("code", "")
                if not secret:
                    flash("Session expirée. Rechargez la page pour générer un nouveau QR code.", "warning")
                elif pyotp.TOTP(secret).verify(re.sub(r"\s", "", code), valid_window=1):
                    user.totp_secret = secret
                    user.totp_actif = True
                    codes_affiches = user.generer_codes_secours()
                    session.pop("totp_setup", None)
                    db.session.commit()
                    flash("Double authentification activée.", "success")
                else:
                    flash("Code incorrect. Vérifiez l'heure de votre téléphone et réessayez.", "danger")

            elif action in ("desactiver", "regenerer") and user.totp_actif:
                if not user.check_password(request.form.get("password", "")):
                    flash("Mot de passe incorrect.", "danger")
                elif not user.verifier_totp(request.form.get("code", "")):
                    flash("Code d'authentification incorrect.", "danger")
                elif action == "desactiver":
                    user.totp_actif = False
                    user.totp_secret = None
                    user.codes_secours = None
                    _revoquer_appareils_confiance(user)
                    db.session.commit()
                    flash("Double authentification désactivée.", "success")
                else:
                    codes_affiches = user.generer_codes_secours()
                    db.session.commit()
                    flash("Nouveaux codes de secours générés. Les anciens ne fonctionnent plus.", "success")

        qr_code = None
        secret_affiche = None
        if not user.totp_actif:
            if not session.get("totp_setup"):
                session["totp_setup"] = pyotp.random_base32()
            secret_affiche = session["totp_setup"]
            uri = pyotp.TOTP(secret_affiche).provisioning_uri(name=user.username, issuer_name="Spectacle'ment VØtre")
            qr_code = _qr_code_base64(uri)

        return render_template(
            "admin_securite.html",
            user=user,
            qr_code=qr_code,
            secret_affiche=secret_affiche,
            codes_affiches=codes_affiches,
        )

    @app.route("/logout")
    def logout():
        if session.get("username"):
            session.pop("username", None)
            flash("Vous êtes déconnecté. À bientôt !", "success")
        return redirect(url_for("home"))

    @app.route("/forgot", methods=["GET", "POST"])
    def forgot_password():
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            if not username:
                flash("Merci d’entrer votre nom d’utilisateur.", "warning")
                return redirect(url_for("forgot_password"))

            user = User.query.filter_by(username=username).first()
            if not user:
                flash("Si l’utilisateur existe, un nouveau mot de passe a été généré.", "info")
                return redirect(url_for("login"))

            new_pwd = _generate_password(12)
            user.set_password(new_pwd)
            _revoquer_appareils_confiance(user)
            db.session.commit()

            # Essayer d'envoyer par email
            email_sent = False
            if getattr(current_app, "mail", None):
                to_email = None
                if hasattr(user, 'shows') and user.shows:
                    for show in user.shows:
                        if show.contact_email:
                            to_email = show.contact_email
                            break
                
                if to_email:
                    try:
                        msg = MailMessage(
                            "Réinitialisation de votre mot de passe",
                            sender=current_app.config.get("MAIL_DEFAULT_SENDER"),
                            recipients=[to_email]
                        )
                        msg.body = f"Bonjour {user.username},\n\nVotre nouveau mot de passe : {new_pwd}\n\nCordialement"
                        current_app.mail.send(msg)
                        current_app.logger.info(f"Email envoyé à {to_email}")
                        email_sent = True
                        flash(f"Un email a été envoyé à {to_email}", "success")
                    except Exception as e:
                        current_app.logger.error(f"Erreur email: {e}")
                else:
                    current_app.logger.warning(f"Pas d'email - MDP {username}: {new_pwd}")
            
            # Afficher le mot de passe sur la page si pas d'email envoyé
            # (ou toujours l'afficher en développement)
            if not email_sent or current_app.config.get("FLASK_ENV") != "production":
                return render_template(
                    "forgot_password.html", 
                    user=current_user(),
                    new_password=new_pwd,
                    reset_user=username
                )
            
            return redirect(url_for("login"))

        return render_template("forgot_password.html", user=current_user())

    # ---------------------------
    # Page des événements annoncés
    # ---------------------------
    @app.route("/evenements", endpoint="evenements")
    def evenements():
        """Affiche les événements annoncés (is_event=True)"""
        try:
            # Tester si la colonne existe
            db.session.execute(db.text("SELECT is_event FROM shows LIMIT 1"))
            shows = Show.query.filter(
                Show.approved.is_(True),
                Show.is_event.is_(True)
            ).order_by(Show.created_at.desc()).all()
        except Exception:
            db.session.rollback()  # Libérer la transaction en échec
            shows = []  # Colonne is_event pas encore créée
        
        return render_template(
            "evenements.html",
            shows=shows,
            user=current_user()
        )

    # ---------------------------
    # Accueil & listing (recherche)
    # ---------------------------
    @app.route("/", endpoint="home")
    def home():
        """Page d'accueil avec les deux blocs hero et le compteur"""
        # Incrémenter le compteur de visites (une seule fois par session)
        try:
            # Vérifier si l'utilisateur a déjà été compté dans cette session
            visit_counter = PageVisit.query.filter_by(page_name='home').first()
            if not session.get('home_visit_counted'):
                if not visit_counter:
                    visit_counter = PageVisit(page_name='home', visit_count=1)
                    db.session.add(visit_counter)
                else:
                    visit_counter.visit_count += 1
                    visit_counter.last_visit = datetime.utcnow()
                db.session.commit()
                # Marquer que cette session a été comptée
                session['home_visit_counted'] = True
            
            visit_count = visit_counter.visit_count if visit_counter else 0
        except Exception as e:
            print(f"Erreur lors de l'incrémentation du compteur: {e}")
            visit_count = 0
        
        # Récupérer les spectacles "à la une" pour les afficher
        try:
            spectacles_une = Show.query.filter(
                Show.approved == True,
                Show.is_featured == True
            ).order_by(Show.display_order.asc()).limit(8).all()
        except Exception as e:
            # Fallback si la colonne is_featured n'existe pas encore (avant migration)
            print(f"⚠️  Colonne is_featured non trouvée, affichage des spectacles approuvés: {e}")
            spectacles_une = Show.query.filter(
                Show.approved == True
            ).order_by(Show.display_order.asc()).limit(8).all()

        # Trust signals dynamiques (chiffres clés issus de la vraie base)
        try:
            nb_spectacles = Show.query.filter(Show.approved.is_(True)).count()
        except Exception:
            nb_spectacles = 0
        try:
            company_ids = {
                uid for (uid,) in db.session.query(Show.user_id)
                .filter(Show.approved.is_(True), Show.user_id.isnot(None))
                .all()
            }
            if company_ids:
                nb_compagnies = User.query.filter(
                    User.id.in_(company_ids),
                    User.is_admin.is_(False),
                ).count()
            else:
                nb_compagnies = 0
        except Exception:
            nb_compagnies = 0
        try:
            nb_villes_seo = len(get_all_city_slugs())
        except Exception:
            nb_villes_seo = 0

        return render_template(
            "home.html",
            user=current_user(),
            spectacles_une=spectacles_une,
            visit_count=visit_count,
            nb_spectacles=nb_spectacles,
            nb_compagnies=nb_compagnies,
            nb_villes_seo=nb_villes_seo,
        )

    @app.route("/catalogue", endpoint="catalogue")
    @limite_pages_publiques("60 per minute; 1000 per hour")
    def catalogue():
        """Page catalogue avec filtres structurés (spécialité, région, âge) + recherche par nom."""
        from utils.geo import depts_within_radius, DEPT_LABELS
        # -- Paramètres --
        q                   = request.args.get("q", "", type=str).strip()
        specialites         = [s.strip() for s in request.args.getlist("specialite") if s.strip()]
        specialite          = specialites[0] if specialites else ""  # pour le formulaire du haut
        evenements_selected = [e.strip() for e in request.args.getlist("evenement") if e.strip()]
        region              = request.args.get("region", "", type=str).strip()
        cie_region          = request.args.get("cie_region", "", type=str).strip()
        age                 = request.args.get("age", "", type=str).strip()
        # Public ciblé v2 (filtre indépendant du matching)
        public_cats_selected = [c.strip() for c in request.args.getlist("public_categories") if c.strip()]
        public_subs_selected = [s.strip() for s in request.args.getlist("public_sous_options") if s.strip()]
        dept                = request.args.get("dept", "", type=str).strip().upper()
        try:
            dept_radius = int(request.args.get("dept_radius", 120))
        except (TypeError, ValueError):
            dept_radius = 120
        if dept_radius not in (30, 60, 80, 120, 200, 300, 500):
            dept_radius = 120
        page                = request.args.get("page", 1, type=int)

        # Résolution ville → région (ex: "Toulouse" → "Occitanie")
        region_resolved = region
        if region:
            city_match = next(
                (c for c in FRENCH_CITIES if c["name"].lower() == region.lower() or c["slug"] == region.lower()),
                None
            )
            if city_match:
                region_resolved = city_match["region"]

        shows = Show.query

        # Visibilité publique
        u = current_user()
        if not u or not u.is_admin:
            shows = shows.filter(Show.approved.is_(True))

        # Exclure les événements annoncés (is_event=True) du catalogue
        shows = shows.filter(or_(Show.is_event.is_(False), Show.is_event.is_(None)))

        # -- Filtre texte : nom de compagnie ou titre seulement --
        if q:
            like = f"%{q}%"
            shows = shows.filter(or_(
                Show.title.ilike(like),
                Show.raison_sociale.ilike(like),
            ))

        # -- Filtre spécialité : champ structuré specialites + fallback category --
        if specialites:
            conds = []
            for s in specialites:
                # Cas spécial "Spectacle à la une" : on accepte aussi simplement "à la une" / "a la une"
                # (pour rester cohérent avec le diaporama de la home)
                if s.strip().lower() in ("spectacle à la une", "spectacle a la une"):
                    conds.append(Show.specialites.ilike("%à la une%"))
                    conds.append(Show.specialites.ilike("%a la une%"))
                    conds.append(Show.category.ilike("%à la une%"))
                    conds.append(Show.category.ilike("%a la une%"))
                    # + flag boolean is_featured (case cochée par admin/cie)
                    try:
                        conds.append(Show.is_featured.is_(True))
                    except Exception:
                        pass
                else:
                    like = f"%{s}%"
                    conds.append(Show.specialites.ilike(like))
                    conds.append(Show.category.ilike(like))
            shows = shows.filter(or_(*conds))

        # -- Filtre événement --
        if evenements_selected:
            conds = [Show.evenements.ilike(f"%{e}%") for e in evenements_selected]
            shows = shows.filter(or_(*conds))

        # -- Filtre région : champ structuré regions_intervention + fallback region/location --
        if region_resolved:
            like = f"%{region_resolved}%"
            shows = shows.filter(or_(
                Show.regions_intervention.ilike(like),
                Show.region.ilike(like),
                Show.location.ilike(like),
            ))

        # -- Filtre COMPAGNIE basée dans la région (User.region) --
        # Ce filtre est indépendant du filtre "region" ci-dessus :
        # celui-ci matche où le SPECTACLE peut être joué (Show.region),
        # celui-là matche où la COMPAGNIE est domiciliée (User.region).
        # On garde une trace du join pour ne pas le refaire dans le filtre département.
        _user_joined = False
        if cie_region:
            shows = shows.outerjoin(User, Show.user_id == User.id)
            _user_joined = True
            shows = shows.filter(User.region == cie_region)

        # -- Filtre Public ciblé v2 (catégories + sous-options) --
        # Logique : si au moins une catégorie cochée, on garde les shows dont
        # public_categories contient au moins une cat commune. Si en plus des
        # sous-options sont cochées, on exige aussi au moins une sous-option commune.
        # Un show sans public_categories est exclu dès qu'un filtre est actif.
        # Matching CSV strict via délimiteurs (évite les faux positifs).
        def _csv_match_conds(col, codes):
            conds = []
            for c in codes:
                conds.append(col == c)
                conds.append(col.ilike(f"{c},%"))
                conds.append(col.ilike(f"%,{c}"))
                conds.append(col.ilike(f"%,{c},%"))
            return conds

        if public_cats_selected:
            shows = shows.filter(Show.public_categories.isnot(None))
            shows = shows.filter(Show.public_categories != "")
            shows = shows.filter(or_(*_csv_match_conds(Show.public_categories, public_cats_selected)))
            if public_subs_selected:
                shows = shows.filter(Show.public_sous_options.isnot(None))
                shows = shows.filter(or_(*_csv_match_conds(Show.public_sous_options, public_subs_selected)))

        # -- Filtre département + rayon (km) : matche tous les spectacles dont le
        # département (ou le CP) tombe dans le rayon autour du dpt sélectionné.
        # Les champs géo peuvent être renseignés soit sur Show, soit sur User (compagnie).
        if dept:
            accepted_depts = depts_within_radius(dept, dept_radius)
            if accepted_depts:
                if not _user_joined:
                    shows = shows.outerjoin(User, Show.user_id == User.id)
                    _user_joined = True
                conds = []
                for code in accepted_depts:
                    like_dept = f"%({code})%"
                    like_cp = f"{code}%"
                    conds.append(Show.departement.ilike(like_dept))
                    conds.append(Show.code_postal.ilike(like_cp))
                    conds.append(User.departement.ilike(like_dept))
                    conds.append(User.departement.ilike(f"%{code}%"))
                    conds.append(User.code_postal.ilike(like_cp))
                shows = shows.filter(or_(*conds))

        # -- Filtre tranche d'âge / public (STRICT pour nouvelles valeurs, tolérant pour anciennes) --
        if age:
            from utils.matching import _GROUPE_NEUTRE, _GROUPE_ENFANT, _GROUPE_ADULTE, _AGE_PROCHES
            age_lower = age.lower()
            new_codes = {p[0] for p in PUBLICS}
            if age_lower in new_codes:
                # Filtre STRICT pour les nouvelles valeurs : correspondance exacte uniquement
                shows = shows.filter(Show.age_range == age_lower)
            else:
                # Filtre TOLÉRANT pour anciennes valeurs (compat) : exact + proches + neutres
                compatibles = {age_lower} | _AGE_PROCHES.get(age_lower, set()) | _GROUPE_NEUTRE
                if age_lower in _GROUPE_ADULTE:
                    shows = shows.filter(~Show.age_range.in_(list(_GROUPE_ENFANT)))
                elif age_lower in _GROUPE_ENFANT:
                    shows = shows.filter(~Show.age_range.in_(list(_GROUPE_ADULTE)))
                shows = shows.filter(or_(
                    Show.age_range.in_(list(compatibles)),
                    Show.age_range.is_(None),
                    Show.age_range == "",
                ))

        # -- Tri avant pagination (corrigé) --
        shows = shows.order_by(Show.display_order.asc(), Show.created_at.desc())

        # -- Pagination --
        try:
            pagination = shows.paginate(page=page, per_page=16, error_out=False)
            shows_list = pagination.items
        except Exception as e:
            db.session.rollback()
            current_app.logger.exception("Erreur catalogue: %s", e)
            flash("Une erreur est survenue lors de la recherche.", "danger")
            pagination = None
            shows_list = []

        # -- Liste de toutes les spécialités pour les tags (avec comptage) --
        all_specialites = [s for group in SPECIALITES.values() for s in group]
        if animations_visibles_demandeurs(current_app.config, current_user()):
            all_specialites += [s for group in ANIMATIONS.values() for s in group]

        # -- H1 SEO dynamique --
        h1_title = "Spectacles et animations pour mairies, écoles et CSE partout en France"
        if specialite and region:
            h1_title = f"{specialite} à {region} - Artistes professionnels"
        elif specialite:
            h1_title = f"{specialite} - Artistes professionnels en France"
        elif region:
            h1_title = f"Spectacles et animations à {region} - Artistes professionnels"

        return render_template(
            "catalogue.html",
            shows=shows_list,
            pagination=pagination,
            q=q,
            specialite=specialite,
            specialites=specialites,
            evenements_selected=evenements_selected,
            specialites_data=SPECIALITES,
            evenements_data=EVENEMENTS,
            region=region,
            cie_region=cie_region,
            age=age,
            public_cats_selected=public_cats_selected,
            public_subs_selected=public_subs_selected,
            dept=dept,
            dept_radius=dept_radius,
            dept_labels=DEPT_LABELS,
            all_specialites=all_specialites,
            all_regions=REGIONS_FRANCE,
            age_options=[("", "Tous les publics")] + PUBLICS,
            h1_title=h1_title,
            user=current_user(),
        )

    # ---------------------------
    # SEO: robots.txt et sitemap.xml
    # ---------------------------
    @app.route("/robots.txt")
    def robots_txt():
        return send_from_directory(current_app.static_folder, "robots.txt", mimetype="text/plain")

    @app.route("/archives/spectacles-2019")
    def archives_piege():
        # Page piège : lien invisible pour les visiteurs, noindex, absente du robots.txt et du sitemap.
        adresse = _adresse_visiteur()
        user_agent = request.headers.get("User-Agent", "")[:200]
        jeton = _jeton_piege(adresse, user_agent)
        current_app.logger.warning("[PIEGE] visite archives jeton=%s ip=%s ua=%s", jeton, adresse, user_agent)
        return render_template("archives_piege.html", fiches=_FICHES_PIEGE, jeton=jeton)

    @app.route("/favicon.ico")
    def favicon_ico():
        # Certains navigateurs requêtent /favicon.ico par défaut.
        return redirect(url_for("static", filename="img/favicon.svg"))

    # Helper local pour générer le XML d'un urlset à partir d'une liste de pages
    def _render_urlset(pages):
        from flask import make_response
        xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
        xml += '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        for p in pages:
            xml += '  <url>\n'
            xml += f'    <loc>{p["loc"]}</loc>\n'
            if 'lastmod' in p:
                xml += f'    <lastmod>{p["lastmod"]}</lastmod>\n'
            if 'changefreq' in p:
                xml += f'    <changefreq>{p["changefreq"]}</changefreq>\n'
            if 'priority' in p:
                xml += f'    <priority>{p["priority"]}</priority>\n'
            xml += '  </url>\n'
        xml += '</urlset>'
        response = make_response(xml)
        response.headers["Content-Type"] = "application/xml"
        return response

    @app.route("/sitemap.xml")
    def sitemap_xml():
        """Sitemap d'index — pointe vers les sous-sitemaps thématiques."""
        from flask import make_response
        submaps = [
            "sitemap-pages.xml",
            "sitemap-villes.xml",
            "sitemap-villes-categories.xml",
            "sitemap-departements.xml",
            "sitemap-spectacles.xml",
            "sitemap-compagnies.xml",
        ]
        today = datetime.utcnow().strftime('%Y-%m-%d')
        base = request.url_root.rstrip('/')
        xml = '<?xml version="1.0" encoding="UTF-8"?>\n'
        xml += '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        for sm in submaps:
            xml += '  <sitemap>\n'
            xml += f'    <loc>{base}/{sm}</loc>\n'
            xml += f'    <lastmod>{today}</lastmod>\n'
            xml += '  </sitemap>\n'
        xml += '</sitemapindex>'
        response = make_response(xml)
        response.headers["Content-Type"] = "application/xml"
        return response

    @app.route("/sitemap-pages.xml")
    def sitemap_pages_xml():
        """Pages statiques principales (accueil, thématiques SEO, catalogue)."""
        pages = []
        today = datetime.utcnow().strftime('%Y-%m-%d')
        pages.append({
            'loc': url_for('home', _external=True),
            'lastmod': today,
            'changefreq': 'daily',
            'priority': '1.0'
        })
        pages.append({
            'loc': url_for('catalogue', _external=True),
            'changefreq': 'daily',
            'priority': '0.9'
        })
        pages.append({
            'loc': url_for('demande_animation', _external=True),
            'changefreq': 'monthly',
            'priority': '0.8'
        })
        seo_pages = [
            ('spectacles_enfants', '0.9'),
            ('animations_enfants', '0.9'),
            ('spectacles_noel', '0.85'),
            ('animations_entreprises', '0.9'),
            ('marionnettes', '0.85'),
            ('magiciens', '0.85'),
            ('clowns', '0.85'),
            ('animations_anniversaire', '0.85'),
            ('booker_artiste', '0.8'),
            ('demandes_animation', '0.8'),
            ('pere_noel_a_domicile', '0.85'),
            ('spectacles_noel_ecole', '0.85'),
            ('spectacles_noel_entreprise', '0.85'),
            ('spectacles_fete_municipale', '0.9'),
            ('spectacles_associations', '0.9'),
        ]
        for endpoint, priority in seo_pages:
            try:
                pages.append({
                    'loc': url_for(endpoint, _external=True),
                    'changefreq': 'weekly',
                    'priority': priority
                })
            except Exception:
                pass
        return _render_urlset(pages)

    @app.route("/sitemap-villes.xml")
    def sitemap_villes_xml():
        """Pages ville seule (~130 grandes villes françaises)."""
        pages = []
        try:
            for city_slug in get_all_city_slugs():
                pages.append({
                    'loc': url_for('city_spectacles', city_slug=city_slug, _external=True),
                    'changefreq': 'weekly',
                    'priority': '0.8'
                })
        except Exception:
            pass
        return _render_urlset(pages)

    @app.route("/sitemap-villes-categories.xml")
    def sitemap_villes_categories_xml():
        """Pages ville×catégorie (longue traîne SEO, ~2340 URLs)."""
        # Doit rester synchronisé avec SEO_TOP_CATEGORIES (maillage interne)
        pages = []
        try:
            seo_top_cats = [
                "magie", "marionnette", "clown", "theatre", "cirque",
                "spectacle-enfant", "arbre-de-noel", "animation-ecole",
                "conte", "mentaliste", "humoriste", "mascotte",
                "pere-noel", "sculpteur-ballons", "maquillage",
                "dj-orchestre", "chorale-gospel", "jazz",
            ]
            for city_slug in get_all_city_slugs():
                for cat_slug in seo_top_cats:
                    pages.append({
                        'loc': url_for('seo_category_city', category_slug=cat_slug, city_slug=city_slug, _external=True),
                        'changefreq': 'weekly',
                        'priority': '0.6'
                    })
        except Exception:
            pass
        return _render_urlset(pages)

    @app.route("/sitemap-departements.xml")
    def sitemap_departements_xml():
        """Pages département (96 départements métropolitains)."""
        pages = []
        try:
            for dept_slug in get_all_department_slugs():
                pages.append({
                    'loc': url_for('spectacles_departement', slug=dept_slug, _external=True),
                    'changefreq': 'weekly',
                    'priority': '0.8'
                })
        except Exception:
            pass
        return _render_urlset(pages)

    @app.route("/sitemap-spectacles.xml")
    def sitemap_spectacles_xml():
        """Fiches de tous les spectacles approuvés."""
        pages = []
        today = datetime.utcnow().strftime('%Y-%m-%d')
        try:
            shows = Show.query.filter(Show.approved.is_(True)).all()
            for show in shows:
                pages.append({
                    'loc': url_for('show_detail_seo', slug=show_slug(show), _external=True),
                    'lastmod': show.created_at.strftime('%Y-%m-%d') if show.created_at else today,
                    'changefreq': 'weekly',
                    'priority': '0.7'
                })
        except Exception as _e:
            current_app.logger.warning(f"[SITEMAP-SPECTACLES] {_e}")
        return _render_urlset(pages)

    @app.route("/sitemap-compagnies.xml")
    def sitemap_compagnies_xml():
        """Profils des compagnies (utilisateurs non admin, non organisateur, avec ≥ 1 show approuvé)."""
        pages = []
        today = datetime.utcnow().strftime('%Y-%m-%d')
        try:
            company_ids = {
                uid for (uid,) in db.session.query(Show.user_id)
                .filter(Show.approved.is_(True), Show.user_id.isnot(None))
                .all()
            }
            if company_ids:
                cies = User.query.filter(
                    User.id.in_(company_ids),
                    User.is_admin.is_(False),
                ).all()
                for cie in cies:
                    if getattr(cie, "is_organisateur", False):
                        continue
                    pages.append({
                        'loc': url_for('compagnie_profile', slug=company_slug(cie), _external=True),
                        'lastmod': today,
                        'changefreq': 'weekly',
                        'priority': '0.8'
                    })
        except Exception as _e_cie:
            current_app.logger.warning(f"[SITEMAP-COMPAGNIES] {_e_cie}")
        return _render_urlset(pages)

    # ---------------------------
    # Monitoring et Health Check
    # ---------------------------
    @app.route("/health")
    def health_check():
        """Endpoint de santé basique pour le monitoring (ne vérifie pas la DB)"""
        from flask import jsonify
        
        status = {
            "status": "healthy",
            "timestamp": datetime.utcnow().isoformat(),
            "version": "1.0.0"
        }
        
        return jsonify(status), 200
    
    @app.route("/health/full")
    def health_check_full():
        """Endpoint de santé complet avec vérification de la base de données"""
        from flask import jsonify
        
        try:
            # Vérifier la connexion à la base de données
            db.session.execute(db.text("SELECT 1"))
            db_status = "ok"
        except Exception as e:
            current_app.logger.error(f"Health check - Erreur BDD: {e}")
            db_status = "error"
        
        status = {
            "status": "healthy" if db_status == "ok" else "unhealthy",
            "database": db_status,
            "timestamp": datetime.utcnow().isoformat(),
            "version": "1.0.0"
        }
        
        status_code = 200 if db_status == "ok" else 503
        return jsonify(status), status_code

    @app.route("/health/s3")
    def s3_health_check():
        """Endpoint pour vérifier la connectivité S3"""
        from flask import jsonify
        
        s3_bucket = current_app.config.get("S3_BUCKET")
        s3_key = current_app.config.get("S3_KEY")
        s3_secret = current_app.config.get("S3_SECRET")
        s3_region = current_app.config.get("S3_REGION")
        
        if not (s3_bucket and s3_key and s3_secret):
            return jsonify({
                "status": "not_configured",
                "message": "S3 credentials not set",
                "bucket": s3_bucket or "not set",
                "region": s3_region or "not set"
            }), 200
        
        if not boto3:
            return jsonify({
                "status": "error",
                "message": "boto3 not installed"
            }, 500)
        
        try:
            import botocore
            s3_client = boto3.client(
                "s3",
                region_name=s3_region,
                aws_access_key_id=s3_key,
                aws_secret_access_key=s3_secret
            )
            # Test: list bucket (requires s3:ListBucket permission)
            s3_client.head_bucket(Bucket=s3_bucket)
            
            return jsonify({
                "status": "ok",
                "bucket": s3_bucket,
                "region": s3_region,
                "message": "S3 connection successful"
            }), 200
            
        except botocore.exceptions.ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            return jsonify({
                "status": "error",
                "bucket": s3_bucket,
                "error_code": error_code,
                "message": str(e)
            }), 500
        except Exception as e:
            return jsonify({
                "status": "error",
                "message": str(e)
            }), 500

    # ---------------------------
    # Publication & fichiers
    # ---------------------------
    @app.route("/publish")
    @login_required
    def publish():
        # Rediriger vers le vrai formulaire de publication
        return redirect(url_for("submit_show"))

    def _parse_prix(raw):
        """Parse une valeur string → int euros, ou None si vide/invalide/<=0."""
        if raw is None:
            return None
        s = str(raw).strip().replace(" ", "").replace("\u00a0", "")
        if not s:
            return None
        try:
            v = int(float(s))
        except (ValueError, TypeError):
            return None
        return v if 0 < v <= 99999 else None

    def _clean_siret(raw):
        """Garde uniquement les chiffres."""
        if not raw:
            return ""
        return "".join(ch for ch in str(raw) if ch.isdigit())

    def _siret_luhn_ok(siret: str) -> bool:
        """Valide un SIRET : 14 chiffres + algorithme de Luhn.

        Luhn SIRET : on double les chiffres aux positions paires depuis la droite
        (indices pairs 0, 2, 4, …, 12 pour un SIRET de 14 chiffres).
        """
        if not siret or len(siret) != 14 or not siret.isdigit():
            return False
        total = 0
        for i, ch in enumerate(siret):
            n = int(ch)
            if i % 2 == 0:
                n *= 2
                if n > 9:
                    n -= 9
            total += n
        return total % 10 == 0

    def _verify_siret_insee(siret: str):
        """Vérifie un SIRET via recherche-entreprises.api.gouv.fr (gratuit, public).

        Retourne un dict {nom_entreprise, etat} si trouvé et actif, sinon None.
        Timeout court pour ne jamais bloquer la soumission.
        """
        try:
            import requests as _rq
            r = _rq.get(
                "https://recherche-entreprises.api.gouv.fr/search",
                params={"q": siret, "page": 1, "per_page": 1},
                timeout=4,
            )
            if not r.ok:
                return None
            data = r.json()
            for res in data.get("results", []) or []:
                siege = res.get("siege") or {}
                if siege.get("siret") == siret:
                    return {"nom_entreprise": res.get("nom_complet") or res.get("nom_raison_sociale"),
                            "etat": siege.get("etat_administratif")}
                for etab in res.get("matching_etablissements", []) or []:
                    if etab.get("siret") == siret:
                        return {"nom_entreprise": res.get("nom_complet") or res.get("nom_raison_sociale"),
                                "etat": etab.get("etat_administratif")}
            return None
        except Exception as e:
            current_app.logger.warning(f"[SIRET] vérification INSEE échouée : {e}")
            return None

    def _labels_set(csv):
        return {l.strip() for l in (csv or "").split(",") if l.strip()}

    def _try_grant_cie_pro(user, siret_raw, licence_raw, context_show=None, trigger_source=""):
        """Tente l'attribution automatique du badge « pro_verifie » à partir du SIRET + licence.

        Effets de bord :
          - sauvegarde SIRET et licence sur `user` (si format valide pour le SIRET)
          - initialise `user.pro_verifie_auto_at` (une seule fois)
          - propage le label `pro_verifie` sur TOUS les spectacles existants du user
            (première attribution uniquement)
          - ajoute le label `pro_verifie` au `context_show` fourni (nouveau spectacle)
          - envoie un email de contrôle à l'admin (première attribution uniquement)

        Retourne un dict : {granted, newly_granted, siret_clean, licence_clean, insee_info}
        """
        siret_clean = _clean_siret(siret_raw)
        licence_clean = (licence_raw or "").strip()[:100]
        insee_info = None
        granted = False
        was_already_granted = bool(user and getattr(user, "pro_verifie_auto_at", None))

        if siret_clean and licence_clean and _siret_luhn_ok(siret_clean):
            insee_info = _verify_siret_insee(siret_clean)
            if insee_info is None or insee_info.get("etat") in (None, "A", "Actif"):
                granted = True

        if user:
            if siret_clean and _siret_luhn_ok(siret_clean):
                user.siret = siret_clean
            if licence_clean:
                user.licence_spectacle = licence_clean
            if granted and not user.pro_verifie_auto_at:
                user.pro_verifie_auto_at = datetime.utcnow()
                # Propage le label aux spectacles déjà publiés par ce user
                for s in Show.query.filter_by(user_id=user.id).all():
                    labels = _labels_set(s.labels)
                    if "pro_verifie" not in labels:
                        labels.add("pro_verifie")
                        s.labels = ",".join(sorted(labels))

        if granted and context_show is not None:
            labels = _labels_set(context_show.labels)
            if "pro_verifie" not in labels:
                labels.add("pro_verifie")
                context_show.labels = ",".join(sorted(labels))

        newly_granted = granted and not was_already_granted

        if newly_granted and getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME"):
            try:
                _admin_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                _nom_insee = (insee_info or {}).get("nom_entreprise") or "— (API INSEE non confirmée)"
                _etat_insee = (insee_info or {}).get("etat") or "— (non vérifié)"
                _ctx_line = (f"<tr><td style='padding:6px 0; color:#666;'>Spectacle concerné</td><td style='padding:6px 0;'>{context_show.title} (ID #{context_show.id})</td></tr>" if context_show else "<tr><td style='padding:6px 0; color:#666;'>Source</td><td style='padding:6px 0;'>Profil utilisateur (aucun spectacle associé)</td></tr>")
                _src_line = f"<tr><td style='padding:6px 0; color:#666;'>Déclenché depuis</td><td style='padding:6px 0;'>{trigger_source or '—'}</td></tr>" if trigger_source else ""
                _notif_html = f"""<!DOCTYPE html>
<html lang=\"fr\"><head><meta charset=\"UTF-8\"></head>
<body style=\"font-family:Arial,sans-serif; color:#333; max-width:600px; margin:0 auto;\">
  <div style=\"background:#1b5e20; padding:16px; text-align:center; border-radius:8px 8px 0 0;\">
    <h2 style=\"color:#fff; margin:0;\">🛡️ Badge Cie Pro auto-attribué</h2>
    <p style=\"color:rgba(255,255,255,0.9); margin:6px 0 0 0; font-size:0.9rem;\">Contrôle à effectuer a posteriori</p>
  </div>
  <div style=\"background:#f9f9f9; padding:20px; border:1px solid #e0e0e0; border-radius:0 0 8px 8px;\">
    <table style=\"width:100%; border-collapse:collapse;\">
      <tr><td style=\"padding:6px 0; color:#666; width:160px;\">Compagnie</td><td style=\"padding:6px 0;\"><strong>{(user.raison_sociale if user else '') or (user.username if user else '—')}</strong></td></tr>
      <tr><td style=\"padding:6px 0; color:#666;\">Utilisateur</td><td style=\"padding:6px 0;\">{user.username if user else '—'} · {user.email if user else '—'}</td></tr>
      <tr><td style=\"padding:6px 0; color:#666;\">SIRET</td><td style=\"padding:6px 0; font-family:monospace;\">{siret_clean}</td></tr>
      <tr><td style=\"padding:6px 0; color:#666;\">Nom entreprise (INSEE)</td><td style=\"padding:6px 0;\">{_nom_insee}</td></tr>
      <tr><td style=\"padding:6px 0; color:#666;\">État administratif (INSEE)</td><td style=\"padding:6px 0;\">{_etat_insee}</td></tr>
      <tr><td style=\"padding:6px 0; color:#666;\">N° Licence spectacle</td><td style=\"padding:6px 0; font-family:monospace;\">{licence_clean}</td></tr>
      {_ctx_line}
      {_src_line}
    </table>
    <p style=\"margin:16px 0 0 0; font-size:0.85rem; color:#777;\">
      Si les infos ne sont pas conformes, retirer le label <code>pro_verifie</code> depuis l'admin du spectacle ou de la compagnie.
    </p>
  </div>
</body></html>"""
                _notif_msg = MailMessage(subject=f"🛡️ Cie Pro auto-attribué — {(user.raison_sociale if user else '') or (user.username if user else '')}",
                                         recipients=[_admin_addr])
                _notif_msg.html = _notif_html
                current_app.mail.send(_notif_msg)
                current_app.logger.info(f"[CIE PRO AUTO] ✓ Email contrôle envoyé (SIRET {siret_clean}, user={user.id if user else '?'}, source={trigger_source})")
            except Exception as _e:
                current_app.logger.warning(f"[CIE PRO AUTO] email contrôle échoué : {_e}")

        return {"granted": granted, "newly_granted": newly_granted,
                "siret_clean": siret_clean, "licence_clean": licence_clean,
                "insee_info": insee_info}

    @app.route("/submit", methods=["GET", "POST"])
    @login_required
    def submit_show():
        if request.method == "POST":
            # Récupérer la raison sociale du formulaire (un utilisateur peut gérer plusieurs compagnies)
            u = current_user()
            if u and not u.is_admin and not u.is_organisateur:
                limite = _limite_cartes_compagnie(u)
                nb_cartes = Show.query.filter_by(user_id=u.id).count()
                if nb_cartes >= limite:
                    flash(f"Limite atteinte : {limite} cartes maximum pour votre compte. "
                          f"Abonnez-vous pour en publier jusqu'à {LIMITE_CARTES_ABONNE}.", "danger")
                    return redirect(request.url)
            raison_sociale = request.form.get("raison_sociale", "").strip()
            # Si vide, utiliser la raison sociale de l'utilisateur ou son username par défaut
            if not raison_sociale and u:
                raison_sociale = u.raison_sociale if u.raison_sociale else u.username
            title = request.form.get("title", "").strip()
            from utils.sanitize import sanitize_html, enforce_word_limit
            description = sanitize_html(request.form.get("description", ""))
            description, _orig_wc, _final_wc = enforce_word_limit(description, MAX_DESCRIPTION_WORDS)
            if _orig_wc > MAX_DESCRIPTION_WORDS:
                flash(f"Description raccourcie automatiquement à {MAX_DESCRIPTION_WORDS} mots (elle en contenait {_orig_wc}).", "warning")
            region = fix_mojibake(request.form.get("region", "").strip())
            location = request.form.get("location", "").strip()
            date_str = request.form.get("date", "").strip()
            age_range = request.form.get("age_range", "").strip()
            contact_email = request.form.get("contact_email", "").strip()
            contact_phone = request.form.get("contact_phone", "").strip()
            site_internet = request.form.get("site_internet", "").strip()
            lien_youtube = request.form.get("lien_youtube", "").strip()
            is_event = request.form.get("is_event", "0") == "1"

            # Nouveaux champs matching (CSV)
            specialites_list = request.form.getlist("specialites")
            evenements_list = request.form.getlist("evenements")
            lieux_list = request.form.getlist("lieux_intervention")
            regions_list = request.form.getlist("regions_intervention")
            public_categories_list = request.form.getlist("public_categories")
            public_sous_options_list = request.form.getlist("public_sous_options")

            # Catégorie auto-dérivée de la 1ère spécialité
            category = specialites_list[0] if specialites_list else ""

            # Région principale : on utilise la région de la compagnie telle
            # qu'indiquée à son inscription (user.region). Fallback sur le champ
            # du formulaire ou la 1ère région d'intervention.
            if u and u.region:
                region = u.region
            elif not region and regions_list:
                region = regions_list[0]

            # Validation : au moins 1 spécialité et 1 région + limites max
            if not specialites_list:
                flash("Veuillez cocher au moins une spécialité artistique.", "danger")
                return redirect(request.url)
            if len(specialites_list) > 5:
                flash("Maximum 5 spécialités autorisées.", "danger")
                return redirect(request.url)
            # Une fiche porte sur un seul secteur : spectacle OU animation (l'admin reste libre)
            if sector_of(specialites_list) == "mixte" and not (u and u.is_admin):
                flash(MSG_FICHE_MIXTE, "danger")
                return redirect(request.url)

            if not regions_list:
                flash("Veuillez cocher au moins une région d'intervention.", "danger")
                return redirect(request.url)

            date_val = None
            if date_str:
                try:
                    date_val = datetime.strptime(date_str, "%Y-%m-%d").date()
                except Exception:
                    flash("Format de date invalide (AAAA-MM-JJ).", "warning")

            file = request.files.get("file")
            file_name = None
            file_mimetype = None

            # Validation : minimum 2 photos obligatoires
            file2_prelim = request.files.get("file2")
            if not (file and file.filename) or not (file2_prelim and file2_prelim.filename):
                flash("Vous devez ajouter au minimum 2 photos pour publier votre spectacle.", "danger")
                return redirect(request.url)

            if file and file.filename:
                if not allowed_file(file.filename):
                    flash("Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)

                # Vérifier la taille du fichier
                is_valid, error_msg = validate_file_size(file)
                if not is_valid:
                    flash(error_msg, "danger")
                    return redirect(request.url)

                # Sauvegarde locale du fichier
                try:
                    file_name = upload_file_local(file)
                    file_mimetype = file.mimetype
                except Exception as e:
                    current_app.logger.error(f"Erreur upload fichier principal: {e}")
                    flash("Erreur lors de l'enregistrement du fichier. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            # Gestion de la photo 2 pour le diaporama
            file2 = request.files.get("file2")
            file_name2 = None
            if file2 and file2.filename:
                if not allowed_file(file2.filename):
                    flash("Photo 2 : Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)
                is_valid2, error_msg2 = validate_file_size(file2)
                if not is_valid2:
                    flash(f"Photo 2 : {error_msg2}", "danger")
                    return redirect(request.url)
                try:
                    file_name2 = upload_file_local(file2)
                except Exception as e:
                    current_app.logger.error(f"Erreur upload photo 2: {e}")
                    flash("Erreur lors de l'enregistrement de la photo 2. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            # Gestion de la photo 3 pour le diaporama
            file3 = request.files.get("file3")
            file_name3 = None
            if file3 and file3.filename:
                if not allowed_file(file3.filename):
                    flash("Photo 3 : Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)
                is_valid3, error_msg3 = validate_file_size(file3)
                if not is_valid3:
                    flash(f"Photo 3 : {error_msg3}", "danger")
                    return redirect(request.url)
                try:
                    file_name3 = upload_file_local(file3)
                except Exception as e:
                    current_app.logger.error(f"Erreur upload photo 3: {e}")
                    flash("Erreur lors de l'enregistrement de la photo 3. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            # Nombre d'intervenants (obligatoire)
            _nbc_raw = (request.form.get("nb_comediens") or "").strip()
            try:
                _nbc = int(_nbc_raw) if _nbc_raw else None
                nb_comediens_val = _nbc if _nbc and 1 <= _nbc <= 15 else None
            except (ValueError, TypeError):
                nb_comediens_val = None
            if nb_comediens_val is None:
                flash("Veuillez indiquer le nombre d'intervenants pour votre spectacle.", "danger")
                return redirect(request.url)

            show = Show(
                raison_sociale=raison_sociale or None,
                title=title,
                description=description,
                region=region or None,
                location=location,
                category=category,
                age_range=age_range or None,
                date=date_val,
                file_name=file_name,
                file_mimetype=file_mimetype,
                file_name2=file_name2,
                file_name3=file_name3,
                contact_email=contact_email or None,
                contact_phone=contact_phone or None,
                site_internet=site_internet or None,
                lien_youtube=request.form.get("lien_youtube", "").strip() or None,
                is_event=is_event,
                approved=False,
                user_id=current_user().id if current_user() else None,   # associer l'auteur
                specialites=",".join(specialites_list) if specialites_list else None,
                evenements=",".join(evenements_list) if evenements_list else None,
                lieux_intervention=",".join(lieux_list) if lieux_list else None,
                regions_intervention=",".join(regions_list) if regions_list else None,
                public_categories=",".join(public_categories_list) if public_categories_list else None,
                public_sous_options=",".join(public_sous_options_list) if public_sous_options_list else None,
                prix_min=_parse_prix(request.form.get("prix_min")),
                prix_max=_parse_prix(request.form.get("prix_max")),
                nb_comediens=nb_comediens_val,
                regisseur_son=(request.form.get("regisseur_son") == "1"),
                regisseur_lumiere=(request.form.get("regisseur_lumiere") == "1"),
            )
            db.session.add(show)
            db.session.flush()  # obtenir show.id pour le helper
            # Tentative d'attribution auto du badge Cie Pro (SIRET + licence)
            _try_grant_cie_pro(
                current_user(),
                request.form.get("siret", ""),
                request.form.get("licence_spectacle", ""),
                context_show=show,
                trigger_source="Publication spectacle (/submit)",
            )
            db.session.commit()

            if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
                try:
                    to_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                    type_annonce = "📅 ÉVÉNEMENT" if is_event else "CATALOGUE"
                    body = (
                        f"Nouvelle annonce à valider [{type_annonce}]\n\n"
                        f"Compagnie: {raison_sociale}\n"
                        f"Titre: {title}\n"
                        f"Lieu: {location}\n"
                        f"Catégorie: {category}\n"
                        f"Spécialités: {', '.join(specialites_list) if specialites_list else 'Aucune'}\n"
                        f"Type: {type_annonce}\n"
                        + (f"Date: {date_val}\n\n" if date_val else "")
                        + f"Date de création de la fiche : {show.created_at.strftime('%d/%m/%Y %H:%M')}\n\n"
                        + f"Email: {contact_email}\n"
                        + f"Téléphone: {contact_phone}\n"
                        + "\n\nRappel : La publication de vos spectacles est gratuite.\n"
                        + "Nous sélectionnons des artistes d'excellence pour offrir aux programmateurs des spectacles professionnels de qualité.\n\n"
                        + "Accompagnement administratif en interne : contrats de cession, contrats de travail et suivi des dates, sans paie ni déclarations sociales.\n"
                        + "\nCordialement,\nL'équipe Spectacle'ment VØtre"
                    )
                    msg = MailMessage(subject="Nouvelle annonce à valider", recipients=[to_addr])  # type: ignore[arg-type]
                    msg.body = body  # type: ignore[assignment]
                    current_app.mail.send(msg)  # type: ignore[attr-defined]
                    current_app.logger.info(f"[MAIL] ✓ Email envoyé à l'admin pour nouvelle annonce: {title}")
                except Exception as e:  # pragma: no cover
                    current_app.logger.error(f"[MAIL] ✗ Envoi impossible (nouvelle annonce): {e}")
                    print("[MAIL] envoi impossible:", e)
            else:
                if not getattr(current_app, "mail", None):
                    current_app.logger.warning("[MAIL] ⚠ Flask-Mail non initialisé - Email non envoyé pour nouvelle annonce")
                elif not current_app.config.get("MAIL_USERNAME"):
                    current_app.logger.warning("[MAIL] ⚠ MAIL_USERNAME non défini - Email non envoyé")
                elif not current_app.config.get("MAIL_PASSWORD"):
                    current_app.logger.warning("[MAIL] ⚠ MAIL_PASSWORD non défini - Email non envoyé")

            flash("Annonce envoyée ! Elle sera visible après validation.", "success")
            # Afficher uniquement le message flash après création (+ raccourci « créer aussi l'autre fiche »)
            return render_template("flash_only_child.html", user=u, show=show)

        cur = current_user()
        if cur and not cur.is_admin and not cur.is_organisateur:
            limite = _limite_cartes_compagnie(cur)
            nb_cartes = Show.query.filter_by(user_id=cur.id).count()
            if nb_cartes >= limite:
                flash(f"Vous avez atteint la limite de {limite} cartes pour votre compte. "
                      f"Abonnez-vous pour en publier jusqu'à {LIMITE_CARTES_ABONNE}.", "warning")
            else:
                flash(f"Vous avez {nb_cartes} carte(s) sur {limite} autorisées.", "info")

        # « Créer aussi l'autre fiche » : reprend les informations d'une fiche de la même compagnie
        # (réservé à son propriétaire ou à l'admin ; sinon ignoré).
        reprise = None
        reprise_id = request.args.get("reprise", type=int)
        if reprise_id:
            source = Show.query.get(reprise_id)
            demandeur = current_user()
            if source and demandeur and (source.user_id == demandeur.id or demandeur.is_admin):
                reprise = fiche_reprise_depuis(source)

        return render_template("submit_form.html", user=current_user(), reprise=reprise,
                               specialites_data=SPECIALITES, evenements_data=EVENEMENTS,
                               lieux_data=LIEUX, regions_data=REGIONS_FRANCE)

    @app.route("/uploads/<path:filename>")
    def uploaded_file(filename):
        from flask import abort
        
        # Tente d'abord de servir le fichier localement (pour compatibilité)
        local_path = Path(current_app.config["UPLOAD_FOLDER"]) / filename
        if local_path.exists():
            response = send_from_directory(current_app.config["UPLOAD_FOLDER"], filename, as_attachment=False)
            response.headers["Cache-Control"] = "public, max-age=31536000"
            return response
        
        # Sinon, rediriger vers une URL S3 presigned (pas de proxy = 0 mémoire)
        s3_bucket = current_app.config.get("S3_BUCKET")
        s3_key = current_app.config.get("S3_KEY")
        s3_secret = current_app.config.get("S3_SECRET")
        s3_region = current_app.config.get("S3_REGION")
        
        if not (s3_bucket and s3_key and s3_secret and boto3):
            current_app.logger.warning(f"[UPLOADS] Fichier non trouvé localement et S3 non configuré: {filename}")
            abort(404)
        
        try:
            import botocore
            s3_client = boto3.client(
                "s3",
                region_name=s3_region,
                aws_access_key_id=s3_key,
                aws_secret_access_key=s3_secret
            )
            # Vérifier que le fichier existe
            s3_client.head_object(Bucket=s3_bucket, Key=filename)
            # URL presigned STABLE (cache partagé) → mise en cache navigateur
            presigned_url = _cached_presigned_url(s3_client, s3_bucket, filename)
            return redirect(presigned_url)
            
        except botocore.exceptions.ClientError as e:
            current_app.logger.error(f"[S3] Fichier introuvable {filename}: {e}")
            abort(404)
        except Exception as e:
            current_app.logger.error(f"[S3] Erreur presigned URL {filename}: {e}")
            abort(404)

    @app.route("/thumbnails/<path:filename>")
    def thumbnail_file(filename):
        """Sert un thumbnail pré-généré (local ou S3). Ne génère PAS depuis l'original S3."""
        from flask import Response

        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in ("png", "jpg", "jpeg", "gif", "webp"):
            return redirect(url_for('uploaded_file', filename=filename))

        thumb_name = "thumb_" + filename.rsplit(".", 1)[0] + ".webp"
        thumb_dir = Path(current_app.config.get("THUMBNAIL_FOLDER",
                         Path(current_app.config["UPLOAD_FOLDER"]).parent / "thumbnails"))

        # 1) Servir depuis le cache local
        thumb_path = thumb_dir / thumb_name
        if thumb_path.exists():
            response = send_from_directory(str(thumb_dir), thumb_name, as_attachment=False)
            response.headers["Cache-Control"] = "public, max-age=31536000"
            return response

        # 2) Tenter de générer depuis un fichier local (pas de download S3)
        local_original = Path(current_app.config["UPLOAD_FOLDER"]) / filename
        if local_original.exists():
            result = generate_thumbnail(filename)
            if result and (thumb_dir / result).exists():
                response = send_from_directory(str(thumb_dir), result, as_attachment=False)
                response.headers["Cache-Control"] = "public, max-age=31536000"
                return response

        # 3) Rediriger vers le thumbnail sur S3 (presigned URL = 0 mémoire)
        s3_bucket = current_app.config.get("S3_BUCKET")
        s3_key = current_app.config.get("S3_KEY")
        s3_secret = current_app.config.get("S3_SECRET")
        s3_region = current_app.config.get("S3_REGION")
        if s3_bucket and s3_key and s3_secret and boto3:
            try:
                s3_client = boto3.client("s3", region_name=s3_region,
                    aws_access_key_id=s3_key, aws_secret_access_key=s3_secret)
                s3_client.head_object(Bucket=s3_bucket, Key=thumb_name)
                presigned_url = _cached_presigned_url(s3_client, s3_bucket, thumb_name)
                return redirect(presigned_url)
            except Exception:
                pass

        # 4) Fallback : rediriger vers l'image originale (aussi en presigned)
        return redirect(url_for('uploaded_file', filename=filename))

    @app.route("/show/<int:show_id>")
    def show_detail(show_id: int):
        """Ancienne URL non slugifiée → redirect 301 vers l'URL SEO canonique.

        Conservée pour ne casser aucun lien externe déjà indexé/partagé.
        """
        show = Show.query.get_or_404(show_id)
        return redirect(url_for("show_detail_seo", slug=show_slug(show)), code=301)

    @app.route("/spectacle/<slug>")
    @limite_pages_publiques("120 per minute; 2000 per hour")
    def show_detail_seo(slug: str):
        """Fiche spectacle — URL SEO (slug + id à la fin, ex : ``france-is-beautiful-565``)."""
        sid = show_id_from_slug(slug)
        if not sid:
            abort(404)
        show = Show.query.get_or_404(sid)
        # Slug canonique : si le titre a été modifié, on redirige vers le slug à jour.
        canonical = show_slug(show)
        if slug != canonical:
            return redirect(url_for("show_detail_seo", slug=canonical), code=301)

        # Seuls les spectacles approuvés sont visibles (sauf pour les admins)
        u = current_user()
        if not show.approved and not (u and u.is_admin):
            flash("Ce spectacle n'est pas encore approuvé.", "warning")
            return redirect(url_for("home"))
        # On ne transmet l'email de contact que si l'admin l'a renseigné (contact_email non vide)
        admin_email = show.contact_email.strip() if show.contact_email and show.contact_email.strip() else None
        
        # Récupérer les spectacles "à la une" pour les afficher en dessous
        spectacles_une = Show.query.filter(
            Show.approved.is_(True),
            Show.category.ilike('%Spectacle à la une%'),
            Show.id != show.id  # Exclure le spectacle actuel
        ).order_by(Show.created_at.desc()).limit(8).all()

        # ── Phase 5 : tracking des vues ──
        import hashlib
        sid_sess = session.get("_id", "")
        ip_raw = request.remote_addr or ""
        ip_h = hashlib.sha256(ip_raw.encode()).hexdigest()[:16]
        already = ShowView.query.filter_by(show_id=show.id, session_id=sid_sess).first() if sid_sess else None
        if not already:
            db.session.add(ShowView(show_id=show.id, session_id=sid_sess, ip_hash=ip_h))
            try:
                db.session.commit()
            except Exception:
                db.session.rollback()
        view_count = ShowView.query.filter_by(show_id=show.id).count()

        # ── Phase 5 : avis approuvés ──
        reviews = Review.query.filter_by(show_id=show.id, approved=True).order_by(Review.created_at.desc()).all()
        avg_rating = 0
        if reviews:
            avg_rating = round(sum(r.rating for r in reviews) / len(reviews), 1)
        
        coords_verrouillees = bool(
            show.contact_email and show.user and show.user.has_active_subscription
            and show.id not in session.get("coords_debloquees", [])
        )
        return render_template("show_detail.html", show=show, user=u, admin_email=admin_email,
                               spectacles_une=spectacles_une, view_count=view_count,
                               reviews=reviews, avg_rating=avg_rating, review_count=len(reviews),
                               coords_verrouillees=coords_verrouillees)

    @app.route("/spectacle/<int:show_id>/ecrire", methods=["POST"])
    @limite_pages_publiques("3 per hour; 5 per day")
    def show_ecrire_compagnie(show_id: int):
        """Demande directe à une compagnie abonnée : courriel à son contact, copie à l'administrateur, coordonnées débloquées."""
        show = Show.query.get_or_404(show_id)
        if not (show.approved and show.contact_email and show.user and show.user.has_active_subscription):
            abort(404)
        slug_url = url_for("show_detail_seo", slug=show_slug(show))

        nom = request.form.get("nom", "").strip()
        structure = request.form.get("structure", "").strip()
        email = request.form.get("email", "").strip()
        telephone = request.form.get("telephone", "").strip()
        message = request.form.get("message", "").strip()
        if not all([nom, structure, email, telephone, message]) or not re.match(r"^[^@\s]+@[^@\s]+$", email):
            flash("Merci de renseigner votre nom, votre structure, un courriel valide, votre téléphone et un message.", "danger")
            return redirect(slug_url)

        if not getattr(current_app, "mail", None):
            flash("L'envoi de la demande n'est pas disponible pour le moment.", "danger")
            return redirect(slug_url)

        date_txt = _date_en_lettres(datetime.now())
        body_html = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><title>Demande de contact</title></head>
<body style="font-family:Arial,sans-serif; color:#333; max-width:600px; margin:0 auto;">
  <div style="background:linear-gradient(135deg,#1b5e20,#2e7d32); padding:20px; text-align:center; border-radius:8px 8px 0 0;">
    <h2 style="color:#fff; margin:0;">Demande de contact pour « {html.escape(show.title or "")} »</h2>
    <p style="color:rgba(255,255,255,0.85); margin:8px 0 0 0;">Via Spectacle'ment VØtre — {date_txt}</p>
  </div>
  <div style="background:#f9f9f9; padding:24px; border-radius:0 0 8px 8px; border:1px solid #e0e0e0;">
    <table style="width:100%; border-collapse:collapse;">
      <tr><td style="padding:6px 0; color:#666; width:120px;">Nom</td><td style="padding:6px 0; font-weight:600;">{html.escape(nom)}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Structure</td><td style="padding:6px 0;">{html.escape(structure)}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Email</td><td style="padding:6px 0;"><a href="mailto:{html.escape(email)}" style="color:#1b5e20;">{html.escape(email)}</a></td></tr>
      <tr><td style="padding:6px 0; color:#666;">Téléphone</td><td style="padding:6px 0;">{html.escape(telephone)}</td></tr>
    </table>
    <h3 style="color:#1b5e20; border-bottom:2px solid #e0e0e0; padding-bottom:8px; margin-top:20px;">Message</h3>
    <div style="background:#fff; padding:14px; border-radius:6px; border:1px solid #e0e0e0; white-space:pre-wrap;">{html.escape(message)}</div>
  </div>
</body></html>"""

        admin_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
        try:
            msg = MailMessage(
                subject=f"Demande de contact — {show.title}",
                recipients=[show.contact_email],
                reply_to=email,
            )
            msg.html = body_html
            current_app.mail.send(msg)
        except Exception as e:
            current_app.logger.error(f"[MAIL] ✗ Demande directe à la compagnie impossible : {e}")
            flash("Votre demande n'a pas pu être envoyée. Merci de réessayer plus tard.", "danger")
            return redirect(slug_url)

        try:
            copie = MailMessage(
                subject=f"[COPIE ADMIN] Demande directe — {show.title} → {show.contact_email}",
                recipients=[admin_addr],
                reply_to=email,
            )
            copie.html = body_html
            current_app.mail.send(copie)
        except Exception as e:
            current_app.logger.warning(f"[MAIL] Copie administrateur non envoyée : {e}")

        for admin_user in User.query.filter(User.is_admin.is_(True)).all():
            db.session.add(Notification(
                user_id=admin_user.id,
                type="demande",
                title="Demande directe à une compagnie abonnée",
                body=f"{nom} ({structure}) a écrit à « {show.user.raison_sociale or show.user.username} » pour « {show.title} ».",
                link=slug_url,
            ))
        db.session.commit()

        session["coords_debloquees"] = list(session.get("coords_debloquees", [])) + [show.id]
        flash("✅ Votre demande a bien été envoyée à la compagnie. Ses coordonnées sont désormais visibles.", "success")
        return redirect(slug_url)

    @app.route("/spectacle/<slug>/siege")
    @limite_pages_publiques("120 per minute; 2000 per hour")
    def show_siege_carte(slug: str):
        """Carte de France avec une punaise sur le siège de la compagnie du spectacle."""
        sid = show_id_from_slug(slug)
        if not sid:
            abort(404)
        show = Show.query.get_or_404(sid)
        if slug != show_slug(show):
            return redirect(url_for("show_siege_carte", slug=show_slug(show)), code=301)

        u = current_user()
        if not show.approved and not (u and u.is_admin):
            flash("Ce spectacle n'est pas encore approuvé.", "warning")
            return redirect(url_for("home"))

        from utils.geo import coords_from_obj
        cie = show.user
        coords = coords_from_obj(cie)
        if not coords:
            flash("La localisation du siège de cette compagnie n'est pas disponible.", "warning")
            return redirect(url_for("show_detail_seo", slug=show_slug(show)))

        nom_cie = cie.raison_sociale or show.raison_sociale or ""
        ville = cie.ville or ""
        cp = cie.code_postal or ""
        popup = " — ".join(part for part in [nom_cie, f"{ville} ({cp})" if cp else ville] if part)
        return render_template("show_siege_carte.html", show=show,
                               lat=coords[0], lng=coords[1],
                               nom_cie=nom_cie, ville=ville, cp=cp, popup=popup)

    @app.route("/api/ma-selection/sieges")
    @limite_pages_publiques("60 per minute; 600 per hour")
    def ma_selection_sieges():
        """Punaises de « Ma sélection » : un point par compagnie (siège), à partir des spectacles sélectionnés."""
        from utils.geo import coords_from_obj
        ids = {int(x) for x in request.args.get("ids", "").split(",") if x.strip().isdigit()}
        if not ids:
            return jsonify([])
        shows = Show.query.filter(Show.id.in_(list(ids)[:30]), Show.approved.is_(True)).all()
        par_cie = {}
        for show in shows:
            cie = show.user
            if not cie or cie.id in par_cie or cie.is_admin or getattr(cie, "is_organisateur", False):
                continue
            coords = coords_from_obj(cie)
            if not coords:
                continue
            par_cie[cie.id] = {
                "nom": cie.raison_sociale or show.raison_sociale or "",
                "url": url_for("compagnie_profile", slug=company_slug(cie)),
                "lat": coords[0],
                "lng": coords[1],
            }
        return jsonify(list(par_cie.values()))

    def _coords_demandeur(cp, ville):
        from utils.geo import coords_from_city, coords_from_cp
        cp = (cp or "").strip()
        ville = (ville or "").strip()
        return (coords_from_city(ville, cp) if ville else None) or (coords_from_cp(cp) if cp else None)

    @app.route("/api/ma-selection/localisation")
    @limite_pages_publiques("60 per minute; 600 per hour")
    def ma_selection_localisation():
        """Punaise rouge du demandeur sur la carte de « Ma sélection », calculée depuis le code postal et la ville saisis."""
        coords = _coords_demandeur(request.args.get("cp", ""), request.args.get("ville", ""))
        if not coords:
            return jsonify({})
        return jsonify({"lat": coords[0], "lng": coords[1]})

    # ---------------------------
    # Profil public d'une compagnie (SEO local business)
    # ---------------------------
    @app.route("/compagnie/<slug>")
    @limite_pages_publiques("120 per minute; 2000 per hour")
    def compagnie_profile(slug):
        """Fiche profil public d'une compagnie / artiste.

        - Slug format : "raison-sociale-<id>" (ID à la fin pour unicité).
        - Ne montre que les users NON admin, NON organisateur, avec ≥ 1 spectacle approuvé.
        - Si le slug ne correspond pas au slug canonique (nom modifié), redirect 301 vers l'URL propre.
        - Fournit toutes les infos pour Schema.org LocalBusiness/PerformingGroup.
        """
        uid = company_id_from_slug(slug)
        if not uid:
            abort(404)
        cie = User.query.get(uid)
        if not cie:
            abort(404)
        if cie.is_admin or getattr(cie, "is_organisateur", False):
            abort(404)

        # Doit avoir au moins un spectacle approuvé pour être indexé publiquement
        shows = (
            Show.query
            .filter(Show.user_id == cie.id, Show.approved.is_(True))
            .order_by(Show.display_order.asc(), Show.created_at.desc())
            .all()
        )
        if not shows:
            abort(404)

        # SEO : rediriger 301 vers l'URL canonique si le slug affiché n'est pas le slug canonique actuel
        canonical_slug = company_slug(cie)
        if slug != canonical_slug:
            return redirect(url_for("compagnie_profile", slug=canonical_slug), code=301)

        # Agrégation des avis sur tous les spectacles de la compagnie (JSON-LD AggregateRating)
        show_ids = [s.id for s in shows]
        cie_reviews = (
            Review.query.filter(Review.show_id.in_(show_ids), Review.approved.is_(True)).all()
            if show_ids else []
        )
        cie_review_count = len(cie_reviews)
        cie_avg_rating = (
            round(sum(r.rating for r in cie_reviews) / cie_review_count, 1)
            if cie_review_count > 0 else 0
        )

        return render_template(
            "compagnie_profile.html",
            cie=cie,
            shows=shows,
            user=current_user(),
            canonical_slug=canonical_slug,
            cie_avg_rating=cie_avg_rating,
            cie_review_count=cie_review_count,
        )

    def _enregistrer_demande_selection(shows, champs, coords_demandeur):
        """Conserve la demande avec un instantané de la carte : punaise rouge du demandeur et punaises des compagnies."""
        from models.models import DemandeSelection
        from utils.geo import coords_from_obj
        compagnies = {}
        spectacles = []
        for show in shows:
            cie = show.user
            if cie and cie.id not in compagnies:
                coords = coords_from_obj(cie)
                compagnies[cie.id] = {
                    "nom": cie.raison_sociale or "",
                    "url": url_for("compagnie_profile", slug=company_slug(cie)),
                    "lat": coords[0] if coords else None,
                    "lng": coords[1] if coords else None,
                }
            spectacles.append({
                "titre": show.title or "",
                "url": url_for("show_detail_seo", slug=show_slug(show)),
                "cie": (cie.raison_sociale if cie else "") or "",
                "abonnee": bool(cie and cie.has_active_subscription),
            })
        demande = DemandeSelection(
            **champs,
            lat=coords_demandeur[0] if coords_demandeur else None,
            lng=coords_demandeur[1] if coords_demandeur else None,
            spectacles_json=json.dumps(spectacles, ensure_ascii=False),
            compagnies_json=json.dumps(list(compagnies.values()), ensure_ascii=False),
        )
        db.session.add(demande)
        _purger_demandes_selection()
        db.session.commit()

    @app.route("/ma-selection")
    def ma_selection():
        # Page "sélection" (panier non marchand) : le contenu est géré côté
        # navigateur via localStorage, aucune donnée serveur n'est requise ici.
        return render_template("ma_selection.html", user=current_user())

    @app.route("/ma-selection/demande", methods=["POST"])
    @limite_pages_publiques("3 per hour; 5 per day")
    def ma_selection_demande():
        """Demande groupée : un seul courriel à l'administrateur pour les spectacles cochés dans « Ma sélection »."""
        ids = sorted({int(x) for x in request.form.getlist("show_ids") if x.isdigit()})
        shows = (
            Show.query.filter(Show.id.in_(ids[:30]), Show.approved.is_(True)).all() if ids else []
        )
        if not shows:
            flash("Cochez au moins un spectacle de votre sélection.", "danger")
            return redirect(url_for("ma_selection"))

        nom = request.form.get("nom", "").strip()
        structure = request.form.get("structure", "").strip()
        email = request.form.get("email", "").strip()
        telephone = request.form.get("telephone", "").strip()
        code_postal = request.form.get("code_postal", "").strip()
        ville = request.form.get("ville", "").strip()
        message = request.form.get("message", "").strip()
        if not all([nom, structure, email, telephone, code_postal, ville, message]) or not re.match(r"^[^@\s]+@[^@\s]+$", email):
            flash("Merci de renseigner votre nom, votre structure, un courriel valide, votre téléphone, votre code postal, votre ville et un message.", "danger")
            return redirect(url_for("ma_selection"))

        if not getattr(current_app, "mail", None):
            flash("L'envoi de la demande n'est pas disponible pour le moment.", "danger")
            return redirect(url_for("ma_selection"))

        lignes = ""
        for show in shows:
            cie = show.user
            cie_nom = (cie.raison_sociale if cie else "") or ""
            statut = (
                '<span style="color:#1b5e20; font-weight:700;">Compagnie abonnée</span>'
                if cie and cie.has_active_subscription
                else '<span style="color:#b26a00; font-weight:700;">Compagnie non abonnée</span>'
            )
            lignes += (
                f'<li style="padding:6px 0;">'
                f'<a href="{url_for("show_detail_seo", slug=show_slug(show), _external=True)}" '
                f'style="color:#1b5e20; font-weight:600;">{html.escape(show.title or "")}</a>'
                f'{" — " + html.escape(cie_nom) if cie_nom else ""} — {statut}</li>'
            )
        date_txt = _date_en_lettres(datetime.now())
        body_html = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><title>Demande groupée</title></head>
<body style="font-family:Arial,sans-serif; color:#333; max-width:600px; margin:0 auto;">
  <div style="background:linear-gradient(135deg,#1b5e20,#2e7d32); padding:20px; text-align:center; border-radius:8px 8px 0 0;">
    <h2 style="color:#fff; margin:0;">Demande groupée de compagnies</h2>
    <p style="color:rgba(255,255,255,0.85); margin:8px 0 0 0;">Via Spectacle'ment VØtre — {date_txt}</p>
  </div>
  <div style="background:#f9f9f9; padding:24px; border-radius:0 0 8px 8px; border:1px solid #e0e0e0;">
    <h3 style="color:#1b5e20; border-bottom:2px solid #e0e0e0; padding-bottom:8px;">Coordonnées du demandeur</h3>
    <table style="width:100%; border-collapse:collapse;">
      <tr><td style="padding:6px 0; color:#666; width:120px;">Nom</td><td style="padding:6px 0; font-weight:600;">{html.escape(nom)}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Structure</td><td style="padding:6px 0;">{html.escape(structure)}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Email</td><td style="padding:6px 0;"><a href="mailto:{html.escape(email)}" style="color:#1b5e20;">{html.escape(email)}</a></td></tr>
      <tr><td style="padding:6px 0; color:#666;">Téléphone</td><td style="padding:6px 0;">{html.escape(telephone)}</td></tr>
            <tr><td style="padding:6px 0; color:#666;">Localisation</td><td style="padding:6px 0;">{html.escape(ville)} ({html.escape(code_postal)})</td></tr>
    </table>

          <h3 style="color:#1b5e20; border-bottom:2px solid #e0e0e0; padding-bottom:8px; margin-top:20px;">Spectacles sélectionnés</h3>
    <ul style="margin:0; padding-left:20px;">{lignes}</ul>

    {f'<h3 style="color:#1b5e20; border-bottom:2px solid #e0e0e0; padding-bottom:8px; margin-top:20px;">Message</h3><div style="background:#fff; padding:14px; border-radius:6px; border:1px solid #e0e0e0; white-space:pre-wrap;">{html.escape(message)}</div>' if message else ''}

    <div style="margin-top:20px; text-align:center;">
      <a href="mailto:{html.escape(email)}?subject=Réponse à votre demande groupée"
         style="display:inline-block; padding:12px 28px; background:#1b5e20; color:#fff; text-decoration:none; border-radius:8px; font-weight:700;">
        Répondre au demandeur
      </a>
    </div>
  </div>
</body></html>"""

        admin_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
        try:
            msg = MailMessage(
                subject=f"Demande groupée — {len(shows)} spectacle(s) — {structure}",
                recipients=[admin_addr],
            )
            msg.html = body_html
            current_app.mail.send(msg)
        except Exception as e:
            current_app.logger.error(f"[MAIL] ✗ Envoi impossible (demande groupée) : {e}")
            flash("Votre demande n'a pas pu être envoyée. Merci de réessayer plus tard.", "danger")
            return redirect(url_for("ma_selection"))

        # Récapitulatif identique au demandeur
        try:
            recap = MailMessage(subject="Votre demande groupée — Spectacle'ment VØtre", recipients=[email])
            recap.html = body_html
            current_app.mail.send(recap)
        except Exception as e:
            current_app.logger.warning(f"[MAIL] Récapitulatif non envoyé au demandeur : {e}")

        # Conservation 6 mois pour l'administrateur (fiche + carte). Un échec d'enregistrement ne bloque pas la demande déjà envoyée.
        try:
            _enregistrer_demande_selection(
                shows,
                dict(nom=nom, structure=structure, email=email, telephone=telephone,
                     code_postal=code_postal, ville=ville, message=message),
                _coords_demandeur(code_postal, ville),
            )
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"[SELECTION] Demande non conservée : {e}")

        flash("✅ Votre demande groupée a bien été envoyée ! Un récapitulatif vous a été adressé par courriel.", "success")
        return redirect(url_for("ma_selection"))

    @app.route("/demande-devis/<int:show_id>", methods=["GET", "POST"])
    def demande_devis(show_id: int):
        show = Show.query.get_or_404(show_id)
        if request.method == "POST":
            nom = request.form.get("nom", "").strip()
            structure = request.form.get("structure", "").strip()
            email = request.form.get("email", "").strip()
            telephone = request.form.get("telephone", "").strip()
            code_postal = request.form.get("code_postal", "").strip()
            ville = request.form.get("ville", "").strip()
            region = request.form.get("region", "").strip()
            departement = request.form.get("departement", "").strip()
            if not departement and code_postal:
                departement = code_postal[:2]
            date_manifestation = request.form.get("date_manifestation", "").strip()
            budget = request.form.get("budget", "").strip()
            type_lieu = request.form.get("type_lieu", "").strip()
            preference_local = request.form.get("preference_local") == "1"
            message = request.form.get("message", "").strip()

            if not all([nom, structure, email, telephone, date_manifestation, budget, message]):
                flash("Veuillez remplir les champs obligatoires (nom, structure, email, téléphone, date, budget, message).", "danger")
                return render_template("demande_devis.html", show=show, user=current_user())

            import re as _re
            if not _re.match(r"^\d{5}$", code_postal):
                flash("Veuillez saisir un code postal valide (5 chiffres).", "danger")
                return render_template("demande_devis.html", show=show, user=current_user())

            _enregistrer_demande_devis(
                source="formulaire_public", show_id=show.id, spectacle=show.title,
                nom=nom, structure=structure, email=email, telephone=telephone,
                code_postal=code_postal, ville=ville, region=region, departement=departement,
                date_manifestation=date_manifestation, budget=budget, type_lieu=type_lieu,
                preference_local=preference_local, message=message,
            )

            # Envoi email à la compagnie + admin en copie
            if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME"):
                try:
                    admin_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                    compagnie_addr = show.contact_email  # Email de la compagnie (peut être None)

                    body_html = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><title>Demande de devis</title></head>
<body style="font-family:Arial,sans-serif; color:#333; max-width:600px; margin:0 auto;">
  <div style="background:linear-gradient(135deg,#1b5e20,#2e7d32); padding:20px; text-align:center; border-radius:8px 8px 0 0;">
    <h2 style="color:#fff; margin:0;">Nouvelle demande de devis</h2>
    <p style="color:rgba(255,255,255,0.85); margin:8px 0 0 0;">Via Spectacle'ment VØtre</p>
  </div>
  <div style="background:#f9f9f9; padding:24px; border-radius:0 0 8px 8px; border:1px solid #e0e0e0;">

    <div style="background:#e8f5e9; padding:14px; border-radius:8px; margin-bottom:16px; border-left:4px solid #2e7d32;">
      <p style="margin:0; font-weight:700; color:#1b5e20; font-size:1.05rem;">{show.title}</p>
      <p style="margin:4px 0 0 0; color:#555; font-size:0.9rem;">{show.raison_sociale or ''} — {show.category or ''} — {show.region or ''}</p>
    </div>

    <h3 style="color:#1b5e20; border-bottom:2px solid #e0e0e0; padding-bottom:8px;">Coordonnées du demandeur</h3>
    <table style="width:100%; border-collapse:collapse;">
      <tr><td style="padding:6px 0; color:#666; width:120px;">Nom</td><td style="padding:6px 0; font-weight:600;">{nom}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Structure</td><td style="padding:6px 0;">{structure or '—'}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Email</td><td style="padding:6px 0;"><a href="mailto:{email}" style="color:#1b5e20;">{email}</a></td></tr>
      <tr><td style="padding:6px 0; color:#666;">Téléphone</td><td style="padding:6px 0;">{telephone or '—'}</td></tr>
    </table>

    <h3 style="color:#1b5e20; border-bottom:2px solid #e0e0e0; padding-bottom:8px; margin-top:20px;">Événement</h3>
    <table style="width:100%; border-collapse:collapse;">
      <tr><td style="padding:6px 0; color:#666; width:120px;">Date</td><td style="padding:6px 0;">{date_manifestation or '—'}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Lieu</td><td style="padding:6px 0;">{ville or '—'} ({code_postal}){f' — {region}' if region else ''}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Département</td><td style="padding:6px 0;">{departement or '—'}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Type de lieu</td><td style="padding:6px 0;">{type_lieu or '—'}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Budget</td><td style="padding:6px 0; font-weight:700; color:#2e7d32;">{budget or '—'}</td></tr>
      <tr><td style="padding:6px 0; color:#666;">Préférence</td><td style="padding:6px 0;">{'🏡 Artiste local (région / dpt)' if preference_local else 'Aucune préférence géographique'}</td></tr>
    </table>

    <h3 style="color:#1b5e20; border-bottom:2px solid #e0e0e0; padding-bottom:8px; margin-top:20px;">Message</h3>
    <div style="background:#fff; padding:14px; border-radius:6px; border:1px solid #e0e0e0; white-space:pre-wrap;">{message}</div>

    <div style="margin-top:20px; text-align:center;">
      <a href="mailto:{email}?subject=Réponse à votre demande de devis — {show.title}"
         style="display:inline-block; padding:12px 28px; background:#1b5e20; color:#fff; text-decoration:none; border-radius:8px; font-weight:700;">
        Répondre au demandeur
      </a>
    </div>

    <p style="margin-top:20px; font-size:0.8rem; color:#999; text-align:center;">
      Fiche spectacle : <a href="{url_for('show_detail_seo', slug=show_slug(show), _external=True)}" style="color:#1b5e20;">{url_for('show_detail_seo', slug=show_slug(show), _external=True)}</a>
    </p>
  </div>
</body>
</html>"""

                    # Destinataire : admin uniquement (l'admin contacte ensuite la compagnie)
                    recipients = [admin_addr]

                    msg = MailMessage(
                        subject=f"Demande de devis — {show.title} ({type_lieu or 'événement'})",
                        recipients=recipients
                    )
                    msg.html = body_html
                    current_app.mail.send(msg)
                    current_app.logger.info(f"[MAIL] ✓ Email devis envoyé pour show #{show.id} à {recipients}")

                    # Accusé de réception au demandeur
                    try:
                        accuse_html = f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif; color:#333; max-width:600px; margin:0 auto;">
  <div style="background:linear-gradient(135deg,#1b5e20,#2e7d32); padding:20px; text-align:center; border-radius:8px 8px 0 0;">
    <h2 style="color:#fff; margin:0;">Demande bien reçue !</h2>
  </div>
  <div style="background:#f9f9f9; padding:24px; border-radius:0 0 8px 8px; border:1px solid #e0e0e0;">
    <p>Bonjour <strong>{nom}</strong>,</p>
    <p>Nous avons bien reçu votre demande de devis pour le spectacle <strong>« {show.title} »</strong>.</p>
    <p>Notre équipe la traite dans les plus brefs délais et reviendra vers vous très rapidement.</p>
    <p style="margin-top:20px; font-size:0.85rem; color:#666;">— L'équipe Spectacle'ment VØtre</p>
  </div>
</body></html>"""
                        accuse_msg = MailMessage(
                            subject=f"Votre demande de devis — {show.title}",
                            recipients=[email]
                        )
                        accuse_msg.html = accuse_html
                        current_app.mail.send(accuse_msg)
                    except Exception:
                        pass  # L'accusé de réception est facultatif

                except Exception as e:
                    current_app.logger.error(f"[MAIL] ✗ Envoi impossible (demande devis): {e}")

            flash("✅ Votre demande a bien été envoyée ! Nous vous répondrons rapidement.", "success")
            return redirect(url_for("show_detail_seo", slug=show_slug(show)))

        return render_template("demande_devis.html", show=show, user=current_user())

    # ---------------------------
    # Espace Compagnie
    # ---------------------------
    @app.route("/dashboard", endpoint="company_dashboard")
    @login_required
    def company_dashboard():
        u = current_user()
        if u and u.is_admin:
            return redirect(url_for("admin_dashboard"))
        my_shows = Show.query.filter_by(user_id=u.id).order_by(Show.created_at.desc()).all() if u else []
        return render_template("company_dashboard.html", user=u, shows=my_shows)

    @app.route("/my/shows/<int:show_id>/edit", methods=["GET","POST"], endpoint="show_edit_self")
    @login_required
    def show_edit_self(show_id: int):
        s = Show.query.get_or_404(show_id)
        u = current_user()
        if not u or not (u.is_admin or s.user_id == u.id):
            flash("Accès refusé.", "danger")
            return redirect(url_for("company_dashboard"))

        if request.method == "POST":
            s.raison_sociale = request.form.get("raison_sociale","").strip() or None
            s.title = request.form.get("title","").strip()
            from utils.sanitize import sanitize_html, enforce_word_limit
            _desc = sanitize_html(request.form.get("description",""))
            _desc, _orig_wc, _final_wc = enforce_word_limit(_desc, MAX_DESCRIPTION_WORDS)
            if _orig_wc > MAX_DESCRIPTION_WORDS:
                flash(f"Description raccourcie automatiquement à {MAX_DESCRIPTION_WORDS} mots (elle en contenait {_orig_wc}).", "warning")
            s.description = _desc
            s.region = fix_mojibake(request.form.get("region","").strip()) or None
            s.location = request.form.get("location","").strip()
            s.age_range = (request.form.get("age_range","") or None)
            s.site_internet = request.form.get("site_internet","").strip() or None
            s.lien_youtube = request.form.get("lien_youtube","").strip() or None
            s.contact_email = request.form.get("contact_email","").strip() or None
            s.contact_phone = request.form.get("contact_phone","").strip() or None

            # Matching : mise à jour des 4 axes
            spec_list = request.form.getlist("specialites")
            reg_list = request.form.getlist("regions_intervention")

            # Validation : au moins 1 spécialité et 1 région + limites max
            if not spec_list:
                flash("Veuillez cocher au moins une spécialité artistique.", "danger")
                return redirect(request.url)
            if len(spec_list) > 5:
                flash("Maximum 5 spécialités autorisées.", "danger")
                return redirect(request.url)
            # Une fiche porte sur un seul secteur : spectacle OU animation (l'admin reste libre)
            if sector_of(spec_list) == "mixte" and not (u and u.is_admin):
                flash(MSG_FICHE_MIXTE, "danger")
                return redirect(request.url)
            if not reg_list:
                flash("Veuillez cocher au moins une région d'intervention.", "danger")
                return redirect(request.url)

            evt_list = request.form.getlist("evenements")
            lieux_list = request.form.getlist("lieux_intervention")

            s.specialites = ",".join(spec_list) if spec_list else None
            s.category = spec_list[0] if spec_list else (s.category or "")
            # NB : on ne réécrit plus s.evenements (axe retiré des formulaires) ;
            # la valeur existante est préservée (encore utilisée par le SEO/catalogue).
            s.lieux_intervention = ",".join(lieux_list) if lieux_list else None
            s.regions_intervention = ",".join(reg_list) if reg_list else None

            # Public ciblé v2 (catégories + sous-options)
            _pc_cats = request.form.getlist("public_categories")
            _pc_subs = request.form.getlist("public_sous_options")
            # Vérifier les dépendances 'requires'
            _exclusive_checked = False
            for _cat_def in PUBLIC_CIBLE_CATEGORIES:
                for _ex in _cat_def.get("exclusive_subs", []) or []:
                    if _ex in _pc_subs:
                        _exclusive_checked = True
                        break
                if _exclusive_checked:
                    break
            _missing_req = []
            if not _exclusive_checked:
                for _cat_def in PUBLIC_CIBLE_CATEGORIES:
                    if _cat_def["code"] in _pc_cats:
                        for _req in _cat_def.get("requires", []) or []:
                            if _req not in _pc_cats:
                                _missing_req.append((_cat_def["code"], _req))
                                continue
                            _req_subs = [c[0] for c in next((c["sous_options"] for c in PUBLIC_CIBLE_CATEGORIES if c["code"] == _req), [])]
                            if not any(_x in _req_subs for _x in _pc_subs):
                                _missing_req.append((_cat_def["code"], _req))
            if _missing_req:
                msg = " ; ".join(f"« {a} » requiert une option dans « {b} »" for a, b in _missing_req)
                flash(f"Public ciblé incomplet : {msg}", "danger")
                return redirect(request.url)
            s.public_categories = ",".join(_pc_cats) or None
            s.public_sous_options = ",".join(_pc_subs) or None

            # Région principale : on utilise la région de la compagnie telle
            # qu'indiquée à son inscription (user.region). Fallback sur le champ
            # du formulaire ou la 1ère région d'intervention si l'owner n'a pas
            # de région renseignée.
            _owner = s.user or u
            if _owner and _owner.region:
                s.region = _owner.region
            elif not s.region:
                s.region = reg_list[0] if reg_list else None

            date_str = request.form.get("date","").strip()
            if date_str:
                try:
                    s.date = datetime.strptime(date_str, "%Y-%m-%d").date()
                except Exception:
                    flash("Format de date invalide (AAAA-MM-JJ).", "warning")
            else:
                s.date = None

            file = request.files.get("file")
            if file and file.filename:
                if not allowed_file(file.filename):
                    flash("Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)
                
                # Vérifier la taille du fichier
                is_valid, error_msg = validate_file_size(file)
                if not is_valid:
                    flash(error_msg, "danger")
                    return redirect(request.url)

                # Supprimer l'ancien fichier (best-effort)
                if s.file_name:
                    delete_file_s3(s.file_name)
                    try:
                        old_local = Path(current_app.config["UPLOAD_FOLDER"]) / s.file_name
                        if old_local.exists():
                            old_local.unlink()
                    except Exception:
                        pass

                # Upload S3 (fallback local si S3 non configuré)
                try:
                    new_name = upload_file_local(file)
                    s.file_name = new_name
                    s.file_mimetype = file.mimetype
                except Exception as e:
                    current_app.logger.error(f"Erreur upload fichier principal: {e}")
                    flash("Erreur lors de l'enregistrement du fichier. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            # Gestion de la photo 2 pour le diaporama
            file2 = request.files.get("file2")
            if file2 and file2.filename:
                if not allowed_file(file2.filename):
                    flash("Photo 2 : Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)
                is_valid, error_msg = validate_file_size(file2)
                if not is_valid:
                    flash(f"Photo 2 : {error_msg}", "danger")
                    return redirect(request.url)
                if s.file_name2:
                    delete_file_s3(s.file_name2)
                    try:
                        old_local = Path(current_app.config["UPLOAD_FOLDER"]) / s.file_name2
                        if old_local.exists():
                            old_local.unlink()
                    except Exception:
                        pass
                try:
                    s.file_name2 = upload_file_local(file2)
                    s.file_mimetype2 = file2.mimetype
                except Exception as e:
                    current_app.logger.error(f"Erreur upload photo 2: {e}")
                    flash("Erreur lors de l'enregistrement de la photo 2. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            # Gestion de la photo 3 pour le diaporama
            file3 = request.files.get("file3")
            if file3 and file3.filename:
                if not allowed_file(file3.filename):
                    flash("Photo 3 : Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)
                is_valid, error_msg = validate_file_size(file3)
                if not is_valid:
                    flash(f"Photo 3 : {error_msg}", "danger")
                    return redirect(request.url)
                if s.file_name3:
                    delete_file_s3(s.file_name3)
                    try:
                        old_local = Path(current_app.config["UPLOAD_FOLDER"]) / s.file_name3
                        if old_local.exists():
                            old_local.unlink()
                    except Exception:
                        pass
                try:
                    s.file_name3 = upload_file_local(file3)
                    s.file_mimetype3 = file3.mimetype
                except Exception as e:
                    current_app.logger.error(f"Erreur upload photo 3: {e}")
                    flash("Erreur lors de l'enregistrement de la photo 3. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            db.session.commit()
            flash("Spectacle mis à jour.", "success")
            return render_template("flash_only_child.html", user=u)

        return render_template("show_form_edit.html", show=s, user=u,
                               specialites_data=SPECIALITES, evenements_data=EVENEMENTS,
                               lieux_data=LIEUX, regions_data=REGIONS_FRANCE)

    @app.route("/my/shows/<int:show_id>/delete", methods=["POST"], endpoint="show_delete_self")
    @login_required
    def show_delete_self(show_id: int):
        s = Show.query.get_or_404(show_id)
        u = current_user()

        if not u or not (u.is_admin or s.user_id == u.id):
            flash("Accès refusé.", "danger")
            return redirect(url_for("company_dashboard"))

        # Supprimer tous les fichiers (photo 1, 2 et 3)
        for fname in [s.file_name, s.file_name2, s.file_name3]:
            if fname:
                delete_file_s3(fname)
                p = Path(current_app.config["UPLOAD_FOLDER"]) / fname
                if p.exists():
                    try:
                        p.unlink()
                    except Exception:
                        pass

        # Supprimer les enregistrements liés (FK sans CASCADE)
        from models.models import ShowView, Review, Conversation, Message
        ShowView.query.filter_by(show_id=s.id).delete()
        Review.query.filter_by(show_id=s.id).delete()
        for conv in Conversation.query.filter_by(show_id=s.id).all():
            Message.query.filter_by(conversation_id=conv.id).delete()
            db.session.delete(conv)

        db.session.delete(s)
        db.session.commit()
        flash("Spectacle supprimé.", "success")
        return render_template("flash_only_child.html", user=u)

    # ---------------------------
    # Espace Admin
    # ---------------------------
    class _AdminSearchPagination:
        """Objet léger imitant l'API de Flask-SQLAlchemy Pagination pour l'admin search.

        Utilisé quand la recherche par mot entier nécessite un filtrage Python
        (après pré-filtre SQL) et donc une pagination manuelle.
        """
        def __init__(self, page, pages, total, per_page):
            self.page = page
            self.pages = pages
            self.total = total
            self.per_page = per_page
            self.has_prev = page > 1
            self.has_next = page < pages
            self.prev_num = page - 1 if self.has_prev else None
            self.next_num = page + 1 if self.has_next else None

        def iter_pages(self, left_edge=1, right_edge=1, left_current=2, right_current=2):
            last = 0
            for num in range(1, self.pages + 1):
                if (num <= left_edge
                        or (num > self.page - left_current - 1
                            and num < self.page + right_current)
                        or num > self.pages - right_edge):
                    if last + 1 != num:
                        yield None
                    yield num
                    last = num

    @app.route("/admin", endpoint="admin_dashboard")
    @login_required
    @admin_required
    def admin_dashboard():
        page = request.args.get("page", 1, type=int)
        q = (request.args.get("q") or "").strip()
        cie = (request.args.get("cie") or "").strip()
        abo = request.args.get("abo", "all")
        if abo not in ("1", "0"):
            abo = "all"

        per_page = 30

        base_q = Show.query.options(joinedload(Show.user))
        if cie or abo != "all":
            base_q = base_q.outerjoin(User, Show.user_id == User.id)
        if cie:
            like_cie = f"%{cie}%"
            base_q = base_q.filter(or_(
                Show.raison_sociale.ilike(like_cie),
                User.raison_sociale.ilike(like_cie),
                User.username.ilike(like_cie),
            ))
        if abo != "all":
            # Même règle que User.has_active_subscription : coché et non expiré.
            actif = and_(
                User.is_subscribed.is_(True),
                or_(User.subscribed_until.is_(None), User.subscribed_until > datetime.utcnow()),
            )
            if abo == "1":
                base_q = base_q.filter(actif)
            else:
                base_q = base_q.filter(User.id.isnot(None), ~actif)

        if q:
            # Pré-filtre SQL rapide (indexable) : toutes les descriptions contenant
            # la sous-chaîne (peut inclure des faux positifs, ex. "pirate" dans "aspirateur").
            like_pattern = f"%{q}%"
            candidates = (
                base_q
                .filter(Show.description.ilike(like_pattern))
                .order_by(Show.created_at.desc())
                .all()
            )
            # Raffinage Python : match du MOT ENTIER uniquement (word boundary Unicode).
            # Élimine les faux positifs comme "aspirateur" quand on cherche "pirate".
            word_re = re.compile(r"\b" + re.escape(q) + r"\b", re.IGNORECASE | re.UNICODE)
            filtered = [s for s in candidates if s.description and word_re.search(s.description)]

            total = len(filtered)
            pages = max(1, (total + per_page - 1) // per_page) if total else 1
            page = max(1, min(page, pages))
            start = (page - 1) * per_page
            shows = filtered[start:start + per_page]
            pagination = _AdminSearchPagination(page=page, pages=pages, total=total, per_page=per_page)
        else:
            pagination = base_q.order_by(Show.created_at.desc()).paginate(
                page=page, per_page=per_page, error_out=False
            )
            shows = pagination.items

        # Liste des spectacles en attente (non paginée pour le badge, non affectée par la recherche)
        pending = Show.query.filter_by(approved=False).all()

        return render_template(
            "admin_dashboard.html",
            user=current_user(),
            shows=shows,
            pending=pending,
            pagination=pagination,
            q=q,
            cie=cie,
            abo=abo,
        )
    
    @app.route("/admin/statistiques", endpoint="admin_statistics")
    @login_required
    @admin_required
    def admin_statistics():
        """Route des statistiques : affiche un message si une requête dépasse le délai."""
        from sqlalchemy.exc import SQLAlchemyError

        try:
            return _rendre_statistiques_visiteurs()
        except SQLAlchemyError as e:
            db.session.rollback()
            current_app.logger.error(f"[admin_statistics] requête en échec ou trop lente : {e}")
            period = request.args.get("period", "7", type=str)
            if period not in ("today", "1", "7", "30", "90", "year"):
                period = "7"
            return render_template(
                "admin_statistics.html",
                user=current_user(),
                total_visits=0,
                total_bots=0,
                total_humans=0,
                unique_visitors=0,
                unique_humans=0,
                unique_bots=0,
                top_pages=[],
                top_referrers=[],
                visits_by_day=[],
                max_visitors_per_day=1,
                recent_visitors=[],
                active_users=[],
                days=7,
                period=period,
                period_label="Indisponible",
                annee=None,
                annees=(datetime.utcnow().year - 1, datetime.utcnow().year),
                stats_error=(
                    "Les statistiques n'ont pas pu être calculées : la requête a dépassé "
                    "le délai de 20 secondes. Essayez une période plus courte."
                ),
            )

    def _rendre_statistiques_visiteurs():
        """
        Page de statistiques des visiteurs (conforme RGPD - données anonymisées)
        
        Optimisations appliquées :
        - Filtre is_bot == False sur toutes les requêtes (humains uniquement)
        - Regroupement des comptages en 1 requête au lieu de 6 (performance)
        - Suppression de la vue horaire instable (DATE_TRUNC PostgreSQL)
        - 100 derniers visiteurs humains au lieu de 200
        - Affichage des VISITEURS UNIQUES par jour (COUNT DISTINCT session_id)
        """
        from sqlalchemy import func, desc, text
        from sqlalchemy.exc import ProgrammingError, SQLAlchemyError
        from datetime import timedelta

        # Whitelist des périodes autorisées (protection contre period=99999 → OOM)
        allowed_periods = ("today", "1", "7", "30", "90", "year")
        period = request.args.get("period", "7", type=str)
        if period not in allowed_periods:
            period = "7"

        maintenant = datetime.utcnow()
        # Borne haute exclue de la période (None = maintenant). Utilisée pour une année passée.
        hi = None
        annee = None
        if period == "year":
            # Années disponibles : l'année précédente et l'année en cours (cf. clean_visitor_logs.py)
            annee = request.args.get("year", maintenant.year, type=int)
            if annee not in (maintenant.year - 1, maintenant.year):
                annee = maintenant.year
            date_limit = datetime(annee, 1, 1)
            if annee < maintenant.year:
                hi = datetime(annee + 1, 1, 1)
            days = max(((hi or maintenant) - date_limit).days, 1)
            period_label = f"Année {annee}"
        elif period == "today":
            # Depuis minuit aujourd'hui (00:00:00)
            date_limit = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
            days = 1
            period_label = "Aujourd'hui"
        else:
            days = int(period)
            date_limit = maintenant - timedelta(days=days)
            period_label = f"{days} dernier{'s' if days > 1 else ''} jour{'s' if days > 1 else ''}"
        
        # Sur PostgreSQL, une requête trop longue échoue après 20 s au lieu de bloquer le worker
        if db.engine.dialect.name == "postgresql":
            db.session.execute(text("SET LOCAL statement_timeout = '20s'"))

        # Jours déjà résumés (visitor_daily_stat) + logs bruts restants (jour courant et
        # jours pas encore résumés). Les totaux « uniques » sont la somme des visiteurs
        # uniques par jour : un visiteur présent sur deux jours est compté deux fois.
        from datetime import time as dt_time
        from types import SimpleNamespace

        dernier_resume = db.session.query(func.max(VisitorDailyStat.day)).filter(
            VisitorDailyStat.kind == "total_human").scalar()
        jour_debut = date_limit.date() if date_limit.time() == dt_time() else date_limit.date() + timedelta(days=1)
        jour_fin = None
        if dernier_resume is not None:
            jour_fin = dernier_resume + timedelta(days=1)
            if hi is not None:
                jour_fin = min(jour_fin, hi.date())
        if jour_fin is not None and jour_fin > jour_debut:
            plages_brutes = []
            if date_limit < datetime.combine(jour_debut, dt_time()):
                plages_brutes.append((date_limit, datetime.combine(jour_debut, dt_time())))
            plages_brutes.append((datetime.combine(jour_fin, dt_time()), hi))
        else:
            jour_debut = jour_fin = None
            plages_brutes = [(date_limit, hi)]

        def _filtre_brut():
            return or_(*[
                and_(VisitorLog.visited_at >= debut, VisitorLog.visited_at < fin) if fin else VisitorLog.visited_at >= debut
                for debut, fin in plages_brutes
            ])

        def _resume(kind):
            if jour_debut is None:
                return []
            return db.session.query(VisitorDailyStat.key, func.sum(VisitorDailyStat.hits)).filter(
                VisitorDailyStat.kind == kind,
                VisitorDailyStat.day >= jour_debut,
                VisitorDailyStat.day < jour_fin,
            ).group_by(VisitorDailyStat.key).all()

        def _fusionner(*sources):
            cumul = {}
            for source in sources:
                for key, hits in source:
                    cle = str(key)
                    cumul[cle] = cumul.get(cle, 0) + int(hits or 0)
            return cumul

        # Totaux : [visites, visiteurs uniques] par catégorie (humain / robot)
        totaux = {"total_bot": [0, 0], "total_human": [0, 0]}
        if jour_debut is not None:
            for kind, hits, sessions in db.session.query(
                VisitorDailyStat.kind,
                func.sum(VisitorDailyStat.hits),
                func.sum(VisitorDailyStat.sessions),
            ).filter(
                VisitorDailyStat.kind.in_(("total_bot", "total_human")),
                VisitorDailyStat.day >= jour_debut,
                VisitorDailyStat.day < jour_fin,
            ).group_by(VisitorDailyStat.kind).all():
                totaux[kind] = [int(hits or 0), int(sessions or 0)]
        for est_bot, hits, sessions in db.session.query(
            VisitorLog.is_bot,
            func.count(VisitorLog.id),
            func.count(func.distinct(VisitorLog.session_id)),
        ).filter(_filtre_brut()).group_by(VisitorLog.is_bot).all():
            cle = "total_bot" if est_bot else "total_human"
            totaux[cle][0] += hits
            totaux[cle][1] += sessions

        total_bots, unique_bots = totaux["total_bot"]
        total_humans, unique_humans = totaux["total_human"]
        total_visits = total_bots + total_humans

        # Total visiteurs uniques
        unique_visitors = unique_humans + unique_bots
        
        # Pages les plus visitées - HUMAINS UNIQUEMENT
        pages = _fusionner(
            _resume("page"),
            db.session.query(VisitorLog.page_url, func.count(VisitorLog.id)).filter(
                _filtre_brut(), VisitorLog.is_bot == False
            ).group_by(VisitorLog.page_url).all(),
        )
        top_pages = [
            SimpleNamespace(page_url=k, visits=v)
            for k, v in sorted(pages.items(), key=lambda kv: kv[1], reverse=True)[:10]
        ]
        
        # Référents (d'où viennent les visiteurs) - HUMAINS UNIQUEMENT
        referrers = _fusionner(
            _resume("referrer"),
            db.session.query(VisitorLog.referrer, func.count(VisitorLog.id)).filter(
                _filtre_brut(), VisitorLog.referrer.isnot(None), VisitorLog.is_bot == False
            ).group_by(VisitorLog.referrer).all(),
        )
        top_referrers = [
            SimpleNamespace(referrer=k, visits=v)
            for k, v in sorted(referrers.items(), key=lambda kv: kv[1], reverse=True)[:10]
        ]

        # Visiteurs uniques par jour - HUMAINS UNIQUEMENT pour le graphique
        jours = {}
        if jour_debut is not None:
            for jour, sessions in db.session.query(VisitorDailyStat.day, VisitorDailyStat.sessions).filter(
                VisitorDailyStat.kind == "total_human",
                VisitorDailyStat.day >= jour_debut,
                VisitorDailyStat.day < jour_fin,
            ).all():
                jours[jour.isoformat()] = int(sessions or 0)
        for jour, sessions in db.session.query(
            func.date(VisitorLog.visited_at),
            func.count(func.distinct(VisitorLog.session_id)),
        ).filter(_filtre_brut(), VisitorLog.is_bot == False).group_by(func.date(VisitorLog.visited_at)).all():
            jours[str(jour)] = jours.get(str(jour), 0) + sessions
        if annee is not None:
            # Vue annuelle : un point par mois (le total journalier serait illisible)
            mois = {}
            for jour_iso, visiteurs in jours.items():
                mois[jour_iso[:7]] = mois.get(jour_iso[:7], 0) + visiteurs
            jours = mois
        visits_by_day = [SimpleNamespace(date=k, visits=v) for k, v in sorted(jours.items())]
        
        # Derniers visiteurs uniques (groupés par session) - HUMAINS UNIQUEMENT
        # IMPORTANT: on plafonne la fenêtre à 7 jours même si period=30/90.
        # Le GROUP BY session_id sur toute la table filtrée (potentiellement des
        # centaines de milliers de lignes si clean_visitor_logs.py n'a pas tourné
        # récemment) faisait crasher le worker gunicorn en OOM sur period=90.
        # Les "derniers 100 visiteurs" sont forcément dans les derniers jours de
        # toute façon → la restriction n'a pas d'impact visuel réel.
        recent_window_days = min(days, 7)
        recent_date_limit = datetime.utcnow() - timedelta(days=recent_window_days)

        recent_visitors = []
        try:
            subq = db.session.query(
                VisitorLog.session_id,
                func.min(VisitorLog.id).label('min_id'),
                func.min(VisitorLog.visited_at).label('first_visit'),
                func.max(VisitorLog.visited_at).label('last_visit'),
                func.count(VisitorLog.id).label('page_count')
            ).filter(
                VisitorLog.visited_at >= recent_date_limit,
                VisitorLog.is_bot == False,
                VisitorLog.session_id.isnot(None)
            ).group_by(VisitorLog.session_id).\
                order_by(desc(func.min(VisitorLog.visited_at))).\
                limit(100).subquery()

            # Récupération des détails en joignant sur l'ID minimal de chaque session
            recent_visitors = db.session.query(
                subq.c.session_id,
                subq.c.first_visit,
                subq.c.last_visit,
                subq.c.page_count,
                VisitorLog.city,
                VisitorLog.region,
                VisitorLog.country,
                VisitorLog.isp,
                VisitorLog.ip_anonymized,
                VisitorLog.user_agent,
                VisitorLog.user_id,
                VisitorLog.is_bot
            ).join(VisitorLog, VisitorLog.id == subq.c.min_id).all()
        except SQLAlchemyError as e:
            # Fallback silencieux : la page continue à afficher les stats agrégées
            db.session.rollback()
            current_app.logger.error(
                f"[admin_statistics] recent_visitors query failed (period={period}): {e}"
            )
            recent_visitors = []
            if db.engine.dialect.name == "postgresql":
                db.session.execute(text("SET LOCAL statement_timeout = '20s'"))
        
        # Maximum de visiteurs uniques sur un jour (pour la barre de progression)
        max_visitors_per_day = max([day.visits for day in visits_by_day]) if visits_by_day else 1
        
        # Utilisateurs connectés actifs - HUMAINS UNIQUEMENT
        # Les comptes par utilisateur ne sont gardés que 90 jours : pas de classement annuel
        users_hits = _fusionner(
            _resume("user"),
            db.session.query(VisitorLog.user_id, func.count(VisitorLog.id)).filter(
                _filtre_brut(), VisitorLog.is_bot == False, VisitorLog.user_id.isnot(None)
            ).group_by(VisitorLog.user_id).all(),
        ) if annee is None else {}
        top_users = sorted(users_hits.items(), key=lambda kv: kv[1], reverse=True)[:10]
        noms = dict(db.session.query(User.id, User.username).filter(
            User.id.in_([int(uid) for uid, _ in top_users])
        ).all()) if top_users else {}
        active_users = [
            SimpleNamespace(username=noms.get(int(uid), "?"), visits=v)
            for uid, v in top_users
        ]
        
        return render_template(
            "admin_statistics.html",
            user=current_user(),
            total_visits=total_visits,
            total_bots=total_bots,
            total_humans=total_humans,
            unique_visitors=unique_visitors,
            unique_humans=unique_humans,
            unique_bots=unique_bots,
            top_pages=top_pages,
            top_referrers=top_referrers,
            visits_by_day=visits_by_day,
            max_visitors_per_day=max_visitors_per_day,
            recent_visitors=recent_visitors,
            active_users=active_users,
            days=days,
            period=period,
            period_label=period_label,
            annee=annee,
            annees=(maintenant.year - 1, maintenant.year),
        )
    
    # Route temporaire pour migration is_bot (À SUPPRIMER après exécution)
    @app.route("/admin/migrate-is-bot")
    @login_required
    @admin_required
    def migrate_is_bot():
        """Migration temporaire : Ajoute la colonne is_bot à visitor_log"""
        from sqlalchemy import text
        
        try:
            # Vérifier si la colonne existe déjà
            check_query = text("""
                SELECT column_name 
                FROM information_schema.columns 
                WHERE table_name='visitor_log' 
                AND column_name='is_bot'
            """)
            
            result = db.session.execute(check_query).fetchone()
            
            if result:
                return "<h1>✓ Migration déjà effectuée</h1><p>La colonne 'is_bot' existe déjà dans visitor_log</p><a href='/admin'>Retour admin</a>"
            
            # Ajouter la colonne is_bot
            db.session.execute(text("""
                ALTER TABLE visitor_log 
                ADD COLUMN is_bot BOOLEAN DEFAULT FALSE NOT NULL
            """))
            
            # Créer un index
            db.session.execute(text("""
                CREATE INDEX IF NOT EXISTS idx_visitor_log_is_bot 
                ON visitor_log(is_bot)
            """))
            
            # Marquer les bots existants (User-Agent)
            db.session.execute(text("""
                UPDATE visitor_log 
                SET is_bot = TRUE 
                WHERE LOWER(user_agent) LIKE '%bot%'
                   OR LOWER(user_agent) LIKE '%crawler%'
                   OR LOWER(user_agent) LIKE '%spider%'
                   OR LOWER(user_agent) LIKE '%scraper%'
                   OR LOWER(user_agent) LIKE '%wget%'
                   OR LOWER(user_agent) LIKE '%curl%'
                   OR LOWER(user_agent) LIKE '%python%'
                   OR LOWER(user_agent) LIKE '%go-http%'
            """))
            
            # Marquer les bots existants (ISP datacenter)
            db.session.execute(text("""
                UPDATE visitor_log 
                SET is_bot = TRUE 
                WHERE (
                    LOWER(isp) LIKE '%amazon%'
                    OR LOWER(isp) LIKE '%aws%'
                    OR LOWER(isp) LIKE '%google cloud%'
                    OR LOWER(isp) LIKE '%microsoft corporation%'
                    OR LOWER(isp) LIKE '%tencent%'
                    OR LOWER(isp) LIKE '%alibaba%'
                )
                AND (
                    user_agent NOT LIKE '%Chrome%'
                    AND user_agent NOT LIKE '%Firefox%'
                    AND user_agent NOT LIKE '%Safari%'
                    AND user_agent NOT LIKE '%Edge%'
                )
            """))
            
            db.session.commit()
            
            # Statistiques
            total = db.session.execute(text("SELECT COUNT(*) FROM visitor_log")).scalar()
            bots = db.session.execute(text("SELECT COUNT(*) FROM visitor_log WHERE is_bot = TRUE")).scalar()
            humans = total - bots
            
            return f"""
            <h1>✅ Migration réussie !</h1>
            <h2>📊 Statistiques :</h2>
            <ul>
                <li>Total visiteurs: {total}</li>
                <li>Robots détectés: {bots} ({bots*100//total if total > 0 else 0}%)</li>
                <li>Humains: {humans} ({humans*100//total if total > 0 else 0}%)</li>
            </ul>
            <p><strong>✓ Vous pouvez maintenant accéder aux statistiques avec filtres robots/humains</strong></p>
            <a href="/admin/statistiques">Voir les statistiques</a> | <a href="/admin">Retour admin</a>
            """
            
        except Exception as e:
            db.session.rollback()
            return f"<h1>❌ Erreur lors de la migration</h1><pre>{str(e)}</pre><a href='/admin'>Retour admin</a>"
    
    @app.route("/admin/labels/pro-verifie-tous", methods=["POST"])
    @login_required
    @admin_required
    def labels_pro_verifie_tous():
        """Ajoute le label « pro_verifie » à TOUS les spectacles, en une passe.

        Idempotent : préserve les labels existants, n'ajoute pas de doublon,
        respecte le maximum de 2 labels et ignore les spectacles « édition libre ».
        S'exécute sur la base de l'application en cours (donc la bonne base en prod).
        """
        ajoutes = deja = ignores = 0
        for show in Show.query.all():
            codes = [c.strip() for c in (show.labels or "").split(",") if c.strip()]
            if "edition_libre" in codes:
                ignores += 1
                continue
            if "pro_verifie" in codes:
                deja += 1
                continue
            if len(codes) >= 2:
                ignores += 1
                continue
            codes.append("pro_verifie")
            show.labels = ",".join(codes)
            ajoutes += 1
        db.session.commit()
        flash(f"Cie Pro appliqué : {ajoutes} ajouté(s), {deja} déjà présent(s), {ignores} ignoré(s).", "success")
        return redirect(url_for("admin_dashboard"))
    
    # Route de DEBUG pour voir tous les headers HTTP (TEMPORAIRE)
    @app.route("/admin/debug-headers")
    @admin_required
    def debug_headers():
        """Page de debug pour diagnostiquer la détection d'IP"""
        # Récupérer tous les headers
        all_headers = dict(request.headers)
        
        # Tester la détection d'IP
        forwarded_for = request.headers.get('X-Forwarded-For')
        real_ip = request.headers.get('X-Real-IP')
        cf_ip = request.headers.get('CF-Connecting-IP')
        
        # Déterminer l'IP utilisée par le code
        detected_ip = None
        detection_method = None
        
        if forwarded_for:
            detected_ip = forwarded_for.split(',')[0].strip()
            detection_method = "X-Forwarded-For"
        elif real_ip:
            detected_ip = real_ip.strip()
            detection_method = "X-Real-IP"
        elif cf_ip:
            detected_ip = cf_ip.strip()
            detection_method = "CF-Connecting-IP"
        else:
            detected_ip = request.remote_addr
            detection_method = "request.remote_addr (fallback)"
        
        # Anonymiser comme le code réel
        ip_parts = detected_ip.split('.')
        if len(ip_parts) == 4:
            ip_anonymized = f"{ip_parts[0]}.{ip_parts[1]}.0.0"
        else:
            ip_anonymized = "0.0.0.0"
        
        # Vérifier si IP publique
        is_public = not (detected_ip.startswith('10.') or 
                        detected_ip.startswith('192.168.') or 
                        detected_ip.startswith('172.'))
        
        html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>Debug Headers IP</title>
            <style>
                body {{ font-family: monospace; padding: 20px; background: #1a1a2e; color: #fff; }}
                h1 {{ color: #6d1313; }}
                h2 {{ color: #ffc107; margin-top: 30px; }}
                .box {{ background: #16213e; padding: 15px; border-radius: 8px; margin: 15px 0; border-left: 4px solid #6d1313; }}
                .success {{ color: #00ff00; }}
                .error {{ color: #ff0000; }}
                .warning {{ color: #ffc107; }}
                table {{ width: 100%; border-collapse: collapse; margin: 10px 0; }}
                th, td {{ padding: 8px; text-align: left; border-bottom: 1px solid #333; }}
                th {{ color: #6d1313; }}
                .highlight {{ background: #2d3561; padding: 10px; border-radius: 4px; }}
                a {{ color: #6d1313; text-decoration: none; font-weight: bold; }}
                a:hover {{ text-decoration: underline; }}
            </style>
        </head>
        <body>
            <h1>Diagnostic Détection IP Visiteurs</h1>

            <div class="box">
                <h2>Résultat de la Détection</h2>
                <p class="highlight"><strong>Méthode utilisée :</strong> {detection_method}</p>
                <p class="highlight"><strong>IP détectée (brute) :</strong> {detected_ip}</p>
                <p class="highlight"><strong>IP anonymisée (stockée) :</strong> {ip_anonymized}</p>
                <p class="{'success' if is_public else 'error'}">
                    {'IP PUBLIQUE détectée - CORRECT !' if is_public else 'IP PRIVÉE - PROBLÈME : header X-Forwarded-For manquant ou invalide'}
                </p>
            </div>

            <div class="box">
                <h2>Headers IP Spécifiques</h2>
                <table>
                    <tr>
                        <th>Header</th>
                        <th>Valeur</th>
                        <th>Status</th>
                    </tr>
                    <tr>
                        <td>X-Forwarded-For</td>
                        <td>{forwarded_for or '<span class="error">NON PRÉSENT</span>'}</td>
                        <td>{'Utilisé' if detection_method == 'X-Forwarded-For' else ''}</td>
                    </tr>
                    <tr>
                        <td>X-Real-IP</td>
                        <td>{real_ip or '<span class="error">NON PRÉSENT</span>'}</td>
                        <td>{'Utilisé' if detection_method == 'X-Real-IP' else ''}</td>
                    </tr>
                    <tr>
                        <td>CF-Connecting-IP</td>
                        <td>{cf_ip or '<span class="error">NON PRÉSENT</span>'}</td>
                        <td>{'Utilisé' if detection_method == 'CF-Connecting-IP' else ''}</td>
                    </tr>
                    <tr>
                        <td>request.remote_addr</td>
                        <td>{request.remote_addr}</td>
                        <td>{'Utilisé (fallback)' if detection_method.startswith('request.remote_addr') else ''}</td>
                    </tr>
                </table>
            </div>

            <div class="box">
                <h2>Tous les Headers HTTP Reçus</h2>
                <table>
                    <tr><th>Nom</th><th>Valeur</th></tr>
                    {''.join(f'<tr><td>{k}</td><td>{v}</td></tr>' for k, v in sorted(all_headers.items()))}
                </table>
            </div>

            <div class="box">
                <h2>Analyse et Recommandations</h2>
                {'<p class="success">Le système fonctionne correctement. Les vraies IPs publiques sont détectées.</p>' if is_public else
                 '<p class="error">PROBLÈME : Render ne transmet pas les IPs publiques dans les headers.</p>' +
                 '<p class="warning">Solutions possibles :</p>' +
                 '<ul>' +
                 '<li>1. Vérifier configuration Render (proxy headers)</li>' +
                 '<li>2. Contacter support Render</li>' +
                 '<li>3. Utiliser un CDN (Cloudflare) en amont</li>' +
                 '<li>4. Accepter que seules les IPs de Render soient visibles (limitation plateforme)</li>' +
                 '</ul>'}
            </div>

            <p style="margin-top: 40px;">
                <a href="/admin/statistiques">← Retour aux statistiques</a>
            </p>
        </body>
        </html>
        """
        
        return html
    
    @app.route("/profil", methods=["GET", "POST"], endpoint="profil_compte")
    @login_required
    def profil_compte():
        """Permet a un artiste/cie de consulter et modifier ses donnees de compte
        (nom d'utilisateur, raison sociale, email, telephone, site internet)."""
        user = current_user()
        if not user:
            return redirect(url_for("login"))

        if request.method == "POST":
            new_username = (request.form.get("username") or "").strip()
            raison_sociale = (request.form.get("raison_sociale") or "").strip()
            email = (request.form.get("email") or "").strip()
            telephone = (request.form.get("telephone") or "").strip()
            site_internet = (request.form.get("site_internet") or "").strip()

            if not raison_sociale:
                flash("La raison sociale est obligatoire.", "danger")
                return redirect(url_for("profil_compte"))

            # ── Validation du nouveau nom d'utilisateur ──
            if new_username and new_username != user.username:
                if len(new_username) < 3:
                    flash("Le nom d'utilisateur doit contenir au moins 3 caractères.", "danger")
                    return redirect(url_for("profil_compte"))
                if len(new_username) > 80:
                    flash("Le nom d'utilisateur ne peut pas dépasser 80 caractères.", "danger")
                    return redirect(url_for("profil_compte"))
                # Interdire les caractères vraiment problématiques (URL, HTML)
                if any(c in new_username for c in ('<', '>', '/', '\\', '"', "'", '\x00')):
                    flash("Le nom d'utilisateur contient des caractères non autorisés.", "danger")
                    return redirect(url_for("profil_compte"))
                # Vérifier l'unicité (autre utilisateur)
                existing = User.query.filter(
                    User.username == new_username, User.id != user.id
                ).first()
                if existing:
                    flash("Ce nom d'utilisateur est déjà utilisé par un autre compte.", "danger")
                    return redirect(url_for("profil_compte"))

            # Verifier l'unicite de l'email s'il a change
            if email and email != (user.email or ""):
                existing_email = User.query.filter(
                    User.email == email, User.id != user.id
                ).first()
                if existing_email:
                    flash("Cette adresse email est deja utilisee par un autre compte.", "danger")
                    return redirect(url_for("profil_compte"))

            # ── Application des modifications ──
            _old_username = user.username
            username_changed = bool(new_username) and new_username != user.username
            if username_changed:
                user.username = new_username

            user.raison_sociale = raison_sociale
            user.email = email or None
            user.telephone = telephone or None
            user.site_internet = site_internet or None
            # Infos légales + attribution auto badge Cie Pro
            _try_grant_cie_pro(
                user,
                request.form.get("siret", ""),
                request.form.get("licence_spectacle", ""),
                context_show=None,
                trigger_source="Profil utilisateur (/profil)",
            )
            db.session.commit()

            # Mettre à jour la session pour que la déconnexion ne se déclenche pas
            if username_changed:
                session["username"] = new_username
                current_app.logger.info(
                    f"[PROFIL] Changement de nom d'utilisateur : '{_old_username}' → '{new_username}' (id={user.id})"
                )
                flash(
                    f"Vos informations ont été mises à jour. Votre nouveau nom d'utilisateur est « {new_username} ». Utilisez-le pour vous reconnecter à l'avenir.",
                    "success",
                )
            else:
                flash("Vos informations ont ete mises a jour.", "success")
            return redirect(url_for("company_dashboard"))

        return render_template("profil_compte.html", user=user)

    @app.route("/profil/localisation", methods=["GET", "POST"])
    @login_required
    def profil_localisation():
        """Permet a un artiste/cie de renseigner/modifier son CP, ville, departement, region."""
        user = current_user()
        if request.method == "POST":
            cp = (request.form.get("code_postal") or "").strip()
            ville = (request.form.get("ville") or "").strip()
            region = (request.form.get("region") or "").strip()
            departement = (request.form.get("departement") or "").strip()
            if not cp or len(cp) != 5 or not cp.isdigit():
                flash("Code postal invalide (5 chiffres requis).", "danger")
                return redirect(url_for("profil_localisation"))
            if not ville:
                flash("La ville est obligatoire.", "danger")
                return redirect(url_for("profil_localisation"))
            user.code_postal = cp
            user.ville = ville
            if region:
                user.region = region
            if departement:
                user.departement = departement
            db.session.commit()
            flash("Localisation enregistree.", "success")
            return redirect(url_for("company_dashboard"))
        return render_template("profil_localisation.html", user=user)

    @app.route("/mon-compte/supprimer", methods=["GET", "POST"], endpoint="delete_own_account")
    @login_required
    def delete_own_account():
        """Permet à un utilisateur (compagnie ou organisateur) de supprimer
        définitivement son propre compte après confirmation par mot de passe.

        Sécurité :
          - Vérification du mot de passe (empêche suppression accidentelle / CSRF)
          - Case à cocher explicite « je comprends »
          - Un admin ne peut pas se supprimer via cette route
          - Suppression en cascade (mêmes tables que admin_delete_user)
          - Nettoyage additionnel : anonymisation des DemandeAnimation et VisitorLog
            (FK sans ON DELETE CASCADE ⇒ sinon échec Postgres)
          - Suppression des fichiers photo S3 / locaux des spectacles
          - Email de confirmation à l'utilisateur + alerte à l'admin
        """
        user = current_user()
        if not user:
            return redirect(url_for("login"))

        # Un admin ne peut pas s'auto-supprimer via cette route publique
        if user.is_admin:
            flash("Un compte administrateur ne peut pas être supprimé depuis cette page.", "danger")
            return redirect(url_for("profil_compte"))

        # Statistiques affichées pour informer l'utilisateur
        nb_shows = len(user.shows) if hasattr(user, "shows") else 0
        try:
            nb_messages = Message.query.filter_by(sender_id=user.id).count()
        except Exception:
            nb_messages = 0
        try:
            nb_conversations = Conversation.query.filter(
                (Conversation.user1_id == user.id) | (Conversation.user2_id == user.id)
            ).count()
        except Exception:
            nb_conversations = 0
        try:
            from models.models import DemandeAnimation
            nb_demandes = DemandeAnimation.query.filter_by(user_id=user.id).count()
        except Exception:
            nb_demandes = 0

        if request.method == "GET":
            return render_template(
                "delete_account.html",
                user=user,
                nb_shows=nb_shows,
                nb_messages=nb_messages,
                nb_conversations=nb_conversations,
                nb_demandes=nb_demandes,
            )

        # ─── POST : traitement de la suppression ───
        password = (request.form.get("password") or "").strip()
        confirm_checked = request.form.get("confirm") == "on"
        confirm_text = (request.form.get("confirm_text") or "").strip().upper()

        if not password:
            flash("Merci d'entrer votre mot de passe pour confirmer la suppression.", "danger")
            return redirect(url_for("delete_own_account"))
        if not user.check_password(password):
            flash("Mot de passe incorrect. Suppression annulée.", "danger")
            current_app.logger.warning(
                f"[SELF-DELETE] Tentative de suppression avec mot de passe incorrect: {user.username} (id={user.id})"
            )
            return redirect(url_for("delete_own_account"))
        if not confirm_checked:
            flash("Vous devez cocher la case de confirmation avant de supprimer votre compte.", "danger")
            return redirect(url_for("delete_own_account"))
        if confirm_text != "SUPPRIMER":
            flash("Merci de taper exactement SUPPRIMER (en majuscules) pour confirmer.", "danger")
            return redirect(url_for("delete_own_account"))

        username = user.username
        user_email = user.email
        user_id = user.id

        # Snapshot complet du compte AVANT suppression (pour l'alerte admin)
        try:
            _created_str = user.created_at.strftime("%d/%m/%Y") if user.created_at else "—"
        except Exception:
            _created_str = "—"
        user_snapshot = {
            "username": username,
            "email": user_email,
            "raison_sociale": user.raison_sociale,
            "ville": user.ville,
            "code_postal": user.code_postal,
            "region": user.region,
            "is_organisateur": bool(getattr(user, "is_organisateur", False)),
            "created_at": _created_str,
        }
        stats_snapshot = {
            "nb_shows": nb_shows,
            "nb_messages": nb_messages,
            "nb_conversations": nb_conversations,
            "nb_demandes": nb_demandes,
        }

        # Capture des fiches AVANT suppression pour l'alerte admin
        deleted_shows_info = []
        photo_files_to_delete = []
        if hasattr(user, "shows"):
            for show in user.shows:
                deleted_shows_info.append({
                    "id": show.id,
                    "title": show.title,
                    "raison_sociale": getattr(show, "raison_sociale", None),
                    "category": getattr(show, "category", None),
                    "region": getattr(show, "region", None),
                })
                for fname in [show.file_name, show.file_name2, show.file_name3]:
                    if fname:
                        photo_files_to_delete.append(fname)

        try:
            from models.models import DemandeAnimation as _DemandeAnimation

            # 1) Suppression des spectacles et de leurs dépendances
            if hasattr(user, "shows"):
                for show in list(user.shows):
                    ShowView.query.filter_by(show_id=show.id).delete()
                    Review.query.filter_by(show_id=show.id).delete()
                    for conv in Conversation.query.filter_by(show_id=show.id).all():
                        Message.query.filter_by(conversation_id=conv.id).delete()
                        db.session.delete(conv)
                    db.session.delete(show)

            # 2) Conversations où l'utilisateur est participant
            for conv in Conversation.query.filter(
                (Conversation.user1_id == user.id) | (Conversation.user2_id == user.id)
            ).all():
                Message.query.filter_by(conversation_id=conv.id).delete()
                db.session.delete(conv)

            # 3) Notifications, avis
            Notification.query.filter_by(user_id=user.id).delete()
            Review.query.filter_by(user_id=user.id).delete()

            # 4) Anonymisation des FK optionnelles (pas de CASCADE en base)
            _DemandeAnimation.query.filter_by(user_id=user.id).update({"user_id": None})
            VisitorLog.query.filter_by(user_id=user.id).update({"user_id": None})

            # 5) Suppression finale de l'utilisateur
            db.session.delete(user)
            db.session.commit()

            current_app.logger.info(
                f"[SELF-DELETE] Compte '{username}' (id={user_id}) supprimé à sa demande — {nb_shows} spectacle(s)"
            )
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"[SELF-DELETE] Échec suppression '{username}' (id={user_id}): {e}")
            flash(
                "Une erreur est survenue lors de la suppression de votre compte. "
                "Merci de contacter le support (laureline@spectacleanimation.fr).",
                "danger",
            )
            return redirect(url_for("delete_own_account"))

        # 6) Nettoyage best-effort des fichiers photo (hors transaction)
        for fname in photo_files_to_delete:
            try:
                delete_file_s3(fname)
            except Exception as e:
                current_app.logger.warning(f"[SELF-DELETE] delete_file_s3({fname}): {e}")
            try:
                p = Path(current_app.config["UPLOAD_FOLDER"]) / fname
                if p.exists():
                    p.unlink()
            except Exception as e:
                current_app.logger.warning(f"[SELF-DELETE] unlink local({fname}): {e}")

        # 7) Email de confirmation à l'utilisateur
        if user_email and MailMessage is not None and getattr(current_app, "mail", None) \
                and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
            try:
                body_html = f"""<!DOCTYPE html>
<html><head><meta charset=\"utf-8\"></head>
<body style=\"font-family:Arial,sans-serif;background:#f4f6fa;margin:0;padding:20px;\">
  <div style=\"max-width:600px;margin:0 auto;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,0.08);\">
    <div style=\"background:linear-gradient(135deg,#7c4dff,#536dfe);color:#fff;padding:24px;text-align:center;\">
      <h2 style=\"margin:0;\">Spectacle'ment V&Oslash;tre</h2>
    </div>
    <div style=\"padding:28px;color:#333;line-height:1.6;\">
      <p>Bonjour <strong>{html.escape(username)}</strong>,</p>
      <p>Nous vous confirmons que votre compte sur <strong>Spectacle'ment V&Oslash;tre</strong> vient d'&ecirc;tre <strong>supprim&eacute; d&eacute;finitivement</strong> &agrave; votre demande.</p>
      <p>L'ensemble de vos donn&eacute;es (profil, spectacles, messages, notifications&hellip;) ont &eacute;t&eacute; effac&eacute;es de nos serveurs.</p>
      <div style=\"background:#e8f5e9;border-left:4px solid #2e7d32;padding:16px 18px;border-radius:6px;margin:20px 0;\">
        <p style=\"margin:0;\"><strong>Vous changez d'avis&nbsp;?</strong></p>
        <p style=\"margin:8px 0 0 0;\">L'inscription est toujours <strong>100&nbsp;% gratuite</strong>. Vous pouvez recr&eacute;er un compte quand vous le souhaitez&nbsp;:</p>
        <p style=\"text-align:center;margin:16px 0 0 0;\">
          <a href=\"https://www.spectacleanimation.fr/register\" style=\"display:inline-block;padding:12px 26px;background:#1b5e20;color:#fff;text-decoration:none;border-radius:6px;font-weight:700;\">Cr&eacute;er un nouveau compte</a>
        </p>
      </div>
      <p>Merci pour votre passage sur notre plateforme, et bonne continuation dans vos projets&nbsp;!</p>
      <p style=\"margin-top:24px;\">L'&eacute;quipe Spectacle'ment V&Oslash;tre<br>laureline@spectacleanimation.fr</p>
    </div>
  </div>
</body></html>"""
                msg = MailMessage(  # type: ignore[misc]
                    subject="Confirmation de suppression de votre compte Spectacle'ment VØtre",
                    recipients=[user_email],
                )
                msg.html = body_html  # type: ignore[assignment]
                current_app.mail.send(msg)  # type: ignore[attr-defined]
                current_app.logger.info(f"[SELF-DELETE][MAIL] ✓ Confirmation envoyée à {user_email}")
            except Exception as e:
                current_app.logger.error(f"[SELF-DELETE][MAIL] ✗ Envoi confirmation impossible: {e}")

        # 8) Notification admin (email dédié auto-suppression)
        try:
            notify_admin_self_deletion(
                user_snapshot,
                deleted_shows_info,
                stats_snapshot,
            )
        except Exception as e:
            current_app.logger.warning(f"[SELF-DELETE] notify_admin_self_deletion: {e}")

        # 9) Déconnexion et redirection
        session.pop("username", None)
        flash(
            "Votre compte a été supprimé définitivement. Merci d'avoir utilisé Spectacle'ment VØtre.",
            "success",
        )
        return redirect(url_for("home"))

    @app.route("/change-password", methods=["GET", "POST"])
    @login_required
    def change_password():
        """Permet à tout utilisateur connecté de changer son mot de passe"""
        user = current_user()
        
        if request.method == "POST":
            old_password = request.form.get("old_password", "").strip()
            new_password = request.form.get("new_password", "").strip()
            confirm_password = request.form.get("confirm_password", "").strip()
            
            # Vérifications
            if not old_password or not new_password or not confirm_password:
                flash("Tous les champs sont obligatoires.", "danger")
                return render_template("change_password.html", user=user)
            
            # Vérifier l'ancien mot de passe
            if not user.check_password(old_password):
                flash("L'ancien mot de passe est incorrect.", "danger")
                return render_template("change_password.html", user=user)
            
            # Vérifier que les nouveaux mots de passe correspondent
            if new_password != confirm_password:
                flash("Les nouveaux mots de passe ne correspondent pas.", "danger")
                return render_template("change_password.html", user=user)
            
            # Vérifier la longueur minimale
            if len(new_password) < 6:
                flash("Le nouveau mot de passe doit contenir au moins 6 caractères.", "danger")
                return render_template("change_password.html", user=user)
            
            # Changer le mot de passe
            user.set_password(new_password)
            _revoquer_appareils_confiance(user)
            db.session.commit()
            
            flash("Mot de passe modifié avec succès !", "success")
            # Rediriger selon le type d'utilisateur
            if user.is_admin:
                return redirect(url_for("admin_dashboard"))
            else:
                return redirect(url_for("company_dashboard"))
        
        return render_template("change_password.html", user=user)

    @app.route("/admin/shows/new", methods=["GET"])
    @login_required
    @admin_required
    def show_new():
        u = current_user()
        show = Show(
            raison_sociale=u.raison_sociale if u and u.raison_sociale else (u.username if u else None),
            title="",
            description="",
            category="",
            approved=False,
        )
        db.session.add(show)
        db.session.commit()
        flash("Nouvelle fiche créée — complétez les informations ci-dessous.", "info")
        return redirect(url_for("show_edit", show_id=show.id))

    @app.route("/admin/shows/<int:show_id>/edit", methods=["GET", "POST"])
    @login_required
    @admin_required
    def show_edit(show_id: int):
        show = Show.query.get_or_404(show_id)
        if request.method == "POST":
            show.raison_sociale = request.form.get("raison_sociale", "").strip() or None
            show.title = request.form.get("title", "").strip()
            from utils.sanitize import sanitize_html, enforce_word_limit
            _desc = sanitize_html(request.form.get("description", ""))
            _desc, _orig_wc, _final_wc = enforce_word_limit(_desc, MAX_DESCRIPTION_WORDS)
            if _orig_wc > MAX_DESCRIPTION_WORDS:
                flash(f"Description raccourcie automatiquement à {MAX_DESCRIPTION_WORDS} mots (elle en contenait {_orig_wc}).", "warning")
            show.description = _desc
            show.region = fix_mojibake(request.form.get("region", "").strip()) or None
            show.location = request.form.get("location", "").strip()
            if "category" in request.form:
                show.category = request.form.get("category", "").strip()  # admin peut forcer la catégorie
            show.age_range = request.form.get("age_range", "").strip() or None
            show.contact_email = request.form.get("contact_email", "").strip() or None
            show.contact_phone = request.form.get("contact_phone", "").strip() or None
            date_str = request.form.get("date", "").strip()
            show.site_internet = request.form.get("site_internet", "").strip() or None
            show.lien_youtube = request.form.get("lien_youtube", "").strip() or None
            # Gérer le champ is_event (admin seulement)
            show.is_event = request.form.get("is_event", "0") == "1"
            # Gérer le champ is_featured (admin seulement) - Affichage "à la une"
            show.is_featured = request.form.get("is_featured", "0") == "1"
            if date_str:
                try:
                    show.date = datetime.strptime(date_str, "%Y-%m-%d").date()
                except Exception:
                    flash("Format de date invalide (AAAA-MM-JJ).", "warning")
            else:
                show.date = None

            file = request.files.get("file")
            if file and file.filename:
                if not allowed_file(file.filename):
                    flash("Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)

                # Vérifier la taille du fichier
                is_valid, error_msg = validate_file_size(file)
                if not is_valid:
                    flash(error_msg, "danger")
                    return redirect(request.url)

                # Supprimer l'ancien fichier (best-effort)
                if show.file_name:
                    delete_file_s3(show.file_name)
                    try:
                        old_local = Path(current_app.config["UPLOAD_FOLDER"]) / show.file_name
                        if old_local.exists():
                            old_local.unlink()
                    except Exception:
                        pass

                # Upload S3 (fallback local si S3 non configuré)
                try:
                    new_name = upload_file_local(file)
                    show.file_name = new_name
                    show.file_mimetype = file.mimetype
                except Exception as e:
                    current_app.logger.error(f"Erreur upload fichier principal: {e}")
                    flash("Erreur lors de l'enregistrement du fichier. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            # Gestion de la photo 2 pour le diaporama
            file2 = request.files.get("file2")
            if file2 and file2.filename:
                if not allowed_file(file2.filename):
                    flash("Photo 2 : Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)
                is_valid, error_msg = validate_file_size(file2)
                if not is_valid:
                    flash(f"Photo 2 : {error_msg}", "danger")
                    return redirect(request.url)
                # Supprimer l'ancienne photo 2
                if show.file_name2:
                    delete_file_s3(show.file_name2)
                    try:
                        old_local = Path(current_app.config["UPLOAD_FOLDER"]) / show.file_name2
                        if old_local.exists():
                            old_local.unlink()
                    except Exception:
                        pass
                try:
                    show.file_name2 = upload_file_local(file2)
                    show.file_mimetype2 = file2.mimetype
                except Exception as e:
                    current_app.logger.error(f"Erreur upload photo 2: {e}")
                    flash("Erreur lors de l'enregistrement de la photo 2. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            # Gestion de la photo 3 pour le diaporama
            file3 = request.files.get("file3")
            if file3 and file3.filename:
                if not allowed_file(file3.filename):
                    flash("Photo 3 : Type de fichier non autorisé (png/jpg/jpeg/gif/webp). Les PDF ne sont pas acceptés : merci d'envoyer une image.", "danger")
                    return redirect(request.url)
                is_valid, error_msg = validate_file_size(file3)
                if not is_valid:
                    flash(f"Photo 3 : {error_msg}", "danger")
                    return redirect(request.url)
                # Supprimer l'ancienne photo 3
                if show.file_name3:
                    delete_file_s3(show.file_name3)
                    try:
                        old_local = Path(current_app.config["UPLOAD_FOLDER"]) / show.file_name3
                        if old_local.exists():
                            old_local.unlink()
                    except Exception:
                        pass
                try:
                    show.file_name3 = upload_file_local(file3)
                    show.file_mimetype3 = file3.mimetype
                except Exception as e:
                    current_app.logger.error(f"Erreur upload photo 3: {e}")
                    flash("Erreur lors de l'enregistrement de la photo 3. Veuillez réessayer.", "danger")
                    return redirect(request.url)

            # Matching fields
            show.specialites = ",".join(request.form.getlist("specialites"))
            # NB : on ne réécrit plus show.evenements (axe retiré des formulaires) ;
            # la valeur existante est préservée (encore utilisée par le SEO/catalogue).
            show.lieux_intervention = ",".join(request.form.getlist("lieux_intervention"))
            show.regions_intervention = ",".join(request.form.getlist("regions_intervention"))
            # Fourchette prix privée (matching uniquement)
            show.prix_min = _parse_prix(request.form.get("prix_min"))
            show.prix_max = _parse_prix(request.form.get("prix_max"))
            # Intervenants / régie technique
            _nbc_raw = (request.form.get("nb_comediens") or "").strip()
            try:
                _nbc = int(_nbc_raw) if _nbc_raw else None
                show.nb_comediens = _nbc if _nbc and 1 <= _nbc <= 15 else None
            except (ValueError, TypeError):
                show.nb_comediens = None
            if show.nb_comediens is None:
                flash("Veuillez indiquer le nombre d'intervenants pour votre spectacle.", "danger")
                return redirect(request.url)
            show.regisseur_son = request.form.get("regisseur_son") == "1"
            show.regisseur_lumiere = request.form.get("regisseur_lumiere") == "1"
            # Infos légales + attribution auto badge Cie Pro (sauvegarde sur le user)
            if show.user:
                _try_grant_cie_pro(
                    show.user,
                    request.form.get("siret", ""),
                    request.form.get("licence_spectacle", ""),
                    context_show=show,
                    trigger_source=f"Édition spectacle (/admin/shows/{show.id}/edit)",
                )
            _pc_cats = request.form.getlist("public_categories")
            _pc_subs = request.form.getlist("public_sous_options")
            # Vérifier les dépendances 'requires' (ex: enfants impose famille)
            # Sauf si une sous-option exclusive (ex: creche) est cochée → dispense
            _exclusive_checked = False
            for _cat_def in PUBLIC_CIBLE_CATEGORIES:
                for _ex in _cat_def.get("exclusive_subs", []) or []:
                    if _ex in _pc_subs:
                        _exclusive_checked = True
                        break
                if _exclusive_checked:
                    break
            _missing_req = []
            if not _exclusive_checked:
                for _cat_def in PUBLIC_CIBLE_CATEGORIES:
                    if _cat_def["code"] in _pc_cats:
                        for _req in _cat_def.get("requires", []) or []:
                            if _req not in _pc_cats:
                                _missing_req.append((_cat_def["code"], _req))
                                continue
                            _req_subs = [c[0] for c in next((c["sous_options"] for c in PUBLIC_CIBLE_CATEGORIES if c["code"] == _req), [])]
                            if not any(s in _req_subs for s in _pc_subs):
                                _missing_req.append((_cat_def["code"], _req))
            if _missing_req:
                msg = " ; ".join(f"« {a} » requiert une option dans « {b} »" for a, b in _missing_req)
                flash(f"Public ciblé incomplet : {msg}", "danger")
                return redirect(request.url)
            show.public_categories = ",".join(_pc_cats) or None
            show.public_sous_options = ",".join(_pc_subs) or None

            # Labels qualité (réservés à l'admin, max 2)
            if current_user() and current_user().is_admin:
                _labels = [l for l in request.form.getlist("labels") if l in LABELS_QUALITE_CODES][:2]
                show.labels = ",".join(_labels) or None
                # Niveau d'étoiles « Cie Pro » (0–3), visuel uniquement : conservé
                # seulement si le label « pro_verifie » est bien présent.
                try:
                    _niv = int(request.form.get("pro_verifie_niveau", 0) or 0)
                except (TypeError, ValueError):
                    _niv = 0
                show.pro_verifie_niveau = _niv if ("pro_verifie" in _labels and 0 <= _niv <= 3) else 0

            db.session.commit()
            flash("Annonce mise à jour.", "success")
            # Rester sur la page d'édition ; le bouton « Mettre à jour » laisse place
            # au bouton « Valider le spectacle » (indicateur updated=1).
            return redirect(url_for("show_edit", show_id=show.id, updated=1))

        return render_template("show_form_edit.html", show=show, user=current_user(),
                               specialites_data=SPECIALITES, evenements_data=EVENEMENTS,
                               lieux_data=LIEUX, regions_data=REGIONS_FRANCE,
                               labels_data=LABELS_QUALITE,
                               all_users=User.query.filter_by(is_admin=False).order_by(User.username).all())

    @app.route("/admin/shows/<int:show_id>/delete", methods=["POST"])
    @login_required
    @admin_required
    def show_delete(show_id: int):
        show = Show.query.get_or_404(show_id)

        # Capture des infos AVANT suppression (pour l'alerte e-mail admin)
        _deleted_info = [{
            "id": show.id,
            "title": show.title,
            "raison_sociale": getattr(show, "raison_sociale", None),
            "category": getattr(show, "category", None),
            "region": getattr(show, "region", None),
        }]
        _owner_info = None
        if getattr(show, "user_id", None):
            _owner = User.query.get(show.user_id)
            if _owner:
                _owner_info = {"username": _owner.username, "email": _owner.email}

        # Supprimer tous les fichiers (photo 1, 2 et 3)
        for fname in [show.file_name, show.file_name2, show.file_name3]:
            if fname:
                delete_file_s3(fname)
                p = Path(current_app.config["UPLOAD_FOLDER"]) / fname
                if p.exists():
                    try:
                        p.unlink()
                    except Exception:
                        pass

        # Supprimer les enregistrements liés (FK sans CASCADE)
        from models.models import ShowView, Review, Conversation, Message
        ShowView.query.filter_by(show_id=show.id).delete()
        Review.query.filter_by(show_id=show.id).delete()
        for conv in Conversation.query.filter_by(show_id=show.id).all():
            Message.query.filter_by(conversation_id=conv.id).delete()
            db.session.delete(conv)

        db.session.delete(show)
        db.session.commit()
        notify_admin_show_deletion("Fiche supprimée (admin)", _deleted_info, _owner_info)
        flash("Annonce supprimée.", "success")
        return redirect(request.referrer or url_for("admin_dashboard"))

    @app.route("/admin/shows/<int:show_id>/approve", methods=["POST"])
    @login_required
    @admin_required
    def show_approve(show_id: int):
        show = Show.query.get_or_404(show_id)
        
        # Vérifier qu'il y a au moins 2 photos avant d'approuver
        photos_count = sum([
            1 if show.file_name else 0,
            1 if show.file_name2 else 0,
            1 if show.file_name3 else 0
        ])
        
        if photos_count < 2:
            flash(f"⚠️ Ce spectacle ne peut pas être approuvé : il doit avoir au moins 2 photos (actuellement : {photos_count} photo{'s' if photos_count > 1 else ''}).", "warning")
            return redirect(url_for("admin_dashboard"))
        
        show.approved = True
        # Annule automatiquement un éventuel préavis de suppression sur le compte propriétaire
        try:
            if show.user_id:
                owner = User.query.get(show.user_id)
                if owner and getattr(owner, 'pending_deletion_at', None):
                    owner.pending_deletion_at = None
                    current_app.logger.info(f"[ADMIN] Préavis suppression annulé auto pour {owner.username} (spectacle approuvé)")
        except Exception as e:
            current_app.logger.warning(f"[ADMIN] Annulation préavis impossible: {e}")
        db.session.commit()
        
        # Envoi automatique d'un email avec le lien du spectacle à la compagnie après validation
        if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
            try:
                # On privilégie l'email de la compagnie si présent, sinon fallback admin
                to_addr = show.contact_email if show.contact_email else (current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME"))
                show_url = url_for("show_detail_seo", slug=show_slug(show), _external=True)

                # Détection du label « édition libre » : mail court et discret
                _show_labels = {c.strip().lower() for c in (show.labels or "").split(",") if c.strip()}
                _edition_libre = "edition_libre" in _show_labels

                # === Résolution du type de mail à envoyer ===
                # L'admin peut forcer via <select name="mail_type"> dans le form :
                #   "decouverte" → mail "on a repéré votre talent" (par défaut pour fiches sans compte)
                #   "prestige"   → mail sobre et respectueux (artistes reconnus / Maestros)
                #   "neutre"     → mail court factuel (comme "édition libre")
                #   "evenement"  → mail spécifique événement annoncé (date en avant, pas de bloc premium)
                #   "" (vide)    → auto : edition_libre → neutre ; is_event+user_id → evenement ;
                #                        user_id → user_valide ; sinon → decouverte
                _mail_type_raw = (request.form.get('mail_type') or '').strip().lower()
                if _mail_type_raw not in ('decouverte', 'prestige', 'neutre', 'evenement'):
                    _mail_type_raw = ''
                if _edition_libre or _mail_type_raw == 'neutre':
                    _tpl = 'neutre'
                elif _mail_type_raw == 'prestige':
                    _tpl = 'prestige'
                elif _mail_type_raw == 'decouverte':
                    _tpl = 'decouverte'
                elif _mail_type_raw == 'evenement':
                    _tpl = 'evenement'
                elif show.is_event and show.user_id:
                    _tpl = 'evenement'
                elif show.user_id:
                    _tpl = 'user_valide'
                else:
                    _tpl = 'decouverte'
                current_app.logger.info(f"[MAIL] Validation show #{show.id} → template='{_tpl}' (choix admin='{_mail_type_raw or 'auto'}')")

                if _tpl == 'neutre':
                    # Fiche en édition libre / choix "neutre" : email volontairement minimaliste,
                    # sans mention du statut, sans pub premium. Copie cachée à l'admin pour traçabilité.
                    _username = (show.user.username if show.user else None) or show.raison_sociale or "Bonjour"
                    subject = "Votre fiche est en ligne sur Spectacle'ment VØtre"
                    body_html = f"""<!DOCTYPE html>
<html lang=\"fr\">
<head><meta charset=\"UTF-8\"><title>Votre fiche est en ligne</title></head>
<body style=\"margin:0; padding:24px; font-family: Arial, Helvetica, sans-serif; background:#f4f4f6; color:#222;\">
    <table width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" style=\"max-width:560px; margin:0 auto; background:#fff; border-radius:8px; padding:28px 32px; box-shadow:0 2px 6px rgba(0,0,0,0.05);\">
        <tr><td>
            <p style=\"margin:0 0 14px 0; font-size:15px; line-height:1.6;\">Bonjour <strong>{_username}</strong>,</p>
            <p style=\"margin:0 0 14px 0; font-size:15px; line-height:1.6;\">Votre fiche <strong>&laquo;&nbsp;{show.title}&nbsp;&raquo;</strong> est en ligne sur Spectacle'ment V&Oslash;tre.</p>
            <p style=\"margin:22px 0; text-align:center;\">
                <a href=\"{show_url}\" style=\"display:inline-block; padding:10px 22px; background:#6a1b9a; color:#fff; text-decoration:none; border-radius:5px; font-weight:600; font-size:14px;\">Voir ma fiche</a>
            </p>
            <p style=\"margin:0; font-size:13px; color:#666; line-height:1.5;\">L'&eacute;quipe Spectacle'ment V&Oslash;tre</p>
        </td></tr>
    </table>
</body>
</html>"""
                    body_text = (
                        f"Bonjour {_username},\n\n"
                        f"Votre fiche « {show.title} » est en ligne sur Spectacle'ment VØtre.\n\n"
                        f"Voir ma fiche : {show_url}\n\n"
                        f"L'équipe Spectacle'ment VØtre"
                    )
                    msg = MailMessage(subject=subject, recipients=[to_addr])  # type: ignore[arg-type]
                    admin_email = "laureline@spectacleanimation.fr"
                    if to_addr != admin_email:
                        msg.bcc = [admin_email]  # type: ignore[assignment]
                    msg.html = body_html  # type: ignore[assignment]
                    msg.body = body_text  # type: ignore[assignment]
                    current_app.mail.send(msg)  # type: ignore[attr-defined]
                    current_app.logger.info(f"[MAIL] ✓ Email 'édition libre' envoyé à {to_addr} (copie admin: {admin_email}) pour: {show.title}")
                    flash("Annonce validée ✅", "success")
                    return redirect(url_for("admin_dashboard"))

                if _tpl == 'prestige':
                    # Mail Prestige : ton chaleureux et respectueux, sans bloc administratif ni CTA Premium.
                    # Utilisé pour les artistes/compagnies déjà reconnus (tribute, artistes de notoriété…).
                    subject = "Votre fiche est en ligne sur Spectacle'ment VØtre"
                    body_html_prestige = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0; padding:0; background:#fdf7ee; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fdf7ee; padding:30px 0;">
    <tr>
        <td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="background:#ffffff; border-radius:12px; box-shadow:0 4px 24px rgba(109,19,19,0.15); overflow:hidden; max-width:620px;">
                <tr>
                    <td style="background:linear-gradient(135deg,#6d1313 0%,#b8871c 100%); padding:36px 40px 26px; text-align:center;">
                        <img src="https://spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment VØtre" width="110" style="display:block; margin:0 auto 14px; max-width:110px; height:auto;">
                        <h1 style="margin:0 0 6px 0; font-size:22px; color:#fff; font-weight:700; letter-spacing:0.5px;">Spectacle'ment V&Oslash;tre</h1>
                        <p style="margin:0; font-size:12px; color:rgba(255,255,255,0.9); letter-spacing:2px; text-transform:uppercase;">Annuaire du spectacle vivant</p>
                    </td>
                </tr>
                <tr>
                    <td style="padding:32px 40px 8px;">
                        <p style="margin:0 0 18px 0; font-size:16px; color:#333; line-height:1.7;">Bonjour,</p>
                        <p style="margin:0 0 18px 0; font-size:16px; color:#333; line-height:1.7;"><strong>Votre spectacle a été repéré</strong>, et c'est avec grand plaisir que nous vous accueillons sur notre annuaire&nbsp;!</p>
                        <p style="margin:0 0 18px 0; font-size:15px; color:#444; line-height:1.7;">Séduits par votre univers, nous avons souhaité vous consacrer une fiche sur Spectacle'ment V&Oslash;tre pour que les programmateurs &mdash; mairies, salles de spectacle, comités des fêtes… &mdash; puissent vous découvrir et vous solliciter <strong>directement</strong>.</p>
                        <p style="margin:0 0 18px 0; font-size:15px; color:#444; line-height:1.7;">Cette invitation est <strong>sans engagement</strong>. Vous restez naturellement maître de votre présence&nbsp;: un simple mot <strong>par retour de ce mail</strong> suffit pour ajuster, compléter ou retirer votre fiche à tout moment.</p>
                        <p style="margin:0 0 18px 0; font-size:15px; color:#444; line-height:1.7;">Nous vous souhaitons de <strong>belles rencontres et de beaux projets</strong> à travers cette vitrine, et serions <strong>heureux d'y contribuer</strong> en portant votre spectacle vers de <strong>nouvelles dates et de nouveaux programmateurs</strong>.</p>
                    </td>
                </tr>
                <tr>
                    <td style="padding:0 40px;">
                        <div style="background:linear-gradient(135deg,#fdf7ee 0%,#faeed3 100%); border-radius:10px; padding:24px; border-left:5px solid #b8871c;">
                            <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#8a6d1a; text-transform:uppercase; letter-spacing:1px;">Compagnie / Artiste</span><br><span style="font-size:16px; color:#6d1313; font-weight:600;">{show.raison_sociale or 'Non renseign&eacute;e'}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#8a6d1a; text-transform:uppercase; letter-spacing:1px;">Spectacle</span><br><span style="font-size:16px; color:#6d1313; font-weight:600;">{show.title}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#8a6d1a; text-transform:uppercase; letter-spacing:1px;">Lieu</span><br><span style="font-size:15px; color:#333;">{show.location}</span></td></tr>
                            </table>
                        </div>
                    </td>
                </tr>
                <tr>
                    <td style="padding:30px 40px; text-align:center;">
                        <a href="{show_url}" style="display:inline-block; background:#6d1313; color:#ffffff !important; text-decoration:none; padding:14px 40px; border-radius:8px; font-weight:700; font-size:15px; letter-spacing:0.3px; box-shadow:0 3px 10px rgba(109,19,19,0.3);">Voir votre fiche</a>
                    </td>
                </tr>
                <tr>
                    <td style="background:#fdf7ee; padding:26px 40px; text-align:center; border-top:1px solid #f0e0c8;">
                        <p style="margin:0 0 8px 0; font-size:14px; color:#555; line-height:1.6;">Pour toute modification, retrait ou question, il vous suffit de répondre à ce message.</p>
                        <p style="margin:0; font-size:13px; color:#6d1313;">Chaleureusement,<br><strong>L'équipe Spectacle'ment V&Oslash;tre</strong></p>
                    </td>
                </tr>
            </table>
        </td>
    </tr>
</table>
</body>
</html>"""
                    body_text_prestige = (
                        "Bonjour,\n\n"
                        "Votre spectacle a été repéré, et c'est avec grand plaisir que nous vous accueillons sur notre annuaire !\n\n"
                        "Séduits par votre univers, nous avons souhaité vous consacrer une fiche sur Spectacle'ment VØtre "
                        "pour que les programmateurs — mairies, salles de spectacle, comités des fêtes… — puissent vous "
                        "découvrir et vous solliciter directement.\n\n"
                        "Cette invitation est sans engagement. Vous restez naturellement "
                        "maître de votre présence : un simple mot par retour de ce mail suffit pour ajuster, "
                        "compléter ou retirer votre fiche à tout moment.\n\n"
                        "Nous vous souhaitons de belles rencontres et de beaux projets à travers cette vitrine, "
                        "et serions heureux d'y contribuer en portant votre spectacle vers de nouvelles dates "
                        "et de nouveaux programmateurs.\n\n"
                        f"Compagnie / Artiste : {show.raison_sociale or 'Non renseignée'}\n"
                        f"Spectacle : {show.title}\n"
                        f"Lieu : {show.location}\n\n"
                        f"Voir votre fiche : {show_url}\n\n"
                        "Pour toute modification, retrait ou question, il vous suffit de répondre à ce message.\n\n"
                        "Chaleureusement,\n"
                        "L'équipe Spectacle'ment VØtre"
                    )
                    msg = MailMessage(subject=subject, recipients=[to_addr])  # type: ignore[arg-type]
                    admin_email = "laureline@spectacleanimation.fr"
                    if to_addr != admin_email:
                        msg.bcc = [admin_email]  # type: ignore[assignment]
                    msg.html = body_html_prestige  # type: ignore[assignment]
                    msg.body = body_text_prestige  # type: ignore[assignment]
                    current_app.mail.send(msg)  # type: ignore[attr-defined]
                    current_app.logger.info(f"[MAIL] ✓ Email 'prestige' envoyé à {to_addr} (copie admin: {admin_email}) pour: {show.title}")
                    flash("Annonce validée ✅", "success")
                    return redirect(url_for("admin_dashboard"))

                # Déterminer si c'est une carte créée par l'admin (pas de user_id) ou par l'utilisateur
                if _tpl == 'evenement':
                    # Événement annoncé (is_event=True) créé par un utilisateur inscrit.
                    # Email centré sur la date de l'événement, sans bloc premium URSSAF.
                    _mois_fr = ['', 'janvier', 'février', 'mars', 'avril', 'mai', 'juin',
                                'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre']
                    if show.date:
                        _date_evt_fr = f"{show.date.day} {_mois_fr[show.date.month]} {show.date.year}"
                    else:
                        _date_evt_fr = "Date à confirmer"
                    _username_evt = (show.user.username if show.user else None) or show.raison_sociale or "Bonjour"

                    subject = "Votre événement est en ligne sur Spectacle'ment VØtre"
                    body_html_evenement = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"><title>Événement publié</title></head>
<body style="margin:0; padding:0; background:#f4f4f7; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f7; padding:30px 0;">
    <tr>
        <td align="center">
            <table role="presentation" width="600" cellpadding="0" cellspacing="0" style="background:#ffffff; border-radius:14px; box-shadow:0 4px 20px rgba(0,0,0,0.08); overflow:hidden; max-width:600px;">
                <tr>
                    <td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%); padding:32px 40px 24px; text-align:center;">
                        <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment VØtre" width="130" style="display:block; margin:0 auto 10px; max-width:130px; height:auto;">
                        <h1 style="margin:0; font-size:22px; color:#fff; font-weight:700; letter-spacing:0.3px;">Événement publié</h1>
                    </td>
                </tr>
                <tr>
                    <td style="padding:30px 40px 10px;">
                        <p style="margin:0 0 14px 0; font-size:16px; color:#333; line-height:1.6;">Bonjour <strong>{_username_evt}</strong>,</p>
                        <p style="margin:0 0 20px 0; font-size:16px; color:#333; line-height:1.6;">Votre événement <strong>« {show.title} »</strong> est maintenant en ligne sur Spectacle'ment V&Oslash;tre !</p>
                    </td>
                </tr>
                <tr>
                    <td style="padding:0 40px 10px;">
                        <div style="background:linear-gradient(135deg,#fff3e0 0%,#ffe0b2 100%); border-radius:12px; padding:24px; text-align:center; border:2px solid #ff9800;">
                            <p style="margin:0 0 8px 0; font-size:12px; color:#e65100; text-transform:uppercase; letter-spacing:2px; font-weight:700;">Date de votre événement</p>
                            <p style="margin:0; font-size:26px; color:#bf360c; font-weight:800; letter-spacing:0.5px;">{_date_evt_fr}</p>
                            <p style="margin:12px 0 0 0; font-size:14px; color:#5d4037;">{show.location or 'Lieu à préciser'}</p>
                        </div>
                    </td>
                </tr>
                <tr>
                    <td style="padding:24px 40px 8px; text-align:center;">
                        <a href="{show_url}" style="display:inline-block; background:linear-gradient(135deg,#667eea 0%,#764ba2 100%); color:#ffffff !important; text-decoration:none; padding:14px 40px; border-radius:8px; font-weight:700; font-size:16px; letter-spacing:0.3px; box-shadow:0 4px 12px rgba(118,75,162,0.35);">Voir mon événement</a>
                    </td>
                </tr>
                <tr>
                    <td style="padding:20px 40px 10px;">
                        <div style="background:#e3f2fd; border-left:4px solid #2196f3; border-radius:8px; padding:18px 20px;">
                            <p style="margin:0 0 8px 0; font-size:14px; color:#1565c0; font-weight:700;">Astuce visibilité</p>
                            <p style="margin:0; font-size:14px; color:#0d47a1; line-height:1.6;">Pensez à <strong>partager le lien de votre événement</strong> à vos contacts et sur vos réseaux sociaux 3 à 4 semaines avant la date. C'est le meilleur moyen d'attirer du public !</p>
                        </div>
                    </td>
                </tr>
                <tr>
                    <td style="padding:20px 40px 30px; text-align:center;">
                        <p style="margin:0 0 6px 0; font-size:13px; color:#666;">Pour modifier ou retirer votre événement, répondez simplement à ce mail.</p>
                        <p style="margin:0; font-size:14px; color:#764ba2; font-weight:600;">L'équipe Spectacle'ment V&Oslash;tre</p>
                    </td>
                </tr>
            </table>
        </td>
    </tr>
</table>
</body>
</html>"""
                    body_text_evenement = (
                        f"Bonjour {_username_evt},\n\n"
                        f"Votre événement « {show.title} » est maintenant en ligne sur Spectacle'ment VØtre !\n\n"
                        f"Date de votre événement : {_date_evt_fr}\n"
                        f"Lieu : {show.location or 'Lieu à préciser'}\n\n"
                        f"Voir mon événement : {show_url}\n\n"
                        "Astuce : partagez le lien de votre événement à vos contacts et sur vos réseaux "
                        "sociaux 3 à 4 semaines avant la date pour attirer du public.\n\n"
                        "Pour modifier ou retirer votre événement, répondez simplement à ce mail.\n\n"
                        "L'équipe Spectacle'ment VØtre"
                    )
                    msg = MailMessage(subject=subject, recipients=[to_addr])  # type: ignore[arg-type]
                    admin_email = "laureline@spectacleanimation.fr"
                    if to_addr != admin_email:
                        msg.bcc = [admin_email]  # type: ignore[assignment]
                    msg.html = body_html_evenement  # type: ignore[assignment]
                    msg.body = body_text_evenement  # type: ignore[assignment]
                    current_app.mail.send(msg)  # type: ignore[attr-defined]
                    current_app.logger.info(f"[MAIL] ✓ Email 'evenement' envoyé à {to_addr} (copie admin: {admin_email}) pour: {show.title}")
                    flash("Événement validé ✅", "success")
                    return redirect(url_for("admin_dashboard"))

                if _tpl == 'user_valide':
                    # Carte créée par l'utilisateur lui-même → Email de validation classique
                    subject = "Votre spectacle est validé sur Spectacle'ment VØtre !"
                    abonnement_url = url_for('abonnement_compagnie', _external=True)
                    submit_url = url_for('submit_show', _external=True)
                    bloc_ao_offert = ""
                    body_html = f"""<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Spectacle validé</title>
</head>
<body style="margin:0; padding:0; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); min-height: 100vh;">
    <table width="100%" cellpadding="0" cellspacing="0" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); padding: 40px 20px;">
        <tr>
            <td align="center">
                <table width="600" cellpadding="0" cellspacing="0" style="background: white; border-radius: 16px; box-shadow: 0 8px 32px rgba(0,0,0,0.1); overflow: hidden;">
                    <!-- Logo Header -->
                    <tr>
                        <td align="center" style="padding: 40px 40px 20px 40px;">
                            <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment VØtre" style="max-width: 280px; height: auto;">
                        </td>
                    </tr>

                    <!-- Main Content -->
                    <tr>
                        <td style="padding: 20px 40px;">
                            <h1 style="color: #667eea; font-size: 28px; margin: 0 0 20px 0; text-align: center;">
                                Félicitations !
                            </h1>
                            <p style="font-size: 16px; color: #333; line-height: 1.6; margin: 0 0 20px 0;">
                                Votre spectacle vient d'être <strong>validé et publié</strong> sur Spectacle'ment VØtre.
                            </p>

                            <!-- Spectacle Info Card -->
                            <div style="background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%); border-radius: 12px; padding: 25px; margin: 25px 0;">
                                <h2 style="color: #764ba2; font-size: 20px; margin: 0 0 15px 0;">{show.title}</h2>
                                <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px; font-size: 14px; color: #555;">
                                    <div><strong>Compagnie :</strong><br>{show.raison_sociale or 'Non renseignée'}</div>
                                    <div><strong>Lieu :</strong><br>{show.location}</div>
                                    <div><strong>Catégorie :</strong><br>{show.category}</div>
                                    <div><strong>Publié le :</strong><br>{show.created_at.strftime('%d/%m/%Y %H:%M') if show.created_at else 'N/A'}</div>
                                </div>
                            </div>

                            <!-- View Button -->
                            <div style="text-align: center; margin: 30px 0;">
                                <a href="{show_url}" style="display: inline-block; background-color: #667eea; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: #ffffff !important; text-decoration: none; padding: 14px 40px; border-radius: 30px; font-weight: bold; font-size: 16px; box-shadow: 0 4px 15px rgba(102, 126, 234, 0.4);">
                                    <span style="color:#ffffff;">Voir mon annonce</span>
                                </a>
                            </div>

                            <!-- Info Section -->
                            <div style="background: #f8f9fa; border-left: 4px solid #667eea; padding: 20px; margin: 25px 0; border-radius: 8px;">
                                <p style="margin: 0 0 10px 0; font-size: 15px; color: #333; line-height: 1.6;">Vous bénéficiez désormais&nbsp;:</p>
                                <ul style="margin: 0 0 14px 20px; padding: 0; font-size: 14px; color: #333; line-height: 1.7;">
                                    <li>d'une visibilité auprès de nos <strong>partenaires</strong> (mairies, écoles, CSE, centres culturels…)</li>
                                    <li>de la promotion via nos <strong>envois de plus de 10&nbsp;000 emails annuels</strong></li>
                                    <li>de la promotion <strong>quotidienne</strong> sur les <strong>réseaux sociaux</strong> de la plateforme</li>
                                    <li>de nos <strong>campagnes publicitaires mensuelles et annuelles</strong></li>
                                    <li>de <strong>demandes de devis en direct</strong>, sans commission, de nos partenaires</li>
                                </ul>
                                <p style="margin: 0 0 12px 0; font-size: 15px; color: #333; line-height: 1.6;">
                                    <strong>Au niveau national</strong>, votre compagnie bénéficie également d'une <strong>visibilité accrue</strong> sur toute la France.
                                </p>
                                <p style="margin: 0; font-size: 13px; color: #666; line-height: 1.6; font-style: italic;">
                                    C'est en accompagnant les compagnies qui le souhaitent dans l'édition des contrats de cession, des feuilles de route, des contrats de travail et des factures, ainsi que dans le suivi de vos contrats dans leur intégralité, et grâce à nos services optionnels annexes que nous pérennisons ce modèle et assurons l'entretien du site.
                                </p>
                            </div>
                            {bloc_ao_offert}
                            <!-- Admin Services -->
                            <div style="background: linear-gradient(135deg, #ffecd2 0%, #fcb69f 100%); border-radius: 12px; padding: 25px; margin: 25px 0;">
                                <h3 style="color: #d63031; font-size: 18px; margin: 0 0 12px 0;">Un secrétariat pour accompagner votre compagnie</h3>
                                <p style="font-size: 14px; color: #333; line-height: 1.6; margin: 0 0 15px 0;">
                                    <strong>Un accompagnement adapté à votre activité :</strong> confiez à notre équipe la préparation des contrats de cession, des feuilles de route et des contrats de travail, l'envoi des factures et le suivi de vos dates.
                                </p>
                                <a href="{abonnement_url}" style="display: inline-block; background: #d63031; color: white; text-decoration: none; padding: 12px 28px; border-radius: 25px; font-weight: bold; font-size: 14px;">
                                    Découvrir l'offre premium
                                </a>
                            </div>

                            <!-- Event Publishing Reminder -->
                            <div style="background: #e3f2fd; border-radius: 8px; padding: 20px; margin: 25px 0; border: 2px solid #2196F3;">
                                <p style="margin: 0; font-size: 15px; color: #1976D2; line-height: 1.6; text-align: center;">
                                    <strong>Astuce :</strong> <a href="{submit_url}" style="color: #1565C0; font-weight: bold; text-decoration: none;">Annoncez vos événements GRATUITEMENT</a> toute l'année sur notre plateforme !
                                </p>
                            </div>
                        </td>
                    </tr>

                    <!-- Footer -->
                    <tr>
                        <td style="background: #f8f9fa; padding: 30px 40px; text-align: center; border-top: 3px solid #667eea;">
                            <p style="font-size: 13px; color: #666; margin: 0 0 8px 0; line-height: 1.5;">
                                Si vous souhaitez retirer ou modifier votre fiche, contactez-nous par simple retour de mail.
                            </p>
                            <p style="font-size: 14px; color: #333; margin: 0; font-weight: bold;">
                                Spectaclement vôtre,<br>
                                L'équipe Spectacle'ment VØtre
                            </p>
                        </td>
                    </tr>
                </table>
            </td>
        </tr>
    </table>
</body>
</html>"""
                else:
                    # Carte créée par l'admin → Email de découverte (HTML)
                    subject = "Votre spectacle a été repéré pour notre annuaire Spectacle'ment VØtre !"
                    abonnement_url = url_for('abonnement_compagnie', _external=True)
                    date_publication = show.created_at.strftime('%d/%m/%Y %H:%M') if show.created_at else 'N/A'
                    body_html_decouverte = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0; padding:0; background:#f4f4f7; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f7; padding:30px 0;">
    <tr>
        <td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="background:#ffffff; border-radius:12px; box-shadow:0 4px 24px rgba(0,0,0,0.08); overflow:hidden; max-width:620px;">
                <tr>
                    <td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%); padding:40px 40px 30px; text-align:center;">
                        <img src="https://spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment VØtre" width="120" style="display:block; margin:0 auto 16px; max-width:120px; height:auto;">
                        <h1 style="margin:0 0 8px 0; font-size:26px; color:#fff; font-weight:700; letter-spacing:0.5px;">Spectacle'ment V&Oslash;tre</h1>
                        <p style="margin:0; font-size:14px; color:rgba(255,255,255,0.8); letter-spacing:2px; text-transform:uppercase;">Annuaire du spectacle vivant</p>
                    </td>
                </tr>
                <tr>
                    <td style="padding:35px 40px 20px;">
                        <p style="margin:0 0 18px 0; font-size:16px; color:#333; line-height:1.7;">Bonjour,</p>
                        <p style="margin:0 0 18px 0; font-size:16px; color:#333; line-height:1.7;"><strong>F&eacute;licitations !</strong> Votre talent a retenu notre attention et nous avons cr&eacute;&eacute; une fiche pour vous sur notre annuaire du spectacle vivant.</p>
                        <p style="margin:0 0 18px 0; font-size:15px; color:#444; line-height:1.7;">En vous inscrivant, vous pourrez aller plus loin : <strong>publier vos spectacles</strong>, annoncer vos &eacute;v&eacute;nements et enrichir votre pr&eacute;sence sur la plateforme.</p>
                        <div style="background:#e8f5e9; border:1px solid #a5d6a7; border-radius:8px; padding:16px 20px; margin-bottom:18px; text-align:center;">
                            <p style="margin:0 0 8px 0; font-size:15px; color:#2e7d32; font-weight:600;">La publication de vos spectacles est gratuite.</p>
                            <p style="margin:0 0 8px 0; font-size:13px; color:#388e3c; line-height:1.5;">Pourquoi ? Notre vocation depuis plus de 30 ans est de connecter artistes et programmateurs. Votre visibilit&eacute; enrichit notre annuaire et profite &agrave; l'ensemble du r&eacute;seau culturel. C'est en accompagnant les compagnies qui le souhaitent sur le volet administratif et gr&acirc;ce &agrave; nos services optionnels annexes que nous assurons la p&eacute;rennit&eacute; et l'entretien du site.</p>
                            <p style="margin:0; font-size:13px; color:#388e3c; line-height:1.5;">Chaque compagnie inscrite apporte sa pierre &agrave; l'&eacute;difice : plus l'annuaire est riche, plus les programmateurs y trouvent leur bonheur, et plus les opportunit&eacute;s reviennent vers vous.</p>
                        </div>
                        <p style="margin:0; font-size:15px; color:#444; line-height:1.7;"><strong>Notre mission :</strong> Rep&eacute;rer les meilleurs artistes et compagnies pour offrir de l'excellence aux programmateurs qui recherchent des spectacles professionnels.</p>
                    </td>
                </tr>
                <tr>
                    <td style="padding:0 40px;">
                        <div style="background:linear-gradient(135deg,#f5f7fa 0%,#e8ecf1 100%); border-radius:10px; padding:24px; border-left:5px solid #764ba2;">
                            <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Compagnie</span><br><span style="font-size:16px; color:#1a1a2e; font-weight:600;">{show.raison_sociale or 'Non renseign&eacute;e'}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Titre du spectacle</span><br><span style="font-size:16px; color:#1a1a2e; font-weight:600;">{show.title}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Lieu</span><br><span style="font-size:15px; color:#333;">{show.location}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Cat&eacute;gorie</span><br><span style="font-size:15px; color:#333;">{show.category}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Date de publication</span><br><span style="font-size:15px; color:#333;">{date_publication}</span></td></tr>
                            </table>
                        </div>
                    </td>
                </tr>
                <tr>
                    <td style="padding:30px 40px; text-align:center;">
                        <a href="{show_url}" style="display:inline-block; background-color:#667eea; background:linear-gradient(135deg,#667eea 0%,#764ba2 100%); color:#ffffff !important; text-decoration:none; padding:16px 44px; border-radius:8px; font-weight:700; font-size:16px; letter-spacing:0.5px;">Voir mon annonce</a>
                    </td>
                </tr>
                <tr><td style="padding:30px 40px 0;"><hr style="border:none; border-top:1px solid #e0e0e0; margin:0;"></td></tr>
                <tr>
                    <td style="padding:30px 40px 10px;">
                        <h2 style="margin:0 0 6px 0; font-size:18px; color:#1a1a2e; font-weight:700;">L'accompagnement administratif en interne</h2>
                        <p style="margin:0 0 12px 0; font-size:14px; color:#666; line-height:1.6;">Au-del&agrave; de la visibilit&eacute;, Spectacle'ment V&Oslash;tre propose la pr&eacute;paration des contrats et le suivi des dossiers de dates.</p>
                        <p style="margin:0 0 20px 0; font-size:14px; color:#666; line-height:1.6;">Les formules sont adapt&eacute;es au nombre de dates de votre compagnie. La paie et les d&eacute;clarations sociales sont disponibles en option sur devis, en suppl&eacute;ment des formules et des dossiers ponctuels.</p>
                    </td>
                </tr>
                <tr>
                    <td style="padding:0 40px 10px;">
                        <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                            <tr>
                                <td width="50%" style="padding:8px 8px 8px 0; vertical-align:top;"><div style="background:#f8f9fa; border-radius:8px; padding:14px 16px; border-left:3px solid #764ba2;"><span style="font-size:14px; color:#333; font-weight:600;">Contrats de cession</span><br><span style="font-size:13px; color:#666;">Pr&eacute;paration et suivi</span></div></td>
                                <td width="50%" style="padding:8px 0 8px 8px; vertical-align:top;"><div style="background:#f8f9fa; border-radius:8px; padding:14px 16px; border-left:3px solid #764ba2;"><span style="font-size:14px; color:#333; font-weight:600;">Contrats de travail</span><br><span style="font-size:13px; color:#666;">Pr&eacute;paration des contrats</span></div></td>
                            </tr>
                            <tr>
                                <td width="50%" style="padding:8px 8px 8px 0; vertical-align:top;"><div style="background:#f8f9fa; border-radius:8px; padding:14px 16px; border-left:3px solid #764ba2;"><span style="font-size:14px; color:#333; font-weight:600;">Feuilles de route</span><br><span style="font-size:13px; color:#666;">Informations pratiques de chaque date</span></div></td>
                                <td width="50%" style="padding:8px 0 8px 8px; vertical-align:top;"><div style="background:#f8f9fa; border-radius:8px; padding:14px 16px; border-left:3px solid #764ba2;"><span style="font-size:14px; color:#333; font-weight:600;">Calendrier</span><br><span style="font-size:13px; color:#666;">Organisation des dates confirm&eacute;es</span></div></td>
                            </tr>
                            <tr>
                                <td width="50%" style="padding:8px 8px 8px 0; vertical-align:top;"><div style="background:#f8f9fa; border-radius:8px; padding:14px 16px; border-left:3px solid #764ba2;"><span style="font-size:14px; color:#333; font-weight:600;">Fiches techniques</span><br><span style="font-size:13px; color:#666;">Regroupement des documents transmis</span></div></td>
                                <td width="50%" style="padding:8px 0 8px 8px; vertical-align:top;"><div style="background:#f8f9fa; border-radius:8px; padding:14px 16px; border-left:3px solid #764ba2;"><span style="font-size:14px; color:#333; font-weight:600;">Suivi des documents</span><br><span style="font-size:13px; color:#666;">Envois et retours assur&eacute;s par notre &eacute;quipe</span></div></td>
                            </tr>
                        </table>
                    </td>
                </tr>
                <tr>
                    <td style="padding:10px 40px 5px; text-align:center;">
                        <table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 auto;">
                            <tr>
                                <td style="padding:0 14px; text-align:center;"><span style="display:block; font-size:20px; color:#764ba2; font-weight:700;">30+</span><span style="font-size:12px; color:#888;">ans d'exp&eacute;rience</span></td>
                                <td style="border-left:1px solid #e0e0e0; padding:0 14px; text-align:center;"><span style="display:block; font-size:14px; color:#764ba2; font-weight:700;">S&eacute;curit&eacute;</span><span style="font-size:12px; color:#888;">juridique</span></td>
                                <td style="border-left:1px solid #e0e0e0; padding:0 14px; text-align:center;"><span style="display:block; font-size:14px; color:#764ba2; font-weight:700;">Expertise</span><span style="font-size:12px; color:#888;">d&eacute;di&eacute;e</span></td>
                            </tr>
                        </table>
                    </td>
                </tr>
                <tr>
                    <td style="padding:25px 40px; text-align:center;">
                        <a href="{abonnement_url}" style="display:inline-block; background:#fff; color:#764ba2; text-decoration:none; padding:14px 36px; border-radius:8px; font-weight:700; font-size:15px; border:2px solid #764ba2; letter-spacing:0.3px;">D&eacute;couvrir l'accompagnement Premium</a>
                    </td>
                </tr>
                <tr>
                    <td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%); padding:30px 40px; text-align:center;">
                        <p style="margin:0 0 12px 0; font-size:13px; color:rgba(255,255,255,0.75); line-height:1.6;">Pour retirer ou modifier votre fiche, contactez-nous par simple retour de mail.</p>
                        <p style="margin:0 0 4px 0; font-size:14px; color:#fff; font-weight:600;">Spectaclement v&ocirc;tre,</p>
                        <p style="margin:0; font-size:13px; color:rgba(255,255,255,0.65);">L'&eacute;quipe Spectacle'ment V&Oslash;tre</p>
                    </td>
                </tr>
            </table>
        </td>
    </tr>
</table>
</body>
</html>"""
                
                msg = MailMessage(subject=subject, recipients=[to_addr])  # type: ignore[arg-type]
                
                # Ajouter l'admin en copie cachée pour suivi
                admin_email = "laureline@spectacleanimation.fr"
                if to_addr != admin_email:  # Éviter duplication si l'utilisateur EST l'admin
                    msg.bcc = [admin_email]  # type: ignore[assignment]
                
                # Assigner le bon format selon le type de spectacle
                if _tpl == 'user_valide':
                    # Spectacle créé par utilisateur : email HTML
                    msg.html = body_html  # type: ignore[assignment]
                    msg.body = f"Votre spectacle '{show.title}' a été validé et publié sur Spectacle'ment VØtre !\n\nConsultez votre annonce : {show_url}\n\nSpectaclement vôtre,\nL'équipe Spectacle'ment VØtre"  # type: ignore[assignment]
                else:
                    # Spectacle créé par admin (ou découverte forcée) : email HTML découverte
                    msg.html = body_html_decouverte  # type: ignore[assignment]
                    msg.body = f"Félicitations ! Votre talent a retenu notre attention. Nous avons créé une fiche pour vous sur notre annuaire du spectacle vivant.\n\nConsultez votre annonce : {show_url}\n\nSpectaclement vôtre,\nL'équipe Spectacle'ment VØtre"  # type: ignore[assignment]
                
                current_app.mail.send(msg)  # type: ignore[attr-defined]
                current_app.logger.info(f"[MAIL] ✓ Email envoyé à {to_addr} (copie admin: {admin_email}) pour validation de spectacle: {show.title}")
            except Exception as e:
                current_app.logger.error(f"[MAIL] ✗ Envoi impossible (validation spectacle): {e}")
                print("[MAIL] envoi automatique impossible:", e)
        else:
            if not getattr(current_app, "mail", None):
                current_app.logger.warning("[MAIL] ⚠ Flask-Mail non initialisé - Email validation non envoyé")
            elif not current_app.config.get("MAIL_USERNAME"):
                current_app.logger.warning("[MAIL] ⚠ MAIL_USERNAME non défini")
            elif not current_app.config.get("MAIL_PASSWORD"):
                current_app.logger.warning("[MAIL] ⚠ MAIL_PASSWORD non défini")
        
        flash("Annonce validée ✅", "success")
        return redirect(url_for("admin_dashboard"))

    # ---------------------------
    # Gestion de l'ordre d'affichage des cartes
    # ---------------------------
    @app.route("/admin/ordre-affichage", methods=["GET"])
    @login_required
    @admin_required
    def admin_ordre_affichage():
        """Page admin pour réorganiser l'ordre d'affichage des cartes (liste complète, paginée dans le navigateur)."""
        shows = Show.query.filter_by(approved=True).order_by(
            Show.display_order.asc(), Show.created_at.desc()
        ).all()

        return render_template(
            "admin_ordre_affichage.html",
            user=current_user(),
            shows=shows
        )

    @app.route("/admin/shows/<int:show_id>/update-order", methods=["POST"])
    @login_required
    @admin_required
    def update_show_order(show_id: int):
        """Met à jour l'ordre d'affichage d'un spectacle."""
        show = Show.query.get_or_404(show_id)
        new_order = request.form.get("display_order", type=int)
        
        if new_order is not None:
            show.display_order = new_order
            db.session.commit()
            flash(f"Position de « {show.title} » mise à jour : {new_order}", "success")
        else:
            flash("Erreur : ordre non valide", "danger")
        
        return redirect(request.referrer or url_for("admin_ordre_affichage"))

    @app.route("/admin/shows/update-orders", methods=["POST"])
    @login_required
    @admin_required
    def update_shows_orders():
        """Enregistre l'ordre des spectacles approuvés et renumérote la liste complète.

        Corps attendu : {"ids": [ids dans le nouvel ordre]}. Les spectacles absents de "ids" suivent,
        dans leur ordre actuel (ex. [id] seul = carte mise en tête de liste).
        """
        try:
            payload = request.get_json(silent=True) or {}
            ids = [int(i) for i in payload.get("ids", [])]
            if not ids:
                return {"success": False, "message": "Aucune donnée reçue"}, 400
            ordered = Show.query.filter_by(approved=True).order_by(
                Show.display_order.asc(), Show.created_at.desc()
            ).all()
            id_set = set(ids)
            by_id = {s.id: s for s in ordered if s.id in id_set}
            autres = [s for s in ordered if s.id not in id_set]
            new_order = [by_id[i] for i in ids if i in by_id] + autres
            for position, show in enumerate(new_order, start=1):
                show.display_order = position * 10
            db.session.commit()
            return {"success": True, "message": "Ordres mis à jour"}
        except Exception as e:
            db.session.rollback()
            return {"success": False, "message": str(e)}, 500

    @app.route("/admin/ordre-affichage/reset", methods=["POST"])
    @login_required
    @admin_required
    def reset_shows_order():
        """Réinitialise l'ordre d'affichage : tous les spectacles reprennent l'ordre d'arrivée (plus récents en premier)."""
        try:
            updated = Show.query.update({Show.display_order: 0})
            db.session.commit()
            flash(f"Ordre réinitialisé : {updated} spectacle(s) remis dans l'ordre d'arrivée (les plus récents en premier).", "success")
        except Exception as e:
            db.session.rollback()
            flash(f"Erreur lors de la réinitialisation : {e}", "danger")
        return redirect(url_for("admin_ordre_affichage"))

    # ---------------------------
    # Pages diverses
    # ---------------------------
    @app.route("/demande_animation", methods=["GET", "POST"])
    def demande_animation():
        if request.method == "POST":
            # Récupérer la date et l'heure d'envoi automatique
            structure = request.form.get("structure", "").strip()
            telephone = request.form.get("telephone", "").strip()
            lieu_ville = fix_mojibake(request.form.get("lieu_ville", "").strip()).split("·")[0].strip()
            code_postal = request.form.get("code_postal", "").strip()
            region = fix_mojibake(request.form.get("region", "").strip())
            departement = fix_mojibake(request.form.get("departement", "").strip())
            nom = request.form.get("nom", "").strip()
            date_debut = request.form.get("date_debut", "").strip()
            date_fin = request.form.get("date_fin", "").strip()
            dates_horaires = request.form.get("dates_horaires", "").strip()
            # Auto-construire dates_horaires à partir des sélecteurs de date si remplis
            if date_debut:
                from datetime import datetime as _dt
                try:
                    d1 = _dt.strptime(date_debut, "%Y-%m-%d").strftime("%d/%m/%Y")
                    if date_fin and date_fin != date_debut:
                        d2 = _dt.strptime(date_fin, "%Y-%m-%d").strftime("%d/%m/%Y")
                        dates_horaires = f"Du {d1} au {d2}"
                    else:
                        dates_horaires = d1
                except ValueError:
                    pass
            type_espace = request.form.get("type_espace", "").strip()
            type_evenement = request.form.get("type_evenement", "").strip()
            autre_evenement = request.form.get("autre_evenement", "").strip()
            auto_datetime = request.form.get("auto_datetime", "")
            
            # Si "Autre" est sélectionné pour le type d'événement et qu'un type personnalisé est renseigné
            if type_evenement == "Autre" and autre_evenement:
                type_evenement = autre_evenement
            
            genre_recherche = request.form.get("genre_recherche", "").strip()
            
            age_range = request.form.get("age_range", "").strip()
            jauge = request.form.get("jauge", "").strip()
            budget = request.form.get("budget", "").strip()
            contraintes = request.form.get("contraintes", "").strip()
            accessibilite = request.form.get("accessibilite", "").strip()
            contact_email = request.form.get("contact_email", "").strip()
            intitule = request.form.get("intitule", "").strip()
            preference_local = request.form.get("preference_local") == "1"

            # Matching fields (accordions)
            specialites_recherchees = ",".join(request.form.getlist("specialites_recherchees"))
            # Une demande porte sur un seul secteur : spectacle OU animation (formulaire admin : libre)
            if sector_of(request.form.getlist("specialites_recherchees")) == "mixte":
                flash(MSG_DEMANDE_MIXTE, "danger")
                return render_template("demande_animation.html", user=current_user(),
                                       specialites_data=SPECIALITES, evenements_data=EVENEMENTS, lieux_data=LIEUX_ORGANISATEUR), 400
            evenements_contexte = ",".join(request.form.getlist("evenements_contexte"))
            lieux_souhaites = ",".join(request.form.getlist("lieux_souhaites"))

            # Public Cible v2 (matching strict)
            public_categories = ",".join(request.form.getlist("public_categories"))
            public_sous_options = ",".join(request.form.getlist("public_sous_options"))

            # Portée géographique
            portee_nationale = request.form.get("portee_nationale", "1") == "1"

            # Si genre_recherche est vide mais des spécialités sont cochées, prendre la première
            if not genre_recherche and specialites_recherchees:
                genre_recherche = specialites_recherchees.split(",")[0]

            # Si type_espace vide, le déduire des lieux cochés
            if not type_espace and lieux_souhaites:
                type_espace = lieux_souhaites.split(",")[0]

            # Validation basique - TELEPHONE est optionnel !
            champs_requis = {
                "Structure": structure, "Ville": lieu_ville, "Code postal": code_postal,
                "Nom": nom, "Dates et horaires": dates_horaires,
                "Spécialité (cochez au moins une case)": genre_recherche,
                "Tranche d'âge": age_range, "Jauge": jauge, "Budget": budget,
                "Email de contact": contact_email, "Intitulé": intitule,
            }
            champs_vides = [nom_champ for nom_champ, val in champs_requis.items() if not val]
            if champs_vides:
                flash(f"Champs manquants : {', '.join(champs_vides)}", "danger")
                # Préserver les checkboxes cochées au re-rendu
                return render_template("demande_animation.html", user=current_user(),
                                       specialites_data=SPECIALITES, evenements_data=EVENEMENTS, lieux_data=LIEUX_ORGANISATEUR), 400

            # Envoi d'email si configuré
            if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
                try:
                    to_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                    body = f"""
Nouvelle demande d'animation

Date et heure de la demande (automatique) : {auto_datetime}
Structure: {structure}
Contact: {nom}
Téléphone: {telephone}
Email: {contact_email}
Intitulé de la demande: {intitule}
Lieu/Ville: {lieu_ville}
Code postal: {code_postal}
Région: {region}
Date(s) et horaires: {dates_horaires}
Type d'espace: {type_espace}
Type d'événement: {type_evenement or 'Non précisé'}
Genre recherché: {genre_recherche}
Spécialités recherchées: {specialites_recherchees or 'Non précisées'}
Tranche d'âge: {age_range}
Jauge: {jauge}
Budget: {budget}
Préférence géographique: {'Artiste local (région / dpt) souhaité' if preference_local else 'Aucune préférence'}
Contraintes techniques: {contraintes}
Accessibilité: {accessibilite}
"""
                    msg = MailMessage(subject="Nouvelle demande d'animation", recipients=[to_addr])  # type: ignore[arg-type]
                    msg.body = body  # type: ignore[assignment]
                    current_app.mail.send(msg)  # type: ignore[attr-defined]
                    current_app.logger.info(f"[MAIL] ✓ Email envoyé à l'admin pour demande d'animation de {structure}")
                except Exception as e:  # pragma: no cover
                    current_app.logger.error(f"[MAIL] ✗ Envoi impossible (demande animation): {e}")
                    print("[MAIL] envoi impossible:", e)
            else:
                if not getattr(current_app, "mail", None):
                    current_app.logger.warning("[MAIL] ⚠ Flask-Mail non initialisé - Email demande animation non envoyé")
                elif not current_app.config.get("MAIL_USERNAME"):
                    current_app.logger.warning("[MAIL] ⚠ MAIL_USERNAME non défini")
                elif not current_app.config.get("MAIL_PASSWORD"):
                    current_app.logger.warning("[MAIL] ⚠ MAIL_PASSWORD non défini")

            # Enregistrement de la demande en base
            from models.models import DemandeAnimation
            _u_current = current_user()
            demande = DemandeAnimation(
                auto_datetime=auto_datetime,
                structure=structure,
                telephone=telephone,
                lieu_ville=lieu_ville,
                code_postal=code_postal,
                region=region,
                departement=departement or None,
                nom=nom,
                civilite=request.form.get("civilite", "").strip() or None,
                dates_horaires=dates_horaires,
                date_debut=date_debut or None,
                date_fin=date_fin or None,
                type_espace=type_espace,
                type_evenement=type_evenement,
                genre_recherche=genre_recherche,
                age_range=age_range,
                jauge=jauge,
                budget=budget,
                contraintes=contraintes,
                accessibilite=accessibilite,
                contact_email=contact_email,
                intitule=intitule,
                specialites_recherchees=specialites_recherchees,
                evenements_contexte=evenements_contexte,
                lieux_souhaites=lieux_souhaites,
                public_categories=public_categories or None,
                public_sous_options=public_sous_options or None,
                portee_nationale=portee_nationale,
                is_private=False,  # Publique par défaut
                approved=False,  # En attente de validation par l'admin
                user_id=_u_current.id if _u_current else None,  # Lié au demandeur si connecté
            )
            db.session.add(demande)
            db.session.commit()
            # Mémorise la demande envoyée (session du demandeur) : sert au bouton « faire aussi l'autre demande »
            session["derniere_demande_id"] = demande.id

            # Email d'accusé de réception à l'auteur de la demande
            if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME"):
                try:
                    # Bloc "retour vers la carte" : varie selon si l'organisateur est connecté
                    if _u_current and _u_current.id == demande.user_id:
                        try:
                            _apercu_url = url_for("apercu_ma_demande", demande_id=demande.id, _external=True)
                        except Exception:
                            _apercu_url = f"https://www.spectacleanimation.fr/mes-demandes/apercu/{demande.id}"
                        try:
                            _mes_url = url_for("mes_demandes", _external=True)
                        except Exception:
                            _mes_url = "https://www.spectacleanimation.fr/mes-demandes"
                        retour_html = f"""
                        <tr>
                            <td style="padding:0 40px 25px;">
                                <div style="background:#e3f2fd; border:1px solid #90caf9; border-radius:8px; padding:16px 20px; text-align:center;">
                                    <p style="margin:0 0 10px 0; font-size:14px; color:#1565c0; font-weight:700;">Retrouvez votre demande à tout moment</p>
                                    <p style="margin:0 0 14px 0; font-size:13px; color:#1976d2;">Connectez-vous pour consulter, modifier ou dupliquer votre demande.</p>
                                    <a href="{_apercu_url}" style="display:inline-block; background:#1976d2; color:#fff; padding:10px 22px; border-radius:6px; text-decoration:none; font-weight:700; font-size:14px; margin:0 4px 6px 0;">Voir ma demande</a>
                                    <a href="{_mes_url}" style="display:inline-block; background:#fff; color:#1976d2; border:1px solid #1976d2; padding:9px 22px; border-radius:6px; text-decoration:none; font-weight:700; font-size:14px;">Mes demandes</a>
                                </div>
                            </td>
                        </tr>"""
                    else:
                        try:
                            _inscr_url = url_for("inscription_organisateur", _external=True)
                        except Exception:
                            _inscr_url = "https://www.spectacleanimation.fr/inscription-organisateur"
                        retour_html = f"""
                        <tr>
                            <td style="padding:0 40px 25px;">
                                <div style="background:#fff3e0; border:1px dashed #ff9800; border-radius:8px; padding:16px 20px; text-align:center;">
                                    <p style="margin:0 0 10px 0; font-size:14px; color:#e65100; font-weight:700;">Créez un compte pour suivre votre demande</p>
                                    <p style="margin:0 0 14px 0; font-size:13px; color:#f57c00;">Un compte gratuit vous permet de consulter, modifier ou dupliquer vos demandes à tout moment.</p>
                                    <a href="{_inscr_url}" style="display:inline-block; background:#e65100; color:#fff; padding:10px 22px; border-radius:6px; text-decoration:none; font-weight:700; font-size:14px;">Créer mon compte gratuit</a>
                                </div>
                            </td>
                        </tr>"""
                    confirmation_html = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0; padding:0; background:#f4f4f7; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f7; padding:30px 0;">
    <tr>
        <td align="center">
            <table role="presentation" width="620" cellpadding="0" cellspacing="0" style="background:#ffffff; border-radius:12px; box-shadow:0 4px 24px rgba(0,0,0,0.08); overflow:hidden; max-width:620px;">
                <tr>
                    <td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%); padding:40px 40px 30px; text-align:center;">
                        <img src="https://spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment VØtre" width="120" style="display:block; margin:0 auto 16px; max-width:120px; height:auto;">
                        <h1 style="margin:0 0 8px 0; font-size:26px; color:#fff; font-weight:700; letter-spacing:0.5px;">Spectacle'ment V&Oslash;tre</h1>
                        <p style="margin:0; font-size:14px; color:rgba(255,255,255,0.8); letter-spacing:2px; text-transform:uppercase;">Annuaire du spectacle vivant</p>
                        <p style="margin:12px 0 0 0; font-size:15px; color:rgba(255,255,255,0.95); font-style:italic;">Vous ne cherchez plus, ce sont les artistes qui viennent &agrave; vous !</p>
                    </td>
                </tr>
                <tr>
                    <td style="padding:0 40px;">
                        <div style="background:#e8f5e9; border:1px solid #a5d6a7; padding:20px; border-radius:0 0 10px 10px; text-align:center; margin-bottom:25px;">
                            <p style="margin:0; font-size:20px; font-weight:700; color:#2e7d32;">Bravo et merci ! Votre demande est en cours de validation</p>
                        </div>
                    </td>
                </tr>
                <tr>
                    <td style="padding:0 40px 20px;">
                        <p style="margin:0 0 18px 0; font-size:16px; color:#333; line-height:1.7;">Bonjour <strong>{nom}</strong>,</p>
                        <p style="margin:0 0 18px 0; font-size:15px; color:#444; line-height:1.7;">Nous avons bien re&ccedil;u votre appel d'offre et son intitul&eacute; <strong>&laquo; {intitule} &raquo;</strong>.<br>Notre &eacute;quipe va le v&eacute;rifier et le publier dans les <strong>24 heures</strong>.</p>
                    </td>
                </tr>
                <tr>
                    <td style="padding:0 40px 25px;">
                        <div style="background:linear-gradient(135deg,#f5f7fa 0%,#e8ecf1 100%); border-radius:10px; padding:24px; border-left:5px solid #764ba2;">
                            <p style="margin:0 0 14px 0; font-size:15px; color:#764ba2; font-weight:700; text-transform:uppercase; letter-spacing:1px;">R&eacute;capitulatif</p>
                            <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Structure</span><br><span style="font-size:15px; color:#333; font-weight:600;">{structure}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Genre recherch&eacute;</span><br><span style="font-size:15px; color:#333; font-weight:600;">{genre_recherche}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Sp&eacute;cialit&eacute;s</span><br><span style="font-size:15px; color:#333;">{specialites_recherchees.replace(',', ', ') if specialites_recherchees else 'Non pr&eacute;cis&eacute;es'}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Lieu</span><br><span style="font-size:15px; color:#333;">{lieu_ville}{f' ({code_postal})' if code_postal else ''}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">R&eacute;gion</span><br><span style="font-size:15px; color:#333;">{region or 'Non pr&eacute;cis&eacute;e'}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Date(s)</span><br><span style="font-size:15px; color:#333;">{dates_horaires}</span></td></tr>
                                <tr><td style="padding:6px 0;"><span style="font-size:12px; color:#888; text-transform:uppercase; letter-spacing:1px;">Budget</span><br><span style="font-size:15px; color:#333; font-weight:600;">{budget}</span></td></tr>
                            </table>
                        </div>
                    </td>
                </tr>
                <tr>
                    <td style="padding:0 40px 25px;">
                        <div style="background:#e8f5e9; border:1px solid #a5d6a7; border-radius:8px; padding:14px 18px; text-align:center;">
                            <p style="margin:0; font-size:14px; color:#2e7d32; font-weight:600;">Vous recevrez un second email d&egrave;s que votre annonce sera en ligne.</p>
                        </div>
                    </td>
                </tr>
                {retour_html}
                <tr>
                    <td style="background:linear-gradient(135deg,#667eea 0%,#764ba2 100%); padding:30px 40px; text-align:center;">
                        <p style="margin:0 0 4px 0; font-size:14px; color:#fff; font-weight:600;">Spectaclement v&ocirc;tre,</p>
                        <p style="margin:0 0 8px 0; font-size:13px; color:rgba(255,255,255,0.65);">L'&eacute;quipe Spectacle'ment V&Oslash;tre</p>
                        <p style="margin:0; font-size:12px; color:rgba(255,255,255,0.5);">laureline@spectacleanimation.fr</p>
                    </td>
                </tr>
            </table>
        </td>
    </tr>
</table>
</body>
</html>"""
                    msg_conf = MailMessage(
                        subject=f"Votre demande d'animation est en attente de validation",
                        recipients=[contact_email]
                    )
                    msg_conf.html = confirmation_html
                    current_app.mail.send(msg_conf)
                    current_app.logger.info(f"[MAIL] ✓ Email accusé de réception envoyé à {contact_email}")
                except Exception as e:
                    current_app.logger.error(f"[MAIL] ✗ Envoi email accusé réception impossible: {e}")

            # === PARCOURS HYBRIDE (option C) ===
            # Si l'utilisateur est déjà connecté (organisateur ou compagnie) → home avec flash
            # Sinon → écran de proposition de création de compte, avec la demande stockée en session
            if _u_current:
                # Page de confirmation avec le raccourci vers l'autre secteur (si pertinent) ; sinon retour à l'accueil
                if autre_secteur(specialites_recherchees.split(","), animations_visibles_demandeurs(current_app.config, _u_current)):
                    return redirect(url_for("demande_envoyee"))
                flash("✅ Votre demande a bien été envoyée ! Elle sera publiée après validation par notre équipe (sous 24h).", "success")
                return redirect(url_for("home"))
            else:
                # Stocker l'ID de la demande en session pour sécuriser la liaison ultérieure
                session["pending_demande_id"] = demande.id
                return redirect(url_for("demande_proposition_compte"))

        # Récupérer les spectacles "à la une" pour affichage
        spectacles_une = Show.query.filter(
            Show.approved.is_(True),
            Show.category.ilike('%Spectacle à la une%')
        ).order_by(Show.created_at.desc()).limit(8).all()

        # « Faire aussi l'autre demande » : reprend les informations de la dernière demande envoyée
        # dans cette session (jamais celles d'un autre visiteur).
        reprise = None
        if request.args.get("reprise") == "1" and session.get("derniere_demande_id"):
            from models.models import DemandeAnimation
            derniere = DemandeAnimation.query.get(session["derniere_demande_id"])
            reprise = reprise_depuis(derniere) if derniere else None

        return render_template("demande_animation.html", user=current_user(), spectacles_une=spectacles_une,
                               demande=reprise, reprise=bool(reprise),
                               form_action=url_for("demande_animation") if reprise else None,
                               specialites_data=SPECIALITES, evenements_data=EVENEMENTS, lieux_data=LIEUX_ORGANISATEUR)

    @app.route("/demande/envoyee")
    def demande_envoyee():
        """Confirmation après l'envoi d'une demande par un compte connecté, avec le raccourci vers
        l'autre secteur. N'affiche que la dernière demande créée dans cette session."""
        from models.models import DemandeAnimation
        derniere_id = session.get("derniere_demande_id")
        demande = DemandeAnimation.query.get(derniere_id) if derniere_id else None
        if not demande:
            return redirect(url_for("home"))
        return render_template("demande_envoyee.html", demande=demande)

    @app.route("/informations-legales")
    def legal():
        return render_template("legal.html", user=current_user())

    @app.route("/cgu")
    def cgu():
        return render_template("cgu.html", user=current_user())

    # ---------------------------
    # Pages thématiques SEO
    # ---------------------------
    @app.route("/spectacles-enfants")
    @limite_pages_publiques("60 per minute; 1000 per hour")
    def spectacles_enfants():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                # Champs structurés (matching)
                Show.age_range.in_(['enfant', 'enfant_2_6', 'enfant_5_10', 'enfants_2_10', 'familial', 'tout public']),
                # Case « Spectacle à domicile (goûter d'anniversaire) » (secteur Animations)
                Show.specialites.ilike('%goûter%'),
                # Fallback texte libre
                Show.category.ilike('%enfant%'),
                Show.category.ilike('%jeune public%'),
                Show.category.ilike('%famille%'),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).all()
        return render_template("spectacles_enfants.html", shows=shows, user=current_user())

    @app.route("/animations-enfants")
    def animations_enfants():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                # Champs structurés (matching)
                Show.specialites.ilike('%Atelier%'),
                Show.specialites.ilike('%Conte%'),
                Show.specialites.ilike('%Marionnettes%'),
                Show.specialites.ilike('%Clown%'),
                Show.specialites.ilike('%goûter%'),
                Show.age_range.in_(['enfant', 'enfant_2_6', 'enfant_5_10', 'enfants_2_10', 'familial']),
                # Fallback texte libre
                Show.category.ilike('%animation%'),
                Show.category.ilike('%atelier%'),
                Show.category.ilike('%jeu%'),
                Show.title.ilike('%animation%')
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).all()
        return render_template("animations_enfants.html", shows=shows, user=current_user())

    @app.route("/spectacles-noel")
    @limite_pages_publiques("60 per minute; 1000 per hour")
    def spectacles_noel():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                # Champs structurés (matching)
                Show.evenements.ilike('%Arbre de Noël%'),
                Show.evenements.ilike('%Marché de Noël%'),
                Show.specialites.ilike('%Père Noël%'),
                # Fallback texte libre
                Show.title.ilike('%noël%'),
                Show.title.ilike('%noel%'),
                Show.description.ilike('%noël%'),
                Show.description.ilike('%noel%'),
                Show.category.ilike('%noël%'),
                Show.category.ilike('%noel%')
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).all()
        return render_template("spectacles_noel.html", shows=shows, user=current_user())

    # ─── 🎄 Pages thématiques longue traîne Noël ───
    @app.route("/pere-noel-a-domicile")
    def pere_noel_a_domicile():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                Show.specialites.ilike('%Père Noël%'),
                Show.title.ilike('%père noël%'),
                Show.title.ilike('%pere noel%'),
                Show.description.ilike('%père noël%'),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).limit(24).all()
        return render_template("pere_noel_a_domicile.html", shows=shows, user=current_user())

    @app.route("/spectacles-noel-ecole")
    def spectacles_noel_ecole():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                Show.title.ilike('%noël%'),
                Show.title.ilike('%noel%'),
                Show.description.ilike('%noël%'),
                Show.description.ilike('%noel%'),
                Show.evenements.ilike('%Arbre de Noël%'),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).limit(24).all()
        return render_template("spectacles_noel_ecole.html", shows=shows, user=current_user())

    @app.route("/spectacles-noel-entreprise")
    def spectacles_noel_entreprise():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                Show.evenements.ilike('%Arbre de Noël%'),
                Show.title.ilike('%noël%'),
                Show.title.ilike('%noel%'),
                Show.description.ilike('%noël%'),
                Show.description.ilike('%noel%'),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).limit(24).all()
        return render_template("spectacles_noel_entreprise.html", shows=shows, user=current_user())

    # ─── 🏛️ Pages thématiques SEO : collectivités et associations ───
    @app.route("/spectacles-fete-municipale")
    def spectacles_fete_municipale():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                Show.evenements.ilike('%Fête municipale%'),
                Show.evenements.ilike('%Fête de village%'),
                Show.evenements.ilike('%14 juillet%'),
                Show.evenements.ilike('%Fête de la musique%'),
                Show.evenements.ilike('%Kermesse%'),
                Show.evenements.ilike('%Inauguration%'),
                Show.evenements.ilike('%Marché de Noël%'),
                Show.specialites.ilike('%déambulation%'),
                Show.specialites.ilike('%rue%'),
                Show.category.ilike('%rue%'),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).limit(24).all()
        return render_template("spectacles_fete_municipale.html", shows=shows, user=current_user())

    @app.route("/spectacles-associations")
    @limite_pages_publiques("60 per minute; 1000 per hour")
    def spectacles_associations():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                Show.evenements.ilike('%Association%'),
                Show.evenements.ilike('%Comité des fêtes%'),
                Show.evenements.ilike('%Kermesse%'),
                Show.evenements.ilike('%Loto%'),
                Show.evenements.ilike('%Vide-grenier%'),
                Show.evenements.ilike('%Gala%'),
                Show.evenements.ilike('%Amicale%'),
                Show.evenements.ilike('%EHPAD%'),
                Show.evenements.ilike('%Club%'),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).limit(24).all()
        return render_template("spectacles_associations.html", shows=shows, user=current_user())

    # ─── 🗺️ Pages SEO département (96 départements métropolitains) ───
    @app.route("/spectacles-departement/<slug>")
    @limite_pages_publiques("60 per minute; 1000 per hour")
    def spectacles_departement(slug):
        dept = get_department_by_slug(slug)
        if not dept:
            abort(404)
        code = dept["code"]
        name = dept["name"]
        region = dept["region"]
        # Match sur le champ departement (ex: "Ille-et-Vilaine (35)") OU sur la région
        like_code = f"%({code})%"
        like_name = f"%{name}%"
        like_region = f"%{region}%"
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                Show.departement.ilike(like_code),
                Show.departement.ilike(like_name),
                Show.region.ilike(like_region),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).limit(30).all()
        # Compagnies actives dans le département (fallback: dans la région)
        cies = User.query.filter(
            User.is_admin.is_(False),
            or_(
                User.departement.ilike(like_code),
                User.departement.ilike(like_name),
                User.region.ilike(like_region),
            )
        ).limit(12).all() if hasattr(User, "region") else []
        return render_template(
            "spectacles_departement.html",
            dept=dept,
            shows=shows,
            cies=cies,
            user=current_user(),
        )

    @app.route("/animations-entreprises")
    def animations_entreprises():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                # Champs structurés (matching)
                Show.evenements.ilike('%Comité d\'entreprise%'),
                Show.evenements.ilike('%CSE%'),
                Show.evenements.ilike('%Séminaire%'),
                Show.evenements.ilike('%Animation commerciale%'),
                Show.evenements.ilike('%Inauguration%'),
                Show.evenements.ilike('%Journée portes ouvertes%'),
                # Fallback texte libre
                Show.category.ilike('%entreprise%'),
                Show.category.ilike('%corporate%'),
                Show.category.ilike('%CSE%'),
                Show.description.ilike('%entreprise%'),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).all()
        return render_template("animations_entreprises.html", shows=shows, user=current_user())

    @app.route("/marionnettes")
    def marionnettes():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                # Champ structuré (matching)
                Show.specialites.ilike('%Marionnettes%'),
                # Fallback texte libre
                Show.category.ilike('%marionnette%'),
                Show.title.ilike('%marionnette%'),
                Show.description.ilike('%marionnette%')
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).all()
        return render_template("marionnettes.html", shows=shows, user=current_user())

    @app.route("/booker-artiste")
    def booker_artiste():
        # Afficher tous les spectacles pour la réservation d'artistes
        shows = Show.query.filter(Show.approved.is_(True)).all()
        return render_template("booker_artiste.html", shows=shows, user=current_user())

    @app.route("/magiciens")
    def magiciens():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                # Champs structurés (matching)
                Show.specialites.ilike('%Magie et Magicien%'),
                Show.specialites.ilike('%Prestidigitateur%'),
                Show.specialites.ilike('%Mentaliste%'),
                # Fallback texte libre
                Show.category.ilike('%magie%'),
                Show.category.ilike('%magicien%'),
                Show.title.ilike('%magie%'),
                Show.title.ilike('%magicien%')
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).all()
        return render_template("magiciens.html", shows=shows, user=current_user())

    @app.route("/clowns")
    def clowns():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                # Champ structuré (matching)
                Show.specialites.ilike('%Clown%'),
                # Fallback texte libre
                Show.category.ilike('%clown%'),
                Show.title.ilike('%clown%'),
                Show.description.ilike('%clown%')
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).all()
        return render_template("clowns.html", shows=shows, user=current_user())

    # ------------------------------------------------------------------
    # Redirections 301 pour anciennes URLs disparues (signalées par GSC)
    # Évite les 404 dans l'index Google et transmet le jus SEO.
    # ------------------------------------------------------------------
    @app.route("/orchestre/")
    @app.route("/orchestre")
    def _redir_orchestre():
        return redirect(url_for("evenements"), code=301)

    @app.route("/concert/")
    @app.route("/concert")
    def _redir_concert():
        return redirect(url_for("evenements"), code=301)

    @app.route("/enfant/")
    @app.route("/enfant")
    def _redir_enfant():
        return redirect(url_for("spectacles_enfants"), code=301)

    @app.route("/atelier/")
    @app.route("/atelier")
    def _redir_atelier():
        return redirect(url_for("animations_enfants"), code=301)

    @app.route("/animations-anniversaire")
    def animations_anniversaire():
        shows = Show.query.filter(
            Show.approved.is_(True),
            or_(
                # Champ structuré (matching)
                Show.evenements.ilike('%Anniversaire enfant%'),
                Show.evenements.ilike('%Boum pour enfant%'),
                Show.evenements.ilike('%Kermesse%'),
                # Fallback texte libre
                Show.category.ilike('%anniversaire%'),
                Show.title.ilike('%anniversaire%'),
                Show.description.ilike('%anniversaire%'),
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc()).all()
        return render_template("animations_anniversaire.html", shows=shows, user=current_user())

    # ---------------------------
    # Recherche géolocalisée (optionnelle)
    # ---------------------------
    from math import radians, sin, cos, asin

    def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        R = 6371
        lat1, lon1, lat2, lon2 = map(radians, [lat1, lon1, lat2, lon2])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
        return 2 * R * asin(a ** 0.5)

    try:
        from geopy.geocoders import Nominatim  # type: ignore
    except Exception:  # pragma: no cover
        Nominatim = None  # type: ignore

    def geocode(addr: str) -> Tuple[Optional[float], Optional[float]]:
        if not Nominatim:
            return None, None
        geo = Nominatim(user_agent="artemisia")
        try:
            loc = geo.geocode(addr)
            if loc:
                return float(loc.latitude), float(loc.longitude)
        except Exception:
            pass
        return None, None

    @app.route("/search", methods=["GET"])
    @limite_pages_publiques("60 per minute; 1000 per hour")
    def search():
        q = request.args.get("q", "").strip()
        addr = request.args.get("address", "").strip()
        rad = request.args.get("radius", "20").strip()
        try:
            radius = float(rad)
        except Exception:
            radius = 20.0

        lat = request.args.get("lat")
        lng = request.args.get("lng")

        # 1) centre GPS
        if lat and lng:
            try:
                center = (float(lat), float(lng))
            except Exception:
                center = (None, None)
        else:
            center = geocode(addr)

        # 2) recherche textuelle — filtrer uniquement les approuvés
        base = Show.query.filter(Show.approved.is_(True))
        if q:
            like = f"%{q}%"
            base = base.filter(Show.title.ilike(like) | Show.description.ilike(like))

        # Limiter les résultats pour éviter de charger toute la DB en mémoire
        shows = base.limit(200).all()
        results = []

        # 3) filtrage par distance
        if center and center[0] and center[1]:
            c_lat, c_lng = center
            for s in shows:
                if getattr(s, "latitude", None) and getattr(s, "longitude", None):
                    d = distance_km(c_lat, c_lng, float(s.latitude), float(s.longitude))
                    if d <= radius:
                        results.append((s, round(d, 1)))
            results.sort(key=lambda x: x[1])
        else:
            results = [(s, None) for s in shows]

        return render_template("search.html", results=results, q=q, address=addr, radius=radius)

    @app.route("/abonnement-compagnie")
    def abonnement_compagnie():
        return render_template("abonnement_compagnie.html")

    @app.route("/abonnement-compagnie/secretariat")
    def secretariat_compagnie():
        from constants import ADMINISTRATION_FORMULES, ADMINISTRATION_PONCTUELLE
        return render_template("abonnement_compagnie.html", service="secretariat",
                               formules=ADMINISTRATION_FORMULES,
                               ponctuel=ADMINISTRATION_PONCTUELLE)

    @app.route("/abonnement-compagnie/appels-offres")
    def abonnement_appels_offres():
        return render_template("abonnement_compagnie.html", service="appels-offres")

    @app.route("/qui-sommes-nous")
    def about():
        return render_template("about.html")

    @app.route("/nos-services/organisateurs")
    def services_organisateurs():
        return render_template("about.html", audience="organisateurs")

    @app.route("/nos-services/compagnies")
    def services_compagnies():
        return render_template("about.html", audience="compagnies")

    @app.route("/soutenir")
    def soutenir():
        """Page de soutien : don libre via PayPal (association, sans contrepartie)."""
        # Bouton "Don" PayPal : on utilise un hosted_button_id pour ne PAS exposer
        # l'adresse e-mail du compte. L'identifiant se récupère dans PayPal
        # (Outils > Boutons PayPal > créer un bouton "Don").
        button_id = os.environ.get("PAYPAL_BUTTON_ID", "").strip()
        don_url = os.environ.get("PAYPAL_DON_URL", "").strip()
        if not don_url and button_id:
            don_url = f"https://www.paypal.com/donate/?hosted_button_id={button_id}"
        return render_template("soutenir.html", don_url=don_url)

    @app.route("/contact", methods=["GET", "POST"])
    def contact():
        from constants import ADMINISTRATION_FORMULES, ADMINISTRATION_PONCTUELLE
        sujet = request.args.get("sujet", "").strip()
        formule_code = request.args.get("formule", "").strip()
        formule = next((f for f in [*ADMINISTRATION_FORMULES, ADMINISTRATION_PONCTUELLE]
                        if f["code"] == formule_code), None)
        if formule_code and formule is None:
            abort(400)
        turnstile_site_key = current_app.config.get("TURNSTILE_SITE_KEY", "")
        if request.method == "POST":
            # Honeypot anti-bot : le champ "website" est caché aux humains ; s'il est rempli, c'est un bot
            if request.form.get("website", ""):
                flash("Votre message a bien été envoyé ! Nous vous répondrons rapidement.", "success")
                return render_template("contact.html", sujet=sujet, formule=formule, turnstile_site_key=turnstile_site_key)
            secret = current_app.config.get("TURNSTILE_SECRET_KEY", "")
            if secret and not _turnstile_verifie(secret, request.form.get("cf-turnstile-response", ""), request.remote_addr):
                flash("La vérification anti-robot a échoué. Merci de réessayer.", "danger")
                return render_template("contact.html", sujet=sujet, formule=formule, turnstile_site_key=turnstile_site_key)
            nom = request.form.get("nom", "").strip()
            email = request.form.get("email", "").strip()
            message = request.form.get("message", "").strip()
            destinataire = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
            # Une adresse invalide (ex. avec saut de ligne) ferait échouer l'envoi : on omet alors le Reply-To.
            reply_to = email if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) else None
            try:
                if hasattr(current_app, "mail") and current_app.mail and destinataire:
                    msg = MailMessage(
                        subject="Nouveau message de contact",
                        recipients=[destinataire],
                        reply_to=reply_to,
                        body=f"Nom: {nom}\nEmail: {email}\nMessage: {message}"
                    )
                    current_app.mail.send(msg)
                    flash("Votre message a bien été envoyé ! Nous vous répondrons rapidement.", "success")
                else:
                    flash("Erreur: le service mail n'est pas configuré.", "danger")
            except Exception as e:
                print("[MAIL] Erreur envoi contact:", e)
                flash(f"Erreur lors de l'envoi du message: {e}", "danger")
            return render_template("contact.html", sujet=sujet, formule=formule, turnstile_site_key=turnstile_site_key)
        return render_template("contact.html", sujet=sujet, formule=formule, turnstile_site_key=turnstile_site_key)

    @app.route("/adhesion", methods=["GET", "POST"])
    @login_required
    def adhesion():
        """Formulaire de demande d'adhésion à l'abonnement Appels d'offres (activation manuelle)."""
        user = current_user()
        if not user.is_admin and not Show.query.filter(
            Show.user_id == user.id,
            Show.approved.is_(True),
        ).first():
            flash("Pour demander un abonnement, vous devez d'abord avoir au moins un spectacle approuvé.", "warning")
            return redirect(url_for("company_dashboard"))

        adh_en_cours = None
        if not user.is_admin:
            adh_en_cours = (
                Adhesion.query
                .filter(Adhesion.user_id == user.id, Adhesion.statut.in_(["pending", "contacted"]))
                .order_by(Adhesion.created_at.desc())
                .first()
            )

        if request.method == "POST" and adh_en_cours:
            flash("Vous avez déjà une demande d'adhésion en cours. La facture vous sera envoyée par email.", "info")
            return redirect(url_for("adhesion"))

        if request.method == "POST":
            nom = (request.form.get("nom") or "").strip()[:200]
            telephone = (request.form.get("telephone") or "").strip()[:50]
            email = (request.form.get("email") or "").strip()[:255]
            message = (request.form.get("message") or "").strip()[:5000]
            formule = (request.form.get("formule") or "").strip()

            if not nom or not telephone or not email or formule not in FORMULES_ABONNEMENT:
                flash("Merci de renseigner votre nom, téléphone, email et de choisir une formule.", "warning")
                return render_template("adhesion.html", user=user, nom=nom, telephone=telephone, email=email, message=message, formule=formule)

            try:
                adh = Adhesion(
                    user_id=user.id if user else None,
                    nom=nom,
                    telephone=telephone,
                    email=email,
                    message=message or None,
                    formule_abonnement=formule,
                    statut="pending",
                )
                db.session.add(adh)
                db.session.commit()
            except Exception as e:
                db.session.rollback()
                current_app.logger.error(f"[ADHESION] Erreur enregistrement: {e}")
                flash("Une erreur est survenue, merci de réessayer ou de nous contacter directement.", "danger")
                return render_template("adhesion.html", user=user, nom=nom, telephone=telephone, email=email, message=message, formule=formule)

            try:
                if hasattr(current_app, "mail") and current_app.mail:
                    lien_admin = url_for("admin_adhesions", _external=True)
                    body = (
                        f"Nouvelle demande d'adhésion Appels d'offres\n"
                        f"---\n"
                        f"Nom: {nom}\n"
                        f"Téléphone: {telephone}\n"
                        f"Email: {email}\n"
                        f"Formule choisie: {FORMULES_ABONNEMENT[formule]['libelle']}\n"
                        f"Utilisateur connecté: {user.username if user else '(non connecté)'}\n"
                        f"Message:\n{message or '(aucun)'}\n"
                        f"---\n"
                        f"Tableau admin: {lien_admin}\n"
                    )
                    admin_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                    recipients = [admin_addr] if admin_addr else []
                    if not recipients:
                        current_app.logger.warning("[ADHESION] Aucun destinataire admin configuré, email non envoyé.")
                    else:
                        msg = MailMessage(
                            subject=f"[Adhésion AO] {nom}",
                            recipients=recipients,
                            body=body,
                        )
                        current_app.mail.send(msg)
                        current_app.logger.info(f"[ADHESION] ✓ Email notification envoyé à {recipients} pour {nom}")
            except Exception as e:
                current_app.logger.error(f"[ADHESION] Erreur mail admin: {e}")

            flash("Merci ! Votre demande a bien été enregistrée. Vous recevrez par email la facture avec les moyens de paiement.", "success")
            return redirect(url_for("adhesion"))

        prefill_email = user.email if user else ""
        prefill_nom = user.username if user else ""
        return render_template(
            "adhesion.html",
            user=user,
            nom=prefill_nom,
            telephone="",
            email=prefill_email,
            message="",
            adh_en_cours=adh_en_cours,
        )

    def _user_can_view_demandes_map(user):
        if not user:
            return False
        if user.is_admin or user.is_subscribed:
            return True

        from models.models import MODELE_PAYANT_DEBUT
        return user.created_at is not None and user.created_at < MODELE_PAYANT_DEBUT


    @app.route("/demandes-animation")
    def demandes_animation():
        from models.models import DemandeAnimation
        page = request.args.get('page', 1, type=int)
        per_page = 9
        categorie = request.args.get('categorie', '').strip()
        region = request.args.get('region', '').strip()
        departement = request.args.get('departement', '').strip()
        
        # Base de la requête - Filtrer les demandes privées ET non approuvées sur la page publique
        user = current_user()

        # Verrou admin : compte explicitement bloqué pour les appels d'offres
        if _user_offres_bloquees(user):
            flash(
                "L'accès aux appels d'offres n'est pas activé sur votre compte. "
                "Contactez-nous pour en savoir plus.",
                "warning",
            )
            return redirect(url_for("abonnement_compagnie"))

        if user and user.is_admin:
            # Admin voit toutes les demandes (sauf les privées)
            demandes_query = DemandeAnimation.query.filter(DemandeAnimation.is_private == False).order_by(DemandeAnimation.created_at.desc())
        else:
            # Public voit seulement les demandes approuvées et publiques
            demandes_query = DemandeAnimation.query.filter(
                DemandeAnimation.is_private == False,
                DemandeAnimation.approved == True
            ).order_by(DemandeAnimation.created_at.desc())
        
        if categorie:
            demandes_query = demandes_query.filter(DemandeAnimation.genre_recherche.ilike(f"%{categorie}%"))
        departement = _departement_actif(user, departement)
        if departement:
            demandes_query = demandes_query.filter(_demandes_departement_clause(departement))
        if region:
            # Compagnie qui reçoit le cadeau : ville masquée, recherche sur la région seule
            if _user_recoit_cadeau(user):
                demandes_query = demandes_query.filter(DemandeAnimation.region.ilike(f"%{region}%"))
            else:
                demandes_query = demandes_query.filter(or_(
                    DemandeAnimation.lieu_ville.ilike(f"%{region}%"),
                    DemandeAnimation.region.ilike(f"%{region}%"),
                ))
        
        total = demandes_query.count()
        demandes = demandes_query.offset((page-1)*per_page).limit(per_page).all()
        nb_pages = (total // per_page) + (1 if total % per_page > 0 else 0)
        
        # Pour le moteur de recherche : liste unique des catégories et régions existantes
        categories = [c[0] for c in db.session.query(DemandeAnimation.genre_recherche).distinct().all() if c[0]]
        regions = [r[0] for r in db.session.query(DemandeAnimation.lieu_ville).distinct().all() if r[0]]
        
        # Récupérer les spectacles "à la une" pour affichage
        spectacles_une = Show.query.filter(
            Show.approved.is_(True),
            Show.category.ilike('%Spectacle à la une%')
        ).order_by(Show.created_at.desc()).limit(8).all()
        
        # Vérifier si l'utilisateur a un spectacle approuvé
        has_show = False
        if user and user.is_admin:
            has_show = True
        elif user:
            has_show = Show.query.filter(Show.user_id == user.id, Show.approved.is_(True)).count() > 0
        
        from utils.offres import offered_ids, offer_view
        gifts = offered_ids(user)
        demandes = [offer_view(d, user, gifts) for d in demandes]
        if _user_recoit_cadeau(user):
            regions = [r[0] for r in db.session.query(DemandeAnimation.region).distinct().all() if r[0]]
        from utils.geo import region_choices, departement_choices, departements_par_region
        return render_template("demandes_animation.html", demandes=demandes, page=page, nb_pages=nb_pages, total=total, per_page=per_page, user=user, has_show=has_show, categories=categories, regions=regions, categorie=categorie, region=region, departement=departement, can_filter_dept=not _user_recoit_cadeau(user), region_choices=region_choices(), departement_choices=departement_choices(region), departements_par_region=departements_par_region(), spectacles_une=spectacles_une, can_view_demandes_map=_user_can_view_demandes_map(user))


    @app.route("/demandes-animation/carte")
    def demandes_animation_carte():
        from models.models import DemandeAnimation
        from utils.geo import coords_from_city, coords_from_cp, coords_from_dept

        user = current_user()
        categorie = request.args.get('categorie', '').strip()
        region = request.args.get('region', '').strip()

        # Verrou admin : compte explicitement bloqué pour les appels d'offres
        if _user_offres_bloquees(user):
            flash(
                "L'accès aux appels d'offres n'est pas activé sur votre compte. "
                "Contactez-nous pour en savoir plus.",
                "warning",
            )
            return redirect(url_for("abonnement_compagnie"))

        if not _user_can_view_demandes_map(user):
            flash(
                "La carte des appels d'offres est réservée aux abonnés et aux comptes "
                "inscrits avant le 12 septembre 2026.",
                "warning",
            )
            return redirect(url_for("demandes_animation"))

        if user and user.is_admin:
            demandes_query = DemandeAnimation.query.filter(DemandeAnimation.is_private == False).order_by(DemandeAnimation.created_at.desc())
        else:
            demandes_query = DemandeAnimation.query.filter(
                DemandeAnimation.is_private == False,
                DemandeAnimation.approved == True
            ).order_by(DemandeAnimation.created_at.desc())

        if categorie:
            demandes_query = demandes_query.filter(DemandeAnimation.genre_recherche.ilike(f"%{categorie}%"))
        if region:
            demandes_query = demandes_query.filter(or_(
                DemandeAnimation.lieu_ville.ilike(f"%{region}%"),
                DemandeAnimation.region.ilike(f"%{region}%"),
            ))

        demandes = demandes_query.all()

        markers = []
        skipped = 0
        for demande in demandes:
            ville = (demande.lieu_ville or "").strip()
            if "·" in ville:
                ville = ville.split("·", 1)[0].strip()

            coords = coords_from_city(
                ville,
                getattr(demande, "code_postal", None),
                getattr(demande, "departement", None),
            )
            if not coords:
                coords = coords_from_cp(getattr(demande, "code_postal", None))
            if not coords:
                coords = coords_from_dept(getattr(demande, "departement", None))
            if not coords:
                skipped += 1
                continue

            title = demande.structure or demande.intitule or "Demande d\'animation"
            popup_html = (
                f"<div style='min-width:220px'>"
                f"<div style='font-weight:700;font-size:1rem;margin-bottom:4px;'>{html.escape(title)}</div>"
                f"<div style='margin-bottom:4px;'>{html.escape(ville)}</div>"
            )
            if demande.region:
                popup_html += f"<div style='margin-bottom:4px;'>{html.escape(demande.region)}</div>"
            if demande.budget:
                popup_html += f"<div style='margin-bottom:4px;'>{html.escape(str(demande.budget))}</div>"
            if demande.jauge:
                popup_html += f"<div style='margin-bottom:4px;'>{html.escape(str(demande.jauge))} personnes</div>"
            popup_html += (
                f"<div style='margin-top:8px;'><a href='{url_for('demandes_animation', categorie=categorie, region=region)}' style='display:inline-block;background:#1976d2;color:#fff;text-decoration:none;padding:6px 10px;border-radius:8px;font-weight:600;'>Voir la liste</a></div>"
                f"</div>"
            )

            markers.append({
                "id": demande.id,
                "lat": coords[0],
                "lng": coords[1],
                "title": title,
                "city": ville,
                "region": demande.region or "",
                "budget": str(demande.budget or ""),
                "jauge": str(demande.jauge or ""),
                "genre": demande.genre_recherche or "",
                "popup_html": popup_html,
            })

        return render_template(
            "demandes_animation_carte.html",
            user=user,
            categorie=categorie,
            region=region,
            markers=markers,
            total_demandes=len(demandes),
            cartes_geocodees=len(markers),
            cartes_ignorees=skipped,
        )

    @app.route("/mes-appels-offres")
    @login_required
    def mes_appels_offres():
        """Page pour les utilisateurs connectés avec toutes les informations visibles"""
        from models.models import DemandeAnimation
        
        # Vérifier que l'utilisateur a un spectacle approuvé
        user = current_user()
        has_show = Show.query.filter(
            Show.user_id == user.id,
            Show.approved.is_(True)
        ).count() > 0
        
        if not has_show and not user.is_admin and not user.is_subscribed:
            flash("Vous devez avoir un spectacle approuvé ou un abonnement AO actif pour accéder aux appels d'offre.", "warning")
            return redirect(url_for("company_dashboard"))

        # Verrou admin : compte explicitement bloqué pour les appels d'offres
        if _user_offres_bloquees(user):
            flash(
                "L'accès aux appels d'offres n'est pas activé sur votre compte. "
                "Contactez-nous pour en savoir plus.",
                "warning",
            )
            return redirect(url_for("abonnement_compagnie"))
        
        page = request.args.get('page', 1, type=int)
        per_page = 12
        categorie = request.args.get('categorie', '').strip()
        region = request.args.get('region', '').strip()
        departement = request.args.get('departement', '').strip()
        
        # Les utilisateurs connectés voient les demandes publiques approuvées
        demandes_query = DemandeAnimation.query.filter(
            DemandeAnimation.is_private == False,
            DemandeAnimation.approved == True
        ).order_by(DemandeAnimation.created_at.desc())
        
        if categorie:
            demandes_query = demandes_query.filter(DemandeAnimation.genre_recherche.ilike(f"%{categorie}%"))
        departement = _departement_actif(user, departement)
        if departement:
            demandes_query = demandes_query.filter(_demandes_departement_clause(departement))
        if region:
            # Compagnie qui reçoit le cadeau : ville masquée, recherche sur la région seule
            if _user_recoit_cadeau(user):
                demandes_query = demandes_query.filter(DemandeAnimation.region.ilike(f"%{region}%"))
            else:
                demandes_query = demandes_query.filter(or_(
                    DemandeAnimation.lieu_ville.ilike(f"%{region}%"),
                    DemandeAnimation.region.ilike(f"%{region}%"),
                ))
        
        total = demandes_query.count()
        demandes = demandes_query.offset((page-1)*per_page).limit(per_page).all()
        nb_pages = (total // per_page) + (1 if total % per_page > 0 else 0)
        
        # Pour le moteur de recherche : liste unique des catégories et régions existantes
        categories = [c[0] for c in db.session.query(DemandeAnimation.genre_recherche).distinct().all() if c[0]]
        regions = [r[0] for r in db.session.query(DemandeAnimation.lieu_ville).distinct().all() if r[0]]
        
        from utils.offres import offered_ids, offer_view
        gifts = offered_ids(user)
        demandes = [offer_view(d, user, gifts) for d in demandes]
        if _user_recoit_cadeau(user):
            regions = [r[0] for r in db.session.query(DemandeAnimation.region).distinct().all() if r[0]]
        from utils.geo import region_choices, departement_choices, departements_par_region
        return render_template("mes_appels_offres.html", demandes=demandes, page=page, nb_pages=nb_pages, total=total, per_page=per_page, user=user, categories=categories, regions=regions, categorie=categorie, region=region, departement=departement, can_filter_dept=not _user_recoit_cadeau(user), region_choices=region_choices(), departement_choices=departement_choices(region), departements_par_region=departements_par_region())

    @app.route("/appels-offres/<int:demande_id>")
    @login_required
    def appel_offre_detail(demande_id):
        from models.models import AppelOffreEnvoi, DemandeAnimation
        from utils.offres import offered_ids, offer_view
        user = current_user()
        if _user_offres_bloquees(user):
            flash("L'accès aux appels d'offres n'est pas activé sur votre compte.", "warning")
            return redirect(url_for("abonnement_compagnie"))
        demande = DemandeAnimation.query.get_or_404(demande_id)
        delivery = AppelOffreEnvoi.query.filter_by(
            user_id=user.id, demande_id=demande.id,
        ).first()
        if not user.is_admin and not delivery and (demande.is_private or not demande.approved):
            abort(404)
        has_show = Show.query.filter_by(user_id=user.id, approved=True).first() is not None
        if not user.is_admin and not user.is_subscribed and not has_show and not delivery:
            flash("Un spectacle approuvé ou un abonnement AO est nécessaire.", "warning")
            return redirect(url_for("company_dashboard"))
        _record_offer_consultation(demande, user)
        return render_template(
            "appel_offre_detail.html",
            demande=offer_view(demande, user, offered_ids(user)), user=user,
        )

    @app.route("/appels-offres/<int:demande_id>/consultation", methods=["POST"])
    def appel_offre_consultation(demande_id):
        from models.models import DemandeAnimation
        user = current_user()
        if _user_offres_bloquees(user):
            abort(403)
        demande = DemandeAnimation.query.get_or_404(demande_id)
        if demande.is_private or not demande.approved:
            abort(404)
        if not _record_offer_consultation(demande, user):
            return jsonify(error="La consultation n'a pas pu être enregistrée."), 503
        return "", 204

    @app.route("/mes-demandes")
    @login_required
    def mes_demandes():
        """Page personnelle du demandeur : liste de SES demandes uniquement.
        Accessible à tout utilisateur connecté (organisateur ou compagnie qui aurait créé
        des demandes en étant connecté). Les demandes créées anonymement ne sont pas listées ici."""
        from models.models import DemandeAnimation
        user = current_user()
        demandes = (
            DemandeAnimation.query
            .filter(DemandeAnimation.user_id == user.id)
            .order_by(DemandeAnimation.created_at.desc())
            .all()
        )
        return render_template("mes_demandes.html", user=user, demandes=demandes)

    @app.route("/mon-appel-doffre/<token>")
    def mon_appel_offre(token):
        """Consultation de son propre appel d'offre via le lien reçu par e-mail (sans compte).
        Non indexable : le jeton donne accès aux coordonnées du demandeur."""
        from models.models import DemandeAnimation
        demande = DemandeAnimation.query.filter_by(access_token=token).first()
        if demande is None or not demande.approved or demande.is_private:
            abort(404)
        response = current_app.make_response(render_template("mon_appel_offre.html", demande=demande))
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["Cache-Control"] = "private, no-store"
        return response

    def _get_my_demande_or_403(demande_id):
        """Récupère une demande et vérifie que le user connecté en est propriétaire (ou admin)."""
        from models.models import DemandeAnimation
        d = DemandeAnimation.query.get_or_404(demande_id)
        u = current_user()
        if not u or (d.user_id != u.id and not u.is_admin):
            flash("⛔ Vous n'avez pas accès à cette demande.", "danger")
            return None
        return d

    @app.route("/mes-demandes/apercu/<int:demande_id>")
    @login_required
    def apercu_ma_demande(demande_id):
        """Aperçu détaillé d'une demande pour son propriétaire (même si non approuvée)."""
        demande = _get_my_demande_or_403(demande_id)
        if demande is None:
            return redirect(url_for("mes_demandes"))
        return render_template("apercu_ma_demande.html", demande=demande, user=current_user())

    @app.route("/mes-demandes/edit/<int:demande_id>", methods=["GET", "POST"])
    @login_required
    def edit_ma_demande(demande_id):
        """Édition d'une demande par son propriétaire (organisateur)."""
        demande = _get_my_demande_or_403(demande_id)
        if demande is None:
            return redirect(url_for("mes_demandes"))

        if request.method == "POST":
            # Une demande porte sur un seul secteur : spectacle OU animation
            if sector_of(request.form.getlist("specialites_recherchees")) == "mixte":
                flash(MSG_DEMANDE_MIXTE, "danger")
                return render_template(
                    "demande_animation.html",
                    demande=demande,
                    user=current_user(),
                    specialites_data=SPECIALITES,
                    evenements_data=EVENEMENTS,
                    lieux_data=LIEUX_ORGANISATEUR,
                    form_action=url_for("edit_ma_demande", demande_id=demande.id),
                ), 400
            demande.structure = request.form.get("structure", demande.structure)
            demande.telephone = request.form.get("telephone", demande.telephone)
            demande.lieu_ville = fix_mojibake(request.form.get("lieu_ville", demande.lieu_ville))
            demande.nom = request.form.get("nom", demande.nom)
            demande.civilite = request.form.get("civilite", demande.civilite) or None
            demande.date_debut = request.form.get("date_debut", demande.date_debut) or None
            demande.date_fin = request.form.get("date_fin", demande.date_fin) or None
            _new_debut = request.form.get("date_debut", "").strip()
            _new_fin = request.form.get("date_fin", "").strip()
            if _new_debut:
                from datetime import datetime as _dt3
                try:
                    d1 = _dt3.strptime(_new_debut, "%Y-%m-%d").strftime("%d/%m/%Y")
                    if _new_fin and _new_fin != _new_debut:
                        d2 = _dt3.strptime(_new_fin, "%Y-%m-%d").strftime("%d/%m/%Y")
                        demande.dates_horaires = f"Du {d1} au {d2}"
                    else:
                        demande.dates_horaires = d1
                except ValueError:
                    demande.dates_horaires = request.form.get("dates_horaires", demande.dates_horaires)
            else:
                demande.dates_horaires = request.form.get("dates_horaires", demande.dates_horaires)
            demande.type_espace = request.form.get("type_espace", demande.type_espace)
            demande.type_evenement = request.form.get("type_evenement", demande.type_evenement)
            demande.genre_recherche = request.form.get("genre_recherche", demande.genre_recherche)
            demande.age_range = request.form.get("age_range", demande.age_range)
            demande.jauge = request.form.get("jauge", demande.jauge)
            demande.budget = request.form.get("budget", demande.budget)
            demande.intitule = request.form.get("intitule", demande.intitule)
            demande.contraintes = request.form.get("contraintes", demande.contraintes)
            demande.accessibilite = request.form.get("accessibilite", demande.accessibilite)
            demande.contact_email = request.form.get("contact_email", demande.contact_email)
            demande.code_postal = request.form.get("code_postal", demande.code_postal)
            demande.region = fix_mojibake(request.form.get("region", demande.region))
            demande.departement = fix_mojibake(request.form.get("departement", demande.departement))
            demande.specialites_recherchees = ",".join(request.form.getlist("specialites_recherchees")) or demande.specialites_recherchees
            demande.evenements_contexte = ",".join(request.form.getlist("evenements_contexte")) or demande.evenements_contexte
            demande.lieux_souhaites = ",".join(request.form.getlist("lieux_souhaites")) or demande.lieux_souhaites
            _new_pc = ",".join(request.form.getlist("public_categories"))
            _new_pso = ",".join(request.form.getlist("public_sous_options"))
            demande.public_categories = _new_pc if _new_pc else demande.public_categories
            demande.public_sous_options = _new_pso if _new_pso else demande.public_sous_options
            demande.portee_nationale = request.form.get("portee_nationale", "1") == "1"
            # is_private réservé à l'admin (l'organisateur ne peut pas cacher sa demande à l'admin)
            # approved reste géré par l'admin uniquement
            db.session.commit()
            flash("✅ Votre demande a été modifiée.", "success")
            return redirect(url_for("mes_demandes"))

        return render_template(
            "demande_animation.html",
            demande=demande,
            user=current_user(),
            specialites_data=SPECIALITES,
            evenements_data=EVENEMENTS,
            lieux_data=LIEUX_ORGANISATEUR,
            form_action=url_for("edit_ma_demande", demande_id=demande.id),
        )

    @app.route("/mes-demandes/duplicate/<int:demande_id>", methods=["POST"])
    @login_required
    def duplicate_ma_demande(demande_id):
        """Duplique une demande existante (propriétaire uniquement). La copie est
        créée en brouillon (approved=False) pour que le propriétaire puisse la modifier."""
        from models.models import DemandeAnimation
        src = _get_my_demande_or_403(demande_id)
        if src is None:
            return redirect(url_for("mes_demandes"))

        u = current_user()
        copy = DemandeAnimation(
            auto_datetime=datetime.utcnow().strftime("%Y-%m-%dT%H:%M"),
            structure=src.structure,
            telephone=src.telephone,
            lieu_ville=src.lieu_ville,
            code_postal=src.code_postal,
            region=src.region,
            departement=src.departement,
            nom=src.nom,
            civilite=src.civilite,
            dates_horaires=src.dates_horaires,
            date_debut=src.date_debut,
            date_fin=src.date_fin,
            type_espace=src.type_espace,
            type_evenement=src.type_evenement,
            genre_recherche=src.genre_recherche,
            age_range=src.age_range,
            jauge=src.jauge,
            budget=src.budget,
            contraintes=src.contraintes,
            accessibilite=src.accessibilite,
            contact_email=src.contact_email,
            intitule=(src.intitule or "") + " (copie)",
            specialites_recherchees=src.specialites_recherchees,
            evenements_contexte=src.evenements_contexte,
            lieux_souhaites=src.lieux_souhaites,
            public_categories=src.public_categories,
            public_sous_options=src.public_sous_options,
            portee_nationale=src.portee_nationale,
            is_private=False,
            approved=False,
            user_id=u.id,
        )
        db.session.add(copy)
        db.session.commit()
        flash(f"📋 Demande dupliquée (#{copy.id}). Modifiez-la avant qu'elle soit republiée.", "success")
        return redirect(url_for("edit_ma_demande", demande_id=copy.id, dup=1))

    @app.route("/mes-demandes/delete/<int:demande_id>", methods=["POST"])
    @login_required
    def delete_ma_demande(demande_id):
        """Supprime une demande dont le user connecté est propriétaire (ou admin)."""
        demande = _get_my_demande_or_403(demande_id)
        if demande is None:
            return redirect(url_for("mes_demandes"))
        _id = demande.id
        db.session.delete(demande)
        db.session.commit()
        flash(f"🗑️ Demande #{_id} supprimée.", "success")
        return redirect(url_for("mes_demandes"))

    @app.route("/test-demandes")
    def test_demandes():
        return render_template("test_demandes.html")

    @app.route("/demandes-animation/delete/<int:demande_id>", methods=["POST"])
    @login_required
    @admin_required
    def delete_demande_animation(demande_id):
        from models.models import DemandeAnimation
        demande = DemandeAnimation.query.get_or_404(demande_id)
        db.session.delete(demande)
        db.session.commit()
        flash("Appel d'offre supprimé.", "success")
        return redirect(url_for("admin_demandes_animation"))

    @app.route("/demandes-animation/edit/<int:demande_id>", methods=["GET", "POST"])
    @login_required
    @admin_required
    def edit_demande_animation(demande_id):
        from models.models import DemandeAnimation
        demande = DemandeAnimation.query.get_or_404(demande_id)
        if request.method == "POST":
            demande.structure = request.form.get("structure", demande.structure)
            demande.telephone = request.form.get("telephone", demande.telephone)
            demande.lieu_ville = request.form.get("lieu_ville", demande.lieu_ville)
            demande.nom = request.form.get("nom", demande.nom)
            demande.civilite = request.form.get("civilite", demande.civilite) or None
            demande.date_debut = request.form.get("date_debut", demande.date_debut) or None
            demande.date_fin = request.form.get("date_fin", demande.date_fin) or None
            # Auto-reconstruire dates_horaires si les dates sont renseignées
            _new_debut = request.form.get("date_debut", "").strip()
            _new_fin = request.form.get("date_fin", "").strip()
            if _new_debut:
                from datetime import datetime as _dt3
                try:
                    d1 = _dt3.strptime(_new_debut, "%Y-%m-%d").strftime("%d/%m/%Y")
                    if _new_fin and _new_fin != _new_debut:
                        d2 = _dt3.strptime(_new_fin, "%Y-%m-%d").strftime("%d/%m/%Y")
                        demande.dates_horaires = f"Du {d1} au {d2}"
                    else:
                        demande.dates_horaires = d1
                except ValueError:
                    demande.dates_horaires = request.form.get("dates_horaires", demande.dates_horaires)
            else:
                demande.dates_horaires = request.form.get("dates_horaires", demande.dates_horaires)
            demande.type_espace = request.form.get("type_espace", demande.type_espace)
            demande.type_evenement = request.form.get("type_evenement", demande.type_evenement)
            demande.genre_recherche = request.form.get("genre_recherche", demande.genre_recherche)
            demande.age_range = request.form.get("age_range", demande.age_range)
            demande.jauge = request.form.get("jauge", demande.jauge)
            demande.budget = request.form.get("budget", demande.budget)
            demande.intitule = request.form.get("intitule", demande.intitule)
            demande.contraintes = request.form.get("contraintes", demande.contraintes)
            demande.accessibilite = request.form.get("accessibilite", demande.accessibilite)
            demande.contact_email = request.form.get("contact_email", demande.contact_email)
            demande.code_postal = request.form.get("code_postal", demande.code_postal)
            demande.region = request.form.get("region", demande.region)
            demande.departement = request.form.get("departement", demande.departement)
            demande.specialites_recherchees = ",".join(request.form.getlist("specialites_recherchees")) or demande.specialites_recherchees
            demande.evenements_contexte = ",".join(request.form.getlist("evenements_contexte")) or demande.evenements_contexte
            demande.lieux_souhaites = ",".join(request.form.getlist("lieux_souhaites")) or demande.lieux_souhaites
            _new_pc = ",".join(request.form.getlist("public_categories"))
            _new_pso = ",".join(request.form.getlist("public_sous_options"))
            demande.public_categories = _new_pc if _new_pc else demande.public_categories
            demande.public_sous_options = _new_pso if _new_pso else demande.public_sous_options
            demande.portee_nationale = request.form.get("portee_nationale", "1") == "1"
            demande.is_private = request.form.get("is_private") == "on"
            db.session.commit()
            flash("✅ Demande modifiée avec succès !", "success")
            return redirect(url_for("admin_demandes_animation"))
        return render_template("demande_animation.html", demande=demande, user=current_user(),
                               specialites_data=SPECIALITES, evenements_data=EVENEMENTS, lieux_data=LIEUX_ORGANISATEUR)

    @app.route("/admin/approve-demande/<int:demande_id>")
    @login_required
    @admin_required
    def approve_demande_animation(demande_id):
        """Approuver et publier un appel d'offre.

        Param query `notify` :
          - 'auteur' (defaut) : envoie l'email de confirmation à l'auteur + BCC admin
          - 'admin'           : envoie une notif uniquement à l'admin (auteur non contacte)
        """
        from models.models import DemandeAnimation
        demande = DemandeAnimation.query.get_or_404(demande_id)
        notify = (request.args.get("notify") or "auteur").lower()
        if notify not in ("auteur", "admin"):
            notify = "auteur"

        # Vérifier si déjà approuvé
        if demande.approved:
            flash("⚠️ Cette demande est déjà publiée.", "warning")
            return redirect(url_for("admin_demandes_animation"))

        # Approuver la demande
        demande.approved = True
        demande.ensure_access_token()
        db.session.commit()

        admin_email = "laureline@spectacleanimation.fr"

        # Notification admin seule (aucun email à l'auteur)
        if notify == "admin":
            try:
                body_admin = (
                    f"Demande #{demande.id} approuvée (mode silencieux, auteur non notifié).\n\n"
                    f"Intitulé   : {demande.intitule or demande.genre_recherche}\n"
                    f"Structure : {demande.structure or '-'}\n"
                    f"Contact   : {demande.nom or '-'} <{demande.contact_email or '-'}>\n"
                    f"Lieu      : {demande.lieu_ville or '-'} ({demande.code_postal or '-'})\n"
                    f"Date(s)   : {demande.dates_horaires or '-'}\n"
                )
                msg = MailMessage(  # type: ignore[misc]
                    subject=f"[Silencieux] Demande approuvée #{demande.id} - {demande.lieu_ville or ''}",
                    recipients=[admin_email],
                )
                msg.body = body_admin  # type: ignore[assignment]
                current_app.mail.send(msg)  # type: ignore[attr-defined]
                flash("✅ Demande approuvée (auteur NON notifié, notif admin envoyée).", "success")
            except Exception as e:
                current_app.logger.error(f"[MAIL] ✗ Notif admin (silencieux) : {e}")
                flash("✅ Demande approuvée. ⚠️ Échec envoi notif admin.", "warning")
            return redirect(url_for("admin_demandes_animation"))

        # Sinon (notify == 'auteur') : email de confirmation à l'auteur
        try:
            body_html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; }}
        .logo {{ text-align: center; margin: 20px 0; }}
        .logo img {{ max-width: 200px; height: auto; }}
        .content {{ padding: 20px; background-color: #f9f9f9; border-radius: 8px; }}
        h2 {{ color: #1b2a4e; margin-top: 0; }}
        .success-box {{ background: linear-gradient(135deg, #28a745 0%, #34ce57 100%); color: white; padding: 20px; border-radius: 8px; margin: 20px 0; text-align: center; }}
        .success-box h3 {{ margin-top: 0; color: white; }}
        .info-box {{ background-color: #e3f2fd; padding: 15px; border-radius: 8px; margin: 15px 0; }}
        .footer {{ text-align: center; margin-top: 20px; color: #666; font-size: 0.9em; }}
        .btn {{ display: inline-block; padding: 12px 24px; background-color: #1976d2; color: white; text-decoration: none; border-radius: 5px; margin: 10px 0; }}
    </style>
</head>
<body>
    <div class="logo">
        <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment Vôtre">
    </div>
    <div class="content">
        <div class="success-box">
            <h3>Votre appel d'offre est maintenant en ligne !</h3>
        </div>

        <h2>Félicitations !</h2>
        <p>Bonjour,</p>
        <p>Votre appel d'offre <strong>"{demande.intitule or demande.genre_recherche}"</strong> a été validé et est maintenant visible sur notre site.</p>

        <div class="info-box">
            <p><strong>Votre demande :</strong></p>
            <p><strong>Genre recherché :</strong> {demande.genre_recherche}<br>
            <strong>Spécialités :</strong> {demande.specialites_recherchees.replace(',', ', ') if demande.specialites_recherchees else 'Non précisées'}<br>
            <strong>Lieu :</strong> {demande.lieu_ville}<br>
            <strong>Date(s) :</strong> {demande.dates_horaires}</p>
        </div>

        <p style="text-align: center;">
            <a href="https://www.spectacleanimation.fr/mon-appel-doffre/{demande.access_token}" class="btn" style="display:inline-block;padding:14px 28px;background:#1b5e20;color:white;text-decoration:none;border-radius:8px;font-weight:700;font-size:1rem;">Voir mon appel d'offre publié</a>
        </p>

        <p>Les compagnies de spectacle correspondant à votre recherche vont pouvoir consulter votre demande et vous contacter directement à l'adresse <strong>{demande.contact_email}</strong>.</p>
        <p>Conservez ce lien : il vous permet de retrouver votre appel d'offre à tout moment, sans compte.</p>

        <div class="footer">
            <p><strong>L'équipe Spectacle'ment Vôtre</strong><br>
            laureline@spectacleanimation.fr</p>
        </div>
    </div>
</body>
</html>
"""
            msg = MailMessage(
                subject=f"Votre appel d'offre est en ligne - {demande.genre_recherche} à {demande.lieu_ville}",
                recipients=[demande.contact_email]
            )
            msg.html = body_html
            
            # Ajouter l'admin en copie cachée pour suivi
            if demande.contact_email != admin_email:  # Éviter duplication
                msg.bcc = [admin_email]
            
            current_app.mail.send(msg)
            print(f"[DEBUG] ✅ Email de confirmation envoyé à {demande.contact_email} (copie admin: {admin_email})")
            flash(f"✅ Appel d'offre approuvé et publié ! Email de confirmation envoyé à {demande.contact_email}", "success")
        except Exception as e:
            print(f"[MAIL] ❌ Erreur envoi email de confirmation : {e}")
            flash(f"✅ Appel d'offre approuvé et publié ! ⚠️ Erreur lors de l'envoi de l'email de confirmation.", "warning")
        
        return redirect(url_for("admin_demandes_animation"))

    @app.route("/admin/demandes-animation")
    @login_required
    @admin_required
    def admin_demandes_animation():
        """Page admin pour gérer toutes les demandes d'animation (publiques et privées)"""
        from models.models import DemandeAnimation
        page = request.args.get('page', 1, type=int)
        per_page = 15
        categorie = request.args.get('categorie', '').strip()
        region = request.args.get('region', '').strip()
        filtre = request.args.get('filtre', '').strip()  # 'privees', 'publiques', ou '' (toutes)
        
        # Demandes EN ATTENTE de validation (approved=False, is_private=False)
        pending = DemandeAnimation.query.filter(
            DemandeAnimation.is_private.is_(False),
            DemandeAnimation.approved.is_(False)
        ).order_by(DemandeAnimation.created_at.desc()).all()
        
        # Base de la requête - l'admin voit TOUTES les demandes
        demandes_query = DemandeAnimation.query.order_by(DemandeAnimation.created_at.desc())
        
        # Filtrer par type (privé/public)
        if filtre == 'privees':
            demandes_query = demandes_query.filter(DemandeAnimation.is_private.is_(True))
        elif filtre == 'publiques':
            demandes_query = demandes_query.filter(DemandeAnimation.is_private.is_(False))
        
        if categorie:
            demandes_query = demandes_query.filter(DemandeAnimation.genre_recherche.ilike(f"%{categorie}%"))
        if region:
            demandes_query = demandes_query.filter(DemandeAnimation.lieu_ville.ilike(f"%{region}%"))
        
        total = demandes_query.count()
        demandes = demandes_query.offset((page-1)*per_page).limit(per_page).all()
        nb_pages = (total // per_page) + (1 if total % per_page > 0 else 0)
        
        # Compter les demandes privées et publiques
        nb_privees = DemandeAnimation.query.filter(DemandeAnimation.is_private.is_(True)).count()
        nb_publiques = DemandeAnimation.query.filter(DemandeAnimation.is_private.is_(False)).count()
        nb_en_attente = len(pending)
        
        return render_template(
            "admin_demandes_animation.html", 
            pending=pending,
            demandes=demandes, 
            page=page, 
            nb_pages=nb_pages, 
            total=total, 
            per_page=per_page,
            nb_privees=nb_privees,
            nb_publiques=nb_publiques,
            nb_en_attente=nb_en_attente,
            filtre=filtre,
            categorie=categorie,
            region=region,
            user=current_user()
        )

    @app.route("/admin/demande-animation/new", methods=["GET", "POST"])
    @login_required
    @admin_required
    def admin_create_demande_animation():
        """Créer une demande d'animation privée (admin uniquement)"""
        from models.models import DemandeAnimation
        from datetime import datetime
        
        if request.method == "POST":
            structure = request.form.get("structure", "").strip()
            telephone = request.form.get("telephone", "").strip()
            lieu_ville = fix_mojibake(request.form.get("lieu_ville", "").strip()).split("·")[0].strip()
            code_postal = request.form.get("code_postal", "").strip()
            region = fix_mojibake(request.form.get("region", "").strip())
            departement = fix_mojibake(request.form.get("departement", "").strip())
            nom = request.form.get("nom", "").strip()
            date_debut = request.form.get("date_debut", "").strip()
            date_fin = request.form.get("date_fin", "").strip()
            dates_horaires = request.form.get("dates_horaires", "").strip()
            # Auto-construire dates_horaires à partir des sélecteurs de date si remplis
            if date_debut:
                from datetime import datetime as _dt2
                try:
                    d1 = _dt2.strptime(date_debut, "%Y-%m-%d").strftime("%d/%m/%Y")
                    if date_fin and date_fin != date_debut:
                        d2 = _dt2.strptime(date_fin, "%Y-%m-%d").strftime("%d/%m/%Y")
                        dates_horaires = f"Du {d1} au {d2}"
                    else:
                        dates_horaires = d1
                except ValueError:
                    pass
            type_espace = request.form.get("type_espace", "").strip()
            type_evenement = request.form.get("type_evenement", "").strip()
            autre_evenement = request.form.get("autre_evenement", "").strip()
            
            # Si "Autre" est sélectionné pour le type d'événement
            if type_evenement == "Autre" and autre_evenement:
                type_evenement = autre_evenement
            
            genre_recherche = request.form.get("genre_recherche", "").strip()
            age_range = request.form.get("age_range", "").strip()
            jauge = request.form.get("jauge", "").strip()
            budget = request.form.get("budget", "").strip()
            intitule = request.form.get("intitule", "").strip()
            contraintes = request.form.get("contraintes", "").strip()
            accessibilite = request.form.get("accessibilite", "").strip()
            contact_email = request.form.get("contact_email", "").strip()
            is_private = request.form.get("is_private") == "on"
            send_emails = request.form.get("send_emails") == "on"
            publish_immediately = request.form.get("publish_immediately") == "on"

            # Matching fields (accordions)
            specialites_recherchees = ",".join(request.form.getlist("specialites_recherchees"))
            evenements_contexte = ",".join(request.form.getlist("evenements_contexte"))
            lieux_souhaites = ",".join(request.form.getlist("lieux_souhaites"))

            # Public Cible v2
            public_categories = ",".join(request.form.getlist("public_categories"))
            public_sous_options = ",".join(request.form.getlist("public_sous_options"))

            # Portée géographique
            portee_nationale = request.form.get("portee_nationale", "1") == "1"

            # Validation basique - TELEPHONE est optionnel ! age_range remplacé par public_categories (Public Cible v2)
            if not all([structure, lieu_ville, nom, dates_horaires, 
                       genre_recherche, jauge, budget, contact_email]):
                flash("Veuillez remplir tous les champs obligatoires.", "danger")
                return render_template("admin_create_demande.html", user=current_user(),
                                       specialites_data=SPECIALITES, evenements_data=EVENEMENTS, lieux_data=LIEUX_ORGANISATEUR), 400

            # Créer la demande
            demande = DemandeAnimation(
                auto_datetime=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                structure=structure,
                telephone=telephone,
                lieu_ville=lieu_ville,
                code_postal=code_postal,
                region=region,
                departement=departement or None,
                nom=nom,
                civilite=request.form.get("civilite", "").strip() or None,
                dates_horaires=dates_horaires,
                date_debut=date_debut or None,
                date_fin=date_fin or None,
                type_espace=type_espace,
                type_evenement=type_evenement,
                genre_recherche=genre_recherche,
                age_range=age_range,
                jauge=jauge,
                budget=budget,
                intitule=intitule,
                contraintes=contraintes,
                accessibilite=accessibilite,
                contact_email=contact_email,
                specialites_recherchees=specialites_recherchees,
                evenements_contexte=evenements_contexte,
                lieux_souhaites=lieux_souhaites,
                public_categories=public_categories or None,
                public_sous_options=public_sous_options or None,
                portee_nationale=portee_nationale,
                is_private=is_private,
                approved=publish_immediately  # Approuvé seulement si demandé
            )
            db.session.add(demande)
            db.session.commit()

            # Envoyer un email récapitulatif à l'admin à chaque création
            admin_email = current_user().email if current_user() and current_user().email else None
            if admin_email and getattr(current_app, "mail", None):
                try:
                    body_html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; }}
        .logo {{ text-align: center; margin: 20px 0; }}
        .logo img {{ max-width: 200px; height: auto; }}
        .content {{ padding: 20px; background-color: #f9f9f9; border-radius: 8px; }}
        h2 {{ color: #1b2a4e; margin-top: 0; }}
        .create-notice {{ background: linear-gradient(135deg, #4caf50 0%, #66bb6a 100%); color: white; padding: 15px; border-radius: 8px; margin: 20px 0; text-align: center; font-weight: bold; }}
        .info-box {{ background-color: #e3f2fd; padding: 15px; border-radius: 8px; margin: 15px 0; }}
        .info-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 15px 0; }}
        .info-item {{ background-color: rgba(255,255,255,0.9); padding: 10px; border-radius: 5px; border-left: 3px solid #1976d2; }}
        .status-box {{ background-color: #fff3cd; padding: 15px; border-radius: 8px; margin: 15px 0; border-left: 4px solid #ff9800; }}
        .footer {{ text-align: center; margin-top: 20px; color: #666; font-size: 0.9em; }}
    </style>
</head>
<body>
    <div class="logo">
        <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment Vôtre">
    </div>
    <div class="content">
        <div class="create-notice">
            NOUVEL APPEL D'OFFRE CRÉÉ
        </div>
        <p style="font-size:0.95em; color:#444; margin:0 0 16px 0;"><strong>Appel d'offre créé :</strong> {demande.intitule or demande.genre_recherche}</p>

        <div class="info-box">
            <p><strong>Informations de l'appel d'offre :</strong></p>
            <div class="info-grid">
                <div class="info-item">
                    <strong>Structure :</strong> {demande.structure}
                </div>
                <div class="info-item">
                    <strong>Contact :</strong> {demande.nom}
                </div>
                <div class="info-item">
                    <strong>Lieu :</strong> {demande.lieu_ville}
                </div>
                <div class="info-item">
                    <strong>Date(s) :</strong> {demande.dates_horaires}
                </div>
                <div class="info-item">
                    <strong>Genre :</strong> {demande.genre_recherche}
                </div>
                <div class="info-item">
                    <strong>Jauge :</strong> {demande.jauge}
                </div>
                <div class="info-item">
                    <strong>Budget :</strong> {demande.budget}
                </div>
                <div class="info-item">
                    <strong>Public :</strong> {_format_age_label(demande.age_range)}
                </div>
            </div>
            <p><strong>Type d'espace :</strong> {demande.type_espace}</p>
            <p><strong>Intitulé :</strong> {demande.intitule or 'Non précisé'}</p>
            <p><strong>Accessibilité :</strong> {demande.accessibilite or 'Non précisée'}</p>
            <p><strong>Contraintes :</strong> {demande.contraintes or 'Aucune'}</p>
            <p><strong>Email :</strong> {demande.contact_email}</p>
            <p><strong>Téléphone :</strong> {demande.telephone}</p>
        </div>

        <div class="status-box">
            <p><strong>Statut :</strong> {'BROUILLON PRIVÉ (non publié)' if is_private else 'PUBLIC'}</p>
            <p><strong>Validation :</strong> {'APPROUVÉ (publié immédiatement)' if publish_immediately else 'EN ATTENTE (nécessite validation)'}</p>
            <p><strong>Emails compagnies :</strong> {'OUI (redirection vers sélection)' if send_emails else 'NON'}</p>
        </div>

        <div class="footer">
            <p><strong>L'équipe Spectacle'ment Vôtre</strong><br>
            Notification automatique de création</p>
        </div>
    </div>
</body>
</html>
"""
                    status_text = "Brouillon privé" if is_private else ("Publié" if publish_immediately else "En attente")
                    msg = MailMessage(
                        subject=f"Nouvel appel d'offre créé ({status_text}) : {demande.genre_recherche} à {demande.lieu_ville}",
                        recipients=[admin_email]
                    )
                    msg.html = body_html
                    current_app.mail.send(msg)
                    print(f"[CREATE] ✅ Email de notification envoyé à {admin_email}")
                except Exception as e:
                    print(f"[CREATE] ❌ Erreur envoi email : {e}")

            # Si brouillon privé
            if is_private:
                flash("🔒 Brouillon privé créé ! Non publié sur le site.", "success")
                return redirect(url_for("demandes_animation"))
            
            # Si publication immédiate
            if publish_immediately:
                # Si envoi d'emails souhaité, rediriger vers la page d'envoi
                if send_emails:
                    flash("✅ Carte créée et publiée ! Sélectionnez les catégories et régions pour l'envoi.", "success")
                    return redirect(url_for("envoyer_demande_animation", demande_id=demande.id))
                else:
                    flash("✅ Appel d'offre publié sur le site (aucun email envoyé).", "success")
            else:
                flash("⏳ Appel d'offre créé ! En attente de validation avant publication.", "info")
            
            return redirect(url_for("demandes_animation"))

        return render_template("admin_create_demande.html", user=current_user(),
                               specialites_data=SPECIALITES, evenements_data=EVENEMENTS, lieux_data=LIEUX_ORGANISATEUR)

    @app.route("/admin/envoyer-demande/<int:demande_id>", methods=["GET", "POST"])
    @login_required
    @admin_required
    def envoyer_demande_animation(demande_id):
        """Interface pour envoyer une demande d'animation aux utilisateurs par catégorie"""
        from models.models import DemandeAnimation
        demande = DemandeAnimation.query.get_or_404(demande_id)
        
        if request.method == "POST":
            print(f"[DEBUG] POST reçu pour demande_id={demande_id}")
            action = request.form.get("action", "preview")
            print(f"[DEBUG] Action: {action}")
            from utils.offres import gift_selected
            try:
                gift_user_ids = {int(uid) for uid in request.form.getlist("gift_user_ids")}
            except ValueError:
                flash("Choix de cadeau invalide.", "danger")
                return redirect(request.url)
            
            # === ACTION send_matched_recap_only : envoie UNIQUEMENT le récap à l'organisateur ===
            # Réutilise les compagnies cochées dans la liste auto-matching, sans envoyer aux artistes
            if action == "send_matched_recap_only":
                matched_ids = request.form.getlist("matched_show_ids")
                print(f"[DEBUG] send_matched_recap_only : {len(matched_ids)} shows cochés")
                if not matched_ids:
                    flash("Veuillez cocher au moins une compagnie pour le récap.", "warning")
                    return redirect(request.url)
                try:
                    show_ids = [int(sid) for sid in matched_ids]
                except ValueError:
                    flash("IDs invalides.", "danger")
                    return redirect(request.url)
                shows_recap = Show.query.filter(Show.id.in_(show_ids), Show.approved.is_(True)).all()
                if not shows_recap:
                    flash("Aucune fiche valide trouvée.", "warning")
                    return redirect(url_for("admin_demandes_animation"))
                admin_connecte_email = current_user().email if current_user() else None
                ok, err_msg = _send_recap_to_organisateur(demande, shows_recap, admin_email_extra=admin_connecte_email)
                if ok:
                    copie_admin = f" (copie à {admin_connecte_email})" if admin_connecte_email else ""
                    flash(f"📧 Récap envoyé à l'organisateur ({demande.contact_email}) avec {len(shows_recap)} fiche(s){copie_admin}. Aucun mail aux artistes.", "success")
                else:
                    flash(f"❌ Échec envoi récap : {err_msg or 'voir les logs.'}", "danger")
                return redirect(url_for("admin_demandes_animation"))
            
            # === ACTION send_matched : envoi direct aux shows sélectionnés par auto-matching ===
            if action == "send_matched":
                matched_ids = request.form.getlist("matched_show_ids")
                print(f"[DEBUG] Envoi auto-matching : {len(matched_ids)} shows sélectionnés: {matched_ids}")
                if not matched_ids:
                    flash("Veuillez sélectionner au moins une compagnie.", "warning")
                    return redirect(request.url)
                
                # Charger les shows par ID
                try:
                    show_ids = [int(sid) for sid in matched_ids]
                except ValueError:
                    flash("IDs invalides.", "danger")
                    return redirect(request.url)
                
                shows = Show.query.filter(Show.id.in_(show_ids), Show.approved.is_(True)).all()
                print(f"[DEBUG] {len(shows)} shows chargés pour envoi")
                
                # Vérifier si mail est configuré
                if not getattr(current_app, "mail", None):
                    flash("❌ Erreur : le service email n'est pas configuré.", "danger")
                    return redirect(url_for("admin_demandes_animation"))
                
                emails_sent = set()

                # Préparer tous les messages avant tout envoi (lecture seule)
                pending = []
                for show in shows:
                    email = show.contact_email
                    if not email and show.user:
                        email = show.user.email if hasattr(show.user, 'email') else None
                    if email and email not in emails_sent:
                        emails_sent.add(email)
                        recipient_user = getattr(show, "user", None)
                        gift = gift_selected(recipient_user, gift_user_ids)
                        pending.append({
                            "email": email,
                            "show": show,
                            "user": recipient_user,
                            "gift": gift,
                            "body_html": _build_appel_offre_email(demande, show, gift=gift),
                        })

                if not pending:
                    flash("⚠️ Aucun email à envoyer.", "warning")
                    return redirect(url_for("admin_demandes_animation"))

                jobs = [
                    {
                        "email": item["email"],
                        "user_id": item["user"].id if item["user"] else None,
                        "show_id": item["show"].id,
                        "title": item["show"].title,
                        "gift": item["gift"],
                        "subject": _appel_offre_subject(demande, item["user"], gift=item["gift"]),
                        "body_html": item["body_html"],
                    }
                    for item in pending
                ]
                admin_email = current_user().email if current_user() and current_user().email else None
                if not admin_email:
                    admin_email = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                copie = {"show_id": shows[0].id, "gift": gift_selected(shows[0].user, gift_user_ids)} if shows else None
                recap = functools.partial(_recap_appel_offre, admin_email=admin_email, copie=copie)

                if _lancer_envoi_arriere_plan(current_app._get_current_object(), f"appel-{demande.id}",
                                              demande.id, jobs, recap, request.host_url):
                    minutes = max(1, round(len(jobs) * _SEND_PACE_SECONDS / 60))
                    flash(f"📧 Envoi lancé pour {len(jobs)} compagnie(s) : environ {minutes} min "
                          f"(1 mail toutes les {_SEND_PACE_SECONDS} s). Le récapitulatif sera envoyé par email à la fin.", "info")
                else:
                    flash("⚠️ Un envoi est déjà en cours pour cet appel d'offre. Attendez la fin avant de relancer.", "warning")

                return redirect(url_for("admin_demandes_animation"))

            # === ACTION send_recap_only : envoi UNIQUEMENT du récap à l'organisateur ===
            # (rien n'est envoyé aux artistes — utile pour renvoyer la sélection après-coup)
            if action == "send_recap_only":
                selected_emails = request.form.getlist("emails[]")
                print(f"[DEBUG] send_recap_only : {len(selected_emails)} email(s) coché(s)")
                if not selected_emails:
                    flash("❌ Cochez au moins une fiche à inclure dans le récap.", "warning")
                    return redirect(request.url)
                # Récupérer les shows correspondant aux emails cochés
                # On accepte aussi bien show.contact_email que show.user.email
                from sqlalchemy import or_ as _or
                shows_recap = (
                    Show.query
                    .outerjoin(Show.user)
                    .filter(Show.approved.is_(True))
                    .filter(_or(
                        Show.contact_email.in_(selected_emails),
                        User.email.in_(selected_emails),
                    ))
                    .all()
                )
                print(f"[DEBUG] {len(shows_recap)} show(s) résolus pour le récap")
                if not shows_recap:
                    flash("⚠️ Aucune fiche valide trouvée pour les emails cochés.", "warning")
                    return redirect(url_for("admin_demandes_animation"))
                admin_connecte_email = current_user().email if current_user() else None
                ok, err_msg = _send_recap_to_organisateur(demande, shows_recap, admin_email_extra=admin_connecte_email)
                if ok:
                    copie_admin = f" (copie à {admin_connecte_email})" if admin_connecte_email else ""
                    flash(f"📧 Récap envoyé à l'organisateur ({demande.contact_email}) avec {len(shows_recap)} fiche(s){copie_admin}. Aucun mail aux artistes.", "success")
                else:
                    flash(f"❌ Échec envoi récap : {err_msg or 'voir les logs.'}", "danger")
                return redirect(url_for("admin_demandes_animation"))

            # === ACTIONS preview / send : recherche manuelle par catégories ===
            categories = (request.form.getlist("cat_specialites")
                          + request.form.getlist("cat_evenements")
                          + request.form.getlist("cat_lieux")
                          + request.form.getlist("categories"))
            regions = request.form.getlist("regions")
            print(f"[DEBUG] Catégories sélectionnées: {categories}")
            print(f"[DEBUG] Régions sélectionnées: {regions}")
            
            if not categories:
                print("[DEBUG] Aucune catégorie sélectionnée")
                flash("Veuillez sélectionner au moins une spécialité, un événement ou un lieu.", "warning")
                return redirect(request.url)
            
            print(f"[DEBUG] Recherche des spectacles pour {len(categories)} catégories et {len(regions)} régions")
            # Exclure les spectacles « hors sélection » (label neutre, ex. « édition
            # libre ») : comme dans find_matching_shows(), les badges non vérifiés ne
            # sont jamais sélectionnés dans le matching ni contactés par email.
            _exclure_neutre = [
                db.func.coalesce(Show.labels, "").ilike(f"%{_code}%")
                for _code in LABELS_QUALITE_NEUTRES
            ]
            # Récupérer tous les spectacles correspondants
            query = Show.query.filter(Show.approved.is_(True))
            if _exclure_neutre:
                query = query.filter(~or_(*_exclure_neutre))
            
            if categories:
                # Recherche directe par valeur exacte (les valeurs viennent des checkboxes = mêmes que en DB)
                category_filters = []
                for cat in categories:
                    category_filters.extend([
                        Show.category.ilike(f"%{cat}%"),
                        Show.specialites.ilike(f"%{cat}%"),
                        Show.evenements.ilike(f"%{cat}%"),
                        Show.lieux_intervention.ilike(f"%{cat}%"),
                    ])
                query = query.filter(or_(*category_filters))
            
            # Filtrer par région si des régions sont sélectionnées
            if regions:
                # Filtrer sur la région du spectacle OU la région de l'utilisateur propriétaire
                from models.models import User as UserModel
                user_ids_in_region = db.session.query(UserModel.id).filter(
                    or_(*[UserModel.region.ilike(f"%{reg}%") for reg in regions])
                ).subquery()
                region_filters = []
                for reg in regions:
                    region_filters.append(Show.region.ilike(f"%{reg}%"))
                    region_filters.append(Show.regions_intervention.ilike(f"%{reg}%"))
                region_filters.append(Show.user_id.in_(user_ids_in_region))
                query = query.filter(or_(*region_filters))
            
            shows = query.all()
            
            print(f"[DEBUG] {len(shows)} spectacles trouvés")
            # Récupérer les emails uniques des utilisateurs
            emails_sent = set()

            # Vérifier si mail est configuré
            if not getattr(current_app, "mail", None):
                print("[DEBUG ERREUR] Flask-Mail n'est pas configuré !")
                flash("❌ Erreur : le service email n'est pas configuré.", "danger")
                return redirect(url_for("admin_demandes_animation"))
            
            # Si des régions sont sélectionnées, ajouter aussi les utilisateurs directement
            # (ceux qui ont une région correspondante ET au moins un spectacle approuvé ET correspondant aux catégories)
            additional_users = []
            if regions:
                from models.models import User as UserModel
                user_region_filters = []
                for reg in regions:
                    user_region_filters.append(UserModel.region.ilike(f"%{reg}%"))
                # Filtrer aussi par catégorie pour ne cibler que les artistes pertinents
                additional_query = UserModel.query.join(Show).filter(
                    UserModel.email.isnot(None),
                    or_(*user_region_filters),
                    Show.approved.is_(True)
                )
                if categories:
                    cat_filters = []
                    for cat in categories:
                        cat_filters.extend([
                            Show.category.ilike(f"%{cat}%"),
                            Show.specialites.ilike(f"%{cat}%"),
                            Show.evenements.ilike(f"%{cat}%"),
                            Show.lieux_intervention.ilike(f"%{cat}%"),
                        ])
                    additional_query = additional_query.filter(or_(*cat_filters))
                if _exclure_neutre:
                    additional_query = additional_query.filter(~or_(*_exclure_neutre))
                additional_users = additional_query.distinct().all()
                print(f"[DEBUG] {len(additional_users)} utilisateurs supplémentaires avec région + catégorie correspondantes")
            
            # === SI ACTION = PREVIEW : Retourner liste des destinataires pour sélection manuelle ===
            if action == "preview":
                destinataires = []
                emails_seen = set()
                
                # Collecter les destinataires des spectacles
                for show in shows:
                    if regions and show.user and show.user.region:
                        user_region_match = any(reg.lower() in show.user.region.lower() for reg in regions)
                        show_region_match = show.region and any(reg.lower() in show.region.lower() for reg in regions)
                        if not user_region_match and not show_region_match:
                            continue
                    
                    email = show.contact_email
                    if not email and show.user:
                        email = show.user.email if hasattr(show.user, 'email') else None
                    
                    if email and email not in emails_seen:
                        emails_seen.add(email)
                        destinataires.append({
                            'email': email,
                            'show_title': f"{show.title} - {show.category}",
                            'category': show.category,
                            'region': show.region or (show.user.region if show.user else ""),
                            'show_id': show.id,
                            'type': 'spectacle',
                            'recipient_user': show.user,
                        })
                
                # Collecter les destinataires régionaux additionnels
                for user in additional_users:
                    if user.email and user.email not in emails_seen:
                        emails_seen.add(user.email)
                        destinataires.append({
                            'email': user.email,
                            'show_title': f"Région: {user.region}" if user.region else "Utilisateur régional",
                            'category': "Utilisateur régional",
                            'region': user.region or "",
                            'show_id': None,
                            'type': 'region',
                            'recipient_user': user,
                        })
                
                print(f"[DEBUG] {len(destinataires)} destinataires uniques trouvés pour prévisualisation")
                
                # Retourner le template de prévisualisation
                return render_template(
                    "admin_preview_destinataires.html",
                    user=current_user(),
                    demande=demande,
                    destinataires=destinataires,
                    categories=categories,
                    regions=regions
                )
            
            # === SINON (ACTION = SEND ou autre) : Continuer avec l'envoi normal ===
            # Filtrer par emails sélectionnés si fournis
            selected_emails = request.form.getlist("emails[]")
            if selected_emails:
                print(f"[DEBUG] Envoi limité à {len(selected_emails)} emails sélectionnés")
            
            # === PHASE 1 : COLLECTER TOUS LES EMAILS À ENVOYER ===
            import time
            emails_to_send = []  # Liste de tuples (email, body_html, show_title)
            
            print(f"[DEBUG] Phase 1 : Collecte des destinataires...")
            for show in shows:
                # Vérifier si l'utilisateur correspond aux régions sélectionnées (si applicable)
                if regions and show.user and show.user.region:
                    user_region_match = any(reg.lower() in show.user.region.lower() for reg in regions)
                    show_region_match = show.region and any(reg.lower() in show.region.lower() for reg in regions)
                    if not user_region_match and not show_region_match:
                        continue  # Skip si ni le spectacle ni l'utilisateur ne correspondent à une région sélectionnée
                
                # Utiliser l'email du spectacle en priorité, sinon l'email de l'utilisateur
                email = show.contact_email
                if not email and show.user:
                    email = show.user.email if hasattr(show.user, 'email') else None
                
                if email and email not in emails_sent and (not selected_emails or email in selected_emails):
                    emails_sent.add(email)
                    
                    # Préparer le HTML de l'email (sans l'envoyer tout de suite)
                    body_html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; }}
        .logo {{ text-align: center; margin: 20px 0; }}
        .logo img {{ max-width: 200px; height: auto; }}
        .content {{ padding: 20px; background-color: #f9f9f9; border-radius: 8px; }}
        h2 {{ color: #1b2a4e; margin-top: 0; }}
        .opportunity-box {{ background: #e8f5e9; border: 1px solid #a5d6a7; color: #1b5e20; padding: 20px; border-radius: 8px; margin: 20px 0; }}
        .opportunity-box h3 {{ margin-top: 0; color: #1b5e20; }}
        .info-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 15px 0; }}
        .info-item {{ background-color: rgba(255,255,255,0.6); padding: 10px; border-radius: 5px; }}
        .info-label {{ font-weight: bold; font-size: 0.9em; }}
        .contact-box {{ background-color: #fff; padding: 15px; border-left: 4px solid #2e7d32; margin: 15px 0; }}
        .show-info {{ background-color: #e8eaf6; padding: 15px; border-radius: 8px; margin: 15px 0; }}
        .footer {{ text-align: center; margin-top: 20px; color: #666; font-size: 0.9em; }}
        .btn {{ display: inline-block; padding: 12px 24px; background-color: #1b5e20; color: white; text-decoration: none; border-radius: 5px; margin: 10px 0; }}
    </style>
</head>
<body>
    <div class="logo">
        <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment Vôtre">
    </div>
    <div class="content">
        <h2>Nouvelle Opportunité à {demande.lieu_ville}</h2>
        <p>Bonjour,</p>
        <p>Bonne nouvelle ! Nous avons reçu une demande d'animation pour <strong>{demande.genre_recherche}</strong> qui correspond parfaitement à votre profil :</p>
        {_bloc_cadeau_html(show.user if show else None)}

        <div class="opportunity-box">
            <h3>{demande.genre_recherche} à {demande.lieu_ville}</h3>
            <div class="info-grid">
                <div class="info-item">
                    <div class="info-label">Lieu</div>
                    {demande.lieu_ville}
                </div>
                <div class="info-item">
                    <div class="info-label">�Département</div>
                    {demande.departement or 'Non précisé'}
                </div>
                <div class="info-item">
                    <div class="info-label">Région</div>
                    {demande.region or 'Non précisée'}
                </div>
                <div class="info-item">
                    <div class="info-label">�Date(s)</div>
                    {demande.dates_horaires}
                </div>
                <div class="info-item">
                    <div class="info-label">Type recherché</div>
                    {demande.genre_recherche}
                </div>
                <div class="info-item">
                    <div class="info-label">Spécialités</div>
                    {demande.specialites_recherchees.replace(',', ', ') if demande.specialites_recherchees else 'Non précisées'}
                </div>
                <div class="info-item">
                    <div class="info-label">Jauge</div>
                    {demande.jauge}
                </div>
                <div class="info-item">
                    <div class="info-label">Budget</div>
                    {demande.budget} €
                </div>
                <div class="info-item">
                    <div class="info-label">Public</div>
                    {_format_age_label(demande.age_range)}
                </div>
            </div>
            <p><strong>Type d'espace :</strong> {demande.type_espace}</p>
            <p style="color: #333;"><strong>Intitulé de la mission :</strong> {demande.intitule or 'Non précisé'}</p>
            <p><strong>Accessibilité :</strong> {demande.accessibilite or 'Non précisée'}</p>
        </div>

        <div class="contact-box">
            <h3>Coordonnées du demandeur</h3>
            <p><strong>Structure :</strong> {demande.structure}<br>
            <strong>Contact :</strong> {demande.nom}<br>
            <strong>Email :</strong> <a href="mailto:{demande.contact_email}" style="color: #1b5e20;">{demande.contact_email}</a><br>
            <strong>Téléphone :</strong> {demande.telephone}</p>
            <p style="text-align: center;">
                <a href="mailto:{demande.contact_email}" class="btn">Contacter le demandeur</a>
            </p>
            <p style="text-align: center; margin-top: 8px;">
                <a href="https://www.spectacleanimation.fr/appels-offres/{demande.id}" style="display:inline-block;padding:10px 24px;background:#1b5e20;color:white;text-decoration:none;border-radius:5px;font-weight:bold;">Voir l'appel d'offre</a>
            </p>
        </div>

        <div class="show-info">
            <p><strong>Votre spectacle concerné :</strong><br>
            {show.title} - {show.category}</p>
        </div>

        <div style="background-color: #e3f2fd; padding: 15px; border-radius: 8px; margin: 15px 0; text-align: center;">
            <p><strong>Vous aussi, annoncez vos événements GRATUITEMENT !</strong><br>
            Publiez vos spectacles toute l'année sans limite de temps.<br>
            <a href="https://www.spectacleanimation.fr/submit" style="color: #1b5e20; font-weight: bold;">Publier un spectacle</a></p>
        </div>

        <div style="background: linear-gradient(135deg, #d32f2f 0%, #c62828 100%); color: white; padding: 20px; border-radius: 8px; margin: 15px 0; box-shadow: 0 4px 12px rgba(211,47,47,0.3);">
            <p style="margin: 0 0 10px 0; font-size: 1.1em;"><strong>SPECTACLE'MENT VÔTRE VOUS ACCOMPAGNE</strong></p>
            <p style="margin: 0 0 15px 0; font-size: 0.95em;">Accompagnement en interne : contrats de cession et contrats de travail, feuilles de route et suivi des dates, sans paie ni déclarations sociales.</p>
            <p style="text-align: center; margin: 0;">
                <a href="https://spectacleanimation.fr/abonnement-compagnie" style="display: inline-block; background-color: white; color: #d32f2f; padding: 12px 28px; border-radius: 25px; text-decoration: none; font-weight: bold; box-shadow: 0 2px 8px rgba(0,0,0,0.2);">Découvrir nos services</a>
            </p>
        </div>

        <div class="footer">
            <p><strong>L'équipe Spectacle'ment VØtre</strong><br>
            laureline@spectacleanimation.fr</p>
        </div>
    </div>
</body>
</html>
"""
                    recipient_user = getattr(show, "user", None)
                    gift = gift_selected(recipient_user, gift_user_ids)
                    if _user_recoit_cadeau(recipient_user):
                        body_html = _build_appel_offre_email(demande, show, gift=gift)
                    # Ajouter à la liste au lieu d'envoyer immédiatement
                    emails_to_send.append({
                        'email': email,
                        'body_html': body_html,
                        'show_title': f"{show.title} - {show.category}",
                        'type': 'spectacle',
                        'show': show,
                        'user': recipient_user,
                        'gift': gift,
                    })
            
            # Collecter aussi les utilisateurs additionnels par région
            for user in additional_users:
                if user.email and user.email not in emails_sent and (not selected_emails or user.email in selected_emails):
                    emails_sent.add(user.email)
                    body_html = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <style>
        body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; }}
        .logo {{ text-align: center; margin: 20px 0; }}
        .logo img {{ max-width: 200px; height: auto; }}
        .content {{ padding: 20px; background-color: #f9f9f9; border-radius: 8px; }}
        h2 {{ color: #1b2a4e; margin-top: 0; }}
        .opportunity-box {{ background: linear-gradient(135deg, #1b2a4e 0%, #355c7d 100%); color: white; padding: 20px; border-radius: 8px; margin: 20px 0; }}
        .opportunity-box h3 {{ margin-top: 0; color: white; }}
        .info-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 15px 0; }}
        .info-item {{ background-color: rgba(255,255,255,0.1); padding: 10px; border-radius: 5px; }}
        .info-label {{ font-weight: bold; font-size: 0.9em; }}
        .contact-box {{ background-color: #fff; padding: 15px; border-left: 4px solid #1b2a4e; margin: 15px 0; }}
        .footer {{ text-align: center; margin-top: 20px; color: #666; font-size: 0.9em; }}
        .btn {{ display: inline-block; padding: 12px 24px; background-color: #1b2a4e; color: white; text-decoration: none; border-radius: 5px; margin: 10px 0; }}
    </style>
</head>
<body>
    <div class="logo">
        <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment Vôtre">
    </div>
    <div class="content">
        <h2>Nouvelle Opportunité à {demande.lieu_ville}</h2>
        <p>Bonjour,</p>
        <p>Nous avons reçu une demande d'animation pour <strong>{demande.genre_recherche}</strong> dans votre région qui pourrait vous intéresser :</p>
        {_bloc_cadeau_html(user)}

        <div class="opportunity-box">
            <h3>{demande.genre_recherche} à {demande.lieu_ville}</h3>
            <div class="info-grid">
                <div class="info-item">
                    <div class="info-label">Lieu</div>
                    {demande.lieu_ville}
                </div>
                <div class="info-item">
                    <div class="info-label">�Département</div>
                    {demande.departement or 'Non précisé'}
                </div>
                <div class="info-item">
                    <div class="info-label">Région</div>
                    {demande.region or 'Non précisée'}
                </div>
                <div class="info-item">
                    <div class="info-label">�Date(s)</div>
                    {demande.dates_horaires}
                </div>
                <div class="info-item">
                    <div class="info-label">Type recherché</div>
                    {demande.genre_recherche}
                </div>
                <div class="info-item">
                    <div class="info-label">Spécialités</div>
                    {demande.specialites_recherchees.replace(',', ', ') if demande.specialites_recherchees else 'Non précisées'}
                </div>
                <div class="info-item">
                    <div class="info-label">Jauge</div>
                    {demande.jauge}
                </div>
                <div class="info-item">
                    <div class="info-label">Budget</div>
                    {demande.budget} €
                </div>
                <div class="info-item">
                    <div class="info-label">Public</div>
                    {_format_age_label(demande.age_range)}
                </div>
            </div>
            <p><strong>Type d'espace :</strong> {demande.type_espace}</p>
            <p style="color: #333;"><strong>Intitulé de la mission :</strong> {demande.intitule or 'Non précisé'}</p>
            <p><strong>Accessibilité :</strong> {demande.accessibilite or 'Non précisée'}</p>
        </div>

        <div class="contact-box">
            <h3>Coordonnées du demandeur</h3>
            <p><strong>Structure :</strong> {demande.structure}<br>
            <strong>Contact :</strong> {demande.nom}<br>
            <strong>Email :</strong> <a href="mailto:{demande.contact_email}" style="color: #1b2a4e;">{demande.contact_email}</a><br>
            <strong>Téléphone :</strong> {demande.telephone}</p>
            <p style="text-align: center;">
                <a href="mailto:{demande.contact_email}" class="btn">Contacter le demandeur</a>
            </p>
            <p style="text-align: center; margin-top: 8px;">
                <a href="https://www.spectacleanimation.fr/appels-offres/{demande.id}" style="display:inline-block;padding:10px 24px;background:#1b5e20;color:white;text-decoration:none;border-radius:5px;font-weight:bold;">Voir l'appel d'offre</a>
            </p>
        </div>

        <div style="background-color: #e3f2fd; padding: 15px; border-radius: 8px; margin: 15px 0; text-align: center;">
            <p><strong>Vous aussi, annoncez vos événements GRATUITEMENT !</strong><br>
            Publiez vos spectacles toute l'année sans limite de temps.<br>
            <a href="https://www.spectacleanimation.fr/submit" style="color: #1b2a4e; font-weight: bold;">Publier un spectacle</a></p>
        </div>

        <div style="background: linear-gradient(135deg, #d32f2f 0%, #c62828 100%); color: white; padding: 20px; border-radius: 8px; margin: 15px 0; box-shadow: 0 4px 12px rgba(211,47,47,0.3);">
            <p style="margin: 0 0 10px 0; font-size: 1.1em;"><strong>SPECTACLE'MENT VÔTRE VOUS ACCOMPAGNE</strong></p>
            <p style="margin: 0 0 15px 0; font-size: 0.95em;">Accompagnement en interne : contrats de cession et contrats de travail, feuilles de route et suivi des dates, sans paie ni déclarations sociales.</p>
            <p style="text-align: center; margin: 0;">
                <a href="https://spectacleanimation.fr/abonnement-compagnie" style="display: inline-block; background-color: white; color: #d32f2f; padding: 12px 28px; border-radius: 25px; text-decoration: none; font-weight: bold; box-shadow: 0 2px 8px rgba(0,0,0,0.2);">Découvrir nos services</a>
            </p>
        </div>

        <div class="footer">
            <p><strong>L'équipe Spectacle'ment VØtre</strong><br>
            laureline@spectacleanimation.fr</p>
        </div>
    </div>
</body>
</html>
"""
                    gift = gift_selected(user, gift_user_ids)
                    if _user_recoit_cadeau(user) and not gift:
                        body_html = _appel_offre_apercu(demande, user)
                    # Ajouter à la liste
                    emails_to_send.append({
                        'email': user.email,
                        'body_html': body_html,
                        'show_title': f"Région: {user.region}" if user.region else "Utilisateur régional",
                        'type': 'region',
                        'user': user,
                        'gift': gift,
                    })
            
            print(f"[DEBUG] Phase 1 terminée : {len(emails_to_send)} emails à envoyer")
            
            total_emails = len(emails_to_send)
            if total_emails == 0:
                flash("⚠️ Aucun email à envoyer. Aucun spectacle correspondant trouvé.", "warning")
                return redirect(url_for("admin_demandes_animation"))

            jobs = [
                {
                    "email": email_data['email'],
                    "user_id": email_data['user'].id if email_data.get('user') else None,
                    "show_id": email_data['show'].id if email_data.get('show') else None,
                    "title": email_data['show_title'],
                    "gift": email_data['gift'],
                    "subject": _appel_offre_subject(demande, email_data.get('user'), gift=email_data['gift']),
                    "body_html": email_data['body_html'],
                }
                for email_data in emails_to_send
            ]
            admin_email = current_user().email if current_user() and current_user().email else None
            if not admin_email:
                admin_email = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
            recap = functools.partial(_recap_region_offre, admin_email=admin_email)

            if _lancer_envoi_arriere_plan(current_app._get_current_object(), f"region-{demande.id}",
                                          demande.id, jobs, recap, request.host_url):
                minutes = max(1, round(total_emails * _SEND_PACE_SECONDS / 60))
                flash(f"📧 Envoi lancé pour {total_emails} utilisateur(s) : environ {minutes} min "
                      f"(1 mail toutes les {_SEND_PACE_SECONDS} s). Le récapitulatif sera envoyé par email à la fin.", "info")
            else:
                flash("⚠️ Un envoi est déjà en cours pour cet appel d'offre. Attendez la fin avant de relancer.", "warning")

            return redirect(url_for("admin_demandes_animation"))

        # GET : afficher le formulaire de sélection
        # Auto-matching basé sur les nouveaux champs
        from utils.matching import find_matching_shows
        # Préchargement du propriétaire pour éviter les requêtes N+1 dans compute_score.
        # created_at chargé aussi : sert au badge "modèle payant" (>= 12/09/2026) côté template.
        all_approved = (
            Show.query
            .options(
                joinedload(Show.user).load_only(User.id, User.email, User.is_admin, User.bloque_appels_offres, User.code_postal, User.region, User.departement, User.latitude, User.longitude, User.created_at, User.is_subscribed, User.cadeaux_offerts_count, User.apercus_envoyes_count)
            )
            .filter(Show.approved.is_(True))
            .all()
        )
        matched = find_matching_shows(demande, all_approved, min_score=10)

        # Pré-sélection automatique basée sur les critères de la demande
        pre_specialites = [s.strip() for s in (demande.specialites_recherchees or "").split(",") if s.strip()]
        pre_evenements = [e.strip() for e in (demande.evenements_contexte or "").split(",") if e.strip()]
        pre_lieux = [l.strip() for l in (demande.lieux_souhaites or "").split(",") if l.strip()]
        pre_regions = [demande.region] if demande.region else []

        return render_template(
            "admin_envoyer_demande.html", 
            demande=demande, 
            specialites_data=SPECIALITES,
            evenements_data=EVENEMENTS,
            lieux_data=LIEUX,
            regions_list=REGIONS_FRANCE,
            pre_specialites=pre_specialites,
            pre_evenements=pre_evenements,
            pre_lieux=pre_lieux,
            pre_regions=pre_regions,
            matched_shows=matched,
            user=current_user()
        )

    # ----------------------------
    # Routes SEO pour les villes
    # ----------------------------
    @app.route("/spectacles-<city_slug>")
    @limite_pages_publiques("60 per minute; 1000 per hour")
    def city_spectacles(city_slug):
            """Page SEO dédiée pour chaque ville française avec spectacles locaux"""
            # Récupérer les données de la ville
            city = get_city_by_slug(city_slug)
            
            # 404 si la ville n'existe pas dans notre liste
            if not city:
                abort(404)
            
            # Récupérer les filtres optionnels
            category = request.args.get("category", "", type=str).strip()
            public_categorie = request.args.get("public_categorie", "", type=str).strip()
            page = request.args.get("page", 1, type=int)
            
            # Construire la requête de base (spectacles approuvés uniquement)
            shows = Show.query.filter(Show.approved == True)
            
            # Filtrer par ville (on cherche dans location et region)
            # La colonne location peut contenir plusieurs villes séparées par des virgules
            city_name = city['name']
            shows = shows.filter(
                or_(
                    Show.location.ilike(f"%{city_name}%"),
                    Show.region.ilike(f"%{city['region']}%")
                )
            )
            
            # Filtrer par catégorie si spécifiée
            if category:
                shows = shows.filter(Show.category.ilike(f"%{category}%"))
            
            # Filtrer par catégorie de Public Cible v2 (CSV stricte)
            if public_categorie:
                c = public_categorie
                shows = shows.filter(
                    Show.public_categories.isnot(None),
                    Show.public_categories != "",
                    or_(
                        Show.public_categories == c,
                        Show.public_categories.ilike(f"{c},%"),
                        Show.public_categories.ilike(f"%,{c}"),
                        Show.public_categories.ilike(f"%,{c},%"),
                    )
                )
            
            # Trier par ordre d'affichage puis date
            shows = shows.order_by(Show.display_order.asc(), Show.created_at.desc())
            
            # Pagination (12 spectacles par page)
            per_page = 12
            shows_paginated = shows.paginate(page=page, per_page=per_page, error_out=False)
            
            # Compter le nombre de spectacles pour cette ville
            total_shows = shows.count()
            
            # Générer les méta-données SEO
            meta_title = f"Spectacles à {city_name} ({city['department']}) - Artistes et Compagnies"
            meta_description = f"Découvrez {total_shows} spectacles, animations et artistes disponibles à {city_name} en {city['region']}. Théâtre, cirque, magie, clown, concerts pour tous les âges."
            
            # Mots-clés SEO pour cette ville
            meta_keywords = f"spectacle {city_name.lower()}, animation {city_name.lower()}, artiste {city_name.lower()}, compagnie {city_name.lower()}, théâtre {city_name.lower()}, cirque {city_name.lower()}, {city['region'].lower()}"
            
            return render_template(
                "city_spectacles.html",
                user=current_user(),
                city=city,
                shows=shows_paginated.items,
                pagination=shows_paginated,
                total_shows=total_shows,
                category=category,
                public_categorie=public_categorie,
                meta_title=meta_title,
                meta_description=meta_description,
                meta_keywords=meta_keywords,
                neighbor_cities=get_neighbor_cities(city),
                city_seo=get_city_seo_data(city),
                seo_top_categories=SEO_TOP_CATEGORIES,
                seo_category_labels=SEO_CATEGORY_LABELS,
            )

    # ----------------------------
    # Routes SEO par catégorie
    # ----------------------------
    @app.get("/<category_slug>/")
    def seo_category(category_slug):
        if category_slug not in SEO_CATEGORIES:
            abort(404)
        return redirect(url_for("catalogue", specialite=SEO_CATEGORIES[category_slug]), code=301)

    # Catégories SEO avec labels lisibles pour les pages ville×catégorie
    SEO_CATEGORY_LABELS = {
        "marionnette": "Marionnettes",
        "magie": "Magie",
        "clown": "Clowns",
        "theatre": "Théâtre",
        "danse": "Danse",
        "spectacle-enfant": "Spectacles Enfants",
        "enfant": "Spectacles Enfants",
        "atelier": "Ateliers",
        "concert": "Concerts",
        "cirque": "Cirque",
        "spectacle-de-rue": "Spectacles de Rue",
        "orchestre": "Orchestre",
        "arbre-de-noel": "Arbres de Noël",
        "animation-ecole": "Animations École",
        # Nouveaux thèmes longue traîne
        "conte": "Contes",
        "conteur": "Conteurs",
        "mentaliste": "Mentalistes",
        "humoriste": "Humoristes",
        "ventriloque": "Ventriloques",
        "mascotte": "Mascottes",
        "pere-noel": "Pères Noël",
        "echassier": "Échassiers",
        "sculpteur-ballons": "Sculpteurs sur Ballons",
        "caricaturiste": "Caricaturistes",
        "maquillage": "Maquillage Enfant",
        "one-man-show": "One-Man-Shows",
        "comedie-musicale": "Comédies Musicales",
        "chorale-gospel": "Chorales & Gospel",
        "fanfare": "Fanfares & Batucadas",
        "dj-orchestre": "DJ & Orchestres",
        "jazz": "Jazz",
        "musique-classique": "Musique Classique",
        "chanson-francaise": "Chanson Française",
        "spectacle-medieval": "Spectacles Médiévaux",
        "spectacle-animalier": "Spectacles Animaliers",
        "cabaret": "Cabaret",
        "fete-de-village": "Fêtes de Village",
    }

    # Top catégories pour les pages ville×catégorie (les plus recherchées)
    SEO_TOP_CATEGORIES = [
        "magie", "marionnette", "clown", "theatre", "cirque",
        "spectacle-enfant", "arbre-de-noel", "animation-ecole",
        "conte", "mentaliste", "humoriste", "mascotte",
        "pere-noel", "sculpteur-ballons", "maquillage",
        "dj-orchestre", "chorale-gospel", "jazz",
    ]

    @app.get("/<category_slug>/<city_slug>/")
    def seo_category_city(category_slug, city_slug):
        """Page SEO ville×catégorie avec contenu unique pour la longue traîne"""
        if category_slug not in SEO_CATEGORIES:
            abort(404)
        
        city = get_city_by_slug(city_slug)
        if not city:
            # Fallback : rediriger vers catalogue si ville inconnue
            return redirect(
                url_for("catalogue", category=SEO_CATEGORIES[category_slug], location=city_slug),
                code=301
            )
        
        category_filter = SEO_CATEGORIES[category_slug]
        category_label = SEO_CATEGORY_LABELS.get(category_slug, category_slug.replace("-", " ").title())
        city_name = city['name']
        
        # Requête des spectacles
        shows = Show.query.filter(
            Show.approved == True,
            Show.category.ilike(f"%{category_filter}%"),
            or_(
                Show.location.ilike(f"%{city_name}%"),
                Show.region.ilike(f"%{city['region']}%")
            )
        ).order_by(Show.display_order.asc(), Show.created_at.desc())
        
        page = request.args.get("page", 1, type=int)
        pagination = shows.paginate(page=page, per_page=12, error_out=False)
        total_shows = shows.count()
        
        # Meta SEO longue traîne
        meta_title = f"{category_label} à {city_name} ({city['department']}) - Artistes Professionnels"
        meta_description = (
            f"Trouvez {total_shows} spectacles de {category_label.lower()} à {city_name} "
            f"en {city['region']}. Artistes professionnels pour écoles, mairies, CSE et "
            f"particuliers. Devis gratuit sous 3h."
        )
        meta_keywords = (
            f"{category_label.lower()} {city_name.lower()}, "
            f"spectacle {category_label.lower()} {city_name.lower()}, "
            f"artiste {category_label.lower()} {city['region'].lower()}, "
            f"{category_label.lower()} {city['department']}"
        )
        
        return render_template(
            "city_category.html",
            user=current_user(),
            city=city,
            category_slug=category_slug,
            category_label=category_label,
            shows=pagination.items,
            pagination=pagination,
            total_shows=total_shows,
            meta_title=meta_title,
            meta_description=meta_description,
            meta_keywords=meta_keywords,
            seo_top_categories=SEO_TOP_CATEGORIES,
            seo_category_labels=SEO_CATEGORY_LABELS,
            neighbor_cities=get_neighbor_cities(city),
            city_seo=get_city_seo_data(city),
            category_seo=get_category_seo_data(category_slug),
        )


# -----------------------------------------------------
# Entrée
# -----------------------------------------------------

print("🏗️  Création de l'application Flask...")
app = create_app()


import click


@app.cli.command("trouver-reference")
@click.argument("demande_id", type=int)
@click.argument("reference")
def trouver_reference(demande_id, reference):
    """Retrouve le destinataire d'un appel d'offres à partir de la référence du mail."""
    destinataire = retrouver_destinataire_appel_offre(demande_id, reference)
    if destinataire:
        click.echo(f"{destinataire.raison_sociale or destinataire.username} <{destinataire.email}> (user id {destinataire.id})")
    else:
        click.echo("Aucun destinataire trouvé pour cette référence.")
print("✅ Application Flask créée avec succès!")
print(f"   App name: {app.name}")
print(f"   Debug: {app.debug}")
print("=" * 70)

# === ROUTE EXPORT UTILISATEURS EXCEL ===
from flask import send_file
@app.route("/admin/export-users-xlsx")
@login_required
@admin_required
def export_users_xlsx():
    import pandas as pd

    users = User.query.all()
    data = []
    for u in users:
        # Prendre le premier spectacle associé (si existant)
        show = u.shows[0] if hasattr(u, 'shows') and u.shows else None
        data.append({
            "ID": u.id,
            "Nom d'utilisateur": u.username,
            "Email utilisateur": u.email if hasattr(u, 'email') else "",
            "Date création utilisateur": u.created_at.strftime("%Y-%m-%d %H:%M") if hasattr(u, 'created_at') and u.created_at else "",
            "Admin": "VRAI" if getattr(u, "is_admin", False) else "FAUX",
            "Raison sociale": show.raison_sociale if show and show.raison_sociale else "",
            "Nom du spectacle": show.title if show else "",
            "Catégorie": show.category if show else "",
            "Âge": show.age_range if show and show.age_range else "",
            "Région": show.region if show and show.region else "",
            "Ville": show.location if show else "",
            "Email spectacle": show.contact_email if show and show.contact_email else "",
            "Téléphone": show.contact_phone if show and show.contact_phone else "",
            "Site Internet": show.site_internet if show and show.site_internet else "",
            "Date spectacle": show.date.strftime("%Y-%m-%d") if show and show.date else "",
            "Date création spectacle": show.created_at.strftime("%Y-%m-%d %H:%M") if show and show.created_at else "",
            "Spectacle approuvé": "OUI" if show and show.approved else "NON" if show else "",
            "Nombre de spectacles": len(u.shows) if hasattr(u, 'shows') and u.shows else 0
        })
    print(f"[EXPORT XLSX] {len(data)} utilisateurs exportés")
    df = pd.DataFrame(data)
    file_path = "instance/utilisateurs_export.xlsx"
    df.to_excel(file_path, index=False)
    return send_file(file_path, as_attachment=True, download_name="utilisateurs_export.xlsx")

# === ROUTE EXPORT SPECTACLES EXCEL ===
@app.route("/admin/export-shows-xlsx")
@login_required
@admin_required
def export_shows_xlsx():
    import pandas as pd

    shows = Show.query.order_by(Show.created_at.desc()).all()
    data = []
    for show in shows:
        data.append({
            "ID": show.id,
            "Raison sociale": show.raison_sociale or "",
            "Titre": show.title,
            "Description": show.description,
            "Catégorie": show.category,
            "Âge": show.age_range or "",
            "Région": show.region or "",
            "Ville": show.location,
            "Email": show.contact_email or "",
            "Site Internet": show.site_internet or "",
            "Téléphone": show.contact_phone or "",
            "Date": show.date.strftime("%Y-%m-%d") if show.date else "",
            "Approuvé": "OUI" if show.approved else "NON",
            "Date création": show.created_at.strftime("%Y-%m-%d %H:%M") if show.created_at else "",
            "Fichier": show.file_name or ""
        })
    print(f"[EXPORT SPECTACLES XLSX] {len(data)} spectacles exportés")
    df = pd.DataFrame(data)
    file_path = "instance/spectacles_export.xlsx"
    df.to_excel(file_path, index=False)
    return send_file(file_path, as_attachment=True, download_name="spectacles_export.xlsx")

# === ROUTE EXPORT DEMANDES D'ANIMATION EXCEL ===
@app.route("/admin/export-demandes-xlsx")
@login_required
@admin_required
def export_demandes_xlsx():
    """Archive toutes les demandes d'animation dans un fichier Excel téléchargeable
    (à l'identique de l'export utilisateurs / spectacles)."""
    import pandas as pd

    from models.models import DemandeAnimation
    demandes = DemandeAnimation.query.order_by(DemandeAnimation.created_at.desc()).all()
    data = []
    for d in demandes:
        owner = d.user if getattr(d, "user_id", None) else None
        data.append({
            "ID": d.id,
            "Créée le": d.created_at.strftime("%Y-%m-%d %H:%M") if d.created_at else "",
            "Statut": "Publiée" if d.approved else ("Privée" if d.is_private else "En attente"),
            "Intitulé": d.intitule or "",
            "Structure": d.structure or "",
            "Nom contact": d.nom or "",
            "Email": d.contact_email or "",
            "Téléphone": d.telephone or "",
            "Lieu": d.lieu_ville or "",
            "Code postal": d.code_postal or "",
            "Département": d.departement or "",
            "Région": d.region or "",
            "Date début": d.date_debut or "",
            "Date fin": d.date_fin or "",
            "Dates / Horaires": d.dates_horaires or "",
            "Type d'espace": d.type_espace or "",
            "Type d'événement": d.type_evenement or "",
            "Genre recherché": d.genre_recherche or "",
            "Public visé": d.age_range or "",
            "Jauge": d.jauge or "",
            "Budget": d.budget or "",
            "Spécialités": (d.specialites_recherchees or "").replace(",", ", "),
            "Événements": (d.evenements_contexte or "").replace(",", ", "),
            "Lieux souhaités": (d.lieux_souhaites or "").replace(",", ", "),
            "Public catégories": d.public_categories or "",
            "Public sous-options": d.public_sous_options or "",
            "Contraintes": d.contraintes or "",
            "Accessibilité": d.accessibilite or "",
            "Portée nationale": "OUI" if d.portee_nationale else "NON",
            "Propriétaire (user_id)": d.user_id or "",
            "Propriétaire (pseudo)": owner.username if owner else "",
        })
    print(f"[EXPORT DEMANDES XLSX] {len(data)} demandes exportées")
    df = pd.DataFrame(data)
    file_path = "instance/demandes_animation_export.xlsx"
    df.to_excel(file_path, index=False)
    return send_file(file_path, as_attachment=True, download_name="demandes_animation_export.xlsx")

# === GESTION DES UTILISATEURS ===
@app.route("/admin/delete-bots", methods=["POST"])
@login_required
@admin_required
def admin_delete_bots():
    """Supprime en masse les faux comptes bots (téléphone +1-, 0 spectacle, non admin)."""
    bots = User.query.filter(
        User.is_admin == False,
        User.telephone.like("+1-%")
    ).all()
    count = 0
    for user in bots:
        nb_shows = len(user.shows) if hasattr(user, 'shows') else 0
        if nb_shows == 0:
            db.session.delete(user)
            count += 1
    db.session.commit()
    flash(f"✅ {count} faux compte(s) supprimé(s).", "success")
    return redirect(url_for("admin_users"))

def _infos_abonnement(users) -> dict:
    """Formule, date d'activation, montant (1re année) et renouvellement par utilisateur non admin.

    Date et montant viennent de la 1re adhésion activée. Sans elle, la date reste inconnue :
    on ne la déduit pas de subscribed_until, qui change à chaque renouvellement.
    """
    ids = [u.id for u in users if not u.is_admin]
    premieres = {}
    if ids:
        activees = (
            Adhesion.query.filter(Adhesion.user_id.in_(ids), Adhesion.activated_at.isnot(None))
            .order_by(Adhesion.activated_at.asc())
            .all()
        )
        for adh in activees:
            premieres.setdefault(adh.user_id, adh)
    infos = {}
    for u in users:
        if u.is_admin:
            continue
        adh = premieres.get(u.id)
        code = u.formule_abonnement or (adh.formule_abonnement if adh else None)
        tarifs = FORMULES_ABONNEMENT.get(code)
        montant = (adh.invoice_amount if adh else None) or (tarifs["premiere_annee"] if tarifs else None)
        infos[u.id] = {
            "formule": tarifs["libelle"] if tarifs else None,
            "date": adh.activated_at.strftime("%d/%m/%Y") if adh else None,
            "montant": montant,
            "renouvellement": tarifs["renouvellement"] if tarifs else None,
        }
    return infos


@app.route("/admin/users")
@login_required
@admin_required
def admin_users():
    """Affiche la liste des utilisateurs avec filtre par type (onglets)."""
    tab = (request.args.get("type") or "all").lower()
    if tab not in ("all", "compagnies", "organisateurs", "admins"):
        tab = "all"

    base = User.query
    count_all = base.count()
    count_admins = base.filter(User.is_admin.is_(True)).count()
    count_organisateurs = base.filter(
        User.is_admin.is_(False), User.is_organisateur.is_(True)
    ).count()
    count_compagnies = count_all - count_admins - count_organisateurs

    if tab == "admins":
        users_q = base.filter(User.is_admin.is_(True))
    elif tab == "organisateurs":
        users_q = base.filter(User.is_admin.is_(False), User.is_organisateur.is_(True))
    elif tab == "compagnies":
        users_q = base.filter(User.is_admin.is_(False), User.is_organisateur.is_(False))
    else:
        users_q = base

    users = users_q.order_by(User.created_at.desc()).all()
    return render_template(
        "admin_users.html",
        users=users,
        abo_infos=_infos_abonnement(users),
        current_tab=tab,
        count_all=count_all,
        count_compagnies=count_compagnies,
        count_organisateurs=count_organisateurs,
        count_admins=count_admins,
    )


def _mail_ready() -> bool:
    """Indique si l'envoi d'email est opérationnel."""
    return bool(
        MailMessage is not None
        and getattr(current_app, "mail", None)
        and current_app.config.get("MAIL_USERNAME")
        and current_app.config.get("MAIL_PASSWORD")
    )


def _send_inactive_notice_email(username: str, email: str, deadline_str: str) -> None:
    """Email de préavis (7 jours) pour compte inactif."""
    if not email or not _mail_ready():
        return
    try:
        msg = MailMessage(  # type: ignore[misc]
            subject="Votre compte Spectacle'ment VØtre sera supprimé dans 7 jours",
            recipients=[email],
        )
        msg.body = (
            f"Bonjour {username},\n\n"
            f"Aucun spectacle n'est publié sur votre compte. Sans publication, "
            f"votre compte sera supprimé automatiquement le {deadline_str}.\n\n"
            "Pour conserver votre compte : connectez-vous et publiez un spectacle.\n"
            "https://www.spectacleanimation.fr/login\n\n"
            "L'équipe Spectacle'ment VØtre"
        )
        current_app.mail.send(msg)  # type: ignore[attr-defined]
    except Exception as e:
        current_app.logger.warning(f"[INACTIVE-MAINT] Préavis email non envoyé à {email}: {e}")


def _send_inactive_final_email(username: str, email: str) -> None:
    """Email final après suppression automatique pour inactivité."""
    if not email or not _mail_ready():
        return
    try:
        msg = MailMessage(  # type: ignore[misc]
            subject="Suppression de votre compte Spectacle'ment VØtre",
            recipients=[email],
        )
        msg.body = (
            f"Bonjour {username},\n\n"
            "Votre compte Spectacle'ment VØtre a été supprimé pour inactivité, "
            "conformément au préavis envoyé.\n\n"
            "Vous pouvez recréer un compte gratuitement :\n"
            "https://www.spectacleanimation.fr/register\n\n"
            "L'équipe Spectacle'ment VØtre"
        )
        current_app.mail.send(msg)  # type: ignore[attr-defined]
    except Exception as e:
        current_app.logger.warning(f"[INACTIVE-MAINT] Email final non envoyé à {email}: {e}")


@app.route("/admin/inactive-users/maintenance", methods=["GET", "POST"])
@login_required
@admin_required
def admin_run_inactive_users_maintenance():
    """Exécute manuellement le cycle auto en mode court (par lots) pour éviter les timeouts web."""
    from models.models import (
        ShowView, Review, Conversation, Message, Notification,
        InactiveAccountPurgeNotice,
    )

    separate_notices = db.session.query(InactiveAccountPurgeNotice.user_id).filter(
        InactiveAccountPurgeNotice.status.in_(("sending", "pending")),
    )

    if request.method == "GET":
        flash("Cette action doit être lancée depuis le bouton admin (POST).", "warning")
        return redirect(url_for("admin_users"))

    now = datetime.utcnow()
    inactivity_days = 7
    notice_days = 7
    max_flag = 25
    max_delete = 15
    send_emails = False  # Évite les blocages SMTP pendant une requête web admin.
    flagged = 0
    deleted = 0
    restored = 0
    errors = 0
    remaining_flag_candidates = 0
    remaining_due_candidates = 0

    # 1) Poser un préavis sur les comptes inactifs jamais prévenus.
    try:
        seuil_inscription = now - timedelta(days=inactivity_days)
        candidates = User.query.filter(
            User.is_admin.is_(False),
            User.pending_deletion_at.is_(None),
            User.created_at <= seuil_inscription,
            ~User.id.in_(separate_notices),
        ).order_by(User.created_at.asc()).limit(max_flag).all()

        for u in candidates:
            nb_approved = sum(1 for s in u.shows if getattr(s, "approved", False)) if hasattr(u, "shows") else 0
            if nb_approved > 0:
                continue
            deadline = now + timedelta(days=notice_days)
            u.pending_deletion_at = deadline
            flagged += 1
            if send_emails:
                _send_inactive_notice_email(u.username, u.email or "", deadline.strftime("%d/%m/%Y"))

        db.session.commit()

        remaining_flag_candidates = User.query.filter(
            User.is_admin.is_(False),
            User.pending_deletion_at.is_(None),
            User.created_at <= seuil_inscription,
            ~User.id.in_(separate_notices),
        ).count()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"[INACTIVE-MAINT] Erreur phase préavis: {e}")
        flash(f"❌ Erreur pendant la phase préavis : {e}", "danger")
        return redirect(url_for("admin_users"))

    # 2) Supprimer les comptes en préavis expiré (ou annuler s'ils ont publié).
    due_users = User.query.filter(
        User.pending_deletion_at.isnot(None),
        User.pending_deletion_at <= now,
        User.is_admin.is_(False),
        ~User.id.in_(separate_notices),
    ).order_by(User.pending_deletion_at.asc()).limit(max_delete).all()

    for u in due_users:
        nb_approved = sum(1 for s in u.shows if getattr(s, "approved", False)) if hasattr(u, "shows") else 0

        if nb_approved > 0:
            try:
                u.pending_deletion_at = None
                db.session.commit()
                restored += 1
            except Exception as e:
                db.session.rollback()
                errors += 1
                current_app.logger.error(f"[INACTIVE-MAINT] Erreur annulation préavis {u.id}: {e}")
            continue

        username = u.username
        email = u.email

        shows_info = []
        if hasattr(u, "shows"):
            for s in u.shows:
                shows_info.append({
                    "id": s.id,
                    "title": s.title,
                    "raison_sociale": getattr(s, "raison_sociale", None),
                    "category": getattr(s, "category", None),
                    "region": getattr(s, "region", None),
                })

        try:
            if hasattr(u, "shows"):
                for show in list(u.shows):
                    ShowView.query.filter_by(show_id=show.id).delete()
                    Review.query.filter_by(show_id=show.id).delete()
                    for conv in Conversation.query.filter_by(show_id=show.id).all():
                        Message.query.filter_by(conversation_id=conv.id).delete()
                        db.session.delete(conv)
                    db.session.delete(show)

            for conv in Conversation.query.filter(
                (Conversation.user1_id == u.id) | (Conversation.user2_id == u.id)
            ).all():
                Message.query.filter_by(conversation_id=conv.id).delete()
                db.session.delete(conv)

            Notification.query.filter_by(user_id=u.id).delete()
            Review.query.filter_by(user_id=u.id).delete()
            db.session.delete(u)
            db.session.commit()

            deleted += 1
            if send_emails:
                _send_inactive_final_email(username, email or "")
            notify_admin_show_deletion(
                "Compte supprimé pour inactivité",
                shows_info,
                {"username": username, "email": email},
            )
        except Exception as e:
            db.session.rollback()
            errors += 1
            current_app.logger.error(f"[INACTIVE-MAINT] Erreur suppression {u.id}: {e}")

    remaining_due_candidates = User.query.filter(
        User.pending_deletion_at.isnot(None),
        User.pending_deletion_at <= now,
        User.is_admin.is_(False),
        ~User.id.in_(separate_notices),
    ).count()

    flash(
        f"🧹 Maintenance terminée : {flagged} préavis posés, {deleted} compte(s) supprimé(s), "
        f"{restored} préavis annulé(s), {errors} erreur(s). "
        f"Reste à traiter : {remaining_flag_candidates} préavis et {remaining_due_candidates} suppressions.",
        "info" if errors else "success",
    )
    current_app.logger.info(
        f"[INACTIVE-MAINT] Run manuel par {current_user().username}: "
        f"flagged={flagged}, deleted={deleted}, restored={restored}, errors={errors}, "
        f"remaining_flag={remaining_flag_candidates}, remaining_due={remaining_due_candidates}, "
        f"send_emails={send_emails}, max_flag={max_flag}, max_delete={max_delete}"
    )
    return redirect(url_for("admin_users"))


@app.route("/admin/recherche-compagnies-region", endpoint="admin_search_companies_region")
@login_required
@admin_required
def admin_search_companies_region():
    """Moteur de recherche ADMIN : trouve les compagnies UNIQUEMENT par leur region initiale.

    Filtre sur User.region (region d'inscription/localisation de la compagnie),
    contrairement au catalogue public qui filtre sur Show.region.
    Optionnellement, on peut restreindre par departement et/ou ville de la compagnie.
    """
    region = (request.args.get("region", "") or "").strip()
    departement = (request.args.get("departement", "") or "").strip()
    ville = (request.args.get("ville", "") or "").strip()
    q = (request.args.get("q", "") or "").strip()
    only_with_shows = request.args.get("only_with_shows") == "1"

    users_query = User.query.filter(User.is_admin.is_(False))

    if region:
        users_query = users_query.filter(User.region == region)
    if departement:
        users_query = users_query.filter(User.departement.ilike(f"%{departement}%"))
    if ville:
        users_query = users_query.filter(User.ville.ilike(f"%{ville}%"))
    if q:
        like = f"%{q}%"
        users_query = users_query.filter(or_(
            User.username.ilike(like),
            User.raison_sociale.ilike(like),
            User.email.ilike(like),
        ))

    users = users_query.order_by(User.raison_sociale.asc(), User.username.asc()).all()

    # Comptage des spectacles pour chaque compagnie (approuves / total)
    results = []
    for u in users:
        shows = list(u.shows) if hasattr(u, "shows") else []
        nb_total = len(shows)
        nb_approved = sum(1 for s in shows if getattr(s, "approved", False))
        if only_with_shows and nb_total == 0:
            continue
        results.append({
            "user": u,
            "nb_total": nb_total,
            "nb_approved": nb_approved,
            "shows": sorted(shows, key=lambda s: (not getattr(s, "approved", False), s.title or "")),
        })

    return render_template(
        "admin_search_companies_region.html",
        results=results,
        nb_results=len(results),
        region=region,
        departement=departement,
        ville=ville,
        q=q,
        only_with_shows=only_with_shows,
        all_regions=REGIONS_FRANCE,
        user=current_user(),
    )

@app.route("/admin/users/<int:user_id>/localisation", methods=["POST"])
@login_required
@admin_required
def admin_update_user_localisation(user_id):
    """Met a jour CP / ville / region d'un utilisateur (utilise pour le matching geographique)."""
    user = User.query.get_or_404(user_id)
    cp = (request.form.get("code_postal", "") or "").strip()
    ville = (request.form.get("ville", "") or "").strip()
    region = fix_mojibake((request.form.get("region", "") or "").strip())
    departement = (request.form.get("departement", "") or "").strip()
    try:
        user.code_postal = cp or None
        user.ville = ville or None
        user.region = region or None
        user.departement = departement or None
        db.session.commit()
        flash(f"Localisation de « {user.username} » mise a jour.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Erreur : {e}", "danger")
        current_app.logger.error(f"[ADMIN] Erreur maj localisation user {user_id}: {e}")
    next_url = request.form.get("next") or request.referrer
    if next_url and next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("admin_users"))

@app.route("/admin/users/<int:user_id>/toggle-offres", methods=["POST"])
@login_required
@admin_required
def admin_toggle_bloque_appels_offres(user_id):
    """Bascule le verrou d'accès aux appels d'offres pour une compagnie."""
    user = User.query.get_or_404(user_id)
    if user.is_admin:
        flash("Impossible de bloquer un administrateur.", "warning")
        return redirect(request.referrer or url_for("admin_users"))
    try:
        user.bloque_appels_offres = not bool(user.bloque_appels_offres)
        db.session.commit()
        if user.bloque_appels_offres:
            flash(f"🔒 Accès aux appels d'offres bloqué pour « {user.username} ».", "warning")
        else:
            flash(f"🔓 Accès aux appels d'offres autorisé pour « {user.username} ».", "success")
        current_app.logger.info(
            f"[ADMIN] bloque_appels_offres={user.bloque_appels_offres} pour user {user_id} "
            f"par {current_user().username}"
        )
    except Exception as e:
        db.session.rollback()
        flash(f"Erreur : {e}", "danger")
        current_app.logger.error(f"[ADMIN] Erreur toggle bloque_appels_offres user {user_id}: {e}")
    next_url = request.form.get("next") or request.referrer
    if next_url and next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("admin_users"))

@app.route("/admin/users/<int:user_id>/toggle-subscribed", methods=["POST"])
@login_required
@admin_required
def admin_toggle_is_subscribed(user_id):
    """Bascule le flag d'abonnement Appels d'offres (activation manuelle après paiement)."""
    user = User.query.get_or_404(user_id)
    if user.is_admin:
        flash("Inutile de gérer l'abonnement d'un administrateur.", "warning")
        return redirect(request.referrer or url_for("admin_users"))
    try:
        user.is_subscribed = not bool(user.is_subscribed)
        if user.is_subscribed:
            user.subscribed_until = datetime.utcnow() + timedelta(days=365)
            if not user.formule_abonnement:
                user.formule_abonnement = FORMULE_ABO_DEFAUT
            # Reset des flags de rappel pour la nouvelle période
            user.renewal_j30_sent_for = None
            user.renewal_j7_sent_for = None
            user.renewal_expired_sent_for = None
        else:
            user.subscribed_until = None
        db.session.commit()
        if user.is_subscribed:
            _fin = user.subscribed_until.strftime("%d/%m/%Y") if user.subscribed_until else "—"
            flash(f"✅ Abonnement AO activé pour « {user.username} » (valable jusqu'au {_fin}).", "success")
        else:
            flash(f"⏸️ Abonnement AO désactivé pour « {user.username} ».", "warning")
        current_app.logger.info(
            f"[ADMIN] is_subscribed={user.is_subscribed} pour user {user_id} "
            f"par {current_user().username}"
        )
    except Exception as e:
        db.session.rollback()
        flash(f"Erreur : {e}", "danger")
        current_app.logger.error(f"[ADMIN] Erreur toggle is_subscribed user {user_id}: {e}")
    next_url = request.form.get("next") or request.referrer
    if next_url and next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("admin_users"))

@app.route("/admin/abonnements-a-renouveler")
@login_required
@admin_required
def admin_abonnements_renouveler():
    """Liste des compagnies dont l'abonnement AO expire dans les X jours (défaut 30) ou est déjà expiré."""
    try:
        seuil_jours = int(request.args.get("jours") or 30)
    except ValueError:
        seuil_jours = 30
    seuil_jours = max(0, min(seuil_jours, 365))
    now = datetime.utcnow()
    limite = now + timedelta(days=seuil_jours)
    users = (
        User.query
        .filter(User.is_subscribed.is_(True))
        .filter(User.subscribed_until.isnot(None))
        .filter(User.subscribed_until <= limite)
        .order_by(User.subscribed_until.asc())
        .all()
    )
    # Compteurs pour l'entête
    expires = [u for u in users if u.subscribed_until < now]
    urgents = [u for u in users if now <= u.subscribed_until <= now + timedelta(days=7)]
    proches = [u for u in users if now + timedelta(days=7) < u.subscribed_until <= limite]
    return render_template(
        "admin_abonnements_renouveler.html",
        user=current_user(),
        users=users,
        seuil_jours=seuil_jours,
        expires=expires,
        urgents=urgents,
        proches=proches,
        now=now,
    )

@app.route("/admin/users/<int:user_id>/prolonger-abonnement", methods=["POST"])
@login_required
@admin_required
def admin_prolonger_abonnement(user_id):
    """Prolonge l'abonnement AO d'un an (redémarre depuis aujourd'hui si expiré, sinon ajoute 365j)."""
    user = User.query.get_or_404(user_id)
    if user.is_admin:
        flash("Inutile de gérer l'abonnement d'un administrateur.", "warning")
        return redirect(request.referrer or url_for("admin_abonnements_renouveler"))
    try:
        now = datetime.utcnow()
        base = user.subscribed_until if (user.subscribed_until and user.subscribed_until > now) else now
        user.subscribed_until = base + timedelta(days=365)
        user.is_subscribed = True
        # Reset des flags de rappel : la nouvelle période d'abonnement n'a pas encore été notifiée
        user.renewal_j30_sent_for = None
        user.renewal_j7_sent_for = None
        user.renewal_expired_sent_for = None
        db.session.commit()
        flash(
            f"✅ Abonnement AO prolongé pour « {user.username} » jusqu'au "
            f"{user.subscribed_until.strftime('%d/%m/%Y')}.",
            "success",
        )
        current_app.logger.info(
            f"[ADMIN] Prolongation abonnement user {user_id} jusqu'au {user.subscribed_until} "
            f"par {current_user().username}"
        )
    except Exception as e:
        db.session.rollback()
        flash(f"Erreur : {e}", "danger")
        current_app.logger.error(f"[ADMIN] Erreur prolongation abonnement user {user_id}: {e}")
    return redirect(request.referrer or url_for("admin_abonnements_renouveler"))

@app.route("/admin/shows/<int:show_id>/reassign", methods=["POST"])
@login_required
@admin_required
def admin_reassign_show(show_id):
    """Reattribue un spectacle a un utilisateur (notamment quand user_id IS NULL)."""
    from models.models import Show
    show = Show.query.get_or_404(show_id)
    new_user_id = request.form.get("new_user_id", "").strip()
    if not new_user_id or not new_user_id.isdigit():
        flash("Utilisateur invalide.", "danger")
        return redirect(request.referrer or url_for("admin_dashboard"))
    new_user = User.query.get(int(new_user_id))
    if not new_user:
        flash("Utilisateur introuvable.", "danger")
        return redirect(request.referrer or url_for("admin_dashboard"))
    try:
        show.user_id = new_user.id
        db.session.commit()
        flash(f"Spectacle « {show.title} » rattache a « {new_user.username} ».", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Erreur : {e}", "danger")
        current_app.logger.error(f"[ADMIN] Erreur reassign show {show_id}: {e}")
    next_url = request.form.get("next") or request.referrer
    if next_url and next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/shows/<int:show_id>/localisation", methods=["POST"])
@login_required
@admin_required
def admin_update_show_localisation(show_id):
    """Met a jour la localisation d'un spectacle (utile pour les spectacles orphelins
    sans user_id, afin que le matching geographique fonctionne quand meme).
    Met a jour show.location (ville) et show.region.
    """
    from models.models import Show
    show = Show.query.get_or_404(show_id)
    cp = (request.form.get("code_postal_lookup", "") or request.form.get("code_postal", "") or "").strip()
    ville = (request.form.get("ville", "") or "").strip()
    region = fix_mojibake((request.form.get("region", "") or "").strip())
    departement = (request.form.get("departement", "") or "").strip()
    try:
        if cp:
            show.code_postal = cp[:10]
        if ville:
            show.location = ville
        if region:
            show.region = region
        if departement:
            show.departement = departement[:100]
        db.session.commit()
        flash(f"Localisation du spectacle « {show.title} » mise a jour.", "success")
    except Exception as e:
        db.session.rollback()
        flash(f"Erreur : {e}", "danger")
        current_app.logger.error(f"[ADMIN] Erreur maj localisation show {show_id}: {e}")
    next_url = request.form.get("next") or request.referrer
    if next_url and next_url.startswith("/"):
        return redirect(next_url)
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/delete-user/<int:user_id>", methods=["POST"])
@login_required
@admin_required
def admin_delete_user(user_id):
    """Suppression d'utilisateur avec préavis 7j si inactif.

    Comportement :
    - Compte avec au moins 1 spectacle approuvé → suppression immédiate (sans email).
    - Compte sans spectacle approuvé, jamais prévenu → mail de préavis + date enregistrée (J+7).
    - Compte sans spectacle approuvé, déjà en préavis (date dépassée OU forcer=1) → suppression définitive + mail final.
    """
    from datetime import timedelta
    user = User.query.get_or_404(user_id)

    # Empêcher la suppression d'un admin
    if user.is_admin:
        flash("Impossible de supprimer un compte administrateur.", "danger")
        return redirect(url_for("admin_users"))

    # Empêcher l'auto-suppression
    if user.id == current_user().id:
        flash("Vous ne pouvez pas supprimer votre propre compte.", "danger")
        return redirect(url_for("admin_users"))

    username = user.username
    user_email = user.email
    nb_shows = len(user.shows) if hasattr(user, 'shows') else 0
    nb_approved = sum(1 for s in user.shows if getattr(s, 'approved', False)) if hasattr(user, 'shows') else 0
    forcer = request.form.get("forcer") == "1"
    pending = getattr(user, 'pending_deletion_at', None)

    # ─── CAS 1 : compte inactif jamais prévenu → enregistrer préavis + mail ───
    if nb_approved == 0 and not pending and not forcer:
        try:
            user.pending_deletion_at = datetime.utcnow() + timedelta(days=7)
            db.session.commit()
            current_app.logger.info(f"[ADMIN] Préavis 7j posé sur {username} (ID: {user_id}) par {current_user().username}")
            if user_email and getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
                deadline_str = user.pending_deletion_at.strftime('%d/%m/%Y')
                body_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="font-family:Arial,sans-serif;background:#f4f6fa;margin:0;padding:20px;">
  <div style="max-width:600px;margin:0 auto;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,0.08);">
    <div style="background:linear-gradient(135deg,#ff9800,#f57c00);color:#fff;padding:24px;text-align:center;">
      <h2 style="margin:0;">Préavis de suppression</h2>
    </div>
    <div style="padding:28px;color:#333;line-height:1.6;">
      <p>Bonjour <strong>{username}</strong>,</p>
      <p>Nous avons remarqué qu'<strong>aucun spectacle n'a encore été publié</strong> sur votre compte Spectacle'ment VØtre.</p>
      <p>Sans publication de votre part, votre compte sera <strong>automatiquement supprimé le {deadline_str}</strong> (dans 7 jours).</p>
      <div style="background:#e8f5e9;border-left:4px solid #2e7d32;padding:16px 18px;border-radius:6px;margin:20px 0;">
        <p style="margin:0;"><strong>Comment conserver votre compte ?</strong></p>
        <p style="margin:8px 0 0 0;">Connectez-vous et publiez votre premier spectacle. C'est <strong>gratuit</strong> et cela prend quelques minutes.</p>
        <p style="text-align:center;margin:16px 0 0 0;">
          <a href="https://www.spectacleanimation.fr/login" style="display:inline-block;padding:12px 26px;background:#1b5e20;color:#fff;text-decoration:none;border-radius:6px;font-weight:700;">Me connecter et publier</a>
        </p>
      </div>
      <div style="background:#f3e5f5;border-left:4px solid #6a1b9a;padding:16px 18px;border-radius:6px;margin:20px 0;">
        <p style="margin:0 0 8px 0;"><strong>Pourquoi c'est efficace ?</strong></p>
        <p style="margin:0 0 8px 0;font-size:14px;line-height:1.6;">Spectacle'ment VØtre fonctionne comme un <strong>annuaire national de référence</strong> : plus il y a de spectacles publiés, plus les <strong>mairies, écoles, CSE, agences et organisateurs</strong> prennent l'habitude d'y chercher leurs animations &mdash; et d'y déposer leurs <strong>appels d'offres</strong>.</p>
        <p style="margin:0 0 8px 0;font-size:14px;line-height:1.6;"><strong>Au niveau local</strong>, votre département gagne en visibilité à mesure que des compagnies de la région s'y inscrivent : les acteurs culturels de chez vous tombent alors sur <strong>votre profil en priorité</strong>.</p>
        <p style="margin:0 0 8px 0;font-size:14px;line-height:1.6;"><strong>Au niveau national</strong>, vous recevrez aussi des appels d'offres venant de <strong>toute la France</strong> &mdash; un complément précieux à votre démarche commerciale régionale, qui vous ouvre des dates et des territoires que vous n'auriez pas prospectés seul.</p>
        <p style="margin:0;font-size:13px;color:#555;font-style:italic;line-height:1.6;">C'est en accompagnant les compagnies qui le souhaitent dans l'édition des contrats de cession, des feuilles de route, des contrats de travail et des factures, ainsi que dans le suivi de vos contrats dans leur intégralité, et grâce à nos services optionnels annexes que nous assurons la <strong>pérennité</strong> et l'<strong>entretien</strong> du site.</p>
      </div>
      <p style="font-size:0.9em;color:#666;">Si vous publiez un spectacle avant cette date, votre compte sera conservé automatiquement.</p>
      <p style="margin-top:24px;">Cordialement,<br><strong>L'équipe Spectacle'ment VØtre</strong><br>laureline@spectacleanimation.fr</p>
    </div>
  </div>
</body></html>"""
                try:
                    msg = MailMessage(subject="Votre compte Spectacle'ment VØtre sera supprimé dans 7 jours", recipients=[user_email])  # type: ignore[arg-type]
                    msg.html = body_html  # type: ignore[assignment]
                    current_app.mail.send(msg)  # type: ignore[attr-defined]
                    current_app.logger.info(f"[MAIL] ✓ Préavis 7j envoyé à {user_email}")
                except Exception as e:
                    current_app.logger.error(f"[MAIL] ✗ Préavis 7j non envoyé: {e}")
            flash(f"⏳ Préavis de 7 jours posé sur « {username} ». Suppression automatique le {user.pending_deletion_at.strftime('%d/%m/%Y')} si aucun spectacle n'est publié.", "warning")
        except Exception as e:
            db.session.rollback()
            flash(f"❌ Erreur préavis : {str(e)}", "danger")
            current_app.logger.error(f"[ADMIN] Erreur préavis user {user_id}: {e}")
        return redirect(url_for("admin_users"))

    # ─── CAS 2 : compte avec spectacles publiés OU déjà en préavis OU forcer ───
    # → suppression immédiate
    send_inactivity_email = (nb_approved == 0) and bool(user_email)

    try:
        # Supprimer les enregistrements liés à chaque spectacle
        from models.models import ShowView, Review, Conversation, Message, Notification
        # Capture des fiches AVANT suppression (pour l'alerte e-mail admin)
        _deleted_shows_info = []
        if hasattr(user, 'shows'):
            for show in user.shows:
                _deleted_shows_info.append({
                    "id": show.id,
                    "title": show.title,
                    "raison_sociale": getattr(show, "raison_sociale", None),
                    "category": getattr(show, "category", None),
                    "region": getattr(show, "region", None),
                })
        _owner_info = {"username": username, "email": user_email}
        if hasattr(user, 'shows'):
            for show in user.shows:
                ShowView.query.filter_by(show_id=show.id).delete()
                Review.query.filter_by(show_id=show.id).delete()
                for conv in Conversation.query.filter_by(show_id=show.id).all():
                    Message.query.filter_by(conversation_id=conv.id).delete()
                    db.session.delete(conv)
                db.session.delete(show)
        # Supprimer conversations/messages/notifications de l'utilisateur
        for conv in Conversation.query.filter((Conversation.user1_id == user.id) | (Conversation.user2_id == user.id)).all():
            Message.query.filter_by(conversation_id=conv.id).delete()
            db.session.delete(conv)
        Notification.query.filter_by(user_id=user.id).delete()
        Review.query.filter_by(user_id=user.id).delete()

        # Supprimer l'utilisateur
        db.session.delete(user)
        db.session.commit()

        notify_admin_show_deletion("Compte supprimé (admin)", _deleted_shows_info, _owner_info)
        flash(f"✅ L'utilisateur « {username} » et ses {nb_shows} spectacle(s) ont été supprimés.", "success")
        current_app.logger.info(f"[ADMIN] Utilisateur {username} (ID: {user_id}) supprimé par {current_user().username}")

        # ── Email final de suppression pour inactivité ──
        if send_inactivity_email:
            try:
                if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
                    body_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="font-family:Arial,sans-serif;background:#f4f6fa;margin:0;padding:20px;">
  <div style="max-width:600px;margin:0 auto;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 2px 12px rgba(0,0,0,0.08);">
    <div style="background:linear-gradient(135deg,#7c4dff,#536dfe);color:#fff;padding:24px;text-align:center;">
      <h2 style="margin:0;">Spectacle'ment VØtre</h2>
    </div>
    <div style="padding:28px;color:#333;line-height:1.6;">
      <p>Bonjour <strong>{username}</strong>,</p>
      <p>Nous vous informons que votre compte sur <strong>Spectacle'ment VØtre</strong> a été <strong>supprimé pour inactivité</strong>.</p>
      <p>Aucun spectacle n'avait été publié sur votre compte. Pour conserver une plateforme à jour pour les organisateurs (mairies, écoles, CSE…), nous faisons régulièrement le ménage des comptes restés sans spectacle approuvé.</p>
      <div style="background:#e8f5e9;border-left:4px solid #2e7d32;padding:16px 18px;border-radius:6px;margin:20px 0;">
        <p style="margin:0;"><strong>Vous souhaitez revenir ?</strong></p>
        <p style="margin:8px 0 0 0;">L'inscription est toujours <strong>100 % gratuite</strong>. Vous pouvez recréer un compte et publier votre premier spectacle en quelques minutes :</p>
        <p style="text-align:center;margin:16px 0 0 0;">
          <a href="https://www.spectacleanimation.fr/register" style="display:inline-block;padding:12px 26px;background:#1b5e20;color:#fff;text-decoration:none;border-radius:6px;font-weight:700;">Créer un nouveau compte</a>
        </p>
      </div>
      <p>Merci de l'intérêt que vous avez porté à notre plateforme.</p>
      <p style="margin-top:24px;">À très bientôt peut-être,<br><strong>L'équipe Spectacle'ment VØtre</strong><br>laureline@spectacleanimation.fr</p>
    </div>
  </div>
</body></html>"""
                    msg = MailMessage(subject="Suppression de votre compte Spectacle'ment VØtre (inactivité)", recipients=[user_email])  # type: ignore[arg-type]
                    msg.html = body_html  # type: ignore[assignment]
                    current_app.mail.send(msg)  # type: ignore[attr-defined]
                    current_app.logger.info(f"[MAIL] ✓ Email suppression inactivité envoyé à {user_email}")
            except Exception as e:
                current_app.logger.error(f"[MAIL] ✗ Envoi email suppression inactivité impossible: {e}")
    except Exception as e:
        db.session.rollback()
        flash(f"❌ Erreur lors de la suppression : {str(e)}", "danger")
        current_app.logger.error(f"[ADMIN] Erreur suppression utilisateur {user_id}: {e}")

    return redirect(url_for("admin_users"))


@app.route("/admin/cancel-deletion/<int:user_id>", methods=["POST"])
@login_required
@admin_required
def admin_cancel_deletion(user_id):
    """Annule manuellement le préavis de suppression d'un utilisateur."""
    user = User.query.get_or_404(user_id)
    if getattr(user, 'pending_deletion_at', None):
        user.pending_deletion_at = None
        db.session.commit()
        flash(f"✅ Préavis de suppression annulé pour « {user.username} ».", "success")
        current_app.logger.info(f"[ADMIN] Préavis annulé pour {user.username} par {current_user().username}")
    return redirect(url_for("admin_users"))


@app.route("/admin/user/<int:user_id>/reset-password", methods=["POST"])
@login_required
@admin_required
def admin_reset_user_password(user_id):
    """Réinitialise le mot de passe d'un utilisateur et affiche le nouveau mdp à l'admin.

    Utile quand un artiste a oublié son mot de passe ET que le mail de 
    récupération ne peut pas lui être envoyé (email absent, obsolète, non reçu…).
    Le nouveau mot de passe est affiché UNE SEULE FOIS à l'admin via flash,
    qui le communique alors à l'utilisateur par le canal de son choix (téléphone, SMS…).
    Aucun email n'est envoyé automatiquement.
    """
    user = User.query.get_or_404(user_id)

    # Sécurité : ne jamais réinitialiser le mot de passe d'un autre admin
    if user.is_admin and user.id != current_user().id:
        flash("❌ Impossible de réinitialiser le mot de passe d'un autre administrateur.", "danger")
        return redirect(url_for("admin_users"))

    try:
        new_pwd = _generate_password(12)
        user.set_password(new_pwd)
        _revoquer_appareils_confiance(user)
        db.session.commit()
        current_app.logger.info(
            f"[ADMIN] Mot de passe réinitialisé pour {user.username} (ID: {user_id}) par {current_user().username}"
        )
        # Flash spécial : le mot de passe en clair, à noter immédiatement.
        # Le message est marqué safe pour permettre le formatage HTML (gras, code).
        from markupsafe import Markup
        flash(
            Markup(
                f"🔑 Nouveau mot de passe pour <strong>{user.username}</strong> :<br>"
                f"<code style='font-size:1.4em;background:#fff3cd;color:#664d03;padding:6px 14px;border-radius:6px;font-weight:700;letter-spacing:1px;'>{new_pwd}</code><br>"
                f"<small>⚠️ Notez-le tout de suite : ce message ne sera plus affiché. "
                f"Communiquez-le à l'utilisateur par téléphone ou SMS (aucun email n'a été envoyé).</small>"
            ),
            "warning"
        )
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"[ADMIN] Erreur reset mdp user {user_id}: {e}")
        flash(f"❌ Erreur lors de la réinitialisation : {str(e)}", "danger")
    return redirect(url_for("admin_users"))

# === SUPPRESSION DE PHOTO INDIVIDUELLE ===
@app.route("/admin/shows/<int:show_id>/delete-photo/<photo_field>", methods=["POST"])
@login_required
def admin_delete_photo(show_id, photo_field):
    """Supprime une photo spécifique d'un spectacle (file_name, file_name2 ou file_name3).
    Accessible aux admins ET aux propriétaires du spectacle."""
    show = Show.query.get_or_404(show_id)
    user = current_user()
    
    # Vérifier que l'utilisateur a le droit de supprimer (admin OU propriétaire)
    if not user.is_admin and show.user_id != user.id:
        flash("❌ Vous n'avez pas la permission de modifier ce spectacle.", "danger")
        return redirect(url_for("home"))
    
    # Valider que photo_field est bien autorisé
    if photo_field not in ['file_name', 'file_name2', 'file_name3']:
        flash("❌ Champ de photo invalide.", "danger")
        # Rediriger selon le contexte
        if user.is_admin:
            return redirect(url_for("admin_dashboard"))
        else:
            return redirect(url_for("show_edit_self", show_id=show_id))
    
    # Récupérer le nom du fichier à supprimer
    file_to_delete = getattr(show, photo_field, None)
    
    if file_to_delete:
        try:
            # Supprimer le fichier du système (si stockage local)
            file_path = Path(current_app.config["UPLOAD_FOLDER"]) / file_to_delete
            if file_path.exists():
                file_path.unlink()
                current_app.logger.info(f"[ADMIN] Fichier {file_to_delete} supprimé du disque")
            
            # Supprimer la référence dans la base de données
            setattr(show, photo_field, None)
            if photo_field == 'file_name':
                # Si c'est la photo principale, supprimer aussi le mimetype
                show.file_mimetype = None
            elif photo_field == 'file_name2':
                show.file_mimetype2 = None
            elif photo_field == 'file_name3':
                show.file_mimetype3 = None
            
            db.session.commit()
            
            photo_num = photo_field.replace('file_name', '').replace('_', '') or '1'
            flash(f"✅ Photo {photo_num} supprimée avec succès.", "success")
            current_app.logger.info(f"[DELETE PHOTO] Photo {photo_field} supprimée du spectacle {show_id} par {user.username}")
        except Exception as e:
            db.session.rollback()
            flash(f"❌ Erreur lors de la suppression : {str(e)}", "danger")
            current_app.logger.error(f"[DELETE PHOTO] Erreur suppression photo {photo_field} du spectacle {show_id}: {e}")
    else:
        flash("⚠️ Aucune photo à supprimer.", "warning")
    
    # Rediriger selon le contexte
    if user.is_admin:
        return redirect(url_for("admin_dashboard"))
    else:
        return redirect(url_for("show_edit_self", show_id=show_id))

# ---------------------------
# SECTION ÉCOLES - Demandes thématiques pédagogiques
# ---------------------------

# Dictionnaire des thèmes avec leurs labels et emojis
THEMES_ECOLES = {
    'noel': {'label': 'Noël & Fêtes', 'emoji': '🎄'},
    'ecologie': {'label': 'Écologie & Développement durable', 'emoji': '🌍'},
    'vivre-ensemble': {'label': 'Vivre ensemble & Citoyenneté', 'emoji': '🤝'},
    'musique': {'label': 'Musique & Chant', 'emoji': '🎵'},
    'litterature': {'label': 'Langage & Littérature', 'emoji': '📚'},
    'marionnettes': {'label': 'Marionnettes', 'emoji': '🎭'},
    'inclusion': {'label': 'Différences & Inclusion', 'emoji': '🌈'},
    'theatre': {'label': 'Théâtre', 'emoji': '🎪'},
    'cultures-monde': {'label': 'Cultures du monde', 'emoji': '🌐'},
    'prevention': {'label': 'Prévention & Bien-être', 'emoji': '❤️'},
    'cirque': {'label': 'Cirque', 'emoji': '🎪'},
    'carnaval': {'label': 'Carnaval', 'emoji': '🎭'},
    'atelier-divers': {'label': 'Ateliers Créatifs', 'emoji': '🎨'},
    'autre': {'label': 'Autre thème', 'emoji': '📝'},
}

@app.route("/ecoles")
def ecoles_themes():
    """Page présentant les thèmes pédagogiques pour les écoles"""
    return render_template("ecoles_themes.html", user=current_user())

@app.route("/ecoles/demande", methods=["GET", "POST"])
def demande_ecole():
    """Formulaire de demande pour les écoles"""
    from models.models import DemandeEcole
    
    if request.method == "POST":
        # Récupération des données
        auto_datetime = request.form.get("auto_datetime", "")
        theme_principal = request.form.get("theme_principal", "").strip()
        
        # Infos école
        nom_ecole = request.form.get("nom_ecole", "").strip()
        type_etablissement = request.form.get("type_etablissement", "").strip()
        adresse = request.form.get("adresse", "").strip()
        code_postal = request.form.get("code_postal", "").strip()
        ville = request.form.get("ville", "").strip()
        region = fix_mojibake(request.form.get("region", "").strip())
        
        # Contact
        nom_contact = request.form.get("nom_contact", "").strip()
        fonction_contact = request.form.get("fonction_contact", "").strip()
        email = request.form.get("email", "").strip()
        telephone = request.form.get("telephone", "").strip()
        
        # Classes
        nombre_classes = request.form.get("nombre_classes", "").strip()
        nombre_eleves = request.form.get("nombre_eleves", "").strip()
        niveaux = request.form.getlist("niveaux")
        niveaux_concernes = ", ".join(niveaux) if niveaux else ""
        
        # Thème et objectifs
        sous_themes = request.form.getlist("sous_themes")
        sous_themes_str = ", ".join(sous_themes) if sous_themes else ""
        objectifs_pedagogiques = request.form.get("objectifs_pedagogiques", "").strip()
        
        # Animation
        types_animation = request.form.getlist("types_animation")
        types_animation_str = ", ".join(types_animation) if types_animation else ""
        
        # Contraintes
        salles = request.form.getlist("salle_disponible")
        salle_disponible = ", ".join(salles) if salles else ""
        surface_approximative = request.form.get("surface_approximative", "").strip()
        acces_electricite = request.form.get("acces_electricite", "1") == "1"
        
        # Période et budget
        periode_souhaitee = request.form.get("periode_souhaitee", "").strip()
        date_precise = request.form.get("date_precise", "").strip()
        budget = request.form.get("budget", "").strip()
        
        # Infos complémentaires
        informations_complementaires = request.form.get("informations_complementaires", "").strip()
        
        # Validation
        if not all([nom_ecole, type_etablissement, code_postal, ville, nom_contact, email, telephone, objectifs_pedagogiques]):
            flash("Veuillez remplir tous les champs obligatoires.", "danger")
            return render_template("demande_ecole.html", 
                                   user=current_user(),
                                   theme=theme_principal,
                                   theme_label=THEMES_ECOLES.get(theme_principal, {}).get('label', 'Autre'),
                                   theme_emoji=THEMES_ECOLES.get(theme_principal, {}).get('emoji', '📝')), 400
        
        # Convertir le slug du thème en label
        theme_label = THEMES_ECOLES.get(theme_principal, {}).get('label', theme_principal)
        
        # Créer la demande
        demande = DemandeEcole(
            auto_datetime=auto_datetime,
            nom_ecole=nom_ecole,
            type_etablissement=type_etablissement,
            adresse=adresse,
            code_postal=code_postal,
            ville=ville,
            region=region,
            nom_contact=nom_contact,
            fonction_contact=fonction_contact,
            email=email,
            telephone=telephone,
            nombre_classes=nombre_classes,
            nombre_eleves=nombre_eleves,
            niveaux_concernes=niveaux_concernes,
            theme_principal=theme_label,
            sous_themes=sous_themes_str,
            objectifs_pedagogiques=objectifs_pedagogiques,
            types_animation=types_animation_str,
            salle_disponible=salle_disponible,
            surface_approximative=surface_approximative,
            acces_electricite=acces_electricite,
            periode_souhaitee=periode_souhaitee,
            date_precise=date_precise,
            budget=budget,
            informations_complementaires=informations_complementaires
        )
        db.session.add(demande)
        db.session.commit()
        
        # Envoi email à l'admin si configuré
        if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD"):
            try:
                to_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
                body = f"""
Nouvelle demande école - Thème pédagogique

Date de la demande : {auto_datetime}
École : {nom_ecole} ({type_etablissement})
Ville : {ville} ({code_postal})
Région : {region}

Contact : {nom_contact} ({fonction_contact})
Email : {email}
Téléphone : {telephone}

Thème : {theme_label}
Sous-thèmes : {sous_themes_str}
Objectifs pédagogiques : {objectifs_pedagogiques}

Classes : {nombre_classes} classes, {nombre_eleves} élèves
Niveaux : {niveaux_concernes}

Types d'animation souhaités : {types_animation_str}
Budget : {budget}
Période : {periode_souhaitee} ({date_precise})

Contraintes techniques :
- Salle : {salle_disponible}
- Surface : {surface_approximative}
- Électricité : {'Oui' if acces_electricite else 'Non'}

Informations complémentaires :
{informations_complementaires}
"""
                msg = MailMessage(subject=f"Nouvelle demande école - {theme_label}", recipients=[to_addr])
                msg.body = body
                current_app.mail.send(msg)
                current_app.logger.info(f"[MAIL] ✓ Email envoyé à l'admin pour demande école: {nom_ecole}")
            except Exception as e:
                current_app.logger.error(f"[MAIL] ✗ Envoi impossible (demande école): {e}")
                print("[MAIL] envoi impossible:", e)
        else:
            if not getattr(current_app, "mail", None):
                current_app.logger.warning("[MAIL] ⚠ Flask-Mail non initialisé - Email demande école non envoyé")
            elif not current_app.config.get("MAIL_USERNAME"):
                current_app.logger.warning("[MAIL] ⚠ MAIL_USERNAME non défini")
            elif not current_app.config.get("MAIL_PASSWORD"):
                current_app.logger.warning("[MAIL] ⚠ MAIL_PASSWORD non défini")
        
        flash("Votre demande a bien été envoyée ! Nous vous recontacterons dans les 48h avec une proposition personnalisée.", "success")
        return redirect(url_for("ecoles_themes"))
    
    # GET - Afficher le formulaire
    theme = request.args.get("theme", "autre")
    theme_data = THEMES_ECOLES.get(theme, {'label': 'Autre thème', 'emoji': '📝'})
    
    return render_template("demande_ecole.html",
                           user=current_user(),
                           theme=theme,
                           theme_label=theme_data['label'],
                           theme_emoji=theme_data['emoji'])

# Routes Admin pour les demandes d'écoles
@app.route("/admin/demandes-ecoles")
@login_required
@admin_required
def admin_demandes_ecole():
    """Liste des demandes des écoles (admin uniquement)"""
    from models.models import DemandeEcole
    
    # Filtres
    statut_filter = request.args.get("statut", "")
    theme_filter = request.args.get("theme", "")
    
    query = DemandeEcole.query
    
    if statut_filter:
        query = query.filter(DemandeEcole.statut == statut_filter)
    if theme_filter:
        theme_label = THEMES_ECOLES.get(theme_filter, {}).get('label', '')
        if theme_label:
            query = query.filter(DemandeEcole.theme_principal.ilike(f'%{theme_label}%'))
    
    demandes = query.order_by(DemandeEcole.created_at.desc()).all()
    
    # Stats
    all_demandes = DemandeEcole.query.all()
    stats = {
        'total': len(all_demandes),
        'nouvelles': len([d for d in all_demandes if d.statut == 'nouvelle']),
        'en_cours': len([d for d in all_demandes if d.statut == 'en_cours']),
        'traitees': len([d for d in all_demandes if d.statut == 'traitee']),
    }
    
    return render_template("admin_demandes_ecole.html", 
                           user=current_user(), 
                           demandes=demandes,
                           stats=stats)

@app.route("/admin/demandes-ecoles/<int:demande_id>")
@login_required
@admin_required
def admin_demande_ecole_detail(demande_id):
    """Détail d'une demande d'école"""
    from models.models import DemandeEcole
    demande = DemandeEcole.query.get_or_404(demande_id)
    return render_template("admin_demande_ecole_detail.html", 
                           user=current_user(), 
                           demande=demande)

@app.route("/admin/demandes-ecoles/<int:demande_id>/statut", methods=["POST"])
@login_required
@admin_required
def admin_demande_ecole_statut(demande_id):
    """Modifier le statut d'une demande d'école"""
    from models.models import DemandeEcole
    demande = DemandeEcole.query.get_or_404(demande_id)
    nouveau_statut = request.form.get("statut", "nouvelle")
    demande.statut = nouveau_statut
    db.session.commit()
    flash(f"Statut mis à jour : {nouveau_statut}", "success")
    return redirect(request.referrer or url_for("admin_demandes_ecole"))

@app.route("/admin/demandes-ecoles/<int:demande_id>/notes", methods=["POST"])
@login_required
@admin_required
def admin_demande_ecole_notes(demande_id):
    """Enregistrer les notes admin d'une demande d'école"""
    from models.models import DemandeEcole
    demande = DemandeEcole.query.get_or_404(demande_id)
    demande.notes_admin = request.form.get("notes_admin", "")
    db.session.commit()
    flash("Notes enregistrées.", "success")
    return redirect(url_for("admin_demande_ecole_detail", demande_id=demande_id))

DUREE_CONSERVATION_DEMANDES_SELECTION = timedelta(days=182)

def _purger_demandes_selection():
    """Supprime les demandes « Ma sélection » de plus de 6 mois (pas de tâche planifiée : appelée à l'écriture et à la consultation admin)."""
    from models.models import DemandeSelection
    DemandeSelection.query.filter(
        DemandeSelection.created_at < datetime.utcnow() - DUREE_CONSERVATION_DEMANDES_SELECTION
    ).delete(synchronize_session=False)

@app.route("/admin/demandes-selection")
@login_required
@admin_required
def admin_demandes_selection():
    """Demandes groupées « Ma sélection » conservées 6 mois (admin uniquement)."""
    from models.models import DemandeSelection
    _purger_demandes_selection()
    db.session.commit()
    demandes = DemandeSelection.query.order_by(DemandeSelection.created_at.desc()).all()
    return render_template("admin_demandes_selection.html", user=current_user(), demandes=demandes)

@app.route("/admin/demandes-selection/<int:demande_id>")
@login_required
@admin_required
def admin_demande_selection_detail(demande_id):
    """Fiche d'une demande « Ma sélection » : coordonnées, spectacles et carte."""
    from models.models import DemandeSelection
    demande = DemandeSelection.query.get_or_404(demande_id)
    return render_template(
        "admin_demande_selection_detail.html",
        user=current_user(),
        demande=demande,
        spectacles=json.loads(demande.spectacles_json or "[]"),
        compagnies=json.loads(demande.compagnies_json or "[]"),
    )

@app.route("/admin/demandes-selection/<int:demande_id>/statut", methods=["POST"])
@login_required
@admin_required
def admin_demande_selection_statut(demande_id):
    """Bascule une demande entre « nouvelle » et « traitée »."""
    from models.models import DemandeSelection
    demande = DemandeSelection.query.get_or_404(demande_id)
    demande.statut = "nouvelle" if demande.statut == "traitee" else "traitee"
    db.session.commit()
    flash(f"Demande marquée : {'traitée' if demande.statut == 'traitee' else 'nouvelle'}.", "success")
    return redirect(url_for("admin_demande_selection_detail", demande_id=demande_id))

@app.route("/admin/demandes-selection/<int:demande_id>/supprimer", methods=["POST"])
@login_required
@admin_required
def admin_demande_selection_supprimer(demande_id):
    """Supprime immédiatement une demande « Ma sélection »."""
    from models.models import DemandeSelection
    demande = DemandeSelection.query.get_or_404(demande_id)
    db.session.delete(demande)
    db.session.commit()
    flash("Demande supprimée.", "success")
    return redirect(url_for("admin_demandes_selection"))

def _compagnies_pour_devis():
    """Compagnies avec un spectacle approuvé et un courriel, avec leurs spectacles (et leurs spécialités) et leur région/département pour le moteur de recherche."""
    from utils.geo import dept_to_region
    from utils.matching import _dept_code_from
    shows_par_cie = {}
    for show in Show.query.filter(Show.approved.is_(True), Show.user_id.isnot(None)).order_by(Show.title).all():
        specs = [s.strip() for s in (show.specialites or "").split(",") if s.strip()]
        shows_par_cie.setdefault(show.user_id, []).append({"id": show.id, "titre": show.title, "specialites": specs})
    cies = User.query.filter(User.id.in_(list(shows_par_cie))).order_by(User.raison_sociale).all()
    resultat = []
    for cie in cies:
        if cie.is_admin or cie.is_organisateur or not cie.email:
            continue
        dept = _dept_code_from(cie)
        shows = shows_par_cie[cie.id]
        resultat.append({
            "id": cie.id,
            "nom": cie.raison_sociale or cie.username,
            "ville": cie.ville or "",
            "cp": cie.code_postal or "",
            "spectacles": [s["titre"] for s in shows],
            "shows": shows,
            "specialites": sorted({spec for s in shows for spec in s["specialites"]}),
            "dept": dept or "",
            "region": dept_to_region(dept) or "",
        })
    return resultat

@app.route("/admin/devis-groupe")
@login_required
@admin_required
def admin_devis_groupe():
    """Moteur de recherche des compagnies : l'administrateur coche celles à qui demander un devis groupé."""
    from utils.geo import departements_par_region, region_choices
    return render_template(
        "admin_devis_groupe.html",
        user=current_user(),
        compagnies=_compagnies_pour_devis(),
        regions=region_choices(),
        departements_par_region=departements_par_region(),
        specialites_data=SPECIALITES,
        animations_data=ANIMATIONS,
    )

def _html_fiches_promo(fiches):
    return "".join(
        f'<li style="margin:4px 0;"><a href="{url}" style="color:#1b5e20;font-weight:600;">{html.escape(titre)}</a></li>'
        for titre, url in fiches
    )

def _lignes_details_devis(type_lieu, budget, region, departement):
    """Lignes du tableau de la demande de devis : type de lieu, budget et localisation (région / département)."""
    from utils.geo import departement_choices
    libelle_dept = dict(departement_choices()).get(departement, "") if departement else ""
    lieu = " — ".join(x for x in [region, libelle_dept] if x)
    lignes = ""
    for libelle, valeur in [("Type de lieu", type_lieu), ("Budget indiqué par le client", budget), ("Lieu (région / dpt)", lieu)]:
        if valeur:
            lignes += f'<tr><td style="padding:6px 0; color:#666; width:150px; vertical-align:top;">{libelle}</td><td style="padding:6px 0;">{html.escape(valeur)}</td></tr>\n      '
    return lignes

def _enregistrer_demande_devis(**champs):
    """Conserve une demande de devis en base pour l'export CSV. Une erreur ici ne bloque jamais l'envoi des courriels."""
    try:
        db.session.add(DemandeDevis(**champs))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"[DEVIS] Demande non conservée en base : {e}")

def _recap_devis_groupe_admin(destinataires, ville, date_evt, message, contactees, echecs, details_rows=""):
    """Récapitulatif unique à l'administrateur : compagnies contactées avec leurs fiches promo, et échecs."""
    lignes = "".join(
        f'<li style="margin:8px 0;"><strong>{html.escape(nom)}</strong><ul style="margin:4px 0 0 0;">{_html_fiches_promo(fiches)}</ul></li>'
        for nom, fiches in contactees
    )
    bloc_echecs = (
        f'<p style="color:#b26a00;">Non envoyé à : {html.escape(", ".join(echecs))}</p>' if echecs else ""
    )
    body_html = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><title>Récapitulatif devis groupé</title></head>
<body style="font-family:Arial,sans-serif; color:#333; max-width:600px; margin:0 auto;">
  <h2 style="color:#1b5e20;">Récapitulatif de la demande de devis groupé</h2>
  <table style="width:100%; border-collapse:collapse;">
    <tr><td style="padding:6px 0; color:#666;">Lieu</td><td style="padding:6px 0;">{html.escape(ville)}</td></tr>
    <tr><td style="padding:6px 0; color:#666;">Date</td><td style="padding:6px 0;">{html.escape(date_evt)}</td></tr>
    {details_rows}
  </table>
  <div style="background:#f9f9f9; padding:12px; border-radius:6px; border:1px solid #e0e0e0; white-space:pre-wrap; margin-top:10px;">{html.escape(message)}</div>
  <h3 style="margin:18px 0 6px 0;">Compagnies contactées ({len(contactees)})</h3>
  <ul style="padding-left:18px; margin:0;">{lignes}</ul>
  {bloc_echecs}
</body></html>"""
    msg = MailMessage(
        subject=f"[RECAP] Devis groupé — {len(contactees)} compagnie(s) — {ville} — {date_evt}",
        recipients=destinataires,
    )
    msg.html = body_html
    current_app.mail.send(msg)

@app.route("/admin/devis-groupe/envoyer", methods=["POST"])
@login_required
@admin_required
def admin_devis_groupe_envoyer():
    """Un courriel par compagnie cochée, signé par l'administrateur. Les réponses vont à l'administrateur.
    Une compagnie ne voit ni les autres destinataires ni le client final."""
    ids = {int(x) for x in request.form.getlist("compagnie_ids") if x.isdigit()}
    show_ids = {int(x) for x in request.form.getlist("show_ids") if x.isdigit()}
    ville = request.form.get("ville", "").strip()
    date_evt = request.form.get("date", "").strip()
    message = request.form.get("message", "").strip()
    signature = request.form.get("signature", "").strip()
    type_lieu = request.form.get("type_lieu", "").strip()
    budget = request.form.get("budget", "").strip()
    region = request.form.get("region", "").strip()
    departement = request.form.get("departement", "").strip()
    if not ids or not show_ids or not all([ville, date_evt, message, signature]):
        flash("Cochez au moins une compagnie et au moins un de ses spectacles, puis renseignez la ville, la date, le message et la signature.", "danger")
        return redirect(url_for("admin_devis_groupe"))
    if not getattr(current_app, "mail", None):
        flash("L'envoi des courriels n'est pas disponible pour le moment.", "danger")
        return redirect(url_for("admin_devis_groupe"))

    admin_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
    admin_user = current_user()
    destinataires_recap = list(dict.fromkeys(d for d in [admin_addr, admin_user.email if admin_user else None] if d))
    fiches_par_cie = {}
    for show in Show.query.filter(Show.approved.is_(True), Show.user_id.in_(ids), Show.id.in_(show_ids)).order_by(Show.title).all():
        fiches_par_cie.setdefault(show.user_id, []).append(
            (show.title, url_for("show_detail_seo", slug=show_slug(show), _external=True))
        )
    envoyes = 0
    details_rows = _lignes_details_devis(type_lieu, budget, region, departement)
    echecs = []
    contactees = []
    for cie in User.query.filter(User.id.in_(ids)).all():
        nom_cie = cie.raison_sociale or cie.username
        fiches = fiches_par_cie.get(cie.id, [])
        if cie.is_admin or cie.is_organisateur or not cie.email or not fiches:
            echecs.append(nom_cie)
            continue
        concerne = "votre spectacle" if len(fiches) == 1 else "vos spectacles"
        body_html = f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><title>Demande de devis</title></head>
<body style="margin:0;padding:0;background:#f9f9f9;font-family:Arial,sans-serif;color:#333;">
  <div style="max-width:600px;margin:0 auto;padding:20px;">
    <div style="background:linear-gradient(135deg,#1b5e20,#2e7d32); padding:20px; text-align:center; border-radius:8px 8px 0 0;">
      <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment Vôtre" style="max-width:200px; background:#fff; border-radius:8px; padding:6px;">
    </div>
    <div style="background:#fff;border:1px solid #e0e0e0;border-top:none;border-radius:0 0 8px 8px;padding:24px;line-height:1.6;">
      <p style="margin:0 0 12px 0;">Bonjour {html.escape(nom_cie)},</p>
      <p style="margin:0 0 12px 0;">L'un de nos partenaires nous sollicite pour un devis concernant {concerne} :</p>
      <div style="background:#e8f5e9;border:1px solid #c8e6c9;border-left:4px solid #2e7d32;border-radius:8px;padding:14px 18px;margin:12px 0;">
        <table style="width:100%; border-collapse:collapse;">
          <tr><td style="padding:6px 0; color:#666; width:150px; vertical-align:top;">Date</td><td style="padding:6px 0;">{html.escape(date_evt)}</td></tr>
          <tr><td style="padding:6px 0; color:#666; vertical-align:top;">Lieu</td><td style="padding:6px 0;">{html.escape(ville)}</td></tr>
          {details_rows}
          <tr><td style="padding:6px 0; color:#666; vertical-align:top;">Demande</td><td style="padding:6px 0; white-space:pre-wrap;">{html.escape(message)}</td></tr>
        </table>
      </div>
      <div style="padding:8px 0; border-top:1px solid #e0e0e0;">
        <div style="font-weight:bold; color:#1b5e20;">Votre fiche sur notre plateforme (photos, description, vidéo) :</div>
        <ul style="padding-left:18px; margin:6px 0 0 0;">{_html_fiches_promo(fiches)}</ul>
      </div>
      <p style="margin:16px 0 12px 0;">Nous vous remercions de nous confirmer votre disponibilité pour cette date et de nous adresser votre devis en réponse à ce courriel, en précisant ce qu'il comprend (nombre d'intervenants, sonorisation, charges, déplacement).</p>
      <p style="margin:0 0 12px 0;">Spectacle'ment Vôtre gère l'ensemble de la transaction avec le client : établissement du devis et du contrat, suivi de la réservation et facturation. Vous n'avez donc pas à vous occuper de la relation commerciale avec le client.</p>
      <p style="margin:0 0 12px 0;">Je me permets également de vous préciser que, si notre client venait à concrétiser une réservation avec votre compagnie, un commissionnement serait appliqué en supplément de votre tarif et directement facturé au client (entre 5 et 15 %). Aucune commission ne vous est demandée : elle est entièrement supportée par l'organisateur et permet d'assurer la maintenance de la plateforme et du site. Votre tarif reste donc intégralement celui de votre devis.</p>
      <p style="margin:0 0 12px 0;">Nous restons à votre disposition pour toute question.</p>
      <p style="margin:12px 0 0 0;">Spectacle'ment Vôtre | Jean</p>
      <p style="margin:12px 0 0 0;">Contact compagnie : <a href="mailto:laureline@spectacleanimation.fr" style="color:#1b5e20;font-weight:bold;">laureline@spectacleanimation.fr</a></p>
    </div>
    <p style="text-align:center;color:#999;font-size:12px;margin:14px 0 0 0;">Spectacle'ment Vôtre · spectacleanimation.fr</p>
  </div>
</body></html>"""
        try:
            msg = MailMessage(
                subject=f"Demande de devis — {ville} — {date_evt}",
                recipients=[cie.email],
                reply_to=admin_addr,
            )
            msg.html = body_html
            current_app.mail.send(msg)
            envoyes += 1
            contactees.append((nom_cie, fiches))
        except Exception as e:
            current_app.logger.error(f"[DEVIS] Envoi impossible à {cie.email} : {e}")
            echecs.append(nom_cie)

    _enregistrer_demande_devis(
        source="devis_groupe",
        spectacle="; ".join(titre for fiches in fiches_par_cie.values() for titre, _ in fiches),
        ville=ville, date_manifestation=date_evt, budget=budget, type_lieu=type_lieu,
        region=region, departement=departement, message=message,
        compagnies_contactees="; ".join(nom for nom, _ in contactees),
        compagnies_echecs="; ".join(echecs),
    )

    if envoyes and destinataires_recap:
        try:
            _recap_devis_groupe_admin(destinataires_recap, ville, date_evt, message, contactees, echecs, details_rows)
        except Exception as e:
            current_app.logger.error(f"[DEVIS] Récapitulatif admin non envoyé : {e}")

    if envoyes:
        flash(f"✅ Demande de devis envoyée à {envoyes} compagnie(s). Récapitulatif envoyé à l'administrateur.", "success")
    if echecs:
        flash("Non envoyée à : " + ", ".join(echecs), "warning")
    return redirect(url_for("admin_devis_groupe"))

@app.route("/admin/demandes-devis/export.csv", methods=["GET"])
@login_required
@admin_required
def admin_demandes_devis_export_csv():
    """Export CSV de toutes les demandes de devis (formulaire public et devis groupé), de la plus ancienne à la plus récente."""
    import csv as _csv
    import io
    from flask import Response

    demandes = DemandeDevis.query.order_by(DemandeDevis.created_at.asc(), DemandeDevis.id.asc()).all()
    libelles_source = {"formulaire_public": "Formulaire public", "devis_groupe": "Devis groupé"}

    output = io.StringIO()
    # BOM UTF-8 pour qu'Excel ouvre proprement les accents
    output.write("\ufeff")
    writer = _csv.writer(output, delimiter=";", quoting=_csv.QUOTE_MINIMAL)
    writer.writerow([
        "Date de la demande",
        "Origine",
        "Spectacle(s)",
        "Nom",
        "Structure",
        "Email",
        "Téléphone",
        "Code postal",
        "Ville",
        "Région",
        "Département",
        "Date de la manifestation",
        "Budget",
        "Type de lieu",
        "Préférence artiste local",
        "Message",
        "Compagnies contactées",
        "Échecs d'envoi",
    ])
    for d in demandes:
        writer.writerow([
            d.created_at.strftime("%d/%m/%Y %H:%M") if d.created_at else "",
            libelles_source.get(d.source, d.source or ""),
            d.spectacle or "",
            d.nom or "",
            d.structure or "",
            d.email or "",
            d.telephone or "",
            d.code_postal or "",
            d.ville or "",
            d.region or "",
            d.departement or "",
            d.date_manifestation or "",
            d.budget or "",
            d.type_lieu or "",
            "" if d.preference_local is None else ("Oui" if d.preference_local else "Non"),
            d.message or "",
            d.compagnies_contactees or "",
            d.compagnies_echecs or "",
        ])

    csv_bytes = output.getvalue().encode("utf-8")
    output.close()

    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="demandes-devis.csv"',
        },
    )

def _selection_client_payload(ids, show_ids):
    """Compagnies cochées : seuls les spectacles cochés (approuvés, avec fiche et page de demande de devis)."""
    shows_par_cie = {}
    for show in Show.query.filter(Show.approved.is_(True), Show.user_id.in_(ids), Show.id.in_(show_ids)).order_by(Show.title).all():
        shows_par_cie.setdefault(show.user_id, []).append({
            "titre": show.title,
            "fiche": url_for("show_detail_seo", slug=show_slug(show), _external=True),
        })
    payload = []
    for cie in User.query.filter(User.id.in_(ids)).order_by(User.raison_sociale).all():
        shows = shows_par_cie.get(cie.id, [])
        if cie.is_admin or cie.is_organisateur or not cie.email or not shows:
            continue
        payload.append({"nom": cie.raison_sociale or cie.username, "ville": cie.ville or "", "shows": shows})
    return payload

def _html_selection_client(message, signature, payload):
    """Courriel au client : son message, puis chaque compagnie avec ses spectacles et leurs liens."""
    blocs = []
    for cie in payload:
        spectacles = "".join(
            '<div style="padding:8px 0;border-top:1px solid #f0d7b0;">'
            f'<div style="font-weight:bold;color:#483624;">{html.escape(s["titre"])}</div>'
            f'<a href="{s["fiche"]}" style="display:inline-block;margin-top:6px;color:#75451f;font-weight:bold;font-size:14px;">Voir la fiche</a>'
            '</div>'
            for s in cie["shows"]
        )
        lieu = f'<span style="color:#8a6d55;font-size:14px;font-weight:normal;"> · {html.escape(cie["ville"])}</span>' if cie["ville"] else ""
        blocs.append(
            '<div style="background:#fff;border:1px solid #f0d7b0;border-radius:12px;padding:14px 18px;margin:12px 0;">'
            f'<div style="font-size:17px;color:#75451f;font-weight:bold;">{html.escape(cie["nom"])}{lieu}</div>'
            f'{spectacles}</div>'
        )
    liste = "".join(blocs)
    return f"""<!DOCTYPE html>
<html lang="fr">
<head><meta charset="UTF-8"><title>Sélection de compagnies</title></head>
<body style="margin:0;padding:0;background:#f4ece1;font-family:Arial,sans-serif;color:#483624;">
  <div style="max-width:600px;margin:0 auto;padding:20px;">
    <div style="background:#fff;border-radius:14px 14px 0 0;padding:20px;text-align:center;border-bottom:3px solid #75451f;">
      <img src="https://www.spectacleanimation.fr/static/img/logo_spectaclement_votre.png" alt="Spectacle'ment Vôtre" style="max-width:200px;">
    </div>
    <div style="background:#fff8ed;border:1px solid #f0d7b0;border-top:none;border-radius:0 0 14px 14px;padding:24px;line-height:1.6;">
      <div style="background:#fff;border:1px solid #f0d7b0;border-radius:12px;padding:18px;white-space:pre-wrap;">{html.escape(message)}</div>
      <h2 style="margin:24px 0 4px 0;color:#75451f;font-size:20px;">Votre sélection</h2>
      <p style="margin:0;color:#8a6d55;font-size:14px;">{len(payload)} compagnie(s)</p>
      {liste}
      <p style="margin:12px 0 0 0;color:#8a6d55;font-size:14px;font-style:italic;">Pour une demande groupée, appuyez sur « Voir la fiche », sélectionnez le spectacle, puis allez dans l'onglet « Ma sélection » de la page Catalogue.</p>
      <p style="margin:20px 0 0 0;text-align:center;color:#75451f;font-weight:bold;">Merci de votre attention.</p>
      <p style="margin:12px 0 0 0;">{html.escape(signature)}</p>
    </div>
    <p style="text-align:center;color:#8a6d55;font-size:12px;margin:14px 0 0 0;">Spectacle'ment Vôtre · spectacleanimation.fr</p>
  </div>
</body></html>"""

@app.route("/admin/selection-client")
@login_required
@admin_required
def admin_selection_client():
    """Copie du moteur de recherche : l'administrateur sélectionne des compagnies pour un client, en son nom."""
    from models.models import SelectionClient
    from utils.geo import departements_par_region, region_choices
    return render_template(
        "admin_selection_client.html",
        user=current_user(),
        compagnies=_compagnies_pour_devis(),
        regions=region_choices(),
        departements_par_region=departements_par_region(),
        specialites_data=SPECIALITES,
        animations_data=ANIMATIONS,
        selections=SelectionClient.query.order_by(SelectionClient.created_at.desc()).limit(20).all(),
    )

@app.route("/admin/selection-client/envoyer", methods=["POST"])
@login_required
@admin_required
def admin_selection_client_envoyer():
    """Un seul courriel au client avec les compagnies cochées, réponses vers l'administrateur, copie à l'administrateur et archive.
    Les compagnies ne reçoivent aucun courriel."""
    from models.models import SelectionClient
    ids = {int(x) for x in request.form.getlist("compagnie_ids") if x.isdigit()}
    show_ids = {int(x) for x in request.form.getlist("show_ids") if x.isdigit()}
    nom_client = request.form.get("nom_client", "").strip()
    email_client = request.form.get("email_client", "").strip()
    message = request.form.get("message", "").strip()
    signature = request.form.get("signature", "").strip()
    if not ids or not show_ids or not all([nom_client, message, signature]) or not re.match(r"^[^@\s]+@[^@\s]+$", email_client):
        flash("Cochez au moins une compagnie et au moins un de ses spectacles, puis renseignez le nom et le courriel du client, le message et la signature.", "danger")
        return redirect(url_for("admin_selection_client"))
    if not getattr(current_app, "mail", None):
        flash("L'envoi des courriels n'est pas disponible pour le moment.", "danger")
        return redirect(url_for("admin_selection_client"))
    payload = _selection_client_payload(ids, show_ids)
    if not payload:
        flash("Aucune compagnie cochée n'a de spectacle approuvé et de courriel.", "danger")
        return redirect(url_for("admin_selection_client"))

    admin_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
    admin_user = current_user()
    destinataires_admin = list(dict.fromkeys(d for d in [admin_addr, admin_user.email if admin_user else None] if d))
    body_html = _html_selection_client(message, signature, payload)
    try:
        msg = MailMessage(
            subject="Sélection de compagnies pour votre projet",
            recipients=[email_client],
            reply_to=admin_addr,
        )
        msg.html = body_html
        current_app.mail.send(msg)
    except Exception as e:
        current_app.logger.error(f"[SELECTION] Envoi impossible à {email_client} : {e}")
        flash("Le courriel n'a pas pu être envoyé au client. Aucune sélection archivée.", "danger")
        return redirect(url_for("admin_selection_client"))

    if destinataires_admin:
        try:
            copie = MailMessage(
                subject=f"[COPIE] Sélection envoyée à {nom_client} ({email_client})",
                recipients=destinataires_admin,
            )
            copie.html = body_html
            current_app.mail.send(copie)
        except Exception as e:
            current_app.logger.error(f"[SELECTION] Copie administrateur non envoyée : {e}")

    db.session.add(SelectionClient(
        nom_client=nom_client,
        email_client=email_client,
        message=message,
        signature=signature,
        compagnies_json=json.dumps(payload, ensure_ascii=False),
    ))
    db.session.commit()
    flash(f"✅ Sélection envoyée à {email_client} ({len(payload)} compagnie(s)). Copie envoyée à l'administrateur.", "success")
    return redirect(url_for("admin_selection_client"))

@app.route("/admin/adhesions")
@login_required
@admin_required
def admin_adhesions():
    """Tableau de bord des demandes d'adhésion à l'abonnement AO (test manuel)."""
    statut_filter = (request.args.get("statut") or "").strip()
    query = Adhesion.query
    if statut_filter in ("pending", "contacted", "activated", "rejected"):
        query = query.filter(Adhesion.statut == statut_filter)
    adhesions = query.order_by(Adhesion.created_at.desc()).all()

    all_adh = Adhesion.query.all()
    stats = {
        "total": len(all_adh),
        "pending": len([a for a in all_adh if a.statut == "pending"]),
        "contacted": len([a for a in all_adh if a.statut == "contacted"]),
        "activated": len([a for a in all_adh if a.statut == "activated"]),
        "rejected": len([a for a in all_adh if a.statut == "rejected"]),
    }
    return render_template(
        "admin_adhesions.html",
        user=current_user(),
        adhesions=adhesions,
        stats=stats,
        statut_filter=statut_filter,
        suggested_amount=_default_adhesion_amount,
        formule_adhesion=_formule_adhesion,
        is_midterm_upgrade=_is_midterm_upgrade,
        formules=FORMULES_ABONNEMENT,
    )

@app.route("/admin/adhesions/<int:adhesion_id>/statut", methods=["POST"])
@login_required
@admin_required
def admin_adhesion_statut(adhesion_id):
    """Change le statut d'une demande d'adhésion et horodate la transition."""
    adh = Adhesion.query.get_or_404(adhesion_id)
    nouveau = (request.form.get("statut") or "pending").strip()
    if nouveau not in ("pending", "contacted", "activated", "rejected"):
        flash("Statut invalide.", "warning")
        return redirect(request.referrer or url_for("admin_adhesions"))
    if nouveau == "activated":
        user_a_activer = User.query.get(adh.user_id) if adh.user_id else None
        has_approved_show = bool(
            user_a_activer
            and Show.query.filter(
                Show.user_id == user_a_activer.id,
                Show.approved.is_(True),
            ).first()
        )
        if not user_a_activer or user_a_activer.is_admin or not has_approved_show:
            flash("Activation impossible : ce compte doit être lié à au moins un spectacle approuvé.", "warning")
            return redirect(request.referrer or url_for("admin_adhesions"))

    premiere_activation = nouveau == "activated" and adh.statut != "activated"
    formule_activation = None
    if nouveau == "activated":
        formule_activation = _formule_choisie(adh, (request.form.get("formule") or "").strip())
    is_midterm_upgrade = (
        nouveau == "activated" and _is_midterm_upgrade(adh, formule_activation)
    )
    now = datetime.utcnow()
    if is_midterm_upgrade:
        user = User.query.get(adh.user_id) if adh.user_id else None
        if not user or not user.subscribed_until or user.subscribed_until <= now:
            flash(
                "Activation impossible : l'abonnement initial est arrivé à échéance. "
                "Émettez une facture de renouvellement avant l'activation.",
                "warning",
            )
            return redirect(request.referrer or url_for("admin_adhesions"))
        adh.is_midterm_upgrade = True
        adh.upgrade_until = adh.upgrade_until or user.subscribed_until

    if nouveau == "activated":
        adh.formule_abonnement = formule_activation
    adh.statut = nouveau
    if nouveau == "contacted" and not adh.contacted_at:
        adh.contacted_at = now
    elif nouveau == "activated":
        adh.activated_at = now
        if adh.user_id:
            u = User.query.get(adh.user_id)
            if u and not u.is_admin:
                u.is_subscribed = True
                if not is_midterm_upgrade:
                    u.subscribed_until = now + timedelta(days=365)
                u.formule_abonnement = formule_activation
                if not is_midterm_upgrade:
                    u.renewal_j30_sent_for = None
                    u.renewal_j7_sent_for = None
                    u.renewal_expired_sent_for = None
                mail_client = getattr(current_app, "mail", None)
                if premiere_activation and mail_client and MailMessage and u.email:
                    date_activation = now.strftime("%d/%m/%Y")
                    date_fin = u.subscribed_until.strftime("%d/%m/%Y")
                    confirmation = (
                        f"Votre formule avec téléphone est activée jusqu'au <strong>{date_fin}</strong>. "
                        "L'échéance initiale de votre abonnement est conservée."
                        if is_midterm_upgrade else
                        f"Votre abonnement est valable jusqu'au <strong>{date_fin}</strong>."
                    )
                    admin_user = current_user()
                    admin_email = (
                        getattr(admin_user, "email", None)
                        or current_app.config.get("MAIL_DEFAULT_SENDER")
                        or current_app.config.get("MAIL_USERNAME")
                    )
                    admin_bcc = [admin_email] if admin_email and admin_email.lower() != u.email.lower() else None
                    msg = MailMessage(
                        subject="Votre abonnement Appels d'offres est activé",
                        recipients=[u.email],
                        bcc=admin_bcc,
                    )
                    msg.html = f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="UTF-8"></head>
<body style="font-family:Arial,sans-serif;color:#333;line-height:1.6;">
  <p>Bonjour {html.escape(u.raison_sociale or u.username or adh.nom)},</p>
  <p>Nous vous confirmons l'activation de votre formule <strong>Appels d'offres</strong>.</p>
  <p>Date d'activation : <strong>{date_activation}</strong><br>
     {confirmation}</p>
  <p>Vous pouvez dès maintenant accéder aux appels d'offres depuis votre compte.</p>
  <p>Cordialement,<br>L'équipe Spectacle'ment Vôtre</p>
</body></html>"""
                    try:
                        mail_client.send(msg)
                    except Exception as mail_error:
                        current_app.logger.warning(
                            f"[ADHESION ACTIVATION] Email impossible pour {u.email} : {mail_error}"
                        )
    elif nouveau == "rejected" and not adh.rejected_at:
        adh.rejected_at = now
    db.session.commit()
    flash(f"Statut mis à jour : {adh.statut_label}", "success")
    return redirect(request.referrer or url_for("admin_adhesions"))

@app.route("/admin/adhesions/<int:adhesion_id>/delete", methods=["POST"])
@login_required
@admin_required
def admin_adhesion_delete(adhesion_id):
    """Supprime uniquement une demande jamais activée et non facturée."""
    adh = Adhesion.query.filter_by(id=adhesion_id).with_for_update().first_or_404()
    if not adh.can_delete:
        db.session.rollback()
        flash("Suppression impossible : cette demande a été activée ou facturée.", "warning")
        return redirect(url_for("admin_adhesions"))

    try:
        db.session.delete(adh)
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("[ADHESION] Échec suppression demande %s", adhesion_id)
        flash("Erreur lors de la suppression de la demande d'adhésion.", "danger")
        return redirect(url_for("admin_adhesions"))

    current_app.logger.info(
        "[ADHESION] Demande %s supprimée par admin %s",
        adhesion_id, current_user().id,
    )
    flash("Demande d'adhésion supprimée. Le compte utilisateur est conservé.", "success")
    return redirect(url_for("admin_adhesions"))


@app.route("/admin/adhesions/<int:adhesion_id>/notes", methods=["POST"])
@login_required
@admin_required
def admin_adhesion_notes(adhesion_id):
    """Enregistre les notes admin sur une demande d'adhésion."""
    adh = Adhesion.query.get_or_404(adhesion_id)
    adh.notes_admin = request.form.get("notes_admin", "")
    db.session.commit()
    flash("Notes enregistrées.", "success")
    return redirect(request.referrer or url_for("admin_adhesions"))


# Tarifs abonnement AO (euros TTC, TVA non applicable)
ADHESION_TARIF_PREMIERE_ANNEE = FORMULES_ABONNEMENT[FORMULE_ABO_DEFAUT]["premiere_annee"]
ADHESION_TARIF_RENOUVELLEMENT = FORMULES_ABONNEMENT[FORMULE_ABO_DEFAUT]["renouvellement"]
# Frais ajoutés pour un règlement par PayPal uniquement (le virement ne les paie pas)
ADHESION_FRAIS_PAYPAL = 3
ADHESION_FRAIS_PAYPAL_RENOUVELLEMENT = 5
# Liens de paiement Stripe (publics, à créer dans le tableau de bord Stripe) par montant.
# Un montant sans lien renseigné n'affiche pas le bloc carte.
STRIPE_LIENS_PAR_MONTANT = {
    49: "https://buy.stripe.com/cNi8wPcyWfkm6Em5sucEw01",
    99: "https://buy.stripe.com/eVq5kD7eC5JMe6O8EGcEw02",
    179: "https://buy.stripe.com/aFaeVdeH4a02e6O5sucEw04",
}
# Montants Stripe qui correspondent à un abonnement (et non à un paiement ponctuel)
STRIPE_MONTANTS_ABONNEMENT = {179}


def _libelle_carte(montant):
    """Libellé du bouton de paiement par carte selon qu'il s'agit d'un abonnement ou d'un paiement."""
    if montant in STRIPE_MONTANTS_ABONNEMENT:
        return f"Souscrire à l'abonnement ({montant} €/an) par carte"
    return f"Payer {montant} € par carte"


def _create_upgrade_stripe_link(adh, amount):
    """Crée un lien Stripe ponctuel, limité à un paiement, pour une facture donnée."""
    from urllib.parse import urlparse

    secret = current_app.config.get("STRIPE_SECRET_KEY", "").strip()
    if not secret:
        raise ValueError("La clé STRIPE_SECRET_KEY n'est pas configurée.")

    def create(path, data, suffix):
        response = requests.post(
            f"https://api.stripe.com/v1/{path}",
            auth=(secret, ""),
            headers={"Idempotency-Key": f"upgrade-{adh.stripe_idempotency_token}-{suffix}"},
            data=data,
            timeout=15,
        )
        response.raise_for_status()
        return response.json()

    price = create("prices", {
        "currency": "eur",
        "unit_amount": amount * 100,
        "product_data[name]": "Passage à la formule avec téléphone",
        "metadata[adhesion_id]": str(adh.id),
    }, "price")
    if not isinstance(price, dict) or not isinstance(price.get("id"), str) or not price["id"].startswith("price_"):
        raise ValueError("Stripe n'a pas retourné de prix valide.")
    link = create("payment_links", {
        "line_items[0][price]": price["id"],
        "line_items[0][quantity]": 1,
        "payment_method_types[0]": "card",
        "restrictions[completed_sessions][limit]": 1,
        "metadata[adhesion_id]": str(adh.id),
    }, "link")
    url = link.get("url") if isinstance(link, dict) else None
    parsed = urlparse(url) if isinstance(url, str) else None
    if not parsed or parsed.scheme != "https" or parsed.netloc != "buy.stripe.com":
        raise ValueError("Stripe n'a pas retourné de lien de paiement valide.")
    return url


def _is_adhesion_renewal(adh):
    """Détermine si la demande d'adhésion correspond à un renouvellement.

    Règle métier : 1re adhésion = 49 €, renouvellement (2e année et +) = 99 €.
    """
    if not adh or not adh.user_id:
        return False

    # Historique explicite : facture déjà émise ou activation passée pour ce compte.
    historique = (
        Adhesion.query
        .filter(Adhesion.user_id == adh.user_id, Adhesion.id != adh.id)
        .filter(or_(
            Adhesion.invoice_number.isnot(None),
            Adhesion.invoice_sent_at.isnot(None),
            Adhesion.statut == "activated",
        ))
        .first()
    )
    if historique:
        return True

    # Cas legacy : compte déjà abonné historiquement, mais sans ancienne ligne d'adhésion.
    if adh.user and adh.user.subscribed_until and adh.statut != "activated":
        return True

    return False


def _formule_adhesion(adh):
    """Formule de la demande : celle saisie sur l'adhésion, sinon celle du compte, sinon par défaut."""
    for code in (adh.formule_abonnement, adh.user.formule_abonnement if adh.user else None):
        if code in FORMULES_ABONNEMENT:
            return code
    return FORMULE_ABO_DEFAUT


def _formule_choisie(adh, code):
    """Formule envoyée par le formulaire admin, ou celle de la demande si invalide."""
    return code if code in FORMULES_ABONNEMENT else _formule_adhesion(adh)


def _is_midterm_upgrade(adh, formule=None):
    """Un passage actif de la formule 49 vers celle avec téléphone, sans renouveler l'année."""
    formule = formule if formule in FORMULES_ABONNEMENT else _formule_adhesion(adh)
    if formule != FORMULE_ABO_AVEC_TELEPHONE:
        return False
    if adh.is_midterm_upgrade:
        return True

    user = adh.user
    return bool(
        adh.statut != "activated"
        and user
        and user.is_subscribed
        and user.formule_abonnement == FORMULE_ABO_SANS_TELEPHONE
        and user.subscribed_until
        and user.subscribed_until > datetime.utcnow()
    )


def _default_adhesion_amount(adh, formule=None):
    """Montant suggéré pour la facture d'adhésion (automatique mais éditable).

    1re année = tarif de la formule ; renouvellement = tarif de renouvellement de la formule.
    """
    if _is_midterm_upgrade(adh, formule):
        return None
    tarifs = FORMULES_ABONNEMENT[formule if formule in FORMULES_ABONNEMENT else _formule_adhesion(adh)]
    if _is_adhesion_renewal(adh):
        return tarifs["renouvellement"]
    return tarifs["premiere_annee"]


def _adhesion_frais_paypal(adh):
    """Frais PayPal ajoutés au montant : 3 € en 1re année, 5 € pour un renouvellement."""
    return ADHESION_FRAIS_PAYPAL_RENOUVELLEMENT if _is_adhesion_renewal(adh) else ADHESION_FRAIS_PAYPAL


def _build_adhesion_invoice_html(
    adh, amount, invoice_number, now_dt, date_debut, date_fin, paypal_email, cgu_url,
    is_midterm_upgrade=False, stripe_payment_url=None,
):
    """Construit le HTML de la facture d'adhésion (réutilisé par preview et envoi)."""
    frais_paypal = _adhesion_frais_paypal(adh)
    paypal_amount = amount + frais_paypal
    lien_stripe = stripe_payment_url if is_midterm_upgrade else STRIPE_LIENS_PAR_MONTANT.get(amount, "")
    stripe_is_subscription = not is_midterm_upgrade and amount in STRIPE_MONTANTS_ABONNEMENT
    designation = (
        "Passage à la formule avec téléphone"
        if is_midterm_upgrade else "Abonnement annuel « Appels d'offres »"
    )
    conditions_abonnement = (
        f"<li>Option téléphone activée après encaissement, jusqu'au "
        f"<strong>{date_fin.strftime('%d/%m/%Y')}</strong> ; cette facture ne prolonge pas l'échéance actuelle.</li>"
        f"<li>Au prochain renouvellement, le tarif de la formule avec téléphone sera de "
        f"<strong>{FORMULES_ABONNEMENT[FORMULE_ABO_AVEC_TELEPHONE]['renouvellement']} € TTC/an</strong>.</li>"
        if is_midterm_upgrade else
        "<li>Abonnement de <strong>12 mois</strong> à compter de la réception du paiement.</li>"
        "<li>Service activé <strong>sous 24 h</strong> après encaissement (comptez jusqu'à <strong>48 h</strong> pour un virement).</li>"
    )

    bloc_stripe = ""
    if lien_stripe:
        bloc_stripe = f"""
      <div style="background:#e8f5e9;border-left:4px solid #2e7d32;padding:16px 18px;border-radius:6px;margin:18px 0;">
        <strong style="color:#1b5e20;display:block;margin-bottom:8px;">💳 Règlement par carte bancaire (sécurisé)</strong>
        <p style="margin:0 0 12px 0;font-size:0.92rem;color:#333;">{'Souscrivez à l’abonnement annuel' if stripe_is_subscription else 'Réglez'} <strong>{amount} €</strong> par carte{'' if stripe_is_subscription else ', sans frais supplémentaires'} :</p>
        <div style="text-align:center;margin:14px 0;">
          <a href="{html.escape(lien_stripe, quote=True)}" target="_blank" rel="noopener"
             style="display:inline-block;background:#2e7d32;color:#fff;padding:14px 32px;border-radius:30px;text-decoration:none;font-weight:700;font-size:1.05rem;">
            {_libelle_carte(amount) if stripe_is_subscription else f'Payer {amount} € par carte'}
          </a>
        </div>
        <p style="margin:12px 0 0 0;font-size:0.82rem;color:#555;text-align:center;">
          Pensez à indiquer la référence <strong>{invoice_number} — {adh.nom}</strong> dans le libellé.
        </p>
      </div>
"""
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="UTF-8"></head>
<body style="font-family:Arial,Helvetica,sans-serif;background:#f4f6fa;margin:0;padding:20px;color:#333;">
  <div style="max-width:640px;margin:0 auto;background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 4px 16px rgba(0,0,0,0.08);">

    <div style="background:linear-gradient(135deg,#6a1b9a,#4a148c);color:#fff;padding:22px 28px;">
      <h2 style="margin:0;font-size:1.4rem;">Facture n° {invoice_number}</h2>
      <p style="margin:6px 0 0 0;opacity:0.9;font-size:0.95rem;">Émise le {now_dt.strftime('%d/%m/%Y')} — Spectacle'ment Vôtre</p>
    </div>

    <div style="padding:24px 28px;">
      <table style="width:100%;border-collapse:collapse;margin-bottom:18px;font-size:0.9rem;">
        <tr>
          <td style="vertical-align:top;padding:4px 0;color:#666;width:50%;">
            <strong style="color:#333;">ÉMETTEUR</strong><br>
            <strong>Spectacle'ment Vôtre</strong><br>
            <span style="color:#999;font-size:0.82rem;"> — Association loi 1901</span><br>
            SIRET : 434 739 769 00058<br>
            8 rue du chateau <br> 
            11170 Villespy<br>
            Tél : 06 76 07 01 79<br>
             
          </td>
          <td style="vertical-align:top;padding:4px 0;color:#666;padding-left:16px;">
            <strong style="color:#333;">DESTINATAIRE</strong><br>
            <strong>{adh.nom}</strong><br>
            {adh.email}<br>
            {adh.telephone}
          </td>
        </tr>
      </table>

      <table style="width:100%;border-collapse:collapse;margin:20px 0;">
        <thead>
          <tr style="background:#f3e5f5;">
            <th style="padding:10px 12px;text-align:left;border-bottom:2px solid #ce93d8;font-size:0.88rem;color:#4a148c;">Désignation</th>
            <th style="padding:10px 12px;text-align:right;border-bottom:2px solid #ce93d8;font-size:0.88rem;color:#4a148c;width:120px;">Montant</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td style="padding:12px;border-bottom:1px solid #e0e0e0;">
              <strong>{designation}</strong><br>
              <span style="color:#666;font-size:0.85rem;">Plateforme Spectacle'ment VØtre<br>Période : du {date_debut.strftime('%d/%m/%Y')} au {date_fin.strftime('%d/%m/%Y')}</span>
            </td>
            <td style="padding:12px;border-bottom:1px solid #e0e0e0;text-align:right;font-weight:700;">{amount} €</td>
          </tr>
          <tr>
            <td style="padding:8px 12px;color:#777;font-size:0.82rem;font-style:italic;">TVA non applicable, art. 293 B du CGI (association loi 1901)</td>
            <td style="padding:8px 12px;text-align:right;color:#777;font-size:0.82rem;">—</td>
          </tr>
          <tr>
            <td style="padding:14px 12px;background:#f3e5f5;color:#4a148c;font-size:1rem;"><strong>TOTAL À PAYER</strong></td>
            <td style="padding:14px 12px;background:#f3e5f5;text-align:right;font-weight:800;color:#4a148c;font-size:1.1rem;">{amount} €</td>
          </tr>
        </tbody>
      </table>

      {bloc_stripe}
      <div style="background:#e3f2fd;border-left:4px solid #1976d2;padding:16px 18px;border-radius:6px;margin:18px 0;">
        <strong style="color:#1565c0;display:block;margin-bottom:8px;">💳 Règlement par PayPal (le plus rapide — 1 clic)</strong>
        <p style="margin:0 0 12px 0;font-size:0.92rem;color:#333;">Cliquez sur le bouton ci-dessous pour régler <strong>{paypal_amount} €</strong> en 1 clic : {amount} € + {frais_paypal} € de frais PayPal. Le montant est pré-rempli automatiquement.</p>
        <div style="text-align:center;margin:14px 0;">
          <a href="https://paypal.me/SpectaclementVotre/{paypal_amount}EUR" target="_blank" rel="noopener"
             style="display:inline-block;background:linear-gradient(135deg,#003087,#009cde);color:#fff;padding:14px 32px;border-radius:30px;text-decoration:none;font-weight:700;font-size:1.05rem;box-shadow:0 3px 10px rgba(0,48,135,0.3);">
            Payer {paypal_amount} € avec <span style="font-style:italic;letter-spacing:-0.5px;">PayPal</span>
          </a>
        </div>
        <p style="margin:12px 0 0 0;font-size:0.82rem;color:#555;text-align:center;">
          Lien direct : <a href="https://paypal.me/SpectaclementVotre/{paypal_amount}EUR" target="_blank" rel="noopener" style="color:#1565c0;">paypal.me/SpectaclementVotre/{paypal_amount}EUR</a><br>
          Pensez à indiquer la référence <strong>{invoice_number} — {adh.nom}</strong> dans le libellé.
        </p>
      </div>

      <div style="background:#f3e5f5;border-left:4px solid #6a1b9a;padding:16px 18px;border-radius:6px;margin:18px 0;">
        <strong style="color:#4a148c;display:block;margin-bottom:8px;">🏦 Règlement par virement bancaire</strong>
        <p style="margin:0 0 10px 0;font-size:0.92rem;color:#333;">Vous pouvez également régler <strong>{amount} €</strong> par virement SEPA sur notre compte (sans frais PayPal) :</p>
        <table style="width:100%;border-collapse:collapse;background:#fff;border-radius:6px;border:1px solid #ce93d8;overflow:hidden;font-size:0.88rem;">
          <tr>
            <td style="padding:8px 12px;color:#666;border-bottom:1px solid #f0e0f5;width:120px;">Titulaire</td>
            <td style="padding:8px 12px;border-bottom:1px solid #f0e0f5;font-weight:600;">Spectacle'ment Vôtre</td>
          </tr>
          <tr>
            <td style="padding:8px 12px;color:#666;border-bottom:1px solid #f0e0f5;">IBAN</td>
            <td style="padding:8px 12px;border-bottom:1px solid #f0e0f5;font-family:monospace;font-weight:600;color:#4a148c;">FR63 3000 2040 6800 0007 9115 E59</td>
          </tr>
          <tr>
            <td style="padding:8px 12px;color:#666;border-bottom:1px solid #f0e0f5;">BIC</td>
            <td style="padding:8px 12px;border-bottom:1px solid #f0e0f5;font-family:monospace;font-weight:600;color:#4a148c;">CRLYFRPP</td>
          </tr>
          <tr>
            <td style="padding:8px 12px;color:#666;">Banque</td>
            <td style="padding:8px 12px;">LCL — Ramonville Saint-Agne</td>
          </tr>
        </table>
        <p style="margin:10px 0 0 0;font-size:0.82rem;color:#555;">Merci d'indiquer la référence <strong>{invoice_number} — {adh.nom}</strong> dans le libellé du virement.</p>
        <p style="margin:8px 0 0 0;font-size:0.82rem;color:#555;">⏱️ Un virement peut prendre <strong>jusqu'à 48 h</strong> avant d'apparaître sur notre compte. Dès que vous l'avez effectué, merci de nous prévenir par e-mail à <a href="mailto:laureline@spectacleanimation.fr" style="color:#6a1b9a;">laureline@spectacleanimation.fr</a> en indiquant la référence.</p>
      </div>

      <div style="background:#fff3e0;border-left:4px solid #ff9800;padding:14px 18px;border-radius:6px;margin:18px 0;font-size:0.88rem;color:#555;line-height:1.6;">
        <strong style="color:#e65100;display:block;margin-bottom:6px;">📜 Conditions essentielles</strong>
        <ul style="margin:0;padding-left:18px;">
          {conditions_abonnement}
          <li>Accès complet aux appels d'offres déposés par les organisateurs (mairies, écoles, CSE…).</li>
          <li>Résiliation libre à tout moment (pas de reconduction tacite automatique).</li>
          <li>Conditions complètes : <a href="{cgu_url}" style="color:#1976d2;">{cgu_url}</a></li>
        </ul>
      </div>

      <p style="margin-top:24px;color:#555;font-size:0.88rem;line-height:1.5;">
        En cas de question, contactez-nous à <a href="mailto:laureline@spectacleanimation.fr" style="color:#1976d2;">laureline@spectacleanimation.fr</a> ou au <strong>06 76 07 01 79</strong>.
      </p>
      <p style="color:#333;font-size:0.92rem;">Cordialement,<br>L'équipe <strong>Spectacle'ment Vôtre</strong></p>
    </div>

    <div style="background:#f5f5f5;padding:12px 28px;font-size:0.72rem;color:#888;text-align:center;line-height:1.5;">
      Spectacle'ment Vôtre · SIRET 434 739 769 00058 · Association loi 1901 non assujettie à la TVA
    </div>
  </div>
</body></html>"""


def _next_invoice_number(now_dt):
    """Génère le prochain numéro de facture au format YYYY-MM-{YYYY+1}-NNN."""
    periode = f"{now_dt.year}-{now_dt.month:02d}-{now_dt.year + 1}"
    existing = Adhesion.query.filter(Adhesion.invoice_number.like(f"{periode}-%")).count()
    return f"{periode}-{(existing + 1):03d}"


@app.route("/admin/adhesions/<int:adhesion_id>/preview-invoice", methods=["GET"])
@login_required
@admin_required
def admin_adhesion_preview_invoice(adhesion_id):
    """Affiche l'aperçu de la facture avant envoi (prévisualisation)."""
    adh = Adhesion.query.get_or_404(adhesion_id)
    formule = _formule_choisie(adh, (request.args.get("formule") or "").strip())
    is_midterm_upgrade = _is_midterm_upgrade(adh, formule)
    default_amount = _default_adhesion_amount(adh, formule)
    try:
        amount_raw = (request.args.get("amount") or "").strip()
        amount = int(amount_raw) if amount_raw else (adh.invoice_amount or default_amount)
    except (ValueError, TypeError):
        amount = default_amount
    if amount is not None and (amount <= 0 or amount > 10000):
        amount = default_amount
    if amount is None:
        flash("Pour un passage en cours d'abonnement, saisissez le montant au prorata avant l'aperçu.", "warning")
        return redirect(url_for("admin_adhesions"))

    now = datetime.utcnow()
    if is_midterm_upgrade:
        date_fin = adh.upgrade_until or (adh.user.subscribed_until if adh.user else None)
        if not date_fin or date_fin <= now:
            flash("L'abonnement actuel est arrivé à échéance : préparez une facture de renouvellement.", "warning")
            return redirect(url_for("admin_adhesions"))
    else:
        date_fin = None
    invoice_number = adh.invoice_number or _next_invoice_number(now)
    date_debut = now
    if date_fin is None:
        try:
            date_fin = now.replace(year=now.year + 1)
        except ValueError:
            date_fin = now + timedelta(days=365)
    paypal_email = "jsautrez@yahoo.fr"
    cgu_url = url_for("cgu", _external=True) if "cgu" in current_app.view_functions else "https://spectacleanimation.fr/cgu"

    invoice_html = _build_adhesion_invoice_html(
        adh, amount, invoice_number, now, date_debut, date_fin, paypal_email, cgu_url,
        is_midterm_upgrade=is_midterm_upgrade,
        stripe_payment_url=adh.stripe_payment_url if amount == adh.invoice_amount else None,
    )

    return render_template(
        "admin_adhesion_preview_invoice.html",
        adh=adh,
        amount=amount,
        formule=formule,
        is_midterm_upgrade=is_midterm_upgrade,
        formules=FORMULES_ABONNEMENT,
        montants_formules={code: _default_adhesion_amount(adh, code) for code in FORMULES_ABONNEMENT},
        invoice_number=invoice_number,
        invoice_number_is_temporary=(not adh.invoice_number),
        invoice_html=invoice_html,
        user=current_user(),
    )


@app.route("/admin/adhesions/<int:adhesion_id>/invoice.pdf", methods=["GET"])
@login_required
@admin_required
def admin_adhesion_download_invoice_pdf(adhesion_id):
    """Télécharge la facture au format PDF (pour archivage admin).

    Si la facture a déjà été envoyée, régénère le même PDF avec le numéro figé.
    Sinon, génère un PDF d'aperçu avec un numéro provisoire.
    """
    adh = Adhesion.query.get_or_404(adhesion_id)
    formule = _formule_choisie(adh, (request.args.get("formule") or "").strip())
    is_midterm_upgrade = _is_midterm_upgrade(adh, formule)
    if is_midterm_upgrade and not adh.stripe_payment_url:
        flash("Le PDF sera disponible après la création du lien carte lors de l'envoi.", "warning")
        return redirect(url_for("admin_adhesions"))
    default_amount = _default_adhesion_amount(adh, formule)
    try:
        amount_raw = (request.args.get("amount") or "").strip()
        amount = int(amount_raw) if amount_raw else (adh.invoice_amount or default_amount)
    except (ValueError, TypeError):
        amount = adh.invoice_amount or default_amount
    if amount is not None and (amount <= 0 or amount > 10000):
        amount = default_amount
    if amount is None:
        flash("Le montant au prorata doit être défini avant le téléchargement de la facture.", "warning")
        return redirect(url_for("admin_adhesions"))

    now = adh.invoice_sent_at or datetime.utcnow()
    invoice_number = adh.invoice_number or _next_invoice_number(now)
    date_debut = now
    date_fin = adh.upgrade_until if is_midterm_upgrade else None
    if date_fin is None:
        try:
            date_fin = now.replace(year=now.year + 1)
        except ValueError:
            date_fin = now + timedelta(days=365)
    paypal_email = "jsautrez@yahoo.fr"
    cgu_url = url_for("cgu", _external=True) if "cgu" in current_app.view_functions else "https://spectacleanimation.fr/cgu"

    html = _build_adhesion_invoice_html(
        adh, amount, invoice_number, now, date_debut, date_fin, paypal_email, cgu_url,
        is_midterm_upgrade=is_midterm_upgrade,
        stripe_payment_url=adh.stripe_payment_url if amount == adh.invoice_amount else None,
    )

    try:
        from weasyprint import HTML  # type: ignore
        pdf_bytes = HTML(string=html).write_pdf()
    except Exception as e:
        current_app.logger.warning(f"[ADHESION FACTURE PDF] Génération impossible : {e}")
        flash(f"Impossible de générer le PDF : {e}", "danger")
        return redirect(url_for("admin_adhesions"))

    from flask import Response
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="facture-{invoice_number}.pdf"',
        },
    )


@app.route("/admin/adhesions/export.csv", methods=["GET"])
@login_required
@admin_required
def admin_adhesions_export_csv():
    """Export CSV compta de toutes les factures émises (format Excel/LibreOffice).

    Paramètres optionnels :
      ?year=2026     → filtre par année d'émission
      ?statut=activated → filtre par statut
    """
    import csv as _csv
    import io

    year_filter = (request.args.get("year") or "").strip()
    statut_filter = (request.args.get("statut") or "").strip()

    q = Adhesion.query.filter(Adhesion.invoice_number.isnot(None))
    if statut_filter in ("pending", "contacted", "activated", "rejected"):
        q = q.filter(Adhesion.statut == statut_filter)
    if year_filter.isdigit() and len(year_filter) == 4:
        q = q.filter(Adhesion.invoice_number.like(f"{year_filter}-%"))
    adhesions = q.order_by(Adhesion.invoice_sent_at.asc()).all()

    output = io.StringIO()
    # BOM UTF-8 pour qu'Excel ouvre proprement les accents
    output.write("\ufeff")
    writer = _csv.writer(output, delimiter=";", quoting=_csv.QUOTE_MINIMAL)
    writer.writerow([
        "Date d'émission",
        "N° facture",
        "Client (nom)",
        "Email",
        "Téléphone",
        "Montant HT",
        "TVA",
        "Montant TTC",
        "Statut",
        "Date de contact",
        "Date d'activation",
        "Compte utilisateur",
        "Abonnement valable jusqu'au",
        "Notes admin",
    ])
    for a in adhesions:
        montant = a.invoice_amount or 0
        writer.writerow([
            a.invoice_sent_at.strftime("%d/%m/%Y") if a.invoice_sent_at else "",
            a.invoice_number or "",
            a.nom or "",
            a.email or "",
            a.telephone or "",
            f"{montant:.2f}".replace(".", ","),  # format FR (virgule)
            "0,00",  # TVA non applicable
            f"{montant:.2f}".replace(".", ","),
            {"pending": "En attente", "contacted": "Contacté", "activated": "Activé", "rejected": "Rejeté"}.get(a.statut, a.statut or ""),
            a.contacted_at.strftime("%d/%m/%Y") if a.contacted_at else "",
            a.activated_at.strftime("%d/%m/%Y") if a.activated_at else "",
            a.user.username if a.user else "",
            a.user.subscribed_until.strftime("%d/%m/%Y") if (a.user and a.user.subscribed_until) else "",
            (a.notes_admin or "").replace("\n", " ")[:500],
        ])

    csv_bytes = output.getvalue().encode("utf-8")
    output.close()

    filename_year = year_filter or "toutes-annees"
    filename = f"factures-adhesions-{filename_year}.csv"

    from flask import Response
    return Response(
        csv_bytes,
        mimetype="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@app.route("/admin/adhesions/<int:adhesion_id>/send-invoice", methods=["POST"])
@login_required
@admin_required
def admin_adhesion_send_invoice(adhesion_id):
    """Envoie par email la facture + lien PayPal à l'adhérent.

    - Génère un numéro de facture au format YYYY-MM-{YYYY+1}-NNN (période couverte + séquence).
    - Enregistre le numéro, l'horodatage d'envoi et le montant sur l'Adhesion.
    - Passe automatiquement le statut à « contacted ».
    - BCC vers l'admin pour archivage.
    """
    adh = Adhesion.query.filter_by(id=adhesion_id).with_for_update().first_or_404()
    formule = _formule_choisie(adh, (request.form.get("formule") or "").strip())
    is_midterm_upgrade = _is_midterm_upgrade(adh, formule)
    default_amount = _default_adhesion_amount(adh, formule)

    try:
        amount_raw = (request.form.get("amount") or "").strip()
        amount = int(amount_raw) if amount_raw else (adh.invoice_amount or default_amount)
    except (ValueError, TypeError):
        amount = adh.invoice_amount or default_amount
    if amount is not None and (amount <= 0 or amount > 10000):
        amount = default_amount
    if amount is None:
        flash("Saisissez le montant décidé pour le passage au prorata avant l'envoi.", "warning")
        return redirect(url_for("admin_adhesions"))

    now = datetime.utcnow()
    if adh.is_midterm_upgrade and formule != FORMULE_ABO_AVEC_TELEPHONE:
        flash("Cette facture concerne le passage à la formule avec téléphone et ne peut pas changer de formule.", "warning")
        return redirect(url_for("admin_adhesions"))
    if is_midterm_upgrade:
        date_fin = adh.upgrade_until or (adh.user.subscribed_until if adh.user else None)
        if not date_fin or date_fin <= now:
            flash("L'abonnement actuel est arrivé à échéance : préparez une facture de renouvellement.", "warning")
            return redirect(url_for("admin_adhesions"))
        if adh.invoice_number and not adh.is_midterm_upgrade:
            flash("Cette demande possède déjà une facture. Créez une nouvelle demande pour le changement de formule.", "warning")
            return redirect(url_for("admin_adhesions"))
        if adh.stripe_idempotency_token and amount != adh.invoice_amount:
            flash("Le montant de cette facture de changement est figé. Créez une nouvelle demande si nécessaire.", "warning")
            return redirect(url_for("admin_adhesions"))
        if not current_app.config.get("STRIPE_SECRET_KEY", "").strip():
            flash("Impossible d'envoyer la facture : la clé Stripe n'est pas configurée.", "danger")
            return redirect(url_for("admin_adhesions"))
        if not getattr(current_app, "mail", None):
            flash("Impossible d'envoyer la facture : le service mail n'est pas configuré.", "danger")
            return redirect(url_for("admin_adhesions"))
        adh.is_midterm_upgrade = True
        adh.upgrade_until = date_fin
    else:
        date_fin = None
        adh.is_midterm_upgrade = False
        adh.upgrade_until = None

    # Génération du numéro si pas déjà présent
    if not adh.invoice_number:
        adh.invoice_number = _next_invoice_number(now)

    adh.invoice_amount = amount
    adh.formule_abonnement = formule
    if is_midterm_upgrade and not adh.stripe_payment_url:
        if not adh.stripe_idempotency_token:
            adh.stripe_idempotency_token = secrets.token_hex(16)
        db.session.commit()
        try:
            adh.stripe_payment_url = _create_upgrade_stripe_link(adh, amount)
        except (requests.RequestException, ValueError) as error:
            current_app.logger.warning(
                "[ADHESION STRIPE] Création du lien impossible pour la demande %s (%s)",
                adh.id, type(error).__name__,
            )
            flash("Impossible de créer le lien de paiement par carte Stripe. Vérifiez la configuration et réessayez.", "danger")
            return redirect(url_for("admin_adhesions"))
        db.session.commit()
    adh.invoice_sent_at = now

    date_debut = now
    if date_fin is None:
        try:
            date_fin = now.replace(year=now.year + 1)
        except ValueError:
            date_fin = now + timedelta(days=365)

    paypal_email = "jsautrez@yahoo.fr"
    cgu_url = url_for("cgu", _external=True) if "cgu" in current_app.view_functions else "https://spectacleanimation.fr/cgu"

    html = _build_adhesion_invoice_html(
        adh, amount, adh.invoice_number, now, date_debut, date_fin, paypal_email, cgu_url,
        is_midterm_upgrade=is_midterm_upgrade,
        stripe_payment_url=adh.stripe_payment_url,
    )

    # Génération PDF (en pièce jointe) — fallback silencieux si WeasyPrint non dispo
    pdf_bytes = None
    try:
        from weasyprint import HTML  # type: ignore
        pdf_bytes = HTML(string=html).write_pdf()
        current_app.logger.info(f"[ADHESION FACTURE] PDF généré ({len(pdf_bytes)} octets)")
    except Exception as pdf_err:
        current_app.logger.warning(f"[ADHESION FACTURE] Génération PDF impossible (WeasyPrint) : {pdf_err}")

    admin_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
    try:
        if hasattr(current_app, "mail") and current_app.mail:
            msg = MailMessage(
                subject=f"[Facture {adh.invoice_number}] Abonnement Appels d'offres — Spectacle'ment VØtre",
                recipients=[adh.email],
                bcc=[admin_addr] if admin_addr else None,
            )
            msg.html = html
            if pdf_bytes:
                msg.attach(
                    filename=f"facture-{adh.invoice_number}.pdf",
                    content_type="application/pdf",
                    data=pdf_bytes,
                )
            current_app.mail.send(msg)
            _pdf_info = "(avec PDF joint)" if pdf_bytes else "(sans PDF — HTML uniquement)"
            current_app.logger.info(f"[ADHESION FACTURE] ✓ Envoyée à {adh.email} (n° {adh.invoice_number}, {amount} €) {_pdf_info}")
    except Exception as e:
        current_app.logger.error(f"[ADHESION FACTURE] Envoi email échoué : {e}")
        flash(f"Erreur d'envoi de l'email : {e}", "danger")
        db.session.rollback()
        return redirect(url_for("admin_adhesions"))

    if adh.statut == "pending":
        adh.statut = "contacted"
        adh.contacted_at = now

    db.session.commit()
    flash(f"✓ Facture n° {adh.invoice_number} envoyée à {adh.email} ({amount} €).", "success")
    return redirect(url_for("admin_adhesions"))

# =====================================================================
# Phase 5 : Fonctionnalités Avancées
# =====================================================================

# ── 5.1  Système de notation / avis ─────────────────────────────────

@app.route("/show/<int:show_id>/review", methods=["POST"])
@login_required
def submit_review(show_id):
    """Soumettre un avis sur un spectacle. Réservé aux organisateurs connectés (mairies, écoles…) : les compagnies ne peuvent pas noter. Le nom affiché est celui du compte."""
    show = Show.query.get_or_404(show_id)
    if not show.approved:
        abort(404)

    _show_url = url_for("show_detail_seo", slug=show_slug(show))

    u = current_user()
    if not u:
        flash("Veuillez vous connecter pour laisser un avis.", "warning")
        return redirect(url_for("login", next=_show_url))
    if not u.is_organisateur:
        flash("Seuls les organisateurs peuvent laisser un avis. Les compagnies ne peuvent pas noter les spectacles.", "warning")
        return redirect(_show_url)
    author = (u.raison_sociale or u.username or "").strip()
    rating_str = request.form.get("rating", "")
    comment = request.form.get("comment", "").strip()

    # Validation
    if not rating_str.isdigit() or not (1 <= int(rating_str) <= 5):
        flash("Merci de sélectionner une note entre 1 et 5 étoiles.", "warning")
        return redirect(_show_url)

    # Limiter le commentaire
    if len(comment) > 1000:
        comment = comment[:1000]

    review = Review(
        show_id=show_id,
        user_id=u.id,
        author_name=author,
        rating=int(rating_str),
        comment=comment or None,
        approved=False,  # Modération admin requise
    )
    db.session.add(review)
    db.session.commit()

    # Notification au propriétaire du spectacle
    if show.user_id:
        notif = Notification(
            user_id=show.user_id,
            type="review",
            title="Nouvel avis sur votre spectacle",
            body=f"{author} a laissé un avis {int(rating_str)}★ sur « {show.title} » (en attente de modération).",
            link=_show_url,
        )
        db.session.add(notif)
        db.session.commit()

    # Email à l'admin pour signaler le nouvel avis à modérer
    if getattr(current_app, "mail", None) and current_app.config.get("MAIL_USERNAME") and current_app.config.get("MAIL_PASSWORD") and MailMessage is not None:
        try:
            to_addr = current_app.config.get("MAIL_DEFAULT_SENDER") or current_app.config.get("MAIL_USERNAME")
            note = int(rating_str)
            stars = "★" * note + "☆" * (5 - note)
            body_text = (
                f"Un nouvel avis vient d'être déposé (en attente de modération) :\n\n"
                f"Spectacle   : {show.title}\n"
                f"Auteur      : {author}\n"
                f"Note        : {stars} ({note}/5)\n"
                f"Commentaire :\n{comment or '(aucun commentaire)'}\n\n"
                f"→ Modérer  : {url_for('admin_reviews', _external=True)}\n"
                f"→ Fiche    : {url_for('show_detail_seo', slug=show_slug(show), _external=True)}\n"
            )
            msg = MailMessage(subject=f"[Avis {note}★] {show.title}", recipients=[to_addr])  # type: ignore[arg-type]
            msg.body = body_text  # type: ignore[assignment]
            current_app.mail.send(msg)  # type: ignore[attr-defined]
            current_app.logger.info(f"[MAIL] ✓ Email admin envoyé pour nouvel avis (show_id={show_id}, note={note})")
        except Exception as e:
            current_app.logger.error(f"[MAIL] ✗ Envoi email admin (nouvel avis) impossible: {e}")

    flash("Merci pour votre avis ! Il sera visible après validation par notre équipe.", "success")
    return redirect(_show_url)


@app.route("/admin/reviews")
@login_required
@admin_required
def admin_reviews():
    """Gestion des avis (modération)."""
    pending = Review.query.filter_by(approved=False).order_by(Review.created_at.desc()).all()
    approved = Review.query.filter_by(approved=True).order_by(Review.created_at.desc()).limit(50).all()
    return render_template("admin_reviews.html", user=current_user(), pending=pending, approved=approved)


@app.route("/admin/reviews/<int:review_id>/approve", methods=["POST"])
@login_required
@admin_required
def admin_approve_review(review_id):
    """Approuver un avis."""
    review = Review.query.get_or_404(review_id)
    review.approved = True
    db.session.commit()
    flash("Avis approuvé et publié.", "success")
    return redirect(url_for("admin_reviews"))


@app.route("/admin/reviews/<int:review_id>/delete", methods=["POST"])
@login_required
@admin_required
def admin_delete_review(review_id):
    """Supprimer un avis."""
    review = Review.query.get_or_404(review_id)
    db.session.delete(review)
    db.session.commit()
    flash("Avis supprimé.", "success")
    return redirect(url_for("admin_reviews"))


# ── 5.2  Messagerie interne ─────────────────────────────────────────

@app.route("/messages")
@login_required
def messages_inbox():
    """Boîte de réception — toutes les conversations de l'utilisateur."""
    u = current_user()
    conversations = Conversation.query.filter(
        db.or_(Conversation.user1_id == u.id, Conversation.user2_id == u.id)
    ).order_by(Conversation.updated_at.desc()).all()

    # Enrichir chaque conversation avec le dernier message et le compteur de non-lus
    conv_data = []
    for c in conversations:
        other = c.user2 if c.user1_id == u.id else c.user1
        last_msg = Message.query.filter_by(conversation_id=c.id).order_by(Message.created_at.desc()).first()
        unread = Message.query.filter(
            Message.conversation_id == c.id,
            Message.sender_id != u.id,
            Message.read_at.is_(None),
        ).count()
        conv_data.append({"conv": c, "other": other, "last_msg": last_msg, "unread": unread})

    return render_template("messages_inbox.html", user=u, conversations=conv_data)


@app.route("/messages/<int:conv_id>", methods=["GET", "POST"])
@login_required
def messages_thread(conv_id):
    """Afficher / envoyer un message dans une conversation."""
    u = current_user()
    conv = Conversation.query.get_or_404(conv_id)

    # Sécurité : seuls les deux participants
    if u.id not in (conv.user1_id, conv.user2_id):
        abort(403)

    other = conv.user2 if conv.user1_id == u.id else conv.user1

    if request.method == "POST":
        content = request.form.get("content", "").strip()
        if content and len(content) <= 2000:
            msg = Message(conversation_id=conv.id, sender_id=u.id, content=content)
            db.session.add(msg)
            conv.updated_at = datetime.utcnow()
            # Notification pour le destinataire
            notif = Notification(
                user_id=other.id,
                type="message",
                title=f"Nouveau message de {u.raison_sociale or u.username}",
                body=content[:100] + ("…" if len(content) > 100 else ""),
                link=url_for("messages_thread", conv_id=conv.id),
            )
            db.session.add(notif)
            db.session.commit()
        return redirect(url_for("messages_thread", conv_id=conv.id))

    # Marquer les messages reçus comme lus
    Message.query.filter(
        Message.conversation_id == conv.id,
        Message.sender_id != u.id,
        Message.read_at.is_(None),
    ).update({"read_at": datetime.utcnow()})
    db.session.commit()

    messages_list = Message.query.filter_by(conversation_id=conv.id).order_by(Message.created_at.asc()).all()
    return render_template("messages_thread.html", user=u, conv=conv, other=other, messages=messages_list)


@app.route("/messages/new/<int:recipient_id>", methods=["GET", "POST"])
@login_required
def messages_new(recipient_id):
    """Créer ou reprendre une conversation avec un utilisateur."""
    u = current_user()
    recipient = User.query.get_or_404(recipient_id)

    if u.id == recipient.id:
        flash("Vous ne pouvez pas vous envoyer un message.", "warning")
        return redirect(url_for("messages_inbox"))

    # Vérifier s'il existe déjà une conversation entre ces deux utilisateurs
    existing = Conversation.query.filter(
        db.or_(
            db.and_(Conversation.user1_id == u.id, Conversation.user2_id == recipient.id),
            db.and_(Conversation.user1_id == recipient.id, Conversation.user2_id == u.id),
        )
    ).first()

    if existing:
        if request.method == "POST":
            content = request.form.get("content", "").strip()
            if content and len(content) <= 2000:
                msg = Message(conversation_id=existing.id, sender_id=u.id, content=content)
                db.session.add(msg)
                existing.updated_at = datetime.utcnow()
                db.session.add(Notification(user_id=recipient.id, type="message",
                    title=f"Nouveau message de {u.raison_sociale or u.username}",
                    body=content[:100], link=url_for("messages_thread", conv_id=existing.id)))
                db.session.commit()
            return redirect(url_for("messages_thread", conv_id=existing.id))
        return redirect(url_for("messages_thread", conv_id=existing.id))

    if request.method == "POST":
        content = request.form.get("content", "").strip()
        subject = request.form.get("subject", "").strip() or None
        show_id = request.args.get("show_id", type=int)
        if content and len(content) <= 2000:
            conv = Conversation(user1_id=u.id, user2_id=recipient.id, show_id=show_id, subject=subject)
            db.session.add(conv)
            db.session.flush()
            msg = Message(conversation_id=conv.id, sender_id=u.id, content=content)
            db.session.add(msg)
            db.session.add(Notification(user_id=recipient.id, type="message",
                title=f"Nouveau message de {u.raison_sociale or u.username}",
                body=content[:100], link=url_for("messages_thread", conv_id=conv.id)))
            db.session.commit()
            return redirect(url_for("messages_thread", conv_id=conv.id))

    show_id = request.args.get("show_id", type=int)
    show = Show.query.get(show_id) if show_id else None
    return render_template("messages_new.html", user=u, recipient=recipient, show=show)


# ── 5.3  Analytics avancé ───────────────────────────────────────────

@app.route("/admin/fix-encoding")
@login_required
@admin_required
def admin_fix_encoding():
    """Corrige le mojibake (Île-de-France etc.) dans la base de données."""
    from models.models import DemandeAnimation
    fixed = 0
    for d in DemandeAnimation.query.all():
        for field in ['lieu_ville', 'region']:
            val = getattr(d, field, None)
            if not val:
                continue
            new_val = val
            # Cas: premier caractère est chr(0xce) = 'Î' stocké sans le 'I' (latin-1 tronqué)
            if new_val and ord(new_val[0]) == 0xce and not new_val.startswith('I'):
                new_val = 'Î' + new_val[1:]
            # Cas: mojibake classique (UTF-8 lu comme Latin-1)
            if new_val and ('Ã' in new_val or 'Â' in new_val):
                try:
                    new_val = new_val.encode('latin-1').decode('utf-8')
                except Exception:
                    pass
            # Cas: lieu_ville contient "Ville · Région" (autocomplete navigateur)
            if field == 'lieu_ville' and new_val and '·' in new_val:
                new_val = new_val.split('·')[0].strip()
            if new_val != val:
                setattr(d, field, new_val)
                fixed += 1
    db.session.commit()
    flash(f"✅ {fixed} champ(s) corrigé(s) dans la base.", "success")
    return redirect(url_for("admin_demandes_animation"))

@app.route("/admin/analytics")
@login_required
@admin_required
def admin_analytics():
    """Dashboard analytics business."""
    from sqlalchemy import func
    from models.models import DemandeAnimation

    u = current_user()
    today = datetime.utcnow().date()

    # KPIs
    total_users = User.query.count()
    total_shows = Show.query.filter_by(approved=True).count()
    total_demandes = DemandeAnimation.query.count()
    total_reviews = Review.query.filter_by(approved=True).count()
    total_messages = Message.query.count()

    # Vues des 30 derniers jours
    thirty_days_ago = datetime.utcnow() - timedelta(days=30)
    total_views_30d = ShowView.query.filter(ShowView.created_at >= thirty_days_ago).count()

    # Top 10 spectacles les plus vus
    top_shows = db.session.query(
        Show.id, Show.title, Show.raison_sociale,
        func.count(ShowView.id).label("views")
    ).join(ShowView, ShowView.show_id == Show.id).group_by(
        Show.id, Show.title, Show.raison_sociale
    ).order_by(func.count(ShowView.id).desc()).limit(10).all()

    # Top spectacles par note moyenne
    top_rated = db.session.query(
        Show.id, Show.title,
        func.avg(Review.rating).label("avg_rating"),
        func.count(Review.id).label("review_count")
    ).join(Review, Review.show_id == Show.id).filter(
        Review.approved.is_(True)
    ).group_by(Show.id, Show.title).having(
        func.count(Review.id) >= 1
    ).order_by(func.avg(Review.rating).desc()).limit(10).all()

    # Inscriptions par mois (6 derniers mois)
    six_months_ago = datetime.utcnow() - timedelta(days=180)
    monthly_users = db.session.query(
        func.date_trunc('month', User.created_at).label("month"),
        func.count(User.id)
    ).filter(User.created_at >= six_months_ago).group_by("month").order_by("month").all()

    return render_template("admin_analytics.html", user=u,
        total_users=total_users, total_shows=total_shows,
        total_demandes=total_demandes, total_reviews=total_reviews,
        total_messages=total_messages, total_views_30d=total_views_30d,
        top_shows=top_shows, top_rated=top_rated, monthly_users=monthly_users)


@app.route("/my-analytics")
@login_required
def my_analytics():
    """Analytics pour une compagnie (ses propres spectacles)."""
    from sqlalchemy import func

    u = current_user()
    my_shows = Show.query.filter_by(user_id=u.id).all()
    show_ids = [s.id for s in my_shows]

    if not show_ids:
        return render_template("my_analytics.html", user=u, my_shows=[], stats={})

    thirty_days_ago = datetime.utcnow() - timedelta(days=30)
    # Vues par spectacle (30j)
    views_by_show = dict(db.session.query(
        ShowView.show_id, func.count(ShowView.id)
    ).filter(ShowView.show_id.in_(show_ids), ShowView.created_at >= thirty_days_ago
    ).group_by(ShowView.show_id).all())

    # Avis par spectacle
    reviews_by_show = dict(db.session.query(
        Review.show_id, func.count(Review.id)
    ).filter(Review.show_id.in_(show_ids), Review.approved.is_(True)
    ).group_by(Review.show_id).all())

    # Note moyenne par spectacle
    avg_by_show = dict(db.session.query(
        Review.show_id, func.avg(Review.rating)
    ).filter(Review.show_id.in_(show_ids), Review.approved.is_(True)
    ).group_by(Review.show_id).all())

    stats = {}
    for s in my_shows:
        stats[s.id] = {
            "views_30d": views_by_show.get(s.id, 0),
            "reviews": reviews_by_show.get(s.id, 0),
            "avg_rating": round(float(avg_by_show.get(s.id, 0)), 1),
        }

    total_views = sum(v for v in views_by_show.values())
    total_reviews = sum(v for v in reviews_by_show.values())

    return render_template("my_analytics.html", user=u, my_shows=my_shows, stats=stats,
                           total_views=total_views, total_reviews=total_reviews)


# ── 5.4  Notifications ──────────────────────────────────────────────

@app.route("/notifications")
@login_required
def notifications_page():
    """Page de toutes les notifications."""
    u = current_user()
    notifs = Notification.query.filter_by(user_id=u.id).order_by(Notification.created_at.desc()).limit(50).all()
    # Marquer comme lues
    Notification.query.filter_by(user_id=u.id, read=False).update({"read": True})
    db.session.commit()
    return render_template("notifications.html", user=u, notifications=notifs)


@app.route("/api/notifications/count")
def notifications_count():
    """API JSON — nombre de notifications non lues (pour le badge header)."""
    u = current_user()
    if not u:
        return {"unread": 0}
    count = Notification.query.filter_by(user_id=u.id, read=False).count()
    return {"unread": count}


@app.route("/api/notifications/unread-messages")
def unread_messages_count():
    """API JSON — nombre de messages non lus."""
    u = current_user()
    if not u:
        return {"unread": 0}
    count = Message.query.join(Conversation).filter(
        db.or_(Conversation.user1_id == u.id, Conversation.user2_id == u.id),
        Message.sender_id != u.id,
        Message.read_at.is_(None),
    ).count()
    return {"unread": count}

# -----------------------------------------------------
# Point d'entrée pour le serveur de développement local
# -----------------------------------------------------
if __name__ == "__main__":
    app.run(debug=True, host="127.0.0.1", port=5000)

# ---------------------------------------------
# Adresse email admin utilisée pour l'envoi des mails
# Toutes les notifications administratives seront envoyées à :
# contac@spectacleanimation.fr
# ---------------------------------------------
import os
from pathlib import Path

class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-key")
    INSTANCE_PATH = os.environ.get("INSTANCE_PATH", None)
    # Utilise UPLOAD_DIR (Render) ou UPLOAD_FOLDER (autre), sinon fallback local
    UPLOAD_FOLDER = os.environ.get(
        "UPLOAD_DIR",
        os.environ.get("UPLOAD_FOLDER", str(Path("instance") / "uploads"))
    )

    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
    # SÉCURITÉ : Obligatoire - doit être défini dans .env ou variables d'environnement
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")

    BASE_DIR = Path(__file__).resolve().parent
    
    # Configuration de la base de données
    # En production, utiliser PostgreSQL via DATABASE_URL
    # En développement, SQLite par défaut
    database_url = os.environ.get("DATABASE_URL")
    
    # Heroku utilise postgres:// mais SQLAlchemy nécessite postgresql://
    if database_url and database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql://", 1)
    
    SQLALCHEMY_DATABASE_URI = database_url or f"sqlite:///{(BASE_DIR / 'instance' / 'app.db').as_posix()}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,  # Vérifie la connexion avant utilisation
        "pool_recycle": 300,     # Recycle les connexions après 5 minutes
    }

    # Configuration Email OVH Zimbra
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "ssl0.ovh.net")
    MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
    MAIL_USE_TLS = os.environ.get("MAIL_USE_TLS", "True") == "True"
    MAIL_USE_SSL = os.environ.get("MAIL_USE_SSL", "False") == "True"
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "laureline@spectacleanimation.fr")
    # SÉCURITÉ : Ne JAMAIS mettre de mot de passe par défaut
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", "laureline@spectacleanimation.fr")
    # Timeout SMTP en secondes : évite qu'une connexion bloquée fige le worker gunicorn
    MAIL_TIMEOUT = int(os.environ.get("MAIL_TIMEOUT", 15))
    # Adresses qui ne reçoivent jamais de courriel (retirées à l'envoi, voir MailAvecAdressesBloquees)
    MAIL_ADRESSES_BLOQUEES = ["jsautrez@yahoo.fr"]
    STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")
    # Cloudflare Turnstile (anti-robots du formulaire de contact) : sans clés, seul le honeypot s'applique
    TURNSTILE_SITE_KEY = os.environ.get("TURNSTILE_SITE_KEY", "")
    TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "")
    # Affichage de l'adresse email utilisée pour l'envoi des mails
    print(f"[CONFIG] MAIL_DEFAULT_SENDER utilisé : {MAIL_DEFAULT_SENDER}")

    # Limite de taille des fichiers
    # MAX_CONTENT_LENGTH = taille TOTALE de la requête (formulaire + tous les fichiers)
    # MAX_FILE_SIZE = taille de CHAQUE fichier individuel (vérifié côté applicatif)
    # NB : les images sont recompressées en miniature WebP côté serveur,
    #      donc la limite ici sert uniquement à éviter d'engorger le serveur.
    MAX_CONTENT_LENGTH = 15 * 1024 * 1024  # 15 Mo total par requête (plusieurs photos)
    MAX_FILE_SIZE = 3 * 1024 * 1024  # 3 Mo par photo (couvre la majorité des smartphones)
    
    # Sécurité sessions
    PERMANENT_SESSION_LIFETIME = 3600  # 1 heure
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    
    # Configuration CSRF
    WTF_CSRF_TIME_LIMIT = 7200  # 2 heures (en secondes)
    
    # En production, forcer HTTPS
    if os.environ.get("FLASK_ENV") == "production":
        SESSION_COOKIE_SECURE = True

    # Configuration Amazon S3 (chargée depuis .env ou variables d'environnement)
    S3_BUCKET = os.environ.get("S3_BUCKET")
    S3_KEY = os.environ.get("S3_KEY")
    S3_SECRET = os.environ.get("S3_SECRET")
    S3_REGION = os.environ.get("S3_REGION")
    S3_CUSTOM_DOMAIN = os.environ.get("S3_CUSTOM_DOMAIN")

    # Interrupteur de secours « Animations » : l'accordéon Animations est visible côté demandeurs
    # (formulaire de demande, catalogue), côté artistes (fiches) et pour l'admin.
    # Pour le masquer aux demandeurs dans Render : ANIMATIONS_OUVERT_DEMANDEURS=0 (défaut : ouvert).
    ANIMATIONS_OUVERT_DEMANDEURS = os.environ.get("ANIMATIONS_OUVERT_DEMANDEURS", "1").strip().lower() not in ("0", "false", "no", "non", "off")

    # Ajout de toutes les variables du .env pour accès via app.config
    # (si d'autres variables sont ajoutées dans .env, les ajouter ici)
    # Exemple :
    # AUTRE_VARIABLE = os.environ.get("AUTRE_VARIABLE")
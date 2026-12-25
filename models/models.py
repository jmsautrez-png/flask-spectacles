# models/models.py
import json
import re
import secrets
from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
import pyotp
from . import db

# Modèle pour les demandes d'animation
class DemandeAnimation(db.Model):
    __tablename__ = "demande_animation"

    id = db.Column(db.Integer, primary_key=True)
    auto_datetime = db.Column(db.String(50), nullable=True)
    structure = db.Column(db.String(200), nullable=False)
    telephone = db.Column(db.String(50), nullable=False)
    lieu_ville = db.Column(db.String(200), nullable=False)
    nom = db.Column(db.String(150), nullable=False)
    civilite = db.Column(db.String(10), nullable=True)  # "M." ou "Mme" (facultatif)
    dates_horaires = db.Column(db.String(200), nullable=False)
    date_debut = db.Column(db.String(20), nullable=True)   # Date de début (YYYY-MM-DD)
    date_fin = db.Column(db.String(20), nullable=True)     # Date de fin (YYYY-MM-DD, pour événements multi-jours)
    type_espace = db.Column(db.String(100), nullable=False)
    type_evenement = db.Column(db.String(200), nullable=True)  # Type d'événement (Festival, Arbre de Noël, etc.)
    genre_recherche = db.Column(db.String(100), nullable=False)
    age_range = db.Column(db.String(50), nullable=False)
    jauge = db.Column(db.String(50), nullable=False)
    budget = db.Column(db.String(100), nullable=False)
    contraintes = db.Column(db.Text, nullable=True)
    accessibilite = db.Column(db.String(100), nullable=True)
    contact_email = db.Column(db.String(255), nullable=False)
    intitule = db.Column(db.String(1000), nullable=True)  # Intitulé de la demande (150 mots max)
    code_postal = db.Column(db.String(10), nullable=True)  # Code postal
    region = db.Column(db.String(200), nullable=True)  # Région (déduite du code postal)
    departement = db.Column(db.String(100), nullable=True)  # Département (ex: "Ille-et-Vilaine (35)")
    latitude = db.Column(db.Float, nullable=True)   # Coord. géographiques (matching sans appel API)
    longitude = db.Column(db.Float, nullable=True)
    is_private = db.Column(db.Boolean, default=False, index=True)  # True = visible admin uniquement
    approved = db.Column(db.Boolean, default=False, index=True)  # True = approuvé et publié sur le site
    portee_nationale = db.Column(db.Boolean, default=True)  # True = toute la France, False = région uniquement
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # ── Matching : axes de correspondance (CSV) ──
    consultations_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    access_token = db.Column(db.String(64), nullable=True)  # Lien privé du demandeur (consultation sans compte)
    specialites_recherchees = db.Column(db.Text, nullable=True)  # "Clown,Magie et Magicien"
    evenements_contexte = db.Column(db.Text, nullable=True)       # "Fête de village / Fête locale"
    lieux_souhaites = db.Column(db.Text, nullable=True)           # "Salle des fêtes,Parc / Jardin public"

    # ── Public Cible v2 (matching strict) ──
    public_categories = db.Column(db.Text, nullable=True)    # "enfants,famille" (codes catalog)
    public_sous_options = db.Column(db.Text, nullable=True)  # "mat,elem,fam_3"

    # ── Lien vers l'organisateur (compte demandeur) ──
    # nullable = True pour compatibilité avec toutes les demandes anonymes existantes
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    user = db.relationship("User", backref="demandes")

    # Renseigné par `deactivate_old_demandes.py` (cron) une fois la désactivation actée en base ; sert de source de vérité.
    desactivee_at = db.Column(db.DateTime, nullable=True, index=True)

    # Au-delà de ce délai, les coordonnées (nom/email/téléphone) sont masquées côté public (l'admin voit toujours tout).
    DESACTIVATION_JOURS = 10

    @property
    def is_desactivee(self) -> bool:
        if self.desactivee_at is not None:
            return True
        if not self.created_at:
            return False
        return (datetime.utcnow() - self.created_at).days >= self.DESACTIVATION_JOURS

    def ensure_access_token(self) -> str:
        if not self.access_token:
            self.access_token = secrets.token_urlsafe(32)
        return self.access_token


# Comptes créés à partir de cette date (UTC) = soumis au modèle payant (abonnement pour consulter les appels d'offres).
# Tarifs actuels : 49 € TTC 1re année, puis 99 €/an. Activation manuelle (contact → PayPal → facture).
# Reculée au 12/09 pour englober les 2 inscriptions du 12/09 soir (Saltimbanques, Stephax) dans le nouveau modèle.
MODELE_PAYANT_DEBUT = datetime(2026, 9, 12)

# Formules d'abonnement AO, identifiées par leur prix de la 1re année.
# « 49 » : téléphone flouté. « 99 » : téléphone visible.
FORMULES_ABONNEMENT = {
    "49": {"libelle": "49 € puis 99 €/an (téléphone flouté)", "premiere_annee": 49, "renouvellement": 99},
    "99": {"libelle": "99 € puis 179 €/an (téléphone visible)", "premiere_annee": 99, "renouvellement": 179},
}
FORMULE_ABO_SANS_TELEPHONE = "49"
FORMULE_ABO_AVEC_TELEPHONE = "99"
FORMULE_ABO_DEFAUT = FORMULE_ABO_SANS_TELEPHONE


class AppelOffreConsultation(db.Model):
    __tablename__ = "appel_offre_consultations"
    __table_args__ = (db.UniqueConstraint("demande_id", "session_key"),)

    id = db.Column(db.Integer, primary_key=True)
    demande_id = db.Column(db.Integer, db.ForeignKey("demande_animation.id"), nullable=False)
    session_key = db.Column(db.String(32), nullable=False)
    demande = db.relationship(
        "DemandeAnimation",
        backref=db.backref("consultations_sessions", cascade="all, delete-orphan"),
    )


class AppelOffreEnvoi(db.Model):
    __tablename__ = "appel_offre_envois"
    __table_args__ = (db.UniqueConstraint("user_id", "demande_id"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    demande_id = db.Column(db.Integer, db.ForeignKey("demande_animation.id"), nullable=False)
    offert = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    user = db.relationship(
        "User", backref=db.backref("appels_offres_envoyes", cascade="all, delete-orphan"),
    )
    demande = db.relationship(
        "DemandeAnimation", backref=db.backref("envois_compagnies", cascade="all, delete-orphan"),
    )


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    raison_sociale = db.Column(db.String(200), nullable=True)  # Nom de la compagnie/structure
    is_admin = db.Column(db.Boolean, default=False)  # par défaut: utilisateur normal
    is_subscribed = db.Column(db.Boolean, default=False)  # abonné ou non
    email = db.Column(db.String(255), nullable=True)  # Email de l'utilisateur
    telephone = db.Column(db.String(50), nullable=True)  # Téléphone de l'utilisateur
    created_at = db.Column(db.DateTime, default=datetime.utcnow)  # Date de création
    region = db.Column(db.String(200), nullable=True)  # Région de l'utilisateur
    code_postal = db.Column(db.String(10), nullable=True)   # Code postal (ex: 75001)
    ville = db.Column(db.String(150), nullable=True)        # Ville (ex: Paris)
    departement = db.Column(db.String(100), nullable=True)  # Département (ex: Paris, Rhône)
    latitude = db.Column(db.Float, nullable=True)           # Coord. géographiques (matching sans appel API)
    longitude = db.Column(db.Float, nullable=True)
    site_internet = db.Column(db.String(255), nullable=True)  # Site web de l'utilisateur
    pending_deletion_at = db.Column(db.DateTime, nullable=True, index=True)  # Date prévue de suppression (préavis 7j inactivité)
    is_organisateur = db.Column(db.Boolean, default=False, index=True)  # True = compte demandeur (mairie, école…), False = compagnie/artiste
    # Verrou admin : True = la compagnie ne peut pas consulter les appels d'offres
    # (utilisé notamment pour certaines fiches « Édition libre »). L'admin coche/décoche depuis /admin/users.
    bloque_appels_offres = db.Column(db.Boolean, default=False, nullable=False, server_default="false", index=True)
    # Date de fin d'abonnement AO (calculée à l'activation = today + 365j).
    # Null = jamais abonné, ou abonné historique sans date (rester considéré comme abonné tant que is_subscribed=True).
    subscribed_until = db.Column(db.DateTime, nullable=True, index=True)
    # Formule choisie à l'activation (clé de FORMULES_ABONNEMENT). Null = abonné historique (accès téléphone conservé).
    formule_abonnement = db.Column(db.String(4), nullable=True)
    # Tracking des rappels d'expiration : stocke la valeur de subscribed_until au moment de l'envoi.
    # Permet de distinguer les périodes d'abonnement successives (reset implicite à chaque renouvellement).
    renewal_j30_sent_for = db.Column(db.DateTime, nullable=True)
    renewal_j7_sent_for = db.Column(db.DateTime, nullable=True)
    renewal_expired_sent_for = db.Column(db.DateTime, nullable=True)
    # Alerte admin « fin de l'accès gratuit d'un an » (comptes d'avant MODELE_PAYANT_DEBUT) : date de fin alertée.
    fin_gratuite_alerte_sent_for = db.Column(db.DateTime, nullable=True)
    # Nombre d'appels d'offres « cadeau » (bloc `_bloc_cadeau_html`) envoyés à cet utilisateur depuis MODELE_PAYANT_DEBUT.
    cadeaux_offerts_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    apercus_envoyes_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    # ── Infos légales (privées, usage interne uniquement) : saisie optionnelle qui déclenche l'attribution auto du badge 🛡️ Cie Pro ──
    siret = db.Column(db.String(14), nullable=True)
    licence_spectacle = db.Column(db.String(100), nullable=True)
    pro_verifie_auto_at = db.Column(db.DateTime, nullable=True)  # Date d'attribution auto du badge "pro_verifie"
    # Double authentification (TOTP). Le secret est en clair côté serveur : il doit rester confidentiel.
    totp_secret = db.Column(db.String(64), nullable=True)
    totp_actif = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    # Codes de secours à usage unique, stockés sous forme de hash (liste JSON).
    codes_secours = db.Column(db.Text, nullable=True)

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def verifier_totp(self, code: str) -> bool:
        if not self.totp_actif or not self.totp_secret:
            return False
        code = re.sub(r"\s", "", code or "")
        return code.isdigit() and pyotp.TOTP(self.totp_secret).verify(code, valid_window=1)

    def generer_codes_secours(self) -> list:
        """Remplace les codes de secours. Renvoie les codes en clair : ils ne sont affichés qu'une seule fois."""
        codes = [secrets.token_hex(4) for _ in range(8)]
        self.codes_secours = json.dumps([generate_password_hash(c) for c in codes])
        return [f"{c[:4]}-{c[4:]}" for c in codes]

    def consommer_code_secours(self, code: str) -> bool:
        """Valide un code de secours une seule fois : le code utilisé est retiré de la liste."""
        code = re.sub(r"[\s-]", "", code or "").lower()
        hashes = json.loads(self.codes_secours or "[]")
        for i, h in enumerate(hashes):
            if check_password_hash(h, code):
                del hashes[i]
                self.codes_secours = json.dumps(hashes)
                return True
        return False

    @property
    def is_modele_payant(self) -> bool:
        return self.created_at is not None and self.created_at >= MODELE_PAYANT_DEBUT

    @property
    def subscription_days_left(self):
        """Nombre de jours restants avant expiration de l'abonnement AO.
        Retourne None si pas de date connue ; peut être négatif si déjà expiré."""
        if not self.subscribed_until:
            return None
        return (self.subscribed_until - datetime.utcnow()).days

    @property
    def has_active_subscription(self) -> bool:
        """Abonné AO à ce jour : coché et date de fin non dépassée (ou absente)."""
        return bool(self.is_subscribed) and (self.subscribed_until is None or self.subscribed_until > datetime.utcnow())


class Show(db.Model):
    __tablename__ = "shows"

    id = db.Column(db.Integer, primary_key=True)
    raison_sociale = db.Column(db.String(200), nullable=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=True)
    region = db.Column(db.String(200), nullable=True)
    location = db.Column(db.String(500), nullable=True, index=True)  # Augmenté à 500 pour plusieurs villes
    code_postal = db.Column(db.String(10), nullable=True)   # CP du spectacle (utile pour orphelins sans user)
    departement = db.Column(db.String(100), nullable=True)  # Département (ex: "Ille-et-Vilaine (35)")
    latitude = db.Column(db.Float, nullable=True)           # Coord. géographiques (matching sans appel API)
    longitude = db.Column(db.Float, nullable=True)
    category = db.Column(db.String(500), nullable=True, index=True)  # Augmenté à 500 pour plusieurs catégories
    date = db.Column(db.Date, nullable=True)
    age_range = db.Column(db.String(50), nullable=True)
    # ── Public Cible v2 (matching strict) ──
    public_categories = db.Column(db.Text, nullable=True)    # "enfants,famille"
    public_sous_options = db.Column(db.Text, nullable=True)  # "mat,elem,fam_3"
    file_name = db.Column(db.String(255), nullable=True)
    file_mimetype = db.Column(db.String(120), nullable=True)
    # Photos supplémentaires pour le diaporama (jusqu'à 3 photos)
    file_name2 = db.Column(db.String(255), nullable=True)
    file_mimetype2 = db.Column(db.String(120), nullable=True)
    file_name3 = db.Column(db.String(255), nullable=True)
    file_mimetype3 = db.Column(db.String(120), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    approved = db.Column(db.Boolean, default=False, index=True)
    is_featured = db.Column(db.Boolean, default=False, index=True)  # True = affiché "à la une" sur la page d'accueil
    is_event = db.Column(db.Boolean, default=False)  # True = événement annoncé, False = catalogue
    contact_email = db.Column(db.String(255), nullable=True)
    contact_phone = db.Column(db.String(20), nullable=True)
    site_internet = db.Column(db.String(255), nullable=True)
    lien_youtube = db.Column(db.String(500), nullable=True)  # Lien vidéo YouTube de présentation
    display_order = db.Column(db.Integer, default=0)  # Ordre d'affichage (0 = ordre par défaut, plus petit = plus haut)

    # ── Matching : 3 axes + régions (CSV, séparés par des virgules) ──
    specialites = db.Column(db.Text, nullable=True)          # "Clown,Magie et Magicien,Cirque"
    evenements = db.Column(db.Text, nullable=True)            # "Arbre de Noël,Fête de village / Fête locale"
    lieux_intervention = db.Column(db.Text, nullable=True)    # "Salle des fêtes,Parc / Jardin public"
    regions_intervention = db.Column(db.Text, nullable=True)  # "Île-de-France,Centre-Val de Loire"

    # ── Labels qualité (réservés à l'admin, jusqu'à 2) ──
    labels = db.Column(db.Text, nullable=True, index=True)    # "premium,coup_de_coeur"
    # Niveau d'étoiles « Cie Pro » (0–3), purement visuel — aucun impact sur le matching.
    pro_verifie_niveau = db.Column(db.Integer, nullable=False, default=0, server_default="0")

    # ── Fourchette de prix (privée : sert uniquement au matching, jamais affichée publiquement) ──
    prix_min = db.Column(db.Integer, nullable=True)  # en euros
    prix_max = db.Column(db.Integer, nullable=True)  # en euros

    # ── Intervenants / régie technique ──
    nb_comediens = db.Column(db.Integer, nullable=True)
    regisseur_son = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    regisseur_lumiere = db.Column(db.Boolean, nullable=False, default=False, server_default="false")

    # ⬇⬇⬇ Association au propriétaire (compagnie)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    user = db.relationship("User", backref="shows")

    def is_pdf(self) -> bool:
        return (self.file_mimetype or "").lower().startswith("application/pdf")

    def has_image(self):
        if self.file_name:
            ext = self.file_name.rsplit(".", 1)[-1].lower()
            return ext in {"jpg", "jpeg", "png", "gif", "webp"}
        return False

    def has_image2(self):
        """Vérifie si la deuxième photo existe et est une image."""
        if self.file_name2:
            ext = self.file_name2.rsplit(".", 1)[-1].lower()
            return ext in {"jpg", "jpeg", "png", "gif", "webp"}
        return False

    def has_image3(self):
        """Vérifie si la troisième photo existe et est une image."""
        if self.file_name3:
            ext = self.file_name3.rsplit(".", 1)[-1].lower()
            return ext in {"jpg", "jpeg", "png", "gif", "webp"}
        return False

    def get_all_images(self):
        """Retourne la liste de tous les noms de fichiers images (pour le diaporama)."""
        images = []
        if self.has_image():
            images.append(self.file_name)
        if self.has_image2():
            images.append(self.file_name2)
        if self.has_image3():
            images.append(self.file_name3)
        return images

    def image_count(self):
        """Retourne le nombre d'images disponibles."""
        return len(self.get_all_images())


# Modèle pour les demandes d'écoles (thèmes pédagogiques)
class DemandeEcole(db.Model):
    __tablename__ = "demande_ecole"

    id = db.Column(db.Integer, primary_key=True)
    auto_datetime = db.Column(db.String(50), nullable=True)
    
    # Informations sur l'école
    nom_ecole = db.Column(db.String(200), nullable=False)
    type_etablissement = db.Column(db.String(50), nullable=False)  # Maternelle, Primaire, Les deux
    adresse = db.Column(db.String(300), nullable=True)
    code_postal = db.Column(db.String(10), nullable=False)
    ville = db.Column(db.String(100), nullable=False)
    region = db.Column(db.String(200), nullable=True)
    
    # Contact
    nom_contact = db.Column(db.String(150), nullable=False)
    fonction_contact = db.Column(db.String(100), nullable=True)  # Directeur, Enseignant, etc.
    email = db.Column(db.String(255), nullable=False)
    telephone = db.Column(db.String(50), nullable=False)
    
    # Informations sur les classes
    nombre_classes = db.Column(db.String(20), nullable=True)
    nombre_eleves = db.Column(db.String(20), nullable=True)
    niveaux_concernes = db.Column(db.String(200), nullable=True)  # PS, MS, GS, CP, CE1, CE2, CM1, CM2
    
    # Thème pédagogique
    theme_principal = db.Column(db.String(100), nullable=False)
    sous_themes = db.Column(db.Text, nullable=True)  # JSON ou liste séparée par virgules
    objectifs_pedagogiques = db.Column(db.Text, nullable=False)
    
    # Type d'animation souhaitée
    types_animation = db.Column(db.String(500), nullable=True)  # Spectacle, Atelier, Conférence, etc.
    
    # Contraintes techniques
    salle_disponible = db.Column(db.String(100), nullable=True)  # Salle de classe, Polyvalente, Gymnase
    surface_approximative = db.Column(db.String(50), nullable=True)
    acces_electricite = db.Column(db.Boolean, default=True)
    
    # Période et budget
    periode_souhaitee = db.Column(db.String(100), nullable=True)
    date_precise = db.Column(db.String(100), nullable=True)
    budget = db.Column(db.String(50), nullable=True)
    
    # Informations complémentaires
    informations_complementaires = db.Column(db.Text, nullable=True)
    
    # Statut de la demande
    statut = db.Column(db.String(50), default="nouvelle")  # nouvelle, en_cours, traitee, annulee
    notes_admin = db.Column(db.Text, nullable=True)
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# Demande groupée depuis « Ma sélection » : instantané conservé pour l'administrateur
class DemandeSelection(db.Model):
    __tablename__ = "demande_selection"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    nom = db.Column(db.String(150), nullable=False)
    structure = db.Column(db.String(200), nullable=False)
    email = db.Column(db.String(255), nullable=False)
    telephone = db.Column(db.String(50), nullable=False)
    code_postal = db.Column(db.String(10), nullable=False)
    ville = db.Column(db.String(200), nullable=False)
    lat = db.Column(db.Float, nullable=True)  # Punaise rouge du demandeur (absente si localisation introuvable)
    lng = db.Column(db.Float, nullable=True)
    message = db.Column(db.Text, nullable=True)
    spectacles_json = db.Column(db.Text, nullable=False, default="[]")  # [{titre, url, cie, abonnee}]
    compagnies_json = db.Column(db.Text, nullable=False, default="[]")  # [{nom, url, lat, lng}]
    statut = db.Column(db.String(20), nullable=False, default="nouvelle")  # nouvelle, traitee

    @property
    def nb_spectacles(self):
        return len(json.loads(self.spectacles_json or "[]"))


# Sélection de compagnies envoyée par l'administrateur à un client (archive)
class SelectionClient(db.Model):
    __tablename__ = "selection_client"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    nom_client = db.Column(db.String(150), nullable=False)
    email_client = db.Column(db.String(255), nullable=False)
    message = db.Column(db.Text, nullable=False)
    signature = db.Column(db.String(150), nullable=False)
    compagnies_json = db.Column(db.Text, nullable=False, default="[]")  # [{nom, ville, shows: [{titre, fiche, devis}]}]

    @property
    def nb_compagnies(self):
        return len(json.loads(self.compagnies_json or "[]"))


# Demande de devis reçue (formulaire public ou devis groupé), conservée pour l'export CSV
class DemandeDevis(db.Model):
    __tablename__ = "demande_devis"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    source = db.Column(db.String(30), nullable=False)  # "formulaire_public" ou "devis_groupe"
    show_id = db.Column(db.Integer, nullable=True)
    spectacle = db.Column(db.Text, nullable=True)  # Titre(s) du/des spectacle(s) demandé(s)
    nom = db.Column(db.String(150), nullable=True)
    structure = db.Column(db.String(200), nullable=True)
    email = db.Column(db.String(255), nullable=True)
    telephone = db.Column(db.String(50), nullable=True)
    code_postal = db.Column(db.String(10), nullable=True)
    ville = db.Column(db.String(150), nullable=True)
    region = db.Column(db.String(100), nullable=True)
    departement = db.Column(db.String(10), nullable=True)
    date_manifestation = db.Column(db.String(100), nullable=True)
    budget = db.Column(db.String(100), nullable=True)
    type_lieu = db.Column(db.String(100), nullable=True)
    preference_local = db.Column(db.Boolean, nullable=True)  # None pour le devis groupé
    message = db.Column(db.Text, nullable=True)
    compagnies_contactees = db.Column(db.Text, nullable=True)  # Devis groupé uniquement
    compagnies_echecs = db.Column(db.Text, nullable=True)  # Devis groupé uniquement


# Modèle pour le compteur de visites de la page d'accueil
class PageVisit(db.Model):
    __tablename__ = "page_visit"

    id = db.Column(db.Integer, primary_key=True)
    page_name = db.Column(db.String(50), nullable=False, unique=True)  # Nom de la page (ex: 'home')
    visit_count = db.Column(db.Integer, default=0)  # Nombre de visites
    last_visit = db.Column(db.DateTime, default=datetime.utcnow)  # Dernière visite


# ── Phase 5 : Fonctionnalités Avancées ──────────────────────────────

class Review(db.Model):
    """Avis / notation d'un spectacle par un visiteur ou utilisateur."""
    __tablename__ = "review"

    id = db.Column(db.Integer, primary_key=True)
    show_id = db.Column(db.Integer, db.ForeignKey("shows.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)  # null = visiteur anonyme
    author_name = db.Column(db.String(100), nullable=False)  # Nom affiché
    rating = db.Column(db.Integer, nullable=False)  # 1-5 étoiles
    comment = db.Column(db.Text, nullable=True)
    approved = db.Column(db.Boolean, default=False, index=True)  # Modération admin
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    show = db.relationship("Show", backref=db.backref("reviews", lazy="dynamic"))
    user = db.relationship("User", backref=db.backref("reviews", lazy="dynamic"))


class Conversation(db.Model):
    """Fil de messagerie entre deux utilisateurs, éventuellement lié à un spectacle."""
    __tablename__ = "conversation"

    id = db.Column(db.Integer, primary_key=True)
    user1_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    user2_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    show_id = db.Column(db.Integer, db.ForeignKey("shows.id"), nullable=True)  # Contexte optionnel
    subject = db.Column(db.String(200), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user1 = db.relationship("User", foreign_keys=[user1_id], backref=db.backref("conversations_started", lazy="dynamic"))
    user2 = db.relationship("User", foreign_keys=[user2_id], backref=db.backref("conversations_received", lazy="dynamic"))
    show = db.relationship("Show", backref=db.backref("conversations", lazy="dynamic"))


class Message(db.Model):
    """Message dans une conversation."""
    __tablename__ = "message"

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey("conversation.id"), nullable=False, index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    content = db.Column(db.Text, nullable=False)
    read_at = db.Column(db.DateTime, nullable=True)  # null = non lu
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    conversation = db.relationship("Conversation", backref=db.backref("messages", lazy="dynamic", order_by="Message.created_at"))
    sender = db.relationship("User", backref=db.backref("sent_messages", lazy="dynamic"))


class ShowView(db.Model):
    """Compteur de vues par spectacle (analytics)."""
    __tablename__ = "show_view"

    id = db.Column(db.Integer, primary_key=True)
    show_id = db.Column(db.Integer, db.ForeignKey("shows.id"), nullable=False, index=True)
    session_id = db.Column(db.String(64), nullable=True)  # Déduplication par session
    ip_hash = db.Column(db.String(64), nullable=True)  # IP hachée (RGPD)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    show = db.relationship("Show", backref=db.backref("views", lazy="dynamic"))


class Notification(db.Model):
    """Notification in-app pour un utilisateur."""
    __tablename__ = "notification"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    type = db.Column(db.String(50), nullable=False)  # review, message, demande, system
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=True)
    link = db.Column(db.String(300), nullable=True)  # URL vers la ressource
    read = db.Column(db.Boolean, default=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship("User", backref=db.backref("notifications", lazy="dynamic", order_by="Notification.created_at.desc()"))


# Modèle pour le tracking anonymisé des visiteurs (conforme RGPD)
class VisitorLog(db.Model):
    __tablename__ = "visitor_log"

    id = db.Column(db.Integer, primary_key=True)
    visited_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)
    page_url = db.Column(db.String(300), nullable=False)  # URL de la page visitée
    referrer = db.Column(db.String(300))  # D'où vient le visiteur
    user_agent = db.Column(db.String(300))  # Navigateur
    ip_anonymized = db.Column(db.String(20))  # IP anonymisée (ex: 192.168.0.0)
    session_id = db.Column(db.String(50), index=True)  # Identifiant de session anonyme
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)  # Si connecté
    
    # Géolocalisation (RGPD-compliant car basée sur IP anonymisée)
    city = db.Column(db.String(100), nullable=True)  # Ville (ex: Paris, Lyon)
    region = db.Column(db.String(200), nullable=True)  # Région (ex: Île-de-France)
    country = db.Column(db.String(50), nullable=True)  # Pays (ex: France)
    isp = db.Column(db.String(150), nullable=True)  # Fournisseur (ex: Orange, Free)
    
    # Détection des robots/crawlers
    is_bot = db.Column(db.Boolean, default=False, nullable=False, index=True)  # True si robot
    
    # Relation avec l'utilisateur (optionnel, si connecté)
    user = db.relationship('User', backref='visit_logs')
    
    # Index composite pour optimiser les requêtes fréquentes
    __table_args__ = (
        db.Index('idx_visited_at_is_bot', 'visited_at', 'is_bot'),
        db.Index('idx_session_id_is_bot', 'session_id', 'is_bot'),
    )


# Résumé quotidien anonymisé des visites, produit par clean_visitor_logs.py avant
# suppression des logs bruts. Évite de scanner des millions de lignes sur la page stats.
# kind : total_bot / total_human (hits + sessions), page, referrer, user (key = user_id).
class VisitorDailyStat(db.Model):
    __tablename__ = "visitor_daily_stat"

    id = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.Date, nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False)
    key = db.Column(db.String(300), nullable=False, default="")
    hits = db.Column(db.Integer, nullable=False, default=0)
    sessions = db.Column(db.Integer, nullable=False, default=0)


class PresignedUrlCache(db.Model):
    """Cache PERSISTANT des URLs S3 presigned.

    Sans persistance, l'URL presigned est régénérée (nouvelle signature) à chaque
    redéploiement, recyclage de worker gunicorn (max_requests) ou entre workers,
    ce qui change l'URL et casse le cache navigateur → les images se re-téléchargent.
    En stockant l'URL en base, la MÊME URL est réutilisée entre tous les workers et
    tous les déploiements tant qu'elle est valide → images réellement instantanées.
    """
    __tablename__ = "presigned_url_cache"

    s3_key = db.Column(db.String(512), primary_key=True)  # clé S3 immuable (UUID)
    url = db.Column(db.Text, nullable=False)
    expires_at = db.Column(db.Float, nullable=False, index=True)  # epoch (time.time())


# Statuts possibles pour une demande d'adhésion (test freemium AO 09/2026, activation manuelle).
ADHESION_STATUTS = ("pending", "contacted", "activated", "rejected")


class Adhesion(db.Model):
    """Demande d'adhésion à l'abonnement Appels d'offres (test manuel, sans paiement automatisé).

    Flow : nouvel inscrit clique le bandeau → soumet ce formulaire → admin le rappelle,
    encaisse via PayPal, envoie facture PDF, puis coche is_subscribed=True sur User.
    """
    __tablename__ = "adhesion"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    user = db.relationship("User", backref="adhesions")

    nom = db.Column(db.String(200), nullable=False)
    telephone = db.Column(db.String(50), nullable=False)
    email = db.Column(db.String(255), nullable=False, index=True)
    message = db.Column(db.Text, nullable=True)

    statut = db.Column(db.String(20), nullable=False, default="pending", server_default="pending", index=True)
    notes_admin = db.Column(db.Text, nullable=True)

    # Facturation (envoi automatique facture + lien PayPal)
    invoice_number = db.Column(db.String(50), nullable=True, index=True)
    invoice_sent_at = db.Column(db.DateTime, nullable=True)
    invoice_amount = db.Column(db.Integer, nullable=True)  # en euros (TTC, sans TVA)
    formule_abonnement = db.Column(db.String(4), nullable=True)  # clé de FORMULES_ABONNEMENT
    is_midterm_upgrade = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    upgrade_until = db.Column(db.DateTime, nullable=True)
    stripe_payment_url = db.Column(db.Text, nullable=True)
    stripe_idempotency_token = db.Column(db.String(64), nullable=True)
    # Relances de paiement : valeur = invoice_sent_at de la facture relancée (idempotence,
    # une nouvelle émission de facture remet automatiquement les relances à zéro).
    relance_j3_sent_for = db.Column(db.DateTime, nullable=True)
    relance_j7_sent_for = db.Column(db.DateTime, nullable=True)
    alerte_admin_j10_sent_for = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    contacted_at = db.Column(db.DateTime, nullable=True)
    activated_at = db.Column(db.DateTime, nullable=True)
    rejected_at = db.Column(db.DateTime, nullable=True)

    @property
    def can_delete(self) -> bool:
        return (
            self.statut in ("pending", "contacted", "rejected")
            and self.activated_at is None
            and self.invoice_number is None
            and self.invoice_sent_at is None
        )

    @property
    def statut_label(self) -> str:
        return {
            "pending": "🟡 En attente",
            "contacted": "🟠 Contacté",
            "activated": "🟢 Activé",
            "rejected": "🔴 Rejeté",
        }.get(self.statut, self.statut)


class InactiveAccountPurgeNotice(db.Model):
    """Audit record for a 48-hour inactive-account notice."""

    __tablename__ = "inactive_account_purge_notices"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False, unique=True, index=True)
    email = db.Column(db.String(255), nullable=True)
    notified_at = db.Column(db.DateTime, nullable=False)
    delete_after = db.Column(db.DateTime, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="pending", index=True)
    completed_at = db.Column(db.DateTime, nullable=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    last_error = db.Column(db.Text, nullable=True)


class InactiveAccountPurgeDatabase(db.Model):
    """Non-secret database identity checked by the maintenance cron."""

    __tablename__ = "inactive_account_purge_database"

    id = db.Column(db.Integer, primary_key=True)
    identity = db.Column(db.String(36), nullable=False, unique=True)


class AppareilConfiance(db.Model):
    """Appareil de confiance : dispense du code 2FA pendant une durée limitée.

    Seul le hash SHA-256 du jeton du cookie est stocké ; le jeton lui-même n'est jamais en base.
    """

    __tablename__ = "appareils_confiance"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# ─────────────────────────────────────────────────────────────
# Auto-géocodage : populate latitude/longitude depuis code_postal au save.
# Évite les 150+ appels API HTTP au chargement de /admin/envoyer-demande.
# ─────────────────────────────────────────────────────────────
from sqlalchemy import event, inspect as sa_inspect


def _auto_geocode_from_cp(mapper, connection, target):
    """Populate target.latitude/longitude depuis target.code_postal si nécessaire.

    Skip si lat/lon déjà présents ET code_postal inchangé.
    En cas d'échec API (réseau/timeout), lat/lon restent None : le matching
    retombera sur coords_from_cp à la volée (comportement historique).
    """
    cp = (getattr(target, "code_postal", None) or "").strip()
    if not cp:
        return

    has_coords = target.latitude is not None and target.longitude is not None
    cp_changed = False
    try:
        hist = sa_inspect(target).attrs.code_postal.history
        if hist.has_changes():
            cp_changed = True
    except Exception:
        pass

    if has_coords and not cp_changed:
        return

    try:
        from utils.geo import coords_from_cp
        coords = coords_from_cp(cp)
        if coords:
            target.latitude, target.longitude = coords
    except Exception:
        pass


for _model in (User, Show, DemandeAnimation):
    event.listen(_model, "before_insert", _auto_geocode_from_cp)
    event.listen(_model, "before_update", _auto_geocode_from_cp)

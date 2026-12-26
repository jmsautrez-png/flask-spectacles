"""Tests for public routes: home, catalogue, show_detail, SEO pages, sitemap."""
import pytest


class TestHomeRoute:
    """Tests for the home page."""

    def test_home_returns_200(self, client):
        resp = client.get("/")
        assert resp.status_code == 200

    def test_home_contains_brand(self, client):
        resp = client.get("/")
        assert "Spectacle" in resp.data.decode("utf-8")


class TestCatalogueRoute:
    """Tests for the catalogue listing."""

    def test_catalogue_returns_200(self, client):
        resp = client.get("/catalogue")
        assert resp.status_code == 200

    def test_catalogue_with_search(self, client):
        resp = client.get("/catalogue?q=magie")
        assert resp.status_code == 200

    def test_catalogue_with_category_filter(self, client):
        resp = client.get("/catalogue?category=clown")
        assert resp.status_code == 200


class TestShowDetailContact:
    """Compagnies abonnées : coordonnées masquées jusqu'à l'envoi d'une demande depuis la fiche spectacle."""

    FORM = {"nom": "Léa", "structure": "Mairie test", "email": "lea@example.test", "telephone": "0612345678", "message": "Bonjour"}

    def _show(self, user, subscribed):
        from models import db
        from models.models import Show

        user.is_subscribed = subscribed
        user.subscribed_until = None
        show = Show(
            title="Spectacle contact", user=user, approved=True,
            contact_email="contact@cie.test", contact_phone="06 23 45 67 89",
        )
        db.session.add(show)
        db.session.commit()
        return show

    def test_abonnee_coordonnees_masquees_avec_formulaire(self, client, normal_user):
        from app import show_slug

        show = self._show(normal_user, subscribed=True)
        html = client.get(f"/spectacle/{show_slug(show)}").get_data(as_text=True)
        assert "06 23 45 67 89" not in html
        assert "contact@cie.test" not in html
        assert f"/spectacle/{show.id}/ecrire" in html

    def test_non_abonnee_coordonnees_visibles_sans_formulaire(self, client, normal_user):
        from app import show_slug

        show = self._show(normal_user, subscribed=False)
        html = client.get(f"/spectacle/{show_slug(show)}").get_data(as_text=True)
        assert "06 23 45 67 89" in html
        assert f"/spectacle/{show.id}/ecrire" not in html

    def test_demande_envoie_a_la_compagnie_et_debloque_les_coordonnees(self, app, client, normal_user):
        from app import show_slug

        show = self._show(normal_user, subscribed=True)
        with app.mail.record_messages() as outbox:
            resp = client.post(f"/spectacle/{show.id}/ecrire", data=self.FORM)
        assert resp.status_code == 302
        cie_mail = next(m for m in outbox if m.recipients == ["contact@cie.test"])
        assert cie_mail.reply_to == self.FORM["email"]
        admin = app.config.get("MAIL_DEFAULT_SENDER") or app.config.get("MAIL_USERNAME")
        assert any(m.recipients == [admin] for m in outbox)

        html = client.get(f"/spectacle/{show_slug(show)}").get_data(as_text=True)
        assert "06 23 45 67 89" in html
        assert f"/spectacle/{show.id}/ecrire" not in html

    def test_demande_refusee_pour_compagnie_non_abonnee(self, app, client, normal_user):
        show = self._show(normal_user, subscribed=False)
        with app.mail.record_messages() as outbox:
            resp = client.post(f"/spectacle/{show.id}/ecrire", data=self.FORM)
        assert resp.status_code == 404
        assert outbox == []

    def test_admin_notifie_quand_une_compagnie_abonnee_recoit_une_demande(self, app, client, normal_user, admin_user):
        from models.models import Notification

        show = self._show(normal_user, subscribed=True)
        client.post(f"/spectacle/{show.id}/ecrire", data=self.FORM)
        notifs = Notification.query.filter_by(user_id=admin_user.id, type="demande").all()
        assert len(notifs) == 1
        assert "Spectacle contact" in notifs[0].body
        assert Notification.query.filter_by(user_id=normal_user.id, type="demande").count() == 0

    def test_demande_incomplete_ne_part_pas_et_ne_debloque_rien(self, app, client, normal_user):
        from app import show_slug

        show = self._show(normal_user, subscribed=True)
        with app.mail.record_messages() as outbox:
            client.post(f"/spectacle/{show.id}/ecrire", data={**self.FORM, "message": ""})
        assert outbox == []
        html = client.get(f"/spectacle/{show_slug(show)}").get_data(as_text=True)
        assert "06 23 45 67 89" not in html


class TestDemandeDevisChampsObligatoires:
    """Demande de devis : le téléphone, la date et le budget sont obligatoires."""

    FORM = {
        "nom": "Léa", "structure": "Mairie test", "email": "lea@example.test", "code_postal": "48000",
        "telephone": "0612345678", "date_manifestation": "2027-02-06",
        "budget": "730 à 930 € — Artiste / spectacle local (région / dpt)", "message": "Bonjour",
    }

    @pytest.mark.parametrize("champ", ["telephone", "date_manifestation", "budget"])
    def test_refuse_sans_telephone_date_ou_budget(self, app, client, normal_user, champ):
        from models import db
        from models.models import Show

        show = Show(title="Spectacle devis", user=normal_user, approved=True)
        db.session.add(show)
        db.session.commit()
        data = {k: v for k, v in self.FORM.items() if k != champ}
        with app.mail.record_messages() as outbox:
            resp = client.post(f"/demande-devis/{show.id}", data=data)
        assert resp.status_code == 200
        assert "téléphone, date, budget, message" in resp.get_data(as_text=True)
        assert outbox == []

    def test_accepte_une_demande_avec_telephone_et_budget(self, client, normal_user):
        from models import db
        from models.models import Show

        show = Show(title="Spectacle devis", user=normal_user, approved=True)
        db.session.add(show)
        db.session.commit()
        resp = client.post(f"/demande-devis/{show.id}", data=self.FORM)
        assert resp.status_code == 302


class TestDemandeDevisExportCsv:
    """Chaque demande de devis est conservée et exportable en CSV par l'administrateur."""

    FORM = {
        "nom": "Léa", "structure": "Mairie test", "email": "lea@example.test", "code_postal": "48000",
        "ville": "Mende", "telephone": "0612345678", "date_manifestation": "2027-02-06",
        "budget": "730 à 930 € — Artiste / spectacle local (région / dpt)", "message": "Bonjour",
    }

    def test_demande_publique_est_conservee(self, client, normal_user):
        from models import db
        from models.models import DemandeDevis, Show

        show = Show(title="Spectacle devis", user=normal_user, approved=True)
        db.session.add(show)
        db.session.commit()
        resp = client.post(f"/demande-devis/{show.id}", data=self.FORM)
        assert resp.status_code == 302
        demande = DemandeDevis.query.one()
        assert demande.source == "formulaire_public"
        assert demande.spectacle == "Spectacle devis"
        assert demande.nom == "Léa" and demande.telephone == "0612345678"

    def test_export_csv_reserve_a_l_admin_avec_les_demandes(self, app, admin_client):
        import csv
        import io
        from models import db
        from models.models import DemandeDevis

        db.session.add(DemandeDevis(
            source="devis_groupe", spectacle="Spectacle A", ville="Mende", date_manifestation="2027-02-06",
            budget="730 à 930 €", message="Bonjour, « devis »", compagnies_contactees="Cie X", compagnies_echecs="",
        ))
        db.session.commit()

        assert app.test_client().get("/admin/demandes-devis/export.csv").status_code == 302

        resp = admin_client.get("/admin/demandes-devis/export.csv")
        assert resp.status_code == 200
        assert resp.mimetype == "text/csv"
        assert "demandes-devis.csv" in resp.headers["Content-Disposition"]
        texte = resp.get_data(as_text=True)
        assert texte.startswith("\ufeff")
        lignes = list(csv.reader(io.StringIO(texte.lstrip("\ufeff")), delimiter=";"))
        assert lignes[0][1] == "Origine"
        assert lignes[1][1] == "Devis groupé"
        assert lignes[1][2] == "Spectacle A"
        assert lignes[1][8] == "Mende"
        assert lignes[1][16] == "Cie X"


class TestAdressesBloquees:
    """Aucun courriel ne part vers une adresse de MAIL_ADRESSES_BLOQUEES."""

    def test_retire_l_adresse_bloquee_et_ignore_le_courriel_vide(self, app):
        from flask_mail import Message

        with app.app_context(), app.mail.record_messages() as outbox:
            app.mail.send(Message(subject="mixte", recipients=["JSAUTREZ@yahoo.fr", "client@example.test"], body="x"))
            app.mail.send(Message(subject="seul", recipients=["jsautrez@yahoo.fr"], body="x"))
        assert len(outbox) == 1
        assert outbox[0].recipients == ["client@example.test"]


class TestPhotoEnregistreeEtServie:
    """Une photo uploadée est enregistrée localement puis servie avec un type image."""

    def test_photo_webp_servie_avec_type_image(self, app, tmp_path):
        import io
        from PIL import Image
        from werkzeug.datastructures import FileStorage
        import app as app_module

        buf = io.BytesIO()
        Image.new("RGB", (800, 600), (200, 50, 50)).save(buf, "JPEG")
        app.config["S3_BUCKET"] = None
        app.config["UPLOAD_FOLDER"] = str(tmp_path / "uploads")
        app.config["THUMBNAIL_FOLDER"] = str(tmp_path / "thumbnails")
        fichier = FileStorage(stream=io.BytesIO(buf.getvalue()), filename="photo.jpg", content_type="image/jpeg")
        with app.app_context():
            nom = app_module.upload_file_local(fichier)
        assert (tmp_path / "uploads" / nom).exists()

        reponse = app.test_client().get(f"/uploads/{nom}")
        assert reponse.status_code == 200
        assert reponse.mimetype == "image/webp"


class TestShowSiegeCarte:
    """Bouton « Voir le siège sur la carte » et sa page de carte."""

    def _show_for(self, user, **user_fields):
        from models import db
        from models.models import Show

        for field, value in user_fields.items():
            setattr(user, field, value)
        show = Show(title="Spectacle siège", user=user, approved=True)
        db.session.add(show)
        db.session.commit()
        return show

    def test_map_places_pin_and_button_is_shown(self, client, normal_user):
        from app import show_slug

        show = self._show_for(normal_user, latitude=44.5, longitude=2.5)
        slug = show_slug(show)

        page = client.get(f"/spectacle/{slug}").get_data(as_text=True)
        assert f"/spectacle/{slug}/siege" in page

        resp = client.get(f"/spectacle/{slug}/siege")
        html = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert "const siege = [44.5, 2.5];" in html

    def test_map_redirects_when_company_has_no_location(self, client, normal_user):
        from app import show_slug

        show = self._show_for(normal_user)
        slug = show_slug(show)

        page = client.get(f"/spectacle/{slug}").get_data(as_text=True)
        assert f"/spectacle/{slug}/siege" not in page

        resp = client.get(f"/spectacle/{slug}/siege")
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith(f"/spectacle/{slug}")


class TestMaSelectionSieges:
    """Punaises de « Ma sélection » : une par compagnie, seulement pour les spectacles approuvés avec localisation."""

    def test_one_pin_per_company_with_profile_link(self, client, normal_user):
        from models import db
        from models.models import Show

        normal_user.raison_sociale = "Cie Test Siège"
        normal_user.latitude, normal_user.longitude = 44.5, 2.5
        shows = [Show(title=f"Spectacle {i}", user=normal_user, approved=True) for i in range(2)]
        db.session.add_all(shows)
        db.session.commit()

        ids = ",".join(str(s.id) for s in shows)
        resp = client.get(f"/api/ma-selection/sieges?ids={ids}")
        assert resp.status_code == 200
        pins = resp.get_json()
        assert len(pins) == 1
        assert pins[0]["nom"] == "Cie Test Siège"
        assert pins[0]["url"].startswith("/compagnie/")
        assert (pins[0]["lat"], pins[0]["lng"]) == (44.5, 2.5)

    def test_no_pin_for_unapproved_show_or_company_without_location(self, client, normal_user):
        from models import db
        from models.models import Show

        show = Show(title="Spectacle non approuvé", user=normal_user, approved=False)
        db.session.add(show)
        db.session.commit()
        resp = client.get(f"/api/ma-selection/sieges?ids={show.id}")
        assert resp.get_json() == []

        normal_user.latitude = normal_user.longitude = None
        normal_user.code_postal = None
        db.session.commit()
        show.approved = True
        db.session.commit()
        resp = client.get(f"/api/ma-selection/sieges?ids={show.id}")
        assert resp.get_json() == []

    def test_localisation_demandeur_depuis_la_ville_puis_le_code_postal(self, client, monkeypatch):
        import utils.geo as geo

        monkeypatch.setattr(geo, "coords_from_city", lambda ville, cp: (44.5, 3.5) if ville == "Mende" else None)
        monkeypatch.setattr(geo, "coords_from_cp", lambda cp: (45.0, 4.0) if cp == "48000" else None)

        resp = client.get("/api/ma-selection/localisation?cp=48000&ville=Mende")
        assert resp.get_json() == {"lat": 44.5, "lng": 3.5}
        resp = client.get("/api/ma-selection/localisation?cp=48000&ville=Inconnue")
        assert resp.get_json() == {"lat": 45.0, "lng": 4.0}
        resp = client.get("/api/ma-selection/localisation?cp=99999&ville=Inconnue")
        assert resp.get_json() == {}


class TestMaSelectionDemande:
    """Demande groupée depuis « Ma sélection » : un courriel à l'administrateur et une fiche conservée 6 mois."""

    FORM = {"nom": "Léa", "structure": "Mairie test", "email": "lea@example.test", "telephone": "0612345678", "code_postal": "48000", "ville": "Mende", "message": "Bonjour"}

    def test_envoie_un_courriel_admin_avec_la_liste_cochee(self, app, client, normal_user):
        from models import db
        from models.models import Show

        normal_user.raison_sociale = "Cie Groupée"
        normal_user.is_subscribed = True
        normal_user.subscribed_until = None
        show = Show(title="Spectacle groupé", user=normal_user, approved=True)
        db.session.add(show)
        db.session.commit()

        with app.mail.record_messages() as outbox:
            resp = client.post("/ma-selection/demande", data={**self.FORM, "show_ids": [str(show.id)]})
        assert resp.status_code == 302
        admin = app.config.get("MAIL_DEFAULT_SENDER") or app.config.get("MAIL_USERNAME")
        admin_mail = next(m for m in outbox if m.recipients == [admin])
        assert "Cie Groupée" in admin_mail.html
        assert "0612345678" in admin_mail.html
        assert "Mende (48000)" in admin_mail.html
        assert "Compagnie abonnée" in admin_mail.html
        # Seuls l'administrateur et le demandeur reçoivent un courriel : aucune compagnie n'est contactée
        assert sorted(m.recipients[0] for m in outbox) == sorted([admin, self.FORM["email"]])

    def test_refuse_sans_telephone_ou_sans_spectacle_approuve(self, app, client, normal_user):
        from models import db
        from models.models import Show

        show = Show(title="Spectacle en attente", user=normal_user, approved=False)
        db.session.add(show)
        db.session.commit()

        with app.mail.record_messages() as outbox:
            client.post("/ma-selection/demande", data={**self.FORM, "show_ids": [str(show.id)]})
            client.post("/ma-selection/demande", data={**self.FORM, "telephone": "", "show_ids": [str(show.id)]})
            client.post("/ma-selection/demande", data={**self.FORM, "message": "", "show_ids": [str(show.id)]})
            client.post("/ma-selection/demande", data={**self.FORM, "ville": "", "show_ids": [str(show.id)]})
        assert outbox == []

    @pytest.fixture(autouse=True)
    def _geo_hors_reseau(self, app, monkeypatch):
        # L'application est partagée par la session : on remet à zéro le compteur de la limite de demandes.
        if getattr(app, "limiter", None):
            app.limiter.reset()
        import utils.geo as geo
        monkeypatch.setattr(geo, "coords_from_city", lambda ville, cp: (44.5, 3.5))
        monkeypatch.setattr(geo, "coords_from_cp", lambda cp: None)
        monkeypatch.setattr(geo, "coords_from_obj", lambda obj: (45.0, 4.0))

    @staticmethod
    def _demande_conservee(**extra):
        from models.models import DemandeSelection
        base = dict(
            nom="Léa", structure="Mairie test", email="lea@example.test", telephone="0612345678",
            code_postal="48000", ville="Mende", message="Bonjour", lat=44.5, lng=3.5,
            spectacles_json='[{"titre": "Spectacle carte", "url": "/show/1", "cie": "Cie Carte", "abonnee": true}]',
            compagnies_json='[{"nom": "Cie Carte", "url": "/compagnie/cie-carte-1", "lat": 45.0, "lng": 4.0}]',
        )
        base.update(extra)
        return DemandeSelection(**base)

    def test_conserve_la_demande_avec_sa_carte(self, app, client, normal_user):
        import json
        from models import db
        from models.models import DemandeSelection, Show

        normal_user.raison_sociale = "Cie Carte"
        show = Show(title="Spectacle carte", user=normal_user, approved=True)
        db.session.add(show)
        db.session.commit()

        with app.mail.record_messages():
            client.post("/ma-selection/demande", data={**self.FORM, "show_ids": [str(show.id)]})

        demande = DemandeSelection.query.one()
        assert demande.statut == "nouvelle"
        assert (demande.lat, demande.lng) == (44.5, 3.5)
        assert demande.nb_spectacles == 1
        assert json.loads(demande.compagnies_json)[0]["nom"] == "Cie Carte"
        assert (json.loads(demande.compagnies_json)[0]["lat"], json.loads(demande.compagnies_json)[0]["lng"]) == (45.0, 4.0)

    def test_admin_retrouve_la_fiche_bascule_le_statut_et_supprime(self, app, admin_client, db):
        from models.models import DemandeSelection

        demande = self._demande_conservee()
        db.session.add(demande)
        db.session.commit()

        html = admin_client.get("/admin/demandes-selection").get_data(as_text=True)
        assert "Léa" in html
        html = admin_client.get(f"/admin/demandes-selection/{demande.id}").get_data(as_text=True)
        assert "Spectacle carte" in html
        assert "Compagnie abonnée" in html

        admin_client.post(f"/admin/demandes-selection/{demande.id}/statut")
        assert DemandeSelection.query.get(demande.id).statut == "traitee"

        admin_client.post(f"/admin/demandes-selection/{demande.id}/supprimer")
        assert DemandeSelection.query.count() == 0

        assert app.test_client().get("/admin/demandes-selection").status_code != 200

    def test_purge_les_demandes_de_plus_de_six_mois(self, admin_client, db):
        from datetime import datetime, timedelta
        from models.models import DemandeSelection

        db.session.add(self._demande_conservee(nom="Ancienne", created_at=datetime.utcnow() - timedelta(days=200)))
        db.session.add(self._demande_conservee(nom="Récente", created_at=datetime.utcnow() - timedelta(days=10)))
        db.session.commit()

        admin_client.get("/admin/demandes-selection")
        assert [d.nom for d in DemandeSelection.query.all()] == ["Récente"]


class TestSeoPages:
    """Tests for thematic SEO pages."""

    @pytest.mark.parametrize("path", [
        "/spectacles-enfants",
        "/animations-enfants",
        "/spectacles-noel",
        "/animations-entreprises",
        "/marionnettes",
        "/magiciens",
        "/clowns",
        "/animations-anniversaire",
        "/booker-artiste",
    ])
    def test_seo_page_returns_200(self, client, path):
        resp = client.get(path)
        assert resp.status_code == 200


class TestStaticPages:
    """Tests for static/info pages."""

    def test_about_page(self, client):
        resp = client.get("/qui-sommes-nous")
        assert resp.status_code == 200

    def test_legal_page(self, client):
        resp = client.get("/informations-legales")
        assert resp.status_code == 200
        assert b'href="/contact" class="menu-contact">Contact</a>' in resp.data
        assert b'href="mailto:laureline@spectacleanimation.fr"' not in resp.data

    def test_abonnement_page(self, client):
        resp = client.get("/abonnement-compagnie")
        assert resp.status_code == 200


class TestAdhesionEligibility:
    """An approved show is required before an AO subscription can be activated."""

    def test_adhesion_requires_approved_show(self, logged_in_client):
        resp = logged_in_client.get("/adhesion")
        assert resp.status_code == 302

    def test_admin_cannot_activate_without_approved_show(self, db, admin_client, normal_user):
        from models.models import Adhesion

        adhesion = Adhesion(
            user_id=normal_user.id,
            nom="Compagnie test",
            telephone="0600000000",
            email=normal_user.email,
            statut="pending",
        )
        db.session.add(adhesion)
        db.session.commit()

        resp = admin_client.post(
            f"/admin/adhesions/{adhesion.id}/statut",
            data={"statut": "activated"},
        )

        assert resp.status_code == 302
        db.session.refresh(adhesion)
        assert adhesion.statut == "pending"


class TestSitemap:
    """Tests for the XML sitemap."""

    def test_sitemap_returns_xml(self, client):
        resp = client.get("/sitemap.xml")
        assert resp.status_code == 200
        assert b"<?xml" in resp.data or b"<urlset" in resp.data


class TestHealthEndpoints:
    """Tests for health check endpoints."""

    def test_health_basic(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "healthy"

    def test_health_full(self, client):
        resp = client.get("/health/full")
        assert resp.status_code == 200


class Test404:
    """Tests for error handling."""

    def test_404_page(self, client):
        resp = client.get("/nonexistent-page-xyz-12345")
        assert resp.status_code in (404, 308)
        if resp.status_code == 308:
            resp = client.get(resp.headers["Location"])
            assert resp.status_code == 404


class TestDemandeAnimationPage:
    """Tests for the demande animation form."""

    def test_form_page_returns_200(self, client):
        resp = client.get("/demande_animation")
        assert resp.status_code == 200

    def test_form_contains_fields(self, client):
        resp = client.get("/demande_animation")
        html = resp.data.decode("utf-8")
        assert 'name="structure"' in html
        assert 'name="nom"' in html
        assert 'name="contact_email"' in html


class TestDemandesAnimationPages:
    """Tests for the public demandes animation pages."""

    def test_list_page_hides_map_button_from_anonymous_visitors(self, client):
        resp = client.get("/demandes-animation")
        assert resp.status_code == 200
        html = resp.data.decode("utf-8")
        assert "Carte de France" not in html

    def test_map_page_redirects_anonymous_visitors(self, client):
        resp = client.get("/demandes-animation/carte")
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/demandes-animation")

    def test_map_page_allows_accounts_created_before_cutoff(self, client, db):
        from datetime import datetime
        from models.models import User

        user = User(
            username="old-map-user",
            created_at=datetime(2026, 9, 11, 23, 59),
        )
        user.set_password("test-password")
        db.session.add(user)
        db.session.commit()
        with client.session_transaction() as sess:
            sess["username"] = user.username

        resp = client.get("/demandes-animation/carte")
        assert resp.status_code == 200

    def test_map_page_allows_subscribers_created_after_cutoff(self, client, db):
        from datetime import datetime
        from models.models import User

        user = User(
            username="subscribed-map-user",
            created_at=datetime(2026, 9, 12),
            is_subscribed=True,
        )
        user.set_password("test-password")
        db.session.add(user)
        db.session.commit()
        with client.session_transaction() as sess:
            sess["username"] = user.username

        resp = client.get("/demandes-animation/carte")
        assert resp.status_code == 200

    def test_map_page_denies_recent_unsubscribed_accounts(self, client, db):
        from datetime import datetime
        from models.models import User

        user = User(
            username="new-map-user",
            created_at=datetime(2026, 9, 12),
        )
        user.set_password("test-password")
        db.session.add(user)
        db.session.commit()
        with client.session_transaction() as sess:
            sess["username"] = user.username

        list_resp = client.get("/demandes-animation")
        assert "Carte de France" not in list_resp.data.decode("utf-8")
        map_resp = client.get("/demandes-animation/carte")
        assert map_resp.status_code == 302
        assert map_resp.headers["Location"].endswith("/demandes-animation")


class TestDevisGroupeAdmin:
    """Devis groupé : l'administrateur écrit aux compagnies cochées, en son nom, sans révéler le client final."""

    FORM = {"ville": "Mende", "date": "12 mars 2027",
            "message": "Pouvez-vous nous faire un devis ?", "signature": "Laureline"}

    @staticmethod
    def _compagnie(username, nom, email, organisateur=False, cp=None):
        from models import db
        from models.models import Show, User
        cie = User(username=username, raison_sociale=nom, email=email, is_organisateur=organisateur, code_postal=cp)
        cie.set_password("secret")
        db.session.add(cie)
        db.session.flush()
        db.session.add(Show(title=f"Show {username}", user=cie, approved=True))
        db.session.commit()
        return cie

    def test_un_courriel_par_compagnie_cochee_avec_reponse_vers_admin(self, app, admin_client, db):
        from models.models import Show
        cochee = self._compagnie("cie-a", "Cie A", "a@example.test")
        self._compagnie("cie-b", "Cie B", "b@example.test")

        with app.mail.record_messages() as outbox:
            resp = admin_client.post("/admin/devis-groupe/envoyer", data={**self.FORM, "compagnie_ids": [str(cochee.id)], "show_ids": [str(Show.query.filter_by(user_id=cochee.id).first().id)]})

        assert resp.status_code == 302
        cie_mails = [m for m in outbox if m.recipients == ["a@example.test"]]
        assert len(cie_mails) == 1
        assert cie_mails[0].reply_to == app.config.get("MAIL_DEFAULT_SENDER")
        assert "Spectacle'ment Vôtre | Jean" in cie_mails[0].html
        assert "Mende" in cie_mails[0].html
        assert "Show cie-a" in cie_mails[0].html
        assert "/spectacle/" in cie_mails[0].html
        assert len(outbox) == 2
        from models.models import DemandeDevis
        demande = DemandeDevis.query.one()
        assert demande.source == "devis_groupe"
        assert demande.compagnies_contactees == "Cie A" and demande.compagnies_echecs == ""

    def test_recapitulatif_envoye_a_ladministrateur(self, app, admin_client, db):
        from models.models import Show
        cochee = self._compagnie("cie-r", "Cie R", "r@example.test")

        with app.mail.record_messages() as outbox:
            admin_client.post("/admin/devis-groupe/envoyer", data={**self.FORM, "compagnie_ids": [str(cochee.id)], "show_ids": [str(Show.query.filter_by(user_id=cochee.id).first().id)]})

        recap = next(m for m in outbox if m.subject.startswith("[RECAP]"))
        assert app.config.get("MAIL_DEFAULT_SENDER") in recap.recipients
        assert "r@example.test" not in recap.recipients
        assert "Cie R" in recap.html
        assert "Show cie-r" in recap.html

    def test_type_budget_et_lieu_sont_dans_le_devis_et_le_recapitulatif(self, app, admin_client, db):
        from models.models import Show
        cie = self._compagnie("cie-l", "Cie L", "l@example.test")
        form = {**self.FORM, "type_lieu": "Festival", "budget": "730 à 930 € — Artiste / spectacle local (région / dpt)",
                "region": "Occitanie", "departement": "48",
                "compagnie_ids": [str(cie.id)], "show_ids": [str(Show.query.filter_by(user_id=cie.id).first().id)]}

        with app.mail.record_messages() as outbox:
            admin_client.post("/admin/devis-groupe/envoyer", data=form)

        for html in [next(m for m in outbox if m.recipients == ["l@example.test"]).html,
                     next(m for m in outbox if m.subject.startswith("[RECAP]")).html]:
            assert "Festival" in html
            assert "730 à 930 €" in html
            assert "Occitanie" in html
            assert "Lozère" in html
        company = next(m for m in outbox if m.recipients == ["l@example.test"]).html
        assert "Budget indiqué par le client" in company
        assert "commissionnement" in company
        assert "Merci de répondre directement" not in company
        assert 'href="mailto:laureline@spectacleanimation.fr"' in company

        from models import db as database
        from models.models import Show
        cie = self._compagnie("cie-y", "Cie Y", "y@example.test")
        coche = Show.query.filter_by(user_id=cie.id).first()
        non_coche = Show(title="Show Y non coché", user=cie, approved=True)
        database.session.add(non_coche)
        database.session.commit()

        with app.mail.record_messages() as outbox:
            admin_client.post("/admin/devis-groupe/envoyer", data={**self.FORM, "compagnie_ids": [str(cie.id)], "show_ids": [str(coche.id)]})

        html = next(m for m in outbox if m.recipients == ["y@example.test"]).html
        assert "/spectacle/" in html and "Show cie-y" in html
        assert "Show Y non coché" not in html

    def test_refuse_sans_compagnie_ou_sans_message(self, app, admin_client, db):
        from models.models import Show
        cie = self._compagnie("cie-c", "Cie C", "c@example.test")

        with app.mail.record_messages() as outbox:
            admin_client.post("/admin/devis-groupe/envoyer", data=self.FORM)
            admin_client.post("/admin/devis-groupe/envoyer", data={**self.FORM, "message": "", "compagnie_ids": [str(cie.id)], "show_ids": [str(Show.query.filter_by(user_id=cie.id).first().id)]})

        assert outbox == []

    def test_liste_les_compagnies_sans_demandeurs(self, admin_client, db):
        self._compagnie("cie-d", "Cie visible", "d@example.test")
        self._compagnie("org-e", "Mairie cachée", "e@example.test", organisateur=True)

        html = admin_client.get("/admin/devis-groupe").get_data(as_text=True)
        assert "Cie visible" in html
        assert "Mairie cachée" not in html

    def test_moteur_expose_region_departement_et_spectacles(self, admin_client, db):
        self._compagnie("cie-f", "Cie Occitane", "f@example.test", cp="48000")

        html = admin_client.get("/admin/devis-groupe").get_data(as_text=True)
        assert 'data-region="Occitanie"' in html
        assert 'data-dept="48"' in html
        assert 'data-spectacles="Show cie-f"' in html

    def test_moteur_filtre_par_specialite_avec_detail_des_spectacles(self, admin_client, db):
        from models.models import Show
        cie = self._compagnie("cie-g", "Cie Concert", "g@example.test")
        Show.query.filter_by(user_id=cie.id).update({"specialites": "Concert,Magie"})
        db.session.commit()

        html = admin_client.get("/admin/devis-groupe").get_data(as_text=True)
        assert 'data-specialites="Concert|Magie"' in html
        assert 'data-specs="Concert|Magie"' in html
        assert 'name="filtre_specialite" value="Concert"' in html


class TestSelectionClient:
    """Sélection client : un courriel au client avec ses liens de demande de devis, les compagnies ne reçoivent rien."""

    FORM = {"nom_client": "Mairie de Mende", "email_client": "client@example.test",
            "message": "Voici notre sélection.", "signature": "Laureline"}

    def test_un_courriel_au_client_avec_liens_de_demande_de_devis(self, app, admin_client, db):
        from models.models import Show
        cie = TestDevisGroupeAdmin._compagnie("cie-s", "Cie S", "s@example.test")
        show = Show.query.filter_by(user_id=cie.id).first()

        with app.mail.record_messages() as outbox:
            resp = admin_client.post("/admin/selection-client/envoyer", data={**self.FORM, "compagnie_ids": [str(cie.id)], "show_ids": [str(show.id)]})

        assert resp.status_code == 302
        client_mails = [m for m in outbox if m.recipients == ["client@example.test"]]
        assert len(client_mails) == 1
        assert client_mails[0].reply_to == app.config.get("MAIL_DEFAULT_SENDER")
        assert "Voir la fiche" in client_mails[0].html
        assert "Demander un devis" not in client_mails[0].html
        assert "Cie S" in client_mails[0].html
        assert "Voici notre sélection." in client_mails[0].html
        assert all("s@example.test" not in m.recipients for m in outbox)

    def test_seuls_les_spectacles_coches_sont_envoyes(self, app, admin_client, db):
        from models import db as database
        from models.models import Show, User
        cie = TestDevisGroupeAdmin._compagnie("cie-w", "Cie W", "w@example.test")
        coche = Show.query.filter_by(user_id=cie.id).first()
        non_coche = Show(title="Show non coché", user=cie, approved=True)
        database.session.add(non_coche)
        database.session.commit()

        with app.mail.record_messages() as outbox:
            admin_client.post("/admin/selection-client/envoyer", data={**self.FORM, "compagnie_ids": [str(cie.id)], "show_ids": [str(coche.id)]})

        html = next(m for m in outbox if m.recipients == ["client@example.test"]).html
        assert "Show cie-w" in html and "Voir la fiche" in html
        assert "Show non coché" not in html
        assert "Demander un devis" not in html

    def test_refuse_si_aucun_spectacle_coche(self, app, admin_client, db):
        cie = TestDevisGroupeAdmin._compagnie("cie-x", "Cie X", "x@example.test")

        with app.mail.record_messages() as outbox:
            resp = admin_client.post("/admin/selection-client/envoyer", data={**self.FORM, "compagnie_ids": [str(cie.id)]})

        assert resp.status_code == 302
        assert outbox == []

    def test_copie_et_archive_pour_ladministrateur(self, app, admin_client, db):
        from models.models import SelectionClient, Show
        cie = TestDevisGroupeAdmin._compagnie("cie-t", "Cie T", "t@example.test")
        show = Show.query.filter_by(user_id=cie.id).first()

        with app.mail.record_messages() as outbox:
            admin_client.post("/admin/selection-client/envoyer", data={**self.FORM, "compagnie_ids": [str(cie.id)], "show_ids": [str(show.id)]})

        copie = next(m for m in outbox if m.subject.startswith("[COPIE]"))
        assert app.config.get("MAIL_DEFAULT_SENDER") in copie.recipients
        assert "client@example.test" in copie.subject
        archive = SelectionClient.query.filter_by(email_client="client@example.test").one()
        assert archive.nb_compagnies == 1

    def test_refuse_sans_message_ni_courriel_client_valide(self, app, admin_client, db):
        from models.models import Show
        cie = TestDevisGroupeAdmin._compagnie("cie-u", "Cie U", "u@example.test")
        show = Show.query.filter_by(user_id=cie.id).first()

        with app.mail.record_messages() as outbox:
            admin_client.post("/admin/selection-client/envoyer", data={**self.FORM, "message": "", "compagnie_ids": [str(cie.id)], "show_ids": [str(show.id)]})
            admin_client.post("/admin/selection-client/envoyer", data={**self.FORM, "email_client": "pas-un-courriel", "compagnie_ids": [str(cie.id)], "show_ids": [str(show.id)]})

        assert outbox == []

    def test_page_liste_les_compagnies_avec_message_pre_rempli(self, admin_client, db):
        TestDevisGroupeAdmin._compagnie("cie-v", "Cie V", "v@example.test")

        html = admin_client.get("/admin/selection-client").get_data(as_text=True)
        assert "Cie V" in html
        assert "Nous vous invitons à nous communiquer les noms des compagnies" in html
        assert "https://spectacleanimation.fr/ma-selection" in html


class TestEvenementsPage:
    """Tests for the evenements page."""

    def test_evenements_returns_200(self, client):
        resp = client.get("/evenements")
        assert resp.status_code == 200

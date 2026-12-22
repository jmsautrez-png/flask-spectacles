"""Tests for authentication routes: login, register, logout."""
from datetime import datetime

import pytest

from models.models import AppareilConfiance, Show, User


@pytest.fixture
def connexions_propres(app):
    """Remet à zéro le limiteur et les échecs de connexion (fixture app partagée à la session)."""
    app.limiter.reset()
    app.extensions.pop("echecs_connexion", None)
    yield
    app.limiter.reset()
    app.extensions.pop("echecs_connexion", None)


class TestLoginRoute:
    """Tests for the login page."""

    def test_login_page_returns_200(self, client):
        resp = client.get("/login")
        assert resp.status_code == 200

    def test_login_page_contains_form(self, client):
        resp = client.get("/login")
        html = resp.data.decode("utf-8")
        assert 'name="username"' in html
        assert 'name="password"' in html

    def test_login_with_valid_credentials(self, client, admin_user):
        resp = client.post("/login", data={
            "username": "testadmin",
            "password": "testpass123",
        }, follow_redirects=True)
        assert resp.status_code == 200

    def test_login_with_invalid_credentials(self, client):
        resp = client.post("/login", data={
            "username": "fakeuser",
            "password": "wrongpassword",
        }, follow_redirects=True)
        assert resp.status_code == 200
        html = resp.data.decode("utf-8")
        # Should show error or stay on login page
        assert "login" in html.lower() or "erreur" in html.lower() or "incorrect" in html.lower()

    def test_login_redirect_when_authenticated(self, logged_in_client):
        resp = logged_in_client.get("/login", follow_redirects=False)
        # Already logged in — may redirect or show page
        assert resp.status_code in (200, 302)

    def test_compte_bloque_apres_echecs_repetes_meme_avec_bon_mot_de_passe(self, connexions_propres, client, admin_user):
        from app import _TENTATIVES_CONNEXION_MAX
        for _ in range(_TENTATIVES_CONNEXION_MAX):
            client.post("/login", data={"username": "testadmin", "password": "mauvais"})
        resp = client.post("/login", data={"username": "testadmin", "password": "testpass123"}, follow_redirects=True)
        assert "Trop de tentatives" in resp.data.decode("utf-8")
        with client.session_transaction() as sess:
            assert "username" not in sess

    def test_connexion_reussie_remet_le_compteur_a_zero(self, app, connexions_propres, client, admin_user):
        from app import _TENTATIVES_CONNEXION_MAX
        for _ in range(_TENTATIVES_CONNEXION_MAX - 1):
            client.post("/login", data={"username": "testadmin", "password": "mauvais"})
        client.post("/login", data={"username": "testadmin", "password": "testpass123"})
        with client.session_transaction() as sess:
            assert sess.get("username") == "testadmin"
            assert sess.permanent is True
        client.get("/logout")
        app.limiter.reset()
        for _ in range(_TENTATIVES_CONNEXION_MAX - 1):
            client.post("/login", data={"username": "testadmin", "password": "mauvais"})
        resp = client.post("/login", data={"username": "testadmin", "password": "testpass123"}, follow_redirects=True)
        assert "Trop de tentatives" not in resp.data.decode("utf-8")


@pytest.fixture
def admin_avec_2fa(app, admin_user):
    """Active le TOTP sur le compte admin de test et renvoie (secret, codes de secours)."""
    import pyotp
    from models import db

    secret = pyotp.random_base32()
    with app.app_context():
        user = User.query.filter_by(username="testadmin").first()
        user.totp_secret = secret
        user.totp_actif = True
        codes = user.generer_codes_secours()
        db.session.commit()
    yield secret, codes
    with app.app_context():
        user = User.query.filter_by(username="testadmin").first()
        user.totp_actif = False
        user.totp_secret = None
        user.codes_secours = None
        AppareilConfiance.query.delete()
        db.session.commit()


class TestDoubleAuthentification:
    """Connexion admin avec TOTP, codes de secours et appareils de confiance."""

    def test_mot_de_passe_seul_redirige_vers_la_2fa(self, connexions_propres, client, admin_avec_2fa):
        resp = client.post("/login", data={"username": "testadmin", "password": "testpass123"})
        assert resp.status_code == 302
        assert resp.headers["Location"].endswith("/login/2fa")
        with client.session_transaction() as sess:
            assert "username" not in sess
            assert sess.get("2fa_user_id") is not None

    def test_code_totp_valide_connecte(self, connexions_propres, client, admin_avec_2fa):
        import pyotp
        secret, _ = admin_avec_2fa
        client.post("/login", data={"username": "testadmin", "password": "testpass123"})
        client.post("/login/2fa", data={"code": pyotp.TOTP(secret).now()})
        with client.session_transaction() as sess:
            assert sess.get("username") == "testadmin"

    def test_code_totp_faux_ne_connecte_pas(self, connexions_propres, client, admin_avec_2fa):
        client.post("/login", data={"username": "testadmin", "password": "testpass123"})
        client.post("/login/2fa", data={"code": "000000"})
        with client.session_transaction() as sess:
            assert "username" not in sess

    def test_code_de_secours_utilisable_une_seule_fois(self, connexions_propres, client, admin_avec_2fa):
        _, codes = admin_avec_2fa
        client.post("/login", data={"username": "testadmin", "password": "testpass123"})
        client.post("/login/2fa", data={"code": codes[0]})
        with client.session_transaction() as sess:
            assert sess.get("username") == "testadmin"
        client.get("/logout")

        resp = client.post("/login", data={"username": "testadmin", "password": "testpass123"})
        assert resp.status_code == 302
        client.post("/login/2fa", data={"code": codes[0]})
        with client.session_transaction() as sess:
            assert "username" not in sess

    def test_appareil_de_confiance_evite_la_2fa(self, connexions_propres, client, admin_avec_2fa):
        import pyotp
        secret, _ = admin_avec_2fa
        client.post("/login", data={"username": "testadmin", "password": "testpass123"})
        client.post("/login/2fa", data={"code": pyotp.TOTP(secret).now(), "se_souvenir": "1"})
        client.get("/logout")

        resp = client.post("/login", data={"username": "testadmin", "password": "testpass123"})
        assert not resp.headers["Location"].endswith("/login/2fa")
        with client.session_transaction() as sess:
            assert sess.get("username") == "testadmin"


class TestLogoutRoute:
    """Tests for logout."""

    def test_logout_redirects(self, logged_in_client):
        resp = logged_in_client.get("/logout", follow_redirects=False)
        assert resp.status_code == 302

    def test_logout_clears_session(self, logged_in_client):
        logged_in_client.get("/logout", follow_redirects=True)
        # After logout, accessing dashboard should redirect to login
        resp = logged_in_client.get("/dashboard", follow_redirects=False)
        assert resp.status_code == 302


class TestRegisterRoute:
    """Tests for the registration page."""

    def test_register_page_returns_200(self, client):
        resp = client.get("/register")
        assert resp.status_code == 200

    def test_register_page_contains_form(self, client):
        resp = client.get("/register")
        html = resp.data.decode("utf-8")
        assert 'name="username"' in html
        assert 'name="email"' in html

    def test_register_with_short_password(self, client):
        resp = client.post("/register", data={
            "username": "newuser",
            "email": "newuser@example.com",
            "password": "123",
            "confirm_password": "123",
            "nom_compagnie": "Test Compagnie",
        }, follow_redirects=True)
        assert resp.status_code == 200


class TestProtectedRoutes:
    """Tests for routes requiring authentication."""

    def test_dashboard_requires_login(self, client):
        resp = client.get("/dashboard", follow_redirects=False)
        assert resp.status_code == 302
        assert "/login" in resp.headers.get("Location", "")

    def test_admin_requires_login(self, client):
        resp = client.get("/admin", follow_redirects=False)
        assert resp.status_code == 302

    def test_admin_requires_admin_role(self, logged_in_client):
        # normal user should be redirected from admin panel
        resp = logged_in_client.get("/admin", follow_redirects=False)
        assert resp.status_code in (302, 403)

    def test_admin_can_access_dashboard(self, admin_client):
        resp = admin_client.get("/admin")
        assert resp.status_code == 200


class TestCompanyDashboard:
    def test_dashboard_shows_subscription_button_for_eligible_company(
        self, logged_in_client, normal_user, db
    ):
        normal_user.created_at = datetime(2026, 9, 13)
        db.session.add(Show(title="Spectacle approuvé", user_id=normal_user.id, approved=True))
        db.session.commit()

        resp = logged_in_client.get("/dashboard")

        assert resp.status_code == 200
        html = resp.data.decode("utf-8")
        assert "S'abonner aux appels d'offres" in html
        assert 'href="/adhesion"' in html

    def test_dashboard_hides_subscription_button_without_approved_show(
        self, logged_in_client, normal_user
    ):
        normal_user.created_at = datetime(2026, 9, 13)

        resp = logged_in_client.get("/dashboard")

        assert resp.status_code == 200
        assert "S'abonner aux appels d'offres" not in resp.data.decode("utf-8")

    def test_dashboard_hides_subscription_button_for_subscriber(
        self, logged_in_client, normal_user, db
    ):
        normal_user.created_at = datetime(2026, 9, 13)
        normal_user.is_subscribed = True
        db.session.add(Show(title="Spectacle approuvé", user_id=normal_user.id, approved=True))
        db.session.commit()

        resp = logged_in_client.get("/dashboard")

        assert resp.status_code == 200
        assert "S'abonner aux appels d'offres" not in resp.data.decode("utf-8")

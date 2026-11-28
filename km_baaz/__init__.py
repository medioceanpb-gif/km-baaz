import os
import secrets
from pathlib import Path

from flask import Flask, abort, redirect, render_template, request, session, url_for

from . import db
from .utils import format_money, format_quantity


def _secret_key(instance_path):
    configured_key = os.environ.get("KM_BAAZ_SECRET_KEY")
    if configured_key:
        return configured_key

    key_path = Path(instance_path) / "secret.key"
    if key_path.exists():
        return key_path.read_text(encoding="utf-8").strip()

    key = secrets.token_hex(32)
    key_path.write_text(key, encoding="utf-8")
    return key


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)
    app.config.from_mapping(
        DATABASE=os.path.join(app.instance_path, "km-baaz.sqlite3"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    app.secret_key = app.config.get("SECRET_KEY") or _secret_key(app.instance_path)

    os.makedirs(os.path.dirname(os.path.abspath(app.config["DATABASE"])), exist_ok=True)
    db.init_db(app)
    app.teardown_appcontext(db.close_db)

    from .auth import bp as auth_bp, init_auth
    from .catalog import bp as catalog_bp
    from .customers import bp as customers_bp
    from .main import bp as main_bp
    from .sales import bp as sales_bp
    from .settings import bp as settings_bp

    init_auth(app)
    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(catalog_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(sales_bp)
    app.register_blueprint(settings_bp)

    @app.context_processor
    def inject_template_helpers():
        def csrf_token():
            token = session.get("_csrf_token")
            if token is None:
                token = secrets.token_hex(32)
                session["_csrf_token"] = token
            return token

        return {"csrf_token": csrf_token}

    app.jinja_env.filters["money"] = format_money
    app.jinja_env.filters["quantity"] = format_quantity

    @app.before_request
    def protect_forms():
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            submitted = request.form.get("csrf_token", "")
            expected = session.get("_csrf_token", "")
            if not expected or not secrets.compare_digest(submitted, expected):
                abort(400, description="Form expired or invalid. Please go back and try again.")

    @app.errorhandler(400)
    def bad_request(error):
        return render_template("error.html", message=error.description), 400

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("error.html", message="The page you requested was not found."), 404

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("error.html", message="You do not have permission to access this page."), 403

    @app.route("/health")
    def health():
        return {"status": "ok"}

    @app.route("/")
    def root():
        if not db.get_db().execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return redirect(url_for("auth.setup"))
        if "user_id" not in session:
            return redirect(url_for("auth.login"))
        return redirect(url_for("main.dashboard"))

    return app

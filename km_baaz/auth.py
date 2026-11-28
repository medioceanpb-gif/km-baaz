import re
import sqlite3
from functools import wraps

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db, get_setting, log_audit, set_setting


bp = Blueprint("auth", __name__)


def init_auth(app):
    @app.before_request
    def load_user():
        user_id = session.get("user_id")
        g.user = None
        if user_id is not None:
            g.user = get_db().execute(
                "SELECT id, username, role, active FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if g.user is None or not g.user["active"]:
                session.clear()
                g.user = None

    @app.context_processor
    def inject_user():
        return {"current_user": g.get("user")}


def login_required(view):
    @wraps(view)
    def wrapped_view(**kwargs):
        if g.get("user") is None:
            return redirect(url_for("auth.login", next=request.path))
        return view(**kwargs)

    return wrapped_view


def role_required(*roles):
    def decorate(view):
        @wraps(view)
        def wrapped_view(**kwargs):
            if g.get("user") is None:
                return redirect(url_for("auth.login", next=request.path))
            if g.user["role"] not in roles:
                abort(403)
            return view(**kwargs)

        return wrapped_view

    return decorate


@bp.route("/setup", methods=("GET", "POST"))
def setup():
    if get_db().execute("SELECT 1 FROM users LIMIT 1").fetchone():
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        store_name = request.form.get("store_name", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirmation = request.form.get("confirmation", "")
        gst_mode = request.form.get("gst_mode", "")
        supply_type = request.form.get("gst_supply_type", "")

        if not store_name or len(store_name) > 120:
            flash("Enter a store name (up to 120 characters).", "error")
        elif not re.fullmatch(r"[A-Za-z0-9_.-]{3,40}", username):
            flash("Username must be 3-40 characters using letters, numbers, dot, dash, or underscore.", "error")
        elif len(password) < 10:
            flash("Choose a password with at least 10 characters.", "error")
        elif password != confirmation:
            flash("The password confirmation does not match.", "error")
        elif gst_mode not in {"inclusive", "exclusive"}:
            flash("Choose whether item prices include GST or GST is added on top.", "error")
        elif supply_type not in {"intra_state", "inter_state"}:
            flash("Choose the GST supply type used for this store.", "error")
        else:
            database = get_db()
            try:
                database.execute("BEGIN IMMEDIATE")
                if database.execute("SELECT 1 FROM users LIMIT 1").fetchone():
                    database.rollback()
                    return redirect(url_for("auth.login"))
                cursor = database.execute(
                    "INSERT INTO users (username, password_hash, role) VALUES (?, ?, 'admin')",
                    (username, generate_password_hash(password)),
                )
                set_setting("store_name", store_name)
                set_setting("gst_mode", gst_mode)
                set_setting("gst_supply_type", supply_type)
                log_audit(cursor.lastrowid, "initial_setup", "store", "1", "Created first administrator and store settings")
                database.commit()
            except sqlite3.IntegrityError:
                database.rollback()
                flash("That username is already in use.", "error")
            else:
                session.clear()
                session["user_id"] = cursor.lastrowid
                flash("Setup is complete. Add GST categories and items to begin.", "success")
                return redirect(url_for("main.dashboard"))

    return render_template("setup.html")


@bp.route("/login", methods=("GET", "POST"))
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = get_db().execute(
            "SELECT id, username, password_hash, role, active FROM users WHERE username = ? COLLATE NOCASE",
            (username,),
        ).fetchone()
        if user is None or not user["active"] or not check_password_hash(user["password_hash"], password):
            flash("Invalid username or password.", "error")
        else:
            session.clear()
            session["user_id"] = user["id"]
            return redirect(url_for("main.dashboard"))
    return render_template("login.html")


@bp.route("/logout", methods=("POST",))
@login_required
def logout():
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/users", methods=("GET", "POST"))
@role_required("admin")
def users():
    database = get_db()
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        role = request.form.get("role", "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,40}", username):
            flash("Username must be 3-40 characters using letters, numbers, dot, dash, or underscore.", "error")
        elif len(password) < 10:
            flash("Choose a password with at least 10 characters.", "error")
        elif role not in {"admin", "cashier"}:
            flash("Choose a valid user role.", "error")
        else:
            try:
                database.execute(
                    "INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                    (username, generate_password_hash(password), role),
                )
            except sqlite3.IntegrityError:
                flash("That username is already in use.", "error")
            else:
                new_user_id = database.execute(
                    "SELECT id FROM users WHERE username = ? COLLATE NOCASE", (username,)
                ).fetchone()["id"]
                log_audit(g.user["id"], "create", "user", new_user_id, f"Created {role} account {username}")
                flash("Staff account created.", "success")
                return redirect(url_for("auth.users"))

    user_rows = database.execute(
        "SELECT id, username, role, active, created_at FROM users ORDER BY username"
    ).fetchall()
    return render_template("users.html", users=user_rows)


@bp.route("/users/<int:user_id>/toggle", methods=("POST",))
@role_required("admin")
def toggle_user(user_id):
    database = get_db()
    target = database.execute("SELECT id, role, active FROM users WHERE id = ?", (user_id,)).fetchone()
    if target is None:
        abort(404)
    if target["id"] == g.user["id"]:
        flash("You cannot deactivate your own account.", "error")
    elif target["role"] == "admin" and target["active"]:
        active_admins = database.execute(
            "SELECT COUNT(*) AS count FROM users WHERE role = 'admin' AND active = 1"
        ).fetchone()["count"]
        if active_admins <= 1:
            flash("At least one active administrator must remain.", "error")
        else:
            database.execute("UPDATE users SET active = 0 WHERE id = ?", (user_id,))
            log_audit(g.user["id"], "deactivate", "user", user_id)
            flash("Staff account deactivated.", "success")
    else:
        new_active = 0 if target["active"] else 1
        database.execute("UPDATE users SET active = ? WHERE id = ?", (new_active, user_id))
        log_audit(g.user["id"], "activate" if new_active else "deactivate", "user", user_id)
        flash("Staff account status updated.", "success")
    return redirect(url_for("auth.users"))

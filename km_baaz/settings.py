import sqlite3

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .auth import role_required
from .db import get_db, get_setting, log_audit, set_setting


bp = Blueprint("settings", __name__)


@bp.route("/settings", methods=("GET", "POST"))
@role_required("admin")
def settings():
    database = get_db()
    if request.method == "POST":
        action = request.form.get("action", "store")
        if action == "payment_add":
            name = request.form.get("payment_name", "").strip()
            if not name or len(name) > 40:
                flash("Enter a payment method name (up to 40 characters).", "error")
            else:
                try:
                    database.execute("INSERT INTO payment_methods (name) VALUES (?)", (name,))
                except sqlite3.IntegrityError:
                    flash("That payment method already exists.", "error")
                else:
                    method_id = database.execute(
                        "SELECT id FROM payment_methods WHERE name = ? COLLATE NOCASE", (name,)
                    ).fetchone()["id"]
                    log_audit(g.user["id"], "create", "payment_method", method_id, name)
                    flash("Payment method added.", "success")
                    return redirect(url_for("settings.settings"))
        elif action == "payment_toggle":
            method_id = request.form.get("payment_method_id", type=int)
            method = database.execute(
                "SELECT id, active FROM payment_methods WHERE id = ?", (method_id,)
            ).fetchone()
            if method is None:
                flash("Payment method not found.", "error")
            else:
                active_methods = database.execute(
                    "SELECT COUNT(*) AS count FROM payment_methods WHERE active = 1"
                ).fetchone()["count"]
                if method["active"] and active_methods <= 1:
                    flash("At least one payment method must remain active.", "error")
                else:
                    database.execute(
                        "UPDATE payment_methods SET active = ? WHERE id = ?",
                        (0 if method["active"] else 1, method_id),
                    )
                    log_audit(
                        g.user["id"],
                        "activate" if not method["active"] else "deactivate",
                        "payment_method",
                        method_id,
                    )
                    flash("Payment method status updated.", "success")
                    return redirect(url_for("settings.settings"))
        else:
            store_name = request.form.get("store_name", "").strip()
            gstin = request.form.get("gstin", "").strip().upper()
            gst_mode = request.form.get("gst_mode", "")
            supply_type = request.form.get("gst_supply_type", "")
            if not store_name or len(store_name) > 120:
                flash("Enter a store name (up to 120 characters).", "error")
            elif len(gstin) > 20:
                flash("GSTIN must be 20 characters or fewer.", "error")
            elif gst_mode not in {"inclusive", "exclusive"}:
                flash("Choose a valid GST price mode.", "error")
            elif supply_type not in {"intra_state", "inter_state"}:
                flash("Choose a valid GST supply type.", "error")
            else:
                set_setting("store_name", store_name)
                set_setting("gstin", gstin)
                set_setting("gst_mode", gst_mode)
                set_setting("gst_supply_type", supply_type)
                log_audit(
                    g.user["id"],
                    "update",
                    "store_settings",
                    "1",
                    f"GST mode={gst_mode}; supply type={supply_type}",
                )
                flash("Store and GST settings saved.", "success")
                return redirect(url_for("settings.settings"))

    methods = database.execute(
        "SELECT id, name, active FROM payment_methods ORDER BY name"
    ).fetchall()
    return render_template(
        "settings.html",
        methods=methods,
        store_name=get_setting("store_name", "KM-BAAZ"),
        gstin=get_setting("gstin", ""),
        gst_mode=get_setting("gst_mode", "inclusive"),
        gst_supply_type=get_setting("gst_supply_type", "intra_state"),
    )

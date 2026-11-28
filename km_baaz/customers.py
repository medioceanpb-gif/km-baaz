import sqlite3

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .auth import login_required
from .db import get_db, log_audit


bp = Blueprint("customers", __name__)


@bp.route("/customers", methods=("GET", "POST"))
@login_required
def customers():
    database = get_db()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        mobile = request.form.get("mobile", "").strip() or None
        address = request.form.get("address", "").strip()
        if not name or len(name) > 120:
            flash("Enter a customer name (up to 120 characters).", "error")
        elif mobile and (len(mobile) > 20 or not mobile.replace("+", "").replace("-", "").replace(" ", "").isdigit()):
            flash("Enter a valid customer mobile number.", "error")
        elif len(address) > 300:
            flash("Address must be 300 characters or fewer.", "error")
        else:
            try:
                cursor = database.execute(
                    "INSERT INTO customers (name, mobile, address) VALUES (?, ?, ?)",
                    (name, mobile, address),
                )
            except sqlite3.IntegrityError:
                flash("That mobile number is already assigned to a customer.", "error")
            else:
                log_audit(g.user["id"], "create", "customer", cursor.lastrowid, name)
                flash("Customer added.", "success")
                return redirect(url_for("customers.customers"))

    customer_rows = database.execute(
        "SELECT c.id, c.name, c.mobile, c.active, "
        "COUNT(s.id) AS sale_count, COALESCE(SUM(s.total_paise), 0) AS total_paise, "
        "COALESCE(SUM(s.discount_paise), 0) AS savings_paise "
        "FROM customers c LEFT JOIN sales s ON s.customer_id = c.id AND s.status = 'completed' "
        "GROUP BY c.id ORDER BY c.name"
    ).fetchall()
    return render_template("customers.html", customers=customer_rows)

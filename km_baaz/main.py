from flask import Blueprint, render_template

from .auth import login_required
from .db import get_db, get_setting


bp = Blueprint("main", __name__)


@bp.route("/dashboard")
@login_required
def dashboard():
    database = get_db()
    stats = {
        "items": database.execute("SELECT COUNT(*) AS n FROM items WHERE active = 1").fetchone()["n"],
        "customers": database.execute("SELECT COUNT(*) AS n FROM customers WHERE active = 1").fetchone()["n"],
        "low_stock": database.execute(
            "SELECT COUNT(*) AS n FROM batches WHERE CAST(quantity AS REAL) > 0 AND CAST(quantity AS REAL) <= 5"
        ).fetchone()["n"],
        "today_sales": database.execute(
            "SELECT COALESCE(SUM(total_paise), 0) AS total FROM sales "
            "WHERE status = 'completed' AND date(created_at, 'localtime') = date('now', 'localtime')"
        ).fetchone()["total"],
    }
    recent_sales = database.execute(
        "SELECT s.id, s.receipt_no, s.total_paise, s.created_at, c.name AS customer_name "
        "FROM sales s LEFT JOIN customers c ON c.id = s.customer_id "
        "ORDER BY s.id DESC LIMIT 8"
    ).fetchall()
    return render_template(
        "dashboard.html",
        stats=stats,
        recent_sales=recent_sales,
        store_name=get_setting("store_name", "KM-BAAZ"),
    )

import sqlite3
from datetime import date
from decimal import Decimal

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import role_required
from .db import get_db, log_audit
from .utils import decimal_text, money_to_paise, parse_decimal


bp = Blueprint("catalog", __name__)


def _item_form_values():
    return {
        "name": request.form.get("name", "").strip(),
        "generic_name": request.form.get("generic_name", "").strip(),
        "manufacturer": request.form.get("manufacturer", "").strip(),
        "gst_category_id": request.form.get("gst_category_id", "").strip(),
        "base_unit": request.form.get("base_unit", "unit").strip(),
        "secondary_unit": request.form.get("secondary_unit", "").strip(),
        "conversion_factor": request.form.get("conversion_factor", "1").strip(),
        "active": request.form.get("active", "1") == "1",
    }


def _validate_item(values, database):
    if not values["name"] or len(values["name"]) > 160:
        raise ValueError("Enter an item name (up to 160 characters).")
    if not values["base_unit"] or len(values["base_unit"]) > 30:
        raise ValueError("Enter a base unit (up to 30 characters).")
    if len(values["generic_name"]) > 160 or len(values["manufacturer"]) > 160:
        raise ValueError("Generic name and manufacturer must be 160 characters or fewer.")
    try:
        category_id = int(values["gst_category_id"])
    except (TypeError, ValueError):
        raise ValueError("Choose a GST category.")
    category = database.execute(
        "SELECT id FROM gst_categories WHERE id = ? AND active = 1", (category_id,)
    ).fetchone()
    if category is None:
        raise ValueError("Choose an active GST category.")
    conversion = parse_decimal(
        values["conversion_factor"],
        "unit conversion factor",
        minimum=Decimal("0.001"),
        maximum=Decimal("1000000"),
        places=3,
    )
    if values["secondary_unit"] and conversion <= 0:
        raise ValueError("Unit conversion factor must be greater than zero.")
    values["category_id"] = category_id
    values["conversion_factor"] = decimal_text(conversion)


@bp.route("/gst-categories", methods=("GET", "POST"))
@role_required("admin")
def gst_categories():
    database = get_db()
    if request.method == "POST":
        action = request.form.get("action", "save")
        if action == "toggle":
            category_id = request.form.get("category_id", type=int)
            category = database.execute(
                "SELECT id, active FROM gst_categories WHERE id = ?", (category_id,)
            ).fetchone()
            if category is None:
                abort(404)
            database.execute(
                "UPDATE gst_categories SET active = ? WHERE id = ?",
                (0 if category["active"] else 1, category_id),
            )
            log_audit(g.user["id"], "toggle", "gst_category", category_id)
            flash("GST category status updated.", "success")
            return redirect(url_for("catalog.gst_categories"))

        name = request.form.get("name", "").strip()
        category_id = request.form.get("category_id", type=int)
        try:
            rate = parse_decimal(
                request.form.get("rate", ""),
                "GST rate",
                minimum=Decimal("0"),
                maximum=Decimal("100"),
                places=2,
            )
            if not name or len(name) > 80:
                raise ValueError("Enter a GST category name (up to 80 characters).")
            if category_id:
                database.execute(
                    "UPDATE gst_categories SET name = ?, rate = ? WHERE id = ?",
                    (name, decimal_text(rate), category_id),
                )
                log_audit(g.user["id"], "update", "gst_category", category_id, f"Rate set to {rate}%")
                flash("GST category updated.", "success")
            else:
                cursor = database.execute(
                    "INSERT INTO gst_categories (name, rate) VALUES (?, ?)",
                    (name, decimal_text(rate)),
                )
                log_audit(g.user["id"], "create", "gst_category", cursor.lastrowid, f"Rate set to {rate}%")
                flash("GST category added.", "success")
            return redirect(url_for("catalog.gst_categories"))
        except ValueError as error:
            flash(str(error), "error")
        except sqlite3.IntegrityError:
            flash("A GST category with that name already exists.", "error")

    categories = database.execute(
        "SELECT id, name, rate, active FROM gst_categories ORDER BY name"
    ).fetchall()
    return render_template("gst_categories.html", categories=categories)


@bp.route("/items", methods=("GET", "POST"))
@role_required("admin")
def items():
    database = get_db()
    if request.method == "POST":
        values = _item_form_values()
        try:
            _validate_item(values, database)
            duplicate = database.execute(
                "SELECT code FROM items WHERE name = ? COLLATE NOCASE "
                "AND generic_name = ? COLLATE NOCASE AND manufacturer = ? COLLATE NOCASE",
                (values["name"], values["generic_name"], values["manufacturer"]),
            ).fetchone()
            if duplicate:
                raise ValueError(f"A matching item already exists as {duplicate['code']}. Edit it instead of creating a duplicate.")
            cursor = database.execute(
                "INSERT INTO items "
                "(name, generic_name, manufacturer, gst_category_id, base_unit, secondary_unit, conversion_factor) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    values["name"],
                    values["generic_name"],
                    values["manufacturer"],
                    values["category_id"],
                    values["base_unit"],
                    values["secondary_unit"],
                    values["conversion_factor"],
                ),
            )
            item_id = cursor.lastrowid
            code = f"MED-{item_id:06d}"
            database.execute("UPDATE items SET code = ? WHERE id = ?", (code, item_id))
            log_audit(g.user["id"], "create", "item", item_id, f"Created item {code}")
            flash(f"Item {code} added. Add its opening stock from Stock.", "success")
            return redirect(url_for("catalog.items"))
        except ValueError as error:
            flash(str(error), "error")

    categories = database.execute(
        "SELECT id, name, rate FROM gst_categories WHERE active = 1 ORDER BY name"
    ).fetchall()
    item_rows = database.execute(
        "SELECT i.id, i.code, i.name, i.generic_name, i.manufacturer, i.active, "
        "g.name AS gst_name, g.rate, "
        "COALESCE(SUM(CAST(b.quantity AS REAL)), 0) AS stock "
        "FROM items i JOIN gst_categories g ON g.id = i.gst_category_id "
        "LEFT JOIN batches b ON b.item_id = i.id "
        "GROUP BY i.id ORDER BY i.name"
    ).fetchall()
    return render_template("items.html", categories=categories, items=item_rows)


@bp.route("/items/<int:item_id>/edit", methods=("GET", "POST"))
@role_required("admin")
def edit_item(item_id):
    database = get_db()
    item = database.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if item is None:
        abort(404)
    if request.method == "POST":
        values = _item_form_values()
        try:
            _validate_item(values, database)
            database.execute(
                "UPDATE items SET name = ?, generic_name = ?, manufacturer = ?, "
                "gst_category_id = ?, base_unit = ?, secondary_unit = ?, conversion_factor = ?, active = ? "
                "WHERE id = ?",
                (
                    values["name"],
                    values["generic_name"],
                    values["manufacturer"],
                    values["category_id"],
                    values["base_unit"],
                    values["secondary_unit"],
                    values["conversion_factor"],
                    int(values["active"]),
                    item_id,
                ),
            )
            log_audit(g.user["id"], "update", "item", item_id, f"Updated item {item['code']}")
            flash("Item details updated. Previous receipts keep their original item snapshots.", "success")
            return redirect(url_for("catalog.items"))
        except ValueError as error:
            flash(str(error), "error")
            item = {**values, "id": item_id, "code": item["code"]}

    categories = database.execute(
        "SELECT id, name, rate FROM gst_categories WHERE active = 1 OR id = ? ORDER BY name",
        (item["gst_category_id"],),
    ).fetchall()
    return render_template("edit_item.html", item=item, categories=categories)


@bp.route("/stock", methods=("GET", "POST"))
@role_required("admin")
def stock():
    database = get_db()
    if request.method == "POST":
        item_id = request.form.get("item_id", type=int)
        adjustment_batch_id = request.form.get("batch_id", type=int)
        batch_no = request.form.get("batch_no", "").strip()
        movement_type = request.form.get("movement_type", "opening")
        note = request.form.get("note", "").strip()
        if movement_type == "adjustment_out" and adjustment_batch_id:
            try:
                quantity = parse_decimal(
                    request.form.get("quantity", ""),
                    "quantity",
                    minimum=Decimal("0.001"),
                    maximum=Decimal("100000000"),
                    places=3,
                )
                if not note or len(note) > 250:
                    raise ValueError("Enter a reason (up to 250 characters) for the stock adjustment.")
            except ValueError as error:
                flash(str(error), "error")
                return redirect(url_for("catalog.stock"))

            database.execute("BEGIN IMMEDIATE")
            batch = database.execute(
                "SELECT id, quantity FROM batches WHERE id = ?", (adjustment_batch_id,)
            ).fetchone()
            if batch is None:
                database.rollback()
                abort(404)
            current_quantity = Decimal(batch["quantity"])
            if quantity > current_quantity:
                database.rollback()
                flash("Adjustment quantity cannot exceed the available batch stock.", "error")
                return redirect(url_for("catalog.stock"))
            database.execute(
                "UPDATE batches SET quantity = ? WHERE id = ?",
                (decimal_text(current_quantity - quantity), adjustment_batch_id),
            )
            database.execute(
                "INSERT INTO stock_movements (batch_id, movement_type, quantity, note, user_id) "
                "VALUES (?, 'adjustment_out', ?, ?, ?)",
                (adjustment_batch_id, decimal_text(quantity), note, g.user["id"]),
            )
            log_audit(g.user["id"], "adjustment_out", "batch", adjustment_batch_id, note)
            database.commit()
            flash("Stock adjustment recorded.", "success")
            return redirect(url_for("catalog.stock"))

        try:
            if not item_id or database.execute(
                "SELECT 1 FROM items WHERE id = ? AND active = 1", (item_id,)
            ).fetchone() is None:
                raise ValueError("Choose an active item.")
            if not batch_no or len(batch_no) > 80:
                raise ValueError("Enter a batch number (up to 80 characters).")
            if movement_type not in {"opening", "adjustment_in"}:
                raise ValueError("Choose a valid stock movement.")
            quantity = parse_decimal(
                request.form.get("quantity", ""),
                "quantity",
                minimum=Decimal("0.001"),
                maximum=Decimal("100000000"),
                places=3,
            )
            mrp_paise = money_to_paise(request.form.get("mrp", ""), "MRP")
            purchase_paise = money_to_paise(request.form.get("purchase_price", ""), "purchase price")
            manufacture_date = request.form.get("manufacture_date", "").strip() or None
            expiry_date = request.form.get("expiry_date", "").strip() or None
            for label, date_value in (("manufacture date", manufacture_date), ("expiry date", expiry_date)):
                if date_value:
                    date.fromisoformat(date_value)
            if manufacture_date and expiry_date and manufacture_date > expiry_date:
                raise ValueError("Expiry date must be on or after the manufacture date.")
            if len(note) > 250:
                raise ValueError("Stock note must be 250 characters or fewer.")
            if movement_type == "adjustment_in" and not note:
                raise ValueError("Enter a reason for the stock adjustment.")
            rack_number = request.form.get("rack_number", "").strip()
            if len(rack_number) > 80:
                raise ValueError("Rack number must be 80 characters or fewer.")
        except ValueError as error:
            flash(str(error), "error")
        else:
            database.execute("BEGIN IMMEDIATE")
            batch = database.execute(
                "SELECT * FROM batches WHERE item_id = ? AND batch_no = ?",
                (item_id, batch_no),
            ).fetchone()
            if batch:
                same_details = (
                    batch["mrp_paise"] == mrp_paise
                    and batch["purchase_paise"] == purchase_paise
                    and batch["manufacture_date"] == manufacture_date
                    and batch["expiry_date"] == expiry_date
                )
                if not same_details:
                    database.rollback()
                    flash("This batch number already exists with different details. Check the batch or correct the entry.", "error")
                    return redirect(url_for("catalog.stock"))
                batch_id = batch["id"]
                current_quantity = Decimal(batch["quantity"])
            else:
                cursor = database.execute(
                    "INSERT INTO batches "
                    "(item_id, batch_no, mrp_paise, purchase_paise, manufacture_date, expiry_date, rack_number) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        item_id,
                        batch_no,
                        mrp_paise,
                        purchase_paise,
                        manufacture_date,
                        expiry_date,
                        rack_number,
                    ),
                )
                batch_id = cursor.lastrowid
                current_quantity = Decimal("0")

            updated_quantity = current_quantity + quantity
            database.execute(
                "UPDATE batches SET quantity = ?, rack_number = ? WHERE id = ?",
                (decimal_text(updated_quantity), rack_number, batch_id),
            )
            database.execute(
                "INSERT INTO stock_movements (batch_id, movement_type, quantity, note, user_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (batch_id, movement_type, decimal_text(quantity), note, g.user["id"]),
            )
            log_audit(g.user["id"], movement_type, "batch", batch_id, f"{decimal_text(quantity)} units; {note}")
            database.commit()
            flash("Stock movement recorded.", "success")
            return redirect(url_for("catalog.stock"))

    item_rows = database.execute(
        "SELECT id, code, name FROM items WHERE active = 1 ORDER BY name"
    ).fetchall()
    batch_rows = database.execute(
        "SELECT b.id, b.batch_no, b.quantity, b.mrp_paise, b.purchase_paise, b.expiry_date, b.rack_number, "
        "i.code, i.name FROM batches b JOIN items i ON i.id = b.item_id "
        "ORDER BY i.name, b.expiry_date, b.batch_no"
    ).fetchall()
    return render_template("stock.html", items=item_rows, batches=batch_rows)

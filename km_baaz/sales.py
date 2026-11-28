import sqlite3
import uuid
from datetime import date
from decimal import Decimal

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import login_required
from .db import get_db, get_setting, log_audit
from .utils import decimal_text, parse_decimal, rounded_paise


bp = Blueprint("sales", __name__)


@bp.route("/sales")
@login_required
def sales_list():
    rows = get_db().execute(
        "SELECT s.id, s.receipt_no, s.total_paise, s.created_at, s.status, "
        "c.name AS customer_name, u.username "
        "FROM sales s LEFT JOIN customers c ON c.id = s.customer_id "
        "JOIN users u ON u.id = s.user_id ORDER BY s.id DESC LIMIT 100"
    ).fetchall()
    return render_template("sales.html", sales=rows)


@bp.route("/sales/new", methods=("GET", "POST"))
@login_required
def new_sale():
    database = get_db()
    if request.method == "POST":
        batch_ids = request.form.getlist("batch_id")
        quantities = request.form.getlist("quantity")
        discounts = request.form.getlist("discount_percent")
        customer_id_value = request.form.get("customer_id", "").strip()
        payment_method_id = request.form.get("payment_method_id", type=int)

        if not (len(batch_ids) == len(quantities) == len(discounts)) or not batch_ids:
            flash("Add at least one valid sale line.", "error")
            return redirect(url_for("sales.new_sale"))

        payment_method = database.execute(
            "SELECT name FROM payment_methods WHERE id = ? AND active = 1",
            (payment_method_id,),
        ).fetchone()
        if payment_method is None:
            flash("Choose an active payment method.", "error")
            return redirect(url_for("sales.new_sale"))

        customer_id = None
        if customer_id_value:
            try:
                customer_id = int(customer_id_value)
            except ValueError:
                flash("Choose a valid customer.", "error")
                return redirect(url_for("sales.new_sale"))
            if database.execute(
                "SELECT 1 FROM customers WHERE id = ? AND active = 1", (customer_id,)
            ).fetchone() is None:
                flash("Choose an active customer.", "error")
                return redirect(url_for("sales.new_sale"))

        gst_mode = get_setting("gst_mode")
        supply_type = get_setting("gst_supply_type")
        if gst_mode not in {"inclusive", "exclusive"} or supply_type not in {"intra_state", "inter_state"}:
            flash("Store GST settings are incomplete. Contact an administrator.", "error")
            return redirect(url_for("sales.new_sale"))

        calculated_lines = []
        reserved_quantities = {}
        subtotal = discount_total = taxable_total = cgst_total = sgst_total = igst_total = total = 0
        database.execute("BEGIN IMMEDIATE")
        try:
            for batch_id_value, quantity_value, discount_value in zip(batch_ids, quantities, discounts):
                try:
                    batch_id = int(batch_id_value)
                except ValueError:
                    raise ValueError("Choose a valid stock batch for every sale line.")

                batch = database.execute(
                    "SELECT b.*, i.name AS item_name, i.code AS item_code, i.active AS item_active, "
                    "g.rate AS gst_rate, g.active AS category_active "
                    "FROM batches b JOIN items i ON i.id = b.item_id "
                    "JOIN gst_categories g ON g.id = i.gst_category_id WHERE b.id = ?",
                    (batch_id,),
                ).fetchone()
                if batch is None or not batch["item_active"] or not batch["category_active"]:
                    raise ValueError("A selected item or GST category is no longer active.")
                if batch["expiry_date"] and batch["expiry_date"] < date.today().isoformat():
                    raise ValueError(f"Batch {batch['batch_no']} is expired and cannot be sold.")

                quantity = parse_decimal(
                    quantity_value,
                    "quantity",
                    minimum=Decimal("0.001"),
                    maximum=Decimal("100000000"),
                    places=3,
                )
                available = Decimal(batch["quantity"]) - reserved_quantities.get(batch_id, Decimal("0"))
                if quantity > available:
                    raise ValueError(
                        f"Only {available.normalize()} units remain in batch {batch['batch_no']}."
                    )
                reserved_quantities[batch_id] = reserved_quantities.get(batch_id, Decimal("0")) + quantity
                discount_percent = parse_decimal(
                    discount_value,
                    "discount percentage",
                    minimum=Decimal("0"),
                    maximum=Decimal("100"),
                    places=2,
                )

                mrp_total = Decimal(batch["mrp_paise"]) * quantity
                line_discount = rounded_paise(mrp_total * discount_percent / Decimal("100"))
                after_discount = mrp_total - line_discount
                gst_rate = Decimal(batch["gst_rate"])
                if gst_mode == "inclusive":
                    line_total = rounded_paise(after_discount)
                    line_taxable = rounded_paise(
                        after_discount * Decimal("100") / (Decimal("100") + gst_rate)
                    )
                    tax_amount = line_total - line_taxable
                else:
                    line_taxable = rounded_paise(after_discount)
                    tax_amount = rounded_paise(line_taxable * gst_rate / Decimal("100"))
                    line_total = line_taxable + tax_amount

                if supply_type == "intra_state":
                    line_cgst = tax_amount // 2
                    line_sgst = tax_amount - line_cgst
                    line_igst = 0
                else:
                    line_cgst = line_sgst = 0
                    line_igst = tax_amount

                calculated_lines.append(
                    {
                        "batch": batch,
                        "quantity": quantity,
                        "selling_price": rounded_paise(
                            Decimal(batch["mrp_paise"])
                            * (Decimal("100") - discount_percent)
                            / Decimal("100")
                        ),
                        "discount_percent": discount_percent,
                        "discount": line_discount,
                        "taxable": line_taxable,
                        "cgst": line_cgst,
                        "sgst": line_sgst,
                        "igst": line_igst,
                        "total": line_total,
                        "new_quantity": available - quantity,
                    }
                )
                subtotal += rounded_paise(mrp_total)
                discount_total += line_discount
                taxable_total += line_taxable
                cgst_total += line_cgst
                sgst_total += line_sgst
                igst_total += line_igst
                total += line_total

            receipt_no = f"KB-{date.today():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
            cursor = database.execute(
                "INSERT INTO sales "
                "(receipt_no, customer_id, user_id, payment_method, gst_mode, gst_supply_type, "
                "subtotal_paise, discount_paise, taxable_paise, cgst_paise, sgst_paise, igst_paise, total_paise) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    receipt_no,
                    customer_id,
                    g.user["id"],
                    payment_method["name"],
                    gst_mode,
                    supply_type,
                    subtotal,
                    discount_total,
                    taxable_total,
                    cgst_total,
                    sgst_total,
                    igst_total,
                    total,
                ),
            )
            sale_id = cursor.lastrowid
            log_audit(g.user["id"], "create", "sale", sale_id, f"Created receipt {receipt_no}")
            for line in calculated_lines:
                batch = line["batch"]
                database.execute(
                    "INSERT INTO sale_items "
                    "(sale_id, item_id, batch_id, item_name, item_code, batch_no, quantity, mrp_paise, "
                    "selling_paise, discount_percent, discount_paise, gst_rate, taxable_paise, cgst_paise, "
                    "sgst_paise, igst_paise, total_paise) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        sale_id,
                        batch["item_id"],
                        batch["id"],
                        batch["item_name"],
                        batch["item_code"],
                        batch["batch_no"],
                        decimal_text(line["quantity"]),
                        batch["mrp_paise"],
                        line["selling_price"],
                        decimal_text(line["discount_percent"]),
                        line["discount"],
                        batch["gst_rate"],
                        line["taxable"],
                        line["cgst"],
                        line["sgst"],
                        line["igst"],
                        line["total"],
                    ),
                )
                database.execute(
                    "UPDATE batches SET quantity = ? WHERE id = ?",
                    (decimal_text(line["new_quantity"]), batch["id"]),
                )
                database.execute(
                    "INSERT INTO stock_movements "
                    "(batch_id, movement_type, quantity, note, user_id, sale_id) "
                    "VALUES (?, 'sale', ?, ?, ?, ?)",
                    (
                        batch["id"],
                        decimal_text(line["quantity"]),
                        f"Receipt {receipt_no}",
                        g.user["id"],
                        sale_id,
                    ),
                )
            database.commit()
        except ValueError as error:
            database.rollback()
            flash(str(error), "error")
            return redirect(url_for("sales.new_sale"))
        except sqlite3.IntegrityError:
            database.rollback()
            flash("The sale could not be saved because its data changed. Please try again.", "error")
            return redirect(url_for("sales.new_sale"))
        except Exception:
            database.rollback()
            raise

        return redirect(url_for("sales.receipt", sale_id=sale_id))

    batches = database.execute(
        "SELECT b.id, b.batch_no, b.quantity, b.mrp_paise, b.expiry_date, "
        "i.name AS item_name, i.code AS item_code, g.rate AS gst_rate "
        "FROM batches b JOIN items i ON i.id = b.item_id "
        "JOIN gst_categories g ON g.id = i.gst_category_id "
        "WHERE i.active = 1 AND CAST(b.quantity AS REAL) > 0 "
        "AND (b.expiry_date IS NULL OR b.expiry_date >= ?) "
        "ORDER BY i.name, b.expiry_date, b.batch_no",
        (date.today().isoformat(),),
    ).fetchall()
    customers = database.execute(
        "SELECT id, name, mobile FROM customers WHERE active = 1 ORDER BY name"
    ).fetchall()
    payment_methods = database.execute(
        "SELECT id, name FROM payment_methods WHERE active = 1 ORDER BY name"
    ).fetchall()
    return render_template(
        "sale_new.html",
        batches=batches,
        customers=customers,
        payment_methods=payment_methods,
        gst_mode=get_setting("gst_mode", "inclusive"),
    )


@bp.route("/sales/<int:sale_id>")
@login_required
def receipt(sale_id):
    database = get_db()
    sale = database.execute(
        "SELECT s.*, c.name AS customer_name, c.mobile AS customer_mobile, "
        "c.address AS customer_address, u.username "
        "FROM sales s LEFT JOIN customers c ON c.id = s.customer_id "
        "JOIN users u ON u.id = s.user_id WHERE s.id = ?",
        (sale_id,),
    ).fetchone()
    if sale is None:
        abort(404)
    lines = database.execute(
        "SELECT * FROM sale_items WHERE sale_id = ? ORDER BY id", (sale_id,)
    ).fetchall()
    store = {
        "name": get_setting("store_name", "KM-BAAZ"),
        "gstin": get_setting("gstin", ""),
    }
    return render_template("receipt.html", sale=sale, lines=lines, store=store)

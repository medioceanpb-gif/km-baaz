from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


CENT = Decimal("0.01")


def parse_decimal(value, label, *, minimum=None, maximum=None, places=3):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"Enter a valid {label}.")
    if not number.is_finite():
        raise ValueError(f"Enter a valid {label}.")
    if minimum is not None and number < minimum:
        raise ValueError(f"{label.capitalize()} must be at least {minimum}.")
    if maximum is not None and number > maximum:
        raise ValueError(f"{label.capitalize()} cannot exceed {maximum}.")
    if number != number.quantize(Decimal(1).scaleb(-places)):
        raise ValueError(f"{label.capitalize()} can have at most {places} decimal places.")
    return number


def money_to_paise(value, label="amount"):
    amount = parse_decimal(value, label, minimum=Decimal("0"), places=2)
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def decimal_text(value):
    return format(value.normalize(), "f") if value else "0"


def rounded_paise(value):
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_money(paise):
    amount = Decimal(int(paise or 0)) / 100
    return f"Rs. {amount:,.2f}"


def format_quantity(value):
    try:
        number = Decimal(str(value or "0"))
    except InvalidOperation:
        return str(value)
    return format(number.normalize(), "f")

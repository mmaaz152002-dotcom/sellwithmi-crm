"""Human-readable money for AI/MCP consumers.

Money is stored as integer minor units (100 minor = 1 major) + currency.
Models repeatedly presented raw *_minor values as major amounts (x100),
so every tool/AI payload is annotated with a sibling *_formatted string
(e.g. collected_minor=1000000, currency=HUF -> "10,000 HUF") and prompts
instruct the model to quote the formatted value only.
"""
import copy

CURRENCY_CODES = {"HUF", "EUR", "USD", "GBP", "CHF", "PLN", "CZK", "RON"}


def format_money(minor, currency=None) -> str:
    """1000000 HUF -> '10,000 HUF'; 123456 EUR -> '1,234.56 EUR';
    -200000 HUF -> '-2,000 HUF'; 0 EUR -> '0 EUR'."""
    if isinstance(minor, bool) or not isinstance(minor, int):
        return str(minor)
    sign = "-" if minor < 0 else ""
    major, cents = divmod(abs(minor), 100)
    text = f"{sign}{major:,}"
    if cents:
        text += f".{cents:02d}"
    code = str(currency).upper() if currency else ""
    return f"{text} {code}" if code else text


def _currency_of(node, inherited):
    if isinstance(node, dict):
        for key in ("currency", "currency_code"):
            value = node.get(key)
            if isinstance(value, str) and value.upper() in CURRENCY_CODES:
                return value.upper()
    return inherited


def annotate_money(value, _currency=None, _depth=0):
    """Deep copy with *_formatted siblings for every int *_minor field.

    Currency is taken from a sibling currency/currency_code, else the
    nearest ancestor (incl. dicts keyed by currency code, e.g.
    {"currencies": {"HUF": {"collected_minor": ...}}}), else omitted
    from the formatted string rather than invented.
    """
    if _depth > 12:
        return copy.deepcopy(value)
    if isinstance(value, list):
        return [annotate_money(v, _currency, _depth + 1) for v in value]
    if not isinstance(value, dict):
        return value
    currency = _currency_of(value, _currency)
    out = {}
    for key, item in value.items():
        child_currency = currency
        if isinstance(key, str) and key.upper() in CURRENCY_CODES:
            child_currency = key.upper()
        out[key] = annotate_money(item, child_currency, _depth + 1)
        if (isinstance(key, str) and key.endswith("_minor")
                and isinstance(item, int) and not isinstance(item, bool)):
            out[key[:-len("_minor")] + "_formatted"] = format_money(
                item, currency)
    return out


MONEY_PROMPT_RULE = (
    "Money fields ending in _minor are integer minor units (100 minor = "
    "1 major unit, e.g. collected_minor 1000000 with currency HUF is "
    "10,000 HUF, NOT 1,000,000 HUF). Always quote the sibling "
    "*_formatted value (e.g. collected_formatted) exactly; never present "
    "a raw _minor number as a major amount and never mention minor units "
    "to the user.")

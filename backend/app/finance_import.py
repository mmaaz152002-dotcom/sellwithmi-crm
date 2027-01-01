"""CSV/XLSX ledger import parsing (pure, unit-testable; no DB access).

Understands the user's Excel shape:
    Account & Expenses | Source | Month | Amount | Fizetett
    Newspaper + business cards + ads | Jessence | Nov-25 | -97,650 Ft | Paid

Hungarian amounts (97,650 Ft thousands comma, -97 650 Ft, 1.234,56 €,
parentheses negatives), month-only dates (Nov-25 -> 2025-11-01, flagged),
Fizetett/Paid status words. Money out is integer minor units; sign decides
income vs expense unless a Type column says otherwise. Formulas are never
executed: XLSX is read with openpyxl data_only and formula cells are
reported as row errors.
"""
import csv
import io
import re
import unicodedata
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
CURRENCIES = {"HUF", "EUR", "USD"}
FIELDS = ("description", "account", "date", "amount", "status", "category",
          "business", "currency", "type", "counterparty", "recurring")

# Normalized header -> field. Exact match wins; then substring rules below.
HEADER_ALIASES: dict[str, str] = {
    "account expenses": "description", "account and expenses": "description",
    "description": "description", "title": "description", "name": "description",
    "item": "description", "megnevezes": "description", "leiras": "description",
    "tetel": "description", "notes": "description", "note": "description",
    "source": "account", "account": "account", "forras": "account",
    "szamla": "account", "bank": "account", "paid from": "account",
    "paid via": "account", "channel": "account",
    "month": "date", "date": "date", "datum": "date", "honap": "date",
    "when": "date", "paid at": "date", "expense date": "date",
    "amount": "amount", "osszeg": "amount", "value": "amount",
    "total": "amount", "sum": "amount", "ar": "amount", "price": "amount",
    "fizetett": "status", "paid": "status", "status": "status",
    "fizetve": "status", "allapot": "status", "state": "status",
    "category": "category", "kategoria": "category", "group": "category",
    "business": "business", "ceg": "business", "company": "business",
    "vallalkozas": "business", "brand": "business",
    "currency": "currency", "penznem": "currency", "curr": "currency",
    "type": "type", "tipus": "type", "kind": "type",
    "vendor": "counterparty", "customer": "counterparty",
    "counterparty": "counterparty", "partner": "counterparty",
    "supplier": "counterparty", "client": "counterparty",
    "recurring": "recurring", "ismetlodo": "recurring",
    "frequency": "recurring", "interval": "recurring",
}

MONTHS = {}
for _i, _names in enumerate([
        ("jan", "january", "januar"), ("feb", "february", "februar"),
        ("mar", "march", "marcius"), ("apr", "april", "aprilis"),
        ("may", "majus"), ("jun", "june", "junius"),
        ("jul", "july", "julius"), ("aug", "august", "augusztus"),
        ("sep", "sept", "september", "szeptember"),
        ("oct", "october", "oktober"), ("nov", "november"),
        ("dec", "december")], start=1):
    for _n in _names:
        MONTHS[_n] = _i

PAID_WORDS = {"paid", "fizetett", "fizetve", "igen", "yes", "true", "1", "x",
              "done", "succeeded", "complete", "completed", "kifizetve", "✓", "✔"}
PENDING_WORDS = {"unpaid", "nem", "no", "false", "0", "pending", "fuggo",
                 "waiting", "not paid", "kifizetetlen", "-"}
OVERDUE_WORDS = {"overdue", "lejart", "late", "kesedelmes"}
INCOME_WORDS = {"income", "bevetel", "in", "plus", "credit", "revenue", "+"}
EXPENSE_WORDS = {"expense", "kiadas", "out", "minus", "debit", "cost", "-"}


def normalize_text(value) -> str:
    folded = unicodedata.normalize("NFKD", str(value or "").strip().lower())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def detect_mapping(headers: list) -> dict[str, int]:
    """Map field -> column index from header names (first match per field)."""
    mapping: dict[str, int] = {}
    for idx, header in enumerate(headers):
        field = HEADER_ALIASES.get(normalize_text(header))
        if field and field not in mapping:
            mapping[field] = idx
    return mapping


def resolve_mapping(headers: list, override: dict | None) -> dict[str, int]:
    """Auto-detect, then apply user mapping {field: header_name|index|null}."""
    mapping = detect_mapping(headers)
    if override:
        normalized = [normalize_text(h) for h in headers]
        for field, target in override.items():
            if field not in FIELDS:
                raise ValueError(f"Unknown mapping field: {field}")
            if target is None or target == "":
                mapping.pop(field, None)
            elif isinstance(target, int):
                if not 0 <= target < len(headers):
                    raise ValueError(f"Mapping index out of range for {field}")
                mapping[field] = target
            else:
                key = normalize_text(target)
                if key not in normalized:
                    raise ValueError(f"Mapped column not found for {field}: {target}")
                mapping[field] = normalized.index(key)
    return mapping


# ------------------------------------------------------------------- amounts
_CURRENCY_TOKENS = [("HUF", ("huf", "ft", "forint")), ("EUR", ("eur", "€")),
                    ("USD", ("usd", "$"))]


def parse_amount(value, default_currency: str = "HUF") -> tuple[int, str]:
    """Return (signed_amount_minor, currency). Raises ValueError.

    97,650 Ft -> 9765000 HUF (comma = thousands); 1.234,56 € -> 123456 EUR;
    -97 650 Ft, (1,234.56), 1234.56, 97,65 all parse. Numeric cells are
    major units (97650 -> 9765000 minor)."""
    currency = default_currency
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError("Amount is empty")
    if isinstance(value, (int, float, Decimal)):
        amount = Decimal(str(value))
        return _to_minor(amount), currency
    text = str(value).strip().replace("\u00a0", " ").replace("\u202f", " ")
    lowered = text.lower()
    for code, tokens in _CURRENCY_TOKENS:
        if any(tok in lowered for tok in tokens):
            currency = code
            for tok in tokens:
                lowered = lowered.replace(tok, " ")
            text = lowered
            break
    text = text.strip()
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    if text.endswith("-"):
        negative = True
        text = text[:-1].strip()
    if text.startswith(("+", "-")):
        negative = negative or text[0] == "-"
        text = text[1:].strip()
    text = re.sub(r"[\s']", "", text)  # space/apostrophe thousands separators
    if not re.fullmatch(r"\d+(?:[.,]\d+)*", text):
        raise ValueError(f"Cannot parse amount: {value!r}")
    if "," in text and "." in text:
        decimal_sep = "," if text.rfind(",") > text.rfind(".") else "."
        thousands_sep = "." if decimal_sep == "," else ","
        text = text.replace(thousands_sep, "").replace(decimal_sep, ".")
    elif "," in text or "." in text:
        sep = "," if "," in text else "."
        if re.fullmatch(r"\d{1,3}(?:%s\d{3})+" % re.escape(sep), text):
            text = text.replace(sep, "")  # thousands groups, e.g. 97,650
        elif text.count(sep) == 1:
            text = text.replace(sep, ".")  # decimal separator
        else:
            raise ValueError(f"Cannot parse amount: {value!r}")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"Cannot parse amount: {value!r}")
    if negative:
        amount = -amount
    return _to_minor(amount), currency


def _to_minor(amount: Decimal) -> int:
    minor = int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if minor == 0:
        raise ValueError("Amount is zero")
    if abs(minor) > 10**12:
        raise ValueError("Amount is too large")
    return minor


def parse_currency(value, default_currency: str) -> str:
    if value is None or str(value).strip() == "":
        return default_currency
    text = str(value).strip().upper()
    if text in CURRENCIES:
        return text
    for code, tokens in _CURRENCY_TOKENS:
        if text.lower() in tokens:
            return code
    raise ValueError(f"Unsupported currency: {value!r} (use HUF, EUR or USD)")


# --------------------------------------------------------------------- dates
def parse_date_value(value) -> tuple[datetime, bool]:
    """Return (aware datetime UTC, month_only). Raises ValueError.

    Accepts Excel datetimes/serials, Nov-25, 2025-11, 2025.11.03,
    03.11.2025, 03/11/2025 (day first), 3 Nov 2025, Hungarian month names.
    Month-only values land on the 1st and are flagged."""
    if isinstance(value, datetime):
        return _aware(value), False
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc), False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if 20000 < value < 80000:  # Excel serial date
            base = datetime(1899, 12, 30, tzinfo=timezone.utc)
            return base + timedelta(days=float(value)), False
        raise ValueError(f"Cannot parse date: {value!r}")
    text = str(value or "").strip()
    if not text:
        raise ValueError("Date is empty")
    # ISO datetime / date
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return _aware(parsed), False
    except ValueError:
        pass
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\.?", text)  # yyyy.mm.dd
    if m:
        return _make_date(int(m[1]), int(m[2]), int(m[3]), value), False
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\.?", text)  # dd.mm.yyyy
    if m:
        return _make_date(int(m[3]), int(m[2]), int(m[1]), value), False
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})\.?", text)  # yyyy-mm month only
    if m:
        return _make_date(int(m[1]), int(m[2]), 1, value), True
    m = re.fullmatch(r"(\d{1,2})[-/.](\d{4})", text)  # mm-yyyy month only
    if m:
        return _make_date(int(m[2]), int(m[1]), 1, value), True
    # Month names: Nov-25, Nov 2025, 2025 November, 3 Nov 2025, Nov 3, 2025
    tokens = [t for t in re.split(r"[\s\-/,.]+", normalize_text(text)) if t]
    month = next((MONTHS[t] for t in tokens if t in MONTHS), None)
    numbers = [int(t) for t in tokens if t.isdigit()]
    if month and numbers:
        year = next((n for n in numbers if n >= 100), None)
        day = next((n for n in numbers if n < 100 and n != (year or -1)
                    and numbers.index(n) != len(numbers) - 1), None)
        if year is None:
            short = numbers[-1]
            if short > 99:
                raise ValueError(f"Cannot parse date: {value!r}")
            year = 2000 + short
            numbers = numbers[:-1]
        day = next((n for n in numbers if 1 <= n <= 31), None)
        if day is None:
            return _make_date(year, month, 1, value), True
        return _make_date(year, month, day, value), False
    raise ValueError(f"Cannot parse date: {value!r}")


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _make_date(year: int, month: int, day: int, raw) -> datetime:
    try:
        return datetime(year, month, day, tzinfo=timezone.utc)
    except ValueError:
        raise ValueError(f"Invalid date: {raw!r}")


def parse_status(value, column_mapped: bool) -> tuple[str, str | None]:
    """(status, warning). Blank in a mapped Paid column means not paid;
    no status column at all defaults to paid."""
    if value is None or str(value).strip() == "":
        if column_mapped:
            return "pending", "Paid column blank; treated as pending"
        return "paid", None
    if isinstance(value, bool):
        return ("paid" if value else "pending"), None
    word = normalize_text(value)
    if word in PAID_WORDS or str(value).strip() in PAID_WORDS:
        return "paid", None
    if word in OVERDUE_WORDS:
        return "overdue", None
    if word in PENDING_WORDS:
        return "pending", None
    return "pending", f"Unknown status {value!r}; treated as pending"


def parse_recurring(value) -> str:
    word = normalize_text(value)
    if word in {"monthly", "havi", "month", "havonta"}:
        return "monthly"
    if word in {"yearly", "annual", "annually", "eves", "year", "evente"}:
        return "yearly"
    return "none"


# ---------------------------------------------------------------- file intake
def read_table(content: bytes, filename: str) -> tuple[list, list[tuple[int, list]], list[str]]:
    """Return (headers, [(row_number, cells)], file_warnings).
    Raises ValueError with a user-facing message."""
    if len(content) > MAX_FILE_BYTES:
        raise ValueError("File is larger than 5 MB")
    if not content:
        raise ValueError("File is empty")
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        return _read_xlsx(content)
    if name.endswith(".csv") or name.endswith(".txt"):
        return _read_csv(content)
    raise ValueError("Only .csv and .xlsx files are supported")


def _read_csv(content: bytes):
    if b"\x00" in content[:4096]:
        raise ValueError("File does not look like a CSV text file")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1250")  # Hungarian Excel export fallback
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    return _split_header(rows)


def _read_xlsx(content: bytes):
    if content[:2] != b"PK":
        raise ValueError("File does not look like an .xlsx workbook")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            total = sum(info.file_size for info in zf.infolist())
    except zipfile.BadZipFile:
        raise ValueError("File does not look like an .xlsx workbook")
    if total > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("Workbook is too large when uncompressed")
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise ValueError("XLSX support is not installed on the server")
    # data_only=True: cached values only, formulas never execute. A second
    # pass flags formula cells so they surface as row errors, not guesses.
    values_wb = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    formula_wb = load_workbook(io.BytesIO(content), data_only=False, read_only=True)
    try:
        sheet = values_wb.active
        formula_sheet = formula_wb[sheet.title]
        formula_cells = set()
        for row in formula_sheet.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    formula_cells.add((cell.row, cell.column))
        rows = []
        for row in sheet.iter_rows():
            rows.append([("__FORMULA__" if (c.row, c.column) in formula_cells
                          else c.value) for c in row])
    finally:
        values_wb.close()
        formula_wb.close()
    return _split_header(rows)


def _split_header(rows: list[list]):
    warnings: list[str] = []
    header_idx = next((i for i, r in enumerate(rows)
                       if any(c is not None and str(c).strip() != "" for c in r)), None)
    if header_idx is None:
        raise ValueError("File has no rows")
    headers = [str(c).strip() if c is not None else "" for c in rows[header_idx]]
    data = []
    for i, row in enumerate(rows[header_idx + 1:], start=header_idx + 2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        data.append((i, list(row)))
        if len(data) > MAX_ROWS:
            raise ValueError(f"File has more than {MAX_ROWS} data rows")
    return headers, data, warnings


def normalize_rows(headers: list, data_rows: list[tuple[int, list]],
                   mapping: dict[str, int], default_currency: str = "HUF") -> list[dict]:
    """Normalize raw rows into ledger entries with per-row errors/warnings."""
    if "amount" not in mapping:
        raise ValueError("No Amount column detected; map one explicitly")
    if "date" not in mapping:
        raise ValueError("No Date/Month column detected; map one explicitly")
    out = []
    for row_number, cells in data_rows:
        def cell(field):
            idx = mapping.get(field)
            if idx is None or idx >= len(cells):
                return None
            value = cells[idx]
            return value.strip() if isinstance(value, str) else value

        errors: list[str] = []
        warnings: list[str] = []
        if any(c == "__FORMULA__" for c in cells if isinstance(c, str)):
            errors.append("Row contains a formula cell; paste values instead")
        signed_minor, currency = None, default_currency
        try:
            signed_minor, currency = parse_amount(cell("amount"), default_currency)
        except ValueError as exc:
            errors.append(str(exc))
        if mapping.get("currency") is not None and cell("currency") not in (None, ""):
            try:
                currency = parse_currency(cell("currency"), default_currency)
            except ValueError as exc:
                errors.append(str(exc))
        entry_date, month_only = None, False
        try:
            entry_date, month_only = parse_date_value(cell("date"))
            if month_only:
                warnings.append("Month-only date; stored as the 1st of the month")
        except ValueError as exc:
            errors.append(str(exc))
        type_word = normalize_text(cell("type"))
        if type_word in INCOME_WORDS:
            entry_type = "income"
        elif type_word in EXPENSE_WORDS:
            entry_type = "expense"
        elif signed_minor is not None:
            entry_type = "expense" if signed_minor < 0 else "income"
        else:
            entry_type = "expense"
        status, status_warning = parse_status(cell("status"),
                                              "status" in mapping)
        if status_warning:
            warnings.append(status_warning)
        if entry_type == "income" and status == "overdue":
            status = "pending"
            warnings.append("Overdue income is stored as pending")
        description = str(cell("description") or "").strip()[:500]
        category = str(cell("category") or "").strip()[:120]
        counterparty = str(cell("counterparty") or "").strip()[:200] or None
        account = str(cell("account") or "").strip()[:200] or None
        if not category:
            category = "Other income" if entry_type == "income" else "Other"
        if not description:
            description = counterparty or category
            warnings.append("Description defaulted from counterparty/category")
        out.append({
            "row_number": row_number,
            "entry_type": entry_type,
            "date": entry_date.isoformat() if entry_date else None,
            "month": entry_date.strftime("%Y-%m") if entry_date else None,
            "month_only": month_only,
            "category": category,
            "description": description,
            "counterparty": counterparty,
            "account": account,
            "amount_minor": abs(signed_minor) if signed_minor is not None else None,
            "signed_amount_minor": signed_minor,
            "currency": currency,
            "status": status,
            "recurring_interval": parse_recurring(cell("recurring")),
            "business": (str(cell("business")).strip()
                         if cell("business") not in (None, "") else None),
            "errors": errors,
            "warnings": warnings,
            "duplicate": False,
            "valid": not errors,
        })
    return out


def parse_import_file(content: bytes, filename: str, mapping_override: dict | None = None,
                      default_currency: str = "HUF") -> dict:
    """Full preview parse: headers, resolved mapping (field -> header name),
    normalized rows, summary. Business resolution + duplicates happen in the
    router (they need the database / permissions)."""
    if default_currency not in CURRENCIES:
        raise ValueError("default_currency must be HUF, EUR or USD")
    headers, data_rows, warnings = read_table(content, filename)
    mapping = resolve_mapping(headers, mapping_override)
    rows = normalize_rows(headers, data_rows, mapping, default_currency)
    valid = sum(1 for r in rows if r["valid"])
    return {
        "headers": headers,
        "mapping": {field: headers[idx] for field, idx in mapping.items()},
        "rows": rows,
        "summary": {"total": len(rows), "valid": valid,
                    "invalid": len(rows) - valid, "duplicates": 0},
        "warnings": warnings,
        "note": "Month-only dates (e.g. Nov-25) are stored as the 1st of the month.",
    }

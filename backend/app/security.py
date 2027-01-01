import hashlib, secrets, smtplib
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from .config import get_settings

ph = PasswordHasher()
settings = get_settings()

def hash_password(p: str) -> str: return ph.hash(p)
def verify_password(p: str, h: str) -> bool:
    try: return ph.verify(h, p)
    except (VerifyMismatchError, Exception): return False

def create_access_token(user_id: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_minutes)
    return jwt.encode({"sub": user_id, "exp": exp, "type": "access"}, settings.secret_key, algorithm="HS256")

def decode_access_token(token: str) -> str | None:
    try:
        data = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
        return data["sub"] if data.get("type") == "access" else None
    except Exception: return None

def new_opaque_token() -> str: return secrets.token_urlsafe(48)
def hash_token(token: str) -> str: return hashlib.sha256(token.encode()).hexdigest()

def send_email(to: str, subject: str, body: str) -> None:
    """SMTP (Mailpit locally) if configured; otherwise log link for local dev."""
    if not settings.smtp_host:
        print(f"[email:dev] to={to} subject={subject}\n{body}")
        return
    msg = EmailMessage(); msg["From"] = settings.smtp_from; msg["To"] = to; msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as s:
        s.send_message(msg)

# ---- Phase 14: TOTP 2FA (RFC 6238, stdlib only) ----
import base64, hashlib as _hashlib, hmac as _hmac, struct, time as _time
def new_totp_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
def totp_code(secret_b32: str, at: float | None = None, digits: int = 6) -> str:
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8))
    counter = int((at if at is not None else _time.time()) // 30)
    digest = _hmac.new(key, struct.pack(">Q", counter), _hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset+4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)
def verify_totp(secret_b32: str, code: str) -> bool:
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6: return False
    now_ts = _time.time()
    return any(_hmac.compare_digest(totp_code(secret_b32, now_ts + drift), code) for drift in (-30, 0, 30))
def new_recovery_codes(n: int = 8) -> list[str]:
    return [f"{secrets.token_hex(2)}-{secrets.token_hex(2)}-{secrets.token_hex(2)}" for _ in range(n)]
def create_2fa_challenge(user_id: str) -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=5)
    return jwt.encode({"sub": user_id, "exp": exp, "type": "2fa_challenge"}, settings.secret_key, algorithm="HS256")
def decode_2fa_challenge(token: str) -> str | None:
    try:
        data = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
        return data["sub"] if data.get("type") == "2fa_challenge" else None
    except Exception: return None

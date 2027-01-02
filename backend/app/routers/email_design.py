"""Email block editor API: design compile/checks, starter templates,
brand kit, saved blocks, business-scoped media library (upload with
validation + resize/compression, HMAC-token public serving for email
clients), and capped design version history.

Permissions mirror templates/footer: view = email/inbox viewers,
create/edit = email.edit or inbox.send/inbox.edit, brand kit edit =
settings.edit or email.accounts.manage (like the business footer)."""
import hashlib
import hmac
import io
import json
import re
import uuid
from pathlib import Path
from typing import Any

from fastapi import (APIRouter, Depends, File, Form, HTTPException, Query,
                     UploadFile)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..audit import audit
from ..config import get_settings
from ..db import get_db
from ..deps import current_user, get_membership
from ..email_design import (DesignError, compile_design, design_checks,
                            starter_templates, validate_design)
from ..email_service import base_url, now
from ..models import (BusinessBrandKit, EmailDesignVersion, EmailMedia,
                      EmailSavedBlock, Membership, User)
from ..permissions import has_permission

router = APIRouter(tags=["email-design"])
B = "/api/v1/businesses/{business_id}/email"

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_WIDTH = 1600
VERSION_CAP = 20


def _can_view(m): return any(has_permission(m.role, p) for p in
    ("email.view", "inbox.view", "email.edit", "inbox.edit", "inbox.send", "email.send"))
def _can_create(m): return any(has_permission(m.role, p) for p in
    ("email.edit", "inbox.send", "inbox.edit"))
def _can_manage(m): return any(has_permission(m.role, p) for p in
    ("settings.edit", "email.accounts.manage", "email.brand.manage"))


def _require(db, business_id, user, check, label):
    m = get_membership(db, user, business_id)
    if not check(m):
        raise HTTPException(403, f"Missing permission: {label}")
    return m


def iso(v): return v.isoformat() if v else None


# ---------------- compile / starters ----------------
class CompileIn(BaseModel):
    design: Any = None
    design_json: str | None = Field(default=None, max_length=600000)
    subject: str = Field(default="", max_length=500)
    lite: bool | None = None


@router.post(B + "/design/compile")
def compile_endpoint(business_id: str, body: CompileIn,
                     user: User = Depends(current_user),
                     db: Session = Depends(get_db)):
    _require(db, business_id, user, _can_view, "email.view or inbox.view")
    raw = body.design if body.design is not None else body.design_json
    if raw is None:
        raise HTTPException(422, "design or design_json is required")
    try:
        compiled = compile_design(raw, lite=body.lite)
    except DesignError as exc:
        raise HTTPException(422, str(exc))
    checks = design_checks(compiled["design"], compiled["html"], body.subject)
    return {"design": compiled["design"], "design_json": json.dumps(compiled["design"]),
            "html": compiled["html"], "body_html": compiled["html"],
            "text": compiled["text"], "body_text": compiled["text"],
            "preheader": compiled["preheader"], **checks}


@router.get(B + "/design/starters")
def starters(business_id: str, user: User = Depends(current_user),
             db: Session = Depends(get_db)):
    _require(db, business_id, user, _can_view, "email.view or inbox.view")
    return starter_templates()


# ---------------- brand kit ----------------
class BrandKitIn(BaseModel):
    logo_url: str | None = Field(default=None, max_length=1000)
    logo_alt: str | None = Field(default=None, max_length=300)
    primary_color: str = "#007A38"
    secondary_color: str = "#2E2E2E"
    background_color: str = "#F7F7F7"
    text_color: str = "#2E2E2E"
    link_color: str = "#007A38"
    font_family: str = "arial"
    button_background: str = "#007A38"
    button_color: str = "#ffffff"
    button_radius: int = Field(default=8, ge=0, le=40)


def _brand_dict(kit, business_id, can_edit):
    defaults = {"business_id": business_id, "logo_url": None, "logo_alt": None,
                "primary_color": "#007A38", "secondary_color": "#2E2E2E",
                "background_color": "#F7F7F7", "text_color": "#2E2E2E",
                "link_color": "#007A38", "font_family": "arial",
                "button_background": "#007A38", "button_color": "#ffffff",
                "button_radius": 8, "can_edit": can_edit}
    if kit is None:
        return defaults
    return {**defaults, "logo_url": kit.logo_url, "logo_alt": kit.logo_alt,
            "primary_color": kit.primary_color, "secondary_color": kit.secondary_color,
            "background_color": kit.background_color, "text_color": kit.text_color,
            "link_color": kit.link_color, "font_family": kit.font_family,
            "button_background": kit.button_background, "button_color": kit.button_color,
            "button_radius": kit.button_radius, "updated_at": iso(kit.updated_at)}


@router.get(B + "/brand-kit")
def get_brand_kit(business_id: str, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    m = _require(db, business_id, user, _can_view, "email.view or inbox.view")
    kit = db.query(BusinessBrandKit).filter_by(business_id=business_id).first()
    return _brand_dict(kit, business_id, _can_manage(m))


@router.put(B + "/brand-kit")
def put_brand_kit(business_id: str, body: BrandKitIn,
                  user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    _require(db, business_id, user, _can_manage,
             "email.brand.manage")
    from ..email_design import FONTS
    for field in ("primary_color", "secondary_color", "background_color",
                  "text_color", "link_color", "button_background", "button_color"):
        if not re.match(r"^#[0-9a-fA-F]{6}$", getattr(body, field) or ""):
            raise HTTPException(422, f"{field} must be a #RRGGBB color")
    if body.font_family not in FONTS:
        raise HTTPException(422, "font_family must be an email-safe font")
    if body.logo_url and not re.match(r"^https?://", body.logo_url.strip()):
        raise HTTPException(422, "logo_url must start with http:// or https://")
    kit = db.query(BusinessBrandKit).filter_by(business_id=business_id).first()
    if kit is None:
        kit = BusinessBrandKit(business_id=business_id)
        db.add(kit)
    for field, value in body.model_dump().items():
        setattr(kit, field, value.strip() if isinstance(value, str) else value)
    kit.logo_url = (body.logo_url or "").strip() or None
    kit.logo_alt = (body.logo_alt or "").strip() or None
    kit.updated_by_user_id = user.id
    db.flush()
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.brand_kit_updated", entity_type="business_brand_kit",
          entity_id=kit.id, details={})
    db.commit(); db.refresh(kit)
    return _brand_dict(kit, business_id, True)


# ---------------- saved blocks ----------------
class SavedBlockIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    block: Any = None
    block_json: str | None = Field(default=None, max_length=200000)


def _saved_dict(row, user, m):
    try:
        block = json.loads(row.block_json or "{}")
    except Exception:
        block = {}
    return {"id": row.id, "business_id": row.business_id, "name": row.name,
            "block": block, "block_json": row.block_json,
            "created_by_user_id": row.created_by_user_id,
            "can_delete": bool(row.created_by_user_id == user.id or _can_manage(m)),
            "created_at": iso(row.created_at), "updated_at": iso(row.updated_at)}


def _validated_block(raw):
    """A saved block is one section/block; validate via a throwaway design."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raise HTTPException(422, "block_json must be valid JSON")
    if not isinstance(raw, dict):
        raise HTTPException(422, "block must be an object")
    try:
        design = validate_design({"blocks": [raw], "lite": True})
    except DesignError as exc:
        raise HTTPException(422, str(exc))
    if not design["blocks"]:
        raise HTTPException(422, "block is empty")
    return design["blocks"][0]


@router.get(B + "/saved-blocks")
def list_saved_blocks(business_id: str, user: User = Depends(current_user),
                      db: Session = Depends(get_db)):
    m = _require(db, business_id, user, _can_view, "email.view or inbox.view")
    rows = (db.query(EmailSavedBlock).filter_by(business_id=business_id)
            .filter(EmailSavedBlock.deleted_at.is_(None))
            .order_by(EmailSavedBlock.created_at.desc()).all())
    return [_saved_dict(r, user, m) for r in rows]


@router.post(B + "/saved-blocks", status_code=201)
def create_saved_block(business_id: str, body: SavedBlockIn,
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    m = _require(db, business_id, user, _can_create,
                 "email.edit or inbox.send or inbox.edit")
    block = _validated_block(body.block if body.block is not None else body.block_json)
    row = EmailSavedBlock(business_id=business_id, name=body.name.strip(),
                          block_json=json.dumps(block),
                          created_by_user_id=user.id)
    db.add(row); db.flush()
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.saved_block_created", entity_type="email_saved_block",
          entity_id=row.id, details={"name": row.name})
    db.commit(); db.refresh(row)
    return _saved_dict(row, user, m)


@router.delete(B + "/saved-blocks/{block_id}")
def delete_saved_block(business_id: str, block_id: str,
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    m = _require(db, business_id, user, _can_create,
                 "email.edit or inbox.send or inbox.edit")
    row = db.query(EmailSavedBlock).filter_by(
        id=block_id, business_id=business_id).filter(
        EmailSavedBlock.deleted_at.is_(None)).first()
    if not row:
        raise HTTPException(404, "Saved block not found")
    if row.created_by_user_id != user.id and not _can_manage(m):
        raise HTTPException(403, "Only the creator or an owner/admin/manager can delete this saved block")
    row.deleted_at = now()
    db.commit()
    return {"deleted": True}


# ---------------- media library ----------------
def _media_root() -> Path:
    root = Path(get_settings().upload_data_dir) / "email-media"
    root.mkdir(parents=True, exist_ok=True)
    return root


def media_token(media_id: str) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, f"email-media:{media_id}".encode(),
                    hashlib.sha256).hexdigest()[:32]


def media_public_url(row: EmailMedia) -> str:
    ext = Path(row.storage_key).suffix
    return f"{base_url()}/api/v1/public/email-media/{row.id}{ext}?t={media_token(row.id)}"


def _media_dict(row):
    return {"id": row.id, "business_id": row.business_id, "filename": row.filename,
            "content_type": row.content_type, "size_bytes": row.size_bytes,
            "width": row.width, "height": row.height, "alt_text": row.alt_text,
            "url": media_public_url(row), "public_url": media_public_url(row),
            "created_at": iso(row.created_at)}


_FORMATS = {"PNG": ("image/png", ".png"), "JPEG": ("image/jpeg", ".jpg"),
            "WEBP": ("image/webp", ".webp"), "GIF": ("image/gif", ".gif")}


def process_image(data: bytes) -> tuple[bytes, str, str, int, int]:
    """Validate by content (Pillow), strip metadata, resize to max width,
    recompress. Returns (bytes, content_type, ext, width, height).
    SVG and anything non-raster are rejected."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 40_000_000
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        img = Image.open(io.BytesIO(data))
        fmt = img.format
    except Exception:
        raise HTTPException(422, "File is not a valid image (PNG, JPEG, WebP or GIF)")
    if fmt not in _FORMATS:
        raise HTTPException(422, "Only PNG, JPEG, WebP or GIF images are allowed")
    content_type, ext = _FORMATS[fmt]
    if fmt == "GIF" and img.width <= MAX_IMAGE_WIDTH:
        return data, content_type, ext, img.width, img.height
    img.load()
    if img.width > MAX_IMAGE_WIDTH:
        ratio = MAX_IMAGE_WIDTH / img.width
        img = img.resize((MAX_IMAGE_WIDTH, max(1, round(img.height * ratio))),
                         Image.LANCZOS)
    out = io.BytesIO()
    if fmt == "JPEG":
        img.convert("RGB").save(out, "JPEG", quality=82, optimize=True)
    elif fmt == "PNG":
        img.save(out, "PNG", optimize=True)
    elif fmt == "WEBP":
        img.save(out, "WEBP", quality=82)
    else:  # oversized GIF -> first frame PNG
        img.convert("RGBA").save(out, "PNG", optimize=True)
        content_type, ext = "image/png", ".png"
    return out.getvalue(), content_type, ext, img.width, img.height


@router.get(B + "/media")
def list_media(business_id: str, user: User = Depends(current_user),
               db: Session = Depends(get_db)):
    _require(db, business_id, user, _can_view, "email.view or inbox.view")
    rows = (db.query(EmailMedia).filter_by(business_id=business_id)
            .order_by(EmailMedia.created_at.desc()).limit(200).all())
    return [_media_dict(r) for r in rows]


@router.post(B + "/media", status_code=201)
async def upload_media(business_id: str, file: UploadFile = File(...),
                       alt_text: str = Form(...),
                       user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    _require(db, business_id, user, _can_create,
             "email.edit or inbox.send or inbox.edit")
    alt = (alt_text or "").strip()
    if not alt:
        raise HTTPException(422, "alt_text is required for email images")
    data = await file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(422, "Image is larger than 5 MB")
    if not data:
        raise HTTPException(422, "Empty file")
    processed, content_type, ext, width, height = process_image(data)
    storage_key = f"{business_id}/{uuid.uuid4().hex}{ext}"
    dest = _media_root() / storage_key
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(processed)
    row = EmailMedia(business_id=business_id,
                     filename=Path(file.filename or "image").name[:300],
                     storage_key=storage_key, content_type=content_type,
                     size_bytes=len(processed), width=width, height=height,
                     alt_text=alt[:300], uploaded_by_user_id=user.id)
    db.add(row); db.flush()
    audit(db, business_id=business_id, actor_id=user.id,
          action="email.media_uploaded", entity_type="email_media",
          entity_id=row.id, details={"content_type": content_type,
                                     "size_bytes": len(processed)})
    db.commit(); db.refresh(row)
    return _media_dict(row)


@router.delete(B + "/media/{media_id}")
def delete_media(business_id: str, media_id: str,
                 user: User = Depends(current_user),
                 db: Session = Depends(get_db)):
    _require(db, business_id, user, _can_create,
             "email.edit or inbox.send or inbox.edit")
    row = db.query(EmailMedia).filter_by(id=media_id, business_id=business_id).first()
    if not row:
        raise HTTPException(404, "Media not found")
    path = (_media_root() / row.storage_key).resolve()
    if str(path).startswith(str(_media_root().resolve())) and path.exists():
        path.unlink()
    db.delete(row)
    db.commit()
    return {"deleted": True}


@router.get("/api/v1/public/email-media/{media_ref}")
def public_media(media_ref: str, t: str = Query(default=""),
                 db: Session = Depends(get_db)):
    """Public (email-client) serving: unguessable id + HMAC token, generated
    storage key only — no path traversal, no directory listing."""
    media_id = media_ref.rsplit(".", 1)[0]
    if not re.match(r"^[0-9a-f-]{36}$", media_id) or not hmac.compare_digest(
            t or "", media_token(media_id)):
        raise HTTPException(404, "Not found")
    row = db.get(EmailMedia, media_id)
    if row is None:
        raise HTTPException(404, "Not found")
    root = _media_root().resolve()
    path = (root / row.storage_key).resolve()
    if not str(path).startswith(str(root)) or not path.exists():
        raise HTTPException(404, "Not found")
    return FileResponse(path, media_type=row.content_type, headers={
        "Cache-Control": "public, max-age=31536000, immutable",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox"})


# ---------------- design versions ----------------
def snapshot_design(db: Session, *, business_id: str, entity_type: str,
                    entity_id: str, subject: str, design_json: str | None,
                    body_html: str, body_text: str, user_id: str | None):
    """Record a capped history snapshot (called by save endpoints)."""
    if not entity_id or not design_json:
        return
    db.add(EmailDesignVersion(
        business_id=business_id, entity_type=entity_type, entity_id=entity_id,
        subject=(subject or "")[:500], design_json=design_json,
        body_html=body_html or "", body_text=body_text or "",
        created_by_user_id=user_id))
    db.flush()
    rows = (db.query(EmailDesignVersion)
            .filter_by(business_id=business_id, entity_type=entity_type,
                       entity_id=entity_id)
            .order_by(EmailDesignVersion.created_at.desc(),
                      EmailDesignVersion.id.desc()).all())
    for old in rows[VERSION_CAP:]:
        db.delete(old)


@router.get(B + "/design-versions")
def list_versions(business_id: str, entity_type: str, entity_id: str,
                  user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    _require(db, business_id, user, _can_view, "email.view or inbox.view")
    rows = (db.query(EmailDesignVersion)
            .filter_by(business_id=business_id, entity_type=entity_type,
                       entity_id=entity_id)
            .order_by(EmailDesignVersion.created_at.desc())
            .limit(VERSION_CAP).all())
    return [{"id": r.id, "entity_type": r.entity_type, "entity_id": r.entity_id,
             "subject": r.subject, "created_by_user_id": r.created_by_user_id,
             "created_at": iso(r.created_at)} for r in rows]


@router.post(B + "/design-versions/{version_id}/restore")
def restore_version(business_id: str, version_id: str,
                    user: User = Depends(current_user),
                    db: Session = Depends(get_db)):
    """Return the snapshot payload; the editor applies it and the normal
    save endpoint persists it (restore never writes behind the editor)."""
    _require(db, business_id, user, _can_create,
             "email.edit or inbox.send or inbox.edit")
    row = db.query(EmailDesignVersion).filter_by(
        id=version_id, business_id=business_id).first()
    if not row:
        raise HTTPException(404, "Version not found")
    design = None
    if row.design_json:
        try:
            design = json.loads(row.design_json)
        except Exception:
            design = None
    return {"id": row.id, "entity_type": row.entity_type,
            "entity_id": row.entity_id, "subject": row.subject,
            "design": design, "design_json": row.design_json,
            "body_html": row.body_html, "body_text": row.body_text}

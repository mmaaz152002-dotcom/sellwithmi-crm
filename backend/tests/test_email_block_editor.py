"""Email block editor: design compile (table HTML/inline CSS/VML/responsive/
dark/preheader/locked footer), sanitizer, variable fallback + conditional
blocks at render, media library validation/isolation/public token,
brand kit/saved blocks permissions, versions, migration 0019."""
import io
import json

H = {"X-Requested-With": "XMLHttpRequest"}
client = None
_state = {}
Base = SessionLocal = engine = app = None
Contact = ContactBusiness = ContactTag = Membership = Tag = User = None
hash_password = None


def design(blocks=None, **settings):
    return {"version": 1, "mode": "blocks",
            "settings": {"preheader": "Preview text here", **settings},
            "blocks": blocks if blocks is not None else [
                {"type": "section", "columns": 2, "style": {"padding": 8},
                 "cols": [
                     [{"type": "heading",
                       "props": {"text": "Hi {{first_name|there}}", "level": 1},
                       "style": {"padding": 8, "align": "left"}}],
                     [{"type": "text",
                       "props": {"html": "<p>Welcome to <strong>{{business_name}}</strong></p>"},
                       "style": {"padding": 8, "align": "left"}}]]},
                {"type": "button",
                 "props": {"label": "Get started",
                           "href": "https://example.org/start?utm_source=email"},
                 "style": {"padding": 12, "align": "center"}},
            ]}


def setup():
    if _state:
        return _state
    global client, Base, SessionLocal, engine, app
    global Contact, ContactBusiness, ContactTag, Membership, Tag, User
    global hash_password
    from fastapi.testclient import TestClient
    from app.db import Base as _Base, SessionLocal as _SL, engine as _engine
    from app.main import app as _app
    from app.models import (Contact as _C, ContactBusiness as _CB,
                            ContactTag as _CT, Membership as _Mem, Tag as _Tag,
                            User as _User)
    from app.security import hash_password as _hp
    Base, SessionLocal, engine, app = _Base, _SL, _engine, _app
    Contact, ContactBusiness, ContactTag = _C, _CB, _CT
    Membership, Tag, User, hash_password = _Mem, _Tag, _User, _hp
    Base.metadata.create_all(engine)
    client = TestClient(app)
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/register", json={
            "name": "Gerald", "email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code in (200, 201), r.text

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["A"], _state["B"] = biz("BE Alpha"), biz("BE Beta")
    db = SessionLocal()
    for key, email, role, business in [
            ("sales", "sales-be@test.hu", "sales", _state["A"]),
            ("viewer", "viewer-be@test.hu", "viewer", _state["A"]),
            ("sales_b", "salesb-be@test.hu", "sales", _state["B"])]:
        user = db.query(User).filter_by(email=email).first()
        if not user:
            user = User(name=key.title(), email=email,
                        password_hash=hash_password("Password123!"))
            db.add(user); db.flush()
        if not db.query(Membership).filter_by(
                user_id=user.id, business_id=business).first():
            db.add(Membership(user_id=user.id, business_id=business, role=role))
    db.commit(); db.close()
    return _state


def login(email):
    r = client.post("/api/v1/auth/login",
                    json={"email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    return r


def owner_login():
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code == 200, r.text


def test_compiler_snapshot_table_inline_vml_responsive_dark():
    setup(); owner_login()
    from app.email_design import compile_design
    out = compile_design(design())
    html = out["html"]
    assert html.startswith("<!DOCTYPE html>")
    assert 'name="color-scheme" content="light dark"' in html
    assert "@media only screen and (max-width:620px)" in html
    assert ".crm-col{display:block!important" in html
    assert "@media (prefers-color-scheme:dark)" in html
    assert '<table role="presentation"' in html
    assert 'class="crm-col"' in html
    assert "font-family:Arial" in html  # inline CSS
    assert "<v:roundrect" in html and "Get started" in html  # Outlook VML
    assert "mso-hide:all" in html
    assert "Preview text here" in html  # preheader hidden div
    assert 'data-crm-design-footer="1"' in html  # locked footer auto-appended
    assert out["preheader"] == "Preview text here"
    # plain text generated, variables preserved for send-time rendering
    assert "Hi {{first_name|there}}" in out["text"]
    assert "Get started: https://example.org/start?utm_source=email" in out["text"]
    assert "crm-cond" not in out["text"]
    # round-trip: normalized design recompiles identically
    again = compile_design(out["design"])
    assert again["html"] == html and again["text"] == out["text"]


def test_compiler_lite_fragment_and_raw_mode():
    setup()
    from app.email_design import compile_design
    lite = compile_design({**design(), "lite": True}, lite=True)
    assert "<!DOCTYPE" not in lite["html"]
    assert "data-crm-design-footer" not in lite["html"]
    raw = compile_design({"mode": "raw",
                          "raw_html": "<p>Hi</p><script>alert(1)</script>"})
    assert "<script" not in raw["html"] and "alert" not in raw["html"]
    assert "Hi" in raw["text"]


def test_sanitizer_strips_scripts_handlers_and_unsafe_styles():
    setup()
    from app.email_service import sanitize_html
    dirty = ('<p onclick="x()" style="color:red;background:url(javascript:x);'
             'font-size:16px">hi</p><a href="javascript:alert(1)">x</a>'
             '<iframe src="https://evil.example"></iframe>'
             '<style>@import "https://evil.example/x.css";</style>'
             '<img src="https://example.org/a.png" alt="a" onerror="x()">')
    clean = sanitize_html(dirty)
    assert "onclick" not in clean and "javascript:" not in clean
    assert "iframe" not in clean and "@import" not in clean
    assert "onerror" not in clean
    assert "color:red" in clean and "font-size:16px" in clean
    assert 'alt="a"' in clean


def test_image_alt_required_and_checks():
    setup(); owner_login()
    a = _state["A"]
    bad = design([{"type": "image", "props": {"src": "https://example.org/a.png",
                                              "alt": ""},
                   "style": {"padding": 8, "align": "left"}}])
    r = client.post(f"/api/v1/businesses/{a}/email/design/compile",
                    json={"design": bad, "subject": "FREE MONEY!!! act now"},
                    headers=H)
    assert r.status_code == 422 and "alt" in r.json()["error"]["message"]
    r = client.post(f"/api/v1/businesses/{a}/email/design/compile",
                    json={"design": design(),
                          "subject": "FREE MONEY!!! act now " + "x" * 60},
                    headers=H)
    assert r.status_code == 200, r.text
    codes = {w["code"] for w in r.json()["warnings"]}
    assert "subject_spam_word" in codes and "subject_long" in codes
    assert r.json()["links"][0]["status"] == "ok"
    assert r.json()["html_size_kb"] > 0


def test_template_campaign_sequence_design_round_trip_and_versions():
    setup(); owner_login()
    a = _state["A"]
    r = client.post(f"/api/v1/businesses/{a}/email/templates", json={
        "name": "BE template", "subject": "Hello {{first_name|there}}",
        "design_json": json.dumps(design()), "purpose": "campaign",
        "visibility": "shared"}, headers=H)
    assert r.status_code == 201, r.text
    tpl = r.json()
    assert tpl["design_json"] and tpl["preheader"] == "Preview text here"
    assert "<v:roundrect" in tpl["body_html"]
    assert "Get started:" in tpl["body_text"]
    stored = json.loads(tpl["design_json"])
    assert stored["blocks"][-1]["type"] == "footer"  # locked footer persisted

    # update -> version history grows; restore returns the snapshot
    r = client.patch(f"/api/v1/businesses/{a}/email/templates/{tpl['id']}",
                     json={"subject": "Updated subject",
                           "design_json": json.dumps(design())}, headers=H)
    assert r.status_code == 200, r.text
    r = client.get(f"/api/v1/businesses/{a}/email/design-versions"
                   f"?entity_type=template&entity_id={tpl['id']}")
    assert r.status_code == 200 and len(r.json()) >= 2
    version_id = r.json()[-1]["id"]
    r = client.post(f"/api/v1/businesses/{a}/email/design-versions/"
                    f"{version_id}/restore", headers=H)
    assert r.status_code == 200 and r.json()["design"]["blocks"]

    r = client.post(f"/api/v1/businesses/{a}/email/campaigns", json={
        "name": "BE campaign", "subject": "Launch",
        "design_json": json.dumps(design())}, headers=H)
    assert r.status_code == 201, r.text
    assert r.json()["design_json"] and "<table" in r.json()["body_html"]

    r = client.post(f"/api/v1/businesses/{a}/email/sequences", json={
        "name": "BE sequence", "steps": [
            {"subject": "Step 1", "design_json": json.dumps(design())}]},
        headers=H)
    assert r.status_code == 201, r.text
    step = r.json()["steps"][0]
    assert step["design_json"] and "<v:roundrect" in step["body_html"]


def test_footer_signature_lite_design():
    setup(); owner_login()
    a = _state["A"]
    lite = {**design([{"type": "text",
                       "props": {"html": "<p>BE footer line</p>"},
                       "style": {"padding": 4, "align": "left"}}]), "lite": True}
    r = client.put(f"/api/v1/businesses/{a}/email/footer", json={
        "enabled": True, "design_json": json.dumps(lite)}, headers=H)
    assert r.status_code == 200, r.text
    assert "BE footer line" in r.json()["body_html"]
    assert "<!DOCTYPE" not in r.json()["body_html"]
    assert r.json()["design_json"]
    r = client.put(f"/api/v1/businesses/{a}/email/my-signature", json={
        "enabled": True, "design_json": json.dumps(lite)}, headers=H)
    assert r.status_code == 200 and r.json()["design_json"]


def test_variable_fallback_and_conditional_blocks():
    setup(); owner_login()
    a = _state["A"]
    from app.email_design import compile_design
    from app.email_service import render_email
    blocks = [
        {"type": "text", "props": {"html": "<p>Hi {{first_name|friend}}</p>"},
         "style": {"padding": 8, "align": "left"}},
        {"type": "text", "props": {"html": "<p>VIP offer</p>"},
         "style": {"padding": 8, "align": "left"},
         "condition": {"kind": "tag", "value": "vip", "negate": False}},
        {"type": "text", "props": {"html": "<p>Customer thanks</p>"},
         "style": {"padding": 8, "align": "left"},
         "condition": {"kind": "lifecycle", "value": "customer", "negate": False}},
        {"type": "text", "props": {"html": "<p>Not VIP yet</p>"},
         "style": {"padding": 8, "align": "left"},
         "condition": {"kind": "tag", "value": "vip", "negate": True}},
    ]
    compiled = compile_design(design(blocks))
    assert "crm-cond:tag:vip" in compiled["html"]
    db = SessionLocal()
    contact = Contact(first_name="", last_name="NoName",
                      email="be-cond@test.hu")
    db.add(contact); db.flush()
    cb = ContactBusiness(business_id=a, contact_id=contact.id,
                         lifecycle_stage="customer", email_status="subscribed")
    db.add(cb); db.flush()
    rendered = render_email(db, business_id=a, subject="Hi",
                            body_html=compiled["html"],
                            body_text=compiled["text"], cb=cb,
                            purpose="campaign")
    assert "Hi friend" in rendered["html"]  # fallback
    assert "VIP offer" not in rendered["html"]
    assert "Customer thanks" in rendered["html"]
    assert "Not VIP yet" in rendered["html"]
    assert "crm-cond" not in rendered["html"]
    assert "VIP offer" not in rendered["text"]
    tag = Tag(business_id=a, name="vip")
    db.add(tag); db.flush()
    db.add(ContactTag(business_id=a, contact_business_id=cb.id, tag_id=tag.id))
    db.commit()
    rendered = render_email(db, business_id=a, subject="Hi",
                            body_html=compiled["html"],
                            body_text=compiled["text"], cb=cb,
                            purpose="campaign")
    assert "VIP offer" in rendered["html"]
    assert "Not VIP yet" not in rendered["html"]
    db.close()


def _png_bytes(width=40, height=20):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (0, 177, 79)).save(buf, "PNG")
    return buf.getvalue()


def test_media_upload_validation_isolation_public_token():
    setup(); owner_login()
    a, b = _state["A"], _state["B"]
    # alt required
    r = client.post(f"/api/v1/businesses/{a}/email/media",
                    files={"file": ("x.png", _png_bytes(), "image/png")},
                    data={"alt_text": "  "}, headers=H)
    assert r.status_code == 422
    # svg / non-image rejected by content
    r = client.post(f"/api/v1/businesses/{a}/email/media",
                    files={"file": ("x.svg", b"<svg onload=alert(1)>", "image/svg+xml")},
                    data={"alt_text": "evil"}, headers=H)
    assert r.status_code == 422
    # oversized dimensions resized to max 1600 wide
    r = client.post(f"/api/v1/businesses/{a}/email/media",
                    files={"file": ("big.png", _png_bytes(2400, 600), "image/png")},
                    data={"alt_text": "Big hero"}, headers=H)
    assert r.status_code == 201, r.text
    media = r.json()
    assert media["width"] == 1600 and media["alt_text"] == "Big hero"
    assert "/api/v1/public/email-media/" in media["url"] and "?t=" in media["url"]
    # public serving with token; without token 404; traversal 404
    path = media["url"].split("8000")[-1] if "8000" in media["url"] else \
        "/api/v1/public/email-media/" + media["url"].split("/email-media/")[-1]
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    r = client.get(path.split("?")[0])
    assert r.status_code == 404
    r = client.get("/api/v1/public/email-media/..%2f..%2fetc?t=x")
    assert r.status_code == 404
    # business isolation: B cannot list/delete A's media
    login("salesb-be@test.hu")
    r = client.get(f"/api/v1/businesses/{b}/email/media")
    assert r.status_code == 200 and all(m["id"] != media["id"] for m in r.json())
    r = client.delete(f"/api/v1/businesses/{b}/email/media/{media['id']}",
                      headers=H)
    assert r.status_code == 404
    owner_login()
    r = client.delete(f"/api/v1/businesses/{a}/email/media/{media['id']}",
                      headers=H)
    assert r.status_code == 200
    r = client.get(path)
    assert r.status_code == 404


def test_brand_kit_saved_blocks_starters_permissions():
    setup(); owner_login()
    a = _state["A"]
    r = client.get(f"/api/v1/businesses/{a}/email/design/starters")
    assert r.status_code == 200
    keys = {s["key"] for s in r.json()}
    assert keys == {"announcement", "newsletter", "product_launch", "cold_plain"}
    from app.email_design import compile_design
    for starter in r.json():
        assert compile_design(starter["design"])["html"]

    login("sales-be@test.hu")
    r = client.put(f"/api/v1/businesses/{a}/email/brand-kit",
                   json={"primary_color": "#123456"}, headers=H)
    assert r.status_code == 403  # brand kit edit = manager+
    r = client.get(f"/api/v1/businesses/{a}/email/brand-kit")
    assert r.status_code == 200 and r.json()["can_edit"] is False
    r = client.post(f"/api/v1/businesses/{a}/email/saved-blocks", json={
        "name": "Sales hero",
        "block": {"type": "heading", "props": {"text": "Hero", "level": 1},
                  "style": {"padding": 8, "align": "left"}}}, headers=H)
    assert r.status_code == 201, r.text
    saved_id = r.json()["id"]

    login("viewer-be@test.hu")
    r = client.post(f"/api/v1/businesses/{a}/email/design/compile",
                    json={"design": design()}, headers=H)
    assert r.status_code == 403  # viewer has no email permission
    r = client.post(f"/api/v1/businesses/{a}/email/saved-blocks", json={
        "name": "Nope", "block": {"type": "text", "props": {"html": "<p>x</p>"}}},
        headers=H)
    assert r.status_code == 403

    owner_login()
    r = client.put(f"/api/v1/businesses/{a}/email/brand-kit", json={
        "logo_url": "https://example.org/logo.png", "logo_alt": "Logo",
        "primary_color": "#123456", "button_background": "#123456"},
        headers=H)
    assert r.status_code == 200 and r.json()["primary_color"] == "#123456"
    r = client.get(f"/api/v1/businesses/{a}/email/saved-blocks")
    assert any(row["id"] == saved_id for row in r.json())
    r = client.delete(f"/api/v1/businesses/{a}/email/saved-blocks/{saved_id}",
                      headers=H)
    assert r.status_code == 200


def test_migration_0019_up_down_up(tmp_path):
    import os
    import sqlite3
    import subprocess
    import sys
    backend = os.path.join(os.path.dirname(__file__), "..")
    db_path = str(tmp_path / "mig0019.db")
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_path}",
           "SECRET_KEY": "test-secret-key-at-least-32-characters-long"}

    def alembic(*args):
        r = subprocess.run([sys.executable, "-m", "alembic", *args],
                           cwd=backend, env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr

    alembic("upgrade", "0018")
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO businesses (id, name, slug) VALUES ('b1', 'B', 'b')")
    conn.execute(
        "INSERT INTO email_templates (id, business_id, name, subject, body_html,"
        " body_text, category, visibility, purpose, variables, created_at,"
        " updated_at) VALUES ('t1', 'b1', 'Old', 'Hi', '<p>x</p>', '',"
        " 'general', 'shared', 'general', '[]', '2027-01-01', '2027-01-01')")
    conn.commit(); conn.close()

    alembic("upgrade", "head")
    conn = sqlite3.connect(db_path)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"email_media", "business_brand_kits", "email_saved_blocks",
            "email_design_versions"} <= tables
    cols = {r[1] for r in conn.execute("PRAGMA table_info(email_templates)")}
    assert {"design_json", "preheader"} <= cols
    assert conn.execute("SELECT name FROM email_templates WHERE id='t1'"
                        ).fetchone()[0] == "Old"
    conn.close()

    alembic("downgrade", "0018")
    conn = sqlite3.connect(db_path)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "email_media" not in tables
    cols = {r[1] for r in conn.execute("PRAGMA table_info(email_templates)")}
    assert "design_json" not in cols
    assert conn.execute("SELECT name FROM email_templates WHERE id='t1'"
                        ).fetchone()
    conn.close()

    alembic("upgrade", "head")
    conn = sqlite3.connect(db_path)
    assert conn.execute("SELECT name FROM email_templates WHERE id='t1'"
                        ).fetchone()[0] == "Old"
    conn.close()

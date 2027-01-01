"""Phase 3 tests. Runs after test_foundation (alphabetical), sharing its DB/owner."""
from fastapi.testclient import TestClient
from app.main import app

H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}
def setup():
    if _state: return _state["KH"], _state["SW"]
    r = client.post("/api/v1/auth/login", json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login", json={"email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code == 200, r.text
    def make_business(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]
    _state["KH"] = make_business("Phase3 Khutbif")
    _state["SW"] = make_business("Phase3 Sellwithmi")
    return _state["KH"], _state["SW"]
class _Lazy:
    def __init__(self, key): self.key = key
    def __format__(self, spec): return format(setup()[0] if self.key == "KH" else setup()[1], spec)
    def __str__(self): return setup()[0] if self.key == "KH" else setup()[1]
KH = _Lazy("KH"); SW = _Lazy("SW")

def import_and_wait(business_id, files, data):
    """Import is a background job now: POST 202, poll until done."""
    r = client.post(f"/api/v1/businesses/{business_id}/contacts/import",
                    files=files, data=data, headers=H)
    assert r.status_code == 202, r.text
    job = r.json()
    for _ in range(100):
        if job["status"] in ("done", "failed"):
            break
        job = client.get(
            f"/api/v1/businesses/{business_id}/contacts/import/{job['id']}").json()
    assert job["status"] == "done", job
    return job

def test_contact_company_tag_list_custom_field_crud():
    comp = client.post(f"/api/v1/businesses/{KH}/companies", json={"name": "Al-Noor Mosque", "domain": "alnoor.example", "country": "Germany"}, headers=H)
    assert comp.status_code == 201, comp.text
    tag = client.post(f"/api/v1/businesses/{KH}/tags", json={"name": "Mosque"}, headers=H).json()
    lst = client.post(f"/api/v1/businesses/{KH}/lists", json={"name": "Outreach"}, headers=H).json()
    cf = client.post(f"/api/v1/businesses/{KH}/custom-fields",
                     json={"key": "congregation_size", "label": "Congregation size", "field_type": "number"}, headers=H)
    assert cf.status_code == 201, cf.text
    r = client.post(f"/api/v1/businesses/{KH}/contacts", json={
        "first_name": "Ahmed", "last_name": "Khan", "email": "ahmed@alnoor.example", "phone": "+49170123",
        "city": "Berlin", "country": "Germany", "company_id": comp.json()["id"], "company_role": "Chair",
        "lifecycle_stage": "customer", "lead_score": 86, "source": "cold_email",
        "tag_ids": [tag["id"]], "list_ids": [lst["id"]], "custom_fields": {"congregation_size": 450}}, headers=H)
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["company_name"] == "Al-Noor Mosque" and c["tags"][0]["name"] == "Mosque"
    assert c["custom_fields"]["congregation_size"] == 450
    # invalid custom value rejected
    bad = client.patch(f"/api/v1/businesses/{KH}/contacts/{c['id']}", json={"custom_fields": {"congregation_size": "big"}}, headers=H)
    assert bad.status_code == 422
    # note + timeline
    assert client.post(f"/api/v1/businesses/{KH}/contacts/{c['id']}/notes", json={"body": "Wants Majlis plan"}, headers=H).status_code == 201
    tl = client.get(f"/api/v1/businesses/{KH}/contacts/{c['id']}/timeline").json()
    assert {e["event_type"] for e in tl} >= {"contact_created", "note_added"}
    # company profile lists contact
    prof = client.get(f"/api/v1/businesses/{KH}/companies/{comp.json()['id']}").json()
    assert prof["contact_count"] == 1 and prof["contacts"][0]["email"] == "ahmed@alnoor.example"

def test_isolation_same_person_separate_business_state():
    # same person added to Sellwithmi: separate tags/consent/lifecycle
    r = client.post(f"/api/v1/businesses/{SW}/contacts", json={
        "first_name": "Ahmed", "last_name": "Khan", "email": "ahmed@alnoor.example",
        "lifecycle_stage": "lead", "email_status": "unsubscribed", "consent_status": "denied"}, headers=H)
    assert r.status_code == 201, r.text
    sw_contact = r.json()
    assert sw_contact["tags"] == [] and sw_contact["email_status"] == "unsubscribed"
    kh_contacts = client.get(f"/api/v1/businesses/{KH}/contacts").json()["items"]
    kh_ahmed = next(c for c in kh_contacts if c["email"] == "ahmed@alnoor.example")
    assert kh_ahmed["email_status"] == "subscribed" and kh_ahmed["lifecycle_stage"] == "customer"
    assert kh_ahmed["contact_id"] == sw_contact["contact_id"]  # person stored once
    # cross-business id access is 404
    assert client.get(f"/api/v1/businesses/{SW}/contacts/{kh_ahmed['id']}").status_code == 404
    assert client.get(f"/api/v1/businesses/{KH}/contacts/{sw_contact['id']}").status_code == 404
    # duplicate in same business rejected
    dup = client.post(f"/api/v1/businesses/{KH}/contacts", json={"email": "ahmed@alnoor.example"}, headers=H)
    assert dup.status_code == 409

def test_segment_preview_and_contacts():
    seg = client.post(f"/api/v1/businesses/{KH}/segments", json={
        "name": "Customers DE", "rules": {"match": "all", "conditions": [
            {"field": "lifecycle_stage", "op": "eq", "value": "customer"},
            {"field": "country", "op": "eq", "value": "Germany"}]}}, headers=H)
    assert seg.status_code == 201 and seg.json()["contact_count"] == 1, seg.text
    rows = client.get(f"/api/v1/businesses/{KH}/segments/{seg.json()['id']}/contacts").json()["items"]
    assert [r["email"] for r in rows] == ["ahmed@alnoor.example"]
    prev = client.post(f"/api/v1/businesses/{KH}/segments/preview", json={
        "name": "x", "rules": {"match": "any", "conditions": [{"field": "lead_score", "op": "gte", "value": 80}]}}, headers=H)
    assert prev.json()["count"] == 1

def test_csv_import_duplicates_mapping_and_export():
    csv_data = "Full Name,Email Address,City\nYusuf Ali,yusuf@bilal.example,London\nAhmed Khan,ahmed@alnoor.example,Berlin\nSara Nagy,sara@store.example,Budapest\n"
    # mapping only email/city; names unmapped -> still created by email
    files = {"file": ("contacts.csv", csv_data, "text/csv")}
    job = import_and_wait(KH, files,
                    {"mapping": '{"email":"Email Address","city":"City"}', "duplicate": "skip"})
    assert job["created"] == 2 and job["skipped"] == 1, job
    # update mode updates existing
    job2 = import_and_wait(KH, {"file": ("c.csv", csv_data, "text/csv")},
                     {"mapping": '{"email":"Email Address","city":"City"}', "duplicate": "update"})
    assert job2["updated"] == 3, job2
    exp = client.get(f"/api/v1/businesses/{KH}/contacts-export")
    assert exp.status_code == 200 and "ahmed@alnoor.example" in exp.text and "yusuf@bilal.example" in exp.text

def test_bulk_merge_soft_delete_restore_gdpr():
    rows = client.get(f"/api/v1/businesses/{KH}/contacts").json()["items"]
    yusuf = next(c for c in rows if c["email"] == "yusuf@bilal.example")
    sara = next(c for c in rows if c["email"] == "sara@store.example")
    tag = client.post(f"/api/v1/businesses/{KH}/tags", json={"name": "BulkTag"}, headers=H).json()
    r = client.post(f"/api/v1/businesses/{KH}/contacts/bulk",
                    json={"ids": [yusuf["id"], sara["id"]], "action": "add_tag", "tag_id": tag["id"]}, headers=H)
    assert r.json()["ok"] is True and r.json()["count"] == 2 and r.json()["succeeded"] == 2
    # merge sara into yusuf
    merged = client.post(f"/api/v1/businesses/{KH}/contacts/merge",
                         json={"source_id": sara["id"], "target_id": yusuf["id"]}, headers=H)
    assert merged.status_code == 200 and any(t["name"] == "BulkTag" for t in merged.json()["tags"])
    assert client.get(f"/api/v1/businesses/{KH}/contacts/{sara['id']}").status_code == 404
    # soft delete + restore
    assert client.delete(f"/api/v1/businesses/{KH}/contacts/{yusuf['id']}", headers=H).status_code == 200
    assert client.post(f"/api/v1/businesses/{KH}/contacts/{yusuf['id']}/restore", headers=H).status_code == 200
    # GDPR export + delete (person only in KH -> anonymized)
    exp = client.get(f"/api/v1/businesses/{KH}/contacts/{yusuf['id']}/gdpr-export")
    assert exp.status_code == 200 and exp.json()["email"] == "yusuf@bilal.example"
    dele = client.post(f"/api/v1/businesses/{KH}/contacts/{yusuf['id']}/gdpr-delete", headers=H)
    assert dele.json()["anonymized_person"] is True

def test_lead_form_public_submit_honeypot_double_optin():
    form = client.post(f"/api/v1/businesses/{KH}/forms", json={
        "name": "Demo request", "slug": "phase3-demo", "double_opt_in": True}, headers=H)
    assert form.status_code == 201, form.text
    pub = TestClient(app)  # no auth cookies
    r = pub.post("/api/v1/public/forms/phase3-demo/submit", json={
        "first_name": "Omar", "email": "omar@citymosque.example", "company_name": "City Mosque",
        "utm_source": "google", "message": "Interested in a demo"})
    assert r.status_code == 201 and r.json()["status"] == "pending_confirmation", r.text
    rows = client.get(f"/api/v1/businesses/{KH}/contacts", params={"search": "omar@citymosque"}).json()["items"]
    assert len(rows) == 1 and rows[0]["email_status"] == "pending" and rows[0]["company_name"] == "City Mosque"
    # honeypot: accepted silently, nothing stored
    r2 = pub.post("/api/v1/public/forms/phase3-demo/submit", json={"email": "bot@spam.example", "website_hp": "http://spam"})
    assert r2.status_code == 201
    assert client.get(f"/api/v1/businesses/{KH}/contacts", params={"search": "bot@spam"}).json()["items"] == []
    # validation
    assert pub.post("/api/v1/public/forms/phase3-demo/submit", json={"first_name": "NoContact"}).status_code == 422
    assert pub.post("/api/v1/public/forms/nope/submit", json={"email": "a@b.example"}).status_code == 404

def test_permissions_viewer_cannot_edit_contacts():
    # invite viewer to KH only, accept, verify read ok / write denied / SW invisible
    from app.db import SessionLocal
    from app.models import ActionToken
    from app.security import hash_token
    from datetime import datetime, timedelta, timezone
    db = SessionLocal()
    db.add(ActionToken(kind="invite", email="p3viewer@test.hu", token_hash=hash_token("p3-viewer-token"),
                       business_id=str(KH), role="viewer", expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
    db.commit(); db.close()
    c2 = TestClient(app)
    assert c2.post("/api/v1/auth/invite/accept", json={"token": "p3-viewer-token", "name": "Viewer", "password": "Password123!"}).status_code == 200
    assert c2.get(f"/api/v1/businesses/{KH}/contacts").status_code == 200
    assert c2.post(f"/api/v1/businesses/{KH}/contacts", json={"email": "x@y.example"}, headers=H).status_code == 403
    assert c2.get(f"/api/v1/businesses/{SW}/contacts").status_code == 404
    assert c2.delete(f"/api/v1/businesses/{KH}/contacts/whatever", headers=H).status_code == 403

def test_inline_create_dedupe_tags_lists_companies():
    # Tags: case-insensitive + whitespace duplicate returns existing (200), no new row.
    r1 = client.post(f"/api/v1/businesses/{KH}/tags", json={"name": "InlineTag"}, headers=H)
    assert r1.status_code == 201, r1.text
    r2 = client.post(f"/api/v1/businesses/{KH}/tags", json={"name": "  inlinetag "}, headers=H)
    assert r2.status_code == 200 and r2.json()["id"] == r1.json()["id"], r2.text
    names = [t["name"].lower() for t in client.get(f"/api/v1/businesses/{KH}/tags").json()]
    assert names.count("inlinetag") == 1
    # Lists: same contract.
    l1 = client.post(f"/api/v1/businesses/{KH}/lists", json={"name": "Inline List"}, headers=H)
    assert l1.status_code == 201, l1.text
    l2 = client.post(f"/api/v1/businesses/{KH}/lists", json={"name": "inline list"}, headers=H)
    assert l2.status_code == 200 and l2.json()["id"] == l1.json()["id"], l2.text
    # Companies: duplicate by case-insensitive name, and by normalized domain.
    c1 = client.post(f"/api/v1/businesses/{KH}/companies",
                     json={"name": "Inline Co", "website": "https://www.inline-co.example/about"}, headers=H)
    assert c1.status_code == 201 and c1.json()["domain"] == "inline-co.example", c1.text
    c2 = client.post(f"/api/v1/businesses/{KH}/companies", json={"name": " inline co "}, headers=H)
    assert c2.status_code == 200 and c2.json()["id"] == c1.json()["id"], c2.text
    c3 = client.post(f"/api/v1/businesses/{KH}/companies",
                     json={"name": "Other Name", "domain": "INLINE-CO.example/"}, headers=H)
    assert c3.status_code == 200 and c3.json()["id"] == c1.json()["id"], c3.text
    # Name matching one company + domain matching another is a real conflict.
    other = client.post(f"/api/v1/businesses/{KH}/companies",
                        json={"name": "Second Co", "domain": "second-co.example"}, headers=H)
    assert other.status_code == 201, other.text
    conflict = client.post(f"/api/v1/businesses/{KH}/companies",
                           json={"name": "Inline Co", "domain": "second-co.example"}, headers=H)
    assert conflict.status_code == 409, conflict.text
    # Same names in another business are separate records (isolation).
    sw_tag = client.post(f"/api/v1/businesses/{SW}/tags", json={"name": "inlinetag"}, headers=H)
    assert sw_tag.status_code == 201 and sw_tag.json()["id"] != r1.json()["id"]
    sw_co = client.post(f"/api/v1/businesses/{SW}/companies", json={"name": "Inline Co"}, headers=H)
    assert sw_co.status_code == 201 and sw_co.json()["id"] != c1.json()["id"]
    # Blank names rejected after trimming.
    assert client.post(f"/api/v1/businesses/{KH}/tags", json={"name": "   "}, headers=H).status_code == 422
    assert client.post(f"/api/v1/businesses/{KH}/lists", json={"name": "  "}, headers=H).status_code == 422
    assert client.post(f"/api/v1/businesses/{KH}/companies", json={"name": " "}, headers=H).status_code == 422
    # Viewer (contacts.view only, from previous test) cannot inline-create.
    viewer = TestClient(app)
    assert viewer.post("/api/v1/auth/login",
                       json={"email": "p3viewer@test.hu", "password": "Password123!"}).status_code == 200
    assert viewer.post(f"/api/v1/businesses/{KH}/tags", json={"name": "ViewerTag"}, headers=H).status_code == 403
    assert viewer.post(f"/api/v1/businesses/{KH}/lists", json={"name": "Viewer List"}, headers=H).status_code == 403
    assert viewer.post(f"/api/v1/businesses/{KH}/companies", json={"name": "Viewer Co"}, headers=H).status_code == 403
    assert viewer.post(f"/api/v1/businesses/{SW}/tags", json={"name": "ViewerTag"}, headers=H).status_code == 404

"""Contacts bulk operations: every action, filter mode, all-businesses
grouping/isolation, per-business permissions, large-delete confirm.

NOTE: app imports are deferred to setup() (collection-order safety, same
pattern as test_finance_ledger)."""
import uuid

H = {"X-Requested-With": "XMLHttpRequest"}
client = None
_state = {}


def setup():
    global client
    if _state:
        return _state
    from fastapi.testclient import TestClient
    from app.db import Base, SessionLocal, engine
    from app.main import app
    from app.models import Membership, User
    from app.security import hash_password
    Base.metadata.create_all(engine)
    client = TestClient(app)
    _state.update({"app": app, "SessionLocal": SessionLocal,
                   "Membership": Membership, "User": User,
                   "hash_password": hash_password, "TestClient": TestClient})
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu",
                          "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu",
                              "password": "Password123!"})
    assert r.status_code == 200, r.text
    _state["owner_id"] = r.json()["user"]["id"]

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["A"], _state["B"] = biz("Bulk Alpha"), biz("Bulk Beta")

    def contact(business, first, email, **kw):
        r = client.post(f"/api/v1/businesses/{business}/contacts",
                        json={"first_name": first, "last_name": "Bulk",
                              "email": email, **kw}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()

    a, b = _state["A"], _state["B"]
    _state["a1"] = contact(a, "Ann", "ann@bulk.example")
    _state["a2"] = contact(a, "Ben", "ben@bulk.example")
    _state["a_cust"] = contact(a, "Cat", "cat@bulk.example",
                               lifecycle_stage="customer")
    _state["a_unsub"] = contact(a, "Uma", "uma@bulk.example",
                                email_status="unsubscribed")
    _state["b1"] = contact(b, "Bob", "bob@bulk.example")
    # Same person in both businesses: separate per-business rows.
    _state["shared_a"] = contact(a, "Sam", "sam@bulk.example")
    _state["shared_b"] = contact(b, "Sam", "sam@bulk.example")
    return _state


def A():
    return setup()["A"]


def B():
    return setup()["B"]


def bulk(business, ids, action, params=None, **extra):
    body = {"ids": ids, "action": action, "params": params or {}, **extra}
    return client.post(f"/api/v1/businesses/{business}/contacts/bulk",
                       json=body, headers=H)


def get(business, cb_id):
    r = client.get(f"/api/v1/businesses/{business}/contacts/{cb_id}")
    assert r.status_code == 200, r.text
    return r.json()


def _user_client(email, memberships):
    setup()
    SessionLocal, User = _state["SessionLocal"], _state["User"]
    Membership, hash_password = _state["Membership"], _state["hash_password"]
    db = SessionLocal()
    user = db.query(User).filter_by(email=email).first()
    if not user:
        user = User(name=email, email=email,
                    password_hash=hash_password("Password123!"))
        db.add(user)
        db.flush()
    for business_id, role in memberships:
        if not db.query(Membership).filter_by(
                user_id=user.id, business_id=business_id).first():
            db.add(Membership(user_id=user.id, business_id=business_id,
                              role=role))
    db.commit()
    db.close()
    c = _state["TestClient"](_state["app"])
    r = c.post("/api/v1/auth/login",
               json={"email": email, "password": "Password123!"})
    assert r.status_code == 200, r.text
    return c


def test_tag_list_inline_create_idempotent_remove_partial():
    setup()
    ids = [setup()["a1"]["id"], setup()["a2"]["id"], "missing-id"]
    r = bulk(A(), ids, "add_tag", {"tag_name": "Bulk VIP"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["succeeded"], body["skipped"], body["failed"]) == (2, 0, 1)
    assert body["reasons"] == {"not_found": 1}
    assert body["count"] == 2 and len(body["succeeded_ids"]) == 2
    assert [t["name"] for t in get(A(), ids[0])["tags"]] == ["Bulk VIP"]
    # Idempotent re-add (by name, case-insensitive) -> skipped, no dup tag.
    r = bulk(A(), ids[:2], "add_tag", {"tag_name": "bulk vip"})
    assert r.json()["succeeded"] == 0 and r.json()["skipped"] == 2
    assert r.json()["reasons"] == {"already_tagged": 2}
    tags = client.get(f"/api/v1/businesses/{A()}/tags").json()
    assert [t["name"] for t in tags].count("Bulk VIP") == 1
    # Lists: inline create + remove; removing absent list skips cleanly.
    r = bulk(A(), ids[:2], "add_list", {"list_name": "Bulk List"})
    assert r.json()["succeeded"] == 2
    r = bulk(A(), ids[:2], "add_list", {"list_name": "Bulk List"})
    assert r.json()["reasons"] == {"already_in_list": 2}
    r = bulk(A(), ids[:2], "remove_list", {"list_name": "Bulk List"})
    assert r.json()["succeeded"] == 2
    assert get(A(), ids[0])["lists"] == []
    r = bulk(A(), ids[:2], "remove_tag", {"tag_name": "Bulk VIP"})
    assert r.json()["succeeded"] == 2
    r = bulk(A(), ids[:2], "remove_tag", {"tag_name": "No Such Tag"})
    assert r.json()["skipped"] == 2
    # A tag id from another business is an invalid target (422).
    other = client.post(f"/api/v1/businesses/{B()}/tags",
                        json={"name": "Beta Only"}, headers=H).json()
    assert bulk(A(), ids[:1], "add_tag",
                {"tag_id": other["id"]}).status_code == 422


def test_lifecycle_owner_email_consent_guardrails():
    setup()
    ids = [setup()["a1"]["id"], setup()["a2"]["id"]]
    r = bulk(A(), ids, "set_lifecycle", {"lifecycle_stage": "mql"})
    assert r.json()["succeeded"] == 2
    r = bulk(A(), ids, "set_lifecycle", {"lifecycle_stage": "mql"})
    assert r.json()["reasons"] == {"already_in_stage": 2}
    assert bulk(A(), ids, "set_lifecycle",
                {"lifecycle_stage": "nope"}).status_code == 422
    # Owner assign + clear.
    r = bulk(A(), ids, "assign_owner",
             {"owner_user_id": setup()["owner_id"]})
    assert r.json()["succeeded"] == 2
    assert get(A(), ids[0])["owner_user_id"] == setup()["owner_id"]
    r = bulk(A(), ids, "assign_owner", {"clear_owner": True})
    assert r.json()["succeeded"] == 2
    assert get(A(), ids[0])["owner_user_id"] is None
    assert bulk(A(), ids, "assign_owner",
                {"owner_user_id": str(uuid.uuid4())}).status_code == 422
    # Email status: unsubscribed can never bulk-resubscribe; bounced is
    # not a permitted bulk target at all.
    unsub = setup()["a_unsub"]["id"]
    r = bulk(A(), [unsub, ids[0]], "set_email_status",
             {"email_status": "subscribed"})
    assert r.json()["reasons"] == {"cannot_resubscribe": 1,
                                   "already_email_status": 1}
    assert bulk(A(), ids, "set_email_status",
                {"email_status": "bounced"}).status_code == 422
    r = bulk(A(), [ids[1]], "set_email_status",
             {"email_status": "unsubscribed"})
    assert r.json()["succeeded"] == 1
    assert get(A(), ids[1])["email_status"] == "unsubscribed"
    sup = client.get(f"/api/v1/businesses/{A()}/email/suppressions").json()
    assert any(s["email"] == "ben@bulk.example"
               and s["reason"] == "unsubscribe" for s in sup)
    # Consent: granted needs a source and a sendable contact; withdrawn
    # unsubscribes + suppresses.
    assert bulk(A(), ids, "set_consent",
                {"consent_status": "granted"}).status_code == 422
    r = bulk(A(), [ids[0], ids[1]], "set_consent",
             {"consent_status": "granted", "consent_source": "bulk-test"})
    assert r.json()["succeeded"] == 1
    assert r.json()["reasons"] == {"cannot_grant_consent": 1}
    assert get(A(), ids[0])["consent_status"] == "granted"
    r = bulk(A(), [ids[0]], "set_consent", {"consent_status": "withdrawn"})
    assert r.json()["succeeded"] == 1
    after = get(A(), ids[0])
    assert after["consent_status"] == "withdrawn"
    assert after["email_status"] == "unsubscribed"


def test_add_to_pipeline_skip_existing_open():
    setup()
    pipe = client.post(f"/api/v1/businesses/{A()}/pipelines", headers=H,
                       json={"name": "Bulk Pipe", "stages": [
                           {"name": "New", "probability": 10},
                           {"name": "Won", "probability": 100,
                            "is_won": True}]}).json()
    stage = pipe["stages"][0]
    ids = [setup()["a1"]["id"], setup()["a2"]["id"]]
    r = bulk(A(), ids, "add_to_pipeline",
             {"pipeline_id": pipe["id"], "stage_id": stage["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["succeeded"] == 2
    deals = client.get(f"/api/v1/businesses/{A()}/deals",
                       params={"pipeline_id": pipe["id"]}).json()
    assert deals["total"] == 2
    assert all(d["source"] == "bulk" for d in deals["items"])
    # Second run skips existing open deals; opting out creates more.
    r = bulk(A(), ids, "add_to_pipeline", {"pipeline_id": pipe["id"]})
    assert r.json()["reasons"] == {"existing_open_deal": 2}
    r = bulk(A(), ids[:1], "add_to_pipeline",
             {"pipeline_id": pipe["id"], "skip_existing_open": False})
    assert r.json()["succeeded"] == 1
    # Won stage / foreign pipeline rejected.
    won = pipe["stages"][1]
    assert bulk(A(), ids, "add_to_pipeline",
                {"pipeline_id": pipe["id"],
                 "stage_id": won["id"]}).status_code == 422
    assert bulk(B(), [setup()["b1"]["id"]], "add_to_pipeline",
                {"pipeline_id": pipe["id"]}).status_code == 422


def test_enroll_automation_and_sequence_stop():
    setup()
    auto = client.post(f"/api/v1/businesses/{A()}/automations", headers=H,
                       json={"name": "Bulk enroll auto", "status": "active",
                             "trigger_type": "manual",
                             "steps": [{"type": "notify", "config": {
                                 "target": "owner",
                                 "title": "Bulk enrolled"}}]}).json()
    # Wait-step automation stays active/waiting, proving idempotent skip.
    waiting = client.post(f"/api/v1/businesses/{A()}/automations", headers=H,
                          json={"name": "Bulk wait auto", "status": "active",
                                "trigger_type": "manual",
                                "steps": [{"type": "wait", "config": {
                                    "mode": "delay", "days": 3}}]}).json()
    ids = [setup()["a1"]["id"], setup()["a2"]["id"]]
    r = bulk(A(), ids, "enroll_automation", {"automation_id": auto["id"]})
    assert r.json()["succeeded"] == 2, r.text
    r = bulk(A(), ids, "enroll_automation",
             {"automation_id": waiting["id"]})
    assert r.json()["succeeded"] == 2, r.text
    r = bulk(A(), ids, "enroll_automation",
             {"automation_id": waiting["id"]})
    assert r.json()["reasons"] == {"already_enrolled": 2}

    account = client.post(f"/api/v1/businesses/{A()}/email/accounts",
                          headers=H, json={
                              "name": "Bulk Out", "host": "mailpit",
                              "port": 1025, "from_name": "Bulk",
                              "from_email": "bulk@bulk.example"}).json()
    seq = client.post(f"/api/v1/businesses/{A()}/email/sequences",
                      headers=H, json={
                          "name": "Bulk Seq",
                          "sending_account_ids": [account["id"]],
                          "steps": [{"delay_days": 1, "subject": "Hi",
                                     "body_html": "<p>Hi</p>",
                                     "body_text": "Hi"}]}).json()
    # Draft sequence cannot enroll.
    assert bulk(A(), ids, "enroll_sequence",
                {"sequence_id": seq["id"]}).status_code == 409
    client.post(f"/api/v1/businesses/{A()}/email/sequences/{seq['id']}/status",
                json={"status": "active"}, headers=H)
    # a1/a2 were unsubscribed in the guardrail test; use fresh contacts.
    fresh = []
    for name in ("Seq1", "Seq2"):
        r = client.post(f"/api/v1/businesses/{A()}/contacts", headers=H,
                        json={"first_name": name,
                              "email": f"{name.lower()}@bulk.example"})
        fresh.append(r.json()["id"])
    targets = fresh + [setup()["a_cust"]["id"], setup()["a_unsub"]["id"]]
    r = bulk(A(), targets, "enroll_sequence", {"sequence_id": seq["id"]})
    assert r.json()["succeeded"] == 2, r.text
    assert r.json()["reasons"] == {"customer_excluded": 1,
                                   "email_not_sendable": 1}
    r = bulk(A(), targets, "enroll_sequence", {"sequence_id": seq["id"]})
    assert r.json()["reasons"]["already_enrolled"] == 2
    # Stop (specific sequence, then all-sequences form is a no-op skip).
    r = bulk(A(), targets, "stop_sequence", {"sequence_id": seq["id"]})
    assert r.json()["succeeded"] == 2
    assert r.json()["reasons"] == {"not_enrolled": 2}
    enrollments = client.get(
        f"/api/v1/businesses/{A()}/email/sequences/{seq['id']}/enrollments"
    ).json()
    assert all(e["status"] == "stopped" for e in enrollments)
    r = bulk(A(), fresh, "stop_sequence", {})
    assert r.json()["skipped"] == 2


def test_filter_mode_and_delete_confirm():
    setup()
    # Seed 60 filterable contacts directly (large-delete path).
    from app.models import Contact, ContactBusiness
    db = _state["SessionLocal"]()
    for i in range(60):
        person = Contact(id=str(uuid.uuid4()), first_name=f"Del{i}",
                         last_name="Bulk", email=f"del{i}@bulk.example")
        db.add_all([person, ContactBusiness(
            id=str(uuid.uuid4()), business_id=A(), contact_id=person.id,
            lifecycle_stage="partner", source="bulk-delete-test")])
    db.commit()
    db.close()
    # Filter mode {filter, action, params} tags exactly the matching set.
    r = client.post(f"/api/v1/businesses/{A()}/contacts/bulk", headers=H,
                    json={"select_all_matching": True,
                          "filter": {"lifecycle": "partner"},
                          "action": "add_tag",
                          "params": {"tag_name": "To Delete"}})
    assert r.json()["succeeded"] == 60, r.text
    # Select-all delete without typed count is refused, nothing deleted.
    r = client.post(f"/api/v1/businesses/{A()}/contacts/bulk", headers=H,
                    json={"select_all_matching": True,
                          "filter": {"lifecycle": "partner"},
                          "action": "delete", "params": {}})
    assert r.status_code == 422 and "confirm_count" in r.text
    total = client.get(f"/api/v1/businesses/{A()}/contacts",
                       params={"lifecycle": "partner"}).json()["total"]
    assert total == 60
    # Wrong count also refused; exact count deletes (soft).
    r = client.post(f"/api/v1/businesses/{A()}/contacts/bulk", headers=H,
                    json={"select_all_matching": True,
                          "filter": {"lifecycle": "partner"},
                          "action": "delete",
                          "params": {"confirm_count": 59}})
    assert r.status_code == 422
    r = client.post(f"/api/v1/businesses/{A()}/contacts/bulk", headers=H,
                    json={"select_all_matching": True,
                          "filter": {"lifecycle": "partner"},
                          "action": "delete",
                          "params": {"confirm_count": 60}})
    assert r.json()["succeeded"] == 60, r.text
    total = client.get(f"/api/v1/businesses/{A()}/contacts",
                       params={"lifecycle": "partner"}).json()["total"]
    assert total == 0
    # Small explicit delete needs no confirm; audit carries counts.
    victim = client.post(f"/api/v1/businesses/{A()}/contacts", headers=H,
                         json={"first_name": "Gone",
                               "email": "gone@bulk.example"}).json()
    r = bulk(A(), [victim["id"]], "delete")
    assert r.json()["succeeded"] == 1
    assert client.get(
        f"/api/v1/businesses/{A()}/contacts/{victim['id']}").status_code == 404
    audit = client.get(f"/api/v1/businesses/{A()}/audit-logs").json()
    bulk_audits = [x for x in audit
                   if x["action"] == "contact.bulk.delete"]
    assert bulk_audits
    assert any('"succeeded": 60' in (x.get("details") or "")
               for x in bulk_audits)


def test_all_businesses_grouping_isolation_export():
    setup()
    selections = [{"id": setup()["shared_a"]["id"], "business_id": A()},
                  {"id": setup()["shared_b"]["id"], "business_id": B()},
                  {"id": setup()["b1"]["id"], "business_id": B()}]
    r = client.post("/api/v1/contacts/bulk", headers=H, json={
        "selections": selections, "action": "add_tag",
        "params": {"tag_name": "Cross Biz"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["succeeded"] == 3 and len(body["groups"]) == 2
    by_biz = {g["business_id"]: g for g in body["groups"]}
    assert by_biz[A()]["requested"] == 1 and by_biz[B()]["requested"] == 2
    # Tag created per business (isolation): different tag ids, same name.
    tag_a = get(A(), setup()["shared_a"]["id"])["tags"]
    tag_b = get(B(), setup()["shared_b"]["id"])["tags"]
    assert tag_a[0]["name"] == tag_b[0]["name"] == "Cross Biz"
    assert tag_a[0]["id"] != tag_b[0]["id"]
    # Lifecycle in All touches each business's own row only.
    r = client.post("/api/v1/contacts/bulk", headers=H, json={
        "selections": selections[:2], "action": "set_lifecycle",
        "params": {"lifecycle_stage": "sql"}})
    assert r.json()["succeeded"] == 2
    assert get(A(), setup()["shared_a"]["id"])["lifecycle_stage"] == "sql"
    assert get(B(), setup()["shared_b"]["id"])["lifecycle_stage"] == "sql"
    # Select-all-matching in All resolves the filter across businesses.
    r = client.post("/api/v1/contacts/bulk", headers=H, json={
        "select_all_matching": True,
        "filter": {"search": "sam@bulk.example", "business_ids": [A(), B()]},
        "action": "add_list", "params": {"list_name": "Sams"}})
    assert r.json()["succeeded"] == 2, r.text
    # Export selected (All) streams both businesses with business_name.
    exp = client.post("/api/v1/contacts-export-selected", headers=H, json={
        "selections": selections, "action": "export"})
    assert exp.status_code == 200
    assert "business_name" in exp.text.splitlines()[0]
    assert "Bulk Alpha" in exp.text and "Bulk Beta" in exp.text
    assert exp.text.count("sam@bulk.example") == 2
    # Export filtered (per business) still works.
    exp = client.get(f"/api/v1/businesses/{A()}/contacts-export",
                     params={"search": "sam@bulk"})
    assert exp.text.count("sam@bulk.example") == 1


def test_permissions_per_business_partial():
    setup()
    # Sales in A (contacts.edit, no contacts.delete, no automations.edit),
    # viewer in B. All-businesses delete: A denied per-action, B denied
    # base permission; nothing deleted, report explains both groups.
    sales = _user_client("bulk-sales@test.hu", [(A(), "sales"),
                                                (B(), "viewer")])
    selections = [{"id": setup()["shared_a"]["id"], "business_id": A()},
                  {"id": setup()["shared_b"]["id"], "business_id": B()}]
    r = sales.post("/api/v1/contacts/bulk", headers=H, json={
        "selections": selections, "action": "delete", "params": {}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["succeeded"] == 0 and body["failed"] == 2
    assert body["reasons"] == {"permission_denied:contacts.delete": 2}
    # Same user can tag in A but not B (partial success across groups).
    r = sales.post("/api/v1/contacts/bulk", headers=H, json={
        "selections": selections, "action": "add_tag",
        "params": {"tag_name": "Sales Tag"}})
    body = r.json()
    assert body["succeeded"] == 1 and body["failed"] == 1
    assert body["reasons"] == {"permission_denied:contacts.edit": 1}
    # Per-business endpoint stays strict: 403, not a partial report.
    r = sales.post(f"/api/v1/businesses/{A()}/contacts/bulk", headers=H,
                   json={"ids": [setup()["shared_a"]["id"]],
                         "action": "delete", "params": {}})
    assert r.status_code == 403
    # No membership at all in a named business -> no_access group.
    r = sales.post("/api/v1/contacts/bulk", headers=H, json={
        "selections": [{"id": setup()["shared_a"]["id"],
                        "business_id": str(uuid.uuid4())}],
        "action": "add_tag", "params": {"tag_name": "Nope"}})
    assert r.json()["reasons"] == {"no_access": 1}
    # Contacts still alive after all denied deletes.
    assert get(A(), setup()["shared_a"]["id"])["email"] == "sam@bulk.example"


def test_all_params_by_business_pipeline():
    setup()
    pipes = {}
    for bid, name in ((A(), "Alpha Pipe"), (B(), "Beta Pipe")):
        pipes[bid] = client.post(
            f"/api/v1/businesses/{bid}/pipelines", headers=H,
            json={"name": name, "stages": [{"name": "New"}]}).json()
    selections = [{"id": setup()["shared_a"]["id"], "business_id": A()},
                  {"id": setup()["shared_b"]["id"], "business_id": B()}]
    r = client.post("/api/v1/contacts/bulk", headers=H, json={
        "selections": selections, "action": "add_to_pipeline",
        "params": {},
        "params_by_business": {
            A(): {"pipeline_id": pipes[A()]["id"]},
            B(): {"pipeline_id": pipes[B()]["id"]}}})
    assert r.json()["succeeded"] == 2, r.text
    for bid in (A(), B()):
        deals = client.get(f"/api/v1/businesses/{bid}/deals",
                           params={"pipeline_id": pipes[bid]["id"]}).json()
        assert deals["total"] == 1

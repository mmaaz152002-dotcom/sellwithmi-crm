"""Phase 4 tests: products, pipelines/stages, deals, exit reasons, isolation."""
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient
from app.main import app

H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}


def setup():
    if _state:
        return _state
    r = client.post("/api/v1/auth/login", json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login", json={"email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code == 200, r.text

    def biz(name):
        r = client.post("/api/v1/businesses", json={"name": name}, headers=H)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    _state["KH"], _state["SW"] = biz("Phase4 Khutbif"), biz("Phase4 Sellwithmi")
    return _state


def kh():
    return setup()["KH"]


def sw():
    return setup()["SW"]


def make_pipeline(business, name="Mosque Outreach"):
    r = client.post(f"/api/v1/businesses/{business}/pipelines", json={
        "name": name, "is_default": True, "stages": [
            {"name": "New Lead", "color": "#9CA3AF", "probability": 10},
            {"name": "Contacted", "color": "#3B82F6", "probability": 20},
            {"name": "Trial", "color": "#14B8A6", "probability": 80},
            {"name": "Won", "color": "#00B14F", "probability": 100, "is_won": True},
            {"name": "Lost", "color": "#DC2626", "probability": 0, "is_lost": True}]}, headers=H)
    assert r.status_code == 201, r.text
    return r.json()


def test_products_catalog_crud_and_validation():
    r = client.post(f"/api/v1/businesses/{kh()}/products", json={
        "name": "Majlis", "product_type": "saas_plan", "pricing_model": "monthly",
        "price_minor": 4000, "currency": "EUR", "setup_fee_minor": 9900, "trial_days": 14}, headers=H)
    assert r.status_code == 201, r.text
    _state["majlis"] = r.json()
    assert r.json()["price_minor"] == 4000 and r.json()["setup_fee_minor"] == 9900
    bad = client.post(f"/api/v1/businesses/{kh()}/products",
                      json={"name": "X", "product_type": "nope"}, headers=H)
    assert bad.status_code == 422
    patched = client.patch(f"/api/v1/businesses/{kh()}/products/{r.json()['id']}",
                           json={"price_minor": 4500}, headers=H)
    assert patched.json()["price_minor"] == 4500
    # restore price for deal snapshot test
    client.patch(f"/api/v1/businesses/{kh()}/products/{r.json()['id']}",
                 json={"price_minor": 4000}, headers=H)
    rows = client.get(f"/api/v1/businesses/{kh()}/products").json()
    assert [p["name"] for p in rows] == ["Majlis"]
    # isolation: product invisible in other business
    assert client.get(f"/api/v1/businesses/{sw()}/products").json() == []


def test_multiple_pipelines_stage_crud_reorder_delete_with_deals():
    p1 = make_pipeline(kh())
    p2 = make_pipeline(kh(), "Inbound Trials")
    _state["pipe"] = p1
    pipes = client.get(f"/api/v1/businesses/{kh()}/pipelines").json()
    assert len(pipes) == 2
    # add + rename + reorder stages
    added = client.post(f"/api/v1/businesses/{kh()}/pipelines/{p1['id']}/stages",
                        json={"name": "Interested", "color": "#F59E0B", "probability": 50}, headers=H)
    assert added.status_code == 201, added.text
    stage_ids = [s["id"] for s in p1["stages"]]
    new_order = [stage_ids[0], stage_ids[1], added.json()["id"]] + stage_ids[2:]
    reordered = client.post(f"/api/v1/businesses/{kh()}/pipelines/{p1['id']}/stages/reorder",
                            json={"stage_ids": new_order}, headers=H)
    assert [s["name"] for s in reordered.json()["stages"]] == [
        "New Lead", "Contacted", "Interested", "Trial", "Won", "Lost"]
    _state["pipe"] = reordered.json()
    renamed = client.patch(
        f"/api/v1/businesses/{kh()}/pipelines/{p1['id']}/stages/{added.json()['id']}",
        json={"name": "Very Interested"}, headers=H)
    assert renamed.json()["name"] == "Very Interested"
    # delete empty stage ok
    assert client.delete(
        f"/api/v1/businesses/{kh()}/pipelines/{p2['id']}/stages/{p2['stages'][0]['id']}",
        headers=H).status_code == 200
    # isolation
    assert client.get(f"/api/v1/businesses/{sw()}/pipelines").json() == []


def test_deal_line_totals_move_history_and_board():
    pipe = _state["pipe"]
    stages = {s["name"]: s for s in pipe["stages"]}
    comp = client.post(f"/api/v1/businesses/{kh()}/companies",
                       json={"name": "Al-Noor Mosque P4", "domain": "alnoor-p4.example"}, headers=H).json()
    contact = client.post(f"/api/v1/businesses/{kh()}/contacts", json={
        "first_name": "Ahmed", "last_name": "Khan", "email": "ahmed-p4@alnoor.example",
        "company_id": comp["id"], "company_role": "Chair", "lead_score": 86,
        "source": "cold_email"}, headers=H).json()
    _state["contact"] = contact
    r = client.post(f"/api/v1/businesses/{kh()}/deals", json={
        "title": "Al-Noor — Majlis", "pipeline_id": pipe["id"], "stage_id": stages["Contacted"]["id"],
        "contact_business_id": contact["id"], "company_id": comp["id"], "currency": "EUR",
        "source": "cold_email", "next_action": "Follow up",
        "line_items": [{"product_id": _state["majlis"]["id"]},
                       {"name": "Extra display", "quantity": 2, "unit_price_minor": 5000,
                        "interval": "one_time", "discount_percent": 10}]}, headers=H)
    assert r.status_code == 201, r.text
    deal = r.json()
    _state["deal"] = deal
    # Majlis €40/mo + €99 setup; extra 2×€50 −10% = €90 one-time
    assert deal["mrr_minor"] == 4000 and deal["setup_fee_minor"] == 9900
    assert deal["one_time_minor"] == 9000
    assert deal["first_year_minor"] == 9000 + 9900 + 4000 * 12
    assert deal["company_name"] == "Al-Noor Mosque P4" and deal["lead_score"] == 86
    # price snapshot: catalog change does not rewrite the deal
    client.patch(f"/api/v1/businesses/{kh()}/products/{_state['majlis']['id']}",
                 json={"price_minor": 9999}, headers=H)
    again = client.get(f"/api/v1/businesses/{kh()}/deals/{deal['id']}").json()
    assert again["mrr_minor"] == 4000
    client.patch(f"/api/v1/businesses/{kh()}/products/{_state['majlis']['id']}",
                 json={"price_minor": 4000}, headers=H)
    # move writes history + timeline
    moved = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/move",
                        json={"stage_id": stages["Trial"]["id"]}, headers=H)
    assert moved.status_code == 200 and moved.json()["stage_name"] == "Trial"
    assert moved.json()["probability"] == 80
    hist = moved.json()["history"]
    assert [(h["from_stage_name"], h["to_stage_name"]) for h in hist] == [
        (None, "Contacted"), ("Contacted", "Trial")]
    assert hist[1]["duration_seconds"] is not None
    tl = client.get(f"/api/v1/businesses/{kh()}/contacts/{contact['id']}/timeline").json()
    assert {"deal_created", "deal_stage_changed"} <= {e["event_type"] for e in tl}
    # board totals
    board = client.get(f"/api/v1/businesses/{kh()}/pipelines/{pipe['id']}/board").json()
    trial = next(c for c in board["columns"] if c["name"] == "Trial")
    assert trial["count"] == 1 and trial["mrr_minor"] == 4000
    assert trial["one_time_minor"] == 9000 + 9900
    # filters
    assert len(client.get(f"/api/v1/businesses/{kh()}/deals",
                          params={"contact_business_id": contact["id"]}).json()["items"]) == 1
    assert client.get(f"/api/v1/businesses/{kh()}/deals",
                      params={"search": "nonexistent-xyz"}).json()["items"] == []
    # note + activity
    assert client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/notes",
                       json={"body": "Board meeting Friday"}, headers=H).status_code == 201
    act = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/activities",
                      json={"activity_type": "meeting", "title": "Demo call",
                            "due_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()},
                      headers=H)
    assert act.status_code == 201, act.text
    assert client.post(
        f"/api/v1/businesses/{kh()}/deals/{deal['id']}/activities/{act.json()['id']}/complete",
        headers=H).status_code == 200
    # cross-business references rejected
    sw_pipe = make_pipeline(sw(), "SW Sales")
    bad = client.post(f"/api/v1/businesses/{sw()}/deals", json={
        "title": "Cross", "pipeline_id": sw_pipe["id"],
        "contact_business_id": contact["id"]}, headers=H)
    assert bad.status_code == 404
    assert client.get(f"/api/v1/businesses/{sw()}/deals/{deal['id']}").status_code == 404


def test_exit_reason_required_stored_and_reopen():
    pipe = _state["pipe"]
    stages = {s["name"]: s for s in pipe["stages"]}
    deal = _state["deal"]
    # move to Lost without reason -> 422
    r = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/move",
                    json={"stage_id": stages["Lost"]["id"]}, headers=H)
    assert r.status_code == 422
    # exit without reason -> 422; delete without reason -> 422
    assert client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/exit",
                       json={"exit_type": "lost"}, headers=H).status_code == 422
    assert client.delete(f"/api/v1/businesses/{kh()}/deals/{deal['id']}",
                         headers=H).status_code == 422
    # seeded reasons available + custom reason
    reasons = client.get(f"/api/v1/businesses/{kh()}/exit-reasons").json()
    assert any(r["name"] == "Price too high" for r in reasons)
    price = next(r for r in reasons if r["name"] == "Price too high")
    lost = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/move", json={
        "stage_id": stages["Lost"]["id"],
        "exit": {"reason_id": price["id"], "note": "Budget frozen",
                 "competitor": "OtherTool",
                 "follow_up_date": (datetime.now(timezone.utc) + timedelta(days=90)).isoformat()}},
        headers=H)
    assert lost.status_code == 200, lost.text
    body = lost.json()
    assert body["status"] == "lost" and body["exit_category"] == "price"
    assert body["exits"][0]["reason_name"] == "Price too high"
    assert body["exits"][0]["exit_stage_name"] == "Trial"
    assert body["exits"][0]["competitor"] == "OtherTool"
    # reopen keeps exit record for analysis
    reopened = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/reopen",
                           json={"stage_id": stages["Contacted"]["id"]}, headers=H)
    assert reopened.json()["status"] == "open" and len(reopened.json()["exits"]) == 1
    # won flow sets Phase 5/10 hooks
    won = client.post(f"/api/v1/businesses/{kh()}/deals/{deal['id']}/move",
                      json={"stage_id": stages["Won"]["id"], "won_reason": "Loved the display"},
                      headers=H)
    assert won.json()["status"] == "won" and won.json()["probability"] == 100
    assert won.json()["subscription_status"] == "pending_setup"
    assert won.json()["project_status"] == "pending_setup"


def test_delete_stage_with_deals_requires_move_target():
    pipe = _state["pipe"]
    stages = {s["name"]: s for s in pipe["stages"]}
    won_stage = stages["Won"]
    blocked = client.delete(
        f"/api/v1/businesses/{kh()}/pipelines/{pipe['id']}/stages/{won_stage['id']}", headers=H)
    assert blocked.status_code == 409
    moved = client.delete(
        f"/api/v1/businesses/{kh()}/pipelines/{pipe['id']}/stages/{won_stage['id']}",
        params={"move_to_stage_id": stages["Trial"]["id"]}, headers=H)
    assert moved.status_code == 200 and moved.json()["moved_deals"] == 1
    deal = client.get(f"/api/v1/businesses/{kh()}/deals/{_state['deal']['id']}").json()
    assert deal["stage_name"] == "Trial"
    assert any(h["note"] == "Stage deleted; deal moved" for h in deal["history"])


def test_permissions_viewer_read_only():
    from app.db import SessionLocal
    from app.models import ActionToken
    from app.security import hash_token
    db = SessionLocal()
    db.add(ActionToken(kind="invite", email="p4viewer@test.hu",
                       token_hash=hash_token("p4-viewer-token"), business_id=kh(),
                       role="viewer",
                       expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
    db.commit(); db.close()
    c2 = TestClient(app)
    assert c2.post("/api/v1/auth/invite/accept", json={
        "token": "p4-viewer-token", "name": "Viewer", "password": "Password123!"}).status_code == 200
    assert c2.get(f"/api/v1/businesses/{kh()}/deals").status_code == 200
    assert c2.get(f"/api/v1/businesses/{kh()}/products").status_code == 200
    assert c2.post(f"/api/v1/businesses/{kh()}/deals",
                   json={"title": "Nope", "pipeline_id": _state["pipe"]["id"]},
                   headers=H).status_code == 403
    assert c2.post(f"/api/v1/businesses/{kh()}/products",
                   json={"name": "Nope"}, headers=H).status_code == 403
    assert c2.post(f"/api/v1/businesses/{kh()}/pipelines",
                   json={"name": "Nope"}, headers=H).status_code == 403
    assert c2.delete(f"/api/v1/businesses/{kh()}/deals/{_state['deal']['id']}",
                     params={"category": "other"}, headers=H).status_code == 403
    assert c2.get(f"/api/v1/businesses/{sw()}/deals").status_code == 404

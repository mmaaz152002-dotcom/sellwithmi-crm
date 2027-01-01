"""20k scalability hardening: pagination contract, select-all-matching,
board per-stage pages, inbox pages, background chunked import (>5k rows),
streaming export, N+1 query-count guard, composite indexes."""
import io
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import event

from app.db import SessionLocal, engine
from app.main import app
from app.models import (COMPOSITE_INDEXES, Company, Contact, ContactBusiness,
                        Conversation, Deal, Pipeline, PipelineStage, Tag)

H = {"X-Requested-With": "XMLHttpRequest"}
client = TestClient(app)
_state = {}


def setup():
    if _state:
        return _state
    r = client.post("/api/v1/auth/login",
                    json={"email": "owner@test.hu", "password": "NewPassword123!"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login",
                        json={"email": "owner@test.hu", "password": "Password123!"})
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/businesses", json={"name": "Scale Biz"}, headers=H)
    assert r.status_code == 201, r.text
    _state["B"] = r.json()["id"]
    # Seed 60 contacts directly (bulk) with a tag on half of them.
    db = SessionLocal()
    tag = Tag(id=str(uuid.uuid4()), business_id=_state["B"], name="ScaleTag")
    _state["tag"] = tag.id
    db.add(tag)
    from app.models import ContactTag
    for i in range(60):
        person = Contact(id=str(uuid.uuid4()), first_name=f"Scale{i}",
                         last_name="Person", email=f"scale{i}@example.hu")
        cb = ContactBusiness(id=str(uuid.uuid4()), business_id=_state["B"],
                             contact_id=person.id,
                             lifecycle_stage="customer" if i % 3 == 0 else "lead")
        db.add_all([person, cb])
        if i % 2 == 0:
            db.add(ContactTag(business_id=_state["B"],
                              contact_business_id=cb.id, tag_id=tag.id))
    for i in range(30):
        db.add(Company(id=str(uuid.uuid4()), business_id=_state["B"],
                       name=f"Scale Company {i:02d}"))
    db.commit(); db.close()
    return _state


def biz():
    return setup()["B"]


def test_contacts_pagination_contract():
    r = client.get(f"/api/v1/businesses/{biz()}/contacts",
                   params={"page": 2, "page_size": 25})
    body = r.json()
    assert body["total"] == 60 and body["page"] == 2 and body["page_size"] == 25
    assert len(body["items"]) == 25
    r3 = client.get(f"/api/v1/businesses/{biz()}/contacts",
                    params={"page": 3, "page_size": 25}).json()
    assert len(r3["items"]) == 10
    ids = {c["id"] for c in body["items"]} & {c["id"] for c in r3["items"]}
    assert ids == set()  # pages do not overlap
    # invalid page size rejected; search + filter keep total honest
    assert client.get(f"/api/v1/businesses/{biz()}/contacts",
                      params={"page_size": 10}).status_code == 422
    tagged = client.get(f"/api/v1/businesses/{biz()}/contacts",
                        params={"tag_id": setup()["tag"], "page_size": 100}).json()
    assert tagged["total"] == 30
    assert all(any(t["name"] == "ScaleTag" for t in c["tags"])
               for c in tagged["items"])
    found = client.get(f"/api/v1/businesses/{biz()}/contacts",
                       params={"search": "scale7@example"}).json()
    assert found["total"] == 1
    # all-businesses aggregate is paginated too
    allr = client.get("/api/v1/contacts", params={"search": "scale1@example"}).json()
    assert allr["total"] == 1 and allr["items"][0]["business_id"] == biz()


def test_companies_pagination():
    body = client.get(f"/api/v1/businesses/{biz()}/companies",
                      params={"page_size": 25}).json()
    assert body["total"] == 30 and len(body["items"]) == 25
    assert body["items"][0]["contact_count"] == 0
    allr = client.get("/api/v1/companies",
                      params={"search": "Scale Company 07"}).json()
    assert allr["total"] == 1


def test_select_all_matching_bulk():
    tag2 = client.post(f"/api/v1/businesses/{biz()}/tags",
                       json={"name": "BulkAll"}, headers=H).json()
    r = client.post(f"/api/v1/businesses/{biz()}/contacts/bulk", headers=H, json={
        "select_all_matching": True,
        "filter": {"lifecycle": "customer"},
        "action": "add_tag", "tag_id": tag2["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["count"] == 20  # every 3rd of 60
    tagged = client.get(f"/api/v1/businesses/{biz()}/contacts",
                        params={"tag_id": tag2["id"], "page_size": 100}).json()
    assert tagged["total"] == 20
    # export selected via select-all filter streams the same set
    exp = client.post(f"/api/v1/businesses/{biz()}/contacts-export-selected",
                      headers=H, json={"select_all_matching": True,
                                       "filter": {"lifecycle": "customer"},
                                       "action": "export"})
    assert exp.status_code == 200
    assert exp.text.count("@example.hu") == 20
    # ids required without the flag
    assert client.post(f"/api/v1/businesses/{biz()}/contacts/bulk", headers=H,
                       json={"action": "delete"}).status_code == 422


def test_deals_list_and_board_per_stage_pagination():
    pipe = client.post(f"/api/v1/businesses/{biz()}/pipelines", headers=H, json={
        "name": "Scale Pipe", "stages": [
            {"name": "New", "color": "#9CA3AF", "probability": 10},
            {"name": "Won", "color": "#00B14F", "probability": 100, "is_won": True},
        ]}).json()
    stage_id = pipe["stages"][0]["id"]
    db = SessionLocal()
    for i in range(30):
        db.add(Deal(id=str(uuid.uuid4()), business_id=biz(), pipeline_id=pipe["id"],
                    stage_id=stage_id, title=f"Scale deal {i}", status="open"))
    db.commit(); db.close()
    listed = client.get(f"/api/v1/businesses/{biz()}/deals",
                        params={"pipeline_id": pipe["id"], "page_size": 25}).json()
    assert listed["total"] == 30 and len(listed["items"]) == 25
    board = client.get(
        f"/api/v1/businesses/{biz()}/pipelines/{pipe['id']}/board").json()
    col = next(c for c in board["columns"] if c["id"] == stage_id)
    assert col["count"] == 30 and col["total"] == 30 and col["has_more"] is True
    assert len(col["deals"]) == 25
    page2 = client.get(
        f"/api/v1/businesses/{biz()}/pipelines/{pipe['id']}/board",
        params={"stage_id": stage_id, "page": 2, "page_size": 25}).json()
    assert len(page2["columns"]) == 1
    assert len(page2["columns"][0]["deals"]) == 5
    assert page2["columns"][0]["has_more"] is False


def test_inbox_pagination_and_unread_aggregate():
    db = SessionLocal()
    for i in range(30):
        db.add(Conversation(id=str(uuid.uuid4()), business_id=biz(),
                            subject=f"Scale thread {i}",
                            participant_email=f"thread{i}@example.hu",
                            unread_count=1 if i < 5 else 0, status="open"))
    db.commit(); db.close()
    body = client.get(f"/api/v1/businesses/{biz()}/inbox/conversations",
                      params={"page_size": 25}).json()
    assert body["total"] == 30 and len(body["items"]) == 25
    assert body["conversations"] == body["items"]
    assert body["unread_count"] == 5
    page2 = client.get(f"/api/v1/businesses/{biz()}/inbox/conversations",
                       params={"page": 2, "page_size": 25}).json()
    assert len(page2["items"]) == 5


def test_import_background_chunked_over_5k_rows():
    rows = ["first_name,last_name,email,tags"]
    for i in range(5200):
        rows.append(f"Imp{i},User,imp{i}@example.hu,Imported")
    rows.append("Bad,Row,badrow@example.hu,Imported")  # valid
    csv_text = "\n".join(rows) + "\n"
    r = client.post(f"/api/v1/businesses/{biz()}/contacts/import", headers=H,
                    files={"file": ("big.csv", io.BytesIO(csv_text.encode()),
                                    "text/csv")},
                    data={"duplicate": "skip"})
    assert r.status_code == 202, r.text
    job = r.json()
    for _ in range(200):
        if job["status"] in ("done", "failed"):
            break
        job = client.get(
            f"/api/v1/businesses/{biz()}/contacts/import/{job['id']}").json()
    assert job["status"] == "done", job
    assert job["created"] == 5201 and job["processed_rows"] == 5201
    found = client.get(f"/api/v1/businesses/{biz()}/contacts",
                       params={"search": "imp5199@example"}).json()
    assert found["total"] == 1
    assert found["items"][0]["tags"][0]["name"] == "Imported"
    # error report endpoint exists and is CSV
    errs = client.get(f"/api/v1/businesses/{biz()}/contacts/import/{job['id']}/errors.csv")
    assert errs.status_code == 200 and errs.text.startswith("error")


def test_export_streams_all_matching():
    exp = client.get(f"/api/v1/businesses/{biz()}/contacts-export",
                     params={"lifecycle": "lead"})
    assert exp.status_code == 200
    # 40 leads from seed (imported rows default lifecycle lead too, so >=)
    assert exp.text.count("@example.hu") >= 40
    assert exp.headers["content-type"].startswith("text/csv")


def test_contacts_page_query_count_no_n_plus_1():
    counter = {"n": 0}

    def count_queries(conn, cursor, statement, parameters, context, executemany):
        counter["n"] += 1

    event.listen(engine, "before_cursor_execute", count_queries)
    try:
        r = client.get(f"/api/v1/businesses/{biz()}/contacts",
                       params={"page_size": 100})
        assert r.status_code == 200 and len(r.json()["items"]) == 100
    finally:
        event.remove(engine, "before_cursor_execute", count_queries)
    # auth + membership + count + page + batch preloads: constant, not ~4/row
    assert counter["n"] < 25, counter


def test_composite_indexes_declared():
    names = {ix.name for ix in COMPOSITE_INDEXES}
    assert "ix_cb_business_deleted_created" in names
    assert "ix_conversations_business_status_last" in names
    assert "ix_deals_business_pipeline_stage_created" in names
    assert len(names) == len(COMPOSITE_INDEXES)

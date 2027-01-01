"""Background chunked CSV contact import (20k scalability hardening).

The upload endpoint streams the file to disk and creates an ImportJob;
this module parses it streaming (csv module over the file, never the
whole file in memory), upserts in chunks of CHUNK_SIZE with per-chunk
commits, and records progress + a capped per-row error report on the
job for UI polling. There is no row cap (the old 5,000-row / 5 MB
limits are gone; upload size is capped at MAX_IMPORT_BYTES).

Duplicate detection per chunk is batched: existing contact-business
rows are looked up by external_id, then email, then phone with IN
queries, and companies/tags/lists are resolved through name caches, so
a 20k-row import is ~40 chunk transactions, not 20k round-trips.
"""
import csv
import json
import os
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from .audit import audit
from .config import get_settings
from .models import (Company, Contact, ContactBusiness, ContactList,
                     ContactListMember, ContactTag, ImportJob, Membership,
                     Tag, TimelineEvent)

PERSON_FIELDS = ["first_name", "last_name", "email", "phone", "whatsapp", "job_title", "address", "city",
                 "country", "language", "timezone", "website", "linkedin", "avatar_url"]
CB_FIELDS = ["company_id", "company_role", "lifecycle_stage", "lead_score", "email_status", "consent_status",
             "consent_source", "owner_user_id", "source", "external_id", "external_source"]
LIFECYCLES = {"lead", "mql", "sql", "opportunity", "customer", "churned", "partner"}
EMAIL_STATUSES = {"subscribed", "unsubscribed", "bounced", "complained", "suppressed", "pending"}
CHUNK_SIZE = 500
MAX_IMPORT_BYTES = 50 * 1024 * 1024
MAX_STORED_ERRORS = 500

# FluentCRM export columns vary by version; match common header aliases.
FLUENTCRM_COLUMNS = {
    "first_name": ["first name", "firstname", "first_name"],
    "last_name": ["last name", "lastname", "last_name"],
    "email": ["email", "email address", "e-mail", "subscriber email"],
    "phone": ["phone", "phone number", "mobile", "telephone"],
    "address": ["address", "address line 1", "street address"],
    "city": ["city", "town"],
    "country": ["country"],
    "job_title": ["job title", "title", "position"],
    "company_name": ["company", "company name", "organisation", "organization"],
    "tags": ["tags", "tag"],
    "lists": ["lists", "list", "list name"],
    "email_status": ["status", "email status", "subscriber status"],
    "source": ["source", "signup source"],
    "external_id": ["id", "contact id", "subscriber id", "user id"],
    "lead_score": ["lead score", "score", "points"],
    "language": ["language", "locale"],
    "timezone": ["timezone", "time zone"],
    "website": ["website", "url", "web site"],
}


def fluentcrm_mapping(headers):
    lower = {(h or "").strip().lower(): h for h in headers if h}
    mapping = {}
    for target, aliases in FLUENTCRM_COLUMNS.items():
        for alias in aliases:
            if alias in lower:
                mapping[target] = lower[alias]
                break
    if "first_name" not in mapping and "name" in lower:
        mapping["full_name"] = lower["name"]
    return mapping


def now():
    return datetime.now(timezone.utc)


def import_dir() -> str:
    path = os.path.join(get_settings().upload_data_dir, "imports")
    os.makedirs(path, exist_ok=True)
    return path


def serialize_import_job(job: ImportJob) -> dict:
    options = json.loads(job.options or "{}")
    return {
        "id": job.id, "business_id": job.business_id, "kind": job.kind,
        "status": job.status, "total_rows": job.total_rows,
        "processed_rows": job.processed_rows,
        "created": job.created_count, "updated": job.updated_count,
        "skipped": job.skipped_count, "error_count": job.error_count,
        "errors": json.loads(job.errors or "[]"),
        "preset": options.get("preset") or None,
        "mapping": options.get("mapping") or {},
        "last_error": job.last_error,
        "created_at": job.created_at.isoformat(),
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def _normalize_row(row, fieldnames, mapping_d, preset):
    allowed = set(PERSON_FIELDS + CB_FIELDS + ["company_name", "tags", "lists", "full_name"])
    data = {}
    for target, column in mapping_d.items():
        if target in allowed and column in row and row[column] not in (None, ""):
            data[target] = str(row[column]).strip()
    if not mapping_d:  # identity mapping for known columns
        for col in fieldnames:
            if col in allowed and row.get(col):
                data[col] = str(row[col]).strip()
    if data.get("full_name") and not data.get("first_name"):
        first, _, last = str(data.pop("full_name")).strip().partition(" ")
        data["first_name"] = first
        if last:
            data.setdefault("last_name", last)
    else:
        data.pop("full_name", None)
    if preset == "fluentcrm":
        status = str(data.get("email_status") or "").strip().lower()
        data["email_status"] = {"subscribed": "subscribed", "unsubscribed": "unsubscribed",
                                "bounced": "bounced", "complained": "complained",
                                "pending": "pending",
                                "transactional": "subscribed"}.get(status, "subscribed")
        if data.get("external_id"):
            data.setdefault("external_source", "fluentcrm")
        data.setdefault("source", "fluentcrm_import")
    if data.get("lead_score"):
        try:
            data["lead_score"] = int(float(data["lead_score"]))
        except (TypeError, ValueError):
            data.pop("lead_score")
    if data.get("email"):
        data["email"] = data["email"].lower()
    return data


class _Importer:
    """One job run: name caches + chunked upsert."""

    def __init__(self, db: Session, job: ImportJob):
        self.db = db
        self.job = job
        self.business_id = job.business_id
        self.actor_id = job.actor_user_id
        options = json.loads(job.options or "{}")
        self.mapping = options.get("mapping") or {}
        self.duplicate = options.get("duplicate") or "skip"
        self.preset = options.get("preset") or ""
        self.base_tag_ids = list(options.get("tag_ids") or [])
        self.base_list_ids = list(options.get("list_ids") or [])
        self.errors: list[str] = []
        self.company_by_name = {c.name.lower(): c.id for c in db.query(Company).filter_by(
            business_id=self.business_id).filter(Company.deleted_at.is_(None)).all()}
        self.tag_by_name = {t.name.lower(): t.id for t in db.query(Tag).filter_by(
            business_id=self.business_id).all()}
        self.list_by_name = {l.name.lower(): l.id for l in db.query(ContactList).filter_by(
            business_id=self.business_id).all()}
        self.member_ids = {m.user_id for m in db.query(Membership).filter_by(
            business_id=self.business_id).all()}
        self.company_ids = set(self.company_by_name.values())

    def _error(self, row_no: int, message: str):
        self.job.error_count += 1
        if len(self.errors) < MAX_STORED_ERRORS:
            self.errors.append(f"Row {row_no}: {message}")

    def _company_id(self, name: str) -> str:
        key = name.strip().lower()
        if key not in self.company_by_name:
            comp = Company(id=str(uuid.uuid4()), business_id=self.business_id, name=name.strip())
            self.db.add(comp)
            self.company_by_name[key] = comp.id
            self.company_ids.add(comp.id)
        return self.company_by_name[key]

    def _tag_id(self, name: str) -> str:
        key = name.strip().lower()
        if key not in self.tag_by_name:
            tag = Tag(id=str(uuid.uuid4()), business_id=self.business_id, name=name.strip())
            self.db.add(tag)
            self.tag_by_name[key] = tag.id
        return self.tag_by_name[key]

    def _list_id(self, name: str) -> str:
        key = name.strip().lower()
        if key not in self.list_by_name:
            lst = ContactList(id=str(uuid.uuid4()), business_id=self.business_id, name=name.strip())
            self.db.add(lst)
            self.list_by_name[key] = lst.id
        return self.list_by_name[key]

    def _existing_maps(self, rows: list[dict]):
        """Batched duplicate lookup for one chunk: external, email, phone.
        Includes soft-deleted rows so a re-import restores them (the old
        create_cb behaviour) instead of hitting the unique constraint."""
        emails = [r["email"] for r in rows if r.get("email")]
        phones = [r["phone"] for r in rows if r.get("phone")]
        externals = [(r["external_source"], r["external_id"]) for r in rows
                     if r.get("external_id") and r.get("external_source")]
        conds = []
        if emails:
            conds.append(func.lower(Contact.email).in_(emails))
        if phones:
            conds.append(Contact.phone.in_(phones))
        for source, ext_id in externals:
            conds.append((ContactBusiness.external_source == source)
                         & (ContactBusiness.external_id == ext_id))
        by_external, by_email, by_phone = {}, {}, {}
        persons_by_email, persons_by_phone = {}, {}
        if conds:
            found = (self.db.query(ContactBusiness)
                     .join(Contact, Contact.id == ContactBusiness.contact_id)
                     .filter(ContactBusiness.business_id == self.business_id, or_(*conds))
                     .all())
            for cb in found:
                if cb.external_id and cb.external_source:
                    by_external[(cb.external_source, cb.external_id)] = cb
                if cb.contact.email:
                    by_email[cb.contact.email.lower()] = cb
                if cb.contact.phone:
                    by_phone[cb.contact.phone] = cb
        # Persons that exist globally but not yet in this business.
        person_conds = []
        if emails:
            person_conds.append(func.lower(Contact.email).in_(emails))
        if phones:
            person_conds.append(Contact.phone.in_(phones))
        if person_conds:
            for person in self.db.query(Contact).filter(or_(*person_conds)).all():
                if person.email:
                    persons_by_email[person.email.lower()] = person
                if person.phone:
                    persons_by_phone[person.phone] = person
        return by_external, by_email, by_phone, persons_by_email, persons_by_phone

    def process_chunk(self, chunk: list[tuple[int, dict]]):
        rows = [data for _no, data in chunk]
        by_external, by_email, by_phone, persons_email, persons_phone = self._existing_maps(rows)
        # Existing tag/list memberships for update rows in this chunk.
        existing_ids = [cb.id for cb in
                        {id(cb): cb for cb in
                         list(by_external.values()) + list(by_email.values())
                         + list(by_phone.values())}.values()]
        have_tags = {(r.contact_business_id, r.tag_id) for r in self.db.query(ContactTag).filter(
            ContactTag.contact_business_id.in_(existing_ids or ["-"])).all()}
        have_lists = {(r.contact_business_id, r.list_id) for r in self.db.query(ContactListMember).filter(
            ContactListMember.contact_business_id.in_(existing_ids or ["-"])).all()}

        for row_no, data in chunk:
            self.job.processed_rows += 1
            try:
                self._apply(row_no, data, by_external, by_email, by_phone,
                            persons_email, persons_phone, have_tags, have_lists)
            except Exception as exc:  # one bad row never kills the chunk
                self._error(row_no, str(exc)[:300])
        self.job.errors = json.dumps(self.errors)
        self.db.commit()

    def _apply(self, row_no, data, by_external, by_email, by_phone,
               persons_email, persons_phone, have_tags, have_lists):
        if data.get("lifecycle_stage") and data["lifecycle_stage"] not in LIFECYCLES:
            raise ValueError("Invalid lifecycle_stage")
        if data.get("email_status") and data["email_status"] not in EMAIL_STATUSES:
            raise ValueError("Invalid email_status")
        if data.get("owner_user_id") and data["owner_user_id"] not in self.member_ids:
            raise ValueError("Owner is not a member of this business")
        company_name = data.pop("company_name", None)
        if company_name and not data.get("company_id"):
            data["company_id"] = self._company_id(company_name)
        if data.get("company_id") and data["company_id"] not in self.company_ids:
            raise ValueError("Company not found in this business")
        tag_ids = list(self.base_tag_ids) + [
            self._tag_id(n) for n in re.split(r"[;,]", str(data.pop("tags", ""))) if n.strip()]
        list_ids = list(self.base_list_ids) + [
            self._list_id(n) for n in re.split(r"[;,]", str(data.pop("lists", ""))) if n.strip()]

        existing = None
        if data.get("external_id") and data.get("external_source"):
            existing = by_external.get((data["external_source"], data["external_id"]))
        if existing is None and data.get("email"):
            existing = by_email.get(data["email"])
        if existing is None and data.get("phone"):
            existing = by_phone.get(data["phone"])

        if existing is not None and existing.deleted_at is None:
            if self.duplicate == "skip":
                self.job.skipped_count += 1
                return
            for k in PERSON_FIELDS:
                if data.get(k):
                    setattr(existing.contact, k, data[k])
            for k in CB_FIELDS:
                if data.get(k) is not None:
                    setattr(existing, k, data[k])
            self._add_memberships(existing, tag_ids, list_ids, have_tags, have_lists)
            self._timeline(existing.id, "Contact updated by CSV import")
            self.job.updated_count += 1
            return

        # Create (or restore a soft-deleted relationship).
        person = None
        if existing is not None:
            person = existing.contact
        elif data.get("email"):
            person = persons_email.get(data["email"])
        if person is None and data.get("phone"):
            person = persons_phone.get(data["phone"])
        if person is None:
            person = Contact(id=str(uuid.uuid4()),
                             **{k: data.get(k) for k in PERSON_FIELDS if k in data})
            person.first_name = person.first_name or ""
            person.last_name = person.last_name or ""
            self.db.add(person)
            if person.email:
                persons_email[person.email.lower()] = person
            if person.phone:
                persons_phone[person.phone] = person
        elif person.deleted_at:
            person.deleted_at = None
        if existing is not None:
            cb = existing
            cb.deleted_at = None
        else:
            cb = ContactBusiness(id=str(uuid.uuid4()), business_id=self.business_id,
                                 contact_id=person.id)
            self.db.add(cb)
        for k in CB_FIELDS:
            if data.get(k) is not None:
                setattr(cb, k, data[k])
        if not cb.source:
            cb.source = "csv_import"
        if data.get("consent_status") == "granted":
            cb.consent_at = now()
        self._add_memberships(cb, tag_ids, list_ids, have_tags, have_lists)
        self._timeline(cb.id, "Contact created")
        self.job.created_count += 1
        # Later rows in the same chunk/file see this contact as existing.
        if cb.external_id and cb.external_source:
            by_external[(cb.external_source, cb.external_id)] = cb
        if person.email:
            by_email[person.email.lower()] = cb
        if person.phone:
            by_phone[person.phone] = cb

    def _add_memberships(self, cb, tag_ids, list_ids, have_tags, have_lists):
        for tid in dict.fromkeys(tag_ids):
            if (cb.id, tid) not in have_tags:
                self.db.add(ContactTag(business_id=self.business_id,
                                       contact_business_id=cb.id, tag_id=tid))
                have_tags.add((cb.id, tid))
        for lid in dict.fromkeys(list_ids):
            if (cb.id, lid) not in have_lists:
                self.db.add(ContactListMember(business_id=self.business_id,
                                              contact_business_id=cb.id, list_id=lid))
                have_lists.add((cb.id, lid))

    def _timeline(self, cb_id, title):
        self.db.add(TimelineEvent(business_id=self.business_id, contact_business_id=cb_id,
                                  actor_user_id=self.actor_id,
                                  event_type="contact_imported", title=title))


def process_import_job(db: Session, job_id: str) -> ImportJob | None:
    """Claim and run one queued import job. Safe to call from both the
    request BackgroundTasks and the worker: only the caller that flips
    queued -> running processes it."""
    claimed = (db.query(ImportJob).filter_by(id=job_id, status="queued")
               .update({"status": "running", "updated_at": now()},
                       synchronize_session=False))
    db.commit()
    if not claimed:
        return db.get(ImportJob, job_id)
    job = db.get(ImportJob, job_id)
    importer = _Importer(db, job)
    try:
        with open(job.file_path, "r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames:
                raise ValueError("CSV has no header row")
            mapping = importer.mapping
            if importer.preset == "fluentcrm" and not mapping:
                mapping = fluentcrm_mapping(reader.fieldnames)
                options = json.loads(job.options or "{}")
                options["mapping"] = mapping
                job.options = json.dumps(options)
                db.commit()
            chunk: list[tuple[int, dict]] = []
            for i, row in enumerate(reader, start=2):
                chunk.append((i, _normalize_row(row, reader.fieldnames,
                                                mapping, importer.preset)))
                if len(chunk) >= CHUNK_SIZE:
                    importer.process_chunk(chunk)
                    chunk = []
            if chunk:
                importer.process_chunk(chunk)
        job.status = "done"
        job.total_rows = job.processed_rows
        job.finished_at = now()
        audit(db, business_id=job.business_id, actor_id=job.actor_user_id,
              action="contact.import", entity_type="contact",
              details={"created": job.created_count, "updated": job.updated_count,
                       "skipped": job.skipped_count, "errors": job.error_count,
                       "job_id": job.id})
        db.commit()
        try:
            os.remove(job.file_path)
        except OSError:
            pass
    except Exception as exc:
        db.rollback()
        job = db.get(ImportJob, job_id)
        if job is not None:
            job.status = "failed"
            job.last_error = str(exc)[:500]
            job.finished_at = now()
            db.commit()
    return job


def process_import_job_by_id(job_id: str):
    """BackgroundTasks entry point: own session, never raises."""
    from .db import SessionLocal
    db = SessionLocal()
    try:
        process_import_job(db, job_id)
    except Exception:
        db.rollback()
    finally:
        db.close()


def process_pending_imports(db: Session, limit: int = 5) -> int:
    """Worker pickup for jobs whose request process died before running."""
    ids = [j.id for j in db.query(ImportJob).filter_by(status="queued")
           .order_by(ImportJob.created_at).limit(limit).all()]
    for job_id in ids:
        process_import_job(db, job_id)
    return len(ids)

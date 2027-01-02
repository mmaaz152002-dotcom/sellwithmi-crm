"""Phase 8 unified inbox: inbound parsing, threading, reply detection,
heuristic classification, IMAP sync (injectable for tests), notifications.

Inbound mail is untrusted: HTML is allowlist-sanitized, attachments are stored
as metadata only (never executed/downloaded here), headers kept as a subset.
Phase 11: AI classification runs when configured + auto_classify on; heuristic is fallback.
"""
import imaplib, json, re
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime

from sqlalchemy.orm import Session

from .email_service import decrypt_secret, now, sanitize_html, stop_enrollments, suppress
from .models import (Contact, ContactBusiness, Conversation, Deal, EmailSend,
                     InboxMessage, Mailbox, Membership, Notification,
                     TimelineEvent)
from .permissions import has_permission
from .system_log_service import log_system_event

CLASSIFICATIONS = {"interested", "question", "not_interested", "auto_reply",
                   "other", "needs_review"}
AUTO_HEADERS = ("auto-submitted", "x-autoreply", "x-auto-response-suppress",
                "precedence")
OOO_RE = re.compile(r"(out of office|automatic reply|auto[- ]?reply|away from|"
                    r"on holiday|on vacation|currently unavailable)", re.I)
NOT_INTERESTED_RE = re.compile(
    r"(not interested|no thanks|no thank you|remove me|unsubscribe|"
    r"stop emailing|please remove|not relevant|do not contact)", re.I)
REMOVE_RE = re.compile(r"(remove me|unsubscribe|stop emailing|please remove|"
                       r"do not contact)", re.I)
INTERESTED_RE = re.compile(
    r"(interest\w*|sounds good|let'?s talk|book a|schedule|demo|call this week|"
    r"send (me )?(more|details|pricing)|pricing|how much|yes,? please)", re.I)


def normalize_subject(subject: str) -> str:
    s = (subject or "").strip()
    while True:
        stripped = re.sub(r"^(re|fwd?|aw|sv)\s*(\[\d+\])?\s*:\s*", "", s, flags=re.I)
        if stripped == s:
            break
        s = stripped
    return re.sub(r"\s+", " ", s).strip().lower()[:500]


def classify(subject: str, body: str, headers: dict) -> tuple[str, bool]:
    """Heuristic classification. Returns (classification, is_auto_reply)."""
    lowered = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
    auto = (
        lowered.get("auto-submitted", "").startswith("auto")
        or "x-autoreply" in lowered
        or lowered.get("precedence") in {"bulk", "junk", "list"}
        or bool(OOO_RE.search(subject or ""))
        or bool(OOO_RE.search((body or "")[:500]))
    )
    if auto:
        return "auto_reply", True
    text = f"{subject}\n{body}"
    if NOT_INTERESTED_RE.search(text):
        return "not_interested", False
    if INTERESTED_RE.search(text):
        return "interested", False
    if "?" in text:
        return "question", False
    return "needs_review", False


def _addresses(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        out = []
        for v in value:
            out += _addresses(v)
        return out
    return [addr.lower() for _name, addr in getaddresses([str(value)]) if addr]


def _message_ids(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, list):
        out = []
        for v in value:
            out += _message_ids(v)
        return out
    return re.findall(r"<[^<>\s]+>", str(value)) or (
        [str(value).strip()] if str(value).strip().startswith("<") else [])


def parse_raw_email(raw: bytes) -> dict:
    """Parse RFC822 bytes into the normalized inbound dict used everywhere."""
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    headers = {}
    for key in ("Message-ID", "In-Reply-To", "References", "Auto-Submitted",
                "X-Autoreply", "X-Auto-Response-Suppress", "Precedence",
                "List-Unsubscribe"):
        if msg[key]:
            headers[key] = str(msg[key])[:1000]
    body_text, body_html, attachments = "", "", []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if "attachment" in disp or part.get_filename():
                payload = part.get_payload(decode=True) or b""
                attachments.append({"filename": (part.get_filename() or "attachment")[:200],
                                    "content_type": ctype, "size": len(payload)})
            elif ctype == "text/plain" and not body_text:
                body_text = part.get_content()
            elif ctype == "text/html" and not body_html:
                body_html = part.get_content()
    else:
        content = msg.get_content() if hasattr(msg, "get_content") else ""
        if msg.get_content_type() == "text/html":
            body_html = content
        else:
            body_text = content
    received = None
    if msg["Date"]:
        try:
            received = parsedate_to_datetime(str(msg["Date"]))
            if received and received.tzinfo is None:
                received = received.replace(tzinfo=timezone.utc)
        except Exception:
            received = None
    from_pairs = getaddresses([str(msg["From"] or "")])
    return {
        "from_email": from_pairs[0][1].lower() if from_pairs else "",
        "from_name": from_pairs[0][0] if from_pairs else None,
        "to": _addresses(str(msg["To"] or "")),
        "cc": _addresses(str(msg["Cc"] or "")),
        "subject": str(msg["Subject"] or "")[:500],
        "body_text": (body_text or "")[:200000],
        "body_html": (body_html or "")[:200000],
        "message_id": (_message_ids(str(msg["Message-ID"] or "")) or [None])[0],
        "in_reply_to": (_message_ids(str(msg["In-Reply-To"] or "")) or [None])[0],
        "references": _message_ids(str(msg["References"] or "")),
        "headers": headers, "attachments": attachments,
        "received_at": received,
    }


def normalize_inbound(data: dict) -> dict:
    headers = data.get("headers") or {}
    if not isinstance(headers, dict):
        headers = {}
    received = data.get("received_at")
    if isinstance(received, str):
        try:
            received = datetime.fromisoformat(received.replace("Z", "+00:00"))
        except ValueError:
            received = None
    from_email = (data.get("from_email") or data.get("from") or "")
    from_pairs = getaddresses([str(from_email)])
    return {
        "from_email": (from_pairs[0][1] if from_pairs else str(from_email)).lower(),
        "from_name": data.get("from_name") or (from_pairs[0][0] if from_pairs else None),
        "to": _addresses(data.get("to") or data.get("to_emails")),
        "cc": _addresses(data.get("cc") or data.get("cc_emails")),
        "subject": str(data.get("subject") or "")[:500],
        "body_text": str(data.get("body_text") or data.get("text") or "")[:200000],
        "body_html": str(data.get("body_html") or data.get("html") or "")[:200000],
        "message_id": (_message_ids(data.get("message_id")) or [None])[0],
        "in_reply_to": (_message_ids(data.get("in_reply_to")) or [None])[0],
        "references": _message_ids(data.get("references")),
        "headers": {str(k)[:80]: str(v)[:1000] for k, v in headers.items()},
        "attachments": [
            {"filename": str(a.get("filename") or "attachment")[:200],
             "content_type": str(a.get("content_type") or "application/octet-stream")[:120],
             "size": int(a.get("size") or 0)}
            for a in (data.get("attachments") or []) if isinstance(a, dict)][:20],
        "received_at": received,
    }


def _find_contact(db: Session, business_id: str, email: str,
                  from_name: str | None, create: bool) -> ContactBusiness | None:
    if not email:
        return None
    person = db.query(Contact).filter(Contact.email == email).first()
    if person:
        cb = db.query(ContactBusiness).filter_by(
            business_id=business_id, contact_id=person.id).filter(
            ContactBusiness.deleted_at.is_(None)).first()
        if cb:
            return cb
        if not create:
            return None
        cb = ContactBusiness(business_id=business_id, contact_id=person.id,
                             source="inbox", lifecycle_stage="lead")
        db.add(cb); db.flush()
        return cb
    if not create:
        return None
    parts = (from_name or "").strip().split(" ", 1)
    person = Contact(first_name=parts[0] if parts else "",
                     last_name=parts[1] if len(parts) > 1 else "", email=email)
    db.add(person); db.flush()
    cb = ContactBusiness(business_id=business_id, contact_id=person.id,
                         source="inbox", lifecycle_stage="lead")
    db.add(cb); db.flush()
    return cb


def _match_send(db: Session, business_id: str, data: dict,
                mailbox: Mailbox | None) -> EmailSend | None:
    ids = [i for i in [data["in_reply_to"], *data["references"]] if i]
    if ids:
        send = db.query(EmailSend).filter(
            EmailSend.business_id == business_id,
            EmailSend.message_id.in_(ids)).order_by(EmailSend.sent_at.desc()).first()
        if send:
            return send
    if data["from_email"]:
        q = db.query(EmailSend).filter_by(
            business_id=business_id, to_email=data["from_email"]).filter(
            EmailSend.status.in_(["sent", "delivered"]))
        if mailbox and mailbox.sending_account_id:
            by_account = q.filter_by(
                sending_account_id=mailbox.sending_account_id).order_by(
                EmailSend.sent_at.desc()).first()
            if by_account:
                return by_account
        return q.order_by(EmailSend.sent_at.desc()).first()
    return None


def _find_conversation(db: Session, business_id: str, data: dict,
                       cb: ContactBusiness | None) -> Conversation | None:
    ids = [i for i in [data["in_reply_to"], *data["references"]] if i]
    if ids:
        msg = db.query(InboxMessage).filter(
            InboxMessage.business_id == business_id,
            InboxMessage.message_id.in_(ids)).order_by(
            InboxMessage.created_at.desc()).first()
        if msg:
            return db.get(Conversation, msg.conversation_id)
    norm = normalize_subject(data["subject"])
    if norm:
        q = db.query(Conversation).filter_by(
            business_id=business_id, normalized_subject=norm).filter(
            Conversation.deleted_at.is_(None))
        if cb:
            q = q.filter(Conversation.contact_business_id == cb.id)
        elif data["from_email"]:
            q = q.filter(Conversation.participant_email == data["from_email"])
        return q.order_by(Conversation.last_message_at.desc()).first()
    return None


def _notify(db: Session, conv: Conversation, title: str, body: str):
    from .inbox_segmentation import notify_categories
    if conv.category and conv.category not in notify_categories(db, conv.business_id):
        return  # newsletters/notifications never ping by default
    members = db.query(Membership).filter_by(business_id=conv.business_id).all()
    mailbox = db.get(Mailbox, conv.mailbox_id) if conv.mailbox_id else None
    for m in members:
        if conv.assigned_user_id and m.user_id != conv.assigned_user_id:
            continue
        if not has_permission(m.role, "inbox.view"):
            continue
        if mailbox is not None and mailbox.email_identity_id:
            from .email_connections_service import can_access_mailbox
            from .models import User
            member_user = db.get(User, m.user_id)
            if member_user is None or not can_access_mailbox(db, member_user, mailbox):
                continue
        from .notification_service import create_notification
        create_notification(db, business_id=conv.business_id, user_id=m.user_id,
                            notification_type="new_reply", title=title,
                            body=body, entity_type="conversation",
                            entity_id=conv.id, link_url="/inbox")


def process_inbound(db: Session, business_id: str, data: dict,
                    mailbox: Mailbox | None = None,
                    create_contacts: bool = False) -> dict:
    """Store one inbound email: dedupe, thread, match contact/send, stop
    sequences on genuine replies, timeline + notifications. Caller commits."""
    data = normalize_inbound(data)
    if data["message_id"]:
        existing = db.query(InboxMessage).filter_by(
            business_id=business_id, message_id=data["message_id"]).first()
        if existing:
            return {"duplicate": True, "conversation_id": existing.conversation_id,
                    "message_id": existing.id}
    classification, is_auto = classify(data["subject"],
                                       data["body_text"] or data["body_html"],
                                       data["headers"])
    cb = _find_contact(db, business_id, data["from_email"], data["from_name"],
                       create_contacts)
    send = _match_send(db, business_id, data, mailbox)
    if send and send.contact_business_id and cb is None:
        cb = db.get(ContactBusiness, send.contact_business_id)
        if cb and cb.business_id != business_id:
            cb = None
    conv = _find_conversation(db, business_id, data, cb)
    received = data["received_at"] or now()
    if received.tzinfo is None:
        received = received.replace(tzinfo=timezone.utc)
    if conv is None:
        deal = None
        if cb:
            deal = db.query(Deal).filter_by(
                business_id=business_id, contact_business_id=cb.id,
                status="open").filter(Deal.deleted_at.is_(None)).order_by(
                Deal.updated_at.desc()).first()
        conv = Conversation(
            business_id=business_id, mailbox_id=mailbox.id if mailbox else None,
            contact_business_id=cb.id if cb else None,
            deal_id=deal.id if deal else None,
            subject=data["subject"] or "(no subject)",
            normalized_subject=normalize_subject(data["subject"]),
            participant_email=data["from_email"] or None,
            participant_name=data["from_name"],
            assigned_user_id=(cb.owner_user_id if cb else None),
            last_message_at=received)
        db.add(conv); db.flush()
    if mailbox and not conv.mailbox_id:
        conv.mailbox_id = mailbox.id
    if cb and not conv.contact_business_id:
        conv.contact_business_id = cb.id
    if send:
        conv.campaign_id = conv.campaign_id or send.campaign_id
        conv.sequence_id = conv.sequence_id or send.sequence_id
        conv.enrollment_id = conv.enrollment_id or send.enrollment_id
        conv.email_send_id = conv.email_send_id or send.id
    body_text = data["body_text"]
    if not body_text and data["body_html"]:
        body_text = re.sub(r"<[^>]+>", " ", data["body_html"])
        body_text = re.sub(r"\s+", " ", body_text).strip()
    msg = InboxMessage(
        business_id=business_id, conversation_id=conv.id,
        mailbox_id=mailbox.id if mailbox else None, direction="inbound",
        from_email=data["from_email"], from_name=data["from_name"],
        to_emails=json.dumps(data["to"]), cc_emails=json.dumps(data["cc"]),
        subject=data["subject"], body_text=body_text[:200000],
        body_html=sanitize_html(data["body_html"]),
        snippet=re.sub(r"\s+", " ", body_text).strip()[:280],
        message_id=data["message_id"], in_reply_to=data["in_reply_to"],
        references=json.dumps(data["references"]),
        headers=json.dumps(data["headers"]),
        attachments=json.dumps(data["attachments"]),
        classification=classification, is_auto_reply=is_auto,
        status="received", email_send_id=send.id if send else None,
        received_at=received)
    db.add(msg); db.flush()

    conv.last_message_at = max(received, conv.last_message_at or received) \
        if conv.last_message_at and conv.last_message_at.tzinfo else received
    conv.last_inbound_at = received
    conv.unread_count = (conv.unread_count or 0) + 1
    conv.needs_reply = not is_auto
    if conv.status == "archived":
        conv.status = "open"
    if conv.classification_source != "manual":
        conv.classification = classification
        conv.classification_source = "heuristic"
    # Omni inbox segmentation: rules first, classify LLM only if uncertain.
    from .inbox_segmentation import get_settings as _inbox_settings
    from .inbox_segmentation import segment_conversation
    seg = segment_conversation(db, conv, data, cb, matched_send=bool(send))
    category = seg["category"]
    from .inbox_segmentation import apply_auto_star
    apply_auto_star(db, conv, data.get("from_email"))
    _settings = _inbox_settings(db, business_id)
    if category == "newsletter" and \
            _settings.auto_archive_newsletters_days == 0:
        conv.status = "archived"
    # Phase 11 AI classification (graceful fallback to heuristic).
    # Skip for bulk/automated categories: saves cost, no reply needed.
    if not is_auto and category in {"customer_lead", "support", "billing"}:
        try:
            from . import ai_service
            if ai_service.is_configured() and \
                    ai_service.get_ai_settings(db, business_id).auto_classify:
                ai_result = ai_service.classify_conversation(db, conv, None)
                classification = ai_result["mapped"]
                if ai_result["classification"] == "unsubscribe" and cb:
                    suppress(db, business_id, data["from_email"],
                             "unsubscribe", cb, "AI classified unsubscribe")
        except Exception:
            pass  # heuristic classification already stored; usage logged

    stopped = 0
    if not is_auto:
        if send:
            send.replied_at = send.replied_at or received
            send.reply_count = (send.reply_count or 0) + 1
        if cb:
            stop_enrollments(db, cb, "reply")
            from .models import SequenceEnrollment
            stopped = db.query(SequenceEnrollment).filter_by(
                contact_business_id=cb.id, status="replied").count()
            if REMOVE_RE.search(f"{data['subject']}\n{body_text}"):
                suppress(db, business_id, data["from_email"], "unsubscribe", cb,
                         "Requested removal by email reply")
    if cb:
        db.add(TimelineEvent(
            business_id=business_id, contact_business_id=cb.id,
            event_type="email_reply" if not is_auto else "email_auto_reply",
            title=f"Email reply received: {data['subject'][:200]}",
            details=json.dumps({"conversation_id": conv.id,
                                "classification": classification,
                                "message_id": data["message_id"]})))
    if not is_auto:
        who = data["from_name"] or data["from_email"] or "Someone"
        _notify(db, conv, f"New reply from {who}", data["subject"] or msg.snippet)
        from .automation_service import emit_event
        emit_event(db, business_id, "reply_received",
                   {"contact_business_id": cb.id if cb else None,
                    "deal_id": conv.deal_id, "conversation_id": conv.id,
                    "classification": classification,
                    "email_send_id": send.id if send else None,
                    "sequence_id": conv.sequence_id, "campaign_id": conv.campaign_id},
                   event_key=f"reply_received:{msg.id}")
    db.flush()
    return {"duplicate": False, "conversation_id": conv.id, "message_id": msg.id,
            "classification": classification, "category": category,
            "is_auto_reply": is_auto,
            "matched_send_id": send.id if send else None,
            "contact_business_id": cb.id if cb else None,
            "enrollments_replied": stopped}


# ---------- IMAP sync (injectable client factory for tests) ----------
def default_imap_factory(mailbox: Mailbox):
    if mailbox.use_ssl:
        return imaplib.IMAP4_SSL(mailbox.imap_host, mailbox.imap_port, timeout=30)
    return imaplib.IMAP4(mailbox.imap_host, mailbox.imap_port, timeout=30)


def sync_mailbox(db: Session, mailbox: Mailbox, client_factory=None,
                 limit: int = 100) -> dict:
    """Fetch messages with UID > last_uid; process + advance cursor.
    Caller commits. Failures set sync_status=error and re-raise as ValueError
    with a safe message (never credentials)."""
    factory = client_factory or default_imap_factory
    client = None
    try:
        client = factory(mailbox)
        password = decrypt_secret(mailbox.password_encrypted)
        if mailbox.imap_username:
            client.login(mailbox.imap_username, password or "")
        status, _data = client.select(mailbox.folder or "INBOX", readonly=True)
        if status != "OK":
            raise ValueError(f"Could not open folder {mailbox.folder}")
        criteria = f"UID {mailbox.last_uid + 1}:*" if mailbox.last_uid else "ALL"
        status, data = client.uid("search", None, criteria)
        if status != "OK":
            raise ValueError("IMAP search failed")
        uids = [int(u) for u in (data[0] or b"").split() if u.isdigit()]
        uids = [u for u in uids if u > mailbox.last_uid][-limit:]
        processed = duplicates = 0
        for uid in uids:
            status, fetched = client.uid("fetch", str(uid), "(RFC822)")
            if status != "OK" or not fetched or not isinstance(fetched[0], tuple):
                continue
            raw = fetched[0][1]
            result = process_inbound(db, mailbox.business_id, parse_raw_email(raw),
                                     mailbox=mailbox,
                                     create_contacts=mailbox.create_contacts)
            duplicates += 1 if result["duplicate"] else 0
            processed += 0 if result["duplicate"] else 1
            mailbox.last_uid = max(mailbox.last_uid, uid)
        mailbox.sync_status = "ok"; mailbox.sync_message = None
        mailbox.last_synced_at = now()
        db.flush()
        return {"processed": processed, "duplicates": duplicates,
                "last_uid": mailbox.last_uid}
    except Exception as exc:
        mailbox.sync_status = "error"
        mailbox.sync_message = str(exc)[:500]
        log_system_event(db, level="error", source="imap",
                         message=f"IMAP sync failed for mailbox "
                                 f"{mailbox.email_address}: {exc}",
                         exc=exc, business_id=mailbox.business_id,
                         context={"mailbox_id": mailbox.id,
                                  "imap_host": mailbox.imap_host})
        mailbox.last_synced_at = now()
        db.flush()
        raise ValueError(f"IMAP sync failed: {str(exc)[:300]}") from exc
    finally:
        if client is not None:
            try:
                client.logout()
            except Exception:
                pass


def sync_all_mailboxes(db: Session, client_factory=None) -> list[dict]:
    """Worker loop entry: sync every active mailbox, isolate failures."""
    results = []
    seen_identities = set()
    for mailbox in db.query(Mailbox).filter_by(is_active=True).filter(
            Mailbox.deleted_at.is_(None)).all():
        if mailbox.email_identity_id:
            key = (mailbox.email_identity_id, mailbox.business_id)
            if key in seen_identities:
                continue  # per-user shadows share one IMAP account/folder
            seen_identities.add(key)
        if not mailbox.imap_username and not mailbox.password_encrypted:
            continue  # sample/unconfigured mailbox
        try:
            results.append({"mailbox_id": mailbox.id,
                            **sync_mailbox(db, mailbox, client_factory)})
            db.commit()
        except Exception as exc:
            db.commit()  # persist sync_status=error
            results.append({"mailbox_id": mailbox.id, "error": str(exc)[:300]})
    return results

# ---------- outbound (reply / compose / scheduled) ----------
def send_outbound_message(db: Session, msg: InboxMessage, sender=None) -> InboxMessage:
    """Send a stored outbound message via its sending account. Suppression is
    checked again at send time. Caller commits."""
    from .email_service import build_message, is_suppressed, send_smtp
    from .models import EmailSend, SendingAccount
    sender = sender or send_smtp
    account = db.get(SendingAccount, msg.sending_account_id) if msg.sending_account_id else None
    if not account or account.business_id != msg.business_id or not account.is_active:
        msg.status = "failed"
        raise ValueError("No active sending account for this message")
    if account.email_identity_id:
        from .email_connections_service import inbox_account_error
        from .models import EmailIdentity, User
        ident = db.get(EmailIdentity, account.email_identity_id)
        if ident is not None and ident.is_system:
            msg.status = "failed"
            raise ValueError("The system identity cannot be used from the inbox")
        author = db.get(User, msg.author_user_id) if msg.author_user_id else None
        if author is not None:
            error = inbox_account_error(db, msg.business_id, author, account)
            if error:  # assignment revoked since scheduling
                msg.status = "failed"
                raise ValueError(error)
    to_list = json.loads(msg.to_emails or "[]")
    if not to_list:
        msg.status = "failed"
        raise ValueError("Message has no recipient")
    if is_suppressed(db, msg.business_id, to_list[0]):
        msg.status = "failed"
        raise ValueError("Recipient is suppressed in this business")
    references = json.loads(msg.references or "[]")
    email_msg = build_message(account, to_list[0], msg.subject, msg.body_html,
                              msg.body_text, in_reply_to=msg.in_reply_to,
                              references=references)
    try:
        msg.message_id = sender(account, email_msg)
    except Exception as exc:
        msg.status = "failed"
        log_system_event(db, level="error", source="email",
                         message=f"Inbox send failed ({account.provider}): {exc}",
                         exc=exc, business_id=msg.business_id,
                         user_id=msg.author_user_id,
                         context={"message_id": msg.id,
                                  "sending_account_id": account.id,
                                  "provider": account.provider})
        raise ValueError(f"Send failed: {str(exc)[:300]}") from exc
    msg.status = "sent"; msg.sent_at = now()
    conv = db.get(Conversation, msg.conversation_id)
    if conv:
        conv.last_message_at = msg.sent_at
        conv.needs_reply = False
        pass  # per-user read state; global count kept for other assignees
        if conv.contact_business_id:
            cb = db.get(ContactBusiness, conv.contact_business_id)
            if cb:
                db.add(TimelineEvent(
                    business_id=msg.business_id, contact_business_id=cb.id,
                    event_type="email", title=f"Email sent: {msg.subject[:200]}",
                    details=json.dumps({"conversation_id": conv.id,
                                        "message_id": msg.message_id})))
    send = EmailSend(business_id=msg.business_id,
                     sending_account_id=account.id,
                     email_identity_id=account.email_identity_id,
                     contact_business_id=conv.contact_business_id if conv else None,
                     to_email=to_list[0], subject=msg.subject, status="sent",
                     dedupe_key=f"inbox:{msg.id}", message_id=msg.message_id,
                     sent_at=msg.sent_at)
    db.add(send); db.flush()
    msg.email_send_id = send.id
    return msg


def process_scheduled_replies(db: Session, sender=None) -> list[dict]:
    """Worker entry: send due scheduled inbox replies. Caller commits per item
    via this function."""
    due = db.query(InboxMessage).filter(
        InboxMessage.status == "scheduled",
        InboxMessage.scheduled_at <= now()).order_by(
        InboxMessage.scheduled_at).limit(50).all()
    results = []
    for msg in due:
        try:
            send_outbound_message(db, msg, sender=sender)
            results.append({"message_id": msg.id, "status": "sent"})
        except Exception as exc:
            results.append({"message_id": msg.id, "status": "failed",
                            "error": str(exc)[:300]})
        db.commit()
    return results

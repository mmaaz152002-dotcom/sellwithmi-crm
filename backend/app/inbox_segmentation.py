"""Omni inbox AI segmentation: rules first, classify LLM only when unsure.

Categories: customer_lead | support | billing | newsletter |
notification | spam_like. Rules are deterministic and free; the LLM
(classify task, fallback chain) runs only for uncertain mail when AI is
configured and enabled for the business. Manual corrections become
sender rules (InboxSenderRule).
"""
import json, re
from datetime import timedelta

from sqlalchemy.orm import Session

from .email_service import now
from .models import (Conversation, ConversationUserState, Deal,
                     EmailIdentityAssignment, InboxSenderRule, InboxSettings,
                     Mailbox, Membership)

CATEGORIES = ("customer_lead", "support", "billing", "newsletter",
              "notification", "spam_like")
CATEGORY_LABELS = {"customer_lead": "Customer / Lead", "support": "Support",
                   "billing": "Billing", "newsletter": "Newsletter / Marketing",
                   "notification": "Notification / Receipt",
                   "spam_like": "Spam-like"}
# Views: customers is the clean default (people who may need a reply).
VIEWS = {"customers": ("customer_lead", "support", "billing"),
         "newsletters": ("newsletter",),
         "notifications": ("notification", "spam_like"),
         "all": CATEGORIES}
DEFAULT_NOTIFY = ["customer_lead", "support"]

NO_REPLY_RE = re.compile(
    r"(^|[._-])(no[-_.]?reply|do[-_.]?not[-_.]?reply|notifications?|alerts?|"
    r"mailer[-_.]?daemon|postmaster|bounce[sd]?|automated?)(@|[._-])", re.I)
BILLING_RE = re.compile(
    r"\b(invoice|receipt|payment (received|failed|due|confirmation)|"
    r"your (bill|statement)|billing|subscription (renewed|receipt)|"
    r"order confirmation|refund (processed|issued)|számla|fizetés|nyugta)\b", re.I)
SUPPORT_RE = re.compile(
    r"\b(support|help (me|with)|ticket|issue|problem|error|bug|not working|"
    r"broken|can't (log|access|open)|cannot (log|access)|reset (my )?password|"
    r"segítség|hiba|probléma)\b", re.I)
NEWSLETTER_RE = re.compile(
    r"\b(newsletter|weekly digest|unsubscribe|view (this email )?in (your )?browser|"
    r"manage (your )?preferences|hírlevél)\b", re.I)
SPAM_RE = re.compile(
    r"\b(you('ve| have) won|claim your (prize|reward)|crypto (giveaway|investment)|"
    r"double your (money|bitcoin)|urgent wire|gift card code|lottery winner)\b", re.I)
PALETTE = ("#00B14F", "#2563EB", "#7C3AED", "#DB2777", "#D97706",
           "#0891B2", "#65A30D", "#9333EA", "#DC2626", "#0F766E")


def mailbox_color(email: str | None, stored: str | None = None) -> str:
    if stored:
        return stored
    h = sum((email or "").encode()) % len(PALETTE)
    return PALETTE[h]


def get_settings(db: Session, business_id: str) -> InboxSettings:
    row = db.query(InboxSettings).filter_by(business_id=business_id).first()
    if row is None:
        row = InboxSettings(business_id=business_id)
        db.add(row); db.flush()
    return row


def notify_categories(db: Session, business_id: str) -> list[str]:
    row = db.query(InboxSettings).filter_by(business_id=business_id).first()
    if row is None:
        return list(DEFAULT_NOTIFY)
    try:
        cats = json.loads(row.notify_categories or "[]")
    except ValueError:
        cats = []
    return [c for c in cats if c in CATEGORIES] or list(DEFAULT_NOTIFY)


def rule_segment(db: Session, business_id: str, data: dict, cb=None,
                 matched_send: bool = False) -> tuple[str, int, str] | None:
    """(category, confidence, reason) or None when uncertain (-> AI)."""
    sender = (data.get("from_email") or "").lower()
    subject = data.get("subject") or ""
    body = (data.get("body_text") or "")[:4000]
    headers = {str(k).lower(): str(v).lower()
               for k, v in (data.get("headers") or {}).items()}
    if sender:
        rule = db.query(InboxSenderRule).filter_by(
            business_id=business_id, sender_email=sender).first()
        if rule:
            return rule.category, 100, "Sender rule from your correction"
    if "list-unsubscribe" in headers or "list-id" in headers or \
            headers.get("precedence") in {"bulk", "list"}:
        return "newsletter", 95, "Bulk/list headers (List-Unsubscribe)"
    if SPAM_RE.search(f"{subject}\n{body}"):
        return "spam_like", 85, "Spam-like wording"
    known_customer = False
    if cb is not None:
        known_customer = cb.lifecycle_stage in {"customer", "won"} or bool(
            db.query(Deal.id).filter_by(
                business_id=business_id, contact_business_id=cb.id,
                status="open").first())
    if NO_REPLY_RE.search(sender):
        if BILLING_RE.search(f"{subject}\n{body}"):
            return "billing", 90, "Automated billing sender"
        return "notification", 90, "No-reply / automated sender"
    if matched_send or known_customer:
        if SUPPORT_RE.search(f"{subject}\n{body}"):
            return "support", 80, "Known contact asking for help"
        return "customer_lead", 90, ("Reply to your email" if matched_send
                                     else "Known customer / open deal")
    if NEWSLETTER_RE.search(f"{subject}\n{body}"):
        return "newsletter", 80, "Newsletter wording"
    if BILLING_RE.search(subject):
        return "billing", 75, "Billing wording in subject"
    if SUPPORT_RE.search(subject):
        return "support", 70, "Support wording in subject"
    if cb is not None:
        return "customer_lead", 65, "Known contact"
    return None


def apply_category(conv: Conversation, category: str, confidence: int,
                   reason: str, source: str) -> None:
    if conv.category_source == "manual" and source != "manual":
        return
    conv.category = category
    conv.category_confidence = confidence
    conv.category_reason = (reason or "")[:300]
    conv.category_source = source
    conv.categorized_at = now()


def segment_conversation(db: Session, conv: Conversation, data: dict,
                         cb=None, matched_send: bool = False,
                         use_ai: bool = True) -> dict:
    """Segment one conversation from its latest inbound data. Caller commits."""
    ruled = rule_segment(db, conv.business_id, data, cb, matched_send)
    if ruled:
        apply_category(conv, ruled[0], ruled[1], ruled[2], "rule")
        return {"category": ruled[0], "confidence": ruled[1],
                "reason": ruled[2], "source": "rule", "ai_used": False}
    settings = get_settings(db, conv.business_id)
    if use_ai and settings.ai_segmentation:
        try:
            from . import ai_service
            if ai_service.is_configured() and \
                    ai_service.get_ai_settings(db, conv.business_id).auto_classify:
                result = ai_service.segment_conversation_ai(db, conv, data)
                apply_category(conv, result["category"], result["confidence"],
                               result["reason"], "ai")
                return {**result, "source": "ai", "ai_used": True}
        except Exception:
            pass  # fall through to low-confidence default
    apply_category(conv, "customer_lead", 40,
                   "Uncertain — shown with customers so nothing is hidden", "rule")
    return {"category": "customer_lead", "confidence": 40,
            "reason": "Uncertain default", "source": "rule", "ai_used": False}


def archive_old_newsletters(db: Session) -> int:
    """Worker sweep: archive newsletters older than the configured days."""
    total = 0
    for settings in db.query(InboxSettings).filter(
            InboxSettings.auto_archive_newsletters_days.isnot(None)).all():
        days = settings.auto_archive_newsletters_days or 0
        cutoff = now() - timedelta(days=days)
        rows = db.query(Conversation).filter_by(
            business_id=settings.business_id, category="newsletter",
            status="open").filter(
            Conversation.last_message_at <= cutoff,
            Conversation.deleted_at.is_(None)).all()
        for conv in rows:
            conv.status = "archived"; total += 1
    if total:
        db.flush()
    return total


def _json_list(raw) -> list:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def auto_star_config(db: Session, business_id: str) -> tuple[list, list]:
    row = db.query(InboxSettings).filter_by(business_id=business_id).first()
    if row is None:
        return [], []
    cats = [c for c in _json_list(row.auto_star_categories) if c in CATEGORIES]
    senders = [str(s).lower() for s in _json_list(row.auto_star_senders) if s]
    return cats, senders


def _mailbox_user_ids(db: Session, conv: Conversation) -> list[str]:
    """Users who can see this thread: mailbox assignees, else business
    members with inbox.view (mailbox-less / unmigrated mailbox)."""
    mailbox = db.get(Mailbox, conv.mailbox_id) if conv.mailbox_id else None
    if mailbox is not None and mailbox.email_identity_id:
        ids = [a.user_id for a in db.query(EmailIdentityAssignment).filter_by(
            identity_id=mailbox.email_identity_id,
            business_id=conv.business_id, can_inbox=True).all() if a.user_id]
        if ids:
            return sorted(set(ids))
    from .permissions import has_permission
    return sorted({m.user_id for m in db.query(Membership).filter_by(
        business_id=conv.business_id).all()
        if has_permission(m.role, "inbox.view")})


def set_star(db: Session, conv: Conversation, user_id: str,
             starred: bool) -> ConversationUserState:
    st = db.query(ConversationUserState).filter_by(
        conversation_id=conv.id, user_id=user_id).first()
    if st is None:
        st = ConversationUserState(conversation_id=conv.id, user_id=user_id,
                                   read_tracked=False)
        db.add(st)
    st.is_starred = bool(starred)
    st.starred_at = now() if starred else None
    db.flush()
    return st


def apply_auto_star(db: Session, conv: Conversation,
                    sender: str | None = None) -> int:
    """Star for every user with mailbox access when the thread's category
    or sender matches the business auto-star rules. Never unstars.
    Returns how many user stars were set. Caller commits."""
    cats, senders = auto_star_config(db, conv.business_id)
    if not cats and not senders:
        return 0
    sender = (sender or conv.participant_email or "").lower()
    if conv.category not in cats and sender not in senders:
        return 0
    count = 0
    for user_id in _mailbox_user_ids(db, conv):
        st = db.query(ConversationUserState).filter_by(
            conversation_id=conv.id, user_id=user_id).first()
        if st is not None and st.is_starred:
            continue
        set_star(db, conv, user_id, True)
        count += 1
    return count

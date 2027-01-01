import json
from sqlalchemy.orm import Session
from .models import AuditLog
def audit(db: Session, *, business_id=None, actor_id=None, action, entity_type, entity_id=None, details=None):
    db.add(AuditLog(business_id=business_id, actor_user_id=actor_id, action=action,
                    entity_type=entity_type, entity_id=entity_id,
                    details=json.dumps(details) if details else None))

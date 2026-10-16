from fastapi import HTTPException
from uuid import UUID
from app.db.models import Defect, DefectAuditLog
from app.domains.enums import DefectStatus
from sqlalchemy.orm import Session
from services.defect_query import SORT_FIELDS

ALLOWED_TRANSITIONS = {
        DefectStatus.OPEN: {DefectStatus.REPAIRED},
        DefectStatus.REPAIRED: set()
    }

class InvalidStatusTransition(ValueError):
    """A status change the defect workflow does not allow."""

def _apply_transition(db: Session, defect: Defect, new_status: DefectStatus, changed_by: str) -> None:
    """Validate a status change, then stage it together with its audit entry.

    Raises before touching the defect, so a rejected transition changes
    nothing. The caller commits.
    """
    old_status = defect.status
    allowed = ALLOWED_TRANSITIONS.get(old_status, set())
    if new_status not in allowed:
        raise InvalidStatusTransition(f"Invalid status transition: {old_status} -> {new_status}")
    defect.status = new_status
    audit_log_entry = DefectAuditLog(
        defect_id=defect.id,
        changed_by=changed_by,
        old_status=old_status,
        new_status=new_status
    )
    db.add(audit_log_entry)

def list_defects(db: Session, limit: int, offset: int, status: str = None, category: str = None, sort_by: str = None):
    base_query = db.query(Defect)
    if status is not None:
        base_query = base_query.filter(Defect.status == status)
    if category is not None:
        base_query = base_query.filter(Defect.category == category)
    if sort_by is not None:
        descending = sort_by.startswith("-")
        field_name = sort_by[1:] if descending else sort_by
        if field_name not in SORT_FIELDS:
            raise HTTPException(status_code=400, detail=f"Invalid sort field: {field_name}")
        column = SORT_FIELDS[field_name]
        order_by = column.desc()
        if not descending:
            order_by = column.asc()
        base_query = base_query.order_by(order_by)
    else:
        base_query = base_query.order_by(Defect.created_at.desc())
    total = base_query.count()
    items = base_query.offset(offset).limit(limit).all()
    return items, total

def create_defect(db: Session, defect_data: dict, created_by: str) -> Defect:
    requested_status = defect_data.get('status') or DefectStatus.OPEN
    new_defect = Defect(
        reported_by=defect_data.get('reported_by') or created_by,
        category=defect_data['category'],
        subcategory=defect_data.get('subcategory'),
        description=defect_data.get('description'),
        absn=defect_data['absn'],
        assigned_to=defect_data.get('assigned_to'),
        status=DefectStatus.OPEN,
        updated_by=created_by
    )
    db.add(new_defect)
    if requested_status != DefectStatus.OPEN:
        # Existing clients may create a defect straight into a later status.
        # It still starts OPEN and walks there through the workflow, so the
        # step is validated and audited like any other transition.
        db.flush()  # assigns the id the audit entry points at
        _apply_transition(db, new_defect, requested_status, created_by)
    db.commit()
    db.refresh(new_defect)
    return new_defect

def get_defect(db: Session, defect_id: UUID) -> Defect:
    return db.query(Defect).filter(Defect.id == defect_id).first()

# Columns that are NOT NULL in the database, so they can never be cleared.
NON_NULLABLE_FIELDS = ("category", "status")

def update_defect(db: Session, defect_id: UUID, update_data: dict, updated_by: str) -> Defect:
    """Apply a partial update.

    `update_data` must only contain the fields the caller actually sent (dump
    the request model with exclude_unset=True), because a key being present is
    what distinguishes "set this to null" from "leave this alone".

    A status in the payload is still accepted for existing clients, but it goes
    through the same workflow as transition_status.
    """
    defect = db.query(Defect).filter(Defect.id == defect_id).first()
    if not defect:
        return None

    nulled = [f for f in NON_NULLABLE_FIELDS if f in update_data and update_data[f] is None]
    if nulled:
        # Validate the whole payload before touching the record, so a request
        # mixing valid and invalid updates leaves it entirely unchanged.
        raise ValueError(f"Field(s) cannot be null: {', '.join(nulled)}")

    if not update_data:
        return defect

    fields = {key: value for key, value in update_data.items() if key != 'status'}
    new_status = update_data.get('status')
    if new_status is not None and new_status != defect.status:
        # Runs before any field is set, so a rejected transition leaves the
        # rest of the payload unapplied too.
        _apply_transition(db, defect, new_status, updated_by)

    defect.updated_by = updated_by
    for key, value in fields.items():
        setattr(defect, key, value)

    db.commit()
    db.refresh(defect)
    return defect

def transition_status(db: Session, defect_id: UUID, new_status: DefectStatus, updated_by: str) -> Defect:
    defect = db.query(Defect).filter(Defect.id == defect_id).first()
    if not defect:
        return None
    # no-op: don't audit/commit if nothing changes
    if new_status == defect.status:
        return defect
    _apply_transition(db, defect, new_status, updated_by)
    defect.updated_by = updated_by

    db.commit()
    db.refresh(defect)
    return defect

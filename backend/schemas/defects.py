from pydantic import BaseModel, ConfigDict, Field
from uuid import UUID
from datetime import datetime
from typing import Optional, List
from app.domains.enums import DefectStatus

class DefectCreate(BaseModel):
    # Defaults to the authenticated caller when omitted, the way safety incidents
    # record their reporter. Still accepted so existing clients keep working.
    reported_by: Optional[str] = None
    category: str
    subcategory: Optional[str] = None
    description: Optional[str] = None
    absn: str
    assigned_to: Optional[str] = None
    # Every defect starts OPEN. Still accepted so existing clients keep working:
    # any other status is reached through an audited workflow transition.
    status: Optional[DefectStatus] = None

class DefectOut(BaseModel):
    id: UUID
    created_at: datetime
    updated_at: datetime
    updated_by: Optional[str] = None
    reported_by: str
    category: str
    subcategory: Optional[str] = None
    description: Optional[str] = None
    absn: str
    assigned_to: Optional[str] = None
    status: DefectStatus

    model_config = ConfigDict(from_attributes=True)

class DefectListOut(BaseModel):
    items: List[DefectOut]
    limit: int
    offset: int
    sort_by: Optional[str] = None
    status: Optional[str] = None
    category: Optional[str] = None
    total: int

    model_config = ConfigDict(from_attributes=True)

class DefectUpdate(BaseModel):
    """Partial update payload.

    Every field is optional, so an omitted field is left unchanged (the route
    dumps this model with exclude_unset=True). The nullable columns accept an
    explicit null, which clears them. The NOT NULL columns (category, status)
    are annotated without None, so an explicit null fails validation with a 422
    before anything is written.
    """

    # NOT NULL columns: may be omitted, but not set to null.
    category: str = Field(default=None)
    status: DefectStatus = Field(default=None)
    # Nullable columns: an explicit null clears them.
    subcategory: Optional[str] = None
    description: Optional[str] = None
    assigned_to: Optional[str] = None

class DefectStatusUpdate(BaseModel):
    status: DefectStatus

class DefectAuditLogOut(BaseModel):
    id: UUID
    defect_id: UUID
    changed_at: datetime
    changed_by: str
    old_status: str
    new_status: str

    model_config = ConfigDict(from_attributes=True)

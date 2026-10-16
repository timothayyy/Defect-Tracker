from uuid import uuid4

import pytest

from app.db.models import Defect, DefectAuditLog, User
from app.domains.enums import DefectStatus
from services.auth import create_access_token


@pytest.fixture()
def user(setup_session, grant_scopes):
    # Unique per test so the row never collides with a leftover one.
    handle = f"patch_user_{uuid4().hex[:8]}"
    user = User(
        username=handle,
        email=f"{handle}@example.com",
        password_hash="not-a-real-hash",
    )
    setup_session.add(user)
    setup_session.commit()
    setup_session.refresh(user)
    grant_scopes(user, "quality:defects:write")
    return user


@pytest.fixture()
def auth_headers(user):
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


@pytest.fixture()
def defect(setup_session):
    defect = Defect(
        reported_by="inspector-1",
        category="paint",
        subcategory="scratch",
        description="scratch on left door",
        absn="ABSN-0001",
        assigned_to="tech-7",
        status=DefectStatus.OPEN,
    )
    setup_session.add(defect)
    setup_session.commit()
    setup_session.refresh(defect)
    return defect


def row(setup_session, defect_id):
    """Re-read the defect straight from the database."""
    setup_session.expire_all()
    return setup_session.query(Defect).filter(Defect.id == defect_id).one()


def audit_entries(setup_session, defect_id):
    setup_session.expire_all()
    return (
        setup_session.query(DefectAuditLog)
        .filter(DefectAuditLog.defect_id == defect_id)
        .all()
    )


def test_patch_requires_authentication(client, defect):
    response = client.patch(
        f"/api/defects/{defect.id}", json={"description": "hijacked"}
    )

    assert response.status_code == 401


def test_omitted_fields_are_left_unchanged(client, setup_session, defect, auth_headers):
    response = client.patch(
        f"/api/defects/{defect.id}",
        json={"description": "scratch on right door"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["description"] == "scratch on right door"
    # Everything the request did not mention keeps its previous value.
    assert body["subcategory"] == "scratch"
    assert body["assigned_to"] == "tech-7"
    assert body["category"] == "paint"
    assert body["status"] == DefectStatus.OPEN

    stored = row(setup_session, defect.id)
    assert stored.description == "scratch on right door"
    assert stored.subcategory == "scratch"
    assert stored.assigned_to == "tech-7"
    assert stored.category == "paint"
    assert stored.status == DefectStatus.OPEN


def test_response_format_is_unchanged(client, defect, auth_headers):
    response = client.patch(
        f"/api/defects/{defect.id}", json={"description": "still here"}, headers=auth_headers
    )

    assert response.status_code == 200
    assert set(response.json()) == {
        "id",
        "created_at",
        "updated_at",
        "updated_by",
        "reported_by",
        "category",
        "subcategory",
        "description",
        "absn",
        "assigned_to",
        "status",
    }


@pytest.mark.parametrize("field", ["subcategory", "description", "assigned_to"])
def test_explicit_null_clears_a_nullable_field(
    client, setup_session, defect, auth_headers, field
):
    response = client.patch(
        f"/api/defects/{defect.id}", json={field: None}, headers=auth_headers
    )

    assert response.status_code == 200
    assert response.json()[field] is None
    assert getattr(row(setup_session, defect.id), field) is None


def test_explicit_null_clears_several_nullable_fields_at_once(
    client, setup_session, defect, auth_headers
):
    response = client.patch(
        f"/api/defects/{defect.id}",
        json={"subcategory": None, "description": None, "assigned_to": None},
        headers=auth_headers,
    )

    assert response.status_code == 200
    stored = row(setup_session, defect.id)
    assert stored.subcategory is None
    assert stored.description is None
    assert stored.assigned_to is None
    # The NOT NULL columns are untouched.
    assert stored.category == "paint"
    assert stored.status == DefectStatus.OPEN


@pytest.mark.parametrize("field", ["category", "status"])
def test_explicit_null_on_non_nullable_field_is_rejected(
    client, setup_session, defect, auth_headers, field
):
    response = client.patch(
        f"/api/defects/{defect.id}", json={field: None}, headers=auth_headers
    )

    assert response.status_code == 422
    stored = row(setup_session, defect.id)
    assert stored.category == "paint"
    assert stored.status == DefectStatus.OPEN
    assert stored.subcategory == "scratch"
    assert stored.description == "scratch on left door"
    assert stored.assigned_to == "tech-7"
    assert stored.updated_by is None


def test_mixed_valid_and_invalid_updates_change_nothing(
    client, setup_session, defect, auth_headers
):
    response = client.patch(
        f"/api/defects/{defect.id}",
        json={
            "description": "should not be applied",
            "assigned_to": None,
            "status": DefectStatus.REPAIRED,
            "category": None,
        },
        headers=auth_headers,
    )

    assert response.status_code == 422
    stored = row(setup_session, defect.id)
    assert stored.description == "scratch on left door"
    assert stored.assigned_to == "tech-7"
    assert stored.status == DefectStatus.OPEN
    assert stored.category == "paint"
    assert stored.updated_by is None
    assert audit_entries(setup_session, defect.id) == []


def test_status_change_creates_exactly_one_audit_entry(
    client, setup_session, defect, user, auth_headers
):
    response = client.patch(
        f"/api/defects/{defect.id}",
        json={"status": DefectStatus.REPAIRED, "description": "repaired and buffed"},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert response.json()["status"] == DefectStatus.REPAIRED

    entries = audit_entries(setup_session, defect.id)
    assert len(entries) == 1
    assert entries[0].old_status == DefectStatus.OPEN
    assert entries[0].new_status == DefectStatus.REPAIRED
    assert entries[0].changed_by == str(user.id)


def test_unchanged_status_creates_no_audit_entry(
    client, setup_session, defect, auth_headers
):
    response = client.patch(
        f"/api/defects/{defect.id}",
        json={"status": DefectStatus.OPEN},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert audit_entries(setup_session, defect.id) == []


def test_updating_another_field_creates_no_audit_entry(
    client, setup_session, defect, auth_headers
):
    response = client.patch(
        f"/api/defects/{defect.id}",
        json={"subcategory": "dent", "assigned_to": None},
        headers=auth_headers,
    )

    assert response.status_code == 200
    assert audit_entries(setup_session, defect.id) == []

"""Defects follow the same workflow rules as safety incidents.

Status moves only along ALLOWED_TRANSITIONS, every move is audited, and every
route checks a quality:defects scope. Existing clients keep their request
shapes: create may still send status/reported_by, and PATCH may still carry
a status, which goes through the same workflow.
"""
from uuid import uuid4

import pytest

from app.db.models import Defect, DefectAuditLog, User
from app.domains.enums import DefectStatus
from services.auth import create_access_token

READ = "quality:defects:read"
WRITE = "quality:defects:write"

NEW_DEFECT = {"category": "paint", "absn": "ABSN-0002"}


@pytest.fixture()
def make_user(setup_session, grant_scopes):
    def _make_user(*scopes):
        handle = f"workflow_user_{uuid4().hex[:8]}"
        user = User(
            username=handle,
            email=f"{handle}@example.com",
            password_hash="not-a-real-hash",
        )
        setup_session.add(user)
        setup_session.commit()
        setup_session.refresh(user)
        if scopes:
            grant_scopes(user, *scopes)
        return user
    return _make_user


def headers_for(user):
    return {"Authorization": f"Bearer {create_access_token(str(user.id))}"}


@pytest.fixture()
def writer(make_user):
    return make_user(READ, WRITE)


@pytest.fixture()
def make_defect(setup_session):
    def _make_defect(status=DefectStatus.OPEN):
        defect = Defect(
            reported_by="inspector-1",
            category="paint",
            subcategory="scratch",
            description="scratch on left door",
            absn="ABSN-0001",
            assigned_to="tech-7",
            status=status,
        )
        setup_session.add(defect)
        setup_session.commit()
        setup_session.refresh(defect)
        return defect
    return _make_defect


def row(setup_session, defect_id):
    setup_session.expire_all()
    return setup_session.query(Defect).filter(Defect.id == defect_id).one()


def audit_entries(setup_session, defect_id):
    setup_session.expire_all()
    return (
        setup_session.query(DefectAuditLog)
        .filter(DefectAuditLog.defect_id == defect_id)
        .all()
    )


# --- create ---------------------------------------------------------------


def test_create_starts_open_and_records_the_caller(client, setup_session, writer):
    response = client.post("/api/defects", json=NEW_DEFECT, headers=headers_for(writer))

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == DefectStatus.OPEN
    assert body["reported_by"] == str(writer.id)
    assert body["updated_by"] == str(writer.id)
    assert audit_entries(setup_session, body["id"]) == []


def test_create_with_existing_client_payload_still_works(client, writer):
    payload = {
        **NEW_DEFECT,
        "reported_by": "auditor_1",
        "subcategory": "scratch",
        "description": "scratch on hood",
        "assigned_to": "tech-3",
        "status": "open",
    }

    response = client.post("/api/defects", json=payload, headers=headers_for(writer))

    assert response.status_code == 201
    body = response.json()
    assert body["reported_by"] == "auditor_1"
    assert body["status"] == DefectStatus.OPEN
    assert set(body) == {
        "id", "created_at", "updated_at", "updated_by", "reported_by", "category",
        "subcategory", "description", "absn", "assigned_to", "status",
    }


def test_create_in_a_later_status_goes_through_the_workflow(client, setup_session, writer):
    response = client.post(
        "/api/defects",
        json={**NEW_DEFECT, "reported_by": "auditor_1", "status": "repaired"},
        headers=headers_for(writer),
    )

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == DefectStatus.REPAIRED
    entries = audit_entries(setup_session, body["id"])
    assert len(entries) == 1
    assert entries[0].old_status == DefectStatus.OPEN
    assert entries[0].new_status == DefectStatus.REPAIRED
    assert entries[0].changed_by == str(writer.id)


def test_create_requires_write_scope(client, setup_session, make_user):
    before = setup_session.query(Defect).count()

    assert client.post("/api/defects", json=NEW_DEFECT).status_code == 401
    response = client.post("/api/defects", json=NEW_DEFECT, headers=headers_for(make_user(READ)))

    assert response.status_code == 403
    assert setup_session.query(Defect).count() == before


# --- status transitions ---------------------------------------------------


def test_status_route_applies_and_audits_a_transition(client, setup_session, make_defect, writer):
    defect = make_defect()

    response = client.patch(
        f"/api/defects/{defect.id}/status", json={"status": "repaired"}, headers=headers_for(writer)
    )

    assert response.status_code == 200
    assert response.json()["status"] == DefectStatus.REPAIRED
    stored = row(setup_session, defect.id)
    assert stored.status == DefectStatus.REPAIRED
    assert stored.updated_by == str(writer.id)
    entries = audit_entries(setup_session, defect.id)
    assert len(entries) == 1
    assert entries[0].old_status == DefectStatus.OPEN
    assert entries[0].new_status == DefectStatus.REPAIRED
    assert entries[0].changed_by == str(writer.id)


def test_status_route_rejects_a_transition_out_of_repaired(client, setup_session, make_defect, writer):
    defect = make_defect(DefectStatus.REPAIRED)

    response = client.patch(
        f"/api/defects/{defect.id}/status", json={"status": "open"}, headers=headers_for(writer)
    )

    assert response.status_code == 400
    assert "Invalid status transition" in response.json()["detail"]
    stored = row(setup_session, defect.id)
    assert stored.status == DefectStatus.REPAIRED
    assert stored.updated_by is None
    assert audit_entries(setup_session, defect.id) == []


def test_status_route_same_status_is_a_noop(client, setup_session, make_defect, writer):
    defect = make_defect()

    response = client.patch(
        f"/api/defects/{defect.id}/status", json={"status": "open"}, headers=headers_for(writer)
    )

    assert response.status_code == 200
    assert row(setup_session, defect.id).updated_by is None
    assert audit_entries(setup_session, defect.id) == []


def test_status_route_rejects_an_unknown_status(client, make_defect, writer):
    defect = make_defect()

    response = client.patch(
        f"/api/defects/{defect.id}/status", json={"status": "scrapped"}, headers=headers_for(writer)
    )

    assert response.status_code == 422


def test_status_route_missing_defect_is_404(client, writer):
    response = client.patch(
        f"/api/defects/{uuid4()}/status", json={"status": "repaired"}, headers=headers_for(writer)
    )

    assert response.status_code == 404


def test_status_route_requires_write_scope(client, setup_session, make_defect, make_user):
    defect = make_defect()

    response = client.patch(
        f"/api/defects/{defect.id}/status",
        json={"status": "repaired"},
        headers=headers_for(make_user(READ)),
    )

    assert response.status_code == 403
    assert row(setup_session, defect.id).status == DefectStatus.OPEN


# --- PATCH carrying a status (existing clients) ---------------------------


def test_patch_with_status_cannot_skip_the_workflow(client, setup_session, make_defect, writer):
    defect = make_defect(DefectStatus.REPAIRED)

    response = client.patch(
        f"/api/defects/{defect.id}",
        json={"status": "open", "description": "should not be applied"},
        headers=headers_for(writer),
    )

    # Same answer the /status route gives for the same move.
    assert response.status_code == 400
    stored = row(setup_session, defect.id)
    assert stored.status == DefectStatus.REPAIRED
    assert stored.description == "scratch on left door"
    assert stored.updated_by is None
    assert audit_entries(setup_session, defect.id) == []


def test_patch_requires_write_scope(client, setup_session, make_defect, make_user):
    defect = make_defect()

    response = client.patch(
        f"/api/defects/{defect.id}",
        json={"description": "read-only users cannot write"},
        headers=headers_for(make_user(READ)),
    )

    assert response.status_code == 403
    assert row(setup_session, defect.id).description == "scratch on left door"


# --- reads ----------------------------------------------------------------


@pytest.mark.parametrize("suffix", ["", "/audit"])
def test_reads_require_read_scope(client, make_defect, make_user, suffix):
    defect = make_defect()
    path = f"/api/defects/{defect.id}{suffix}"

    assert client.get(path).status_code == 401
    assert client.get(path, headers=headers_for(make_user())).status_code == 403


def test_reader_sees_the_defect_and_its_audit_trail(client, make_defect, make_user, writer):
    defect = make_defect()
    client.patch(
        f"/api/defects/{defect.id}/status", json={"status": "repaired"}, headers=headers_for(writer)
    )
    reader = headers_for(make_user(READ))

    assert client.get(f"/api/defects/{defect.id}", headers=reader).json()["status"] == "repaired"
    audit = client.get(f"/api/defects/{defect.id}/audit", headers=reader)
    assert audit.status_code == 200
    assert [(e["old_status"], e["new_status"]) for e in audit.json()] == [("open", "repaired")]

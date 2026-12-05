"""GET /auth/me reports the member's gym client type (Private, Semi-private...) while the
gym has client types switched on."""
import uuid
from types import SimpleNamespace

from sqlalchemy.exc import ProgrammingError

from app.schemas.user import UserMeResponse
from app.services import gym_user_type_service as svc


class FakeDB:
    def __init__(self, row=None, error=None):
        self.row, self.error, self.calls = row, error, 0

    def begin_nested(self):
        db = self

        class Savepoint:
            def __enter__(self):
                return db

            def __exit__(self, *exc):
                return False

        return Savepoint()

    def execute(self, *_args, **_kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return SimpleNamespace(first=lambda: self.row)


def cfg(enabled):
    return SimpleNamespace(client_types={"enabled": enabled})


def test_type_when_switched_on():
    type_id = uuid.uuid4()
    db = FakeDB(SimpleNamespace(id=type_id, name="Private"))
    assert svc.gym_user_type(db, "ORG-1", uuid.uuid4(), cfg(True)) == {"id": str(type_id), "name": "Private"}


def test_none_when_switched_off_without_querying():
    db = FakeDB(SimpleNamespace(id=uuid.uuid4(), name="Private"))
    assert svc.gym_user_type(db, "ORG-1", uuid.uuid4(), cfg(False)) is None
    assert svc.gym_user_type(db, "ORG-1", uuid.uuid4(), SimpleNamespace()) is None
    assert db.calls == 0


def test_none_when_member_has_no_type():
    assert svc.gym_user_type(FakeDB(None), "ORG-1", uuid.uuid4(), cfg(True)) is None


def test_none_when_tenant_db_lacks_the_table():
    db = FakeDB(error=ProgrammingError("select", {}, Exception("no table")))
    assert svc.gym_user_type(db, "ORG-1", uuid.uuid4(), cfg(True)) is None


def test_switch_read_from_object_or_extra():
    assert svc.client_types_enabled(SimpleNamespace(client_types=SimpleNamespace(enabled=True)))
    assert svc.client_types_enabled(SimpleNamespace(model_extra={"client_types": {"enabled": True}}))
    assert not svc.client_types_enabled(SimpleNamespace(model_extra={}))


def test_profile_schema_carries_it():
    me = UserMeResponse(id=uuid.uuid4(), gym_user_type={"id": "x", "name": "Semi-private"})
    assert me.model_dump()["gym_user_type"] == {"id": "x", "name": "Semi-private"}
    assert UserMeResponse(id=uuid.uuid4()).gym_user_type is None


class FakeRows(FakeDB):
    def __init__(self, rows=None, error=None):
        super().__init__(error=error)
        self.rows, self.params = rows or [], None

    def execute(self, _sql, params=None):
        self.calls += 1
        self.params = params
        if self.error:
            raise self.error
        return SimpleNamespace(all=lambda: self.rows)


def test_package_types_by_package():
    pkg, type_id = uuid.uuid4(), uuid.uuid4()
    db = FakeRows([SimpleNamespace(package_id=pkg, id=type_id, name="Private")])
    out = svc.package_types(db, "ORG-1", [pkg, uuid.uuid4(), None], cfg(True))
    assert out == {str(pkg): {"id": str(type_id), "name": "Private"}}
    assert db.params["tenant_id"] == "ORG-1" and len(db.params["package_ids"]) == 2


def test_package_types_empty_when_off_none_or_missing_table():
    db = FakeRows([SimpleNamespace(package_id=uuid.uuid4(), id=uuid.uuid4(), name="Private")])
    assert svc.package_types(db, "ORG-1", [uuid.uuid4()], cfg(False)) == {}
    assert svc.package_types(db, "ORG-1", [], cfg(True)) == {}
    assert db.calls == 0
    broken = FakeRows(error=ProgrammingError("select", {}, Exception("no column")))
    assert svc.package_types(broken, "ORG-1", [uuid.uuid4()], cfg(True)) == {}


def test_package_schemas_carry_it():
    from datetime import datetime

    from app.schemas.package import ActivePackageData, PackageResponse

    t = {"id": "x", "name": "Private"}
    assert PackageResponse(id=uuid.uuid4(), gym_user_type=t).model_dump()["gym_user_type"] == t
    assert PackageResponse(id=uuid.uuid4()).gym_user_type is None
    item = ActivePackageData(id=uuid.uuid4(), package_id=uuid.uuid4(), status="active",
                             purchased_at=datetime.now(), gym_user_type=t)
    assert item.gym_user_type == t

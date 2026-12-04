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

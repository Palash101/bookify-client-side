"""The signed-in user's type comes back on login (verify-otp) and GET /auth/me."""
import enum
import uuid
from types import SimpleNamespace

from app.schemas.user import Token, UserMeResponse


def user(user_type):
    return SimpleNamespace(
        id=uuid.uuid4(), email="coach@101.qa", phone=None, first_name="Sam", last_name="Lee",
        full_name="Sam Lee", avatar=None, gender=None, dob=None, designation=None, skills=None,
        wallet=None, user_type=user_type,
    )


def test_user_type_is_returned():
    assert UserMeResponse.model_validate(user("trainer")).user_type == "trainer"
    assert UserMeResponse.model_validate(user("client")).user_type == "client"


def test_user_type_is_normalised():
    class UserType(str, enum.Enum):
        trainer = "trainer"

    assert UserMeResponse.model_validate(user(UserType.trainer)).user_type == "trainer"
    assert UserMeResponse.model_validate(user(" Trainer ")).user_type == "trainer"
    assert UserMeResponse.model_validate(user(None)).user_type == "member"


def test_login_response_carries_it():
    token = Token(message="ok", access_token="a", token_type="bearer", user=UserMeResponse.model_validate(user("trainer")))
    assert token.model_dump()["user"]["user_type"] == "trainer"

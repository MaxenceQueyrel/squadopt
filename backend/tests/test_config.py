import pytest
from pydantic import ValidationError

from api.core.config import DEFAULT_JWT_SECRET, Settings


def test_default_jwt_secret_is_refused_outside_debug():
    with pytest.raises(ValidationError, match="JWT_SECRET is still the default"):
        Settings(_env_file=None, debug=False, jwt_secret=DEFAULT_JWT_SECRET)


def test_default_jwt_secret_is_allowed_in_debug():
    settings = Settings(_env_file=None, debug=True, jwt_secret=DEFAULT_JWT_SECRET)

    assert settings.jwt_secret == DEFAULT_JWT_SECRET


def test_custom_jwt_secret_is_allowed_outside_debug():
    settings = Settings(_env_file=None, debug=False, jwt_secret="a-real-secret")

    assert settings.jwt_secret == "a-real-secret"

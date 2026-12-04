import pytest
from pydantic import ValidationError

from api.core.config import DEFAULT_JWT_SECRET, Settings, get_configs
from api.v1 import optimization as optimization_module


def test_default_jwt_secret_is_refused_outside_debug():
    with pytest.raises(ValidationError, match="JWT_SECRET is still the default"):
        Settings(_env_file=None, debug=False, jwt_secret=DEFAULT_JWT_SECRET)


def test_default_jwt_secret_is_allowed_in_debug():
    settings = Settings(_env_file=None, debug=True, jwt_secret=DEFAULT_JWT_SECRET)

    assert settings.jwt_secret == DEFAULT_JWT_SECRET


def test_custom_jwt_secret_is_allowed_outside_debug():
    settings = Settings(_env_file=None, debug=False, jwt_secret="a-real-secret")

    assert settings.jwt_secret == "a-real-secret"


def test_solver_limits_are_read_from_the_environment(monkeypatch):
    monkeypatch.setenv("SOLVER_TIME_LIMIT_SECONDS", "2.5")
    monkeypatch.setenv("SOLVER_START_SCAN_BUDGET_SECONDS", "0")

    settings = Settings(_env_file=None, debug=True)

    assert settings.solver_time_limit_seconds == 2.5
    assert settings.solver_start_scan_budget_seconds == 0


@pytest.mark.parametrize(
    "limits",
    [{"solver_time_limit_seconds": 0}, {"solver_start_scan_budget_seconds": -1}],
)
def test_out_of_range_solver_limits_are_refused(limits):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, debug=True, **limits)


def test_solver_uses_the_configured_limits():
    settings = get_configs()

    assert (
        optimization_module.solver.time_limit_seconds
        == settings.solver_time_limit_seconds
    )
    assert (
        optimization_module.solver.start_scan_budget_seconds
        == settings.solver_start_scan_budget_seconds
    )

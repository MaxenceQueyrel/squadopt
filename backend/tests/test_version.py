import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).parents[1] / "pyproject.toml"


def test_openapi_reports_the_pyproject_version(client):
    with PYPROJECT.open("rb") as f:
        expected = tomllib.load(f)["project"]["version"]

    response = client.get("/openapi.json")

    assert response.status_code == 200
    assert response.json()["info"]["version"] == expected

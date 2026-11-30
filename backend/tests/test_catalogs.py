import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from api.main import app
from api.repositories.catalog_repository import CatalogRepository
from tests.conftest import create_org

CATALOGS = [("skills", "Skill"), ("roles", "Role"), ("tags", "Tag")]


@pytest.fixture(params=CATALOGS, ids=[collection for collection, _ in CATALOGS])
def catalog(request):
    return request.param


def test_crud_round_trip(client, org_headers, catalog):
    collection, _ = catalog
    url = f"/api/v1/{collection}/"

    created = client.post(
        url, json={"id": "python", "description": "Snake"}, headers=org_headers
    )
    assert created.status_code == 201
    assert created.json() == {
        "id": "python",
        "description": "Snake",
        "organization_id": org_headers["X-Organization-Id"],
    }
    assert client.get(f"{url}python", headers=org_headers).json() == created.json()

    updated = client.put(
        f"{url}python",
        json={"id": "ignored", "description": "Language"},
        headers=org_headers,
    )
    assert updated.status_code == 200
    assert updated.json()["id"] == "python"
    assert updated.json()["description"] == "Language"

    assert client.delete(f"{url}python", headers=org_headers).status_code == 204
    assert client.get(f"{url}python", headers=org_headers).status_code == 404
    assert client.delete(f"{url}python", headers=org_headers).status_code == 404


def test_description_defaults_to_empty(client, org_headers, catalog):
    collection, _ = catalog

    response = client.post(
        f"/api/v1/{collection}/", json={"id": "python"}, headers=org_headers
    )

    assert response.status_code == 201
    assert response.json()["description"] == ""


def test_list_is_scoped_to_the_organization_and_sorted_by_id(
    client, org_headers, catalog
):
    collection, _ = catalog
    url = f"/api/v1/{collection}/"
    other_headers = {
        **org_headers,
        "X-Organization-Id": create_org(client, org_headers, name="Other"),
    }
    for entry_id in ("sql", "go", "python"):
        client.post(url, json={"id": entry_id}, headers=org_headers)
    client.post(url, json={"id": "python"}, headers=other_headers)

    listed = client.get(url, headers=org_headers).json()

    assert [entry["id"] for entry in listed] == ["go", "python", "sql"]
    assert [entry["id"] for entry in client.get(url, headers=other_headers).json()] == [
        "python"
    ]


def test_update_of_a_missing_entry_returns_404(client, org_headers, catalog):
    collection, name = catalog

    response = client.put(
        f"/api/v1/{collection}/python",
        json={"id": "python", "description": ""},
        headers=org_headers,
    )

    assert response.status_code == 404
    assert response.json() == {"detail": f"{name} not found"}


def test_blank_id_returns_400(client, org_headers, catalog):
    collection, name = catalog

    response = client.post(
        f"/api/v1/{collection}/", json={"id": "  "}, headers=org_headers
    )

    assert response.status_code == 400
    assert response.json() == {"detail": f"{name} id is required"}


def test_duplicate_id_returns_409(client, org_headers, catalog):
    collection, name = catalog
    url = f"/api/v1/{collection}/"
    client.post(url, json={"id": "python", "description": "first"}, headers=org_headers)

    response = client.post(
        url, json={"id": "python", "description": "second"}, headers=org_headers
    )

    assert response.status_code == 409
    assert response.json() == {"detail": f"{name} already exists"}
    assert client.get(f"{url}python", headers=org_headers).json()["description"] == (
        "first"
    )


@pytest.mark.commits
def test_concurrent_creates_of_the_same_id_give_one_201_and_one_409(
    org_headers, catalog, monkeypatch
):
    collection, name = catalog
    # Both requests wait here, each inside its own open transaction, so neither
    # can have committed its row when the other inserts.
    barrier = threading.Barrier(2, timeout=10)
    create = CatalogRepository.create

    def create_together(self, data, organization_id):
        barrier.wait()
        return create(self, data, organization_id)

    monkeypatch.setattr(CatalogRepository, "create", create_together)

    def post(description: str):
        with TestClient(app, base_url="https://testserver") as client:
            return client.post(
                f"/api/v1/{collection}/",
                json={"id": "python", "description": description},
                headers=org_headers,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(post, ["first", "second"]))

    assert sorted(response.status_code for response in responses) == [201, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json() == {"detail": f"{name} already exists"}
    winner = next(response for response in responses if response.status_code == 201)
    with TestClient(app, base_url="https://testserver") as client:
        stored = client.get(f"/api/v1/{collection}/python", headers=org_headers)
    assert stored.json() == winner.json()

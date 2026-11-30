from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError

from api.core.deps import require_org_member
from api.models.role import Role, RoleCreate
from api.repositories.catalog_repository import CatalogRepository, get_role_repo
from api.repositories.person_repository import PersonRepository, get_person_repo

router = APIRouter()


@router.get("/", response_model=list[Role])
def list_roles(
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Role] = Depends(get_role_repo),
):
    return repo.list(organization_id)


@router.get("/{role_id}", response_model=Role)
def get_role(
    role_id: str,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Role] = Depends(get_role_repo),
):
    role = repo.get(role_id, organization_id)
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    return role


@router.post("/", response_model=Role, status_code=201)
def create_role(
    data: RoleCreate,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Role] = Depends(get_role_repo),
):
    if not data.id.strip():
        raise HTTPException(status_code=400, detail="Role id is required")
    try:
        return repo.create(data.model_dump(), organization_id)
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Role already exists") from None


@router.put("/{role_id}", response_model=Role)
def update_role(
    role_id: str,
    data: RoleCreate,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Role] = Depends(get_role_repo),
):
    role = repo.update(role_id, data.model_dump(), organization_id)
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    return role


@router.delete("/{role_id}", status_code=204)
def delete_role(
    role_id: str,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Role] = Depends(get_role_repo),
    people: PersonRepository = Depends(get_person_repo),
):
    """Deletes a role that no person has.

    Raises:
        HTTPException: 404 if the role is not found; 409 naming the people who
            have it.
    """
    if not repo.get(role_id, organization_id):
        raise HTTPException(status_code=404, detail="Role not found")
    holders = [
        person.name for person in people.list(organization_id) if person.role == role_id
    ]
    if holders:
        raise HTTPException(
            status_code=409,
            detail=f"Role '{role_id}' is in use by people: {', '.join(holders)}",
        )
    # A person may have taken the role since the check above.
    try:
        repo.delete(role_id, organization_id)
    except IntegrityError:
        raise HTTPException(
            status_code=409, detail=f"Role '{role_id}' is in use"
        ) from None

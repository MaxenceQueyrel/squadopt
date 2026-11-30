from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError

from api.core.deps import require_org_member
from api.models.tag import Tag, TagCreate
from api.repositories.catalog_repository import CatalogRepository, get_tag_repo

router = APIRouter()


def require_known_tags(
    repo: CatalogRepository[Tag], tags: list[str], organization_id: str
) -> None:
    """Rejects tag references that are not in the organization's tag catalog.

    Args:
        repo: The tags catalog repository of the request.
        tags: The referenced tag ids.
        organization_id: The active organization.

    Raises:
        HTTPException: 400 naming every unknown tag.
    """
    known = {tag.id for tag in repo.list(organization_id)}
    unknown = [tag for tag in tags if tag not in known]
    if unknown:
        raise HTTPException(
            status_code=400, detail=f"Unknown tags: {', '.join(unknown)}"
        )


@router.get("/", response_model=list[Tag])
def list_tags(
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    return repo.list(organization_id)


@router.get("/{tag_id}", response_model=Tag)
def get_tag(
    tag_id: str,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    tag = repo.get(tag_id, organization_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    return tag


@router.post("/", response_model=Tag, status_code=201)
def create_tag(
    data: TagCreate,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    if not data.id.strip():
        raise HTTPException(status_code=400, detail="Tag id is required")
    try:
        return repo.create(data.model_dump(), organization_id)
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Tag already exists") from None


@router.put("/{tag_id}", response_model=Tag)
def update_tag(
    tag_id: str,
    data: TagCreate,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    tag = repo.update(tag_id, data.model_dump(), organization_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    return tag


@router.delete("/{tag_id}", status_code=204)
def delete_tag(
    tag_id: str,
    organization_id: str = Depends(require_org_member),
    repo: CatalogRepository[Tag] = Depends(get_tag_repo),
):
    # The tag's person_tags and project_excluded_tags rows go with it, through
    # their foreign keys' ON DELETE CASCADE.
    if not repo.delete(tag_id, organization_id):
        raise HTTPException(status_code=404, detail="Tag not found")

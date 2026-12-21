from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.core.params import EntityId
from app.database import get_db
from app.models import User
from app.services import collection_service, item_service, pdf_export


router = APIRouter(tags=["export"])


def _pdf_response(pdf: bytes, filename: str) -> Response:
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"},
    )


@router.get("/collections/{collection_id}/export.pdf", response_class=Response)
def export_collection(
    collection_id: EntityId, db: Session = Depends(get_db), user: User = Depends(get_current_user)
) -> Response:
    """Download one collection as a PDF (includes your notes and tags)."""
    collection = collection_service.get_collection_with_items(db, user, collection_id)
    items = collection_service.sorted_items(collection)
    db.close()
    pdf = pdf_export.build_items_pdf(
        title=collection.name,
        description=collection.description,
        owner_name=user.name,
        items=items,
        empty_message="This collection doesn't contain any items yet.",
    )
    return _pdf_response(pdf, pdf_export.safe_filename(collection.name))


@router.get("/export/library.pdf", response_class=Response)
def export_library(db: Session = Depends(get_db), user: User = Depends(get_current_user)) -> Response:
    """Download the whole library as a PDF."""
    items = item_service.all_items(db, user)
    db.close()
    pdf = pdf_export.build_items_pdf(
        title=f"{user.name}'s library",
        description="Every book, film, show, song and album in your Curio library.",
        owner_name=user.name,
        items=items,
        empty_message="Your library is empty. Add something you love and export again.",
        kind="Library",
        accent="library",
    )
    return _pdf_response(pdf, pdf_export.safe_filename(f"{user.username}-library", "library"))

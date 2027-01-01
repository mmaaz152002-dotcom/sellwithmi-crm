"""Shared server-pagination contract (20k scalability hardening).

Every paginated collection endpoint accepts ``page`` (>=1) and
``page_size`` (one of 25/50/100, default 25) and returns
``{items, total, page, page_size}``. ``total`` is the full filtered
count, not the page length, so clients can render page controls and
"select all matching" without fetching every row.
"""
from fastapi import HTTPException, Query

PAGE_SIZES = (25, 50, 100)
DEFAULT_PAGE_SIZE = 25


def page_params(page: int = Query(default=1, ge=1),
                page_size: int = Query(default=DEFAULT_PAGE_SIZE)) -> tuple[int, int]:
    if page_size not in PAGE_SIZES:
        raise HTTPException(422, "page_size must be one of 25, 50, 100")
    return page, page_size


def envelope(items: list, total: int, page: int, page_size: int) -> dict:
    return {"items": items, "total": total, "page": page, "page_size": page_size}


def paginate_query(query, page: int, page_size: int):
    """Return (rows, total) for an ORM query with a deterministic order
    already applied by the caller. Counts via a subquery so joins /
    DISTINCT in the base query stay correct."""
    total = query.order_by(None).count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()
    return rows, total

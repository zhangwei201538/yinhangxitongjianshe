"""Shared pagination/sorting helpers for list endpoints.

Endpoints keep their legacy list response when neither `page` nor `page_size` is supplied,
and switch to a `{page, page_size, total, items}` envelope when the SPA asks for paging.
This keeps existing API consumers (and tests) working during rolling upgrades.
"""
from typing import Any, Dict, Optional, Sequence, Tuple

from sqlalchemy.orm import Query


def sort_expression(model, sort_by: str, sort_order: str, allowed: Dict[str, Any], default_field: str):
    column = allowed.get(sort_by) or allowed[default_field]
    descending = sort_order.lower() != "asc"
    return column.desc() if descending else column.asc()


def paged_envelope(items: Sequence[Any], page: int, page_size: int, total: int) -> Dict[str, Any]:
    return {
        "items": list(items),
        "page": page,
        "page_size": page_size,
        "total": int(total),
    }


def paginate_query(query: Query, page: int, page_size: int) -> Tuple[Sequence[Any], int]:
    total = query.order_by(None).count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()
    return rows, total


def wants_paging(page: Optional[int], page_size: Optional[int]) -> bool:
    return page is not None or page_size is not None

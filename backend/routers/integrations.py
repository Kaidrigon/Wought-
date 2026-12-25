
from fastapi import APIRouter, HTTPException, Query
import httpx

from integrations import meowtv


router = APIRouter(
    prefix="/integrations",
    tags=["Integrations"],
)


def _handle_meowtv_error(exc: Exception) -> HTTPException:
    if isinstance(exc, meowtv.MeowTVError):
        return HTTPException(
            status_code=502,
            detail=str(exc),
        )

    if isinstance(exc, httpx.TimeoutException):
        return HTTPException(
            status_code=504,
            detail="MeowTV took too long to respond.",
        )

    if isinstance(exc, httpx.HTTPError):
        return HTTPException(
            status_code=502,
            detail="Could not connect to MeowTV.",
        )

    return HTTPException(
        status_code=502,
        detail="MeowTV integration failed.",
    )


@router.get("/meowtv/health")
async def meowtv_health():
    try:
        return await meowtv.health_check()
    except Exception as exc:
        raise _handle_meowtv_error(exc) from exc


@router.get("/meowtv/home")
async def meowtv_home(
    page: int = Query(default=1, ge=1),
):
    try:
        return await meowtv.fetch_home(page)
    except Exception as exc:
        raise _handle_meowtv_error(exc) from exc


@router.get("/meowtv/search")
async def meowtv_search(
    q: str = Query(min_length=1, max_length=150),
    page: int = Query(default=1, ge=1),
):
    try:
        return await meowtv.search(q, page)
    except Exception as exc:
        raise _handle_meowtv_error(exc) from exc


@router.get("/meowtv/details/{media_id}")
async def meowtv_details(
    media_id: str,
    include_episodes: bool = True,
):
    try:
        details = await meowtv.get_details(
            media_id,
            include_episodes,
        )

        if details is None:
            raise HTTPException(
                status_code=404,
                detail="MeowTV content was not found.",
            )

        return details

    except HTTPException:
        raise

    except Exception as exc:
        raise _handle_meowtv_error(exc) from exc

import logging
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request

from roast_service import generate_roast
from schemas import RoastRequest

logger = logging.getLogger(__name__)
router = APIRouter()

ROAST_RATE_LIMIT_MAX_REQUESTS = 20
ROAST_RATE_LIMIT_WINDOW_SECONDS = 60.0
_MAX_TRACKED_CLIENTS = 4096

_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        first_hop = forwarded.split(",", 1)[0].strip()
        if first_hop:
            return first_hop
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _enforce_rate_limit(
    client_id: str,
    *,
    now: float | None = None,
    max_requests: int = ROAST_RATE_LIMIT_MAX_REQUESTS,
    window_seconds: float = ROAST_RATE_LIMIT_WINDOW_SECONDS,
) -> None:
    current = time.monotonic() if now is None else now
    cutoff = current - window_seconds

    if len(_rate_buckets) >= _MAX_TRACKED_CLIENTS and client_id not in _rate_buckets:
        stale = [key for key, hits in _rate_buckets.items() if not hits or hits[-1] <= cutoff]
        for key in stale:
            _rate_buckets.pop(key, None)
        if len(_rate_buckets) >= _MAX_TRACKED_CLIENTS:
            raise HTTPException(
                status_code=429,
                detail="Too many roast requests. Please try again shortly.",
                headers={"Retry-After": str(int(window_seconds))},
            )

    bucket = _rate_buckets[client_id]
    while bucket and bucket[0] <= cutoff:
        bucket.popleft()

    if len(bucket) >= max_requests:
        retry_after = max(1, int(window_seconds - (current - bucket[0])) + 1)
        raise HTTPException(
            status_code=429,
            detail="Too many roast requests. Please try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )

    bucket.append(current)


@router.post("/roast")
async def create_roast(request_body: RoastRequest, request: Request):
    _enforce_rate_limit(_client_key(request))

    try:
        roast = await generate_roast(
            description=request_body.description,
            title=request_body.title,
            media_type=request_body.media_type,
        )
        return {"roast": roast}

    except ValueError as error:
        raise HTTPException(
            status_code=400,
            detail=str(error),
        )

    except Exception as error:
        logger.warning("Groq roast generation failed: %s", type(error).__name__)
        raise HTTPException(
            status_code=502,
            detail="Unable to generate a Wought+ roast.",
        )

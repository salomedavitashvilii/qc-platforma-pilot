import json
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from ..db import get_db
from ..services.preqc_ingest import ENDPOINT, authenticate, receive

router = APIRouter()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


@router.post(ENDPOINT)
async def ingest(request: Request, db=Depends(get_db)):
    token_id = authenticate(request)
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "application/json required")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 1048576:
            raise HTTPException(413, "Payload too large")
    try:
        payload = json.loads(body, object_pairs_hook=unique_object,
                             parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(422, "Invalid JSON")
    keys = request.headers.getlist("idempotency-key")
    if len(keys) != 1:
        raise HTTPException(422, "One Idempotency-Key is required")
    duplicate = receive(db, payload, keys[0], token_id)
    return JSONResponse({"validation_id": payload["validation_id"], "duplicate": duplicate}, status_code=200 if duplicate else 201)

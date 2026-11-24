import json
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from .. import config
from ..db import get_db
from ..services import preqc_f2, preqc_map
from ..services.preqc_ingest import ENDPOINT, authenticate, receive

router = APIRouter()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


async def json_body(request, limit):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "application/json required")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(413, "Payload too large")
    try:
        return json.loads(body, object_pairs_hook=unique_object,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, UnicodeError, RecursionError):
        raise HTTPException(422, "Invalid JSON")


def idempotency_key(request):
    keys = request.headers.getlist("idempotency-key")
    if len(keys) != 1:
        raise HTTPException(422, "One Idempotency-Key is required")
    return keys[0]


@router.post(ENDPOINT)
async def ingest(request: Request, db=Depends(get_db, scope="function")):
    token_id = authenticate(request)
    payload = await json_body(request, 1048576)
    duplicate = receive(db, payload, idempotency_key(request), token_id)
    return JSONResponse({"validation_id": payload["validation_id"], "duplicate": duplicate}, status_code=200 if duplicate else 201)


@router.put(ENDPOINT + "/{validation_id}/map")
async def ingest_map(validation_id: str, request: Request, db=Depends(get_db, scope="function")):
    if not config.PREQC_MAP or not preqc_map.PATH_RE.fullmatch(request.scope["path"]):
        raise HTTPException(404, "Not Found")
    token_id = authenticate(request)
    doc = await json_body(request, preqc_map.BODY_MAX)
    duplicate = preqc_map.receive(db, doc, validation_id, idempotency_key(request), token_id)
    return JSONResponse({"validation_id": validation_id, "duplicate": duplicate}, status_code=200 if duplicate else 201)


@router.put(ENDPOINT + "/{validation_id}/f2")
async def ingest_f2(validation_id: str, request: Request, db=Depends(get_db, scope="function")):
    # 🔐 the response never echoes the text
    if not config.PREQC_F2 or not preqc_f2.PATH_RE.fullmatch(request.scope["path"]):
        raise HTTPException(404, "Not Found")
    token_id = authenticate(request)
    doc = await json_body(request, preqc_f2.BODY_MAX)
    duplicate = preqc_f2.receive(db, doc, validation_id, idempotency_key(request), token_id)
    return JSONResponse({"validation_id": validation_id, "duplicate": duplicate}, status_code=200 if duplicate else 201)

import os
import time
from typing import Optional, Dict, Any

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator

# ---------- Config ----------
UPSTREAM_BASE = os.getenv("UPSTREAM_BASE", "https://services.zentrades.pro")
DEFAULT_REFERER = os.getenv("DEFAULT_REFERER", "https://app.zentrades.pro/")
DEFAULT_REQUEST_FROM = os.getenv("DEFAULT_REQUEST_FROM", "WEB_APP")
ALLOWED_ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",")]

# ---------- Models ----------
class HeaderInput(BaseModel):
    access_token: str = Field(..., alias="access-token", min_length=10)
    company_id: str = Field(..., alias="company-id")
    user_id: str = Field(..., alias="user-id")
    accept_language: Optional[str] = Field(None, alias="accept-language")
    user_agent: Optional[str] = Field(None, alias="user-agent")
    timezone_offset: Optional[int] = Field(None, alias="timezone-offset")
    timezonename: Optional[str] = None

    @field_validator("company_id", "user_id", mode="before")
    def convert_to_str(cls, v):
        return str(v)

class RequestBody(BaseModel):
    ticketId: str
    headers: HeaderInput
    include: Optional[list[str]] = None
    extraQuery: Optional[Dict[str, Any]] = None

# ---------- FastAPI App ----------
app = FastAPI(title="Zentrades Proxy API", version="1.0.2")

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS if ALLOWED_ORIGINS != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DEFAULT_INCLUDES = [
    "fpFormId",
    "fpFormId.createdUserId",
    "fpFormId.updatedUserId",
    "fpFormId.signature",
]

TIMEOUT = httpx.Timeout(connect=5.0, read=25.0, write=10.0, pool=5.0)

@app.get("/health")
def health():
    return {"ok": True, "ts": int(time.time() * 1000)}

@app.post("/zentrades/form-ticket")
async def form_ticket_proxy(body: RequestBody):

    url = f"{UPSTREAM_BASE}/api/common/fp/form/ticket"

    # ---------- Query Params ----------
    params: Dict[str, Any] = {"ticketId": body.ticketId}

    includes = body.include or DEFAULT_INCLUDES
    for v in includes:
        params.setdefault("include[]", []).append(v)

    params["timestamp"] = int(time.time() * 1000)

    # Allow additional params
    if body.extraQuery:
        for k, v in body.extraQuery.items():
            if k not in {"ticketId", "include[]", "timestamp"}:
                params[k] = v

    # ---------- Build Upstream Headers ----------
    # ✅ ALWAYS override origin — ignore any origin from client
    hdrs = {
        "accept": "*/*",
        "origin": "https://app.zentrades.pro",   # <-------- **FORCED ORIGIN**
        "referer": DEFAULT_REFERER,
        "request-from": DEFAULT_REQUEST_FROM,
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",

        # REQUIRED auth headers
        "access-token": body.headers.access_token,
        "company-id": body.headers.company_id,
        "user-id": body.headers.user_id,
    }

    # Optional pass-through headers
    if body.headers.accept_language:
        hdrs["accept-language"] = body.headers.accept_language
    if body.headers.user_agent:
        hdrs["user-agent"] = body.headers.user_agent
    if body.headers.timezone_offset is not None:
        hdrs["timezone-offset"] = str(body.headers.timezone_offset)
    if body.headers.timezonename:
        hdrs["timezonename"] = body.headers.timezonename

    # ---------- Upstream Request ----------
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            r = await client.get(url, headers=hdrs, params=params)
    except httpx.RequestError as e:
        raise HTTPException(status_code=502, detail=f"Upstream request error: {e}") from e

    if r.status_code >= 400:
        try:
            raise HTTPException(status_code=r.status_code, detail=r.json())
        except Exception:
            raise HTTPException(status_code=r.status_code, detail=r.text[:500])

    try:
        return r.json()
    except ValueError:
        return {"raw": r.text}

# ---------- Local Dev Runner ----------
if __name__ == "__main__":
    import uvicorn, os
    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=True)

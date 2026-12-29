import secrets
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader

api_key = APIKeyHeader(name="X-API-Key", auto_error=False)


def tenant_of(request: Request, key: Annotated[str | None, Security(api_key)]) -> str:
    known: dict[str, str] = request.app.state.settings.api_keys
    for candidate, tenant in known.items():
        if key and secrets.compare_digest(candidate.encode(), key.encode()):
            return tenant
    raise HTTPException(401, "missing or unknown API key")


Tenant = Annotated[str, Depends(tenant_of)]

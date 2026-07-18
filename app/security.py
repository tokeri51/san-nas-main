
from fastapi import Request, HTTPException
from fastapi.responses import RedirectResponse
from typing import Optional

# Extremely simple session auth; replace with OAuth/LDAP in production.
_SESSIONS = {}

def get_current_user(request: Request) -> Optional[str]:
    sid = request.cookies.get("sid")
    if sid and sid in _SESSIONS:
        return _SESSIONS[sid]
    return None

def require_login(request: Request):
    if not get_current_user(request):
        raise HTTPException(status_code=401, detail="Not authenticated")

def login(username: str, sid: str):
    _SESSIONS[sid] = username

def logout(sid: str):
    if sid in _SESSIONS:
        del _SESSIONS[sid]

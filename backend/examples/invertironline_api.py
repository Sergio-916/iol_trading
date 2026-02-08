"""
Client for InvertirOnline API (https://api.invertironline.com/Help).

Authentication: bearer token (valid ~15 min) + refresh token.
- Get initial tokens: POST /token with username, password, grant_type=password
- Refresh: POST /token with refresh_token, grant_type=refresh_token
- All API requests: Header "Authorization: Bearer <access_token>"

Do NOT hardcode tokens; use config or environment variables.
"""

import os
import time
import requests
from pathlib import Path

# Load .env so IOL_USERNAME, IOL_PASSWORD are available (try script dir and cwd)
# Supports KEY=value and KEY: value (YAML-style)
for _env_path in (Path(__file__).resolve().parent / ".env", Path.cwd() / ".env"):
    if _env_path.exists():
        with open(_env_path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                sep = "=" if "=" in line else ":"
                if sep in line:
                    key, _, value = line.partition(sep)
                    key, value = key.strip(), value.strip().strip("'\"")
                    if key:
                        os.environ[key] = value
        break

BASE_URL = "https://api.invertironline.com"
TOKEN_URL = f"{BASE_URL}/token"

# In-memory token cache (refresh when expired)
_token_data = None


def set_tokens(access_token: str, refresh_token: str, expires_in: int = 1200):
    """
    Set tokens directly (e.g. from a previous login). Prefer env/config for production.
    access_token is valid for expires_in seconds; refresh_token is used to get a new pair.
    """
    global _token_data
    _token_data = {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_in": expires_in,
        "expires_at": time.time() + expires_in,
    }


def _load_credentials():
    """Read username/password from config or env. Prefer env for security."""
    username = os.environ.get("IOL_USERNAME") or os.environ.get("IOL_USER") or os.environ.get("IOL_EMAIL")
    password = os.environ.get("IOL_PASSWORD") or os.environ.get("IOL_PASS")
    if username and password:
        return username, password
    try:
        import yaml
        from pathlib import Path
        config_path = Path(__file__).resolve().parent / "config.yaml"
        if config_path.exists():
            with open(config_path) as f:
                cfg = yaml.safe_load(f)
            iol = (cfg or {}).get("invertironline") or {}
            username = iol.get("username")
            password = iol.get("password")
            if username and password:
                return username, password
    except Exception:
        pass
    return None, None


def get_token(force_refresh: bool = False) -> dict:
    """
    Return current valid token data (access_token, refresh_token, expires_at).
    Refreshes automatically when access_token is expired or missing.
    """
    global _token_data
    now = time.time()
    # Use cached token if still valid (with 60s buffer)
    if _token_data and not force_refresh and _token_data.get("expires_at", 0) > now + 60:
        return _token_data

    refresh = _token_data.get("refresh_token") if _token_data else None
    if refresh:
        # Refresh using refresh_token
        resp = requests.post(
            TOKEN_URL,
            data={
                "refresh_token": refresh,
                "grant_type": "refresh_token",
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=30,
        )
        if resp.ok:
            data = resp.json()
            data["expires_at"] = now + int(data.get("expires_in", 1200))
            _token_data = data
            return _token_data

    # Login with username/password
    username, password = _load_credentials()
    if not username or not password:
        raise ValueError(
            "InvertirOnline credentials not set. "
            "Add to .env: IOL_USERNAME=your_user and IOL_PASSWORD=your_pass (one per line), "
            "or set env vars / invertironline.username and invertironline.password in config.yaml"
        )
    resp = requests.post(
        TOKEN_URL,
        data={
            "username": username,
            "password": password,
            "grant_type": "password",
        },
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    data["expires_at"] = now + int(data.get("expires_in", 1200))
    _token_data = data
    return _token_data


def get_auth_headers() -> dict:
    """Headers with valid Bearer token for API requests."""
    token_data = get_token()
    return {
        "Authorization": f"Bearer {token_data['access_token']}",
        "Content-Type": "application/json",
    }


def request(method: str, path: str, **kwargs) -> requests.Response:
    """
    Send authenticated request to InvertirOnline API.
    path: e.g. "/api/micuenta/miportafolio" (no base URL).
    On 401, retries once with refreshed token.
    """
    url = path if path.startswith("http") else f"{BASE_URL}{path}"
    headers = kwargs.pop("headers", None) or {}
    auth_headers = get_auth_headers()
    auth_headers.update(headers)
    kwargs["headers"] = auth_headers

    resp = requests.request(method, url, timeout=30, **kwargs)
    if resp.status_code == 401:
        get_token(force_refresh=True)
        kwargs["headers"] = get_auth_headers()
        resp = requests.request(method, url, timeout=30, **kwargs)
    return resp


def get(path: str, **kwargs) -> requests.Response:
    """GET request to API path."""
    return request("GET", path, **kwargs)


def post(path: str, **kwargs) -> requests.Response:
    """POST request to API path."""
    return request("POST", path, **kwargs)


# --- Convenience endpoints (from official docs) ---

def get_portafolio():
    """GET /api/micuenta/miportafolio - portfolio (holdings) data."""
    r = get("/api/micuenta/miportafolio")
    r.raise_for_status()
    return r.json()


def get_instrumentos(pais: str = "argentina"):
    """
    GET list of tradeable instruments (stocks, bonds, etc.) for a country.
    pais: e.g. 'argentina' (IOL may expect 'Argentina' or a code; adjust if 404).
    Returns list of instruments with symbol, description, market, etc.
    """
    r = get(f"/api/v2/Instrumentos/{pais.capitalize()}")
    if r.status_code == 404:
        r = get("/api/titulos/instrumentos", params={"pais": pais})
    r.raise_for_status()
    return r.json()


# --- How to view list of stocks ---
# 1. Set credentials (env IOL_USERNAME, IOL_PASSWORD or config.yaml invertironline section)
# 2. Or set tokens once: set_tokens(access_token="...", refresh_token="...", expires_in=1200)
# 3. Then:
#    from invertironline_api import get_instrumentos, get_portafolio
#    instruments = get_instrumentos()   # list of tradeable instruments (stocks, etc.)
#    for i in instruments: print(i)      # or print as table
#    portfolio = get_portafolio()        # your current holdings

if __name__ == "__main__":
    import json
    # List of instruments (stocks, bonds, etc.)
    try:
        data = get_instrumentos()
        if isinstance(data, list):
            print(f"Instrumentos ({len(data)}):")
            for item in data[:20]:
                print(json.dumps(item, indent=2, default=str))
            if len(data) > 20:
                print("...")
        else:
            print(json.dumps(data, indent=2, default=str))
    except Exception as e:
        print("Instrumentos error:", e)
    # Your portfolio
    try:
        port = get_portafolio()
        print("\nPortafolio:", json.dumps(port, indent=2, default=str))
    except Exception as e:
        print("Portafolio error:", e)

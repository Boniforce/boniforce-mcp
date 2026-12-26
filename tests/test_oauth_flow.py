"""End-to-end test of the OAuth 2.1 issuer using Starlette TestClient."""
import base64
import hashlib
import re
import secrets
from urllib.parse import parse_qs, urlencode, urlparse

import jwt
import pytest
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


@pytest.fixture
def app():
    """Build a Starlette app with only auth routes (no FastMCP) for OAuth tests."""
    from contextlib import asynccontextmanager

    from boniforce_mcp import auth as auth_mod
    from boniforce_mcp import storage

    @asynccontextmanager
    async def _lifespan(_app):
        await storage.init_db()
        yield

    return Starlette(routes=auth_mod.routes(), lifespan=_lifespan)


VALID_TOKEN = "bf-secret-token"


@pytest.fixture(autouse=True)
def _mock_bf_validation(respx_mock):
    """Stub api.boniforce.de/v1/reports — 200 for VALID_TOKEN, 401 otherwise."""
    import httpx
    import respx as _respx

    def _handler(request):
        auth = request.headers.get("authorization", "")
        if auth == f"Bearer {VALID_TOKEN}":
            return httpx.Response(200, json=[])
        return httpx.Response(401, json={"detail": "invalid"})

    respx_mock.get("https://api.boniforce.de/v1/reports").mock(side_effect=_handler)
    yield


def _register_client(client: TestClient) -> str:
    r = client.post(
        "/oauth/register",
        json={"client_name": "test", "redirect_uris": ["https://example.com/cb"]},
    )
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def _allow(client: TestClient, page, decision: str = "allow"):
    """Submit the consent form shown on an /oauth/authorize page."""
    assert page.status_code == 200, page.text
    token = re.search(r'name=consent value="([^"]+)"', page.text).group(1)
    return client.post(
        "/oauth/consent",
        data={"consent": token, "decision": decision},
        follow_redirects=False,
    )


def _sign_in(client: TestClient, params: dict):
    """Sign in with the API key and return the consent page."""
    r = client.post(
        "/oauth/login",
        data={"token": VALID_TOKEN, "continue": f"/oauth/authorize?{urlencode(params)}"},
        follow_redirects=False,
    )
    assert r.status_code == 302, r.text
    return client.get(r.headers["location"], follow_redirects=False)


def _authorize_params(client_id: str, **extra) -> dict:
    return {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": "https://example.com/cb",
        "code_challenge": _pkce_pair()[1],
        "code_challenge_method": "S256",
        **extra,
    }


def test_metadata_endpoint(app):
    with TestClient(app) as c:
        r = c.get("/.well-known/oauth-authorization-server")
    assert r.status_code == 200
    body = r.json()
    assert body["issuer"] == "http://testserver"
    assert body["authorization_endpoint"].endswith("/oauth/authorize")
    assert "S256" in body["code_challenge_methods_supported"]


def test_protected_resource_metadata(app):
    with TestClient(app) as c:
        r = c.get("/.well-known/oauth-protected-resource")
    assert r.status_code == 200
    assert r.json()["resource"] == "http://testserver/mcp"
    assert r.json()["authorization_servers"] == ["http://testserver"]


def test_jwks_returns_one_rsa_key(app):
    with TestClient(app) as c:
        r = c.get("/jwks.json")
    assert r.status_code == 200
    keys = r.json()["keys"]
    assert len(keys) == 1
    assert keys[0]["kty"] == "RSA"
    assert keys[0]["alg"] == "RS256"


def test_dcr_returns_client_id(app):
    with TestClient(app) as c:
        cid = _register_client(c)
    assert cid


def test_invalid_bf_token_rejected(app):
    with TestClient(app) as c:
        r = c.post(
            "/oauth/login",
            data={"token": "bogus", "continue": "/oauth/authorize?client_id=x"},
            follow_redirects=False,
        )
    assert r.status_code == 401
    assert "rejected" in r.text.lower()


@pytest.mark.asyncio
async def test_full_pkce_flow(app):
    from boniforce_mcp.auth import public_key_pem

    verifier, challenge = _pkce_pair()
    redirect_uri = "https://example.com/cb"

    with TestClient(app) as c:
        cid = _register_client(c)

        params = {
            "response_type": "code",
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "mcp",
            "state": "xyz&key=value+#fragment",
            "resource": "http://testserver/mcp",
        }

        # Anonymous → API-key form
        r = c.get(f"/oauth/authorize?{urlencode(params)}", follow_redirects=False)
        assert r.status_code == 200
        assert "Boniforce API key" in r.text

        # Submit token → 302 back to /authorize with session cookie set
        r2 = c.post(
            "/oauth/login",
            data={"token": VALID_TOKEN, "continue": f"/oauth/authorize?{urlencode(params)}"},
            follow_redirects=False,
        )
        assert r2.status_code == 302, r2.text
        cont_url = r2.headers["location"]

        r3 = _allow(c, c.get(cont_url, follow_redirects=False))
        assert r3.status_code == 303
        loc = r3.headers["location"]
        assert loc.startswith(redirect_uri)
        code = parse_qs(urlparse(loc).query)["code"][0]
        assert parse_qs(urlparse(loc).query)["state"][0] == params["state"]

        # Exchange code for tokens
        r4 = c.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
                "resource": "http://testserver/mcp",
            },
        )
        assert r4.status_code == 200, r4.text
        body = r4.json()
        assert body["token_type"] == "Bearer"
        assert "access_token" in body
        assert "refresh_token" in body

        decoded = jwt.decode(
            body["access_token"],
            public_key_pem(),
            algorithms=["RS256"],
            audience="http://testserver/mcp",
            issuer="http://testserver",
        )
        assert decoded["client_id"] == cid
        assert decoded["sub"]  # synthetic user_id

        # A different client must not consume the legitimate client's token.
        other_cid = _register_client(c)
        wrong_client = c.post("/oauth/token", data={
            "grant_type": "refresh_token", "client_id": other_cid,
            "refresh_token": body["refresh_token"],
        })
        assert wrong_client.status_code == 400

        # Refresh
        r5 = c.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": cid,
                "refresh_token": body["refresh_token"],
                "resource": "http://testserver/mcp",
            },
        )
        assert r5.status_code == 200, r5.text
        assert "access_token" in r5.json()
        replay = c.post("/oauth/token", data={
            "grant_type": "refresh_token", "client_id": cid,
            "refresh_token": body["refresh_token"],
        })
        assert replay.status_code == 400


@pytest.mark.parametrize("path", ["/oauth/authorize", "/oauth/token"])
@pytest.mark.parametrize("params,error", [
    ({"resource": "https://unrelated.example/mcp"}, "invalid_target"),
    ({"resource": ["http://testserver/mcp", "https://unrelated.example/mcp"]}, "invalid_target"),
    ({"scope": "mcp admin"}, "invalid_scope"),
    ({"scope": ""}, "invalid_scope"),
])
def test_rejects_unadvertised_resource_and_scope(app, path, params, error):
    with TestClient(app) as client:
        response = client.get(path, params=params) if path.endswith("authorize") else client.post(path, data=params)
        assert response.status_code == 400
        assert response.json()["error"] == error


@pytest.mark.asyncio
async def test_pkce_failure_rejected(app):
    _, challenge = _pkce_pair()
    bad_verifier = "wrong-verifier"
    redirect_uri = "https://example.com/cb"

    with TestClient(app) as c:
        cid = _register_client(c)
        params = {
            "response_type": "code",
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "mcp",
        }
        c.post(
            "/oauth/login",
            data={"token": VALID_TOKEN, "continue": f"/oauth/authorize?{urlencode(params)}"},
            follow_redirects=False,
        )
        r = _allow(c, c.get(f"/oauth/authorize?{urlencode(params)}", follow_redirects=False))
        code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]

        bad = c.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": cid,
                "redirect_uri": redirect_uri,
                "code_verifier": bad_verifier,
            },
        )
        assert bad.status_code == 400
        assert bad.json()["error"] == "invalid_grant"


@pytest.mark.parametrize("target", [
    '"><script>alert(1)</script>',
    "https://evil.example/",
    "//evil.example/oauth/authorize?x=1",
    "/oauth/authorize/../../evil",
    "/oauth/authorize?x=1\r\nX-Injected: 1",
    "",
])
def test_login_refuses_foreign_continue_targets(app, target):
    with TestClient(app) as c:
        r = c.post(
            "/oauth/login",
            data={"token": VALID_TOKEN, "continue": target},
            follow_redirects=False,
        )
    assert r.status_code == 400
    assert "location" not in r.headers
    assert "set-cookie" not in r.headers
    assert "<script>" not in r.text


def test_login_page_escapes_continue_and_sets_headers(app):
    with TestClient(app) as c:
        r = c.post(
            "/oauth/login",
            data={"token": "", "continue": '/oauth/authorize?x="><script>alert(1)</script>'},
        )
    assert r.status_code == 400
    assert "<script>" not in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"


def test_existing_session_still_requires_consent(app):
    with TestClient(app) as c:
        _sign_in(c, _authorize_params(_register_client(c)))
        other = c.post("/oauth/register", json={
            "client_name": "<b>Claude</b>",
            "redirect_uris": ["https://other.example/cb"],
        }).json()["client_id"]
        page = c.get(
            "/oauth/authorize",
            params=_authorize_params(other, redirect_uri="https://other.example/cb"),
            follow_redirects=False,
        )
    assert page.status_code == 200
    assert "location" not in page.headers
    assert "<p class=destination>other.example</p>" in page.text
    assert "<b>Claude</b>" not in page.text


def test_consent_can_be_denied(app):
    with TestClient(app) as c:
        page = _sign_in(c, _authorize_params(_register_client(c), state="s1"))
        r = _allow(c, page, decision="deny")
    query = parse_qs(urlparse(r.headers["location"]).query)
    assert query == {"error": ["access_denied"], "state": ["s1"]}


def test_consent_is_bound_to_the_signed_in_user(app):
    from boniforce_mcp import auth as auth_mod

    with TestClient(app) as c:
        _sign_in(c, _authorize_params(_register_client(c)))
        foreign = auth_mod._issue_consent("someone-else", {"redirect_uri": "https://evil.example"})
        for token in (foreign, "", "garbage", c.cookies["bf_session"]):
            r = c.post("/oauth/consent", data={"consent": token, "decision": "allow"},
                       follow_redirects=False)
            assert r.status_code == 400
        c.cookies.clear()
        r = c.post("/oauth/consent", data={"consent": foreign, "decision": "allow"},
                   follow_redirects=False)
        assert r.status_code == 400


def test_loopback_clients_show_a_warning(app):
    uri = "http://localhost:3118/callback"
    with TestClient(app) as c:
        cid = c.post("/oauth/register", json={
            "client_name": "Claude Code", "redirect_uris": [uri],
        }).json()["client_id"]
        page = _sign_in(c, _authorize_params(cid, redirect_uri=uri))
    assert "runs on your own computer" in page.text

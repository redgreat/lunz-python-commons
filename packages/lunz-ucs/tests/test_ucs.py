"""lunz-ucs 单元测试：RSA 密钥对真实签验、widget 提取、UCS 客户端转发。"""

from __future__ import annotations

import asyncio
import sys
import time

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

import httpx
import jwt as pyjwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from lunz.core.errors import DependencyUnavailable, Unauthenticated
from lunz.ucs import (
    JwksCache,
    RoleMapping,
    UcsClient,
    UcsError,
    UcsTokenVerifier,
    allows,
    authorised_widget_ids,
)

pytestmark = pytest.mark.asyncio

ISSUER = "http://identity-test.lunz.cn"
JWKS_URL = f"{ISSUER}/.well-known/openid-configuration/jwks"


@pytest.fixture(scope="module")
def rsa_keys():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public_key = private_key.public_key()
    numbers = public_key.public_numbers()

    def b64url(value: int) -> str:
        import base64

        raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    jwks = {
        "keys": [
            {
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "kid": "test-key-1",
                "n": b64url(numbers.n),
                "e": b64url(numbers.e),
            }
        ]
    }
    return {"private_pem": private_pem, "jwks": jwks}


def sign_token(private_pem: str, *, claims: dict | None = None, kid: str = "test-key-1", **overrides) -> str:
    payload = {
        "sub": "zhangsan",
        "user_name": "zhangsan",
        "iss": ISSUER,
        "exp": int(time.time()) + 3600,
        "iat": int(time.time()),
        "roles": ["UCS_AIGW_ADMIN"],
    }
    if claims:
        payload.update(claims)
    payload.update(overrides)
    return pyjwt.encode(payload, private_pem, algorithm="RS256", headers={"kid": kid})


@pytest.fixture()
async def verifier(rsa_keys):
    with respx.mock:
        respx.get(JWKS_URL).mock(return_value=httpx.Response(200, json=rsa_keys["jwks"]))
        async with httpx.AsyncClient() as client:
            jwks = JwksCache(client, JWKS_URL, cache_ttl=300)
            v = UcsTokenVerifier(jwks, issuer=ISSUER)
            token = sign_token(rsa_keys["private_pem"])
            identity = await v.verify(token)  # 首次触发 JWKS 拉取
            assert identity.username == "zhangsan"
            yield v


async def test_verify_valid_token(verifier, rsa_keys) -> None:
    token = sign_token(rsa_keys["private_pem"], staff_no="A001")
    identity = await verifier.verify(token)
    assert identity.username == "zhangsan"
    assert identity.staff_no == "A001"
    assert identity.roles == ["UCS_AIGW_ADMIN"]


async def test_verify_expired_token(verifier, rsa_keys) -> None:
    token = sign_token(rsa_keys["private_pem"], exp=int(time.time()) - 100)
    with pytest.raises(Unauthenticated, match="过期"):
        await verifier.verify(token)


async def test_verify_wrong_issuer(verifier, rsa_keys) -> None:
    token = sign_token(rsa_keys["private_pem"], iss="http://evil.example.com")
    with pytest.raises(Unauthenticated):
        await verifier.verify(token)


async def test_verify_wrong_signature(verifier) -> None:
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_pem = other_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    token = sign_token(other_pem)
    with pytest.raises(Unauthenticated):
        await verifier.verify(token)


async def test_verify_garbage(verifier) -> None:
    with pytest.raises(Unauthenticated):
        await verifier.verify("not-a-jwt")


def test_role_mapping() -> None:
    mapping = RoleMapping(mapping={"UCS_AIGW_ADMIN": "admin", "UCS_AIGW_USER": "user"}, required=("admin", "user"))
    assert mapping.map_roles(["UCS_AIGW_ADMIN", "OTHER"]) == ["admin"]
    assert mapping.has_required_role(["UCS_AIGW_USER"])
    assert not mapping.has_required_role(["IRRELEVANT"])
    empty = RoleMapping()
    assert empty.has_required_role([])


def test_widget_extraction() -> None:
    menu = [
        {
            "name": "渠道",
            "widgets": [
                {"id": "channel:view", "authorised": True},
                {"id": "channel:create", "authorised": False},
            ],
            "children": [
                {
                    "data": {
                        "widgets": [
                            {"id": "channel:test", "authorised": True},
                            {"id": "  ", "authorised": True},
                            {"id": "channel:skip", "authorised": None},
                        ]
                    }
                }
            ],
        }
    ]
    ids = authorised_widget_ids(menu)
    assert ids == {"channel:view", "channel:test"}
    assert allows(ids, ["channel:view"])
    assert not allows(ids, ["channel:create"])
    assert allows(ids, [])
    assert not allows(set(), ["channel:view"])


def test_widget_extraction_capitalized_keys() -> None:
    menu = {"Widgets": [{"Id": "x:y", "Authorised": True}], "Children": []}
    assert authorised_widget_ids(menu) == {"x:y"}


@respx.mock
async def test_ucs_client_login_passthrough() -> None:
    token_url = "http://ucs.test/oauth/token"
    respx.post(token_url).mock(
        return_value=httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 7200})
    )
    async with httpx.AsyncClient() as client:
        ucs = UcsClient(
            client,
            token_endpoint=token_url,
            menus_url="http://ucs.test/api/menus",
            client_id="cid",
            client_secret="sec",
        )
        body = await ucs.password_login("zhangsan", "pw")
        assert body["access_token"] == "at"
    request = respx.calls[0].request
    assert b"grant_type=password" in request.content
    assert b"client_id=cid" in request.content
    assert b"client_secret=sec" in request.content


@respx.mock
async def test_ucs_client_login_rejected() -> None:
    token_url = "http://ucs.test/oauth/token"
    respx.post(token_url).mock(return_value=httpx.Response(401, json={"error_description": "Bad credentials"}))
    async with httpx.AsyncClient() as client:
        ucs = UcsClient(
            client,
            token_endpoint=token_url,
            menus_url="http://ucs.test/api/menus",
            client_id="cid",
            client_secret="sec",
        )
        with pytest.raises(UcsError) as exc_info:
            await ucs.password_login("zhangsan", "wrong")
        assert exc_info.value.status_code == 401
        assert exc_info.value.body["errorMessage"] == "Bad credentials"


@respx.mock
async def test_ucs_client_network_error() -> None:
    token_url = "http://ucs.test/oauth/token"
    respx.post(token_url).mock(side_effect=httpx.ConnectError("down"))
    async with httpx.AsyncClient() as client:
        ucs = UcsClient(
            client,
            token_endpoint=token_url,
            menus_url="http://ucs.test/api/menus",
            client_id="cid",
            client_secret="sec",
        )
        with pytest.raises(DependencyUnavailable):
            await ucs.password_login("a", "b")


@respx.mock
async def test_ucs_client_menus() -> None:
    menus_url = "http://ucs.test/api/v1/menus"
    menu_tree = [{"name": "x", "widgets": []}]
    respx.get(menus_url).mock(return_value=httpx.Response(200, json=menu_tree))
    async with httpx.AsyncClient() as client:
        ucs = UcsClient(
            client, token_endpoint="http://ucs.test/t", menus_url=menus_url, client_id="cid", client_secret="sec"
        )
        status, body = await ucs.fetch_menus("Bearer abc")
        assert status == 200
        assert body == menu_tree
        assert respx.calls[0].request.headers["authorization"] == "Bearer abc"

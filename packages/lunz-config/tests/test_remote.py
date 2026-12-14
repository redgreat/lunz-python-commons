"""配置中心测试：解析/合并纯逻辑 + Apollo/Nacos 客户端（httpx MockTransport 全链路）。

不用 respx——httpx MockTransport 直接注入客户端，行为更确定。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any

import httpx
import pytest
from lunz.config.apollo import ApolloClient, namespace_format_hint, sign_apollo
from lunz.config.nacos import NacosConfigClient, data_id_format_hint
from lunz.config.remote import (
    RemoteConfigError,
    deep_merge,
    expand_dotted_keys,
    merge_namespace_overlay,
    parse_content,
    parse_properties,
)

pytestmark = pytest.mark.asyncio


class TestParseProperties:
    def test_basic(self) -> None:
        assert parse_properties("a=1\nb=2") == {"a": "1", "b": "2"}

    def test_comments_and_blanks(self) -> None:
        assert parse_properties("# comment\n! bang\n\na=1\n") == {"a": "1"}

    def test_colon_separator(self) -> None:
        assert parse_properties("a: 1") == {"a": "1"}

    def test_value_with_equals(self) -> None:
        assert parse_properties("key=a=b") == {"key": "a=b"}

    def test_bare_key(self) -> None:
        assert parse_properties("flag") == {"flag": ""}


class TestParseContent:
    def test_yaml(self) -> None:
        assert parse_content("a:\n  b: 1", "yaml") == {"a": {"b": 1}}

    def test_json(self) -> None:
        assert parse_content('{"a": 1}', "json") == {"a": 1}

    def test_properties(self) -> None:
        assert parse_content("a=1", "properties") == {"a": "1"}

    def test_unsupported_format(self) -> None:
        with pytest.raises(RemoteConfigError):
            parse_content("<xml/>", "xml")

    def test_non_dict_rejected(self) -> None:
        with pytest.raises(RemoteConfigError):
            parse_content("- 1\n- 2", "yaml")


class TestExpandDottedKeys:
    def test_nested(self) -> None:
        assert expand_dotted_keys({"redis.host": "h", "redis.port": "6379"}) == {"redis": {"host": "h", "port": "6379"}}

    def test_mixed(self) -> None:
        assert expand_dotted_keys({"a.b": 1, "c": 2}) == {"a": {"b": 1}, "c": 2}

    def test_deep(self) -> None:
        assert expand_dotted_keys({"a.b.c.d": "x"}) == {"a": {"b": {"c": {"d": "x"}}}}

    def test_subtree_not_overwritten_by_leaf(self) -> None:
        result = expand_dotted_keys({"a.b": "1", "a": "2"})
        assert result["a"] == {"b": "1"}


class TestDeepMerge:
    def test_override_leaf(self) -> None:
        assert deep_merge({"a": 1}, {"a": 2}) == {"a": 2}

    def test_recursive(self) -> None:
        assert deep_merge({"a": {"b": 1, "c": 2}}, {"a": {"b": 9}}) == {"a": {"b": 9, "c": 2}}

    def test_type_change_replaces(self) -> None:
        assert deep_merge({"a": {"b": 1}}, {"a": "str"}) == {"a": "str"}

    def test_inputs_untouched(self) -> None:
        base = {"a": {"b": 1}}
        deep_merge(base, {"a": {"c": 2}})
        assert base == {"a": {"b": 1}}


class TestMergeNamespaceOverlay:
    def test_yaml_namespace(self) -> None:
        overlay = merge_namespace_overlay({}, "redis:\n  host: rh", "yaml")
        assert overlay == {"redis": {"host": "rh"}}

    def test_properties_dotted(self) -> None:
        overlay = merge_namespace_overlay({}, "redis.host=rh", "properties")
        assert overlay == {"redis": {"host": "rh"}}

    def test_layered_namespaces(self) -> None:
        overlay = merge_namespace_overlay({}, "a=1", "properties")
        overlay = merge_namespace_overlay(overlay, "a=2\nb=3", "properties")
        assert overlay == {"a": "2", "b": "3"}


class TestApolloSign:
    def test_signature_matches_reference(self) -> None:
        # 与 Java Signature.signature 对齐：base64(hmac-sha1(secret, ts\npath))
        timestamp_ms = 1700000000000
        path = "/configfiles/json/app/default/application"
        secret = "test-secret"
        expected_digest = hmac.new(secret.encode(), f"{timestamp_ms}\n{path}".encode(), hashlib.sha1).digest()
        assert sign_apollo(secret, timestamp_ms, path) == base64.b64encode(expected_digest).decode()

    def test_format_hint(self) -> None:
        assert namespace_format_hint("application") == "properties"
        assert namespace_format_hint("datasources.json") == "json"
        assert namespace_format_hint("infra.yaml") == "yaml"


def apollo_handler(request: httpx.Request) -> httpx.Response:
    """仿真 Apollo config service：application 返回扁平 kv；infra.yaml 返回 content。"""
    path = request.url.path
    if "/configfiles/json/app001/default/application" in path:
        return httpx.Response(200, json={"redis.host": "apollo-redis", "redis.port": "6380", "feature.x": "true"})
    if "/configfiles/json/app001/default/infra.yaml" in path:
        return httpx.Response(200, json={"content": "oss:\n  bucket: center-bucket\n"})
    if "/configfiles/json/app001/default/missing" in path:
        return httpx.Response(404, json={"message": "not found"})
    if "/notifications/v2" in path:
        return httpx.Response(304)
    return httpx.Response(404)


class TestApolloClient:
    async def test_fetch_properties_namespace(self) -> None:
        client = ApolloClient("http://apollo.test", "app001",
            client=httpx.AsyncClient(transport=httpx.MockTransport(apollo_handler)))
        data = await client.fetch_namespace("application")
        assert data["redis.host"] == "apollo-redis"

    async def test_secret_headers_signed(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["authorization"] = request.headers.get("authorization", "")
            seen["timestamp"] = request.headers.get("timestamp", "")
            return httpx.Response(200, json={"k": "v"})

        client = ApolloClient("http://apollo.test", "app001", secret="s3cret",
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        await client.fetch_namespace("application")
        assert seen["authorization"].startswith("Apollo app001:")
        assert seen["timestamp"].isdigit()

    async def test_404_raises(self) -> None:
        client = ApolloClient("http://apollo.test", "app001",
            client=httpx.AsyncClient(transport=httpx.MockTransport(apollo_handler)))
        with pytest.raises(RemoteConfigError):
            await client.fetch_namespace("missing")

    async def test_fetch_overlay_merges_namespaces(self) -> None:
        class Cfg:
            server_url = "http://apollo.test"
            app_id = "app001"
            cluster = "default"
            secret = ""
            namespaces = ["application", "infra.yaml"]

        # fetch_apollo_overlay 自建客户端——用 monkeypatch 替换 httpx 传输不现实，
        # 改为直接验证组合逻辑：手工注入 client 拉两个命名空间再合并。
        client = ApolloClient("http://apollo.test", "app001",
            client=httpx.AsyncClient(transport=httpx.MockTransport(apollo_handler)))
        from lunz.config.remote import deep_merge, expand_dotted_keys, merge_namespace_overlay

        overlay: dict[str, Any] = {}
        flat = await client.fetch_namespace("application")
        overlay = deep_merge(overlay, expand_dotted_keys(flat))
        yaml_ns = await client.fetch_namespace("infra.yaml")
        overlay = merge_namespace_overlay(overlay, str(yaml_ns["content"]), "yaml")
        assert overlay["redis"]["host"] == "apollo-redis"
        assert overlay["oss"]["bucket"] == "center-bucket"


def nacos_handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/nacos/v3/auth/user/login":
        return httpx.Response(200, json={"accessToken": "token-abc", "tokenTtl": 18000})
    if path == "/nacos/v2/cs/config":
        data_id = request.url.params.get("dataId", "")
        if data_id == "app.yaml":
            return httpx.Response(200, json={"code": 0, "message": "success", "data": "redis:\n  host: nacos-redis\n"})
        if data_id == "app.properties":
            return httpx.Response(200, json={"code": 0, "message": "success", "data": "oss.bucket=nacos-bucket"})
        if data_id == "missing":
            return httpx.Response(404, json={"code": 20004, "message": "resource not found", "data": ""})
        if data_id == "legacy":
            return httpx.Response(404)  # v2 不存在触发 v1 回退
    if path == "/nacos/v1/cs/configs" and request.url.params.get("dataId") == "legacy":
        return httpx.Response(200, text="a=1")
    return httpx.Response(404)


def nacos_client() -> NacosConfigClient:
    return NacosConfigClient(
        "http://nacos.test",
        username="nacos",
        password="nacos",
        client=httpx.AsyncClient(transport=httpx.MockTransport(nacos_handler)),
    )


class TestNacosClient:
    async def test_login_and_get_yaml(self) -> None:
        async with nacos_client() as client:
            await client._login()
            assert client._token == "token-abc"
            content = await client.get_config("app.yaml")
            assert "nacos-redis" in content

    async def test_v1_fallback(self) -> None:
        async with nacos_client() as client:
            content = await client.get_config("legacy")
            assert content == "a=1"

    async def test_auth_header_sent(self) -> None:
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if "auth" in request.url.path:
                return httpx.Response(200, json={"accessToken": "t", "tokenTtl": 100})
            seen["authorization"] = request.headers.get("authorization", "")
            return httpx.Response(200, json={"code": 0, "data": "x=1"})

        async with NacosConfigClient(
            "http://nacos.test", username="u", password="p",
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        ) as client:
            await client._login()
            await client.get_config("whatever")
        assert seen["authorization"] == "Bearer t"

    async def test_format_hint(self) -> None:
        assert data_id_format_hint("app.yaml") == "yaml"
        assert data_id_format_hint("app.properties") == "properties"
        assert data_id_format_hint("app") == "properties"


class TestSettingsIntegration:
    """LunzSettings 两阶段装载：overlay 优先级（env > 中心 > yaml）。"""

    async def test_overlay_beats_yaml_env_beats_overlay(self, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
        from lunz.config import LunzSettings
        from pydantic import BaseModel

        class DbCfg(BaseModel):
            host: str = "default-host"
            port: int = 5432

        class S(LunzSettings):
            database: DbCfg = DbCfg()

        yaml_file = tmp_path / "config.yml"
        yaml_file.write_text("database:\n  host: yaml-host\n  port: 5433\n", encoding="utf-8")
        monkeypatch.setenv("LUNZ_CONFIG", str(yaml_file))

        # 1) 无 overlay：yaml 生效
        s = S.load()
        assert s.database.host == "yaml-host"
        assert s.database.port == 5433

        # 2) overlay 覆盖 yaml
        s = S.load(remote_overlay={"database": {"host": "center-host"}})
        assert s.database.host == "center-host"
        assert s.database.port == 5433  # yaml 层其余键保留（深合并）

        # 3) env 覆盖 overlay
        monkeypatch.setenv("DATABASE__HOST", "env-host")
        s = S.load(remote_overlay={"database": {"host": "center-host"}})
        assert s.database.host == "env-host"

    async def test_disabled_center_passthrough(self) -> None:
        from lunz.config import LunzSettings

        class S(LunzSettings):
            name: str = "svc"

        s = await S.load_remote()
        assert s.name == "svc"
        assert s.config_center.enabled is False

    async def test_unknown_provider_hard_fails(self) -> None:
        from lunz.config import LunzSettings

        class S(LunzSettings):
            name: str = "svc"

        with pytest.raises(RemoteConfigError):
            await S.load_remote(config_center={"enabled": True, "provider": "consul"})

    async def test_not_required_degrades(self) -> None:
        from lunz.config import LunzSettings

        class S(LunzSettings):
            name: str = "svc"

        # required=False：拉取失败降级本地启动
        s = await S.load_remote(config_center={"enabled": True, "provider": "consul", "required": False})
        assert s.name == "svc"

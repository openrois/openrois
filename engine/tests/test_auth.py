"""Authentication at the upgrade and allow lists per identity (OpenRoIS extension)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from openrois.interfaces.common import ComponentStatus
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from openrois.engine import Engine, WsClient, WsServer
from openrois.engine.auth import (
    AllowList,
    AuthFile,
    RedactCredentials,
    Request,
    TrustedHeader,
    hash_token,
)
from tests._support import (
    CHILD_TIMEOUT,
    Microphone,
    Navigation,
    PersonDetection,
    RpcClient,
    wait_until,
)

OPERATOR, OBSERVER, ADAPTER = "ort_operator", "ort_observer", "ort_adapter"
LOWER = "ort_lower"

AUTH = {
    "clients": [
        {"name": "operator", "token_sha256": hash_token(OPERATOR),
         "allow": {"see": ["*"], "bind": ["robot/*"]}},
        {"name": "observer", "token_sha256": hash_token(OBSERVER),
         "allow": {"see": ["robot/person_detection"], "bind": []}},
    ],
    "adapters": [
        {"name": "robot", "token_sha256": hash_token(ADAPTER),
         "engine_ids": ["robot", "empty", "other"]},
        {"name": "lower", "token_sha256": hash_token(LOWER)},
    ],
}


class Secured:
    def __init__(
        self,
        engine: Engine,
        server: WsServer,
        adapter: asyncio.Task[None],
        navigation: Navigation,
    ) -> None:
        self.engine, self.server, self.adapter = engine, server, adapter
        self.navigation = navigation

    @property
    def url(self) -> str:
        return f"ws://127.0.0.1:{self.server.port}"


@pytest.fixture
async def secured() -> AsyncIterator[Secured]:
    engine = Engine("gateway")
    server = WsServer(
        engine,
        child_timeout=CHILD_TIMEOUT,
        authenticator=AuthFile.model_validate(AUTH).authenticator(),
    )
    await engine.start()
    await server.start("127.0.0.1", 0)
    robot = Engine("robot")
    navigation = Navigation()
    robot.add_component("navigation", navigation)
    robot.add_component("person_detection", PersonDetection())
    task = asyncio.create_task(WsClient(robot, f"ws://127.0.0.1:{server.port}",
                                        token=ADAPTER).run_async())
    await wait_until(lambda: "robot" in engine.child_engine_ids())
    try:
        yield Secured(engine, server, task, navigation)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await server.stop()
        await engine.stop()


async def _client(url: str, token: str) -> RpcClient:
    client = RpcClient(await connect(url, additional_headers={"Authorization": f"Bearer {token}"}))
    assert (await client.call("rois.system.connect"))["return_code"] == "OK"
    return client


async def test_an_unauthenticated_client_gets_401(secured: Secured) -> None:
    with pytest.raises(InvalidStatus) as caught:
        await connect(secured.url)
    assert caught.value.response.status_code == 401


async def test_a_wrong_token_gets_401(secured: Secured) -> None:
    with pytest.raises(InvalidStatus) as caught:
        await connect(secured.url, additional_headers={"Authorization": "Bearer nope"})
    assert caught.value.response.status_code == 401


async def test_a_client_token_cannot_register_an_adapter(secured: Secured) -> None:
    with pytest.raises(InvalidStatus) as caught:
        await connect(secured.url + "/adapter",
                      additional_headers={"Authorization": f"Bearer {OPERATOR}"})
    assert caught.value.response.status_code == 403


async def test_an_adapter_token_cannot_act_as_a_client(secured: Secured) -> None:
    with pytest.raises(InvalidStatus) as caught:
        await connect(secured.url, additional_headers={"Authorization": f"Bearer {ADAPTER}"})
    assert caught.value.response.status_code == 403


async def test_the_token_query_parameter_works_for_browsers(secured: Secured) -> None:
    client = RpcClient(await connect(f"{secured.url}/?token={OBSERVER}"))
    assert (await client.call("rois.system.connect"))["return_code"] == "OK"
    await client.close()


async def test_each_identity_sees_its_own_components(secured: Secured) -> None:
    operator = await _client(secured.url, OPERATOR)
    observer = await _client(secured.url, OBSERVER)
    seen_by_operator = (await operator.call("rois.command.search", condition=""))
    seen_by_observer = (await observer.call("rois.command.search", condition=""))
    assert sorted(seen_by_operator["component_ref_list"]) == [
        "robot/navigation", "robot/person_detection"]
    assert seen_by_observer["component_ref_list"] == ["robot/person_detection"]
    profile = await observer.call("rois.system.get_profile", condition="")
    assert list(profile["component_profiles"]) == ["robot/person_detection"]
    [sub] = profile["profile"]["sub_profiles"]
    assert sub["component_ids"] == ["robot/person_detection"]
    await operator.close()
    await observer.close()


async def test_operator_binds_and_observer_cannot(secured: Secured) -> None:
    operator = await _client(secured.url, OPERATOR)
    observer = await _client(secured.url, OBSERVER)
    assert (await operator.call("rois.command.bind", component_ref="robot/navigation")
            )["return_code"] == "OK"
    # Unseen: answered as if it did not exist.
    assert (await observer.call("rois.command.bind", component_ref="robot/navigation")
            )["return_code"] == "UNSUPPORTED"
    # Seen, not bindable.
    assert (await observer.call("rois.command.bind", component_ref="robot/person_detection")
            )["return_code"] == "ERROR"
    assert (await observer.call("rois.command.bind_any", condition="")
            )["return_code"] == "ERROR"
    await operator.close()
    await observer.close()


def _notified(client: RpcClient, method: str) -> list[dict[str, Any]]:
    return [m["params"] for m in client.messages if m.get("method") == method]


async def test_an_unseen_component_answers_like_a_missing_one(secured: Secured) -> None:
    observer = await _client(secured.url, OBSERVER)
    for ref in ("robot/navigation", "robot/nope"):
        calls: list[tuple[str, dict[str, Any]]] = [
            ("rois.command.get_parameter", {"component_ref": ref}),
            ("rois.command.set_parameter", {"component_ref": ref, "parameters": []}),
            ("rois.command.release", {"component_ref": ref}),
            ("rois.command.execute", {"command_unit_list": [
                {"component_ref": ref, "command_type": "start"}]}),
        ]
        for method, params in calls:
            reply = await observer.call(method, **params)
            assert reply["return_code"] == "UNSUPPORTED", (method, ref)
    # Seen but not bound: the Command interface needs a bind.
    reply = await observer.call("rois.command.get_parameter",
                                component_ref="robot/person_detection")
    assert reply["return_code"] == "ERROR"
    await observer.close()


async def test_ids_of_unseen_components_answer_like_unknown_ones(secured: Secured) -> None:
    operator = await _client(secured.url, OPERATOR)
    observer = await _client(secured.url, OBSERVER)
    nav = "robot/navigation"
    assert (await operator.call("rois.command.bind", component_ref=nav))["return_code"] == "OK"
    subscribed = await operator.call("rois.event.subscribe", event_type="reached_target",
                                     condition="")
    assert subscribed["return_code"] == "OK"
    started = await operator.call("rois.command.execute", command_unit_list=[
        {"component_ref": nav, "command_type": "start"},
    ])
    assert started["return_code"] == "OK"
    command_id = started["command_unit_list"][0]["command_id"]
    secured.navigation.arrive.set()
    secured.navigation.raise_status(ComponentStatus.WARNING, "The battery is low.")
    await wait_until(lambda: any(m.get("id") is None and
                                 m.get("method") == "rois.command.completed"
                                 for m in operator.messages))
    await wait_until(lambda: bool(_notified(operator, "rois.event.notify_event"))
                     and bool(_notified(operator, "rois.system.notify_error")))
    [event] = _notified(operator, "rois.event.notify_event")
    [error] = _notified(operator, "rois.system.notify_error")
    for method, params in [
        ("rois.command.get_command_result", {"command_id": command_id}),
        ("rois.event.get_event_detail", {"event_id": event["event_id"]}),
        ("rois.system.get_error_detail", {"error_id": error["error_id"]}),
    ]:
        assert (await operator.call(method, condition="", **params))["return_code"] == "OK"
        assert (await observer.call(method, condition="", **params)
                )["return_code"] == "BAD_PARAMETER", method
    await operator.close()
    await observer.close()


def test_allow_list_patterns() -> None:
    allow = AllowList(see=("kachaka/*", "reachy/speech"), bind=("kachaka/navigation",))
    assert allow.can_see("kachaka/anything")
    assert not allow.can_see("reachy/camera")
    assert allow.can_bind("kachaka/navigation")
    assert not allow.can_bind("reachy/speech")


def test_trusted_header_believes_only_the_proxy() -> None:
    auth = AuthFile.model_validate({
        "trusted_header": {
            "header": "X-Forwarded-User",
            "proxies": ["10.0.0.0/8"],
            "users": [{"name": "alice", "allow": {"see": ["*"], "bind": ["*"]}}],
        }
    })
    assert auth.trusted_header is not None
    header = TrustedHeader(auth.trusted_header)

    def ask(address: str, user: str) -> str | None:
        found = header.authenticate(
            Request("/", {"x-forwarded-user": user}, address, {}))
        return found.name if found else None

    assert ask("10.1.2.3", "alice") == "alice"
    assert ask("192.168.1.5", "alice") is None
    assert ask("10.1.2.3", "mallory") is None


def test_auth_file_round_trip(tmp_path: Path) -> None:
    import yaml

    path = tmp_path / "auth.yaml"
    path.write_text(yaml.safe_dump(AUTH))
    assert len(AuthFile.load(path).clients) == 2


async def test_an_unchanged_adapter_takes_its_token_from_the_environment(
    secured: Secured, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROIS_ADAPTER_GATEWAY_TOKEN", ADAPTER)
    other = Engine("other")
    other.add_component("navigation", Navigation())
    task = asyncio.create_task(WsClient(other, secured.url).run_async())
    try:
        await wait_until(lambda: "other" in secured.engine.child_engine_ids())
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_each_sign_in_is_logged_by_name_without_the_token(
    secured: Secured, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="openrois.engine.ws_server"):
        observer = await _client(secured.url, OBSERVER)
        await observer.close()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "Client observer authenticated" in text
    assert OBSERVER not in text


async def test_an_engine_with_no_components_stays_in_the_profile(secured: Secured) -> None:
    empty = asyncio.create_task(
        WsClient(Engine("empty"), secured.url, token=ADAPTER).run_async()
    )
    try:
        await wait_until(lambda: "empty" in secured.engine.child_engine_ids())
        for token, engines in [(OPERATOR, ["empty", "robot"]), (OBSERVER, ["empty", "robot"])]:
            client = await _client(secured.url, token)
            profile = await client.call("rois.system.get_profile", condition="")
            codes = sorted(p["identifier"]["code"] for p in profile["profile"]["sub_profiles"])
            assert codes == engines
            await client.close()
    finally:
        empty.cancel()
        await asyncio.gather(empty, return_exceptions=True)


async def test_an_engine_whose_components_are_all_hidden_leaves_the_profile(
    secured: Secured,
) -> None:
    other = Engine("other")
    other.add_component("navigation", Navigation())
    task = asyncio.create_task(WsClient(other, secured.url, token=ADAPTER).run_async())
    try:
        await wait_until(lambda: "other" in secured.engine.child_engine_ids())
        observer = await _client(secured.url, OBSERVER)
        profile = await observer.call("rois.system.get_profile", condition="")
        assert [p["identifier"]["code"] for p in profile["profile"]["sub_profiles"]] == ["robot"]
        await observer.close()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_no_token_reaches_the_debug_logs(
    secured: Secured, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        header = await _client(secured.url, OPERATOR)
        await header.close()
        query = RpcClient(await connect(f"{secured.url}/?token={OBSERVER}"))
        await query.close()
        other = Engine("other")
        adapter = asyncio.create_task(WsClient(other, secured.url, token=ADAPTER).run_async())
        await wait_until(lambda: "other" in secured.engine.child_engine_ids())
        adapter.cancel()
        await asyncio.gather(adapter, return_exceptions=True)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "authorization: redacted" in text.lower()
    assert "token=REDACTED" in text
    for token in (OPERATOR, OBSERVER, ADAPTER):
        assert token not in text


def test_the_filter_redacts_query_tokens_and_authorization_headers() -> None:
    record = logging.LogRecord(
        "websockets.server", logging.DEBUG, __file__, 1, "< GET %s HTTP/1.1",
        ("/?a=1&token=ort_secret&b=2",), None,
    )
    assert RedactCredentials().filter(record)
    assert record.getMessage() == "< GET /?a=1&token=REDACTED&b=2 HTTP/1.1"
    header = logging.LogRecord(
        "websockets.client", logging.DEBUG, __file__, 1, "> %s: %s",
        ("Authorization", "Bearer ort_secret"), None,
    )
    RedactCredentials().filter(header)
    assert header.getMessage() == "> Authorization: REDACTED"



async def test_an_adapter_may_serve_only_its_engine_ids(
    secured: Secured, caplog: pytest.LogCaptureFixture
) -> None:
    intruder = Engine("intruder")
    task = asyncio.create_task(WsClient(intruder, secured.url, token=LOWER).run_async())
    try:
        with caplog.at_level(logging.WARNING, logger="openrois.engine.ws_server"):
            await wait_until(lambda: "may not serve engine id intruder" in caplog.text)
        assert "intruder" not in secured.engine.child_engine_ids()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_a_profile_change_to_an_engine_id_outside_the_list_is_refused(
    secured: Secured,
) -> None:
    lower = Engine("lower")
    lower_server = WsServer(lower, child_timeout=CHILD_TIMEOUT)
    await lower.start()
    await lower_server.start("127.0.0.1", 0)
    up = asyncio.create_task(WsClient(lower, secured.url, token=LOWER).run_async())
    sub: asyncio.Task[None] | None = None
    try:
        await wait_until(lambda: "lower" in secured.engine.child_engine_ids())
        below = Engine("below")
        sub = asyncio.create_task(
            WsClient(below, f"ws://127.0.0.1:{lower_server.port}").run_async()
        )
        await wait_until(lambda: "below" in lower.child_engine_ids())
        # The changed profile names an engine id outside the adapter's list, so the
        # gateway closes the connection and the child engine leaves.
        await wait_until(lambda: "lower" not in secured.engine.child_engine_ids())
    finally:
        for task in (up, sub):
            if task is not None:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await lower_server.stop()
        await lower.stop()


def test_an_adapter_entry_defaults_to_its_name() -> None:
    auth = AuthFile.model_validate(
        {"adapters": [{"name": "kachaka", "token_sha256": hash_token("ort_k")}]}
    )
    identity = auth.authenticator().authenticate(
        Request(path="/adapter", headers={"authorization": "Bearer ort_k"},
                remote_address="127.0.0.1", query={})
    )
    assert identity is not None and identity.kind == "adapter"
    assert identity.may_serve("kachaka") and not identity.may_serve("kachaka2")


async def test_an_error_of_a_hidden_engine_reaches_no_one_who_cannot_see_it(
    secured: Secured,
) -> None:
    other = Engine("other")
    other.add_component("navigation", Navigation())
    task = asyncio.create_task(WsClient(other, secured.url, token=ADAPTER).run_async())
    try:
        await wait_until(lambda: "other" in secured.engine.child_engine_ids())
        observer = await _client(secured.url, OBSERVER)
        operator = await _client(secured.url, OPERATOR)
        other.raise_status(ComponentStatus.ERROR, "The lab door sensor is broken.")
        await wait_until(lambda: bool(_notified(operator, "rois.system.notify_error")))
        [error] = _notified(operator, "rois.system.notify_error")
        assert error["error_id"].startswith("other/")
        await asyncio.sleep(0.05)
        assert _notified(observer, "rois.system.notify_error") == []
        assert (await observer.call("rois.system.get_error_detail", condition="",
                                    error_id=error["error_id"]))["return_code"] == "BAD_PARAMETER"
        assert (await operator.call("rois.system.get_error_detail", condition="",
                                    error_id=error["error_id"]))["return_code"] == "OK"
        await observer.close()
        await operator.close()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_a_hidden_component_leaves_no_trace_in_a_query_condition(
    secured: Secured,
) -> None:
    other = Engine("other")
    other.add_component("microphone", Microphone())
    task = asyncio.create_task(WsClient(other, secured.url, token=ADAPTER).run_async())
    try:
        await wait_until(lambda: "other" in secured.engine.child_engine_ids())
        observer = await _client(secured.url, OBSERVER)
        reply = await observer.call(
            "rois.query.query", query_type="get_stream_status", condition="stream_id = 'a1'"
        )
        # The same answer as without the microphone: stream_id is no argument it can see.
        assert reply["return_code"] == "BAD_PARAMETER"
        await observer.close()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_a_hidden_engine_with_an_empty_engine_below_leaves_the_profile() -> None:
    from openrois.interfaces import HRIEngineProfileType, RoISIdentifierType

    from openrois.engine.engine import _hide

    def engine(code: str, refs: list[str], subs: list[HRIEngineProfileType]
               ) -> HRIEngineProfileType:
        return HRIEngineProfileType(
            identifier=RoISIdentifierType(authority="OpenRoIS", code=code),
            component_ids=refs, sub_profiles=subs,
        )

    allow = AllowList(see=("robot/*",), bind=())
    kachaka = engine("kachaka", ["kachaka/navigation"], [engine("x", [], [])])
    assert _hide(kachaka, allow) is None
    assert _hide(engine("empty", [], []), allow) is not None


async def test_a_handshake_that_fails_after_authentication_leaves_nothing_behind(
    secured: Secured,
) -> None:
    for _ in range(3):
        reader, writer = await asyncio.open_connection("127.0.0.1", secured.server.port)
        writer.write(f"GET / HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {OPERATOR}\r\n\r\n"
                     .encode())
        await writer.drain()
        await reader.read()
        writer.close()
    await wait_until(lambda: len(secured.server._identities) == 0)


def test_the_trusted_header_is_refused_when_sent_twice_and_ipv4_mapped_proxies_pass() -> None:
    auth = AuthFile.model_validate({"trusted_header": {
        "header": "X-Forwarded-User", "proxies": ["127.0.0.1"],
        "users": [{"name": "alice", "allow": {"see": ["*"], "bind": []}}]}})
    header = auth.authenticator()

    def request(user: str, address: str) -> Request:
        return Request(path="/", headers={"x-forwarded-user": user},
                       remote_address=address, query={})

    assert header.authenticate(request("alice", "::ffff:127.0.0.1")) is not None
    assert header.authenticate(request("alice, mallory", "127.0.0.1")) is None


def test_the_filter_redacts_a_percent_escaped_token_name() -> None:
    record = logging.LogRecord("websockets.server", logging.DEBUG, __file__, 1,
                               "< GET /?%74oken=ort_secret HTTP/1.1", None, None)
    RedactCredentials().filter(record)
    assert "ort_secret" not in record.getMessage()


@pytest.mark.parametrize("authenticated", [False, True])
async def test_the_origin_of_a_browser_page_is_checked_before_anything_else(
    authenticated: bool, caplog: pytest.LogCaptureFixture
) -> None:
    from openrois.engine.auth import LOCAL_ORIGINS

    engine = Engine("gateway")
    server = WsServer(
        engine,
        authenticator=AuthFile.model_validate(AUTH).authenticator() if authenticated else None,
        allowed_origins=[*LOCAL_ORIGINS, "https://robots.example.org"],
    )
    await engine.start()
    await server.start("127.0.0.1", 0)
    url = f"ws://127.0.0.1:{server.port}"
    headers = {"Authorization": f"Bearer {OPERATOR}"} if authenticated else {}
    try:
        for origin in (None, "http://localhost:5179", "https://robots.example.org"):
            extra = {} if origin is None else {"Origin": origin}
            connection = await connect(url, additional_headers={**headers, **extra})
            await connection.close()
        with caplog.at_level(logging.WARNING, logger="openrois.engine.ws_server"):
            for origin, path in [("https://evil.example", "/"), ("null", "/"),
                                 ("http://localhost.evil.example", "/"),
                                 ("https://evil.example", "/adapter")]:
                with pytest.raises(InvalidStatus) as caught:
                    await connect(url + path, additional_headers={**headers, "Origin": origin})
                assert caught.value.response.status_code == 403
                assert b"Origin not allowed" in caught.value.response.body
        assert "origin 'https://evil.example'" in caplog.text
        assert OPERATOR not in caplog.text
    finally:
        await server.stop()
        await engine.stop()


def test_origin_patterns() -> None:
    from openrois.engine.auth import LOCAL_ORIGINS, origin_allowed

    for origin in ("http://localhost", "http://localhost:8080", "HTTP://LOCALHOST:5179",
                   "https://127.0.0.1:443", "http://[::1]:8080"):
        assert origin_allowed(origin, LOCAL_ORIGINS), origin
    for origin in ("null", "http://localhost.evil.example", "http://localhost:80.evil.example",
                   "https://evil.example", "file://"):
        assert not origin_allowed(origin, LOCAL_ORIGINS), origin
    assert origin_allowed("null", ["*"])
    assert origin_allowed("https://robots.example.org", ["https://robots.example.org"])
    assert not origin_allowed("https://robots.example.org:8443", ["https://robots.example.org"])

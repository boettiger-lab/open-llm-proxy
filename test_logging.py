"""Tests for credential scrubbing and capture-mode logging in llm_proxy.

Run: python -m pytest test_logging.py   (or: python test_logging.py)

The credential-leak fixtures below mirror real values observed in the log
bucket (issue #24): the geo-agent `query` MCP tool passes s3_key/s3_secret in
tool-call arguments, which previously reached the logs verbatim.
"""
import importlib
import json
import os

import llm_proxy


def _reload(**env):
    """Reload llm_proxy with the given env so module-level config is recomputed.

    The test PROXY_KEY stands in for a caller on a test-only tier that may
    call any model: the shipped config puts the shared key on the public tier
    (see test_shipped_shared_key_is_public), and most handler tests exercise
    paid-provider paths with models no shipped tier offers."""
    for k, v in env.items():
        os.environ[k] = v
    p = importlib.reload(llm_proxy)
    p.TIERS["test-any"] = {"default_model": None, "models": ("*",), "auto": (),
                           "provider_overrides": {}}
    p.PRIMARY_KEY_TIER = "test-any"
    return p


def test_compute_valid_keys_multi_and_backward_compat():
    """Multi-key auth (#): PROXY_KEY plus comma-separated PROXY_KEYS_EXTRA are all
    accepted; blanks dropped; single-key setup is unchanged."""
    f = llm_proxy.compute_valid_keys
    # backward compatible: no extras -> exactly the primary
    assert f("prod", "") == frozenset({"prod"})
    assert f("prod", None) == frozenset({"prod"})
    # extras accepted alongside the primary
    assert f("prod", "eval1,eval2") == frozenset({"prod", "eval1", "eval2"})
    # whitespace and empty entries are dropped (no accidental "" accept-all)
    assert f("prod", " eval1 , , eval2 ,") == frozenset({"prod", "eval1", "eval2"})
    assert "" not in f("prod", ",, ,")
    # a random key is NOT in the set (the property the auth check relies on)
    assert "attacker" not in f("prod", "eval1")


def test_scrub_redacts_tool_call_arguments():
    p = importlib.reload(llm_proxy)
    args = json.dumps({
        "sql": "SELECT * FROM read_parquet('s3://x/y.parquet')",
        "s3_key": "NRQCS0986HNYNB0HFC50",
        "s3_secret": "7cGPYdNwp24S_IyUks8HVHydA5rwMu89UjEFQ_Am",
        "s3_endpoint": "minio.example.org",
    })
    scrubbed = json.loads(p._scrub(args, _key="arguments"))
    assert scrubbed["s3_key"] == "[REDACTED]"
    assert scrubbed["s3_secret"] == "[REDACTED]"
    assert scrubbed["s3_endpoint"] == "minio.example.org"   # not a secret
    assert scrubbed["sql"].startswith("SELECT")             # query preserved


def test_scrub_text_handles_embedded_and_escaped_secrets():
    p = importlib.reload(llm_proxy)
    raw = r'... \"s3_secret\": \"7cGPYdNwp24S_IyUks8HVHydA5rwMu89UjEFQ_Am\", ...'
    out = p._scrub_text(raw)
    assert "7cGPYdNwp24S" not in out
    assert "[REDACTED]" in out

    duck = "CREATE SECRET s (TYPE S3, KEY_ID 'AKIA123', SECRET 'topsecretvalue')"
    out2 = p._scrub_text(duck)
    assert "AKIA123" not in out2 and "topsecretvalue" not in out2

    auth = "Authorization: Bearer sk-ant-abc123XYZ"
    assert "sk-ant-abc123XYZ" not in p._scrub_text(auth)


def test_scrub_is_recursive_over_messages():
    p = importlib.reload(llm_proxy)
    msg = {"role": "tool", "content": json.dumps({"api_key": "leakme", "ok": 1})}
    scrubbed = p._scrub(msg)
    assert "leakme" not in json.dumps(scrubbed)


def test_response_content_not_truncated_and_scrubbed():
    p = _reload(LOG_CONTENT_MAX="0")
    p._log_buffer.clear()
    long_content = "x" * 5000 + " s3_secret: 7cGPYdNwp24S_IyUks8HVHydA5rwMu89"
    resp = {"choices": [{"message": {"content": long_content}}]}
    p.log_response("nrp", "qwen3", resp, 10, request_id="abc")
    entry = p._log_buffer[-1]
    assert len(entry["content"]) >= 5000          # not clipped to 200
    assert "7cGPYdNwp24S" not in entry["content"]  # secret scrubbed
    assert len(entry["content_preview"]) <= 200    # preview still capped


def test_upstream_provider_logged_when_present():
    # OpenRouter names the provider that served the call; NRP/nimbus don't.
    p = _reload(LOG_CONTENT_MAX="0")
    p._log_buffer.clear()
    resp = {"provider": "DeepInfra", "choices": [{"message": {"content": "hi"}}]}
    p.log_response("openrouter", "xiaomi/mimo-v2.6-pro", resp, 10, request_id="abc")
    assert p._log_buffer[-1]["upstream_provider"] == "DeepInfra"
    p.log_response("nrp", "qwen3", {"choices": [{"message": {"content": "hi"}}]}, 10, request_id="def")
    assert "upstream_provider" not in p._log_buffer[-1]


def test_reasoning_field_fallback_for_nimbus():
    # #66: NRP emits `reasoning_content`; the nimbus vLLM endpoint emits `reasoning`.
    # Both must set has_reasoning_content and land in the reasoning_content column.
    p = _reload(LOG_CONTENT_MAX="0")
    # nimbus-style: trace under `reasoning`, no `reasoning_content`
    p._log_buffer.clear()
    p.log_response("nimbus", "qwen",
                   {"choices": [{"message": {"content": "answer", "reasoning": "R" * 300}}]},
                   10, request_id="n1")
    e = p._log_buffer[-1]
    assert e["has_reasoning_content"] is True
    assert e["reasoning_content"].startswith("R")
    # NRP-style still works, and reasoning_content wins if both are present
    p._log_buffer.clear()
    p.log_response("nrp", "qwen3",
                   {"choices": [{"message": {"content": "answer",
                                             "reasoning_content": "PREFERRED", "reasoning": "IGNORED"}}]},
                   10, request_id="r1")
    e = p._log_buffer[-1]
    assert e["has_reasoning_content"] is True
    assert e["reasoning_content"] == "PREFERRED"
    # No reasoning at all → flag false
    p._log_buffer.clear()
    p.log_response("nimbus", "qwen",
                   {"choices": [{"message": {"content": "answer"}}]}, 10, request_id="p1")
    assert p._log_buffer[-1]["has_reasoning_content"] is False


def test_reasoning_capped_independently_of_content():
    # Middle ground: full final answer + full tool calls, but bounded reasoning.
    p = _reload(LOG_CONTENT_MAX="0", LOG_REASONING_MAX="100")
    p._log_buffer.clear()
    resp = {"choices": [{"message": {
        "content": "F" * 5000,
        "reasoning_content": "R" * 5000,
        "tool_calls": [{"function": {"name": "query", "arguments": '{"sql":"' + "S" * 5000 + '"}'}}],
    }}]}
    p.log_response("nrp", "qwen3", resp, 10, request_id="abc")
    entry = p._log_buffer[-1]
    assert len(entry["content"]) >= 5000              # final answer kept in full
    assert len(entry["reasoning_content"]) == 100     # reasoning trace bounded
    assert len(entry["reasoning_content_preview"]) <= 200
    assert len(entry["tool_calls"][0]["arguments"]) >= 5000   # tool call NOT capped


def test_summary_mode_omits_messages():
    p = _reload(LOG_CAPTURE_MODE="summary")
    p._log_buffer.clear()
    p.log_request("nrp", "qwen3", [{"role": "user", "content": "hi"}], request_id="r1")
    assert "messages" not in p._log_buffer[-1]


def test_user_message_this_turn_is_latest_not_opener():
    # #89: session_id persists across a whole browsing day, so `user_question`
    # (the FIRST user message) is only the session opener. `user_message_this_turn`
    # must carry the LAST user message so distinct mid-session requests are
    # countable and the actual triggering prompt is recoverable.
    p = _reload(LOG_CAPTURE_MODE="summary")
    p._log_buffer.clear()
    msgs = [
        {"role": "user", "content": "show 3d hex of US vulnerable carbon"},  # opener
        {"role": "assistant", "content": "..."},
        {"role": "tool", "tool_call_id": "t1", "content": "result"},
        {"role": "assistant", "content": "..."},
        {"role": "user", "content": "now re-render on a log scale"},         # this turn
    ]
    p.log_request("nrp", "qwen3", msgs, request_id="r1")
    entry = p._log_buffer[-1]
    assert entry["user_question"] == "show 3d hex of US vulnerable carbon"
    assert entry["user_message_this_turn"] == "now re-render on a log scale"


def test_user_message_this_turn_equals_opener_on_first_turn():
    # On a single-message first turn the two fields coincide (no regression for
    # the common one-shot case).
    p = _reload(LOG_CAPTURE_MODE="summary")
    p._log_buffer.clear()
    p.log_request("nrp", "qwen3", [{"role": "user", "content": "hi"}], request_id="r1")
    entry = p._log_buffer[-1]
    assert entry["user_question"] == "hi"
    assert entry["user_message_this_turn"] == "hi"


def test_request_logs_requested_enable_thinking():
    # #64: the requested thinking mode must be logged so it can be told apart from
    # observed reasoning after the fact. None (not sent) / True / False all round-trip,
    # and None serializes to JSON null rather than being dropped.
    p = _reload(LOG_CAPTURE_MODE="summary")
    for req_id, requested in (("r-none", None), ("r-on", True), ("r-off", False)):
        p._log_buffer.clear()
        p.log_request("nrp", "qwen3", [{"role": "user", "content": "hi"}],
                      request_id=req_id, enable_thinking=requested)
        entry = p._log_buffer[-1]
        assert entry["enable_thinking"] is requested
        # must survive JSON serialization as an explicit value (null, not absent)
        assert json.loads(json.dumps(entry))["enable_thinking"] == requested


def test_request_enable_thinking_defaults_to_none():
    # Callers that don't pass the flag (e.g. non-thinking clients) log null.
    p = _reload(LOG_CAPTURE_MODE="summary")
    p._log_buffer.clear()
    p.log_request("nrp", "qwen3", [{"role": "user", "content": "hi"}], request_id="r1")
    assert p._log_buffer[-1]["enable_thinking"] is None


def test_full_mode_captures_and_dedups_system_prompt():
    p = _reload(LOG_CAPTURE_MODE="full")
    p._log_buffer.clear()
    p._seen_system_hashes.clear()
    big_system = "You are a geo agent. " * 2000
    msgs = [
        {"role": "system", "content": big_system},
        {"role": "user", "content": "How many acres?"},
        {"role": "tool", "content": json.dumps({"s3_secret": "leakme123"})},
    ]
    p.log_request("nrp", "qwen3", msgs, request_id="r1")

    sysprompt_entries = [e for e in p._log_buffer if e["type"] == "system_prompt"]
    assert len(sysprompt_entries) == 1                     # logged once, in full
    req = [e for e in p._log_buffer if e["type"] == "request"][-1]
    sys_ref = req["messages"][0]
    assert sys_ref["_dedup"] is True and "content" not in sys_ref
    assert sys_ref["system_sha256"] == sysprompt_entries[0]["system_sha256"]
    assert "leakme123" not in json.dumps(req["messages"])  # tool args scrubbed

    # Second turn with same system prompt must NOT re-log the body.
    p.log_request("nrp", "qwen3", msgs, request_id="r2")
    assert len([e for e in p._log_buffer if e["type"] == "system_prompt"]) == 1


def test_stdout_compacted_while_s3_record_stays_full(capsys=None):
    # #2: kubectl/stdout must stay readable; full fidelity goes to the S3 buffer.
    p = _reload(LOG_CAPTURE_MODE="full")
    p._S3_ENABLED = True            # pretend S3 is the durable sink
    p._log_buffer.clear()
    p._seen_system_hashes.clear()
    import io
    from contextlib import redirect_stdout
    msgs = [
        {"role": "system", "content": "SYS " * 5000},
        {"role": "user", "content": "Q " * 3000},
    ]
    buf = io.StringIO()
    with redirect_stdout(buf):
        p.log_request("nrp", "qwen3", msgs, request_id="r1")
    printed = buf.getvalue()
    # stdout line is small and omits the full messages array...
    req_line = [l for l in printed.splitlines() if l.startswith("📥 REQUEST")][0]
    assert '"messages"' not in req_line
    assert len(req_line) < 2000
    # ...but the buffered record (-> S3) keeps the full messages array.
    req = [e for e in p._log_buffer if e["type"] == "request"][-1]
    assert "messages" in req and len(req["messages"]) == 2


def test_stdout_carries_no_chat_text():
    """#269: pod logs show metadata only; the S3 record keeps every field."""
    import io
    from contextlib import redirect_stdout
    p = _reload(LOG_CAPTURE_MODE="full")
    p._S3_ENABLED = True
    p._log_buffer.clear()
    msgs = [{"role": "system", "content": "SECRET system"},
            {"role": "user", "content": "SECRET question"},
            {"role": "assistant", "content": "", "tool_calls": []},
            {"role": "tool", "tool_call_id": "c1", "content": "SECRET result"}]
    answer = {"choices": [{"message": {
        "content": "SECRET answer", "reasoning_content": "SECRET thought",
        "tool_calls": [{"function": {"name": "query", "arguments": '{"sql": "SECRET sql"}'}}]}}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3}}
    refused = {"provider": "nrp", "model": "m", "status": 400, "error": "SECRET body", "latency_ms": 1}
    down = {"provider": "nrp", "model": "m", "status": None, "error": "ConnectError: down", "latency_ms": 1}
    buf = io.StringIO()
    with redirect_stdout(buf):
        p.log_request("nrp", "qwen3", msgs, request_id="r1", key_name="tpl", user="u-hash", client_ip="ip-hash")
        p.log_response("nrp", "qwen3", answer, 10, request_id="r1", key_name="tpl",
                       fallback_from=refused, fallback_attempts=[refused, down])
        p.log_response("nrp", "qwen3", {}, 10, request_id="r2",
                       error="Provider returned 400: cannot parse 'SECRET question'")
    out = buf.getvalue()
    assert "SECRET" not in out and "u-hash" not in out and "ip-hash" not in out, out
    for kept in ('"key_name": "tpl"', '"prompt_tokens": 7', '"has_tool_calls": true',
                 '"error": "Provider returned 400"', '"status": 400', "ConnectError: down"):
        assert kept in out, kept
    full = json.dumps([e for e in p._log_buffer])
    for text in ("question", "result", "answer", "thought", "sql", "body"):
        assert f"SECRET {text}" in full, text
    assert set(p._stdout_view({"new_field": "x", "type": "request"})) == {"type"}


def test_stdout_full_when_s3_disabled():
    p = _reload(LOG_CAPTURE_MODE="summary")
    p._S3_ENABLED = False           # stdout is the only sink -> must be complete
    p._log_buffer.clear()
    import io
    from contextlib import redirect_stdout
    resp = {"choices": [{"message": {"content": "Z" * 1000}}]}
    buf = io.StringIO()
    with redirect_stdout(buf):
        p.log_response("nrp", "qwen3", resp, 10, request_id="r1")
    assert "Z" * 1000 in buf.getvalue()   # full content present on stdout


def test_logging_never_raises_on_bad_input():
    # A logging failure must never propagate into request serving (#1).
    p = importlib.reload(llm_proxy)

    class Boom:
        def __getitem__(self, k):  # not JSON-serialisable / explodes on access
            raise RuntimeError("boom")

    # Should swallow the error and return None rather than raising.
    assert p.log_response("nrp", "qwen3", {"choices": [{"message": Boom()}]}, 10) is None
    assert p.log_request("nrp", "qwen3", Boom()) is None


def test_scrub_entry_idempotent_and_detectable():
    # Powers the historical scrub job; must be lossless-idempotent + verifiable.
    import scrub
    leak = json.dumps({
        "type": "response",
        "tool_calls": [{"name": "query", "arguments": json.dumps({
            "sql": "SELECT 1", "s3_key": "NRQCS0986HNYNB0HFC50",
            "s3_secret": "7cGPYdNwp24S_IyUks8HVHydA5rwMu89UjEFQ_Am"})}],
    })
    assert scrub.contains_secret(leak)
    once = scrub.scrub_entry(leak)
    assert "7cGPYdNwp24S" not in once and "NRQCS0986HNYNB0HFC50" not in once
    assert scrub.scrub_entry(once) == once          # idempotent
    # A clean record round-trips with no semantic change.
    clean = json.dumps({"type": "request", "user_question": "How many acres?"})
    assert json.loads(scrub.scrub_entry(clean)) == json.loads(clean)


def test_flush_failure_requeues_batch():
    """A failed S3 write must re-queue the batch, not drop it (issue #27)."""
    import asyncio
    p = _reload(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="y")
    p._log_buffer[:] = [{"type": "request", "n": i} for i in range(3)]

    class _Boom:
        def put_object(self, **kw):
            raise RuntimeError("simulated S3 5xx")

    import boto3
    orig = boto3.client
    boto3.client = lambda *a, **k: _Boom()
    try:
        asyncio.run(p._flush_to_s3())
    finally:
        boto3.client = orig

    # Entries must survive the failed flush for retry, in original order.
    assert [e["n"] for e in p._log_buffer] == [0, 1, 2]


def test_flush_failure_caps_buffer_dropping_oldest():
    """A prolonged outage must bound the buffer, dropping oldest (issue #27)."""
    import asyncio
    p = _reload(AWS_ACCESS_KEY_ID="x", AWS_SECRET_ACCESS_KEY="y", LOG_MAX_BUFFER="5")
    p._log_buffer[:] = [{"type": "request", "n": i} for i in range(8)]

    class _Boom:
        def put_object(self, **kw):
            raise RuntimeError("simulated S3 outage")

    import boto3
    orig = boto3.client
    boto3.client = lambda *a, **k: _Boom()
    try:
        asyncio.run(p._flush_to_s3())
    finally:
        boto3.client = orig

    # Capped to 5: oldest (0,1,2) dropped, newest retained.
    assert [e["n"] for e in p._log_buffer] == [3, 4, 5, 6, 7]


def test_chat_request_parses_user_as_session_id_source():
    """The OpenAI `user` body field must survive pydantic parsing — geo-agent
    sends its per-session UUID there and the endpoint logs it as session_id."""
    p = importlib.reload(llm_proxy)
    req = p.ChatRequest(
        messages=[{"role": "user", "content": "hi"}],
        model="qwen3",
        user="b1c2d3e4-0000-4444-8888-abcdef012345",
    )
    assert req.user == "b1c2d3e4-0000-4444-8888-abcdef012345"
    # session_id resolution precedence: body `user` wins, header is the fallback.
    assert (req.user or "from-header") == "b1c2d3e4-0000-4444-8888-abcdef012345"
    assert (p.ChatRequest(messages=[], model="qwen3").user or "from-header") == "from-header"


def test_handler_emits_response_to_buffer_with_serializable_client():
    """Regression for #37: a successful turn must enqueue a `type: "response"`
    entry to the S3 buffer, and its `client` must be the X-Client *string* — not
    the httpx AsyncClient. The bug was `async with httpx.AsyncClient() as client`
    shadowing the `client` header param, so json.dumps blew up inside the
    `@_never_raises`-wrapped log_response and every response was silently dropped.

    Driving the handler (not log_response directly) is what catches it — the
    defect was at the call site, not in the function. The mocked AsyncClient is
    itself non-serializable, so pre-fix this test fails (no response buffered);
    post-fix `client` stays the header string and the entry is serializable."""
    import asyncio
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()

    class _FakeResp:
        def raise_for_status(self):
            pass
        def json(self):
            return {"choices": [{"message": {
                        "content": "hello",
                        "tool_calls": [{"function": {"name": "query", "arguments": "{}"}}]}}],
                    "usage": {"total_tokens": 5}}

    class _FakeAsyncClient:  # non-serializable on purpose (mirrors httpx.AsyncClient)
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, *a, **k):
            return _FakeResp()

    class _FakeRequest:
        headers = {"origin": "https://app", "x-client": "geo-agent/v9.9.9"}

    req = p.ChatRequest(model="qwen3", messages=[{"role": "user", "content": "hi"}], user="sess-1")
    with patch.object(p, "get_provider_for_model",
                      return_value=("nrp", {"endpoint": "http://upstream", "api_key": "k"})), \
         patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
        result = asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))

    assert result["choices"][0]["message"]["content"] == "hello"
    responses = [e for e in p._log_buffer if e.get("type") == "response"]
    assert len(responses) == 1, "response was dropped from the S3 buffer (#37)"
    assert responses[0]["client"] == "geo-agent/v9.9.9"   # the header string, not an AsyncClient
    assert responses[0]["session_id"] == "sess-1"
    assert responses[0]["has_tool_calls"] is True
    json.dumps(responses[0])   # must be JSON-serializable — the crux of the bug


def _run_proxy_capture(req, provider=("nrp", {"endpoint": "http://upstream", "api_key": "k"})):
    """Drive proxy_chat with a fake client that records the forwarded payload."""
    import asyncio
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey", CACHE_SALT="")
    captured = {}

    class _FakeResp:
        def raise_for_status(self):
            pass
        def json(self):
            return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

    class _FakeAsyncClient:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, endpoint, json=None, headers=None):
            captured["payload"] = json
            return _FakeResp()

    class _FakeRequest:
        headers = {"origin": "https://app"}

    cr = p.ChatRequest(**req)
    with patch.object(p, "get_provider_for_model", return_value=provider), \
         patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
        asyncio.run(p.proxy_chat(cr, _FakeRequest(), authorization="Bearer testkey"))
    return captured["payload"]


def test_error_path_captures_allowlisted_upstream_headers():
    """On the HTTPStatusError path, allow-listed upstream headers land in the
    buffered error response so 429-throttle vs naked-500 is queryable (#44)."""
    import asyncio
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()

    # Mirror NRP's dead-backend signature: 500, empty body, content-length 0,
    # plus a couple of allow-listed correlation/rate-limit headers and one
    # disallowed header that must NOT be captured.
    upstream = p.httpx.Response(
        status_code=500,
        headers={"content-length": "0", "retry-after": "30",
                 "x-request-id": "abc123", "x-secret-internal": "leak-me"},
        request=p.httpx.Request("POST", "http://upstream"),
    )

    class _FakeAsyncClient:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, *a, **k):
            return upstream  # raise_for_status() below turns 500 into the error

    class _FakeRequest:
        headers = {"origin": "https://app"}

    req = p.ChatRequest(model="qwen3", messages=[{"role": "user", "content": "hi"}])
    with patch.object(p, "get_provider_for_model",
                      return_value=("nrp", {"endpoint": "http://upstream", "api_key": "k"})), \
         patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
        try:
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
            assert False, "expected HTTPException on upstream 500"
        except p.HTTPException:
            pass

    errs = [e for e in p._log_buffer if e.get("type") == "response" and e.get("error")]
    assert len(errs) == 1
    hdrs = errs[0]["upstream_headers"]
    assert hdrs["content-length"] == "0"
    assert hdrs["retry-after"] == "30"
    assert hdrs["x-request-id"] == "abc123"
    assert "x-secret-internal" not in hdrs   # allow-list only
    json.dumps(errs[0])   # must stay serializable


def test_slow_completion_warn_threshold_is_configurable_and_message_agrees():
    """The `⚠️ Slow completion` threshold is SLOW_COMPLETION_WARN_SECONDS, and the
    printed message reports the *configured* value rather than a separate literal.

    The threshold and the message used to be independent (`_CLIENT_NGINX_...= 300_000`
    vs a hardcoded "300s" in the f-string), so changing one silently made the other
    lie. That mattered because the value it named was already stale: it claimed every
    caller's nginx sidecar was 300s, while ca-30x30's is 600s.
    """
    import os as _os

    # Non-default value: threshold moves and the message follows it.
    p = _reload(SLOW_COMPLETION_WARN_SECONDS="600", PROXY_KEY="testkey")
    assert p._SLOW_COMPLETION_WARN_SECONDS == 600.0
    assert p._SLOW_COMPLETION_WARN_MS == 600_000

    # A reporting knob must never crash the proxy at import.
    for bad in ("", "   ", "abc"):
        p = _reload(SLOW_COMPLETION_WARN_SECONDS=bad, PROXY_KEY="testkey")
        assert p._SLOW_COMPLETION_WARN_SECONDS == 300.0, bad

    # Unset -> documented default of 300s (tightest known sidecar).
    _os.environ.pop("SLOW_COMPLETION_WARN_SECONDS", None)
    p = _reload(PROXY_KEY="testkey")
    assert p._SLOW_COMPLETION_WARN_SECONDS == 300.0
    assert p._SLOW_COMPLETION_WARN_MS == 300_000

    _os.environ.pop("SLOW_COMPLETION_WARN_SECONDS", None)


def test_slow_completion_warning_reports_the_configured_threshold():
    """Drive a real completion past the threshold and assert on what actually prints.

    The threshold and the printed value used to be independent, so this asserts on
    captured stdout from the real code path — not a string the test rebuilt itself,
    which would pass no matter what `llm_proxy` printed.

    Captures with redirect_stdout rather than pytest's capsys fixture: CI runs this
    file as `python test_logging.py` (see .github/workflows/test.yml), so a test
    taking a fixture argument fails there with a TypeError even though pytest passes.
    """
    import asyncio, contextlib, io as _io, os as _os
    from unittest.mock import patch

    class _FakeResponse:
        status_code = 200
        headers = {}
        def raise_for_status(self):
            pass
        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "ok"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1}}

    class _FakeAsyncClient:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, *a, **k):
            # Non-zero so latency_ms > 0: the comparison is strictly `>`, so a 0ms
            # call would not trip even a 0s threshold.
            await asyncio.sleep(0.05)
            return _FakeResponse()

    class _FakeRequest:
        headers = {"origin": "https://app"}

    def _run(threshold):
        p = _reload(SLOW_COMPLETION_WARN_SECONDS=threshold, PROXY_KEY="testkey")
        p._log_buffer.clear()
        req = p.ChatRequest(model="qwen3", messages=[{"role": "user", "content": "hi"}])
        buf = _io.StringIO()
        with patch.object(p, "get_provider_for_model",
                          return_value=("nrp", {"endpoint": "http://u", "api_key": "k"})), \
             patch.object(p.httpx, "AsyncClient", _FakeAsyncClient), \
             contextlib.redirect_stdout(buf):
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
        return buf.getvalue()

    # Threshold 0 => this (fast) call is "slow", and the line names 0s, not 300s.
    out = _run("0")
    assert "Slow completion" in out
    assert "exceeds the 0s client-side warning threshold" in out
    assert "300s" not in out          # the old hardcoded literal must be gone

    # A fractional threshold is rendered without float noise.
    out = _run("0.01")
    assert "exceeds the 0.01s client-side warning threshold" in out

    # A high threshold => no warning at all for a fast call.
    out = _run("600")
    assert "Slow completion" not in out

    _os.environ.pop("SLOW_COMPLETION_WARN_SECONDS", None)


def test_client_disconnect_is_logged_and_reraised():
    """When the caller (nginx sidecar, 300s read timeout) drops the connection and
    uvicorn cancels the handler mid-upstream, we log a response row with a
    disconnect error AND re-raise CancelledError — so the previously-invisible
    client-facing nginx 502s become observable in the logs (#82)."""
    import asyncio
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()

    class _FakeAsyncClient:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, *a, **k):
            raise asyncio.CancelledError()  # client went away while we awaited upstream

    class _FakeRequest:
        headers = {"origin": "https://app"}

    req = p.ChatRequest(model="qwen3", messages=[{"role": "user", "content": "hi"}])
    with patch.object(p, "get_provider_for_model",
                      return_value=("nrp", {"endpoint": "http://upstream", "api_key": "k"})), \
         patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
        try:
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
            assert False, "expected CancelledError to propagate"
        except asyncio.CancelledError:
            pass  # must re-raise, not swallow

    errs = [e for e in p._log_buffer if e.get("type") == "response" and e.get("error")]
    assert len(errs) == 1
    assert "disconnected" in errs[0]["error"].lower()
    json.dumps(errs[0])   # must stay serializable


def test_passthrough_sampling_knobs_forwarded():
    """seed/top_p/stop/max_tokens/response_format reach upstream on any provider (#47)."""
    payload = _run_proxy_capture(dict(
        model="qwen3", messages=[{"role": "user", "content": "hi"}],
        seed=42, top_p=0.9, stop=["END"], max_tokens=256,
        response_format={"type": "json_object"},
    ))
    assert payload["seed"] == 42
    assert payload["top_p"] == 0.9
    assert payload["stop"] == ["END"]
    assert payload["max_tokens"] == 256
    assert payload["response_format"] == {"type": "json_object"}


def test_passthrough_omits_unset_fields():
    """Fields the client didn't send are not injected (provider defaults intact)."""
    payload = _run_proxy_capture(dict(
        model="qwen3", messages=[{"role": "user", "content": "hi"}]))
    for k in ("seed", "top_p", "stop", "max_tokens", "response_format", "usage", "provider",
              "reasoning_effort"):
        assert k not in payload, f"{k} should not be forwarded when unset"


def test_reasoning_effort_forwarded_verbatim_to_any_provider():
    """`reasoning_effort` reaches upstream unchanged when sent (#205).

    Inkling-2-Mini's chat template reads a level, not `enable_thinking`. No
    validation and no translation: values outside the OpenAI set ("xhigh",
    "max") pass through, and nothing is added to `chat_template_kwargs` or an
    OpenRouter `reasoning` object (the #153 trap)."""
    for effort in ("low", "none", "xhigh"):
        payload = _run_proxy_capture(dict(
            model="qwen3", messages=[{"role": "user", "content": "hi"}],
            reasoning_effort=effort))
        assert payload["reasoning_effort"] == effort
        assert "chat_template_kwargs" not in payload
    or_payload = _run_proxy_capture(
        dict(model="z-ai/glm-5.2", messages=[{"role": "user", "content": "hi"}],
             reasoning_effort="low"),
        provider=("openrouter", {"endpoint": "http://or", "api_key": "k"}))
    assert or_payload["reasoning_effort"] == "low"
    assert "reasoning" not in or_payload


def test_request_logs_requested_reasoning_effort():
    """The requested level is on the request record; null when not sent (#205)."""
    p = _reload(LOG_CAPTURE_MODE="summary")
    for effort in (None, "low"):
        p._log_buffer.clear()
        p.log_request("nrp", "qwen3", [{"role": "user", "content": "hi"}],
                      request_id="r1", reasoning_effort=effort)
        entry = json.loads(json.dumps(p._log_buffer[-1]))
        assert "reasoning_effort" in entry
        assert entry["reasoning_effort"] == effort


def test_openrouter_only_knobs():
    """`provider` routing block and top-level `usage` go to OpenRouter only (#47).

    Both are OpenRouter-isms; a strict OpenAI-compatible server (e.g. vllm) may
    400 on them, so they must never leak to non-OpenRouter providers."""
    block = {"zdr": True, "order": ["anthropic"]}
    usage = {"include": True}
    or_payload = _run_proxy_capture(
        dict(model="z-ai/glm-5.2", messages=[{"role": "user", "content": "hi"}],
             provider=block, usage=usage),
        provider=("openrouter", {"endpoint": "http://or", "api_key": "k"}))
    assert or_payload["provider"] == block
    assert or_payload["usage"] == usage

    nrp_payload = _run_proxy_capture(
        dict(model="qwen3", messages=[{"role": "user", "content": "hi"}],
             provider=block, usage=usage),
        provider=("nrp", {"endpoint": "http://upstream", "api_key": "k"}))
    assert "provider" not in nrp_payload, "provider block must not leak to non-OpenRouter"
    assert "usage" not in nrp_payload, "usage must not leak to non-OpenRouter"


# --- Tool-call arg-dialect normalization (#85) -------------------------------
# glm-5.2 (and the qwen family) intermittently leak their tool-call arg encoding
# into the structured `arguments`. Verbatim symptom from the issue: a valid outer
# JSON object whose `value_stats` value is wrapped in the GLM XML arg dialect.

def test_normalize_glm_value_level_leak():
    """#85: dialect leaked into one value of an otherwise-valid JSON object.
    The wrapper is stripped and the intended JSON payload comes back structured."""
    p = importlib.reload(llm_proxy)
    inner = {"by_res": {"2": {"max": 9.45, "min": 0.1}}}
    args = json.dumps({
        "layer_id": "hardwood",
        "value_stats": f'<arg_key>value_stats</arg_key> <arg_value>{json.dumps(inner)}</arg_value>',
    })
    out, changed = p._normalize_tool_call_arguments(args)
    assert changed
    parsed = json.loads(out)
    assert parsed["value_stats"] == inner           # structured, not a string
    assert parsed["layer_id"] == "hardwood"         # untouched
    assert "<arg_key>" not in out and "<arg_value>" not in out


def test_normalize_glm_value_level_leak_unterminated():
    """The leaked value may arrive without a closing </arg_value> tag (as the
    issue's truncated capture showed). We still recover the payload up to end."""
    p = importlib.reload(llm_proxy)
    inner = {"by_res": {"2": {"max": 9.45}}}
    args = json.dumps({
        "value_stats": f'<arg_key>value_stats</arg_key> <arg_value>{json.dumps(inner)}',
    })
    out, changed = p._normalize_tool_call_arguments(args)
    assert changed
    assert json.loads(out)["value_stats"] == inner


def test_normalize_whole_string_glm_dialect():
    """The entire `arguments` string is raw GLM dialect (no valid outer JSON)."""
    p = importlib.reload(llm_proxy)
    raw = ('<arg_key>layer_id</arg_key> <arg_value>hardwood</arg_value> '
           '<arg_key>opacity</arg_key> <arg_value>0.5</arg_value>')
    out, changed = p._normalize_tool_call_arguments(raw)
    assert changed
    parsed = json.loads(out)
    assert parsed == {"layer_id": "hardwood", "opacity": 0.5}


def test_normalize_qwen_parameter_dialect():
    """The qwen/hermes `<parameter=NAME>VALUE</parameter>` form of the same leak."""
    p = importlib.reload(llm_proxy)
    args = json.dumps({"sql": "<parameter=sql>SELECT 1</parameter>"})
    out, changed = p._normalize_tool_call_arguments(args)
    assert changed
    assert json.loads(out)["sql"] == "SELECT 1"


def test_normalize_leaves_clean_arguments_untouched():
    """No dialect markers → byte-identical passthrough, no wasted re-serialize."""
    p = importlib.reload(llm_proxy)
    args = json.dumps({"sql": "SELECT * FROM t WHERE a < 5", "n": 3})
    out, changed = p._normalize_tool_call_arguments(args)
    assert not changed
    assert out == args


def test_normalize_response_tool_calls_in_place_and_counts():
    """The response-level pass mutates result in place and returns a repair count;
    a clean sibling tool call in the same response is left alone."""
    p = importlib.reload(llm_proxy)
    result = {"choices": [{"message": {"tool_calls": [
        {"function": {"name": "add_hex_tile_layer", "arguments": json.dumps(
            {"value_stats": '<arg_value>{"by_res": {"2": {"max": 1}}}</arg_value>'})}},
        {"function": {"name": "get_schema", "arguments": '{"dataset": "ca"}'}},
    ]}}]}
    n = p._normalize_response_tool_calls(result)
    assert n == 1
    tcs = result["choices"][0]["message"]["tool_calls"]
    assert json.loads(tcs[0]["function"]["arguments"])["value_stats"] == {"by_res": {"2": {"max": 1}}}
    assert tcs[1]["function"]["arguments"] == '{"dataset": "ca"}'


def test_normalize_response_is_defensive_on_garbage():
    """Malformed shapes never raise — normalization must not break serving."""
    p = importlib.reload(llm_proxy)
    for junk in ({}, {"choices": None}, {"choices": [None]},
                 {"choices": [{"message": {"tool_calls": [{"function": None}]}}]},
                 {"choices": [{"message": {"tool_calls": "nope"}}]}):
        assert p._normalize_response_tool_calls(junk) == 0


def test_handler_repairs_dialect_and_logs_count():
    """End-to-end: a glm-5.2 response with a leaked value is repaired before it
    is returned to the client, and the repair count is recorded in the log."""
    import asyncio
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()

    leaked = json.dumps({"value_stats": '<arg_key>value_stats</arg_key> <arg_value>{"by_res": {"2": {"max": 9.45}}}</arg_value>'})

    class _FakeResp:
        def raise_for_status(self):
            pass
        def json(self):
            return {"choices": [{"message": {
                        "content": None,
                        "tool_calls": [{"function": {"name": "add_hex_tile_layer",
                                                     "arguments": leaked}}]}}],
                    "usage": {"total_tokens": 5}}

    class _FakeAsyncClient:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, *a, **k):
            return _FakeResp()

    class _FakeRequest:
        headers = {"origin": "https://ca-30x30.nrp-nautilus.io"}

    req = p.ChatRequest(model="z-ai/glm-5.2", messages=[{"role": "user", "content": "what fraction of ca hardwood is protected?"}])
    with patch.object(p, "get_provider_for_model",
                      return_value=("openrouter", {"endpoint": "http://or", "api_key": "k"})), \
         patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
        result = asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))

    returned = json.loads(result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
    assert returned["value_stats"] == {"by_res": {"2": {"max": 9.45}}}   # client gets structured data
    responses = [e for e in p._log_buffer if e.get("type") == "response"]
    assert responses[0]["tool_call_dialect_repaired"] == 1
    assert "<arg_key>" not in json.dumps(responses[0])                   # log is clean too


def test_nrp_models_route_via_default_not_declaration():
    """NRP's models are deliberately UNdeclared (#110).

    This asserts the inverse of what it used to: `nrp.models` is empty, and every
    live NRP id reaches NRP through `default_provider`. Listing them bought only a
    suppressed log line — they landed on NRP either way — while making config.json
    a maintenance treadmill (most of its history is model-list edits).

    The thing that made deleting the list unsafe, and that this test guards, is in
    `test_exact_ids_are_not_claimed_by_another_providers_prefix`.
    """
    p = importlib.reload(llm_proxy)
    assert p.PROVIDERS["nrp"]["models"] == [], "NRP ids should not be enumerated"
    assert p.DEFAULT_PROVIDER == "nrp"

    live = [
        "gpt-oss", "gemma", "kimi", "minimax-m2", "deepseek-v4-flash", "gemma-small",
        "gemma4-small", "gemma4-12b", "glm-5", "qwen3", "qwen3-embedding",
        "qwen3-small", "qwen3-4bit", "gemma-small-e4b",
    ]
    for model in live:
        assert p.get_provider_for_model(model)[0] == "nrp", model

    # A brand-new NRP model needs no config change — the point of the exercise.
    assert p.get_provider_for_model("some-model-nrp-adds-next-week")[0] == "nrp"

    # deepseek-v4-flash still honors the `thinking` dialect: per-model quirks live
    # in thinking_models and are unaffected by emptying the routing list.
    assert p.PROVIDERS["nrp"]["thinking_models"]["deepseek-v4-flash"] == "thinking"


def test_exact_ids_are_not_claimed_by_another_providers_prefix():
    """The hazard #110 exists to remove.

    nimbus declares the exact id `qwen`. Under the old semantics every bare entry
    also acted as a prefix, so `qwen` silently claimed `qwen3`, `qwen3-small`,
    `qwen3-4bit` and `qwen3-embedding` — and the *only* thing preventing that was
    NRP listing each one explicitly so the exact pass matched first. Emptying
    nrp.models without this split would have moved four production models to a
    different backend, serving different weights under the requested id, with no
    error anywhere.
    """
    p = importlib.reload(llm_proxy)
    for model in ("qwen3", "qwen3-small", "qwen3-4bit", "qwen3-embedding"):
        assert p.get_provider_for_model(model)[0] == "nrp", f"{model} escaped to nimbus"

    # Exact ids still win, so the private endpoints keep their traffic.
    for model in ("qwen4-nimbus", "qwen3.8", "gemma4"):
        assert p.PROVIDERS[p.get_provider_for_model(model)[0]]["group"] == "dse", model
    assert p.get_provider_for_model("qwen3-8")[0] == "vllm-cirrus"


def test_prefixes_still_route_vendor_families_and_floating_aliases():
    p = importlib.reload(llm_proxy)
    for model, expected in (
        ("z-ai/glm-5.2", "openrouter"),
        ("moonshotai/kimi-k3", "openrouter"),
        ("deepseek/deepseek-v4-flash-0731", "openrouter"),
        ("xiaomi/mimo-v2.6-pro", "openrouter"),   # not NRP fallback
        ("~openai/gpt-5", "openrouter"),          # floating alias (#99)
        ("qwen/qwen3.7-flash", "openrouter"),     # vendor-namespaced, not nimbus
    ):
        assert p.get_provider_for_model(model)[0] == expected, model

    # No direct Anthropic provider (removed 2026-11-09): Claude goes through
    # OpenRouter's `anthropic/` ids, and a bare `claude-*` id is not special.
    assert "anthropic" not in p.PROVIDERS
    assert p.get_provider_for_model("anthropic/claude-sonnet-5")[0] == "openrouter"


def test_legacy_config_without_model_prefixes_keeps_double_duty():
    """Back-compat: a config predating #110 (no `model_prefixes`) must behave as
    before, since cirrus's ConfigMap and any third-party config are still that
    shape."""
    p = importlib.reload(llm_proxy)
    built = p.build_provider_entry({
        "endpoint": "https://x", "models": ["anthropic/", "qwen"],
    })
    assert built["models"] == ["anthropic/", "qwen"]
    assert built["prefixes"] == ["anthropic/", "qwen"], "legacy entries must still act as prefixes"

    # ...and declaring model_prefixes switches `models` to exact-only.
    built = p.build_provider_entry({
        "endpoint": "https://x", "models": ["qwen"], "model_prefixes": [],
    })
    assert built["prefixes"] == []


def test_nrp_thinking_dialects_match_probed_behavior():
    """The `thinking_models` map records a *probed* fact, not a guess (#105).

    Each live NRP model was sent `{"enable_thinking": false}` and `{"thinking": false}`
    as `chat_template_kwargs` and checked for a suppressed `reasoning` field. A wrong
    or missing dialect is silent — `thinking_models.get(model)` misses and the client's
    `enable_thinking` flag is dropped with only an info log — so pin the map here.
    """
    p = importlib.reload(llm_proxy)
    thinking = p.PROVIDERS["nrp"]["thinking_models"]

    # Honors `thinking`, ignores `enable_thinking`.
    for model in ["kimi", "deepseek-v4-flash"]:
        assert thinking[model] == "thinking"
    # Honors `enable_thinking`.
    for model in ["qwen3", "qwen3-small", "qwen3-4bit", "gemma"]:
        assert thinking[model] == "enable_thinking"
    # Emits no reasoning at any setting, so nothing to toggle. `gemma-small-e4b`
    # keeps its inert entry (harmless, predates the probe); the rest stay absent
    # so the client flag is dropped loudly rather than sent as a no-op kwarg.
    for model in ["gemma-small", "gemma4-small", "gemma4-12b"]:
        assert model not in thinking
    # Reasoning is unconditional: neither dialect suppresses it. These take a
    # `reasoning_effort` level instead, listed in `reasoning_levels` (#214).
    for model in ["gpt-oss", "minimax-m2", "glm-5"]:
        assert model not in thinking
    # Embedding model — not a chat endpoint.
    assert "qwen3-embedding" not in thinking




# ---------------------------------------------------------------------------
# default_provider / unroutable-model handling
# ---------------------------------------------------------------------------

CIRRUS_LIKE = {
    # No `model_prefixes` in the source config -> the builder sets prefixes ==
    # models (legacy double duty). Keeping that here means these tests also
    # cover the back-compat path for configs that predate #110.
    "openrouter": {"endpoint": "https://openrouter.ai/x", "api_key": "k",
                   "models": ["anthropic/", "z-ai/", "~"],
                   "prefixes": ["anthropic/", "z-ai/", "~"], "extra_headers": {},
                   "thinking_models": {}, "no_sampling_params": []},
    "nimbus": {"endpoint": "https://nimbus/x", "api_key": "k", "models": ["qwen"],
               "prefixes": ["qwen"],
               "extra_headers": {}, "thinking_models": {}, "no_sampling_params": []},
}


def test_default_provider_absent_key_is_nrp_backward_compat():
    """No `default_provider` in config must behave exactly as the old hard-coded
    "nrp" branch did — this is what every NRP model id relies on, since most of
    `nrp.models` is redundant with the fallback."""
    p = importlib.reload(llm_proxy)
    assert p.resolve_default_provider({}, {"nrp": {}, "openrouter": {}}) == "nrp"
    # ...and the shipped config.json still resolves to nrp
    assert p.DEFAULT_PROVIDER == "nrp"


def test_default_provider_is_configurable_and_can_be_disabled():
    p = importlib.reload(llm_proxy)
    r = p.resolve_default_provider
    assert r({"default_provider": "openrouter"}, {"nrp": {}, "openrouter": {}}) == "openrouter"
    # explicit null/"" -> no fallback, reject unroutable ids
    assert r({"default_provider": None}, {"nrp": {}}) is None
    assert r({"default_provider": ""}, {"nrp": {}}) is None


def test_default_provider_unconfigured_name_degrades_to_none_not_keyerror():
    """The cirrus case: config names (or defaults to) a provider this deployment
    doesn't serve. Previously this reached `PROVIDERS["nrp"]` and raised KeyError
    inside the request handler -> opaque 500. It must degrade to "no fallback"."""
    p = importlib.reload(llm_proxy)
    # cirrus's ConfigMap sets no default_provider at all, so the "nrp" default
    # applies to a deployment with no nrp provider -> None, not an exception.
    assert p.resolve_default_provider({}, CIRRUS_LIKE) is None
    assert p.resolve_default_provider({"default_provider": "typo"}, CIRRUS_LIKE) is None


def test_unroutable_model_raises_unknown_model_error_naming_what_is_served():
    p = importlib.reload(llm_proxy)
    p.PROVIDERS = CIRRUS_LIKE
    p.DEFAULT_PROVIDER = None

    # ids that DO route on a cirrus-like deployment still route
    assert p.get_provider_for_model("z-ai/glm-5")[0] == "openrouter"
    assert p.get_provider_for_model("qwen4-35b-a3b")[0] == "nimbus"
    assert p.get_provider_for_model("qwen3.8")[0] == "nimbus"

    # bare NRP ids have nowhere to go -> a typed error, not KeyError
    for model in ("glm-5", "kimi", "minimax-m2", "gpt-oss", "claude-sonnet-4-6"):
        try:
            p.get_provider_for_model(model)
        except p.UnknownModelError as e:
            assert model in str(e)
            assert "openrouter" in str(e) and "nimbus" in str(e)   # says what IS served
        else:
            raise AssertionError(f"{model} should not have routed anywhere")


def test_fallback_is_silent_because_it_is_the_designed_route():
    """An id matching nothing lands on the default provider, and does NOT warn.

    It used to print `⚠️  Unknown model ...` per request. Once `nrp.models` was
    emptied (#110) the fallback became the *normal* route for every NRP call, so
    that line would fire on essentially all production traffic. The tradeoff is
    real and deliberate: a typo'd id now also routes here and fails upstream
    rather than being caught locally — `GET /v1/models` (#111) is the fix for
    that, not a per-request log line.
    """
    import contextlib
    import io

    p = importlib.reload(llm_proxy)
    p.PROVIDERS = dict(CIRRUS_LIKE)
    p.DEFAULT_PROVIDER = "openrouter"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        name, _ = p.get_provider_for_model("some-new-model")
    assert name == "openrouter"
    assert "Unknown model" not in buf.getvalue()
    assert buf.getvalue() == "", "routing must not log per request"


def test_unroutable_model_returns_400_and_is_logged():
    """End-to-end: the handler turns UnknownModelError into a 400 (not the old
    KeyError-driven 500) and leaves a log row so the miss is visible."""
    import asyncio

    import pytest
    from fastapi import HTTPException
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()

    class _FakeRequest:
        headers = {"origin": "https://app"}

    req = p.ChatRequest(model="glm-5", messages=[{"role": "user", "content": "hi"}])
    with patch.object(p, "PROVIDERS", CIRRUS_LIKE), \
         patch.object(p, "DEFAULT_PROVIDER", None):
        with pytest.raises(HTTPException) as ei:
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))

    assert ei.value.status_code == 400
    assert "glm-5" in ei.value.detail
    responses = [e for e in p._log_buffer if e.get("type") == "response"]
    assert len(responses) == 1 and responses[0]["provider"] == "unrouted"
    assert "glm-5" in responses[0]["error"]
    # Same requirement as the streaming rejection: identity is resolved before the
    # early return, so the miss is attributable to a caller rather than anonymous.
    assert responses[0]["origin"] == "https://app"
    assert responses[0]["request_id"] is not None


# ---------------------------------------------------------------------------
# Upstream call budget (#135)
# ---------------------------------------------------------------------------

def test_upstream_timeout_defaults_to_20min_and_only_read_is_long():
    """The long budget must apply to `read` ONLY. Reverting to a bare
    `timeout=1200.0` would also give connect/write/pool 20 minutes, so a broken
    network path would hang for 20 minutes instead of failing in 30s."""
    p = _reload(PROXY_KEY="testkey")

    assert p._UPSTREAM_READ_TIMEOUT == 1200.0
    t = p._UPSTREAM_TIMEOUT
    assert t.read == 1200.0
    assert t.connect == 30.0, "a 20-minute TCP connect is a broken path, not a slow model"
    assert t.write == 30.0
    assert t.pool == 30.0


def test_upstream_timeout_is_env_overridable():
    p = _reload(PROXY_KEY="testkey", UPSTREAM_TIMEOUT_SECONDS="1800")
    assert p._UPSTREAM_READ_TIMEOUT == 1800.0
    assert p._UPSTREAM_TIMEOUT.read == 1800.0
    # Overriding the budget must not lengthen connect.
    assert p._UPSTREAM_TIMEOUT.connect == 30.0


# ---------------------------------------------------------------------------
# Streaming is rejected explicitly, not silently ignored (#129)
# ---------------------------------------------------------------------------

def test_stream_true_returns_400_and_is_logged():
    """`stream: true` must fail loudly. Before this, Pydantic's extra="ignore"
    dropped the field and the client got HTTP 200 with a NON-streaming body,
    which an SSE-expecting OpenAI client cannot parse — a silent protocol
    violation that looked like a client bug."""
    import asyncio

    import pytest
    from fastapi import HTTPException
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()

    class _FakeRequest:
        headers = {"origin": "https://app"}

    req = p.ChatRequest(
        model="qwen3-8", messages=[{"role": "user", "content": "hi"}], stream=True
    )
    assert req.stream is True, "stream must survive validation to be rejectable"

    with patch.object(p, "PROVIDERS", CIRRUS_LIKE), \
         patch.object(p, "DEFAULT_PROVIDER", None):
        with pytest.raises(HTTPException) as ei:
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))

    assert ei.value.status_code == 400
    assert "Streaming is not supported" in ei.value.detail
    # Visible in the corpus, so "who is asking for streaming?" is answerable.
    responses = [e for e in p._log_buffer if e.get("type") == "response"]
    assert len(responses) == 1
    assert responses[0]["provider"] == "streaming-unsupported"
    assert "Streaming is not supported" in responses[0]["error"]
    # Traceable to the app that asked: a rejection row with a null origin cannot
    # answer "who is asking for streaming?", which is why it is logged at all.
    assert responses[0]["origin"] == "https://app"
    assert responses[0]["request_id"] is not None
    # Rejected before routing, so no request row was emitted.
    assert [e for e in p._log_buffer if e.get("type") == "request"] == []


def test_stream_false_and_absent_are_unaffected():
    """Only a truthy `stream` is rejected: `false` and an absent field are the
    normal path, and `stream` is never forwarded upstream either way."""
    import asyncio

    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    p.TIERS = None   # stream handling under test, not tiers

    class _FakeRequest:
        headers = {"origin": "https://app"}

    captured = {}

    class _FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "choices": [{"message": {"role": "assistant", "content": "hi"}}],
                "usage": {"total_tokens": 3},
            }

    class _FakeAsyncClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, endpoint, json=None, headers=None):
            captured["payload"] = json
            return _FakeResponse()

    for stream_value in (None, False):
        p._log_buffer.clear()
        captured.clear()
        kwargs = {} if stream_value is None else {"stream": stream_value}
        req = p.ChatRequest(
            model="qwen3-8", messages=[{"role": "user", "content": "hi"}], **kwargs
        )
        with patch.object(p, "PROVIDERS", CIRRUS_LIKE), \
             patch.object(p, "DEFAULT_PROVIDER", None), \
             patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
            result = asyncio.run(
                p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey")
            )
        assert result["choices"][0]["message"]["content"] == "hi"
        assert "stream" not in captured["payload"], (
            f"stream must not be forwarded upstream (stream={stream_value!r})"
        )
        assert not [
            e for e in p._log_buffer
            if e.get("provider") == "streaming-unsupported"
        ]


def test_model_alias_sends_upstream_id_and_keeps_proxy_id_everywhere_else():
    """`deepseek-nimbus` reaches vllm-nimbus2 as `deepseek-v4-flash` (the name
    NRP also uses), with its thinking switch; the client and logs see the proxy id."""
    import asyncio

    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    _served(p, nimbus2={"deepseek-nimbus"})
    assert p.get_provider_for_model("deepseek-nimbus")[0] == "nimbus2"
    assert p.get_provider_for_model("deepseek-v4-flash")[0] == "nrp"
    assert p.model_in_tier("deepseek-nimbus", "public")
    assert p.model_in_tier("deepseek-v4-flash", "public")

    class _FakeRequest:
        headers = {"origin": "https://app"}

    captured = {}

    class _FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"model": captured["payload"]["model"],
                    "choices": [{"message": {"role": "assistant", "content": "hi"}}],
                    "usage": {"total_tokens": 3}}

    class _FakeAsyncClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, endpoint, json=None, headers=None):
            captured["endpoint"], captured["payload"] = endpoint, json
            return _FakeResponse()

    p._log_buffer.clear()
    req = p.ChatRequest(model="deepseek-nimbus", enable_thinking=False,
                        messages=[{"role": "user", "content": "hi"}])
    with patch.object(p.httpx, "AsyncClient", _FakeAsyncClient), \
         patch.dict(p.PROVIDERS["nimbus2"], {"api_key": "k"}):
        result = asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
    assert "vllm-nimbus2" in captured["endpoint"]
    assert captured["payload"]["model"] == "deepseek-v41-flash-1214"
    assert captured["payload"]["chat_template_kwargs"] == {"thinking": False}
    assert result["model"] == "deepseek-nimbus"
    assert {e.get("model") for e in p._log_buffer} == {"deepseek-nimbus"}


def _fallback_harness(p, primary_status=None, primary_exc=None, fallback_status=None, statuses=None):
    """Fake upstream: NRP answers with `primary_status`/`primary_exc`, nimbus2 with
    `fallback_status` (or 200), and an endpoint containing a key of `statuses`
    with that status (checked first). Returns (captured posts, run(request) -> result)."""
    import asyncio
    from unittest.mock import patch

    # DSE models route by discovery: say nimbus2 serves deepseek-nimbus.
    p.SERVED.setdefault("nimbus2", {"ids": frozenset({"deepseek-nimbus"}),
                                    "fetched_iso": "t", "error": None})
    posts = []

    class _Resp:
        def __init__(self, url, status, model):
            self.status_code, self.text, self.headers = status, f"status {status}", {}
            self._model, self._url = model, url

        def raise_for_status(self):
            if self.status_code >= 400:
                req = p.httpx.Request("POST", self._url)
                raise p.httpx.HTTPStatusError("x", request=req,
                                              response=p.httpx.Response(self.status_code, text=self.text, request=req))

        def json(self):
            return {"model": self._model, "usage": {"prompt_tokens": 2, "completion_tokens": 1},
                    "choices": [{"message": {"role": "assistant", "content": "hi"}}]}

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, endpoint, json=None, headers=None):
            posts.append((endpoint, json))
            for needle, status in (statuses or {}).items():
                if needle in endpoint:
                    return _Resp(endpoint, status, json["model"])
            if "nimbus2" in endpoint:
                return _Resp(endpoint, fallback_status or 200, json["model"])
            if primary_exc:
                raise primary_exc
            return _Resp(endpoint, primary_status or 200, json["model"])

    class _FakeRequest:
        headers = {"origin": "https://app"}

    def run(req):
        with patch.object(p.httpx, "AsyncClient", _Client), \
             patch.dict(p.PROVIDERS["nimbus2"], {"api_key": "k"}), \
             patch.dict(p.PROVIDERS["nrp"], {"api_key": "k"}), \
             patch.dict(p.PROVIDERS["openrouter"], {"api_key": "k"}):
            return asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
    return posts, run


def _ds_request(p, **kw):
    return p.ChatRequest(model="deepseek-v4-flash", messages=[{"role": "user", "content": "hi"}], **kw)


def test_nrp_429_falls_back_to_deepseek_nimbus():
    p = _reload(PROXY_KEY="testkey")
    assert p.FALLBACKS["deepseek-v4-flash"] == ("qwen3.8", "qwen4-nimbus", "deepseek-nimbus")
    p._log_buffer.clear()
    posts, run = _fallback_harness(p, primary_status=429)
    result = run(_ds_request(p, enable_thinking=True))
    assert [("nimbus2" in e) for e, _ in posts] == [False, True]
    nimbus_payload = posts[1][1]
    assert nimbus_payload["model"] == "deepseek-v41-flash-1214"     # upstream alias
    assert nimbus_payload["chat_template_kwargs"] == {"thinking": True}
    assert "cache_salt" not in nimbus_payload
    assert result["model"] == "deepseek-nimbus"
    resp = [e for e in p._log_buffer if e["type"] == "response"]
    assert len(resp) == 1, resp                      # one response row per request
    assert resp[0]["provider"] == "nimbus2" and resp[0]["model"] == "deepseek-nimbus"
    assert resp[0]["fallback_from"]["provider"] == "nrp"
    assert resp[0]["fallback_from"]["status"] == 429
    assert "error" not in resp[0]


def test_nrp_falls_back_to_whichever_dse_model_is_served_in_order():
    """deepseek-v4-flash falls back to qwen3.8, then qwen4-nimbus, then
    deepseek-nimbus, skipping any that no DSE host serves or the tier lacks."""
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey")
    keyed = {h: dict(p.PROVIDERS[h], api_key="k") for h in ("nimbus", "nimbus2", "nimbus3", "gemma4-nimbus")}
    with patch.dict(p.PROVIDERS, keyed):
        _served(p, nimbus={"qwen4-nimbus"}, nimbus2={"qwen3.8"}, nimbus3=set(), **{"gemma4-nimbus": set()})
        assert [(h, m) for h, _, m in p.fallback_routes("deepseek-v4-flash", "public")] == \
            [("nimbus2", "qwen3.8"), ("nimbus", "qwen4-nimbus")]
        _served(p, nimbus={"qwen4-nimbus"}, nimbus2=set(), nimbus3=set(), **{"gemma4-nimbus": set()})
        assert [m for _, _, m in p.fallback_routes("deepseek-v4-flash", "public")] == ["qwen4-nimbus"]
        assert [m for _, _, m in p.fallback_routes("deepseek-or", "public")
                if m != "deepseek-v4-flash"] == ["qwen4-nimbus"]
        # private lists qwen4-nimbus and deepseek-nimbus, not qwen3.8
        _served(p, nimbus={"qwen3.8"}, nimbus2={"deepseek-nimbus"}, nimbus3=set(), **{"gemma4-nimbus": set()})
        assert [m for _, _, m in p.fallback_routes("deepseek-v4-flash", "private")] == ["deepseek-nimbus"]
    p.SERVED.clear()


def test_connection_failure_and_5xx_fall_back_but_4xx_does_not():
    import pytest
    p = _reload(PROXY_KEY="testkey")
    for kw in ({"primary_status": 503}, {"primary_status": 500},
               {"primary_exc": p.httpx.ConnectError("refused")}):
        posts, run = _fallback_harness(p, **kw)
        assert run(_ds_request(p))["model"] == "deepseek-nimbus", kw
    posts, run = _fallback_harness(p, primary_status=400)
    with pytest.raises(p.HTTPException) as ei:
        run(_ds_request(p))
    assert ei.value.status_code == 400 and len(posts) == 1


def test_read_timeout_does_not_fall_back():
    import pytest
    p = _reload(PROXY_KEY="testkey")
    posts, run = _fallback_harness(p, primary_exc=p.httpx.ReadTimeout("slow"))
    with pytest.raises(p.HTTPException) as ei:
        run(_ds_request(p))
    assert ei.value.status_code == 504 and len(posts) == 1


def test_failed_fallback_is_logged_once_against_the_substitute():
    import pytest
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    posts, run = _fallback_harness(p, primary_status=429, fallback_status=503)
    with pytest.raises(p.HTTPException) as ei:
        run(_ds_request(p))
    assert ei.value.status_code == 502 and len(posts) == 2
    resp = [e for e in p._log_buffer if e["type"] == "response"]
    assert len(resp) == 1
    assert resp[0]["provider"] == "nimbus2" and resp[0]["fallback_from"]["status"] == 429


def test_fallback_must_be_in_the_callers_tier():
    import pytest
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey")
    posts, run = _fallback_harness(p, primary_status=429)
    narrowed = {t: {**spec, "models": ("deepseek-v4-flash",)} for t, spec in p.TIERS.items()}
    with patch.object(p, "TIERS", narrowed), pytest.raises(p.HTTPException) as ei:
        run(_ds_request(p))
    assert ei.value.status_code == 429 and len(posts) == 1


def _benchmark_tier(p, tier="benchmark-free"):
    """Make the test key a benchmark one."""
    from unittest.mock import patch
    return patch.object(p, "PRIMARY_KEY_TIER", tier)


def test_benchmark_tiers_get_the_refusal_not_a_substitute():
    """#247: a benchmark call never falls back, whether the server refuses, is
    unreachable or isn't serving the model. The same failure on an app tier does."""
    import pytest
    p = _reload(PROXY_KEY="testkey")
    assert [t for t, s in p.TIERS.items() if s.get("fallbacks") is False] == ["benchmark-free", "benchmark-paid"]
    for kw, status in (({"primary_status": 429}, 429), ({"primary_status": 503}, 502),
                       ({"primary_exc": p.httpx.ConnectError("down")}, 502)):
        p._log_buffer.clear()
        posts, run = _fallback_harness(p, **kw)
        # deepseek-nimbus is in this tier and served, so only the setting stops it
        assert p.model_in_tier("deepseek-nimbus", "benchmark-free")
        with _benchmark_tier(p), pytest.raises(p.HTTPException) as ei:
            run(_ds_request(p))
        assert ei.value.status_code == status and len(posts) == 1, kw
        resp = [e for e in p._log_buffer if e["type"] == "response"]
        assert len(resp) == 1 and resp[0]["tier"] == "benchmark-free"
        assert resp[0]["provider"] == "nrp" and resp[0]["model"] == "deepseek-v4-flash"
        assert resp[0]["error"] and "fallback_from" not in resp[0]
        posts, run = _fallback_harness(p, **kw)
        assert run(_ds_request(p))["model"] == "deepseek-nimbus" and len(posts) == 2
    # Not served right now: a 404, and left out of the tier's model list.
    _served(p, nrp={"glm-5"}, nimbus2={"deepseek-nimbus"})
    posts, run = _fallback_harness(p)
    with _benchmark_tier(p), pytest.raises(p.HTTPException) as ei:
        run(_ds_request(p))
    assert ei.value.status_code == 404 and posts == []
    assert "deepseek-v4-flash" not in [m["id"] for m in p.tier_model_list("benchmark-free")]
    p.SERVED.clear()


def test_tier_fallbacks_setting_is_inherited_and_must_be_a_boolean():
    import pytest
    p = importlib.reload(llm_proxy)
    t = p.resolve_tiers({"tiers": {"a": {"models": ["m"], "fallbacks": False},
                                   "b": {"extends": "a"},
                                   "c": {"extends": "a", "fallbacks": True},
                                   "d": {"models": ["m"]}}})
    assert [t[k]["fallbacks"] for k in "abcd"] == [False, False, True, True]
    with pytest.raises(ValueError, match="fallbacks must be true or false"):
        p.resolve_tiers({"tiers": {"a": {"models": ["m"], "fallbacks": "no"}}})


def test_fallbacks_accept_one_model_or_a_list():
    p = _reload(PROXY_KEY="testkey")
    assert p.resolve_fallbacks({"fallbacks": {
        "a": "b", "c": ["d", "e", "d", "c", ""], "f": [], "g": None, "h": "h"}}) == {
        "a": ("b",), "c": ("d", "e")}


def _chain(p, chain, tier_models=None, provider_statuses=None):
    """Patch FALLBACKS (and optionally the tiers and openrouter's
    fallback_statuses) for one test; returns the patchers to enter."""
    from contextlib import ExitStack
    from unittest.mock import patch
    stack = ExitStack()
    stack.enter_context(patch.object(p, "FALLBACKS", chain))
    if tier_models is not None:
        stack.enter_context(patch.object(p, "TIERS", {
            t: {**spec, "models": tuple(tier_models)} for t, spec in p.TIERS.items()}))
    if provider_statuses is not None:
        stack.enter_context(patch.dict(p.PROVIDERS["openrouter"],
                                       {"fallback_statuses": frozenset(provider_statuses)}))
    return stack


_OR_DS = "deepseek/deepseek-v4-flash"


def _or_request(p):
    return p.ChatRequest(model=_OR_DS, messages=[{"role": "user", "content": "hi"}])


def test_chain_tries_each_substitute_in_order():
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    posts, run = _fallback_harness(p, primary_status=503, statuses={"openrouter": 429})
    chain = {_OR_DS: ("deepseek-v4-flash", "deepseek-nimbus")}
    with _chain(p, chain):
        result = run(_or_request(p))
    assert [("openrouter" in e, "nimbus2" in e) for e, _ in posts] == [
        (True, False), (False, False), (False, True)]
    assert result["model"] == "deepseek-nimbus"
    resp = [e for e in p._log_buffer if e["type"] == "response"]
    assert len(resp) == 1 and resp[0]["provider"] == "nimbus2"
    assert resp[0]["fallback_from"]["provider"] == "openrouter"
    assert resp[0]["fallback_from"]["model"] == _OR_DS
    assert [(a["provider"], a["model"], a["status"]) for a in resp[0]["fallback_attempts"]] == [
        ("openrouter", _OR_DS, 429), ("nrp", "deepseek-v4-flash", 503)]


def test_chain_stops_at_the_first_success_and_logs_one_hop_without_attempts():
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    posts, run = _fallback_harness(p, statuses={"openrouter": 503})
    with _chain(p, {_OR_DS: ("deepseek-v4-flash", "deepseek-nimbus")}):
        assert run(_or_request(p))["model"] == "deepseek-v4-flash"
    assert len(posts) == 2
    resp = [e for e in p._log_buffer if e["type"] == "response"]
    assert resp[0]["provider"] == "nrp" and "fallback_attempts" not in resp[0]


def test_substitute_outside_the_tier_is_skipped_not_fatal():
    p = _reload(PROXY_KEY="testkey")
    posts, run = _fallback_harness(p, statuses={"openrouter": 503})
    with _chain(p, {_OR_DS: ("deepseek-v4-flash", "deepseek-nimbus")},
                tier_models=(_OR_DS, "deepseek-nimbus")):
        assert run(_or_request(p))["model"] == "deepseek-nimbus"
    assert [("nimbus2" in e) for e, _ in posts] == [False, True]


def test_spent_cap_status_falls_back_only_where_configured():
    """A capped OpenRouter key answers 402/403. Those move on only from a
    provider that lists them in `fallback_statuses`; elsewhere they pass through."""
    import pytest
    p = _reload(PROXY_KEY="testkey")
    chain = {_OR_DS: ("deepseek-nimbus",)}
    posts, run = _fallback_harness(p, statuses={"openrouter": 402})
    with _chain(p, chain), pytest.raises(p.HTTPException) as ei:
        run(_or_request(p))
    assert ei.value.status_code == 402 and len(posts) == 1
    posts, run = _fallback_harness(p, statuses={"openrouter": 402})
    with _chain(p, chain, provider_statuses={402, 403, 429, 500, 502, 503, 504}):
        assert run(_or_request(p))["model"] == "deepseek-nimbus"
    # The substitute's own statuses decide whether it moves on, not the primary's.
    posts, run = _fallback_harness(p, primary_status=403, statuses={"openrouter": 402})
    with _chain(p, {_OR_DS: ("deepseek-v4-flash", "deepseek-nimbus")},
                provider_statuses={402}), pytest.raises(p.HTTPException) as ei:
        run(_or_request(p))
    assert ei.value.status_code == 403 and len(posts) == 2


def test_provider_config_carries_fallback_statuses():
    p = _reload(PROXY_KEY="testkey")
    e = p.build_provider_entry({"endpoint": "x", "fallback_statuses": [402, 429]})
    assert e["fallback_statuses"] == {402, 429}
    assert p.build_provider_entry({"endpoint": "x"})["fallback_statuses"] is None


def test_model_alias_maps_upstream_listing_back_to_proxy_id():
    import asyncio

    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")

    async def fake_fetch(cfg, client):
        if "nimbus2" in cfg["endpoint"]:
            return ["deepseek-v41-flash-1214"], None
        return [], None

    _served(p, nimbus2={"deepseek-nimbus"})
    p._models_cache.update({"data": [], "providers": {}, "fetched_at": 0})
    with patch.object(p, "_fetch_provider_models", fake_fetch):
        cache = asyncio.run(p.refresh_models(force=True))
    assert cache["providers"]["nimbus2"]["ids"] == ["deepseek-nimbus"]


# ---------------------------------------------------------------------------
# Logging guardrails (#39) — surface a one-sided pipeline failure
# ---------------------------------------------------------------------------

def _reset_log_health(p):
    p._log_buffer.clear()
    p._log_counters.update({"requests": 0, "responses": 0})
    p._log_health.update({"last_window": None, "windows_checked": 0,
                          "imbalance_windows": 0, "swallowed_exceptions": 0,
                          "swallowed_by_fn": {}})


def test_emit_counts_by_type_at_the_buffer_not_the_call_site():
    """Counting must happen where an entry actually lands in the buffer.

    If it happened on entry to log_request/log_response, a log_response that
    threw would still be counted — masking the exact failure this detects.
    """
    p = importlib.reload(llm_proxy)
    _reset_log_health(p)
    p._emit({"type": "request"})
    p._emit({"type": "response"})
    p._emit({"type": "response"})
    p._emit({"type": "something-else"})
    assert p._log_counters == {"requests": 1, "responses": 2}


def test_balance_check_is_quiet_when_healthy_and_when_idle():
    import contextlib, io
    p = importlib.reload(llm_proxy)

    _reset_log_health(p)
    assert p.check_log_balance() is None, "idle window should report nothing"

    _reset_log_health(p)
    for _ in range(50):
        p._emit({"type": "request"})
        p._emit({"type": "response"})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        window = p.check_log_balance()
    assert window == {"requests": 50, "responses": 50, "ratio": 1.0}
    assert "imbalance" not in buf.getvalue().lower()
    # counters reset for the next window
    assert p._log_counters == {"requests": 0, "responses": 0}


def test_balance_check_ignores_low_volume_windows():
    """A single in-flight turn straddling the window boundary must not alarm."""
    import contextlib, io
    p = importlib.reload(llm_proxy)
    _reset_log_health(p)
    for _ in range(3):
        p._emit({"type": "request"})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        p.check_log_balance()
    assert "imbalance" not in buf.getvalue().lower()
    assert p._log_health["imbalance_windows"] == 0


def test_one_sided_outage_is_detected_through_the_handler_path():
    """The #37 acceptance test.

    Reproduces the real shape: log_response raises inside @_never_raises, so
    responses never reach the buffer while requests keep logging normally. The
    request is still served (that is the wrapper's job) — but the imbalance must
    now be visible instead of silent for hours.

    Driven through proxy_chat with a mocked upstream, per #39's testing note: a
    direct call to log_response would not reproduce a call-site failure.
    """
    import asyncio, contextlib, io
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    _reset_log_health(p)

    class _FakeResp:
        status_code = 200
        headers = {}
        def raise_for_status(self):
            pass
        def json(self):
            return {"choices": [{"message": {"content": "hi"}}]}
    class _FakeAsyncClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): return _FakeResp()
    class _FakeRequest:
        headers = {"origin": "https://app"}

    def _boom(*a, **k):
        raise NameError("name 'client' is not defined")   # the #37 bug, near enough

    buf = io.StringIO()
    with patch.object(p, "get_provider_for_model",
                      return_value=("nrp", {"endpoint": "http://up", "api_key": "k"})), \
         patch.object(p.httpx, "AsyncClient", _FakeAsyncClient), \
         patch.object(p, "log_response", p._never_raises(_boom)), \
         contextlib.redirect_stdout(buf):
        for i in range(25):
            req = p.ChatRequest(model="qwen3", messages=[{"role": "user", "content": "hi"}])
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
        window = p.check_log_balance()

    out = buf.getvalue()
    # requests kept flowing and were served
    assert window["requests"] == 25 and window["responses"] == 0
    assert window["ratio"] == 0.0
    # ...and the failure is now loud, on both channels
    assert "Logging imbalance" in out
    assert p._log_health["imbalance_windows"] == 1
    assert p._log_health["swallowed_exceptions"] == 25
    assert p._log_health["swallowed_by_fn"]["_boom"] == 25


def test_swallowed_logging_exceptions_are_counted_and_escalate():
    import contextlib, io
    p = importlib.reload(llm_proxy)
    _reset_log_health(p)

    @p._never_raises
    def always_fails():
        raise ValueError("nope")

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        for _ in range(10):
            always_fails()
    assert p._log_health["swallowed_exceptions"] == 10
    assert p._log_health["swallowed_by_fn"]["always_fails"] == 10
    # escalates at 10 — a pattern, not a one-off
    assert "persistently broken" in buf.getvalue()
    # ...and the caller never sees the exception
    assert always_fails() is None


def test_health_reports_logging_state_without_ever_degrading_status():
    """/health backs liveness, readiness AND startup probes. A logging fault must
    never restart or de-rotate a pod that is serving traffic fine."""
    import asyncio
    p = _reload(PROXY_KEY="testkey")
    _reset_log_health(p)
    for _ in range(30):
        p._emit({"type": "request"})
    p.check_log_balance()          # trips the imbalance path

    h = asyncio.run(p.health_check())
    assert h["status"] == "healthy", "logging health must not gate the probes"
    assert h["logging"]["imbalance_windows"] == 1
    assert h["logging"]["last_window"] == {"requests": 30, "responses": 0, "ratio": 0.0}
    assert "swallowed_exceptions" in h["logging"]
    assert h["logging"]["buffer_depth"] == 30


# ---------------------------------------------------------------------------
# GET /v1/models — discovery (#111)
# ---------------------------------------------------------------------------

def _fake_models_client(catalog, fail=()):
    """httpx.AsyncClient stand-in serving a {url: [ids]} catalog."""
    class _Resp:
        def __init__(self, ids): self._ids = ids
        def raise_for_status(self): pass
        def json(self): return {"data": [{"id": i} for i in self._ids]}
    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, headers=None, timeout=None):
            if url in fail:
                raise ConnectionError("boom")
            return _Resp(catalog.get(url, []))
    return _Client


def test_models_url_and_auth_derivation():
    p = importlib.reload(llm_proxy)
    assert p._models_url({"endpoint": "https://x/v1/chat/completions"}) == "https://x/v1/models"
    assert p._models_url({"endpoint": "https://x/v1", "models_endpoint": "https://y/list"}) == "https://y/list"
    # default is Bearer; Anthropic's compat path rejects that and needs x-api-key
    assert "Authorization" in p._models_headers({"api_key": "k"})
    h = p._models_headers({"api_key": "k", "models_auth": "x-api-key"})
    assert h["x-api-key"] == "k" and "anthropic-version" in h


def test_discovery_lists_only_what_this_deployment_would_actually_route():
    """The listing is filtered through get_provider_for_model itself, so it can
    never disagree with routing. Namespaced ids route to OpenRouter whether or
    not their vendor prefix is declared (#154), so they are all advertised there;
    an id that routes nowhere is advertised nowhere."""
    import asyncio
    from unittest.mock import patch

    p = importlib.reload(llm_proxy)
    catalog = {
        "https://ellm.nrp-nautilus.io/v1/models": ["qwen3", "glm-5", "deepseek-v4-flash", "qwen4-35b-a3b"],
        "https://openrouter.ai/api/v1/models": [
            "z-ai/glm-5.2",            # routes to openrouter (prefix)
            "~deepseek/x-latest",      # floating alias, also openrouter
            "google/gemini-3.7-flash", # undeclared vendor, namespaced fallback (#154)
        ],
        "https://vllm-nimbus.carlboettiger.info/v1/models": ["qwen4-35b-a3b"],
    }
    with patch.object(p.httpx, "AsyncClient", _fake_models_client(catalog)):
        cache = asyncio.run(p.refresh_models(force=True))

    by_provider = {}
    for m in cache["data"]:
        by_provider.setdefault(m["provider"], set()).add(m["id"])

    assert {"qwen3", "glm-5", "deepseek-v4-flash"} <= by_provider["nrp"]
    assert {"z-ai/glm-5.2", "~deepseek/x-latest",
            "google/gemini-3.7-flash"} <= by_provider["openrouter"]
    assert "google/gemini-3.7-flash" not in by_provider["nrp"]
    assert "anthropic" not in by_provider   # no direct provider since 2026-11-09
    # Both hosts serve "qwen4-35b-a3b": NRP keeps the name, DSE's copy is qwen4-nimbus.
    assert by_provider["nimbus"] == {"qwen4-nimbus"}
    assert "qwen4-35b-a3b" in by_provider["nrp"]


def test_unreachable_provider_degrades_instead_of_disappearing():
    """A provider that is down (gemma4-nimbus and qwen3-cirrus were both 503 when
    this was written) must keep its declared ids, then its last-known-good."""
    import asyncio
    from unittest.mock import patch

    p = importlib.reload(llm_proxy)
    dead = "https://vllm-cirrus.carlboettiger.info/v1/models"

    with patch.object(p.httpx, "AsyncClient", _fake_models_client({}, fail={dead})):
        cache = asyncio.run(p.refresh_models(force=True))
    g = cache["providers"]["vllm-cirrus"]
    assert g["status"] == "declared"
    assert g["count"] == 1 and "error" in g          # falls back to config's `qwen3-8`
    assert any(m["id"] == "qwen3-8" for m in cache["data"])

    # now it answers, then goes away again -> last-known-good is retained
    with patch.object(p.httpx, "AsyncClient", _fake_models_client({dead: ["qwen3-8"]})):
        asyncio.run(p.refresh_models(force=True))
    with patch.object(p.httpx, "AsyncClient", _fake_models_client({}, fail={dead})):
        cache = asyncio.run(p.refresh_models(force=True))
    assert cache["providers"]["vllm-cirrus"]["status"] == "stale"
    assert cache["providers"]["vllm-cirrus"]["count"] == 1


def test_models_endpoint_requires_the_proxy_key():
    import asyncio
    import pytest
    from fastapi import HTTPException
    from unittest.mock import patch

    p = _reload(PROXY_KEY="testkey")
    p.TIERS = None   # catalog-based listing under test, not tiers
    with patch.object(p.httpx, "AsyncClient", _fake_models_client({})):
        with pytest.raises(HTTPException) as ei:
            asyncio.run(p.list_models(authorization=None))
        assert ei.value.status_code == 401
        body = asyncio.run(p.list_models(authorization="Bearer testkey"))
    assert body["object"] == "list"
    assert isinstance(body["data"], list)
    # prefixes are surfaced: `z-ai/` is routable even with no enumerable id
    assert "z-ai/" in body["providers"]["openrouter"]["prefixes"]
    assert "ids" not in body["providers"]["openrouter"]   # internal detail stays internal


def test_models_are_cached_and_force_refresh_bypasses():
    import asyncio
    from unittest.mock import patch

    p = importlib.reload(llm_proxy)
    calls = {"n": 0}
    base = _fake_models_client({"https://ellm.nrp-nautilus.io/v1/models": ["qwen3"]})

    class _Counting(base):
        async def get(self, url, headers=None, timeout=None):
            calls["n"] += 1
            return await super().get(url, headers=headers, timeout=timeout)

    with patch.object(p.httpx, "AsyncClient", _Counting):
        asyncio.run(p.refresh_models(force=True))
        first = calls["n"]
        asyncio.run(p.refresh_models())          # within TTL -> no refetch
        assert calls["n"] == first
        asyncio.run(p.refresh_models(force=True))
        assert calls["n"] > first


def test_models_headers_survive_none_valued_config_keys():
    """build_provider_entry stores absent discovery overrides as None, so
    `.get(key, default)` never applies the default — it returns the stored None.
    That handed httpx a None header value and made Anthropic discovery fail with
    AttributeError against the live API. Regression guard."""
    p = importlib.reload(llm_proxy)
    entry = p.build_provider_entry({"endpoint": "https://api.anthropic.com/v1/chat/completions",
                                    "models_auth": "x-api-key"})
    assert entry["anthropic_version"] is None          # the trap
    h = p._models_headers({**entry, "api_key": "k"})
    assert h["anthropic-version"] == "2023-06-01"
    assert all(v is not None for v in h.values())


def test_namespaced_id_with_unlisted_vendor_routes_to_openrouter_not_nrp():
    """#154: `reflection/` is in no prefix list. It used to fall through to NRP
    and be answered by an NRP model under the wrong name."""
    p = importlib.reload(llm_proxy)
    assert p.NAMESPACED_DEFAULT_PROVIDER == "openrouter"
    for model in ("reflection/beam-1.0-501b-a23b", "meta/muse-spark-open",
                  "google/gemini-3.7-flash", "deepseek/deepseek-v4.1-flash-1214",
                  "~anthropic/claude-sonnet-latest"):
        assert p.get_provider_for_model(model)[0] == "openrouter", model
    # bare ids keep falling back to NRP; exact ids still beat everything
    assert p.get_provider_for_model("glm-5")[0] == "nrp"
    assert p.get_provider_for_model("qwen4-nimbus")[0] == "nimbus"
    assert p.get_provider_for_model("qwen4-35b-a3b")[0] == "nrp"     # NRP's copy
    assert p.get_provider_for_model("qwen3.8")[0] == "nimbus"
    assert p.get_provider_for_model("claude-sonnet-4-6")[0] == "nrp"   # no direct Anthropic


def test_namespaced_id_never_falls_back_to_default_provider():
    """With no namespaced fallback, a `vendor/model` id is a 400, not a guess."""
    p = importlib.reload(llm_proxy)
    assert p.resolve_namespaced_default_provider({}, {"nrp": {}}) is None
    assert p.resolve_namespaced_default_provider(
        {"namespaced_default_provider": None}, {"openrouter": {}}) is None
    p.NAMESPACED_DEFAULT_PROVIDER = None
    assert p.DEFAULT_PROVIDER == "nrp"
    try:
        p.get_provider_for_model("reflection/beam-1.0-501b-a23b")
    except p.UnknownModelError as e:
        assert "namespaced_default_provider" in str(e)
    else:
        raise AssertionError("namespaced id must not land on default_provider")
    # declared prefixes still route
    assert p.get_provider_for_model("z-ai/glm-5")[0] == "openrouter"


def test_disallowed_model_is_403_and_logged():
    import asyncio
    from fastapi import HTTPException
    p = _reload(PROXY_KEY="testkey")
    p.PRIMARY_KEY_TIER = "private"
    p._log_buffer.clear()

    class _FakeRequest:
        headers = {"origin": "https://app"}

    req = p.ChatRequest(model="openai/o3-pro", messages=[{"role": "user", "content": "hi"}])
    try:
        asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
    except HTTPException as e:
        assert e.status_code == 403
        assert "not available to private apps" in e.detail
    else:
        raise AssertionError("disallowed model must be refused")
    rows = [e for e in p._log_buffer if e.get("type") == "response"]
    assert rows and rows[-1]["provider"] == "disallowed"
    assert rows[-1]["origin"] == "https://app"


def test_max_tokens_default_and_ceiling():
    """#150: default only when the client sends none; client values clamped."""
    p = importlib.reload(llm_proxy)
    capped = {"default_max_tokens": 32768, "max_tokens_ceiling": 32768}
    assert p.effective_max_tokens(None, capped) == 32768
    assert p.effective_max_tokens(131072, capped) == 32768
    assert p.effective_max_tokens(500, capped) == 500
    assert p.effective_max_tokens(None, {}) is None      # NRP: provider default
    assert p.effective_max_tokens(900, {}) == 900


def test_max_tokens_forwarded_per_provider():
    or_cfg = {"endpoint": "http://upstream", "api_key": "k",
              "default_max_tokens": 32768, "max_tokens_ceiling": 32768}
    payload = _run_proxy_capture({"model": "z-ai/glm-5.2",
                                  "messages": [{"role": "user", "content": "hi"}]},
                                 provider=("openrouter", or_cfg))
    assert payload["max_tokens"] == 32768
    payload = _run_proxy_capture({"model": "z-ai/glm-5.2", "max_tokens": 200000,
                                  "messages": [{"role": "user", "content": "hi"}]},
                                 provider=("openrouter", or_cfg))
    assert payload["max_tokens"] == 32768
    payload = _run_proxy_capture({"model": "qwen3",
                                  "messages": [{"role": "user", "content": "hi"}]})
    assert "max_tokens" not in payload

def test_named_keys_parse_and_stay_backward_compatible():
    """#162: `name:key` entries are named; bare entries still work, with a
    fingerprint name; the legacy PROXY_KEY is "primary"."""
    f = llm_proxy.parse_client_keys
    keys = f("prod", "tpl:k-tpl, bare-key ,,", "# comment\nbench-carl:k-carl\n\nbad name:k-x\n")
    assert keys["prod"] == "primary"
    assert keys["k-tpl"] == "tpl"
    assert keys["k-carl"] == "bench-carl"
    assert keys["bare-key"].startswith("unnamed-") and "bare-key" not in keys["bare-key"]
    assert "k-x" not in keys          # malformed name is dropped, not accepted
    assert "" not in keys
    assert llm_proxy.compute_valid_keys("prod", "tpl:k-tpl") == frozenset({"prod", "k-tpl"})


def test_keys_file_reloads_on_change_and_revokes():
    """Revoking a key in the mounted file takes effect without a restart."""
    import tempfile, time as _t
    with tempfile.NamedTemporaryFile("w", suffix=".keys", delete=False) as fh:
        fh.write("tpl:k-tpl\npadus:k-padus\n")
        path = fh.name
    os.environ["PROXY_KEYS_FILE"] = path
    try:
        p = _reload(PROXY_KEY="prod")
        assert p.key_name_for("Bearer k-padus") == "padus"
        assert p.key_name_for("Bearer prod") == "primary"
        with open(path, "w") as fh:
            fh.write("tpl:k-tpl\n")
        os.utime(path, (_t.time() + 5, _t.time() + 5))
        assert p.key_name_for("Bearer k-padus") is None
        assert p.key_name_for("Bearer k-tpl") == "tpl"
        assert p.key_name_for("Bearer nope") is None
        assert p.key_name_for(None) is None
    finally:
        del os.environ["PROXY_KEYS_FILE"]
        os.unlink(path)
        _reload(PROXY_KEY="testkey")


def test_client_ip_logging_modes():
    p = importlib.reload(llm_proxy)
    h = {"x-real-ip": "203.0.113.7"}
    p.CLIENT_IP_LOG, p.CLIENT_IP_SALT = "hash", None
    assert p.client_ip_for_log(h) is None              # no salt -> nothing logged
    p.CLIENT_IP_SALT = "s1"
    hashed = p.client_ip_for_log(h)
    assert hashed and "203.0.113.7" not in hashed and len(hashed) == 16
    assert hashed == p.client_ip_for_log(h)            # stable, so it can be counted
    p.CLIENT_IP_SALT = "s2"
    assert p.client_ip_for_log(h) != hashed
    p.CLIENT_IP_LOG = "raw"
    assert p.client_ip_for_log(h) == "203.0.113.7"
    p.CLIENT_IP_LOG = "off"
    assert p.client_ip_for_log(h) is None
    assert p.client_ip_for_log({}) is None


def test_request_and_response_rows_carry_key_name_never_key():
    import asyncio
    from unittest.mock import patch
    os.environ["PROXY_KEYS_EXTRA"] = "tpl:secret-tpl-key"
    try:
        p = _reload(PROXY_KEY="testkey")
        p.CLIENT_IP_LOG, p.CLIENT_IP_SALT = "hash", "salt"
        p._log_buffer.clear()

        class _FakeResp:
            def raise_for_status(self):
                pass
            def json(self):
                return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

        class _FakeAsyncClient:
            def __init__(self, *a, **k):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *a):
                return False
            async def post(self, *a, **k):
                return _FakeResp()

        class _FakeRequest:
            headers = {"origin": "https://tpl.nrp-nautilus.io", "x-real-ip": "198.51.100.4"}

        req = p.ChatRequest(model="qwen3-small", messages=[{"role": "user", "content": "hi"}])
        with patch.object(p, "get_provider_for_model",
                          return_value=("nrp", {"endpoint": "http://upstream", "api_key": "k"})), \
             patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer secret-tpl-key"))
        rows = [e for e in p._log_buffer if e.get("type") in ("request", "response")]
        assert {r["type"] for r in rows} == {"request", "response"}
        for r in rows:
            assert r["key_name"] == "tpl"
            assert r["client_ip"] and r["client_ip"] != "198.51.100.4"
            assert "secret-tpl-key" not in json.dumps(r)
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_unknown_and_revoked_keys_get_the_same_401():
    import asyncio
    from fastapi import HTTPException
    p = _reload(PROXY_KEY="testkey")

    class _FakeRequest:
        headers = {}

    req = p.ChatRequest(model="qwen3", messages=[{"role": "user", "content": "hi"}])
    details = set()
    for auth in ("Bearer revoked-or-unknown", None, "Bearer "):
        try:
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization=auth))
        except HTTPException as e:
            assert e.status_code == 401
            details.add(e.detail)
        else:
            raise AssertionError("must be refused")
    assert len(details) == 1

def test_tiers_absent_allows_everything():
    """No `tiers` (cirrus, third-party configs) -> no model limits."""
    p = importlib.reload(llm_proxy)
    assert p.resolve_tiers({}) is None
    p.TIERS = None
    assert p.model_in_tier("openai/o3-pro", "public")
    assert p.model_in_tier("claude-opus-4-8", None)


def test_tier_lists_exact_prefix_and_unknown():
    p = importlib.reload(llm_proxy)
    p.TIERS = p.resolve_tiers({"tiers": {
        "public": {"models": ["deepseek-v4-flash", "qwen3"]},
        "private": {"default_model": "qwen3", "models": ["qwen3", "xiaomi/*"]}}})
    assert p.TIERS["public"]["default_model"] == "deepseek-v4-flash"   # first entry
    assert p.model_in_tier("qwen3", "public")
    assert not p.model_in_tier("xiaomi/mimo-v2.6-pro", "public")
    assert p.model_in_tier("xiaomi/mimo-v2.6-pro", "private")
    assert not p.model_in_tier("deepseek-v4-flash", "private")
    assert not p.model_in_tier("qwen3", "no-such-tier")


def test_shipped_tiers_close_what_the_november_prober_reached():
    """The 2026-11-07 prober reached openai/gpt-5.6-sol and claude-opus-4-8
    through a public app's relay. Neither tier may reach them now, and the
    public tier's only paid model is `deepseek-or`, on its own capped
    OpenRouter key (openrouter-public), never the main one."""
    p = importlib.reload(llm_proxy)
    for tier in ("public", "private"):
        for model in ("openai/gpt-5.6-sol", "claude-opus-4-8", "openrouter/zzz-no-such-model"):
            assert not p.model_in_tier(model, tier), (tier, model)
    assert p.TIERS["public"]["default_model"] == "deepseek-v4-flash"
    for m in p.tier_model_list("public"):
        assert m["provider"] in ("nrp", "nimbus", "nimbus2", "gemma4-nimbus",
                                 "openrouter-public"), m
    shipped = json.load(open(os.path.join(os.path.dirname(__file__), "config.json")))
    assert shipped["providers"]["openrouter-public"]["api_key_env"] == "OPENROUTER_PUBLIC_KEY"
    assert not p.model_in_tier("~deepseek/deepseek-flash-latest", "public")
    assert p.model_in_tier("~deepseek/deepseek-flash-latest", "private")


def test_key_tier_from_prefix_and_defaults():
    """`tier/name:key` sets the tier; unmarked keys are public; the shared
    PROXY_KEY keeps primary_key_tier during the migration."""
    os.environ["PROXY_KEYS_EXTRA"] = "private/tpl-internal:k-int,public/tpl:k-tpl,bench:k-bench"
    try:
        p = _reload(PROXY_KEY="prod")
        assert p.key_identity("Bearer k-int") == ("tpl-internal", "private")
        assert p.key_identity("Bearer k-tpl") == ("tpl", "public")
        assert p.key_identity("Bearer k-bench") == ("bench", "public")
        assert p.key_identity("Bearer prod") == ("primary", p.PRIMARY_KEY_TIER)
        assert p.key_name_for("Bearer k-int") == "tpl-internal"
        assert p.key_identity("Bearer nope") is None
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_identity_sets_the_tier_and_moving_it_keeps_the_key():
    """#266: `GET /v1/models` with one unchanged key follows the config line."""
    import asyncio
    os.environ["PROXY_KEYS_EXTRA"] = "app:k-app,public/marked:k-marked,private/other:k-other"
    try:
        p = _reload(PROXY_KEY="prod")
        lists = {}
        for tier in ("dse", "private"):
            p.IDENTITIES = p.resolve_identities(
                {"identities": {"app": tier, "marked": tier}}, p.TIERS)
            got = asyncio.run(p.list_models(authorization="Bearer k-app"))
            assert got["tier"] == tier
            assert got["default_model"] == p.TIERS[tier]["default_model"]
            lists[tier] = [m["id"] for m in got["data"]]
            assert p.key_identity("Bearer k-marked") == ("marked", tier)   # beats the prefix
            assert p.key_identity("Bearer k-other") == ("other", "private")  # not listed
        assert lists["dse"] != lists["private"]
        p.IDENTITIES = {}
        assert p.key_identity("Bearer k-app") == ("app", "public")
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_shipped_identities_leave_the_shared_schmidtdse_keys_alone():
    """One name on keys of three tiers: an entry would merge them (#266)."""
    os.environ["PROXY_KEYS_EXTRA"] = ",".join(
        f"{t}/schmidtdse:k-{t}" for t in ("public", "private", "bosl-private"))
    try:
        p = _reload(PROXY_KEY="testkey")
        for t in ("public", "private", "bosl-private"):
            assert p.key_identity(f"Bearer k-{t}") == ("schmidtdse", t)
        assert p.IDENTITIES["wyoming"] == "dse"
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_bad_identities_stop_the_proxy():
    p = _reload(PROXY_KEY="testkey")
    for bad in ({"app": "privte"}, {"private/app": "private"}, {"primary": "public"}):
        try:
            p.resolve_identities({"identities": bad}, p.TIERS)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{bad} must be rejected")
    assert p.resolve_identities({}, None) == {}


def test_overruled_prefix_is_reported_by_name_only():
    import contextlib, io
    p = _reload(PROXY_KEY="testkey")
    p.IDENTITIES = {"app": "private", "same": "public"}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        p.warn_overruled_prefixes({"k-1": "public/app", "k-2": "public/same", "k-3": "app"})
    assert out.getvalue().count("⚠️") == 1 and "public/app" in out.getvalue()
    assert "k-1" not in out.getvalue()
    _reload(PROXY_KEY="testkey")


def test_public_key_gets_403_and_row_carries_tier():
    import asyncio
    from fastapi import HTTPException
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl"
    try:
        p = _reload(PROXY_KEY="testkey")
        p._log_buffer.clear()

        class _FakeRequest:
            headers = {}

        req = p.ChatRequest(model="z-ai/glm-5.2", messages=[{"role": "user", "content": "hi"}])
        try:
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer k-tpl"))
        except HTTPException as e:
            assert e.status_code == 403
            assert "not available to public apps" in e.detail
            assert "deepseek-v4-flash" in e.detail
        else:
            raise AssertionError("public key must not reach a paid model")
        row = [e for e in p._log_buffer if e.get("type") == "response"][-1]
        assert (row["provider"], row["key_name"], row["tier"]) == ("disallowed", "tpl", "public")
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_models_endpoint_returns_the_callers_tier_list():
    import asyncio
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl,private/tpl-internal:k-tpl-internal"
    try:
        p = _reload(PROXY_KEY="testkey")
        pub = asyncio.run(p.list_models(authorization="Bearer k-tpl"))
        prv = asyncio.run(p.list_models(authorization="Bearer k-tpl-internal"))
        assert pub["tier"] == "public" and prv["tier"] == "private"
        assert pub["default_model"] == "deepseek-v4-flash"
        assert [m["id"] for m in pub["data"]][0] == "deepseek-v4-flash"
        assert sum(m["default"] for m in pub["data"]) == 1
        assert prv["default_model"] == "~deepseek/deepseek-flash-latest"
        assert "~deepseek/deepseek-flash-latest" not in {m["id"] for m in pub["data"]}
        assert "~deepseek/deepseek-flash-latest" in {m["id"] for m in prv["data"]}
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_each_tier_names_a_transcription_model():
    """`/v1/models` names the tier's transcription model beside `default_model`
    (#207); the tier may call it, but it is not listed as a chat model, and the
    private tier does not reach the public tier's gemma-small."""
    import asyncio
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl,private/coasts:k-coasts"
    try:
        p = _reload(PROXY_KEY="testkey")
        pub = asyncio.run(p.list_models(authorization="Bearer k-tpl"))
        prv = asyncio.run(p.list_models(authorization="Bearer k-coasts"))
        assert pub["transcription_model"] == "parakeet"
        assert prv["transcription_model"] == "parakeet"
        assert {"tier", "default_model"} <= set(prv)
        assert "parakeet" not in {m["id"] for m in prv["data"]}
        assert p.model_in_tier("parakeet", "private")
        assert not p.model_in_tier("gemma-small", "private")
        assert p.get_provider_for_model("parakeet")[0] == "whisper-cirrus"
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_transcription_model_inherits_through_extends():
    p = importlib.reload(llm_proxy)
    t = p.resolve_tiers({"tiers": {
        "base": {"models": ["qwen3"], "transcription_model": "parakeet"},
        "child": {"extends": "base"},
        "other": {"extends": "base", "transcription_model": "whisper-turbo"},
        "none": {"models": ["qwen3"]}}})
    assert t["child"]["transcription_model"] == "parakeet"
    assert t["other"]["transcription_model"] == "whisper-turbo"
    assert t["none"]["transcription_model"] is None


def _transcription_harness(p, text="Hello there."):
    """Fake upstream that records multipart posts and answers like speaches."""
    posts = []

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"text": text, "logprobs": None, "usage": None}

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, endpoint, json=None, headers=None, data=None, files=None):
            posts.append({"endpoint": endpoint, "json": json, "headers": headers,
                          "data": data, "files": files})
            return _Resp()

    return posts, _Client


def test_chat_request_to_a_transcription_model_becomes_an_upload():
    """The harness's transcription call (a chat request with an `input_audio`
    part) reaches whisper-cirrus as a multipart upload under the upstream id, and
    the transcript comes back as a chat completion under the proxy id (#207)."""
    import asyncio
    import base64
    from unittest.mock import patch
    os.environ["PROXY_KEYS_EXTRA"] = "private/coasts:k-coasts"
    try:
        p = _reload(PROXY_KEY="testkey")
        posts, client = _transcription_harness(p, text="  Hello there.  ")

        class _FakeRequest:
            headers = {"origin": "https://app"}

        audio = b"RIFF....WAVEfmt fake"
        req = p.ChatRequest(model="parakeet", max_tokens=500, messages=[
            {"role": "system", "content": "You are a speech-to-text transcriber."},
            {"role": "user", "content": [{"type": "input_audio", "input_audio": {
                "data": base64.b64encode(audio).decode(), "format": "wav"}}]}])
        p._log_buffer.clear()
        with patch.object(p.httpx, "AsyncClient", client), \
             patch.dict(p.PROVIDERS["whisper-cirrus"], {"api_key": "nk"}):
            result = asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer k-coasts"))
        (post,) = posts
        assert post["endpoint"].endswith("/v1/audio/transcriptions")
        assert post["json"] is None
        assert post["data"]["model"] == "istupakov/parakeet-tdt-0.6b-v3-onnx"
        assert post["files"]["file"] == ("audio.wav", audio, "audio/wav")
        assert post["headers"]["Authorization"] == "Bearer nk"
        assert "Content-Type" not in post["headers"]   # httpx sets the multipart boundary
        assert result["model"] == "parakeet"
        assert result["choices"][0]["message"] == {"role": "assistant", "content": "Hello there."}
        resp = [e for e in p._log_buffer if e.get("type") == "response"][-1]
        assert (resp["provider"], resp["model"], resp.get("error")) == ("whisper-cirrus", "parakeet", None)
        # The recording is not logged; its format and size are.
        reqrow = [e for e in p._log_buffer if e.get("type") == "request"][-1]
        assert base64.b64encode(audio).decode() not in json.dumps(reqrow)
        assert reqrow["user_message_this_turn"] == f"[input_audio wav, {len(audio)} bytes]"
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_transcription_model_without_audio_is_a_400():
    import asyncio
    from fastapi import HTTPException
    from unittest.mock import patch
    os.environ["PROXY_KEYS_EXTRA"] = "private/coasts:k-coasts"
    try:
        p = _reload(PROXY_KEY="testkey")
        posts, client = _transcription_harness(p)

        class _FakeRequest:
            headers = {}

        req = p.ChatRequest(model="parakeet", messages=[{"role": "user", "content": "hi"}])
        with patch.object(p.httpx, "AsyncClient", client), \
             patch.dict(p.PROVIDERS["whisper-cirrus"], {"api_key": "nk"}):
            try:
                asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer k-coasts"))
            except HTTPException as e:
                assert e.status_code == 400 and "input_audio" in e.detail
            else:
                raise AssertionError("a transcription model needs audio")
        assert posts == []
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_multimodal_request_is_logged_as_text():
    """A list-content message used to make log_request throw (the scrubber wants
    a string), so the request row was lost; now its text and placeholders are logged."""
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    p.log_request("nrp", "gemma-small", [{"role": "user", "content": [
        {"type": "text", "text": "What is in this picture?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}])
    (row,) = [e for e in p._log_buffer if e.get("type") == "request"]
    assert row["user_question"] == "What is in this picture?\n[image_url]"


def test_audio_data_urls_are_not_logged():
    """Audio sent as a `data:audio/...` URL (an `audio_url` part, as April 2026
    tests did) is not logged either; its size is."""
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    payload = "SUQzBAAAAAAjSFRDT04" * 50
    p.log_request("nrp", "gemma-small", [{"role": "user", "content": [
        {"type": "text", "text": "Please transcribe this."},
        {"type": "audio_url", "audio_url": {"url": "data:audio/mp3;base64," + payload}},
        {"type": "audio", "url": "data:audio/mp3;base64," + payload}]}])
    (row,) = [e for e in p._log_buffer if e.get("type") == "request"]
    assert payload not in json.dumps(row)
    assert row["user_question"] == "Please transcribe this.\n[audio_url]\n[audio]"
    stripped = p._without_audio([{"role": "user", "content": [
        {"type": "audio_url", "audio_url": {"url": "data:audio/mp3;base64," + payload}}]}])
    assert stripped[0]["content"][0]["audio_url"]["url"] == (
        f"data:audio/mp3;base64,[{len(payload) * 3 // 4} bytes removed]")


def test_extract_audio():
    p = importlib.reload(llm_proxy)
    assert p.extract_audio([{"role": "user", "content": "hi"}]) is None
    assert p.extract_audio([{"role": "user", "content": [
        {"type": "input_audio", "input_audio": {"data": "not base64!", "format": "wav"}}]}]) is None
    assert p.extract_audio([{"role": "user", "content": [
        {"type": "text", "text": "x"},
        {"type": "input_audio", "input_audio": {"data": "AAEC", "format": "MP3"}}]}]) == (b"\x00\x01\x02", "mp3")


def test_tier_limits_inherit_and_validate():
    p = importlib.reload(llm_proxy)
    t = p.resolve_tiers({"tiers": {
        "base": {"models": ["a"], "limits": {"messages": 10, "tools": 5}},
        "child": {"extends": "base", "limits": {"messages": 20}},
        "none": {"models": ["a"]}}})
    assert t["child"]["limits"] == {"messages": 20, "tools": 5}
    assert t["none"]["limits"] == {}
    for bad in ({"msgs": 1}, {"messages": 0}, {"messages": "10"}, {"messages": True}):
        try:
            p.resolve_tiers({"tiers": {"x": {"models": ["a"], "limits": bad}}})
        except ValueError:
            pass
        else:
            raise AssertionError(f"must reject {bad}")


def test_shipped_limits_are_the_164_numbers():
    p = importlib.reload(llm_proxy)
    assert p.tier_limits("public") == {"body_bytes": 8_000_000, "input_chars": 1_000_000,
                                       "messages": 200, "tools": 64}
    assert p.tier_limits("private") == {"body_bytes": 8_000_000, "input_chars": 3_000_000,
                                        "messages": 400, "tools": 64}
    for b in ("benchmark-free", "benchmark-paid"):
        assert p.tier_limits(b) == {"body_bytes": 16_000_000, "input_chars": 4_000_000,
                                    "messages": 1500, "tools": 64}
    assert p.tier_limits("no-such-tier") == {}


def test_over_limit_counts_text_not_audio():
    import base64
    p = importlib.reload(llm_proxy)
    p.TIERS = p.resolve_tiers({"tiers": {"t": {"models": ["a"], "limits": {
        "messages": 3, "tools": 2, "input_chars": 10}}}})
    ok = [{"role": "user", "content": "0123456789"}]
    assert p.over_limit("t", ok, None) is None
    assert "messages" in p.over_limit("t", ok * 4, None)
    assert "(tools)" in p.over_limit("t", ok, [{}, {}, {}])
    assert "(input_chars)" in p.over_limit("t", [{"role": "user", "content": "x" * 11}], None)
    voice = [{"role": "user", "content": [{"type": "input_audio", "input_audio": {
        "data": base64.b64encode(b"\0" * 100000).decode(), "format": "wav"}}]}]
    assert p.over_limit("t", voice, None) is None
    assert p.over_limit("unlimited", ok * 99, None) is None


def test_handler_refuses_too_many_messages_with_413():
    import asyncio
    from fastapi import HTTPException
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl"
    try:
        p = _reload(PROXY_KEY="testkey")

        class _FakeRequest:
            headers = {"origin": "https://app"}

        p._log_buffer.clear()
        req = p.ChatRequest(model="deepseek-v4-flash",
                            messages=[{"role": "user", "content": "hi"}] * 201)
        try:
            asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer k-tpl"))
        except HTTPException as e:
            assert e.status_code == 413
            assert e.detail == ("Request too large for public apps: 201 messages, "
                                "over the limit of 200 (messages).")
        else:
            raise AssertionError("201 messages must be refused for public")
        (row,) = [e for e in p._log_buffer if e.get("type") == "response"]
        assert (row["provider"], row["tier"], row["key_name"]) == ("too-large", "public", "tpl")
        assert not [e for e in p._log_buffer if e.get("type") == "request"]
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


import httpx as _httpx_real
_REAL_ASYNC_CLIENT = _httpx_real.AsyncClient   # tests patch httpx.AsyncClient for upstreams


def _asgi_post(p, body: bytes, headers: dict, chunked=False):
    """POST /v1/chat/completions through the real ASGI app (middleware included)."""
    import asyncio

    async def go():
        transport = _httpx_real.ASGITransport(app=p.app)
        async with _REAL_ASYNC_CLIENT(transport=transport, base_url="http://proxy") as c:
            if chunked:
                async def gen():
                    for i in range(0, len(body), 65536):
                        yield body[i:i + 65536]
                return await c.post("/v1/chat/completions", content=gen(), headers=headers)
            return await c.post("/v1/chat/completions", content=body, headers=headers)
    return asyncio.run(go())


def test_body_over_limit_is_refused_before_parsing():
    """A declared Content-Length over the tier's body_bytes is a 413 before the
    body is read; a chunked body is cut off at the limit; neither reaches the
    handler (the body below is not even valid JSON)."""
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl"
    try:
        p = _reload(PROXY_KEY="testkey")
        p.TIERS["public"]["limits"]["body_bytes"] = 1000
        p._log_buffer.clear()
        auth = {"Authorization": "Bearer k-tpl", "Content-Type": "application/json",
                "Origin": "https://app"}
        r = _asgi_post(p, b"x" * 1001, auth)
        assert r.status_code == 413
        assert r.json()["detail"] == ("Request too large for public apps: 1,001 bytes, "
                                      "over the limit of 1,000 (body_bytes).")
        r = _asgi_post(p, b"x" * 5000, auth, chunked=True)
        assert r.status_code == 413 and "more than 1,000 bytes" in r.json()["detail"]
        rows = [e for e in p._log_buffer if e.get("type") == "response"]
        assert [(e["provider"], e["tier"], e["origin"]) for e in rows] == [
            ("too-large", "public", "https://app")] * 2
        # unauthenticated: no tier, so no body limit; the handler's 401 answers
        r = _asgi_post(p, b"x" * 5000, {"Content-Type": "application/json"})
        assert r.status_code in (401, 422)
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_body_under_limit_reaches_the_handler_intact():
    """Under the limit, the middleware hands the whole body on, chunked or not."""
    import json as _json
    from unittest.mock import patch
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl"
    try:
        p = _reload(PROXY_KEY="testkey")
        p.TIERS["public"]["limits"]["body_bytes"] = 200_000
        seen = []

        class _Resp:
            def raise_for_status(self): pass
            def json(self):
                return {"model": "deepseek-v4-flash", "usage": {"completion_tokens": 1},
                        "choices": [{"message": {"role": "assistant", "content": "ok"}}]}

        class _Client:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def post(self, endpoint, json=None, headers=None):
                seen.append(json)
                return _Resp()

        text = "y" * 150_000
        body = _json.dumps({"model": "deepseek-v4-flash",
                            "messages": [{"role": "user", "content": text}]}).encode()
        auth = {"Authorization": "Bearer k-tpl", "Content-Type": "application/json"}
        with patch.object(p.httpx, "AsyncClient", _Client), \
             patch.dict(p.PROVIDERS["nrp"], {"api_key": "k"}):
            for chunked in (False, True):
                r = _asgi_post(p, body, auth, chunked=chunked)
                assert r.status_code == 200, r.text
        assert [m["messages"][0]["content"] for m in seen] == [text, text]
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


_SAMPLE_LEVELS = {
    "nrp": {"deepseek-v4-flash": {"none": {"reasoning_effort": "none"},
                                  "low": {"reasoning_effort": "low"},
                                  "medium": {"reasoning_effort": "high"},
                                  "high": {"reasoning_effort": "max"}},
            "qwen3": {"none": {"enable_thinking": False}, "high": {"enable_thinking": True}}},
    # nimbus2's copy of DeepSeek (the fallback) has no "none"
    "nimbus2": {"deepseek-nimbus": {"low": {"reasoning_effort": "low"},
                                    "high": {"reasoning_effort": "high"}}},
}


def _with_levels(p, default=None):
    for prov, table in _SAMPLE_LEVELS.items():
        p.PROVIDERS[prov] = dict(p.PROVIDERS[prov], reasoning_levels=table, api_key="k")
    if default:
        p.MODEL_SETTINGS["deepseek-v4-flash"] = dict(p.MODEL_SETTINGS["deepseek-v4-flash"],
                                                    reasoning_level=default)
    return p


def _capture_upstream(p, fail=()):
    """Fake upstream recording each payload; endpoints containing a `fail` needle 503."""
    posts = []

    class _Resp:
        def __init__(self, url, status): self.url, self.status_code, self.text, self.headers = url, status, "x", {}
        def raise_for_status(self):
            if self.status_code >= 400:
                req = p.httpx.Request("POST", self.url)
                raise p.httpx.HTTPStatusError("x", request=req,
                                              response=p.httpx.Response(self.status_code, text="x", request=req))
        def json(self):
            return {"model": "m", "usage": {"completion_tokens": 1},
                    "choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, endpoint, json=None, headers=None):
            posts.append((endpoint, json))
            return _Resp(endpoint, 503 if any(f in endpoint for f in fail) else 200)

    return posts, _Client


def _chat(p, client_cls, **body):
    import asyncio
    from unittest.mock import patch

    class _FakeRequest:
        headers = {"origin": "https://app"}

    req = p.ChatRequest(messages=[{"role": "user", "content": "hi"}], **body)
    with patch.object(p.httpx, "AsyncClient", client_cls):
        return asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))


def _served(p, **by_provider):
    """Pretend discovery has run: SERVED[provider] = the given ids."""
    p.SERVED.clear()
    for name, ids in by_provider.items():
        p.SERVED[name.replace("_", "-")] = {"ids": frozenset(ids), "fetched_iso": "t", "error": None}


def test_shipped_reasoning_levels():
    """Shipped levels (#214), each from the model's documented controls:
    inkling-2-mini passes none/low/medium/high through as vLLM's
    `reasoning_effort` (effort 0.2/0.7/0.9), default medium; none (effort 0,
    still thinks) is left out so the selector never reads as off. glm-5.3-flash
    honours only low and high; its template cannot turn thinking off and
    turns every other value (none included) into Max. It lists low, high and
    max, where max sends nothing so the server's Max applies, has no toggle, and
    defaults to max, which is what an unpicked request already got."""
    p = _reload(PROXY_KEY="testkey")
    with_levels = {(n, m) for n, c in p.PROVIDERS.items() for m in c["reasoning_levels"]}
    # Set once for the dse group, so every DSE host carries them.
    assert with_levels == {(h, m) for h in ("nimbus", "nimbus2", "nimbus3", "gemma4-nimbus")
                           for m in ("inkling-2-mini", "glm-5.3-flash")} | {
        ("nrp", m) for m in ("deepseek-v4-flash", "qwen3-small", "qwen3", "qwen4-35b-a3b",
                             "glm-5", "minimax-m2", "gpt-oss")} | {
        ("openrouter", "~deepseek/deepseek-flash-latest"), ("openrouter", "~deepseek/deepseek-flash-latest:nitro"),
        ("openrouter-public", "deepseek-or")}
    ink = p.PROVIDERS["nimbus3"]["reasoning_levels"]["inkling-2-mini"]
    # "none" is the template's lowest effort (0), not off, so it is not listed
    assert ink == {lvl: {"reasoning_effort": lvl} for lvl in ("low", "medium", "high")}
    glm = p.PROVIDERS["nimbus"]["reasoning_levels"]["glm-5.3-flash"]
    assert glm == {"low": {"reasoning_effort": "low"}, "high": {"reasoning_effort": "high"},
                   "max": {"server_default": True}}
    assert "glm-5.3-flash" not in p.PROVIDERS["nimbus"]["thinking_models"]   # no on/off exists
    assert {m: s["reasoning_level"] for m, s in p.MODEL_SETTINGS.items() if "reasoning_level" in s} \
        == {"inkling-2-mini": "medium", "glm-5.3-flash": "max", "deepseek-v4-flash": "low",
           "deepseek-nimbus": "low", "muse-glimmer-1.5": "high",
           "qwen3-small": "max", "qwen3": "max", "deepseek-or": "low",
           "~deepseek/deepseek-flash-latest": "low", "~deepseek/deepseek-flash-latest:nitro": "low",
           "glm-5": "max", "minimax-m2": "max", "gpt-oss": "medium"}
    _served(p, nimbus3={"inkling-2-mini"}, nimbus={"glm-5.3-flash"})
    for tier in ("public", "benchmark-free"):
        lst = {m["id"]: m.get("settings", {}) for m in p.tier_model_list(tier)}
        assert lst["inkling-2-mini"]["reasoning_levels"] == ["low", "medium", "high"]
        assert lst["inkling-2-mini"]["reasoning_level"] == "medium"
        assert lst["glm-5.3-flash"]["reasoning_levels"] == ["low", "high", "max"]
        for mid in ("inkling-2-mini", "glm-5.3-flash"):
            assert "reasoning_toggle" not in lst[mid], mid
        assert lst["glm-5.3-flash"]["reasoning_level"] == "max"


def test_reasoning_level_tables_are_validated():
    p = importlib.reload(llm_proxy)
    assert p.validate_reasoning_levels(_SAMPLE_LEVELS["nrp"]) is _SAMPLE_LEVELS["nrp"]
    assert p.validate_reasoning_levels({"m": {"max": {"server_default": True}}})
    for bad in ({"m": {"xhigh": {"reasoning_effort": "xhigh"}}},       # not a shared level
                {"m": {"low": {}}},                                   # translates to nothing
                {"m": {"max": {"server_default": False}}},
                {"m": {"max": {"server_default": True, "reasoning_effort": "max"}}},
                {"m": {"low": {"temperature": 0}}},                   # not a reasoning field
                {"m": {"low": {"enable_thinking": "yes"}}},
                {"m": {"low": {"reasoning_effort": 3}}},
                {"m": ["low"]}):
        try:
            p.validate_reasoning_levels(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"must reject {bad}")


def test_client_level_is_translated_for_the_route():
    p = _with_levels(_reload(PROXY_KEY="testkey"))
    posts, client = _capture_upstream(p)
    p._log_buffer.clear()
    _chat(p, client, model="deepseek-v4-flash", reasoning_level="medium")
    _chat(p, client, model="qwen3", reasoning_level="none")
    assert posts[0][1]["reasoning_effort"] == "high"                # medium -> high on NRP
    assert "chat_template_kwargs" not in posts[0][1]
    assert posts[1][1]["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in posts[1][1]
    reqs = [e for e in p._log_buffer if e.get("type") == "request"]
    assert [(e["reasoning_level"], e["reasoning_level_applied"], e["reasoning_level_source"])
            for e in reqs] == [("medium", "medium", "client"), ("none", "none", "client")]


def test_raw_fields_override_the_translation_and_suppress_the_default():
    p = _with_levels(_reload(PROXY_KEY="testkey"), default="low")
    posts, client = _capture_upstream(p)
    p._log_buffer.clear()
    # level + raw: the raw value wins
    _chat(p, client, model="deepseek-v4-flash", reasoning_level="medium", reasoning_effort="xhigh")
    # raw only (old glen sends enable_thinking: true): no default applied
    _chat(p, client, model="deepseek-v4-flash", enable_thinking=True)
    # nothing sent: the model's default applies
    _chat(p, client, model="deepseek-v4-flash")
    assert posts[0][1]["reasoning_effort"] == "xhigh"
    assert "reasoning_effort" not in posts[1][1]
    assert posts[2][1]["reasoning_effort"] == "low"
    reqs = [e for e in p._log_buffer if e.get("type") == "request"]
    assert [(e["reasoning_level"], e["reasoning_level_applied"], e["reasoning_level_source"])
            for e in reqs] == [("medium", "medium", "client"), (None, None, None), (None, "low", "default")]


def test_unknown_or_untranslatable_level_is_a_400_listing_the_levels():
    from fastapi import HTTPException
    p = _with_levels(_reload(PROXY_KEY="testkey"))
    posts, client = _capture_upstream(p)
    p._log_buffer.clear()
    cases = [("deepseek-v4-flash", "max", "Its levels: none, low, medium, high."),
             ("qwen3", "low", "Its levels: none, high."),
             ("glm-5", "low", "It has no reasoning levels")]
    for model, level, expect in cases:
        try:
            _chat(p, client, model=model, reasoning_level=level)
        except HTTPException as e:
            assert e.status_code == 400 and expect in e.detail, e.detail
        else:
            raise AssertionError(f"{model}/{level} must be refused")
    assert posts == []
    assert {e["provider"] for e in p._log_buffer if e.get("type") == "response"} == {"bad-reasoning-level"}


def test_fallback_that_cannot_translate_the_level_is_skipped():
    """deepseek-v4-flash falls back to deepseek-nimbus, whose table has no "none":
    with "none" the fallback is skipped (the NRP error stands); with "low" it is used."""
    from fastapi import HTTPException
    p = _with_levels(_reload(PROXY_KEY="testkey"))
    _served(p, nimbus2={"deepseek-nimbus"})
    posts, client = _capture_upstream(p, fail=("ellm.nrp",))
    try:
        _chat(p, client, model="deepseek-v4-flash", reasoning_level="none")
    except HTTPException as e:
        assert e.status_code == 502
    else:
        raise AssertionError("no route can serve 'none' once NRP fails")
    assert [ep for ep, _ in posts] == [p.PROVIDERS["nrp"]["endpoint"]]
    posts.clear()
    _chat(p, client, model="deepseek-v4-flash", reasoning_level="low")
    assert [ep for ep, _ in posts] == [p.PROVIDERS["nrp"]["endpoint"], p.PROVIDERS["nimbus2"]["endpoint"]]
    assert posts[1][1]["reasoning_effort"] == "low"


def test_models_list_advertises_levels_from_the_table():
    p = _with_levels(_reload(PROXY_KEY="testkey"), default="medium")
    p.MODEL_SETTINGS["qwen3"] = dict(p.MODEL_SETTINGS["qwen3"], reasoning_toggle=True,
                                     reasoning_level="low")       # "low" not in qwen3's table
    lst = {m["id"]: m for m in p.tier_model_list("benchmark-free")}
    ds = lst["deepseek-v4-flash"]["settings"]
    assert ds["reasoning_levels"] == ["none", "low", "medium", "high"]
    assert ds["reasoning_level"] == "medium"
    q = lst["qwen3"]["settings"]
    assert q["reasoning_levels"] == ["none", "high"]
    assert "reasoning_level" not in q and "reasoning_toggle" not in q
    assert "reasoning_levels" not in lst["glm-5"].get("settings", {})


def test_shipped_levels_for_nrp_models_that_always_think():
    """glm-5, minimax-m2 and gpt-oss can't stop thinking, so they list no `none`
    and no toggle, and a request with no level reaches the two whose default is
    `max` unchanged."""
    p = _reload(PROXY_KEY="testkey")
    p.PROVIDERS["nrp"] = dict(p.PROVIDERS["nrp"], api_key="k")
    lst = {m["id"]: m["settings"] for m in p.tier_model_list("benchmark-free")}
    for model, levels, default in (("glm-5", ["low", "high", "max"], "max"),
                                   ("minimax-m2", ["low", "medium", "high", "max"], "max"),
                                   ("gpt-oss", ["low", "medium", "high"], "medium")):
        assert lst[model]["reasoning_levels"] == levels
        assert lst[model]["reasoning_level"] == default
        assert "reasoning_toggle" not in lst[model]
        posts, client = _capture_upstream(p)
        _chat(p, client, model=model)
        _chat(p, client, model=model, reasoning_level="low")
        assert posts[0][1].get("reasoning_effort") == (None if default == "max" else default)
        assert posts[1][1]["reasoning_effort"] == "low"
        assert all("chat_template_kwargs" not in body for _, body in posts)


def test_schmidtdse_app_keys_have_a_signed_in_tier():
    """Every app whose own token make-secrets.sh issues is in `identities`, on a
    private-side tier; the BOSL apps are on BOSL's billing tier (#266)."""
    import re
    p = _reload(PROXY_KEY="testkey")
    script = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "schmidtdse", "make-secrets.sh")).read()
    apps = re.search(r'^APP_KEYS="([^"]+)"', script, re.M).group(1).split()
    assert {a: p.IDENTITIES[a] for a in apps} == {
        "bosl-high-seas-private": "bosl-private", "coasts": "bosl-private",
        "cacao-internal": "private", "tpl-internal": "private", "wallacea-internal": "private"}


def test_no_public_api_schema():
    p = importlib.reload(llm_proxy)
    assert p.app.openapi_url is None and p.app.docs_url is None and p.app.redoc_url is None

def _budget_proxy(budgets, store=None):
    p = importlib.reload(llm_proxy)
    p.BUDGETS = p.resolve_budgets({"budgets": budgets})
    p._budget_store = store or p.MemoryBudgetStore()
    return p


def test_budget_counters_by_tier_and_scope():
    p = _budget_proxy({"per_key": {"public": 100}, "per_client": {"public": 10, "private": 50}})
    assert p.budget_counters("public", "tpl", "ip1", "u1") == [("key:tpl", 100, "key"), ("client:ip1", 10, "client")]
    assert p.budget_counters("private", "coasts", "ip1", None) == [("client:ip1", 50, "client")]
    assert p.budget_counters("public", "tpl", None, None) == [("key:tpl", 100, "key")]
    p.BUDGETS = None
    assert p.budget_counters("public", "tpl", "ip1", "u1") == []


def test_budget_rolling_window_and_reset():
    import asyncio
    p = _budget_proxy({"window_hours": 24, "per_client": {"public": 1000}})
    c = p.budget_counters("public", "tpl", "ip1", None)
    t0 = 1_800_000_000
    asyncio.run(p.charge_budget(c, 600, now=t0))
    assert asyncio.run(p.check_budget(c, now=t0 + 60)) is None
    asyncio.run(p.charge_budget(c, 500, now=t0 + 3600))
    over = asyncio.run(p.check_budget(c, now=t0 + 7200))
    assert over and over[0] == "client" and over[1] == 1100 and over[2] == 1000
    assert over[3] == (int(t0 // 3600) + 24) * 3600        # first bucket ages out
    # 24h after the first charge, only the second (500) is left in the window
    assert asyncio.run(p.check_budget(c, now=t0 + 24 * 3600 + 1)) is None
    # address and key are separate counters: another address is untouched
    assert asyncio.run(p.check_budget(p.budget_counters("public", "tpl", "ip2", None), now=t0 + 7200)) is None


def test_budget_store_failure_fails_open():
    import asyncio

    class _Down:
        async def window(self, *a):
            raise ConnectionError("redis down")
        async def charge(self, *a):
            raise ConnectionError("redis down")

    p = _budget_proxy({"per_key": {"public": 1}}, store=_Down())
    c = p.budget_counters("public", "tpl", None, None)
    assert asyncio.run(p.check_budget(c)) is None
    asyncio.run(p.charge_budget(c, 10))       # must not raise


def test_redis_store_key_format():
    """The shared store writes tok:<scope>:<id>:<hour> with a TTL past the window."""
    import asyncio
    calls = []

    class _Pipe:
        def incrby(self, k, n): calls.append(("incrby", k, n))
        def expire(self, k, t): calls.append(("expire", k, t))
        async def execute(self): return []

    class _R:
        async def mget(self, keys):
            calls.append(("mget", tuple(keys)))
            return [b"7", None] * (len(keys) // 2)
        def pipeline(self, transaction=False): return _Pipe()

    store = llm_proxy.RedisBudgetStore.__new__(llm_proxy.RedisBudgetStore)
    store.r = _R()
    assert asyncio.run(store.window(["key:tpl"], [10, 11])) == [7, 0]
    asyncio.run(store.charge(["key:tpl", "client:ab"], 11, 5, 90000))
    assert ("mget", ("tok:key:tpl:10", "tok:key:tpl:11")) in calls
    assert ("incrby", "tok:client:ab:11", 5) in calls and ("expire", "tok:key:tpl:11", 90000) in calls


def _drive(p, model="qwen3-small", auth="Bearer k-tpl", headers=None, usage=None):
    import asyncio
    from unittest.mock import patch

    class _FakeResp:
        def raise_for_status(self): pass
        def json(self):
            return {"choices": [{"message": {"content": "ok"}}], "usage": usage or {}}

    class _FakeAsyncClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, *a, **k): return _FakeResp()

    class _FakeRequest:
        pass
    _FakeRequest.headers = headers or {}
    req = p.ChatRequest(model=model, messages=[{"role": "user", "content": "hi"}])
    with patch.object(p, "get_provider_for_model",
                      return_value=("nrp", {"endpoint": "http://upstream", "api_key": "k"})), \
         patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
        return asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization=auth))


def test_budget_enforced_end_to_end_with_429():
    from fastapi import HTTPException
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl"
    try:
        p = _reload(PROXY_KEY="testkey")
        p.BUDGETS = p.resolve_budgets({"budgets": {"per_key": {"public": 100}}})
        p._budget_store = p.MemoryBudgetStore()
        p._log_buffer.clear()
        _drive(p, usage={"prompt_tokens": 60, "completion_tokens": 50})   # 110 >= 100
        try:
            _drive(p)
        except HTTPException as e:
            assert e.status_code == 429
            assert "budget exceeded for this key" in e.detail
            assert int(e.headers["Retry-After"]) >= 60
        else:
            raise AssertionError("over-budget request must get 429")
        row = [e for e in p._log_buffer if e.get("type") == "response"][-1]
        assert row["provider"] == "budget-exceeded" and row["key_name"] == "tpl"
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_budget_counts_output_tokens_only_when_configured():
    from fastapi import HTTPException
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl"
    try:
        p = _reload(PROXY_KEY="testkey")
        p.BUDGETS = p.resolve_budgets({"budgets": {"count": "completion", "window_hours": 4,
                                                   "per_key": {"public": 100}}})
        p._budget_store = p.MemoryBudgetStore()
        # A huge prompt is free; only the 50 + 40 output tokens count.
        _drive(p, usage={"prompt_tokens": 100000, "completion_tokens": 50})
        _drive(p, usage={"prompt_tokens": 100000, "completion_tokens": 40})
        _drive(p, usage={"prompt_tokens": 100000, "completion_tokens": 20})   # 110 >= 100
        try:
            _drive(p)
        except HTTPException as e:
            assert e.status_code == 429
            assert "110 of 100 output tokens in 4h" in e.detail
        else:
            raise AssertionError("over-budget request must get 429")
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        _reload(PROXY_KEY="testkey")


def test_output_only_counters_are_separate_from_total_counters():
    p = _budget_proxy({"count": "completion", "per_client": {"public": 10}})
    assert p.budget_counters("public", "tpl", "ip1", None) == [("out/client:ip1", 10, "client")]
    import pytest
    with pytest.raises(ValueError):
        p.resolve_budgets({"budgets": {"count": "prompt"}})


def test_shipped_budgets_count_output_over_four_hours():
    p = _reload(PROXY_KEY="testkey")
    assert p.BUDGETS["count"] == "completion" and p.BUDGETS["window_hours"] == 4
    assert p.BUDGETS["per_client"]["public"] == 1000000


def test_denylist_blocks_key_client_and_user_live():
    import tempfile, time as _t
    from fastapi import HTTPException
    with tempfile.NamedTemporaryFile("w", suffix=".deny", delete=False) as fh:
        fh.write("# nothing yet\n")
        path = fh.name
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl"
    os.environ["DENYLIST_FILE"] = path
    try:
        p = _reload(PROXY_KEY="testkey")
        p.CLIENT_IP_LOG, p.CLIENT_IP_SALT = "hash", "salt"
        hdr = {"x-real-ip": "198.51.100.9", "x-forwarded-email": "Someone@Example.org"}
        _drive(p, headers=hdr)                                   # allowed
        ip_hash = p.client_ip_for_log(hdr)
        user_hash = p.user_for_log(hdr)
        assert user_hash and user_hash != ip_hash and "example" not in user_hash
        for entry in (f"client {ip_hash}", f"user {user_hash}", "key tpl"):
            with open(path, "w") as fh:
                fh.write(entry + "  # abuse 2026-11-08\n")
            os.utime(path, (_t.time() + 5, _t.time() + 5))
            try:
                _drive(p, headers=hdr)
            except HTTPException as e:
                assert e.status_code == 403 and e.detail == "Forbidden", entry
            else:
                raise AssertionError(f"{entry} must block")
            _t.sleep(0.01)
        rows = [e for e in p._log_buffer if e.get("provider") == "blocked"]
        assert rows and rows[-1]["key_name"] == "tpl"
    finally:
        del os.environ["PROXY_KEYS_EXTRA"], os.environ["DENYLIST_FILE"]
        os.unlink(path)
        _reload(PROXY_KEY="testkey")


def test_user_not_logged_without_salt():
    p = importlib.reload(llm_proxy)
    p.CLIENT_IP_SALT = None
    assert p.user_for_log({"x-forwarded-email": "a@b.org"}) is None

def test_shipped_shared_key_is_public():
    """Every glen-ops app has its own key (glen-ops#246); the shared PROXY_KEY
    must reach NRP models only until it is revoked."""
    p = importlib.reload(llm_proxy)
    assert p.PRIMARY_KEY_TIER == "public"
    assert not p.model_in_tier("z-ai/glm-5.2", p.PRIMARY_KEY_TIER)
    assert p.model_in_tier("deepseek-v4-flash", p.PRIMARY_KEY_TIER)


def test_glen_app_header_logged_as_sanitised_label():
    """X-Glen-App names the app when several share one namespace key. It is a
    label, so it is trimmed to a log-safe token and absent when not sent."""
    p = _reload()
    assert p.app_for_log({"x-glen-app": "tpl-ca"}) == "tpl-ca"
    assert p.app_for_log({"x-glen-app": ' bad"app\n<x> '}) == "badappx"
    assert p.app_for_log({"x-glen-app": "a" * 200}) == "a" * 64
    assert p.app_for_log({}) is None
    p._log_buffer.clear()
    p.log_request("nrp", "qwen3", [{"role": "user", "content": "hi"}], request_id="r1",
                  key_name="public/schmidtdse", app="tpl-ca")
    p.log_response("nrp", "qwen3", {"choices": [{"message": {"content": "ok"}}]}, 5,
                   request_id="r1", key_name="public/schmidtdse", app="tpl-ca")
    assert [e["app"] for e in p._log_buffer[-2:]] == ["tpl-ca", "tpl-ca"]




def test_shipped_benchmark_tiers_split_free_from_paid():
    """glen-benchmark's free runs (#175) use only NRP and DSE models, on the
    `benchmark-free` tier. Paid OpenRouter models are on `benchmark-paid`, a separate key, so a
    free run can never reach one. Neither tier has budget limits, so a long
    matrix is not cut off with a 429 midway."""
    p = _reload(PROXY_KEY="testkey")
    free, paid = p.TIERS["benchmark-free"], p.TIERS["benchmark-paid"]
    assert "benchmark" not in p.TIERS          # the transitional alias is gone
    for m in p.tier_model_list("benchmark-free"):
        assert m["provider"] in ("nrp", "nimbus", "nimbus2", "gemma4-nimbus", "nimbus3"), m
    for judge in ("deepseek-v4-flash", "glm-5", "qwen3"):   # glen's NRP judge panels
        assert p.model_in_tier(judge, "benchmark-free"), judge
    assert len(paid["models"]) == 8 and paid["auto"] == ()
    assert "amazon/ergo-1.0:nitro" in paid["models"] and not p.model_in_tier("amazon/ergo-1.0:nitro", "public")
    assert not set(paid["models"]) & set(free["models"])
    listed = {m["id"]: m["provider"] for m in p.tier_model_list("benchmark-paid")}
    assert set(listed.values()) == {"openrouter-benchmark"}, listed
    for tier in ("benchmark-free", "benchmark-paid"):
        assert p.budget_counters(tier, "glen-benchmark", "10.0.0.1", None) == []

def test_tier_extends_inherits_models_and_default():
    """`extends` puts the parent's models first, in order, then the tier's own;
    the default is inherited unless the tier sets one. Chains resolve."""
    p = importlib.reload(llm_proxy)
    tiers = p.resolve_tiers({"tiers": {
        "bench": {"extends": "private", "models": ["z-ai/glm-5.3-flash", "qwen3"]},
        "public": {"default_model": "qwen3", "models": ["deepseek-v4-flash", "qwen3"]},
        "private": {"extends": "public", "models": ["xiaomi/*", "deepseek-v4-flash"]},
        "both": {"extends": ["public", "other"], "default_model": "kimi", "models": ["kimi"]},
        "other": {"models": ["glm-5"]}}})
    assert tiers["private"]["models"] == ("deepseek-v4-flash", "qwen3", "xiaomi/*")
    assert tiers["private"]["default_model"] == "qwen3"
    assert tiers["bench"]["models"] == ("deepseek-v4-flash", "qwen3", "xiaomi/*", "z-ai/glm-5.3-flash")
    assert tiers["bench"]["default_model"] == "qwen3"
    assert tiers["both"]["models"] == ("deepseek-v4-flash", "qwen3", "glm-5", "kimi")
    assert tiers["both"]["default_model"] == "kimi"
    assert list(tiers) == ["bench", "public", "private", "both", "other"]   # config order


def test_tier_extends_rejects_cycles_and_unknown_parents():
    p = importlib.reload(llm_proxy)
    for tiers, msg in (({"a": {"extends": "b"}, "b": {"extends": "a"}}, "cycle"),
                       ({"a": {"extends": "nope", "models": ["qwen3"]}}, "unknown tier")):
        try:
            p.resolve_tiers({"tiers": tiers})
        except ValueError as e:
            assert msg in str(e), e
        else:
            raise AssertionError(f"must refuse: {tiers}")


def test_shipped_tiers_extend_without_changing_their_lists():
    """private is a short list of its own and does not extend public."""
    p = importlib.reload(llm_proxy)
    pub, prv = (p.TIERS[t]["models"] for t in ("public", "private"))
    assert prv == ("~deepseek/deepseek-flash-latest", "~deepseek/deepseek-flash-latest:nitro",
                   "deepseek-v4-flash", "qwen3", "deepseek-nimbus", "qwen4-35b-a3b",
                   "qwen4-nimbus", "amazon/ergo-1.0:nitro")
    assert p.route_for_tier("amazon/ergo-1.0:nitro", "private")[0] == "openrouter"
    assert p.route_for_tier("amazon/ergo-1.0:nitro", "benchmark-paid")[0] == "openrouter-benchmark"
    assert p.route_for_tier("qwen3", "private")[0] == "nrp"
    _served(p, nimbus3={"qwen4-nimbus"}, nimbus2={"deepseek-nimbus"})
    assert p.route_for_tier("qwen4-nimbus", "private")[0] == "nimbus3"
    assert p.route_for_tier("deepseek-nimbus", "private")[0] == "nimbus2"
    p.SERVED.clear()
    assert not p.model_in_tier("gemma", "private")
    # public is pruned to the benchmark's fast, accurate NRP models plus what DSE
    # hosts (2026-12-11).
    assert pub == ("deepseek-v4-flash", "deepseek-or", "qwen3-small", "qwen4-35b-a3b", "qwen3.8",
                   "qwen4-nimbus")
    for gone in ("glm-5", "kimi", "qwen3", "minimax-m2", "gemma"):
        assert not p.model_in_tier(gone, "public")
    # The bosl tiers take their parents' lists and limits until they
    # get models of their own; the public app never sees private's paid models.
    for bosl, parent in (("bosl-public", "public"), ("bosl-private", "private")):
        for field in ("models", "limits", "auto"):
            assert p.TIERS[bosl][field] == p.TIERS[parent][field]
    # BOSL's signed-in app opens on Ergo; the public one keeps its parent's default.
    assert p.TIERS["bosl-public"]["default_model"] == p.TIERS["public"]["default_model"]
    assert p.TIERS["bosl-private"]["default_model"] == "amazon/ergo-1.0:nitro"
    assert not p.model_in_tier("~deepseek/deepseek-flash-latest", "bosl-public")
    assert p.TIERS["private"]["auto"] == ()
    assert p.TIERS["public"]["default_model"] == "deepseek-v4-flash"
    assert p.TIERS["private"]["default_model"] == "~deepseek/deepseek-flash-latest"


def test_provider_override_bills_one_tier_to_its_own_key():
    """The same OpenRouter id goes to the benchmark's capped key for a
    benchmark-paid caller and to the main key for a private one. With the
    benchmark key unset, the call fails; it never falls back to the main key."""
    import asyncio
    from unittest.mock import patch
    import pytest
    p = _reload(PROXY_KEY="testkey")
    model = "amazon/ergo-1.0:nitro"
    assert p.route_for_tier(model, "private")[0] == "openrouter"
    assert p.route_for_tier(model, "benchmark-paid")[0] == "openrouter-benchmark"
    assert p.route_for_tier("deepseek-v4-flash", "benchmark-paid")[0] == "nrp"
    seen = []

    class _Resp:
        status_code, text, headers = 200, "", {}
        def raise_for_status(self): pass
        def json(self):
            return {"model": model, "usage": {"prompt_tokens": 1, "completion_tokens": 1},
                    "choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    class _Client:
        def __init__(self, *a, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, endpoint, json=None, headers=None):
            seen.append(headers["Authorization"])
            return _Resp()

    class _FakeRequest:
        headers = {"origin": "https://app"}

    req = p.ChatRequest(model=model, messages=[{"role": "user", "content": "hi"}])
    with patch.object(p.httpx, "AsyncClient", _Client), \
         patch.dict(p.PROVIDERS["openrouter"], {"api_key": "main"}):
        for tier, key in (("private", "main"), ("benchmark-paid", "capped")):
            p.PRIMARY_KEY_TIER = tier
            with patch.dict(p.PROVIDERS["openrouter-benchmark"], {"api_key": key if tier != "private" else None}):
                asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
        assert seen == ["Bearer main", "Bearer capped"]
        with patch.dict(p.PROVIDERS["openrouter-benchmark"], {"api_key": None}):
            with pytest.raises(p.HTTPException) as ei:
                asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
        assert ei.value.status_code == 500 and "OPENROUTER-BENCHMARK" in ei.value.detail
        assert seen == ["Bearer main", "Bearer capped"]


def test_provider_overrides_must_name_providers():
    import pytest
    p = importlib.reload(llm_proxy)
    with pytest.raises(ValueError, match="not a provider"):
        p.resolve_tiers({"providers": {"openrouter": {}}, "tiers": {
            "t": {"models": ["x"], "provider_overrides": {"openrouter": "nope"}}}})

def test_model_settings_in_models_list():
    """The top-level `models` map reaches GET /v1/models as `settings` on each
    entry; models without settings carry none; unknown keys pass through."""
    p = importlib.reload(llm_proxy)
    p.TIERS = p.resolve_tiers({"tiers": {"public": {"models": ["gemma", "qwen3"]}}})
    p.MODEL_SETTINGS = p.resolve_model_settings({"models": {
        "gemma": {"label": "Gemma", "max_tokens": 16384, "reasoning_toggle": True},
        "qwen3": {"label": "Qwen3", "future_knob": 1},
        "kimi": "not an object"}})
    assert "kimi" not in p.MODEL_SETTINGS
    listed = {m["id"]: m for m in p.tier_model_list("public")}
    assert listed["gemma"]["settings"] == {
        "label": "Gemma", "max_tokens": 16384, "reasoning_toggle": True}
    assert listed["qwen3"]["settings"]["future_knob"] == 1
    p.MODEL_SETTINGS = {}
    # with no hand settings, only the toggle derived from thinking_models is left
    assert p.tier_model_list("public")[0]["settings"] == {"reasoning_toggle": True}


def test_shipped_model_settings_cover_listed_models():
    """Every model with shipped settings is listed by some tier, and every
    public model has a label for the picker."""
    p = importlib.reload(llm_proxy)
    listed = {m for t in p.TIERS.values() for m in t["models"]}
    # plus what an automatic provider declares it may serve (#194)
    listed |= {m for t in p.TIERS.values() for a in t["auto"] for m in p.PROVIDERS[a]["models"]}
    assert set(p.MODEL_SETTINGS) <= listed
    for m in p.tier_model_list("public"):
        assert m.get("settings", {}).get("label"), m["id"]


if __name__ == "__main__":
    import sys
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception as e:
            failed += 1
            print(f"FAIL {fn.__name__}: {type(e).__name__}: {e}")
    sys.exit(1 if failed else 0)


# --- Served-model discovery and automatic tiers (#194) ------------------------

def test_auto_is_only_for_discovering_providers():
    import pytest
    p = importlib.reload(llm_proxy)
    providers = {"nimbus": {"discover_models": True}, "openrouter": {}}
    with pytest.raises(ValueError, match="openrouter"):
        p.resolve_tiers({"providers": providers,
                         "tiers": {"public": {"models": ["a"], "auto": ["openrouter"]}}})
    with pytest.raises(ValueError, match="nope"):
        p.resolve_tiers({"providers": providers,
                         "tiers": {"public": {"models": ["a"], "auto": ["nope"]}}})
    tiers = p.resolve_tiers({"providers": providers, "tiers": {
        "public": {"models": ["a"], "auto": ["nimbus"]},
        "private": {"extends": "public", "models": ["b"]}}})
    assert tiers["private"]["auto"] == ("nimbus",) and tiers["private"]["models"] == ("a", "b")


def test_shipped_config_discovers_only_self_hosted_providers():
    p = importlib.reload(llm_proxy)
    assert not p.PROVIDERS["openrouter"]["discover_models"]
    assert p.PROVIDERS["nrp"]["discover_models"] and p.PROVIDERS["nimbus"]["discover_models"]
    assert "nrp" not in p.TIERS["public"]["auto"]          # NRP is a curated subset
    assert set(p.TIERS["public"]["auto"]) <= {"nimbus", "nimbus2", "gemma4-nimbus", "nimbus3"}
    assert p.TIERS["benchmark-free"]["auto"] == p.TIERS["public"]["auto"]


def test_discovered_ids_route_before_prefixes():
    p = importlib.reload(llm_proxy)
    assert p.get_provider_for_model("nvidia/nemotron-x")[0] == "openrouter"
    _served(p, nimbus={"nvidia/nemotron-x", "nemotron-3.5-lightning"}, nimbus2={"deepseek-nimbus"})
    assert p.get_provider_for_model("nvidia/nemotron-x")[0] == "nimbus"
    assert p.get_provider_for_model("deepseek-nimbus")[0] == "nimbus2"   # declared ids still win
    p.SERVED.clear()


def test_declared_id_follows_its_model_to_the_host_serving_it():
    """glm-5.3-flash is declared on nimbus. When discovery shows nimbus serving
    something else and nimbus2 serving it, calls go to nimbus2 with nimbus2's
    reasoning levels. Unknown or still-serving pins keep the declared host."""
    p = importlib.reload(llm_proxy)
    p.SERVED.clear()
    assert p.get_provider_for_model("glm-5.3-flash")[0] == "nimbus"          # nothing known
    _served(p, nimbus={"glm-5.3-flash"}, nimbus2={"glm-5.3-flash"})
    assert p.get_provider_for_model("glm-5.3-flash")[0] == "nimbus"          # pin still served
    _served(p, nimbus={"qwen3.8"}, nimbus2={"glm-5.3-flash", "mimo-v2.6-flash"})
    assert p.get_provider_for_model("glm-5.3-flash")[0] == "nimbus2"
    assert p.get_provider_for_model("mimo-v2.6-flash")[0] == "nimbus2"
    assert p.model_levels("nimbus2", "glm-5.3-flash") == ["low", "high", "max"]
    assert p.model_has_thinking_switch("nimbus2", "mimo-v2.6-flash")
    _served(p, nimbus={"qwen3.8"}, nimbus2={"deepseek-nimbus"})
    assert p.get_provider_for_model("glm-5.3-flash")[0] == "nimbus"          # served nowhere: declared host
    p.SERVED.clear()


def test_automatic_tier_follows_what_the_server_serves():
    p = importlib.reload(llm_proxy)
    _served(p, nimbus={"nemotron-3.5-lightning"}, nimbus2={"deepseek-nimbus"},
            nrp={"deepseek-v4-flash", "glm-5", "kimi", "qwen3", "qwen3-small", "gpt-oss",
                 "minimax-m2", "gemma", "gemma-small", "cuda", "kubernetes"})
    assert p.model_in_tier("nemotron-3.5-lightning", "public")
    assert p.model_in_tier("nemotron-3.5-lightning", "benchmark-free")
    assert not p.model_in_tier("mimo-v2.6-flash", "public")                      # rotated out
    assert not p.model_in_tier("cuda", "public")                      # NRP is manual
    ids = [m["id"] for m in p.tier_model_list("public")]
    assert ids[0] == "deepseek-v4-flash" and {"nemotron-3.5-lightning", "deepseek-nimbus"} <= set(ids)
    assert "mimo-v2.6-flash" not in ids and "cuda" not in ids
    # The server rotates: the tier follows with no config change.
    _served(p, nimbus={"mimo-v2.6-flash"}, nimbus2={"deepseek-nimbus"})
    assert p.model_in_tier("mimo-v2.6-flash", "public") and not p.model_in_tier("nemotron-3.5-lightning", "public")
    p.SERVED.clear()


def test_unknown_served_list_keeps_declared_behavior():
    """Before a provider has ever answered, nothing is hidden or refused."""
    p = importlib.reload(llm_proxy)
    p.SERVED.clear()
    assert p.model_available("qwen4-nimbus", "nimbus") and p.model_available("typo-model", "nrp")
    assert "qwen4-35b-a3b" in [m["id"] for m in p.tier_model_list("public")]


def test_manual_model_not_served_is_hidden_unless_a_fallback_answers():
    p = importlib.reload(llm_proxy)
    _served(p, nrp={"glm-5"}, nimbus2={"deepseek-nimbus"})
    with_patch = {"nrp": dict(p.PROVIDERS["nrp"], api_key="k"),
                  "nimbus2": dict(p.PROVIDERS["nimbus2"], api_key="k")}
    from unittest.mock import patch
    with patch.dict(p.PROVIDERS, with_patch):
        ids = [m["id"] for m in p.tier_model_list("public")]
        assert "deepseek-v4-flash" in ids        # unserved, but its fallback is served
        assert "qwen3-small" not in ids          # unserved, no fallback
        _served(p, nrp={"glm-5"}, nimbus2=set())
        assert "deepseek-v4-flash" not in [m["id"] for m in p.tier_model_list("public")]
    p.SERVED.clear()


def test_unserved_model_is_a_logged_404():
    import pytest
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    _served(p, nrp={"glm-5"})
    posts, run = _fallback_harness(p)
    with pytest.raises(p.HTTPException) as ei:      # listed manually, no fallback
        run(p.ChatRequest(model="qwen3-small", messages=[{"role": "user", "content": "hi"}]))
    assert ei.value.status_code == 404 and "serves: glm-5" in ei.value.detail
    assert posts == []
    resp = [e for e in p._log_buffer if e["type"] == "response"]
    assert resp[0]["provider"] == "unavailable" and "not currently served" in resp[0]["error"]
    # Rotated off an automatic provider: the same 404, not a tier 403.
    _served(p, nimbus={"nemotron-3.5-lightning"})
    with pytest.raises(p.HTTPException) as ei:
        run(p.ChatRequest(model="qwen4-nimbus", messages=[{"role": "user", "content": "hi"}]))
    assert ei.value.status_code == 404 and "serves: nemotron-3.5-lightning" in ei.value.detail
    p.SERVED.clear()


def test_unserved_model_goes_straight_to_a_served_fallback():
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    _served(p, nrp={"glm-5"}, nimbus2={"deepseek-nimbus"})
    posts, run = _fallback_harness(p)
    result = run(_ds_request(p))
    assert len(posts) == 1 and "nimbus2" in posts[0][0]
    assert result["model"] == "deepseek-nimbus"
    resp = [e for e in p._log_buffer if e["type"] == "response"]
    assert resp[0]["provider"] == "nimbus2"
    assert resp[0]["fallback_from"] == {"provider": "nrp", "model": "deepseek-v4-flash",
                                        "status": None, "error": "not currently served",
                                        "latency_ms": 0}
    p.SERVED.clear()


def test_keyless_provider_goes_straight_to_its_fallback():
    """`deepseek-or` runs on the capped public OpenRouter key. On a deployment
    without that Secret, its calls go to NRP's deepseek, as an unserved model's
    would, instead of a missing-key 500."""
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    posts, run = _fallback_harness(p)
    with patch.dict(p.PROVIDERS["openrouter-public"], {"api_key": None}):
        result = run(p.ChatRequest(model="deepseek-or", messages=[{"role": "user", "content": "hi"}]))
    assert len(posts) == 1 and "ellm.nrp" in posts[0][0]
    assert posts[0][1]["model"] == "deepseek-v4-flash"
    assert result["model"] == "deepseek-v4-flash"
    resp = [e for e in p._log_buffer if e["type"] == "response"]
    assert resp[0]["provider"] == "nrp"
    assert resp[0]["fallback_from"] == {"provider": "openrouter-public", "model": "deepseek-or",
                                        "status": None, "error": "no API key", "latency_ms": 0}


def test_capped_public_key_serves_the_latest_flash_and_falls_back_on_a_spent_cap():
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    posts, run = _fallback_harness(p, statuses={"openrouter.ai": 402})
    with patch.dict(p.PROVIDERS["openrouter-public"], {"api_key": "capped"}):
        run(p.ChatRequest(model="deepseek-or", messages=[{"role": "user", "content": "hi"}]))
    assert posts[0][1]["model"] == "~deepseek/deepseek-flash-latest"   # upstream alias
    assert "ellm.nrp" in posts[1][0]                                       # cap spent -> NRP
    resp = [e for e in p._log_buffer if e["type"] == "response"]
    assert resp[0]["provider"] == "nrp" and resp[0]["fallback_from"]["status"] == 402


def test_every_openrouter_call_requires_zero_data_retention():
    """Each OpenRouter route sends `zdr: true`, and a client's own block can add
    to it but not turn it off. Other backends get no `provider` field."""
    p = importlib.reload(llm_proxy)
    msgs = [{"role": "user", "content": "hi"}]
    routes = [n for n, c in p.PROVIDERS.items() if "openrouter.ai" in c["endpoint"]]
    assert set(routes) == {"openrouter", "openrouter-public", "openrouter-benchmark"}
    for name in routes:
        for block in (None, {"zdr": False, "sort": "price", "ignore": ["baidu"]}):
            req = p.ChatRequest(model="m", messages=msgs, provider=block)
            sent = p.build_upstream_call(req, name, p.PROVIDERS[name], "m", None)[2]["provider"]
            assert sent["zdr"] is True, name
            assert {"openai", "google-vertex", "google-ai-studio", "azure"} <= set(sent["ignore"]), name
            assert ("baidu" in sent["ignore"]) == bool(block and name == "openrouter")
            assert sent.get("sort") == ("price" if block and name == "openrouter" else None)
    req = p.ChatRequest(model="qwen3", messages=msgs, provider={"zdr": True})
    assert "provider" not in p.build_upstream_call(req, "nrp", p.PROVIDERS["nrp"], "qwen3", None)[2]


def test_no_tier_offers_openai_or_google_models_on_openrouter():
    p = importlib.reload(llm_proxy)
    for name, tier in p.TIERS.items():
        for model in tier["models"]:
            assert not model.lstrip("~").startswith(("openai/", "google/")), (name, model)


def test_app_tiers_follow_the_latest_flash_and_the_benchmark_stays_pinned():
    """Apps follow OpenRouter's floating DeepSeek Flash id, so a new checkpoint
    needs no edit; paid scores stay tied to a dated one (#263)."""
    p = importlib.reload(llm_proxy)
    dated = "deepseek/deepseek-v4.1-flash-1214"
    for tier in ("public", "private", "bosl-public", "bosl-private"):
        assert not p.model_in_tier(dated, tier), tier
    assert p.TIERS["benchmark-paid"]["default_model"] == dated
    assert not any("latest" in m for m in p.TIERS["benchmark-paid"]["models"])
    for tier in ("public", "private"):
        for m in p.tier_model_list(tier):
            if "openrouter" in m.get("label", "") and "DeepSeek" in m["label"]:
                assert "1214" not in m["label"] and "V4" not in m["label"]


def test_upstream_model_logged_only_when_it_differs():
    p = _reload()
    p._log_buffer.clear()
    body = {"choices": [{"message": {"content": "hi"}}]}
    p.log_response("openrouter", "~deepseek/deepseek-flash-latest", body, 1, upstream_model="deepseek/x-1214")
    p.log_response("nrp", "qwen3", body, 1, upstream_model="qwen3")
    p.log_response("nrp", "qwen3", body, 1)
    assert [e.get("upstream_model") for e in p._log_buffer] == ["deepseek/x-1214", None, None]


def test_upstream_model_survives_the_alias_rename():
    """The client sees `deepseek-or`; the log also keeps the checkpoint."""
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()
    posts, run = _fallback_harness(p)
    with patch.dict(p.PROVIDERS["openrouter-public"], {"api_key": "capped"}):
        out = run(p.ChatRequest(model="deepseek-or", messages=[{"role": "user", "content": "hi"}]))
    row = [e for e in p._log_buffer if e["type"] == "response"][0]
    assert row["model"] == "deepseek-or" and row["upstream_model"] == "~deepseek/deepseek-flash-latest"


def test_private_nitro_variant_routes_to_openrouter_unchanged():
    """OpenRouter's `:nitro` suffix (sort providers by throughput) is just part
    of the model id: it routes by the `~` prefix and is sent as is."""
    p = _reload(PROXY_KEY="testkey")
    nitro = "~deepseek/deepseek-flash-latest:nitro"
    assert p.model_in_tier(nitro, "private") and not p.model_in_tier(nitro, "public")
    assert p.get_provider_for_model(nitro)[0] == "openrouter"
    posts, run = _fallback_harness(p)
    run(p.ChatRequest(model=nitro, messages=[{"role": "user", "content": "hi"}]))
    assert "openrouter.ai" in posts[0][0] and posts[0][1]["model"] == nitro


def test_refresh_served_aliases_keeps_last_answer_and_skips_keyless():
    import asyncio
    from unittest.mock import patch
    p = importlib.reload(llm_proxy)
    p.SERVED.clear()
    answers = {"vllm-nimbus2": (["deepseek-v41-flash-1214"], None),
               "vllm-nimbus.": (["nemotron-3.5-lightning"], None)}

    async def fake_fetch(cfg, client, context=None, reasoning=None):
        for needle, ans in answers.items():
            if needle in cfg["endpoint"]:
                return ans
        return None, "ConnectError: down"

    keyed = {n: dict(p.PROVIDERS[n], api_key="k") for n in ("nimbus", "nimbus2", "gemma4-nimbus")}
    with patch.object(p, "_fetch_provider_models", fake_fetch), patch.dict(p.PROVIDERS, keyed):
        asyncio.run(p.refresh_served())
        assert p.served_ids("nimbus2") == {"deepseek-nimbus"}        # upstream alias reversed
        assert p.served_ids("nimbus") == {"nemotron-3.5-lightning"}
        assert p.served_ids("gemma4-nimbus") is None                 # never answered: unknown
        assert p.served_ids("openrouter") is None and p.served_ids("nrp") is None  # off / no key
        answers["vllm-nimbus."] = (None, "ReadTimeout")
        asyncio.run(p.refresh_served())
        assert p.served_ids("nimbus") == {"nemotron-3.5-lightning"}  # last good answer kept
        assert p.SERVED["nimbus"]["error"] == "ReadTimeout"
    p.SERVED.clear()


def test_discovery_records_max_model_len_under_the_proxy_id():
    """vLLM's `max_model_len` is kept per served model (#209), under the proxy
    id when the upstream id is aliased."""
    import asyncio
    from unittest.mock import patch
    p = importlib.reload(llm_proxy)
    p.SERVED.clear()

    class _Resp:
        def __init__(self, data): self._data = data
        def raise_for_status(self): pass
        def json(self): return {"data": self._data}

    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, headers=None, timeout=None):
            if "vllm-nimbus2" in url:
                return _Resp([{"id": "deepseek-v41-flash-1214", "max_model_len": 350000}])
            if "vllm-nimbus." in url:
                return _Resp([{"id": "glm-5.3-flash", "max_model_len": 262144}])
            return _Resp([{"id": "x"}])        # a server that reports no window

    keyed = {n: dict(p.PROVIDERS[n], api_key="k") for n in ("nimbus", "nimbus2", "gemma4-nimbus")}
    with patch.object(p.httpx, "AsyncClient", _Client), patch.dict(p.PROVIDERS, keyed):
        asyncio.run(p.refresh_served())
        assert p.served_context("nimbus2", "deepseek-nimbus") == 350000
        assert p.served_context("nimbus", "glm-5.3-flash") == 262144
        assert p.served_context("gemma4-nimbus", "x") is None
        assert p.served_context("nrp", "qwen3") is None
        lst = {m["id"]: m for m in p.tier_model_list("public")}
        assert lst["glm-5.3-flash"]["context_length"] == 262144
        assert lst["glm-5.3-flash"]["settings"] == {"label": "glm-5.3-flash (DSE)", "reasoning_levels": ["low", "high", "max"],
                                                     "reasoning_level": "max"}
        assert lst["deepseek-nimbus"]["context_length"] == 350000   # aliased upstream id
    p.SERVED.clear()


def test_models_list_carries_context_length_outside_settings():
    """`context_length` is the entry's own field (#209): from the `models` map,
    never inside `settings`, and absent when unknown."""
    import asyncio
    os.environ["PROXY_KEYS_EXTRA"] = "public/tpl:k-tpl,benchmark-paid/bp:k-bp,benchmark-free/bf:k-bf"
    try:
        p = _reload(PROXY_KEY="testkey")
        p.SERVED.clear()
        pub = {m["id"]: m for m in asyncio.run(p.list_models(authorization="Bearer k-tpl"))["data"]}
        assert pub["qwen3-small"]["context_length"] == 1000000
        assert pub["qwen3-small"]["settings"] == {
            "label": "qwen3-small (NRP)", "reasoning_level": "max",
            "reasoning_levels": ["none", "low", "medium", "max"]}
        bf = {m["id"]: m for m in asyncio.run(p.list_models(authorization="Bearer k-bf"))["data"]}
        assert "context_length" not in bf["gpt-oss"]                 # not known
        assert all("context_length" not in m.get("settings", {}) for m in pub.values())
        bp = {m["id"]: m for m in asyncio.run(p.list_models(authorization="Bearer k-bp"))["data"]}
        assert bp["minimax/minimax-m3.1-flash"]["context_length"] == 1048576
        assert bp["minimax/minimax-m3.1-flash"]["settings"] == {"label": "MiniMax M3.1 Flash (openrouter)"}
        # a configured value overrides what the server reports
        p.SERVED["nimbus2"] = {"ids": frozenset({"deepseek-nimbus"}), "error": None,
                               "fetched_iso": "", "context": {"deepseek-nimbus": 350000}}
        p.MODEL_SETTINGS["deepseek-nimbus"] = {"label": "x", "context_length": 7}
        entry = next(m for m in p.tier_model_list("public") if m["id"] == "deepseek-nimbus")
        assert entry["context_length"] == 7 and entry["settings"] == {"label": "x", "reasoning_toggle": True}
    finally:
        del os.environ["PROXY_KEYS_EXTRA"]
        p.SERVED.clear()
        _reload(PROXY_KEY="testkey")


# ---------------------------------------------------------------------------
# Per-tier upstream timeout (#190)
# ---------------------------------------------------------------------------

def test_tier_upstream_timeout_overrides_default_and_is_inherited():
    cfg = {"providers": {}, "tiers": {
        "public": {"models": ["a"]},
        "bench": {"models": ["a"], "upstream_timeout_seconds": 14400},
        "bench-child": {"extends": "bench", "models": ["b"]},
        "bench-short": {"extends": "bench", "upstream_timeout_seconds": 60},
    }}
    t = llm_proxy.resolve_tiers(cfg)
    assert t["public"]["upstream_timeout_seconds"] is None
    assert t["bench"]["upstream_timeout_seconds"] == 14400.0
    assert t["bench-child"]["upstream_timeout_seconds"] == 14400.0
    assert t["bench-short"]["upstream_timeout_seconds"] == 60.0


def test_tier_upstream_timeout_must_be_positive():
    import pytest
    with pytest.raises(ValueError):
        llm_proxy.resolve_tiers({"providers": {}, "tiers": {
            "x": {"models": ["a"], "upstream_timeout_seconds": 0}}})


def test_upstream_timeout_for_tier_changes_read_only():
    p = _reload(PROXY_KEY="testkey")
    assert p.upstream_timeout_for_tier("public") is p._UPSTREAM_TIMEOUT
    assert p.upstream_timeout_for_tier("no-such-tier") is p._UPSTREAM_TIMEOUT
    for tier in ("benchmark-free", "benchmark-paid"):
        t = p.upstream_timeout_for_tier(tier)
        assert t.read == 14400.0, tier
        assert (t.connect, t.write, t.pool) == (30.0, 30.0, 30.0)


# ---------------------------------------------------------------------------
# Request size on each request row (#164)
# ---------------------------------------------------------------------------

def test_input_chars_counts_text_parts_and_tool_arguments():
    msgs = [
        {"role": "system", "content": "abcde"},                                  # 5
        {"role": "user", "content": [{"type": "text", "text": "xyz"},           # 3
                                     {"type": "image_url", "image_url": {"url": "data:..."}}]},
        {"role": "assistant", "content": None,
         "tool_calls": [{"function": {"name": "query", "arguments": '{"a":1}'}}]},  # 7
        {"role": "tool", "tool_call_id": "t1", "content": "0123456789"},        # 10
        "not a dict",
    ]
    assert llm_proxy._input_chars(msgs) == 25
    assert llm_proxy._input_chars(None) == 0


def test_request_bytes_from_content_length():
    assert llm_proxy._request_bytes({"content-length": "1234"}) == 1234
    assert llm_proxy._request_bytes({}) is None
    assert llm_proxy._request_bytes({"content-length": "junk"}) is None


def test_request_row_logs_size_fields():
    p = _reload(LOG_CAPTURE_MODE="summary")
    p._log_buffer.clear()
    tools = [{"type": "function", "function": {"name": "query", "parameters": {}}}]
    p.log_request("nrp", "qwen3", [{"role": "user", "content": "hello"}], tools_count=1,
                  request_id="r1", request_bytes=999, tools=tools)
    e = p._log_buffer[-1]
    assert e["request_bytes"] == 999
    assert e["input_chars"] == 5
    assert e["tools_chars"] == len(json.dumps(tools, separators=(",", ":")))
    p._log_buffer.clear()
    p.log_request("nrp", "qwen3", [{"role": "user", "content": "hi"}], request_id="r2")
    e = p._log_buffer[-1]
    assert e["request_bytes"] is None and e["tools_chars"] == 0


def test_handler_passes_content_length_to_request_row():
    import asyncio
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey")
    p._log_buffer.clear()

    class _FakeResp:
        def raise_for_status(self):
            pass
        def json(self):
            return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

    class _FakeAsyncClient:
        def __init__(self, *a, **k):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def post(self, *a, **k):
            return _FakeResp()

    class _FakeRequest:
        headers = {"origin": "https://app", "content-length": "321"}

    req = p.ChatRequest(model="qwen3", messages=[{"role": "user", "content": "hi"}])
    with patch.object(p, "get_provider_for_model",
                      return_value=("nrp", {"endpoint": "http://upstream", "api_key": "k"})), \
         patch.object(p.httpx, "AsyncClient", _FakeAsyncClient):
        asyncio.run(p.proxy_chat(req, _FakeRequest(), authorization="Bearer testkey"))
    rows = [e for e in p._log_buffer if e.get("type") == "request"]
    assert rows[-1]["request_bytes"] == 321 and rows[-1]["input_chars"] == 2


def test_models_list_derives_reasoning_toggle_from_thinking_models():
    """`reasoning_toggle` comes from the listed route's `thinking_models`, not a
    hand list: on for a model with a thinking switch (listed or discovered), absent
    for one without, dropped for a model with levels, and a hand-set false wins."""
    p = _reload(PROXY_KEY="testkey")
    _served(p, nimbus={"qwen4-nimbus"}, nimbus3={"inkling-2-mini"},
            nimbus2={"deepseek-nimbus"})
    lst = {m["id"]: m for m in p.tier_model_list("benchmark-free")}
    for mid in ("gemma", "deepseek-nimbus", "qwen4-nimbus"):
        assert lst[mid]["settings"]["reasoning_toggle"] is True, mid
    for mid in ("glm-5", "minimax-m2", "inkling-2-mini"):                 # no thinking switch
        assert "reasoning_toggle" not in lst[mid].get("settings", {}), mid
    # a thinking switch, but levels: no toggle
    assert "reasoning_toggle" not in lst["deepseek-v4-flash"]["settings"]
    pub = {m["id"]: m for m in p.tier_model_list("public")}
    assert "reasoning_toggle" not in pub["deepseek-or"].get("settings", {})
    # none is written by hand: the models map is not the source
    assert not [m for m, s in p.MODEL_SETTINGS.items() if "reasoning_toggle" in s]
    # a hand-set false hides it
    p.MODEL_SETTINGS["gemma"] = dict(p.MODEL_SETTINGS["gemma"], reasoning_toggle=False)
    gemma = next(m for m in p.tier_model_list("benchmark-free") if m["id"] == "gemma")
    assert gemma["settings"]["reasoning_toggle"] is False
    # a model with levels gets the selector, not the toggle
    p = _with_levels(p)
    q = next(m for m in p.tier_model_list("benchmark-free") if m["id"] == "qwen3")["settings"]
    assert q["reasoning_levels"] == ["none", "high"] and "reasoning_toggle" not in q


# ---------------------------------------------------------------------------
# Provider groups: DSE models follow discovery, not a host pin
# ---------------------------------------------------------------------------

DSE_HOSTS = ("nimbus", "nimbus2", "nimbus3", "gemma4-nimbus")


def test_dse_group_expands_to_hosts_that_share_its_settings():
    p = importlib.reload(llm_proxy)
    assert p.PROVIDER_GROUPS == {"dse": list(DSE_HOSTS)}
    ids = set(p.PROVIDERS["nimbus"]["models"])
    assert {"qwen4-nimbus", "qwen3.8", "glm-5.3-flash", "inkling-2-mini",
            "deepseek-nimbus", "gemma4"} <= ids
    for host in DSE_HOSTS:
        c = p.PROVIDERS[host]
        assert c["group"] == "dse" and set(c["models"]) == ids and c["prefixes"] == []
        assert c["model_aliases"] == {"deepseek-nimbus": "deepseek-v41-flash-1214",
                                      "qwen4-nimbus": "qwen4-35b-a3b"}
        assert c["thinking_models"]["qwen4-nimbus"] == "enable_thinking"
        assert c["endpoint"].startswith(f"https://{'vllm-' if host != 'gemma4-nimbus' else ''}{host}.")
    for tier in ("public", "dse", "benchmark-free"):
        assert p.TIERS[tier]["auto"] == DSE_HOSTS


def test_dse_model_routes_to_whichever_host_serves_it_with_its_settings():
    """qwen4-nimbus moved from vllm-nimbus to vllm-nimbus3 on 2026-12-07 with
    no config change; it keeps its thinking switch there."""
    p = importlib.reload(llm_proxy)
    _served(p, nimbus={"qwen3.8"}, nimbus2={"glm-5.3-flash", "deepseek-nimbus"},
            nimbus3={"qwen4-nimbus"}, gemma4_nimbus=set())
    assert p.get_provider_for_model("qwen4-nimbus")[0] == "nimbus3"
    assert p.model_has_thinking_switch("nimbus3", "qwen4-nimbus")
    assert p.get_provider_for_model("glm-5.3-flash")[0] == "nimbus2"
    assert p.model_levels("nimbus2", "glm-5.3-flash") == ["low", "high", "max"]
    assert p.route_for_tier("qwen4-nimbus", "private")[0] == "nimbus3"
    ids = [m["id"] for m in p.tier_model_list("public")]
    assert {"qwen4-nimbus", "qwen3.8", "glm-5.3-flash"} <= set(ids)
    # Served nowhere: the first host answers "not currently served"; never NRP.
    assert p.get_provider_for_model("inkling-2-mini")[0] == "nimbus"
    assert not p.model_available("inkling-2-mini", "nimbus")
    p.SERVED.clear()


def test_dse_alias_follows_deepseek_to_another_host():
    """Any DSE host serving upstream `deepseek-v41-flash-1214` serves `deepseek-nimbus`,
    and calls there are renamed on the way out."""
    import asyncio
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey", NIMBUS_API_KEY="k")

    async def fake_fetch(cfg, client, contexts=None, reasoning=None):
        return (["deepseek-v41-flash-1214"] if "vllm-nimbus3" in cfg["endpoint"] else ["qwen3.8"]), None

    p.SERVED.clear()
    with patch.object(p, "_fetch_provider_models", fake_fetch):
        asyncio.run(p.refresh_served())
    assert p.served_ids("nimbus3") == {"deepseek-nimbus"}
    name, cfg = p.get_provider_for_model("deepseek-nimbus")
    assert name == "nimbus3" and cfg["model_aliases"]["deepseek-nimbus"] == "deepseek-v41-flash-1214"
    assert p.get_provider_for_model("deepseek-v4-flash")[0] == "nrp"
    p.SERVED.clear()


def test_provider_group_config_is_validated():
    import pytest
    ok = {"endpoints": {"a": "https://a/v1/chat/completions"}, "thinking_models": {"m": "x"}}
    out, groups = llm_proxy.expand_provider_groups({"g": ok, "solo": {"endpoint": "https://s"}})
    assert groups == {"g": ["a"]} and out["a"]["models"] == ["m"] and "solo" in out
    for bad in ({"g": {**ok, "endpoint": "https://x"}},
                {"g": {**ok, "endpoints": {}}},
                {"g": {**ok, "model_prefixes": ["x/"]}},
                {"a": {"endpoint": "https://a"}, "g": ok}):
        with pytest.raises(ValueError):
            llm_proxy.expand_provider_groups(bad)


def test_glm_max_level_sends_nothing_and_is_the_default():
    """glm-5.3-flash's `max` is the server's own default: picking it, or picking
    nothing, sends no reasoning field, so the request is what it was before the
    level existed. low and high are passed through."""
    p = _reload(PROXY_KEY="testkey")
    _served(p, nimbus2={"glm-5.3-flash"})
    posts, client = _capture_upstream(p)
    for level, sent in ((None, None), ("max", None), ("low", "low"), ("high", "high")):
        posts.clear()
        body = {"model": "glm-5.3-flash"}
        if level:
            body["reasoning_level"] = level
        _chat(p, client, **body)
        (endpoint, payload), = posts
        assert "vllm-nimbus2" in endpoint
        assert payload.get("reasoning_effort") == sent, level
        assert "chat_template_kwargs" not in payload, level
    # A raw reasoning_effort still overrides, and turns the default off.
    posts.clear()
    _chat(p, client, model="glm-5.3-flash", reasoning_effort="low")
    assert posts[0][1]["reasoning_effort"] == "low"
    p.SERVED.clear()


def test_dse_tier_offers_only_dse_models():
    """The `dse` tier is for apps that want no outside provider: DSE models only,
    listed or discovered, and no fallback that leaves DSE."""
    p = _reload(PROXY_KEY="testkey")
    t = p.TIERS["dse"]
    assert t["models"] == ("qwen3.8", "qwen4-nimbus", "deepseek-nimbus")
    assert t["default_model"] == "qwen4-nimbus"
    assert set(t["auto"]) == {"nimbus", "nimbus2", "nimbus3", "gemma4-nimbus"}
    _served(p, nimbus={"qwen3.8", "qwen4-nimbus"}, nimbus2={"mimo-v2.6-flash"},
            nimbus3=set(), nrp={"qwen4-35b-a3b", "deepseek-v4-flash"})
    ids = {m["id"]: m["provider"] for m in p.tier_model_list("dse")}
    assert ids == {"qwen3.8": "nimbus", "qwen4-nimbus": "nimbus", "mimo-v2.6-flash": "nimbus2"}
    assert all(p.PROVIDERS[prov]["group"] == "dse" for prov in ids.values())
    for outside in ("qwen4-35b-a3b", "deepseek-v4-flash", "deepseek-or",
                    "~deepseek/deepseek-flash-latest", "amazon/ergo-1.0:nitro"):
        assert not p.model_in_tier(outside, "dse"), outside
    # both qwen4 copies, each where its name says
    assert p.route_for_tier("qwen4-35b-a3b", "public")[0] == "nrp"
    assert p.route_for_tier("qwen4-nimbus", "public")[0] == "nimbus"
    # benchmark-free names NRP's copy; DSE's comes through auto
    assert p.route_for_tier("qwen4-35b-a3b", "benchmark-free")[0] == "nrp"
    assert p.route_for_tier("qwen4-nimbus", "benchmark-free")[0] == "nimbus"
    assert p.model_has_thinking_switch("nrp", "qwen4-35b-a3b")
    assert p.model_has_thinking_switch("nimbus", "qwen4-nimbus")
    p.SERVED.clear()


def test_nrp_deepseek_levels():
    """NRP deepseek-v4-flash (V4.1-Flash-1214) takes reasoning_effort low, high,
    xhigh, max or 1-100, and 400s on medium. It lists none (thinking off, the
    same as the toggle's off), low, high, and max, which sends no effort so the
    server's own default applies (it reasons more than high). The default is
    low: on the benchmark it took about half the time of the server's default
    for under 2 points of pass rate. The toggle's switch stays in thinking_models, so a
    raw enable_thinking still works, but the listing shows levels, not a toggle."""
    p = _reload(PROXY_KEY="testkey")
    ds = p.PROVIDERS["nrp"]["reasoning_levels"]["deepseek-v4-flash"]
    assert ds == {"none": {"enable_thinking": False}, "low": {"reasoning_effort": "low"},
                  "high": {"reasoning_effort": "high"}, "max": {"server_default": True}}
    assert "medium" not in ds                       # NRP's DeepSeek rejects it with a 400
    assert p.PROVIDERS["nrp"]["thinking_models"]["deepseek-v4-flash"] == "thinking"
    assert p.MODEL_SETTINGS["deepseek-v4-flash"]["reasoning_level"] == "low"
    _served(p, nrp={"deepseek-v4-flash"})
    for tier in ("public", "private"):
        lst = {m["id"]: m.get("settings", {}) for m in p.tier_model_list(tier)}
        assert lst["deepseek-v4-flash"]["reasoning_levels"] == ["none", "low", "high", "max"]
        assert "reasoning_toggle" not in lst["deepseek-v4-flash"]
        assert lst["deepseek-v4-flash"]["reasoning_level"] == "low"
    # What each level sends upstream
    for level, effort, kwargs in (("none", None, {"thinking": False}),
                                  ("low", "low", None), ("high", "high", None),
                                  ("max", None, None)):
        req = p.ChatRequest(model="deepseek-v4-flash", messages=[{"role": "user", "content": "hi"}],
                            reasoning_level=level)
        _, _, payload = p.build_upstream_call(req, "nrp", p.PROVIDERS["nrp"], "deepseek-v4-flash", level)
        assert payload.get("reasoning_effort") == effort, level
        assert payload.get("chat_template_kwargs") == kwargs, level


def test_nrp_qwen_and_openrouter_deepseek_levels():
    """Each level sends only an effort its server accepts (NRP's 400s and
    OpenRouter's catalog, 2026-12-30). A request that picks no level gets low on
    OpenRouter's DeepSeek and no reasoning field on the Qwen models. The
    benchmark's key has no table, so its calls never get the default."""
    p = _reload(PROXY_KEY="testkey")
    off, D = ("chat_template_kwargs", {"enable_thinking": False}), "~deepseek/deepseek-flash-latest"
    eff = lambda e: ("reasoning_effort", e)
    qwen38 = {"none": off, "low": eff("low"), "medium": eff("medium"), "max": None}
    ords = {lvl: eff(lvl) for lvl in ("none", "low", "high", "max")}
    for prov, model, tier, sends in (
            ("nrp", "qwen3-small", "public", qwen38), ("nrp", "qwen3", "private", qwen38),
            ("nrp", "qwen4-35b-a3b", "public",
             {"none": off, "low": eff("low"), "high": eff("high"), "max": eff("xhigh")}),
            ("openrouter", D, "private", ords), ("openrouter", D + ":nitro", "private", ords),
            ("openrouter-public", "deepseek-or", "public", ords)):
        listed = {m["id"]: m["settings"] for m in p.tier_model_list(tier)}[model]
        assert listed["reasoning_levels"] == list(sends), model
        assert "reasoning_toggle" not in listed
        unpicked = eff("low") if prov.startswith("openrouter") else None
        assert listed.get("reasoning_level") == {"qwen4-35b-a3b": None}.get(
            model, "low" if unpicked else "max")
        for level, want in [*sends.items(), (None, unpicked)]:
            req = p.ChatRequest(model=model, messages=[{"role": "user", "content": "hi"}],
                                reasoning_level=level)
            applied = p.resolve_reasoning_level(req)[0]
            payload = p.build_upstream_call(req, prov, p.PROVIDERS[prov], model, applied)[2]
            got = {k: payload[k] for k in ("reasoning_effort", "chat_template_kwargs") if k in payload}
            assert got == (dict([want]) if want else {}), (model, level)
    req = p.ChatRequest(model=D, messages=[{"role": "user", "content": "hi"}])
    payload = p.build_upstream_call(req, "openrouter-benchmark", p.PROVIDERS["openrouter-benchmark"],
                                    D, p.resolve_reasoning_level(req)[0])[2]
    assert "reasoning_effort" not in payload


# Trimmed from the DSE hosts' /v1/models on 2026-12-21.
_DS_1214 = {"id": "deepseek-v41-flash-1214", "max_model_len": 1048576,
            "capabilities": {"reasoning": True, "thinking_switch": True},
            "reasoning": {"default_enabled": True, "default_effort": "high",
                          "supported_efforts": ["max", "xhigh", "high", "medium", "low",
                                                "minimal", "none"]}}
_GLIMMER = {"id": "muse-glimmer-1.5", "context_length": 262144,
            "reasoning": {"supported_efforts": ["xhigh", "high", "medium", "low", "none"],
                          "default_effort": "high"}}


def test_advertised_levels_from_a_models_entry():
    """#252: a server's `reasoning.supported_efforts` becomes a levels table."""
    p = importlib.reload(llm_proxy)
    assert p.advertised_levels(_DS_1214) == {
        lvl: {"reasoning_effort": lvl} for lvl in ("none", "low", "medium", "high", "max")}
    glimmer = p.advertised_levels(_GLIMMER)
    assert glimmer["max"] == {"reasoning_effort": "xhigh"}           # top above high
    assert list(glimmer) == ["low", "medium", "high", "max"]         # no off switch, no none
    assert p.advertised_levels({"id": "qwen4-35b-a3b"}) == {}
    assert p.advertised_levels({"id": "x", "reasoning": {"supported_efforts": ["high"]}}) == \
        {"high": {"reasoning_effort": "high"}}
    assert p.advertised_levels({"id": "x", "reasoning": "yes"}) == {}


def test_discovered_levels_route_list_and_translate():
    """#252: discovery keeps advertised levels under the proxy id; they are listed
    and translated like configured ones, and a configured entry wins."""
    import asyncio
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey")
    p.SERVED.clear()
    glm = {"id": "glm-5.3-flash",
           "reasoning": {"supported_efforts": ["none", "low", "medium", "high"]}}

    class _Resp:
        def __init__(self, data): self._data = data
        def raise_for_status(self): pass
        def json(self): return {"data": self._data}

    class _Client:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def get(self, url, headers=None, timeout=None):
            if "vllm-nimbus2" in url:
                return _Resp([_DS_1214])
            if "vllm-nimbus3" in url:
                return _Resp([_GLIMMER])
            if "vllm-nimbus." in url:
                return _Resp([glm])
            return _Resp([{"id": "gemma4"}])

    keyed = {n: dict(p.PROVIDERS[n], api_key="k") for n in DSE_HOSTS}
    with patch.object(p.httpx, "AsyncClient", _Client), patch.dict(p.PROVIDERS, keyed):
        asyncio.run(p.refresh_served())
        assert p.model_levels("nimbus2", "deepseek-nimbus") == \
            ["none", "low", "medium", "high", "max"]                  # under the alias
        assert p.model_levels("nimbus3", "muse-glimmer-1.5") == ["low", "medium", "high", "max"]
        assert p.model_levels("nimbus", "glm-5.3-flash") == ["low", "high", "max"]  # config wins
        assert p.model_levels("gemma4-nimbus", "gemma4") == []
        assert p.served_context("nimbus3", "muse-glimmer-1.5") == 262144

        lst = {m["id"]: m for m in p.tier_model_list("public")}
        g = lst["muse-glimmer-1.5"]
        assert g["settings"]["reasoning_levels"] == ["low", "medium", "high", "max"]
        assert "reasoning_toggle" not in g["settings"]
        assert g["context_length"] == 262144

        req = p.ChatRequest(model="muse-glimmer-1.5", reasoning_level="max",
                            messages=[{"role": "user", "content": "hi"}])
        _, _, payload = p.build_upstream_call(req, "nimbus3", p.PROVIDERS["nimbus3"],
                                              "muse-glimmer-1.5", level="max")
        assert payload["reasoning_effort"] == "xhigh"
        _, _, payload = p.build_upstream_call(req, "nimbus", p.PROVIDERS["nimbus"],
                                              "glm-5.3-flash", level="max")
        assert "reasoning_effort" not in payload                      # server_default


def test_deepseek_nimbus_defaults_to_low_from_advertised_levels():
    """#252: deepseek-nimbus has no levels table; its levels come from discovery
    and its default `low` is listed and applied once they do."""
    p = _reload(PROXY_KEY="testkey")
    p.SERVED.clear()
    p.SERVED["nimbus2"] = {"ids": frozenset({"deepseek-nimbus"}), "fetched_iso": "t", "error": None,
                           "reasoning": {"deepseek-nimbus": p.advertised_levels(_DS_1214)}}
    s = {m["id"]: m.get("settings", {}) for m in p.tier_model_list("private")}["deepseek-nimbus"]
    assert s["reasoning_level"] == "low"
    req = p.ChatRequest(model="deepseek-nimbus", messages=[{"role": "user", "content": "hi"}])
    assert p.resolve_reasoning_level(req) == ("low", "default")
    _, _, payload = p.build_upstream_call(req, "nimbus2", p.PROVIDERS["nimbus2"],
                                          "deepseek-nimbus", level="low")
    assert payload["reasoning_effort"] == "low"


def test_muse_glimmer_label_and_default_high():
    """muse-glimmer-1.5's levels come from discovery; its default is high, the
    server's own default_effort, so a request with no level reasons as before."""
    p = _reload(PROXY_KEY="testkey")
    p.SERVED.clear()
    p.SERVED["nimbus3"] = {"ids": frozenset({"muse-glimmer-1.5"}), "fetched_iso": "t", "error": None,
                           "reasoning": {"muse-glimmer-1.5": p.advertised_levels(_GLIMMER)}}
    s = {m["id"]: m.get("settings", {}) for m in p.tier_model_list("public")}["muse-glimmer-1.5"]
    assert s["label"] == "muse-glimmer-1.5 (DSE)"
    assert s["reasoning_levels"] == ["low", "medium", "high", "max"]
    assert s["reasoning_level"] == "high"
    req = p.ChatRequest(model="muse-glimmer-1.5", messages=[{"role": "user", "content": "hi"}])
    _, _, payload = p.build_upstream_call(req, "nimbus3", p.PROVIDERS["nimbus3"],
                                          "muse-glimmer-1.5", level="high")
    assert payload["reasoning_effort"] == "high"


def _poll(p, answers):
    """One discovery poll; `answers` maps provider -> (ids, error)."""
    import asyncio
    from unittest.mock import patch
    async def fetch(cfg, client, context=None, reasoning=None):
        name = next(n for n, c in p.PROVIDERS.items() if c is cfg)
        return answers.get(name, (None, "ConnectError: refused"))
    with patch.object(p, "_fetch_provider_models", fetch):
        asyncio.run(p.refresh_served())


def test_models_of_a_dse_host_that_stays_down_are_dropped_until_it_returns():
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey", NIMBUS_API_KEY="k", NRP_API_KEY="k")
    clock = [1000.0]
    up = {"nrp": (["deepseek-v4-flash"], None), "nimbus": (["qwen4-35b-a3b"], None),
          "nimbus2": (["deepseek-v41-flash-1214"], None)}
    down = {"nimbus": up["nimbus"], "nrp": (None, "HTTPStatusError: 503"),
            "nimbus2": (None, "HTTPStatusError: 503")}
    listed = lambda: {m["id"] for m in p.tier_model_list("dse")}
    with patch.object(p.time, "monotonic", lambda: clock[0]):
        p.SERVED.clear()
        _poll(p, up)
        assert listed() == {"qwen4-nimbus", "deepseek-nimbus"}
        _poll(p, down)
        clock[0] += p._HOST_DOWN_SECONDS - 1
        _poll(p, down)
        assert "deepseek-nimbus" in listed()          # a short gap keeps the last list
        clock[0] += 1
        _poll(p, down)
        assert listed() == {"qwen4-nimbus"}
        assert not p.model_available("deepseek-nimbus", p.get_provider_for_model("deepseek-nimbus")[0])
        # NRP is not a group host: it keeps its last list.
        assert p.served_ids("nrp") == {"deepseek-v4-flash"}
        _poll(p, up)
        assert listed() == {"qwen4-nimbus", "deepseek-nimbus"}
        # The clock starts afresh after an answer.
        _poll(p, down)
        assert "deepseek-nimbus" in listed()


def test_a_dse_host_that_only_times_out_is_not_counted_as_down():
    from unittest.mock import patch
    p = _reload(PROXY_KEY="testkey", NIMBUS_API_KEY="k")
    clock = [1000.0]
    with patch.object(p.time, "monotonic", lambda: clock[0]):
        p.SERVED.clear()
        _poll(p, {"nimbus": (["qwen4-35b-a3b"], None)})
        for _ in range(3):
            clock[0] += p._HOST_DOWN_SECONDS
            _poll(p, {"nimbus": (None, "ReadTimeout: ")})
        assert p.served_ids("nimbus") == {"qwen4-nimbus"}


def test_decision_models_are_neither_listed_nor_chat_routable():
    p = _reload(PROXY_KEY="testkey", NIMBUS_API_KEY="k")
    p.SERVED.clear()
    _poll(p, {"nimbus": (["qwen4-35b-a3b"], None), "nimbus3": (["nemotron-3.5-decision"], None)})
    assert p.served_ids("nimbus3") == frozenset()
    del p.TIERS["test-any"]
    p.PRIMARY_KEY_TIER = "public"
    for tier in p.TIERS:
        assert "nemotron-3.5-decision" not in {m["id"] for m in p.tier_model_list(tier)}, tier
        assert not p.model_in_tier("nemotron-3.5-decision", tier), tier
    from fastapi.testclient import TestClient
    r = TestClient(p.app).post("/v1/chat/completions", headers={"Authorization": "Bearer testkey"},
                               json={"model": "nemotron-3.5-decision",
                                     "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 403


def test_replay_reasoning_is_listed_only_for_nrp_deepseek():
    """#274: every tier that lists NRP deepseek-v4-flash says so; no other model."""
    p = _reload(PROXY_KEY="testkey")
    p.SERVED.clear()
    offering = set()
    for tier in p.TIERS:
        for m in p.tier_model_list(tier):
            replay = m.get("settings", {}).get("replay_reasoning")
            if m["id"] == "deepseek-v4-flash":
                assert replay is True and m["provider"] == "nrp"
                offering.add(tier)
            else:
                assert replay is None, m["id"]
    assert offering == {"public", "private", "bosl-public", "bosl-private", "benchmark-free"}


def test_assistant_reasoning_is_forwarded_unchanged():
    p = _reload(PROXY_KEY="testkey")
    messages = [{"role": "user", "content": "hi"},
                {"role": "assistant", "content": None, "reasoning": "First, look.\n",
                 "tool_calls": [{"id": "1", "type": "function",
                                 "function": {"name": "f", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "1", "content": "ok"}]
    req = p.ChatRequest(model="deepseek-v4-flash", messages=json.loads(json.dumps(messages)))
    _, _, payload = p.build_upstream_call(req, "nrp", p.PROVIDERS["nrp"], "deepseek-v4-flash")
    assert payload["messages"] == messages

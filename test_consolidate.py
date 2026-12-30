"""Run the consolidation CronJobs' embedded Python against a bucket on disk.

Run: python test_consolidate.py   (or: python -m pytest test_consolidate.py)

The code under test is read out of the manifests, so this exercises what the
cluster runs. Only S3 is replaced: boto3 by a directory-backed stand-in, and
`s3://bucket/` in the SQL by that directory.
"""
import datetime
import json
import os
import re
import shutil
import sys
import tempfile
import textwrap
import types
from pathlib import Path

import duckdb

HERE = Path(__file__).parent


def script(job):
    text = (HERE / f"consolidate-{job}-cronjob.yaml").read_text()
    return textwrap.dedent(re.search(r"python - <<'PY'\n(.*?)\n +PY\n", text, re.S).group(1))


class DiskS3:
    def __init__(self, root):
        self.root = Path(root)

    def _keys(self, prefix):
        return sorted(k for k in (str(p.relative_to(self.root)) for p in self.root.rglob("*")
                                  if p.is_file()) if k.startswith(prefix))

    def get_paginator(self, _):
        return self

    def paginate(self, Bucket, Prefix="", Delimiter=None):
        keys = self._keys(Prefix)
        if Delimiter:
            tops = sorted({k.split("/")[0] + "/" for k in keys if "/" in k})
            return [{"CommonPrefixes": [{"Prefix": t} for t in tops]}]
        return [{"Contents": [{"Key": k} for k in keys]}]

    def head_object(self, Bucket, Key):
        if not (self.root / Key).is_file():
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")

    def upload_file(self, local, bucket, key):
        shutil.copyfile(local, self.root / key.removeprefix(f"{self.root}/"))

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            (self.root / o["Key"]).unlink()


def run_job(job, root):
    for d in ("consolidated", "sessions", "session-rollup"):
        for t in ("daily", "monthly"):
            (Path(root) / d / t).mkdir(parents=True, exist_ok=True)
    code = script(job).replace("s3://{BUCKET}", str(root)).replace("/tmp/reflatten", f"{root}/reflatten")
    code = re.sub(r'con\.execute\(f"""\s*CREATE SECRET.*?"""\)', "", code, flags=re.S)
    fake = types.ModuleType("boto3")
    fake.client = lambda *a, **k: DiskS3(root)
    saved = sys.modules.get("boto3")
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "x")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "x")
    sys.modules["boto3"] = fake
    try:
        exec(compile(code, f"consolidate-{job}", "exec"), {"__name__": "__main__"})
    finally:
        if saved is None:
            del sys.modules["boto3"]
        else:
            sys.modules["boto3"] = saved


APP = "https://tpl.nrp-nautilus.io"
# name, request fields, expected class
CALLS = [
    ("browser", {"origin": APP, "tier": "public", "app": "tpl"}, "live"),
    ("root-referer", {"origin": APP + "/", "tier": "public"}, "live"),
    ("before-keys", {"origin": APP, "client": "geo-agent/v3.13.1"}, "live"),
    ("glen-core", {"origin": APP, "client": "glen-core/v5.19.0"}, "live"),
    ("bench-tier", {"origin": APP, "tier": "benchmark-paid"}, "benchmark"),
    ("bench-no-origin", {"origin": None, "tier": "benchmark-free"}, "benchmark"),
    ("run-path", {"origin": APP + "/agent_runner_x1"}, "benchmark"),
    ("glen-test", {"origin": APP, "client": "glen-test/figures", "app": "tpl"}, "test"),
    ("probe", {"origin": APP, "client": "probe"}, "test"),
    ("verify", {"origin": APP, "client": "fix37-verify"}, "test"),
    ("localhost", {"origin": "http://localhost:18080", "app": "wyoming"}, "test"),
    ("no-origin", {"origin": None, "tier": "public", "app": "tpl"}, "test"),
]


def write_day(root, day):
    d = Path(root) / day
    d.mkdir(parents=True)
    rows = []
    for name, fields, _ in CALLS:
        base = {"request_id": f"{day}-{name}", "session_id": f"{day}-{name}", "client": None,
                "provider": "openrouter", "model": "m", "key_name": "k", **fields}
        rows.append({**base, "timestamp": f"{day}T10:00:00Z", "type": "request",
                     "message_count": 2, "tools_count": 0, "enable_thinking": None,
                     "user_question": "q", "user_message_this_turn": "q",
                     "tool_results_this_turn": None})
        rows.append({**base, "timestamp": f"{day}T10:00:05Z", "type": "response",
                     "latency_ms": 5000, "has_tool_calls": False, "has_content": True,
                     "content": "a", "tool_calls": None, "upstream_provider": "Novita",
                     "tokens": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2,
                                "cost": 0.5}})
    (d / "a.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\n")


NEW = ("traffic_class", "upstream_provider", "key_name", "tier")


def drop_new_columns(root):
    """Rewrite every Parquet file as it was before these columns existed."""
    for f in Path(root).rglob("*.parquet"):
        cols = [r[0] for r in duckdb.sql(f"DESCRIBE SELECT * FROM '{f}'").fetchall()]
        gone = [c for c in cols if c in NEW + ("glen_app", "upstream_providers_used")]
        duckdb.sql(f"CREATE OR REPLACE TABLE _old AS SELECT * EXCLUDE ({', '.join(gone)}) FROM '{f}'")
        duckdb.sql(f"COPY _old TO '{f}' (FORMAT PARQUET)")


def check(root):
    want = {name: cls for name, _, cls in CALLS}
    for tier, key in (("consolidated", "request_id"), ("sessions", "request_id"),
                      ("session-rollup", "session_key")):
        rows = duckdb.sql(f"SELECT {key}, traffic_class, upstream_provider "
                          f"FROM read_parquet('{root}/{tier}/**/*.parquet')").fetchall()
        assert rows, tier
        for rid, cls, _ in rows:
            assert cls == want[rid[11:]], (tier, rid, cls)
        assert {r[2] for r in rows} - {None} == {"Novita"}, tier
    apps = dict(duckdb.sql(f"SELECT session_key[12:], app FROM "
                           f"read_parquet('{root}/session-rollup/**/*.parquet')").fetchall())
    assert apps["before-keys"] == "tpl" and apps["localhost"] == "wyoming", apps
    assert apps["no-origin"] == "tpl", apps
    n, cost = duckdb.sql(f"SELECT count(*), sum(cost_usd) FROM "
                         f"read_parquet('{root}/session-rollup/**/*.parquet')").fetchall()[0]
    assert cost == n * 0.5


def test_daily_builds_and_rebuilds_old_schema():
    with tempfile.TemporaryDirectory() as root:
        day = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=1)).isoformat()
        write_day(root, day)
        run_job("daily", root)
        assert not list(Path(root).glob(f"{day}/*.jsonl"))
        check(root)
        drop_new_columns(root)
        run_job("daily", root)
        check(root)


def test_monthly_rolls_up_and_rebuilds_old_schema():
    with tempfile.TemporaryDirectory() as root:
        last = datetime.datetime.now(datetime.timezone.utc).date().replace(day=1) - datetime.timedelta(days=1)
        for d in (last, last - datetime.timedelta(days=1)):
            write_day(root, d.isoformat())
        run_job("daily", root)
        run_job("monthly", root)
        assert not list(Path(root).glob("*/daily/*.parquet"))
        check(root)
        drop_new_columns(root)
        run_job("monthly", root)
        check(root)


def test_traffic_class_is_the_same_in_both_jobs():
    found = [re.search(r'TRAFFIC_CLASS = """(.*?)"""', script(j), re.S).group(1)
             for j in ("daily", "monthly")]
    assert found[0] == found[1]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)

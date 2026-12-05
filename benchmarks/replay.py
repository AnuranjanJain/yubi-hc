"""Replay seeded call snapshots through HTTP and measure commits in PostgreSQL."""

import argparse
import asyncio
import json
import os
import platform
import random
import sys
import time
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import httpx
import psutil
import psycopg
from psycopg.rows import dict_row

from callaudit.samples import sample_calls

STATS = """
    SELECT count(*) AS accepted,
        count(*) FILTER (WHERE a.state = 'SUCCEEDED') AS audited,
        count(*) FILTER (WHERE a.state = 'FAILED') AS failed,
        count(*) FILTER (WHERE a.completed_at IS NULL) AS backlog,
        coalesce(sum(greatest(a.attempts - 1, 0)), 0)::bigint AS retries,
        percentile_cont(ARRAY[0.5, 0.95, 0.99]) WITHIN GROUP (
            ORDER BY extract(epoch FROM a.completed_at - a.created_at) * 1000
        ) FILTER (WHERE a.state = 'SUCCEEDED') AS latency_ms
    FROM call_revisions c JOIN audits a ON c.id = a.revision_id
    WHERE c.source = %s AND a.policy_version = c.initial_policy
"""


def sample_usage(source: str, pids: list[int]) -> tuple[int, int, dict[str, int]]:
    with psycopg.connect(os.environ["CALLAUDIT_DATABASE_URL"]) as connection:
        row = connection.execute(
            """SELECT count(*) FILTER (WHERE a.completed_at IS NULL),
                count(*) FILTER (WHERE a.completed_at IS NOT NULL)
            FROM call_revisions c JOIN audits a ON c.id = a.revision_id
            WHERE c.source = %s AND a.policy_version = c.initial_policy""",
            (source,),
        ).fetchone()
    assert row is not None
    memory: dict[str, int] = {}
    for pid in pids:
        try:
            process = psutil.Process(pid)
            children = process.children(recursive=True)
            total = process.memory_info().rss
            for child in children:
                with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                    total += child.memory_info().rss
            memory[str(pid)] = total
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return row[0], row[1], memory


async def run(args: argparse.Namespace) -> dict:
    source = f"bench-{uuid4().hex[:12]}"
    fixtures = tuple(call for call, _ in sample_calls().values())
    started = time.perf_counter()
    peak_backlog = 0
    memory: dict[str, int] = {}
    http_retries = 0
    generator = random.Random(args.seed)
    next_index = 0

    async def monitor() -> None:
        nonlocal peak_backlog
        while True:
            backlog, _, readings = await asyncio.to_thread(sample_usage, source, args.pid)
            peak_backlog = max(peak_backlog, backlog)
            for pid, rss in readings.items():
                memory[pid] = max(memory.get(pid, 0), rss)
            await asyncio.sleep(1)

    async def lane(client: httpx.AsyncClient) -> None:
        nonlocal http_retries, next_index
        while next_index < args.calls:
            index = next_index
            fixture = generator.choice(fixtures)
            next_index += 1
            if args.rate:
                await asyncio.sleep(max(0, started + index / args.rate - time.perf_counter()))
            call = fixture.model_copy(update={"source": source, "call_id": f"call-{index}"})
            for attempt in range(5):
                try:
                    response = await client.post(
                        "/api/v1/call-revisions",
                        content=call.model_dump_json(),
                        headers={"Content-Type": "application/json"},
                    )
                    if response.status_code in (200, 202):
                        break
                    if response.status_code not in (429, 503):
                        response.raise_for_status()
                except httpx.TransportError:
                    if attempt == 4:
                        raise
                if attempt == 4:
                    raise RuntimeError("HTTP admission retries exhausted")
                http_retries += 1
                await asyncio.sleep(0.2 * 2**attempt)

    sampling = asyncio.create_task(monitor())
    try:
        async with (
            httpx.AsyncClient(base_url=args.url, timeout=10) as client,
            asyncio.TaskGroup() as tasks,
        ):
            for _ in range(args.concurrency):
                tasks.create_task(lane(client))
        submitted = time.perf_counter()
        for _ in range(args.drain_timeout):
            backlog, finished, _ = await asyncio.to_thread(sample_usage, source, [])
            peak_backlog = max(peak_backlog, backlog)
            if finished == args.calls:
                break
            await asyncio.sleep(1)
    finally:
        sampling.cancel()
        with suppress(asyncio.CancelledError):
            await sampling
    finished_at = time.perf_counter()
    with psycopg.connect(os.environ["CALLAUDIT_DATABASE_URL"], row_factory=dict_row) as connection:
        stats = connection.execute(STATS, (source,)).fetchone()
        duplicate_count = connection.execute(
            """SELECT COALESCE(sum(n - 1), 0)::bigint AS count FROM (
                SELECT count(*) AS n FROM call_revisions c JOIN audits a ON a.revision_id = c.id
                WHERE c.source = %s GROUP BY c.call_id, c.revision, a.policy_version
            ) totals""",
            (source,),
        ).fetchone()
        assert stats is not None and duplicate_count is not None
    result = {
        "scenario": args.label,
        "source": source,
        "calls": args.calls,
        "seed": args.seed,
        "http_concurrency": args.concurrency,
        "arrival_rate_target": args.rate or None,
        "python": platform.python_version(),
        "os": platform.system(),
        "cpu": platform.processor(),
        "logical_cpus": os.cpu_count(),
        "ingestion_seconds": round(submitted - started, 3),
        "drain_seconds": round(finished_at - submitted, 3),
        "audit_per_second": round(stats["audited"] / (finished_at - started), 2),
        "peak_sampled_backlog": peak_backlog,
        "peak_sampled_rss_bytes_by_pid": memory,
        "rss_scope": "process tree working set sampled once per second",
        "http_retries": http_retries,
        "duplicates": duplicate_count["count"],
        **stats,
    }
    if not (stats["accepted"] == stats["audited"] == args.calls) or duplicate_count["count"]:
        print(json.dumps(result, indent=2), file=sys.stderr)
        raise SystemExit("Replay did not reconcile")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=100_000)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--rate", type=int, default=0, help="0 means unthrottled")
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--drain-timeout", type=int, default=1800)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--label", default="replay")
    parser.add_argument("--pid", nargs="*", type=int, default=[])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.calls < 1 or not 1 <= args.concurrency <= 64 or args.rate < 0:
        parser.error("use a positive call count, 1–64 lanes, and a nonnegative rate")
    result = json.dumps(asyncio.run(run(args)), indent=2) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    print(result, end="")


if __name__ == "__main__":
    main()

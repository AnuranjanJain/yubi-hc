"""Start a clean local schema and subprocesses for a reproducible benchmark run."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4

import psutil
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from replay import run

from callaudit.store import migrate
from callaudit.worker import DEFAULT_IDLE_POLL_SECONDS


def wait_until_ready(url: str, processes: list[subprocess.Popen]) -> None:
    for _ in range(80):
        if any(process.poll() is not None for process in processes):
            raise RuntimeError("A service exited before readiness. See benchmark process log.")
        try:
            with urlopen(f"{url}/healthz", timeout=1):
                return
        except URLError:
            time.sleep(0.25)
    raise RuntimeError("API was not ready after 20 seconds")


def stop(process: subprocess.Popen) -> None:
    if process.poll() is None:
        # The Windows venv redirector can own a separate Python process.
        children = []
        with suppress(psutil.NoSuchProcess):
            children = psutil.Process(process.pid).children(recursive=True)
        for child in reversed(children):
            with suppress(psutil.NoSuchProcess):
                child.terminate()
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        _, remaining = psutil.wait_procs(children, timeout=5)
        for child in remaining:
            with suppress(psutil.NoSuchProcess):
                child.kill()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, choices=(1, 2), required=True)
    parser.add_argument("--calls", type=int, default=100_000)
    parser.add_argument("--rate", type=int, default=0)
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--drain-timeout", type=int, default=1800)
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--idle-poll-seconds", type=float, default=DEFAULT_IDLE_POLL_SECONDS)
    parser.add_argument("--label", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.calls < 1 or not 1 <= args.concurrency <= 64 or args.rate < 0:
        parser.error("use a positive call count, 1–64 lanes, and a nonnegative rate")
    if not 0.01 <= args.idle_poll_seconds <= 5:
        parser.error("idle poll interval must be between 0.01 and 5 seconds")
    base = os.environ["CALLAUDIT_DATABASE_URL"]
    schema = f"bench_{uuid4().hex}"
    args.url = f"http://127.0.0.1:{args.port}"
    with psycopg.connect(base, autocommit=True) as admin, ExitStack() as services:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        services.callback(
            admin.execute,
            sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)),
        )
        os.environ["CALLAUDIT_DATABASE_URL"] = make_conninfo(
            base, options=f"-csearch_path={schema}"
        )
        migrate()
        log_path = Path(".local") / f"benchmark-{schema}.log"
        log_path.parent.mkdir(exist_ok=True)
        log = services.enter_context(log_path.open("w", encoding="utf-8"))
        commands = [
            [
                "uvicorn",
                "callaudit.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(args.port),
                "--no-access-log",
            ],
            *(
                [["callaudit.worker", "--idle-poll-seconds", str(args.idle_poll_seconds)]]
                * args.workers
            ),
        ]
        processes = []
        for command in commands:
            process = subprocess.Popen(
                [sys.executable, "-m", *command],
                stdout=log,
                stderr=log,
            )
            services.callback(stop, process)
            processes.append(process)
        wait_until_ready(args.url, processes)
        args.pid = [process.pid for process in processes]
        result = asyncio.run(run(args))
        result["workers"] = args.workers
        result["idle_poll_seconds"] = args.idle_poll_seconds
        result["processes"] = {"api": args.pid[0], "workers": args.pid[1:]}
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()

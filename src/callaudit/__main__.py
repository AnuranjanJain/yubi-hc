import argparse
import json
import time
from typing import cast
from urllib.request import Request, urlopen

from .samples import sample_calls
from .store import migrate


def demo(base_url: str) -> None:
    def send(path: str, body: bytes | None = None) -> dict[str, str | None]:
        request = Request(base_url + path, body, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=4) as response:
            return cast(dict[str, str | None], json.load(response))

    expected = {
        key: (send("/api/v1/call-revisions", call.model_dump_json().encode())["audit_id"], verdict)
        for key, (call, verdict) in sample_calls().items()
    }
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        for key, (audit_id, verdict) in list(expected.items()):
            audit = send(f"/api/v1/audits/{audit_id}")
            if audit["state"] == "FAILED":
                raise SystemExit(f"{key}: audit failed")
            if audit["state"] == "SUCCEEDED":
                if audit["verdict"] != verdict:
                    raise SystemExit(f"{key}: expected {verdict}, received {audit['verdict']}")
                print(f"{key}: {verdict}", flush=True)
                del expected[key]
        if not expected:
            return
        time.sleep(0.2)
    raise SystemExit(f"Timed out waiting for {', '.join(expected)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="CallAudit maintenance and sample verification")
    parser.add_argument("command", choices=("migrate", "demo"))
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    if args.command == "migrate":
        migrate()
    else:
        demo(args.url)


if __name__ == "__main__":
    main()

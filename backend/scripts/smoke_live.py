"""Verify a live deployment end to end. Standard library only, so it runs anywhere.

    python scripts/smoke_live.py --api https://api.example.com \
        --frontend https://app.example.com

    --api        backend base URL (required)
    --frontend   frontend URL; enables the CORS, SPA deep-link and header checks
    --origin     browser origin to test CORS with (defaults to --frontend)

Exit code 0 when every required check passes, 1 otherwise. A sleeping free-tier
backend is given up to --wake-timeout seconds to wake before the checks start.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

results: list[tuple[str, str, str]] = []  # (status, name, detail)


def record(ok: bool, name: str, detail: str = "", required: bool = True) -> bool:
    status = "PASS" if ok else ("FAIL" if required else "WARN")
    results.append((status, name, detail))
    print(f"{status}  {name}" + (f"  ({detail})" if detail else ""), flush=True)
    return ok


def fetch(url, method="GET", headers=None, timeout=30):
    """Return (status, headers, body). Status is None when the host is unreachable."""
    request = urllib.request.Request(url, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, {}, b""


def as_json(body: bytes):
    try:
        return json.loads(body)
    except ValueError:
        return None


def wake(api: str, wake_timeout: int) -> bool:
    """Poll /api/health/live until it answers 200 (a sleeping Render service needs ~1 min)."""
    started = time.monotonic()
    while True:
        status, _, _ = fetch(f"{api}/api/health/live", timeout=30)
        elapsed = time.monotonic() - started
        if status == 200:
            return record(True, "API is awake (/api/health/live)", f"{elapsed:.1f}s")
        if elapsed >= wake_timeout:
            return record(False, "API is awake (/api/health/live)", f"no 200 after {elapsed:.0f}s, last status {status}")
        time.sleep(5)


def check_api(api: str) -> None:
    status, _, body = fetch(f"{api}/api/health/ready", timeout=60)
    data = (as_json(body) or {}).get("data", {})
    record(status == 200 and data.get("db") == "connected", "Database reachable (/api/health/ready)", f"HTTP {status}")

    status, _, body = fetch(f"{api}/api/v1/dashboard")
    summary = (as_json(body) or {}).get("data") or {}
    record(status == 200 and "total_products" in summary, "Dashboard endpoint", f"HTTP {status}")
    record(
        summary.get("total_products", 0) > 0 and summary.get("total_orders", 0) > 0,
        "Demo data is present",
        f"{summary.get('total_products', 0)} products, {summary.get('total_orders', 0)} orders",
        required=False,
    )

    status, _, body = fetch(f"{api}/api/v1/products?limit=1")
    record(status == 200 and (as_json(body) or {}).get("success") is True, "Products list", f"HTTP {status}")

    status, _, body = fetch(f"{api}/api/v1/orders/999999999")
    record(status == 404 and (as_json(body) or {}).get("success") is False, "Missing order returns 404", f"HTTP {status}")


def check_cors(api: str, origin: str) -> None:
    preflight = {
        "Origin": origin,
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type",
    }
    status, headers, _ = fetch(f"{api}/api/v1/products", method="OPTIONS", headers=preflight)
    allowed = headers.get("access-control-allow-origin")
    record(allowed == origin, f"CORS allows the frontend origin ({origin})", f"HTTP {status}, allow-origin={allowed}")

    stranger = "https://not-allowed.invalid"
    status, headers, _ = fetch(f"{api}/api/v1/products", method="OPTIONS", headers={**preflight, "Origin": stranger})
    leaked = headers.get("access-control-allow-origin")
    record(leaked in (None, ""), "CORS rejects other origins", f"allow-origin={leaked}")


def check_frontend(frontend: str) -> None:
    status, headers, body = fetch(frontend)
    record(status == 200 and b'id="root"' in body, "Frontend loads", f"HTTP {status}")

    status, _, body = fetch(f"{frontend}/orders/1")
    record(status == 200 and b'id="root"' in body, "SPA deep link works (no 404 on refresh)", f"HTTP {status}")

    record(
        headers.get("x-content-type-options") == "nosniff",
        "Frontend security headers deployed (vercel.json)",
        required=False,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", required=True)
    parser.add_argument("--frontend")
    parser.add_argument("--origin")
    parser.add_argument("--wake-timeout", type=int, default=120)
    args = parser.parse_args()

    api = args.api.rstrip("/")
    frontend = args.frontend.rstrip("/") if args.frontend else None
    origin = (args.origin or frontend or "").rstrip("/")

    if wake(api, args.wake_timeout):
        check_api(api)
        if origin:
            check_cors(api, origin)
    if frontend:
        check_frontend(frontend)

    failed = [r for r in results if r[0] == "FAIL"]
    warned = [r for r in results if r[0] == "WARN"]
    print(f"\n{len(results) - len(failed) - len(warned)} passed, {len(warned)} warnings, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""MCP load/stress test against a running CRM (not part of pytest).

Fires concurrent JSON-RPC calls at POST /mcp with one credential and
reports throughput, p50/p95 latency and error rate as JSON. Read-only
by default (tools/list + resources/read crm://me/permissions); pass
--tool/--arguments for a specific tool. Mind the per-credential rate
limits (reads 120/min): bursts above that measure the limiter, which
is reported honestly as rate_limited errors, not hidden.

Usage:
  CRM_MCP_API_KEY=crm_live_... python3 scripts/mcp_load_test.py \
      --url https://crm.example.com/mcp --concurrency 10 --requests 100
  python3 scripts/mcp_load_test.py --url http://localhost:8000/mcp \
      --token <user-jwt> --tool crm_dashboard_summary \
      --arguments '{"business_id": "all"}'
"""
import argparse, json, os, statistics, sys, threading, time
import urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor


def percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1,
                max(0, int(pct / 100 * len(ordered) + 0.999) - 1))
    return round(ordered[index], 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("CRM_MCP_URL"),
                        help="MCP endpoint (or CRM_MCP_URL)")
    parser.add_argument("--key", default=os.environ.get("CRM_MCP_API_KEY"),
                        help="per-business API key (or CRM_MCP_API_KEY)")
    parser.add_argument("--token", default=os.environ.get("CRM_MCP_TOKEN"),
                        help="user bearer JWT instead of a key")
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--tool", help="tools/call this tool instead of "
                        "the default read mix")
    parser.add_argument("--arguments", default="{}",
                        help="JSON arguments for --tool")
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    token = args.key or args.token
    if not args.url or not token:
        parser.error("--url and --key/--token (or CRM_MCP_* env) required")
    try:
        tool_args = json.loads(args.arguments)
    except ValueError:
        parser.error("--arguments must be JSON")

    counter = threading.Lock()
    seq = [0]

    def payload():
        with counter:
            seq[0] += 1
            n = seq[0]
        if args.tool:
            return {"jsonrpc": "2.0", "id": n, "method": "tools/call",
                    "params": {"name": args.tool,
                               "arguments": tool_args}}
        if n % 2:
            return {"jsonrpc": "2.0", "id": n, "method": "tools/list",
                    "params": {}}
        return {"jsonrpc": "2.0", "id": n, "method": "resources/read",
                "params": {"uri": "crm://me/permissions"}}

    def one(_):
        body = json.dumps(payload()).encode()
        request = urllib.request.Request(
            args.url, data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {token}"})
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request,
                                        timeout=args.timeout) as resp:
                parsed = json.loads(resp.read() or b"{}")
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
            try:
                parsed = json.loads(exc.read() or b"{}")
            except ValueError:
                parsed = {}
        except Exception as exc:
            return {"ms": (time.monotonic() - started) * 1000,
                    "error": f"transport:{type(exc).__name__}"}
        error = None
        if isinstance(parsed, dict) and parsed.get("error"):
            error = (parsed["error"].get("data") or {}).get(
                "code") or f"http_{status}"
        elif status != 200:
            error = f"http_{status}"
        return {"ms": (time.monotonic() - started) * 1000,
                "error": error}

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        results = list(pool.map(one, range(args.requests)))
    elapsed = time.monotonic() - started
    latencies = [r["ms"] for r in results]
    errors = {}
    for r in results:
        if r["error"]:
            errors[r["error"]] = errors.get(r["error"], 0) + 1
    report = {
        "url": args.url, "requests": args.requests,
        "concurrency": args.concurrency,
        "tool": args.tool or "tools/list+resources/read mix",
        "elapsed_seconds": round(elapsed, 2),
        "requests_per_second": round(args.requests / elapsed, 1)
        if elapsed else None,
        "latency_ms": {"p50": percentile(latencies, 50),
                       "p95": percentile(latencies, 95),
                       "max": round(max(latencies), 1) if latencies
                       else None,
                       "mean": round(statistics.mean(latencies), 1)
                       if latencies else None},
        "errors": errors,
        "error_rate": round(sum(errors.values()) / args.requests, 4)
        if args.requests else None,
    }
    print(json.dumps(report, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())

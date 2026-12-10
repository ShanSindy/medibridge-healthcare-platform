"""Standard-library load and concurrency test for a LOCAL MediBridge server. No dependencies.

    MEDIBRIDGE_LOAD_PASSWORD=... python scripts/load_test.py --scenario read-mix --username NAME

For the Compose stack add --base-url http://127.0.0.1:8080/api.

Scenarios
  read-mix            concurrent authenticated GETs for --duration seconds; latency percentiles
  login-burst         wrong-password logins until the limiter answers 429; checks Retry-After
  concurrent-writers  many clients PUT the same appointment version at once, --rounds times;
                      exactly one must win each round and the rest must get 409 (no lost update)
  write-mix           each client creates a patient and an appointment, reschedules it, then
                      cancels it, for --duration seconds; latency per operation
  login-latency       successful logins, --attempts per client; needs the server's login limit
                      raised (RATE_LIMIT_LOGIN_PER_MINUTE=1000000) and goes in the report
  soak                read-mix repeated for --windows windows of --duration seconds each; reports
                      each window and the p95 drift from the first to the last window
  list-paging         latency of GET /audit-logs and /hl7/messages (limit 100) at each of
                      --offsets, to show how paging cost grows with depth

Safety: the target must be a loopback address (127.0.0.1, localhost or ::1). Use synthetic data
and a disposable or local database only. The password is read from the environment, never from
an argument, and is never printed. read-mix and concurrent-writers send authenticated traffic;
for sustained runs the server's general rate limit (default 300 per minute per client) must be
raised for the test, for example RATE_LIMIT_GENERAL_PER_MINUTE=1000000, and that change belongs
in the report. Results describe one machine and one run; they are not a performance guarantee.
"""

import argparse
import http.client
import json
import os
import statistics
import sys
import threading
import time
import urllib.parse
from collections import Counter
from datetime import UTC, datetime, timedelta

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
READ_PATHS = (
    "/patients?limit=50",
    "/providers?limit=50",
    "/appointments?limit=50&include_details=true",
    "/health",
    "/ready",
)


class Client:
    """One keep-alive connection per thread."""

    def __init__(self, base: str) -> None:
        parts = urllib.parse.urlsplit(base)
        if parts.hostname not in LOOPBACK:
            raise SystemExit("refused: the target must be a loopback address")
        self.host, self.port = parts.hostname, parts.port or 80
        self.prefix = parts.path.rstrip("/")  # "/api" behind the local proxy
        self.token: str | None = None
        self.conn = http.client.HTTPConnection(self.host, self.port, timeout=30)

    def call(self, method: str, path: str, body=None, form=None):
        headers, data = {}, None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        started = time.perf_counter()
        try:
            self.conn.request(method, self.prefix + path, body=data, headers=headers)
            response = self.conn.getresponse()
            raw = response.read()
            status, retry = response.status, response.getheader("Retry-After")
        except OSError, http.client.HTTPException:
            self.conn.close()
            self.conn = http.client.HTTPConnection(self.host, self.port, timeout=30)
            return 0, None, None, time.perf_counter() - started
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = None
        return status, payload, retry, time.perf_counter() - started


def login(base: str, username: str, password: str) -> str:
    status, payload, _, _ = Client(base).call(
        "POST", "/auth/login", form={"username": username, "password": password}
    )
    if status != 200 or not payload:
        raise SystemExit(f"login failed with status {status}")
    return payload["access_token"]


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(pct / 100 * (len(ordered) - 1)))]


def summarize(samples: list[tuple[str, int, float]], elapsed: float) -> dict:
    latencies = [s[2] for s in samples]
    by_route: dict[str, list[float]] = {}
    for route, _, took in samples:
        by_route.setdefault(route.split("?")[0], []).append(took)
    return {
        "requests": len(samples),
        "seconds": round(elapsed, 2),
        "requests_per_second": round(len(samples) / elapsed, 1) if elapsed else 0,
        "status_counts": dict(Counter(s[1] for s in samples)),
        "latency_ms": {
            "p50": round(percentile(latencies, 50) * 1000, 1),
            "p95": round(percentile(latencies, 95) * 1000, 1),
            "p99": round(percentile(latencies, 99) * 1000, 1),
            "max": round(max(latencies) * 1000, 1),
            "mean": round(statistics.fmean(latencies) * 1000, 1),
        },
        "by_route_p95_ms": {
            r: round(percentile(v, 95) * 1000, 1) for r, v in sorted(by_route.items())
        },
    }


def read_mix(args, token: str) -> dict:
    samples: list[tuple[str, int, float]] = []
    lock = threading.Lock()
    deadline = time.perf_counter() + args.duration

    def worker(index: int) -> None:
        client = Client(args.base_url)
        client.token = token
        local, step = [], index
        while time.perf_counter() < deadline:
            path = READ_PATHS[step % len(READ_PATHS)]
            status, _, _, took = client.call("GET", path)
            local.append((path, status, took))
            step += 1
        with lock:
            samples.extend(local)

    started = time.perf_counter()
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(args.concurrency)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    result = summarize(samples, time.perf_counter() - started)
    result["errors_5xx_or_network"] = sum(1 for s in samples if s[1] == 0 or s[1] >= 500)
    return result


def _timed(client, samples, label, method, path, body=None):
    status, payload, _, took = client.call(method, path, body)
    samples.append((label, status, took))
    return status, payload


def write_mix(args, token: str) -> dict:
    admin = Client(args.base_url)
    admin.token = token
    stamp = datetime.now(UTC).strftime("%H%M%S%f")
    samples: list[tuple[str, int, float]] = []
    lock = threading.Lock()
    deadline = time.perf_counter() + args.duration
    providers = []
    for i in range(args.concurrency):  # one provider per client: no scheduling conflicts
        _, provider, _, _ = admin.call(
            "POST",
            "/providers",
            {"first_name": "Load", "last_name": f"W{stamp}x{i}", "specialty": "Testing"},
        )
        providers.append(provider["id"])
    base = (datetime.now(UTC) + timedelta(days=60)).replace(microsecond=0)

    def worker(index: int) -> None:
        client = Client(args.base_url)
        client.token = token
        local: list[tuple[str, int, float]] = []
        n = 0
        while time.perf_counter() < deadline:
            n += 1
            status, patient = _timed(
                client,
                local,
                "POST /patients",
                "POST",
                "/patients",
                {
                    "first_name": "Load",
                    "last_name": f"M{stamp}x{index}x{n}",
                    "date_of_birth": "1990-01-01",
                    "gender": "unknown",
                },
            )
            if status not in (200, 201) or not patient:
                continue
            start = base + timedelta(hours=2 * (index * 100000 + n))
            status, appt = _timed(
                client,
                local,
                "POST /appointments",
                "POST",
                "/appointments",
                {
                    "patient_id": patient["id"],
                    "provider_id": providers[index],
                    "starts_at": start.isoformat(),
                    "ends_at": (start + timedelta(minutes=30)).isoformat(),
                    "reason": "load test",
                },
            )
            if status not in (200, 201) or not appt:
                continue
            path = f"/appointments/{appt['id']}"
            moved = start + timedelta(minutes=45)
            status, appt = _timed(
                client,
                local,
                "PUT /appointments/{id}",
                "PUT",
                path,
                {
                    "version": appt["version"],
                    "starts_at": moved.isoformat(),
                    "ends_at": (moved + timedelta(minutes=30)).isoformat(),
                    "status": "scheduled",
                    "reason": "moved",
                },
            )
            if status == 200 and appt:
                _timed(
                    client,
                    local,
                    "PATCH /appointments/{id}/cancel",
                    "PATCH",
                    path + "/cancel",
                    {"version": appt["version"]},
                )
        with lock:
            samples.extend(local)

    started = time.perf_counter()
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(args.concurrency)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    result = summarize(samples, time.perf_counter() - started)
    result["errors_5xx_or_network"] = sum(1 for s in samples if s[1] == 0 or s[1] >= 500)
    result["unexpected_4xx"] = sum(1 for s in samples if 400 <= s[1] < 500)
    return result


def login_latency(args) -> dict:
    password = os.environ["MEDIBRIDGE_LOAD_PASSWORD"]
    samples: list[tuple[str, int, float]] = []
    lock = threading.Lock()

    def worker() -> None:
        client = Client(args.base_url)
        local = []
        for _ in range(args.attempts):
            status, _, _, took = client.call(
                "POST", "/auth/login", form={"username": args.username, "password": password}
            )
            local.append(("POST /auth/login", status, took))
        with lock:
            samples.extend(local)

    started = time.perf_counter()
    threads = [threading.Thread(target=worker) for _ in range(args.concurrency)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    result = summarize(samples, time.perf_counter() - started)
    result["not_200"] = sum(1 for s in samples if s[1] != 200)
    return result


def soak(args, token: str) -> dict:
    windows = []
    for _ in range(args.windows):
        window = read_mix(args, token)
        windows.append(
            {
                "requests_per_second": window["requests_per_second"],
                "p50_ms": window["latency_ms"]["p50"],
                "p95_ms": window["latency_ms"]["p95"],
                "p99_ms": window["latency_ms"]["p99"],
                "errors": window["errors_5xx_or_network"],
                "status_counts": window["status_counts"],
            }
        )
    first, last = windows[0]["p95_ms"], windows[-1]["p95_ms"]
    return {
        "windows": windows,
        "p95_first_to_last_ratio": round(last / first, 2) if first else None,
        "errors_5xx_or_network": sum(w["errors"] for w in windows),
    }


def list_paging(args, token: str) -> dict:
    client = Client(args.base_url)
    client.token = token
    out: dict[str, list[dict]] = {}
    for route in ("/audit-logs", "/hl7/messages"):
        rows = []
        for offset in args.offsets:
            times = []
            status, total = 0, None
            for _ in range(5):
                status, payload, _, took = client.call("GET", f"{route}?limit=100&offset={offset}")
                times.append(took)
                if isinstance(payload, dict):
                    total = payload.get("total", total)
            rows.append(
                {
                    "offset": offset,
                    "status": status,
                    "total": total,
                    "median_ms": round(statistics.median(times) * 1000, 1),
                    "max_ms": round(max(times) * 1000, 1),
                }
            )
        out[route] = rows
    return {"paging": out}


def login_burst(args) -> dict:
    client = Client(args.base_url)
    statuses, retry_after = [], None
    for _ in range(args.attempts):
        status, _, retry, _ = client.call(
            "POST", "/auth/login", form={"username": args.username, "password": "wrong-password-x"}
        )
        statuses.append(status)
        if status == 429:
            retry_after = retry
    first_429 = statuses.index(429) + 1 if 429 in statuses else None
    return {
        "attempts": args.attempts,
        "status_counts": dict(Counter(statuses)),
        "first_429_at_attempt": first_429,
        "retry_after_seconds": retry_after,
    }


def _write_round(clients, path, appointment, version, round_number):
    """All clients PUT the same version at once; returns (status, payload) per client."""
    barrier = threading.Barrier(len(clients))
    results: list[tuple[int, dict | None]] = [(0, None)] * len(clients)

    def writer(i: int) -> None:
        body = {
            "version": version,
            "starts_at": appointment["starts_at"],
            "ends_at": appointment["ends_at"],
            "status": "scheduled",
            "reason": f"round {round_number} writer {i}",
        }
        barrier.wait()
        status, payload, _, _ = clients[i].call("PUT", path, body)
        results[i] = (status, payload)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(len(clients))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def concurrent_writers(args, token: str) -> dict:
    admin = Client(args.base_url)
    admin.token = token
    stamp = datetime.now(UTC).strftime("%H%M%S%f")
    _, patient, _, _ = admin.call(
        "POST",
        "/patients",
        {
            "first_name": "Load",
            "last_name": f"T{stamp}",
            "date_of_birth": "1990-01-01",
            "gender": "unknown",
        },
    )
    _, provider, _, _ = admin.call(
        "POST",
        "/providers",
        {"first_name": "Load", "last_name": f"P{stamp}", "specialty": "Testing"},
    )
    start = (datetime.now(UTC) + timedelta(days=30)).replace(microsecond=0)
    status, appointment, _, _ = admin.call(
        "POST",
        "/appointments",
        {
            "patient_id": patient["id"],
            "provider_id": provider["id"],
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(minutes=30)).isoformat(),
            "reason": "load test",
        },
    )
    if status not in (200, 201) or not appointment:
        raise SystemExit(f"could not create the test appointment (status {status})")
    path = f"/appointments/{appointment['id']}"

    clients = []
    for _ in range(args.concurrency):
        c = Client(args.base_url)
        c.token = token
        clients.append(c)

    violations, outcomes = [], []
    version = appointment["version"]
    for round_number in range(args.rounds):
        results = _write_round(clients, path, appointment, version, round_number)
        counts = Counter(r[0] for r in results)
        outcomes.append(dict(counts))
        winners = [r[1] for r in results if r[0] == 200 and r[1]]
        if counts.get(200, 0) != 1 or counts.get(409, 0) != args.concurrency - 1:
            violations.append({"round": round_number, "status_counts": dict(counts)})
        if winners:
            version = winners[0]["version"]
        else:
            _, current, _, _ = admin.call("GET", path)
            version = current["version"] if current else version
    return {
        "rounds": args.rounds,
        "writers_per_round": args.concurrency,
        "rounds_with_exactly_one_winner_and_rest_409": args.rounds - len(violations),
        "violations": violations,
        "final_version": version,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--scenario",
        required=True,
        choices=[
            "read-mix",
            "login-burst",
            "concurrent-writers",
            "write-mix",
            "login-latency",
            "soak",
            "list-paging",
        ],
    )
    parser.add_argument("--username", required=True)
    parser.add_argument("--duration", type=int, default=20)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--attempts", type=int, default=30)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--windows", type=int, default=6)
    parser.add_argument("--offsets", type=int, nargs="+", default=[0, 1000, 10000])
    args = parser.parse_args()
    if not 1 <= args.concurrency <= 64:
        raise SystemExit("--concurrency must be 1 to 64")
    Client(args.base_url)  # loopback check before any traffic

    if args.scenario == "login-burst":
        result = login_burst(args)
        ok = result["first_429_at_attempt"] is not None
    else:
        password = os.environ.get("MEDIBRIDGE_LOAD_PASSWORD", "")
        if not password:
            raise SystemExit("set MEDIBRIDGE_LOAD_PASSWORD in the environment")
        token = login(args.base_url, args.username, password)
        if args.scenario == "login-latency":
            result = login_latency(args)
            ok = result["not_200"] == 0
        elif args.scenario == "read-mix":
            result = read_mix(args, token)
            ok = result["errors_5xx_or_network"] == 0
        elif args.scenario == "write-mix":
            result = write_mix(args, token)
            ok = result["errors_5xx_or_network"] == 0 and result["unexpected_4xx"] == 0
        elif args.scenario == "soak":
            result = soak(args, token)
            ok = result["errors_5xx_or_network"] == 0
        elif args.scenario == "list-paging":
            result = list_paging(args, token)
            ok = all(r["status"] == 200 for rows in result["paging"].values() for r in rows)
        else:
            result = concurrent_writers(args, token)
            ok = not result["violations"]
    sys.stdout.write(json.dumps({"scenario": args.scenario, "ok": ok, **result}, indent=1) + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

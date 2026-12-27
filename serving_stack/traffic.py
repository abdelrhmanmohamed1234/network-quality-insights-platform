"""Send sessions to the API, for load tests and drift tests.

Usage: python traffic.py --url http://localhost:8081 --seconds 60 --workers 10 --drift
"""
import argparse
import json
import random
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

REGIONS = {"cairo": 35, "alexandria": 20, "delta": 20, "canal": 10, "upper_egypt": 15}
OPERATORS = {"operator_a": 45, "operator_b": 35, "operator_c": 20}
# Every tenth of the training data, so normal traffic looks like it
LATENCY = [23, 39, 47, 60, 75, 91, 108, 125, 172, 264, 3719]
THROUGHPUT = [0, 0.1, 0.64, 1.73, 3.36, 5.06, 7.66, 10.28, 14.78, 21.23, 43.68]


def pick(shares: dict) -> str:
    return random.choices(list(shares), list(shares.values()))[0]


def sample(steps: list) -> float:
    i = random.randrange(10)
    return round(random.uniform(steps[i], steps[i + 1]), 2)


def session(drift: bool) -> dict:
    # Drift: the network became slower
    return {
        "region": pick(REGIONS),
        "operator": pick(OPERATORS),
        "latency_ms": sample(LATENCY) * (1.6 if drift else 1),
        "throughput_mbps": sample(THROUGHPUT) * (0.7 if drift else 1),
        "hour": random.randrange(24),
    }


def worker(url: str, deadline: float, drift: bool) -> list[tuple[bool, float]]:
    """Send requests until the deadline. Return (success, seconds) for each one."""
    results = []
    while time.time() < deadline:
        body = json.dumps(session(drift)).encode()
        request = urllib.request.Request(
            f"{url}/predict", body, {"Content-Type": "application/json"}
        )
        start = time.time()
        try:
            urllib.request.urlopen(request, timeout=10).read()
            ok = True
        except OSError:
            ok = False
        results.append((ok, time.time() - start))
        time.sleep(0.05)
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8081")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--drift", action="store_true")
    args = parser.parse_args()

    deadline = time.time() + args.seconds
    with ThreadPoolExecutor(args.workers) as pool:
        futures = [
            pool.submit(worker, args.url, deadline, args.drift) for _ in range(args.workers)
        ]
        results = [result for future in futures for result in future.result()]

    failed = sum(not ok for ok, _ in results)
    p95 = sorted(seconds for _, seconds in results)[int(len(results) * 0.95)]
    print(f"requests={len(results)} failed={failed} p95={p95 * 1000:.0f}ms")


if __name__ == "__main__":
    main()

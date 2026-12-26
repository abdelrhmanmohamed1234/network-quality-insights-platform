"""Send predictions for a while and report errors and latency.

Usage: python load_test.py --url http://localhost:8080 --seconds 120 --workers 10
"""
import argparse
import json
import random
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

REGIONS = ["cairo", "alexandria", "delta", "canal", "upper_egypt"]
OPERATORS = ["operator_a", "operator_b", "operator_c"]


def worker(url: str, deadline: float) -> list[tuple[bool, float]]:
    results = []
    while time.time() < deadline:
        body = json.dumps({
            "region": random.choice(REGIONS), "operator": random.choice(OPERATORS),
            "latency_ms": round(random.lognormvariate(4.5, 0.9), 1) + 1,
            "throughput_mbps": round(random.lognormvariate(1.5, 1.2), 2),
            "hour": random.randrange(24),
        }).encode()
        request = urllib.request.Request(
            f"{url}/predict", body, {"Content-Type": "application/json"}
        )
        start = time.time()
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                ok = response.status == 200
                response.read()
        except OSError:
            ok = False
        results.append((ok, time.time() - start))
        time.sleep(0.05)
    return results


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8080")
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--workers", type=int, default=10)
    args = parser.parse_args()

    deadline = time.time() + args.seconds
    with ThreadPoolExecutor(args.workers) as pool:
        futures = [pool.submit(worker, args.url, deadline) for _ in range(args.workers)]
        results = [result for future in futures for result in future.result()]
    failed = sum(not ok for ok, _ in results)
    latencies = sorted(seconds for _, seconds in results)
    p95 = latencies[int(len(latencies) * 0.95)] * 1000
    print(f"requests={len(results)} failed={failed} p95={p95:.0f}ms")


if __name__ == "__main__":
    main()

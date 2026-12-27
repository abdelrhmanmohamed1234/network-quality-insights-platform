"""Send realistic sessions to the API, normal or with data drift.

Usage: python simulate_traffic.py --url http://localhost:8080 --rows 2000 --drift data
"""
import argparse
import json
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from generate_data import generate


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8080")
    parser.add_argument("--rows", type=int, default=2000)
    parser.add_argument("--drift", choices=["none", "data"], default="none")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    df = generate(args.rows, args.drift, args.seed, drop_rate=0.08)
    df["hour"] = df["timestamp"].dt.hour
    columns = ["region", "operator", "latency_ms", "throughput_mbps", "hour"]

    def send(row: dict) -> int:
        request = urllib.request.Request(
            f"{args.url}/predict", json.dumps(row).encode(),
            {"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status

    with ThreadPoolExecutor(20) as pool:
        statuses = list(pool.map(send, df[columns].to_dict("records")))
    print(f"sent={len(statuses)} drift={args.drift}")


if __name__ == "__main__":
    main()

import argparse
import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

REPORT_SECONDS = 10


def timestamp():
    return datetime.now().strftime("%H:%M:%S")


def create_link(base_url):
    request = urllib.request.Request(
        f"{base_url}/links",
        data=json.dumps({"url": "https://example.com/load-test"}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.loads(response.read())["code"]


def fetch(url):
    started = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            response.read()
            outcome = response.status
    except urllib.error.HTTPError as error:
        outcome = error.code
    except (OSError, http.client.HTTPException) as error:
        outcome = type(error).__name__
    return outcome, time.monotonic() - started


def milliseconds(latencies, fraction):
    if not latencies:
        return 0
    ordered = sorted(latencies)
    return round(ordered[min(len(ordered) - 1, int(fraction * len(ordered)))] * 1000)


class Results:
    def __init__(self):
        self.lock = threading.Lock()
        self.outcomes = Counter()
        self.latencies = []
        self.recent = []

    def add(self, future):
        outcome, latency = future.result()
        with self.lock:
            self.outcomes[outcome] += 1
            self.latencies.append(latency)
            self.recent.append(latency)

    def errors(self):
        return self.outcomes.total() - self.outcomes[200]

    def report(self):
        with self.lock:
            recent, self.recent = self.recent, []
            requests, errors = self.outcomes.total(), self.errors()
        print(
            timestamp(),
            f"requests {requests}",
            f"errors {errors}",
            f"rate {len(recent) / REPORT_SECONDS:.1f}/s",
            f"p95 {milliseconds(recent, 0.95)} ms",
            flush=True,
        )

    def summary(self, seconds):
        print(
            f"requests: {self.outcomes.total()}, errors: {self.errors()}, "
            f"rate: {self.outcomes.total() / seconds:.1f}/s, "
            f"p50: {milliseconds(self.latencies, 0.5)} ms, "
            f"p95: {milliseconds(self.latencies, 0.95)} ms, "
            f"max: {milliseconds(self.latencies, 1)} ms",
            flush=True,
        )
        print("outcomes:", ", ".join(f"{key}={count}" for key, count in self.outcomes.most_common()), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--rate", type=float, default=25)
    parser.add_argument("--duration", type=float, default=600)
    args = parser.parse_args()

    base_url = args.url.rstrip("/")
    target = f"{base_url}/links/{create_link(base_url)}"
    print(timestamp(), f"GET {target} at {args.rate:g}/s for {args.duration:g} s", flush=True)

    results = Results()
    pool = ThreadPoolExecutor(max_workers=50)
    started = time.monotonic()
    next_report = started + REPORT_SECONDS
    try:
        for index in range(int(args.rate * args.duration)):
            delay = started + index / args.rate - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            pool.submit(fetch, target).add_done_callback(results.add)
            if time.monotonic() >= next_report:
                results.report()
                next_report += REPORT_SECONDS
    except KeyboardInterrupt:
        pass
    seconds = time.monotonic() - started
    pool.shutdown(cancel_futures=True)
    results.summary(seconds)


if __name__ == "__main__":
    main()

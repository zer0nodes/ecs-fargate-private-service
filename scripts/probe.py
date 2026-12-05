import argparse
import http.client
import json
import time
import urllib.error
import urllib.request
from datetime import datetime


def check(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, {}
    except (OSError, ValueError, http.client.HTTPException) as error:
        return type(error).__name__, {}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--interval", type=float, default=0.5)
    args = parser.parse_args()

    requests = 0
    errors = 0
    try:
        while True:
            status, body = check(args.url)
            requests += 1
            if status != 200:
                errors += 1
            print(
                datetime.now().strftime("%H:%M:%S.%f")[:-3],
                status,
                body.get("version", "-"),
                body.get("taskId", "-"),
                body.get("az", "-"),
                flush=True,
            )
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    print(f"requests: {requests}, errors: {errors}", flush=True)


if __name__ == "__main__":
    main()

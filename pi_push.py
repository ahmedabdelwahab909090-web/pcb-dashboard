"""Push an inspection result from your existing check_board.py to the dashboard.

Usage inside check_board.py (after YOLO inference), e.g.:

    from pi_push import push_result

    # detected_counts = {"Capacitor": 3, "IC": 2, ...}   (the dict you already build)
    # inference_ms    = (time.time() - t0) * 1000
    push_result(detected_counts, inference_ms, image_path="result_checked.jpg")

The dashboard decides PASS/FAIL itself from REFERENCE_COUNTS in config.py,
so there is a single source of truth for the golden board.

Environment:
    DASHBOARD_URL  default http://127.0.0.1:5000   (use the Pi's IP if the server runs elsewhere)
    API_KEY        must match the server's API_KEY if you set one
"""
import json
import os
import sys

import requests

DASHBOARD_URL = os.getenv("DASHBOARD_URL", "http://127.0.0.1:5000")
API_KEY = os.getenv("API_KEY", "")


def push_result(counts, inference_ms=0.0, image_path=None, source="check_board.py", timeout=5):
    headers = {"X-API-Key": API_KEY} if API_KEY else {}
    data = {"data": json.dumps({"counts": counts, "inference_ms": inference_ms, "source": source})}
    try:
        if image_path and os.path.exists(image_path):
            with open(image_path, "rb") as f:
                r = requests.post(f"{DASHBOARD_URL}/api/results", data=data,
                                  files={"image": ("result.jpg", f, "image/jpeg")},
                                  headers=headers, timeout=timeout)
        else:
            r = requests.post(f"{DASHBOARD_URL}/api/results", data=data, headers=headers, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        # never let a dashboard outage break the inspection line
        print(f"[pi_push] dashboard unreachable: {e}", file=sys.stderr)
        return None


if __name__ == "__main__":  # quick connectivity test: python pi_push.py
    healthy = {"Capacitor": 3, "C.capacitor": 1, "M.capacitor": 1, "IC": 2,
               "Transformer": 1, "Resistor": 1, "Diode": 0, "LED": 1}
    print(push_result(healthy, 250.0, source="pi_push test"))

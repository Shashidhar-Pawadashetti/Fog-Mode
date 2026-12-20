"""Run the signed AWS demo against API_URL. Set ALERT_EMAIL to opt in to SNS."""
import json
import os
import time

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from cloud_proxy import api_request, demo_profile, parse_target


def run_demo(request, email=""):
    t = int(time.time())
    payload = {
        "leg1": {"train": "L1", "scheduledArrivalEpoch": t + 600},
        "leg2": {"train": "L2", "scheduledDepartureEpoch": t + 1800, "platform": "3"},
        "riderProfile": "normal",
    }
    if email:
        payload["email"] = email
    trip = request("POST", "/create-trip", payload)
    print(json.dumps(trip))
    tid = trip["tripId"]
    if email:
        input("Confirm the SNS subscription in your inbox, then press Enter to start. ")
        # Restart the clock in case confirmation took longer than the trip.
        request("POST", "/sim/reset", {"tripId": tid})
    state = request("POST", "/sim/delay", {"tripId": tid, "addMinutes": 12})
    print("Waiting for the scheduler to supply a second reading for Amber...", flush=True)
    deadline = time.monotonic() + 180
    while state["state"] == "CLEAR" and time.monotonic() < deadline:
        time.sleep(5)
        state = request("GET", f"/trip-state/{tid}")
    if state["state"] != "AMBER":
        raise SystemExit("Expected Amber. Check SchedulerState=ENABLED and the poller logs.")
    print(json.dumps(state))
    red = request("POST", "/sim/delay", {"tripId": tid, "addMinutes": 15})
    print(json.dumps(red))
    if red["state"] != "RED":
        raise SystemExit("Expected immediate Red after the second delay.")
    if email:
        print("Check your inbox for Amber and Red alerts.")


def main():
    base, region = parse_target(os.environ["API_URL"])
    session = boto3.Session(profile_name=demo_profile(), region_name=region)

    def request(method, path, body=None):
        payload = json.dumps(body).encode() if body is not None else None
        status, data, _ = api_request(session, base, region, method, path, payload)
        if status != 200:
            raise SystemExit(f"{method} {path} failed with HTTP {status}")
        return json.loads(data)

    run_demo(request, os.environ.get("ALERT_EMAIL", "").strip())


if __name__ == "__main__":
    try:
        main()
    except (BotoCoreError, ClientError) as exc:
        raise SystemExit(f"AWS request failed ({type(exc).__name__}). Check SSO login and API_URL.")

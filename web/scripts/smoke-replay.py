"""Local, offline smoke test of the synthetic replay HTTP API."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
IST = timezone(timedelta(hours=5, minutes=30))
BASE = "http://127.0.0.1:3001"


def req(path, data=None):
    request = Request(BASE+path, data=json.dumps(data).encode() if data is not None else None,
                      headers={"Content-Type":"application/json"} if data is not None else {})
    with urlopen(request, timeout=5) as response:
        return json.load(response)


def main():
    global BASE
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    BASE = f"http://127.0.0.1:{port}"
    server = subprocess.Popen([sys.executable, str(ROOT/"web/scripts/local_api.py"), "--replay", "--speed","1", "--port",str(port)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        for _ in range(30):
            if server.poll() is not None:
                raise RuntimeError("Replay server exited: "+server.stdout.read())
            try:
                req("/trip-state/mock")
                break
            except OSError:
                time.sleep(.5)
        else:
            raise RuntimeError("Replay server did not start")
        today = datetime.now(IST).date()
        def search(a,b):
            for day in (today,today+timedelta(days=1)):
                results = req("/planner/trains", {"from":a,"to":b,"date":day.isoformat()})["trains"]
                if results:
                    return results[0],day.isoformat()
            raise AssertionError("No synthetic trains")
        first,date1 = search("BGM","UBL")
        second,date2 = search("UBL","SBC")
        def leg(train,day):
            return {"train":train["train"],"journeyDate":train["journeyDate"],"boardingDate":day}
        created = req("/create-trip", {"mode":"replay","originId":"BGM","interchangeId":"UBL","destinationId":"SBC",
                                       "leg1":leg(first,date1),"leg2":leg(second,date2)})
        assert created["mode"] == "replay" and created["source"] == "simulated"
        assert created["pMiss"] is None
        current = req("/trip-state/"+created["tripId"])
        assert current["riskAvailable"] is True and current["pMiss"] is not None
        assert current["leg1"]["positionIsLive"] is False
        print("PASS: offline planner, trip creation, poller, risk, labelled synthetic replay.")
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()

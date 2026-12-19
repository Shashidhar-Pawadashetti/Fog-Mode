import importlib.util
from pathlib import Path
from types import SimpleNamespace
from botocore.credentials import Credentials
import pytest

spec = importlib.util.spec_from_file_location("cloud_proxy", Path(__file__).parents[1] / "scripts" / "cloud_proxy.py")
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


def test_target_and_routes():
    assert proxy.parse_target("https://abc123.execute-api.ap-south-1.amazonaws.com/dev") == (
        "https://abc123.execute-api.ap-south-1.amazonaws.com/dev", "ap-south-1")
    for url in ["http://abc123.execute-api.ap-south-1.amazonaws.com/dev", "https://evil.example/dev",
                "https://abc123.execute-api.ap-south-1.amazonaws.com/dev?x=1"]:
        with pytest.raises(ValueError):
            proxy.parse_target(url)
    assert proxy.allowed("GET", "/trip-state/mock")
    assert proxy.allowed("POST", "/sim/delay")
    assert not proxy.allowed("GET", "/sim/delay")
    assert not proxy.allowed("GET", "/trip-state/../admin")
    assert not proxy.allowed("POST", "/admin")


def test_signs_temporary_credentials():
    session = SimpleNamespace(get_credentials=lambda: Credentials("test-access", "test-secret", "test-session"))
    req = proxy.signed_request(session, "https://abc123.execute-api.ap-south-1.amazonaws.com/dev/trip-state/mock",
                               "ap-south-1", "GET", None)
    assert "AWS4-HMAC-SHA256" in req.headers["Authorization"]
    assert req.headers["X-Amz-Security-Token"] == "test-session"

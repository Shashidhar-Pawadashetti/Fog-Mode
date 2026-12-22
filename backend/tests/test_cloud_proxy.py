import importlib.util
from pathlib import Path
from types import SimpleNamespace
from botocore.credentials import Credentials
import pytest

spec = importlib.util.spec_from_file_location("cloud_proxy", Path(__file__).parents[1] / "scripts" / "cloud_proxy.py")
proxy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proxy)


def test_demo_profile(monkeypatch):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    assert proxy.demo_profile() == "fog-demo"
    monkeypatch.setenv("AWS_PROFILE", "custom-demo")
    assert proxy.demo_profile() == "custom-demo"


def test_web_origin_is_limited_to_the_selected_loopback_port():
    assert proxy.allowed_origin("http://127.0.0.1:5175", 5175)
    assert proxy.allowed_origin("http://localhost:5175", 5175)
    assert not proxy.allowed_origin("http://localhost:5174", 5175)
    assert not proxy.allowed_origin("http://example.org:5175", 5175)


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
    with pytest.raises(ValueError, match="Route not allowed"):
        proxy.api_request(None, "", "", "POST", "/admin")


def test_signs_temporary_credentials():
    session = SimpleNamespace(get_credentials=lambda: Credentials("test-access", "test-secret", "test-session"))
    req = proxy.signed_request(session, "https://abc123.execute-api.ap-south-1.amazonaws.com/dev/trip-state/mock",
                               "ap-south-1", "GET", None)
    assert "AWS4-HMAC-SHA256" in req.headers["Authorization"]
    assert req.headers["X-Amz-Security-Token"] == "test-session"


def test_proxy_never_logs_client_request_lines(capsys):
    handler = proxy.make_handler("", "", None)
    request = handler.__new__(handler)
    request.requestline = "GET /?private-fixture HTTP/1.1"
    request.log_request(400)
    request.log_error("Bad request syntax %s", request.requestline)
    assert capsys.readouterr() == ("", "")

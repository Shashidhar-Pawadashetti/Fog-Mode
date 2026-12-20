from pathlib import Path
import subprocess
from zipfile import ZipFile

import pytest


@pytest.fixture(autouse=True)
def scripts(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))


@pytest.mark.parametrize("email", ["", "user+trip@example.org"])
def test_demo_waits_for_scheduled_amber_then_requests_red(monkeypatch, email):
    import demo
    actions = []
    states = iter(["CLEAR", "AMBER"])

    def request(method, path, body=None):
        if path == "/create-trip":
            assert body.get("email", "") == email
            return {"tripId": "t1"}
        if path == "/sim/reset":
            actions.append("reset")
            return {"state": "CLEAR"}
        if method == "GET":
            assert path == "/trip-state/t1"
            state = next(states)
            actions.append(state)
            return {"state": state}
        assert path == "/sim/delay" and body["tripId"] == "t1"
        actions.append(body["addMinutes"])
        return {"state": "RED" if body["addMinutes"] == 15 else "CLEAR"}

    monkeypatch.setattr("builtins.input", lambda _: actions.append("confirm"))
    monkeypatch.setattr(demo.time, "sleep", actions.append)
    demo.run_demo(request, email)
    assert actions == (["confirm", "reset"] if email else []) + [12, 5, "CLEAR", 5, "AMBER", 15]


def test_source_zip_excludes_env_and_generated_files_even_if_tracked(tmp_path):
    from package_source import package
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    keep = ["backend/src/app.py", "web/src/app.ts", ".env.example"]
    skip = [".env", "web/.env.local", "backend/.venv/bin/python", "backend/.aws-sam/build/x",
            "web/dist/index.html", "web/.cache/x", "web/node_modules/x", "backend/src/__pycache__/x",
            "backend/samconfig.toml", "old.zip"]
    for name in keep + skip:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("test")
    subprocess.run(["git", "add", "-f", "."], cwd=tmp_path, check=True)
    (tmp_path / "private.txt").write_text("untracked")
    output = tmp_path / "source.zip"
    assert package(tmp_path, output) == len(keep)
    with ZipFile(output) as archive:
        assert set(archive.namelist()) == set(keep)
    with pytest.raises(FileExistsError):
        package(tmp_path, output)

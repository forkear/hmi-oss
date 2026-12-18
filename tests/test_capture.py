from pathlib import Path

from hmi import capture


def test_script_for_a_server_app(tmp_path):
    cfg = {"setup": "pip install -r requirements.txt", "command": ".venv/bin/python -m flask --app app run --port $PORT"}
    shots = [("telefono", 390, 844, tmp_path / "a.png")]
    s = capture._script(tmp_path, cfg, "/login", shots)
    assert "--port 8999" in s and "pip install" in s
    assert "--window-size=390,844" in s and "http://127.0.0.1:8999/login" in s


def test_script_for_a_static_site(tmp_path):
    (tmp_path / "index.html").write_text("<h1>hola</h1>")
    s = capture._script(tmp_path, {}, "/", [("escritorio", 1366, 900, tmp_path / "b.png")])
    assert "http.server 8999" in s and str(tmp_path) in s


def test_bad_route_and_non_project_are_refused(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(capture.projects, "root", lambda: tmp_path)
    with pytest.raises(capture.CaptureError, match="carpeta de un proyecto"):
        capture.capture(Path("/tmp"))
    (tmp_path / "p").mkdir()
    monkeypatch.setattr(capture.sandbox, "enabled", lambda: True)
    with pytest.raises(capture.CaptureError, match="ruta"):
        capture.capture(tmp_path / "p", "/a b; rm -rf /")

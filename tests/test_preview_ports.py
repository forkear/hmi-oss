from hmi import preview
import dataclasses

from hmi.config import settings


def test_port_mode_leases_and_url(monkeypatch, tmp_path):
    monkeypatch.setattr(preview, "settings", dataclasses.replace(settings, preview_domain="", preview_public="8450-8451",
                                                                 data_dir=tmp_path))
    monkeypatch.setattr(preview, "leases", preview.Leases())
    monkeypatch.setattr(preview, "sessions", preview.Sessions())
    assert preview.port_mode()
    a = preview.open_url("uno", host="192.168.1.5:8443")
    assert a.startswith("https://192.168.1.5:8450/?hmi_pv=")
    assert preview.open_url("uno", host="192.168.1.5:8443").startswith("https://192.168.1.5:8450/")   # mismo puerto
    assert preview.open_url("dos", host="h:8443").startswith("https://h:8451/")
    assert preview.open_url("tres", host="h:8443").startswith("https://h:845")                       # pisa el más viejo
    token = a.split("hmi_pv=")[1]
    assert preview.sessions.get(token, "uno")


def test_cookies_are_kept_per_port():
    jar = "hmi_session=SECRETO; pv8450_session=a1; pv8451_session=b2; hmi_pv_8450=t"
    assert preview._app_cookies(jar, 8450) == "session=a1"
    assert preview._own_cookie("session=x; Domain=foo; Path=/; HttpOnly", 8450) == "pv8450_session=x; Path=/; HttpOnly"


def test_without_domain_nor_ports_there_is_no_preview(monkeypatch):
    monkeypatch.setattr(preview, "settings", dataclasses.replace(settings, preview_domain="", preview_public=""))
    assert not preview.port_mode()

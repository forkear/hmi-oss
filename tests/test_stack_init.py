"""Preparación de una instalación nueva: carpeta, Hermes propio, skills, OpenCode, certificados, contraseña."""

import json
import shutil

import pytest
import yaml

from hmi import stack_init as S


def test_init_prepares_everything(tmp_path):
    home = tmp_path / "hmi"
    res = S.init(home, name="Aurora", url="http://host.docker.internal:8080", model="qwen", key="k1",
                 hosts=["miservidor.local", "192.168.1.10"], pw="una-clave-larga") \
        if shutil.which("openssl") else pytest.skip("sin openssl")
    cfg = yaml.safe_load((home / "hermes" / "config.yaml").read_text())
    assert cfg["model"]["base_url"] == "http://host.docker.internal:8080/v1" and cfg["model"]["default"] == "qwen"
    assert cfg["kanban"]["auto_decompose"] is False and cfg["security"]["allow_private_urls"] is False
    env = (home / "hermes" / ".env").read_text()
    assert "API_SERVER_ENABLED=true" in env and "API_SERVER_HOST=0.0.0.0" in env and "API_SERVER_KEY=" in env
    assert yaml.safe_load((home / "hermes" / "profile.yaml").read_text())["display_name"] == "Aurora"
    assert "equipo" in res["skills"]
    skill = (home / "hermes" / "skills" / "equipo" / "SKILL.md").read_text()
    assert "{{EQUIPO}}" not in skill and "scripts/equipo" not in skill
    oc = json.loads((home / ".config" / "opencode" / "opencode.json").read_text())
    assert oc["model"] == "modelos/qwen" and oc["provider"]["modelos"]["options"]["apiKey"] == "k1"
    assert (home / "certs" / "server.crt").exists() and (home / "certs" / "server.key").stat().st_mode & 0o077 == 0
    assert (home / "data" / "users.json").exists() and (home / "sandbox" / "pg-admin-password").exists()
    assert (home / "equipo" / "proyectos").is_dir()


def test_init_again_keeps_keys(tmp_path):
    if not shutil.which("openssl"):
        pytest.skip("sin openssl")
    home = tmp_path / "hmi"
    S.init(home, name="Aurora", url="http://a:1", model="m")
    key = (home / "hermes" / ".env").read_text()
    ca = (home / "certs" / "ca.crt").read_bytes()
    S.init(home, name="Nova", url="http://b:2", model="n")
    assert (home / "hermes" / ".env").read_text() == key and (home / "certs" / "ca.crt").read_bytes() == ca
    assert yaml.safe_load((home / "hermes" / "profile.yaml").read_text())["display_name"] == "Nova"


def test_short_password_is_refused(tmp_path):
    with pytest.raises(S.InitError):
        S.password(tmp_path, "corta")


@pytest.mark.skipif(not shutil.which("openssl"), reason="sin openssl")
def test_los_navegadores_aceptan_el_certificado_con_la_autoridad_instalada(tmp_path):
    """Un solo nombre que la autoridad no admite («hmi», sin .local) y Firefox, Chrome y Safari rechazan todo."""
    import subprocess
    S.certs(_certs_home(tmp_path), ["hmi.local", "hmi", "localhost", "192.168.1.50", "ejemplo.com"])
    c = tmp_path / "certs"
    valid = lambda: subprocess.run(["openssl", "verify", "-CAfile", c / "ca.crt", c / "server.crt"], capture_output=True).returncode == 0
    assert valid() and not S.repair_cert(c / "server.crt")
    # una instalación anterior: el mismo certificado con «hmi»
    ca = (c / "ca.crt").read_bytes()
    (c / "ext").write_text("subjectAltName=DNS:hmi.local,DNS:hmi,IP:192.168.1.50\n")
    for args in (["req", "-new", "-key", "server.key", "-out", "csr", "-subj", "/CN=HMI"],
                 ["x509", "-req", "-in", "csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-out", "server.crt", "-extfile", "ext"]):
        subprocess.run(["openssl", *args], cwd=c, check=True, capture_output=True)
    assert not valid()
    assert S.repair_cert(c / "server.crt") and valid() and (c / "ca.crt").read_bytes() == ca
    text = subprocess.run(["openssl", "x509", "-in", c / "server.crt", "-noout", "-ext", "subjectAltName"], capture_output=True, text=True).stdout
    assert "hmi.local" in text and "192.168.1.50" in text


def _certs_home(tmp_path):
    (tmp_path / "certs").mkdir()
    return tmp_path


def test_hermes_sin_lo_que_no_se_usa():
    from hmi.stack_init import UNUSED, limit_tools
    cfg = {"plugins": {"enabled": [*UNUSED, "google"], "disabled": []}}
    limit_tools(cfg)
    assert cfg["plugins"]["enabled"] == ["google"] and set(UNUSED) <= set(cfg["plugins"]["disabled"])
    assert cfg["memory"]["nudge_interval"] == 0 and cfg["skills"]["creation_nudge_interval"] == 0
    cfg["plugins"] = {"enabled": ["weixin"], "disabled": []}               # la persona lo volvió a prender
    limit_tools(cfg)
    assert cfg["plugins"]["enabled"] == ["weixin"]

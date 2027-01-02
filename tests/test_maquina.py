"""El servidor desde la app: lo que se lee, lo que se puede pedir y el servicio de verdad con un apt de mentira."""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from casa import maquina as M
from hmi import users

ROOT = Path(__file__).resolve().parent.parent


def anota(c, situacion="bien", cuando=None, *mas):
    (c / "servidor").mkdir(exist_ok=True)
    (c / "servidor" / "estado").write_text("\n".join([f"situacion={situacion}", f"cuando={int(cuando or time.time())}", *mas]) + "\n")


def test_sin_el_servicio_se_ve_el_disco_y_no_se_pide_nada(tmp_path):
    e = M.estado(tmp_path)
    assert e["disco"] > e["libre"] > 0 and not e["servicio"] and M.pedir(tmp_path, "actualizar") == "sin_servicio"
    anota(tmp_path, "bien", time.time() - 5 * 86400)
    assert not M.estado(tmp_path)["servicio"]


def test_solo_cuatro_palabras_y_de_a_una(tmp_path):
    anota(tmp_path, "bien", None, "pendientes=3", "seguridad=1", "reiniciar=1", "apt=1", "sistema=Debian", "disco=1", "otra=x")
    e = M.estado(tmp_path)
    assert (e["pendientes"], e["seguridad"], e["reiniciar"], e["automaticas"], e["sistema"]) == (3, 1, True, False, "Debian") and e["disco"] > 1
    for mala in ("rm -rf /", "", "actualizar; id", "../x"):
        assert M.pedir(tmp_path, mala) == "orden"
    assert M.pedir(tmp_path, "actualizar") == "" and (tmp_path / "servidor/pedido").read_text() == "actualizar\n"
    assert M.estado(tmp_path)["situacion"] == "trabajando" and M.pedir(tmp_path, "reiniciar") == "ocupado"
    os.utime(tmp_path / "servidor/pedido", (time.time() - 300,) * 2)
    assert not M.estado(tmp_path)["servicio"]                  # nadie lo tomó


def test_despues_de_reiniciar_vuelve_a_estar_bien(tmp_path, monkeypatch):
    anota(tmp_path, "reiniciando", time.time() - 100)
    monkeypatch.setattr(M, "_ahora", lambda c: {"prendida": 5000})
    assert M.estado(tmp_path)["situacion"] == "reiniciando"
    monkeypatch.setattr(M, "_ahora", lambda c: {"prendida": 30})
    assert M.estado(tmp_path)["situacion"] == "bien"


def test_es_solo_del_dueno():
    for k in ("machine", "machine_do"):
        assert users.allowed("dueno", k) and not users.allowed("lider", k)


APT = r'''#!/usr/bin/env bash
echo "apt $*" >> "$FAKE_LOG"
case "$*" in *Status-Fd=3*) printf 'dlstatus:1:50.5:Retrieving file 1 of 2\n' >&3; sleep 0.5; printf 'pmstatus:dpkg-exec:0.0:Running dpkg\npmstatus:uno:amd64:50.0000:Installing uno\n' >&3; sleep 0.5 ;; esac
[ ! -f "$FAKE_LOG.falla" ] || case "$*" in *"-y "*) exit 1 ;; esac
case "$*" in *"-s "*) [ -f "$FAKE_LOG.hecho" ] || printf 'Inst uno [1] (2 Debian:13.2/stable [amd64])\nInst dos [1] (2 Debian-Security:13/stable-security [amd64])\n' ;; *" upgrade "*) touch "$FAKE_LOG.hecho" ;; esac
'''


@pytest.fixture
def servicio(tmp_path):
    if not shutil.which("bash") or not shutil.which("flock") or os.getuid() == 0:
        pytest.skip("hacen falta bash y flock, y no ser root")
    b, casa, repo = tmp_path / "bin", tmp_path / "casa", tmp_path / "repo"
    for d in (b, casa / "servidor", repo / "casa", repo / "deploy"):
        d.mkdir(parents=True)
    (repo / "casa/.env").write_text("")
    (repo / "deploy/casa.sh").write_text('echo "casa $*" >> "$FAKE_LOG"\n')
    log = tmp_path / "log"
    log.write_text("")
    for n, t in {"apt-get": APT, "dpkg-query": "#!/bin/sh\nprintf 'uno\\tUna cosa | rara\\n'\n", "apt-config": "#!/bin/sh\n", "systemctl": '#!/bin/sh\necho "systemctl $*" >> "$FAKE_LOG"\n'}.items():
        (b / n).write_text(t)
        (b / n).chmod(0o755)
    (tmp_path / "conf").write_text(f"DUENO=x\nREPO={repo}\nIDIOMA=es\nCARPETAS=( {casa} )\n")
    guion = tmp_path / "servidor.sh"
    guion.write_text((ROOT / "deploy/servidor.sh").read_text().replace("PATH=/usr/sbin", f"PATH={b}:/usr/sbin"))

    def correr(orden=None):
        if orden is not None:
            (casa / "servidor/pedido").write_text(orden)
        env = {**os.environ, "FAKE_LOG": str(log), "HMI_SERVIDOR_CONF": str(tmp_path / "conf"), "HMI_SERVIDOR_LOG": str(tmp_path / "reg"),
               "HMI_SERVIDOR_LOCK": str(tmp_path / "lock"), "HMI_SERVIDOR_AUTO": str(tmp_path / "auto"),
               "HMI_SERVIDOR_HISTORIAL": str(tmp_path / "historial"), "HMI_SERVIDOR_CADA": "0.1"}
        subprocess.run(["bash", str(guion)], env=env, timeout=30)
        hecho = log.read_text()
        log.write_text("")
        return hecho, M.estado(casa)
    correr.casa, correr.log = casa, log
    return correr


def test_el_servicio_cuenta_y_actualiza(servicio):
    hecho, e = servicio()
    assert e["servicio"] and e["situacion"] == "bien" and (e["pendientes"], e["seguridad"]) == (2, 1) and "-y " not in hecho
    hecho, e = servicio("actualizar\n")
    assert "force-confold upgrade" in hecho and "casa renovar" in hecho and e["pendientes"] == 0 and e["situacion"] == "bien"
    assert not (servicio.casa / "servidor/pedido").exists()


def test_si_falla_se_cuenta_y_no_sigue(servicio):
    Path(f"{servicio.log}.falla").write_text("")
    hecho, e = servicio("actualizar")
    assert e["situacion"] == "fallo" and "no se pudo" in e["mensaje"] and "casa" not in hecho


def test_reinicia_solo_si_se_lo_piden(servicio):
    assert "systemctl" not in servicio()[0]
    hecho, e = servicio("reiniciar")
    assert "systemctl reboot" in hecho


@pytest.mark.parametrize("malo", ["reiniciar; id", "$(touch /tmp/x)", "x" * 500, "../../etc"])
def test_lo_que_no_es_un_pedido_no_hace_nada(servicio, malo):
    hecho, _ = servicio(malo)
    assert "systemctl" not in hecho and "-y " not in hecho and not (servicio.casa / "servidor/pedido").exists()


def test_un_enlace_en_vez_del_estado_no_pisa_otro_archivo(servicio, tmp_path):
    otro = tmp_path / "importante"
    otro.write_text("intacto")
    (servicio.casa / "servidor/estado").symlink_to(otro)
    servicio()
    assert otro.read_text() == "intacto" and not (servicio.casa / "servidor/estado").is_symlink()


def test_la_ayuda_nombra_todos_los_comandos_de_la_casa():
    """Los que entiende deploy/casa.sh aparecen en ./hmictl, en los dos idiomas."""
    import re
    ayuda, casa = (ROOT / "hmictl").read_text(), (ROOT / "deploy/casa.sh").read_text()
    pares = re.findall(r"^  ([a-z-]+)\|([a-z-]+)\)", casa[casa.index("\ncase "):], flags=re.M) + [("logs", "logs")]
    assert len(pares) >= 10
    for es, en in pares:
        assert f'"infra {es}" "infra {en}"' in ayuda, es
    assert "apps|casa) echo infra ;;" in ayuda                       # los nombres de antes siguen andando


def test_dice_que_paquetes_son_y_lo_ultimo_que_se_instalo(servicio, tmp_path):
    (tmp_path / "historial").write_text("Start-Date: 2027-01-01  10:00:00\nUpgrade: viejo:amd64 (1, 2)\nEnd-Date: x\n\n"
                                        "Start-Date: 2027-01-02  17:25:12\nUpgrade: libsrt:amd64 (1.5-1, 1.5-3), otro:all (1:2, 1:3)\n\nStart-Date: 2027-01-03  09:00:00\nInstall: nada:amd64 (1)\n")
    _, e = servicio()
    assert e["detalle"] and e["paquetes"] == [{"nombre": "dos", "de": "1", "a": "2", "seguridad": True, "que": ""},
                                              {"nombre": "uno", "de": "1", "a": "2", "seguridad": False, "que": "Una cosa / rara"}]
    assert [(p["nombre"], p["de"], p["a"]) for p in e["instalados"]] == [("libsrt", "1.5-1", "1.5-3"), ("otro", "1:2", "1:3")]
    assert time.localtime(e["instalado_cuando"])[:5] == (2027, 1, 2, 17, 25)


def test_cuenta_por_donde_va(servicio, tmp_path):
    """Lo que apt dice de sí mismo es lo que mueve la barra."""
    guion = tmp_path / "servidor.sh"
    guion.write_text(guion.read_text().replace("\ncontar() {", '\neval "$(declare -f anotar | sed \'1s/anotar/anotar_/\')"; anotar() { echo "VA $AVANCE ${2:-}" >> "$FAKE_LOG"; anotar_ "$@"; }\ncontar() {', 1))
    hecho, e = servicio("actualizar")
    va = [ln for ln in hecho.splitlines() if ln.startswith("VA ")]
    assert "VA 22 Descargando" in va and "VA 65 Instalando uno" in va and e["avance"] == 0 and e["situacion"] == "bien"
    assert [int(v.split()[1]) for v in va[:-1]] == sorted(int(v.split()[1]) for v in va[:-1])

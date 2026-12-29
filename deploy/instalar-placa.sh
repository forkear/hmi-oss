#!/usr/bin/env bash
# El controlador de una placa NVIDIA y lo que Docker necesita para usarla (Debian 13):  sudo deploy/instalar-placa.sh
#   --hace-falta   dice si hay una placa que lo necesite (sin root)
# Sale del repositorio oficial de NVIDIA: el de Debian es viejo y no conoce las placas más nuevas. Al terminar hay que reiniciar.
# Las AMD no lo necesitan: su controlador ya viene en Debian.
set -euo pipefail
cd "$(dirname "$0")/.."
. deploy/lib.sh
SYS="${HMI_SYS:-/sys}"; RAMA=620
# el controlador libre anda con las RTX y las GTX 16 en adelante
hay_placa() {
  local d
  for d in "$SYS"/bus/pci/devices/*; do
    [ "$(cat "$d/vendor" 2>/dev/null)" = 0x10de ] || continue
    case "$(cat "$d/class")" in 0x0300*|0x0302*) [ $(($(cat "$d/device"))) -ge $((0x1e00)) ] && return 0 ;; esac
  done
  return 1
}
lista() { command -v nvidia-smi >/dev/null 2>&1 && command -v nvidia-ctk >/dev/null 2>&1 && grep -q '"nvidia"' /etc/docker/daemon.json 2>/dev/null; }
if [ "${1:-}" = --hace-falta ]; then hay_placa && ! lista; exit; fi
falla() { printf '%s✗ %s%s\n' "$M" "$1" "$O" >&2; exit 1; }
[ "$(id -u)" = 0 ] || falla "$(L "Correlo con sudo." "Run it with sudo.")"
hay_placa || falla "$(L "No encontré una placa NVIDIA que este controlador maneje (RTX, o GTX 16 en adelante)." "I didn't find an NVIDIA card this driver supports (RTX, or GTX 16 and later).")"
[ "$(. /etc/os-release; echo "$ID$VERSION_ID")" = debian13 ] && [ "$(dpkg --print-architecture)" = amd64 ] \
  || falla "$(L "Esto es para Debian 13. En otro sistema: https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/ y https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/" "This is for Debian 13. On another system: https://docs.nvidia.com/datacenter/tesla/driver-installation-guide/ and https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/")"
# con el arranque seguro prendido, Linux no carga un controlador compilado acá
if command -v mokutil >/dev/null 2>&1 && mokutil --sb-state 2>/dev/null | grep -qi enabled; then
  falla "$(L "El arranque seguro (Secure Boot) está prendido y no deja cargar el controlador. Apagalo en la configuración de la placa madre y corré esto de nuevo." "Secure Boot is on and won't let the driver load. Turn it off in the motherboard's settings and run this again.")"
fi
export DEBIAN_FRONTEND=noninteractive
APT=(apt-get -y -qq -o DPkg::Lock::Timeout=600)
echo "→ $(L "El repositorio de NVIDIA" "NVIDIA's repository")"
"${APT[@]}" update; "${APT[@]}" install ca-certificates curl >/dev/null
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
curl -fsSL --retry 5 -o "$T/clave.deb" https://developer.download.nvidia.com/compute/cuda/repos/debian13/x86_64/cuda-keyring_1.1-1_all.deb
echo "d0d4ef986a44400f9db33c600ef33a985175e7cc63d805a10e1839c7a1e78f5f  $T/clave.deb" | sha256sum -c --quiet
dpkg -i "$T/clave.deb" >/dev/null
"${APT[@]}" update
echo "→ $(L "El controlador (unos 450 MB; se compila acá y tarda unos minutos)" "The driver (about 450 MB; it's compiled here and takes a few minutes)")"
"${APT[@]}" install "nvidia-driver-pinning-$RAMA" >/dev/null       # las actualizaciones quedan en esta rama
"${APT[@]}" install linux-headers-amd64 nvidia-driver-cuda nvidia-kernel-open-dkms nvidia-container-toolkit >/dev/null
echo "→ Docker"
nvidia-ctk runtime configure --runtime=docker >/dev/null 2>&1; systemctl restart docker
echo "$(L "Listo. Reiniciá la computadora para que se cargue." "Done. Restart the computer to load it.")"

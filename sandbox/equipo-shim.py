#!/usr/bin/env python3
"""`equipo` dentro del contenedor del equipo: manda el pedido al servicio del equipo (afuera) por un socket.

Adentro no está la HMI ni el tablero: el servicio corre el comando real con la identidad del agente
(EQUIPO_TOKEN) y solo los comandos permitidos para un subagente. La carpeta actual viaja con el pedido.
"""
import json
import os
import socket
import sys

SOCK = os.environ.get("EQUIPO_SOCKET", "/run/hmi/equipo.sock")


def main() -> int:
    token = os.environ.get("EQUIPO_TOKEN", "")
    if not token:
        print("equipo: este contenedor no tiene EQUIPO_TOKEN (pedile al agente principal que revise la configuración del agente)",
              file=sys.stderr)
        return 2
    req = {"token": token, "args": sys.argv[1:], "cwd": os.environ.get("EQUIPO_CWD") or os.getcwd()}
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(SOCK)
    except OSError as e:
        print(f"equipo: no pude hablar con el servicio del equipo ({e}). Reintentá en un minuto; "
              "si sigue igual, bloqueá la tarea explicando esto.", file=sys.stderr)
        return 2
    s.sendall(json.dumps(req).encode() + b"\n")
    s.shutdown(socket.SHUT_WR)
    buf = b""
    while True:
        chunk = s.recv(65536)
        if not chunk:
            break
        buf += chunk
    try:
        res = json.loads(buf.decode() or "{}")
    except ValueError:
        print("equipo: respuesta inválida del servicio", file=sys.stderr)
        return 2
    if res.get("out"):
        sys.stdout.write(res["out"])
    if res.get("err"):
        sys.stderr.write(res["err"])
    return int(res.get("code", 1))


if __name__ == "__main__":
    sys.exit(main())

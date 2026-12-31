import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from hmi import hand, projects as P, task_draft


@pytest.fixture
def game(tmp_path, monkeypatch):
    async def quiet(prompt):
        raise RuntimeError("sin modelo")
    monkeypatch.setattr(task_draft, "_complete", quiet)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    P.create("Juego")
    path = P.path_of("juego")
    (path / "a.py").write_text("a = 1\n")
    (path / "b.py").write_text("b = 1\n")
    subprocess.run(["git", "-C", path, "add", "-A"], check=True)
    hand.save("juego", "ana", "Primeros")
    return path


def test_guarda_a_nombre_de_la_persona_y_solo_lo_pedido(game):
    (game / "a.py").write_text("a = 2\n")
    (game / "b.py").unlink()
    (game / "nuevo [1].txt").write_text("x\n")
    d = hand.diff("juego")
    assert {f["path"] for f in d["files"]} == {"a.py", "b.py", "nuevo [1].txt"} and "+a = 2" in d["patch"]
    assert subprocess.run(["git", "-C", game, "diff", "--cached", "--name-only"], capture_output=True, text=True).stdout == ""
    out = hand.save("juego", "ana", "Mejoras\n\nmás detalle", ["a.py", "nuevo [1].txt"])
    top = P.history("juego")[0]
    assert (top["subject"], top["by"], top["hash"]) == ("Mejoras", "ana", out["hash"])
    assert set(P.commit_files("juego", out["hash"])) == {"a.py", "nuevo [1].txt"}
    assert P.git_state("juego")["dirty"] == ["b.py"]
    hand.save("juego", "ana", "Saco b", ["b.py"])
    with pytest.raises(P.ProjectError):
        hand.save("juego", "ana", "nada")


@pytest.mark.parametrize("files", [["/etc/passwd"], ["../otro/x"], [], ["a\0b"]])
def test_no_sale_del_proyecto(game, files):
    with pytest.raises(P.ProjectError):
        hand.save("juego", "ana", "x", files)


def test_lo_de_antes_no_queda_a_nombre_de_la_tarea(game):
    hand.set_aside("juego")
    n = len(P.history("juego"))
    (game / "a.py").write_text("a = 3\n")
    hand.set_aside("juego")
    (game / "b.py").write_text("b = 9\n")
    h = P.commit_task({"id": "t_1", "title": "Otra", "assignee": "nova", "status": "done", "workspace": str(game)})
    assert P.commit_files("juego", h) == ["b.py"] and len(P.history("juego")) == n + 2
    assert P.history("juego")[0]["by"] == "" and P.history("juego")[1]["by"] == "A mano"


def test_un_nombre_no_se_hace_pasar_por_el_equipo(game):
    (game / "a.py").write_text("a = 4\n")
    hand.save("juego", "ana", "t_99: falso (nova, hecha)", ["a.py"])
    assert P.history("juego")[0]["task"] is None


def test_la_carpeta_de_pedidos_no_sigue_enlaces(game, tmp_path):
    box = hand.Box("juego", "ana", "hmi-term-x")
    d = Path(box.open()[1].split(":")[0])
    afuera = tmp_path / "afuera"
    afuera.write_text("intacto")
    (game / "a.py").write_text("a = 5\n")
    (d / ("1" * 16 + ".req")).symlink_to(afuera)
    os.mkfifo(d / ("2" * 16 + ".req"))
    (d / ("3" * 16 + ".new")).symlink_to(afuera)
    (d / ("3" * 16 + ".req")).write_text(json.dumps({"message": "x", "files": ["../../x"]}))
    (d / ("4" * 16 + ".req")).write_text(json.dumps({"message": "Bien", "files": ["a.py"]}))
    (d / ("5" * 16 + ".req")).write_text(json.dumps({"message": "", "files": ["b.py"]}))
    box.attend()
    assert afuera.read_text() == "intacto"
    assert json.loads((d / ("4" * 16 + ".res")).read_text())["ok"] and P.history("juego")[0]["subject"] == "Bien"
    assert not json.loads((d / ("5" * 16 + ".res")).read_text())["ok"]            # sin cambios, no hay nada que guardar
    asyncio.run(box.close())
    assert not d.exists()


def test_el_texto_lo_escribe_el_modelo_mirando_lo_que_cambio(game, monkeypatch):
    seen = []

    async def model(prompt):
        seen.append(prompt)
        return "<think>a ver</think>\n**Validación de direcciones**\n\n- Revisa el servidor"
    monkeypatch.setattr(task_draft, "_complete", model)
    (game / "a.py").write_text("largo = 1\n" * 5000)
    (game / "b.py").write_text("b = 7\n")
    hand.save("juego", "ana", files=["a.py", "b.py"])
    assert "+b = 7" in seen[0] and len(seen[0]) < 18_000                          # uno enorme no tapa al otro
    assert P.history("juego")[0]["subject"] == "Validación de direcciones"
    assert P.diff("juego", P.history("juego")[0]["hash"])["body"] == "- Revisa el servidor"


def test_sin_modelo_se_guarda_igual_desde_el_boton(game):
    from hmi import app
    (game / "a.py").write_text("a = 8\n")
    assert "a.py" in asyncio.run(app.project_action("juego", "save", {}, "ana"))
    assert (P.history("juego")[0]["subject"], P.history("juego")[0]["by"]) == ("Cambios en a.py", "ana")

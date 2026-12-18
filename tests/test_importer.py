"""Importador: solo copia, nunca pisa, no trae la memoria del agente principal ni claves, traduce valores viejos."""

import json

import yaml

from hmi import importer as I


def test_import_plan_and_copy(tmp_path):
    old_hmi, old_hermes, old_team, new = tmp_path / "hmi", tmp_path / ".hermes", tmp_path / "equipo", tmp_path / "nuevo"
    (old_hmi / "data").mkdir(parents=True)
    (old_hmi / "data" / "auth.json").write_text("{}")                         # clave: no se copia
    (old_hmi / "data" / "team-watch.json").write_text(json.dumps({"notify": "selene", "x": ["Selene", 1]}))
    (old_hermes / "memories").mkdir(parents=True)
    (old_hermes / "profile.yaml").write_text("display_name: Selene\n")
    (old_hermes / "memories" / "MEMORY.md").write_text("wallet privada")      # memoria del principal: no se copia
    prof = old_hermes / "profiles" / "dev"
    (prof / "memories").mkdir(parents=True)
    (prof / "config.yaml").write_text("model: {}")
    (prof / "SOUL.md").write_text("soy dev")
    (prof / "memories" / "MEMORY.md").write_text("rol dev")
    (old_team / "proyectos" / "clima").mkdir(parents=True)
    (old_team / "proyectos" / "clima" / "AGENTS.md").write_text("objetivo")
    (new / "hermes").mkdir(parents=True)
    (new / "hermes" / "config.yaml").write_text(yaml.safe_dump({"model": {"base_url": "http://x/v1"}, "terminal": {"backend": "local"}}))
    (new / "data").mkdir()
    (new / "data" / "merit.json").write_text("{}")

    items = I.plan(old_hmi, old_hermes, old_team, new)
    targets = {str(b.relative_to(new)) for _, _, b in items}
    assert "equipo/proyectos/clima" in targets and "hermes/profiles/dev/SOUL.md" in targets
    assert not any("auth" in t or t.startswith("hermes/memories") for t in targets)
    assert I.main(["--desde", str(old_hmi), "--hermes", str(old_hermes), "--equipo", str(old_team), "--a", str(new)]) == 0
    assert not (new / "equipo" / "proyectos" / "clima").exists()               # sin --copiar no toca nada
    I.main(["--desde", str(old_hmi), "--hermes", str(old_hermes), "--equipo", str(old_team), "--a", str(new), "--copiar"])
    assert (new / "equipo" / "proyectos" / "clima" / "AGENTS.md").read_text() == "objetivo"
    assert json.loads((new / "data" / "team-watch.json").read_text())["notify"] == "principal"
    cfg = yaml.safe_load((new / "hermes" / "profiles" / "dev" / "config.yaml").read_text())
    assert cfg["model"]["base_url"] == "http://x/v1" and "terminal" not in cfg
    assert (old_hermes / "profiles" / "dev" / "SOUL.md").read_text() == "soy dev"   # el origen no cambia
    assert I.plan(old_hmi, old_hermes, old_team, new) == []                    # ya está todo: nada que pisar

from hmi import projects


def test_guess_kind_from_description():
    assert projects.guess_kind("Una web hecha con Flask en Python") == "flask"
    assert projects.guess_kind("API con FastAPI") == "fastapi"
    assert projects.guess_kind("panel en Django") == "django"
    assert projects.guess_kind("una página de recetas") == "static"
    assert projects.guess_kind("flasko") == "static"


def test_detect_kind_from_files(tmp_path):
    assert projects.detect_kind(tmp_path) is None
    (tmp_path / "app.py").write_text("from flask import Flask\napp = Flask(__name__)\n")
    assert projects.detect_kind(tmp_path) == "flask"
    (tmp_path / "manage.py").write_text("")
    assert projects.detect_kind(tmp_path) == "django"

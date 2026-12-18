"""Los tests nunca tocan los datos reales ni a Hermes: entorno aislado antes de importar hmi."""

import os
import sys
import tempfile
from pathlib import Path

_tmp = tempfile.mkdtemp(prefix="hmi-test-")
os.environ["HMI_DATA"] = _tmp
os.environ["HMI_SANDBOX"] = "off"            # sin Docker en los tests (tests/test_sandbox.py prueba los argumentos)
os.environ["HMI_SANDBOX_STATE"] = str(Path(_tmp) / "sandbox")
os.environ["HERMES_API_KEY"] = "test-key"
os.environ["HERMES_URL"] = "http://hermes.invalid"
os.environ["HMI_VISION_URL"] = "http://vision.invalid/v1"
os.environ["HMI_PIPER_VOICE"] = str(Path(_tmp) / "no-voice.onnx")
os.environ["HMI_VOICES"] = str(Path(_tmp) / "voices")
os.environ["HMI_HERMES_HOME"] = str(Path(_tmp) / "hermes")   # nunca el Hermes real de la máquina
os.environ["HMI_PREVIEW_DOMAIN"] = "miservidor.lan"   # dominio de ejemplo para las vistas previas
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

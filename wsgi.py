"""Punto d'ingresso WSGI di Risonanze (PythonAnywhere, gunicorn, uWSGI...).

Su PythonAnywhere, nel file WSGI del web app (scheda "Web" -> "WSGI configuration file")
basta lasciare queste righe e sostituire il percorso con la cartella del progetto:

    import sys
    PROJECT = "/home/veylor1/risonanze"
    if PROJECT not in sys.path:
        sys.path.insert(0, PROJECT)
    from wsgi import application
"""
import importlib.util
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

_spec = importlib.util.spec_from_file_location("risonanze_app", BASE_DIR / "app per musica.py")
_module = importlib.util.module_from_spec(_spec)
sys.modules["risonanze_app"] = _module
_spec.loader.exec_module(_module)

application = _module.application
_module.ensure_background_sync()

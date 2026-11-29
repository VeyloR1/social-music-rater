"""Sincronizza una volta gli ascolti Spotify di tutti gli account collegati.

Utile come "Scheduled task" di PythonAnywhere (scheda Tasks), perché il thread
in background del sito può fermarsi quando il processo web viene riavviato:

    python3 /home/veylor1/risonanze/sync_once.py
"""
import importlib.util
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
spec = importlib.util.spec_from_file_location("risonanze_app", BASE_DIR / "app per musica.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.BACKEND.sync_all()
print("Sincronizzazione completata.")

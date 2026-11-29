"""Controlla la configurazione di Risonanze sul server (senza mostrare i segreti).

    python3 check_server.py
"""
import importlib.util
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
spec = importlib.util.spec_from_file_location("risonanze_app", BASE_DIR / "app per musica.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
backend = module.BACKEND


def line(ok, text):
    print(("[OK]   " if ok else "[ERR]  ") + text)


line(bool(backend.fernet), "Chiave di cifratura Fernet caricata")
for name in ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REDIRECT_URI"):
    line(bool(backend.environ.get(name)), f"{name} impostata")
redirect = backend.environ.get("SPOTIFY_REDIRECT_URI", "")
line(redirect.startswith("https://") and redirect.endswith("/auth/spotify/callback"),
     "Redirect URI: " + (redirect or "(vuoto)") + "  <- deve essere identico nel dashboard Spotify")
line(backend.environ.get("RISONANZE_COOKIE_SECURE", "") in ("1", "true", "yes"), "RISONANZE_COOKIE_SECURE=1")
print("\nRaggiungibilità dei servizi esterni (sui piani gratuiti PythonAnywhere serve la whitelist):")
for url in ("https://accounts.spotify.com", "https://api.spotify.com/v1", "https://itunes.apple.com/search?term=test&limit=1"):
    try:
        urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=10)
        line(True, url)
    except urllib.error.HTTPError as error:
        # 401/400 da Spotify significano che il server è raggiungibile
        line(error.code != 403, f"{url} (HTTP {error.code})")
    except Exception as error:
        line(False, f"{url} -> {error}")

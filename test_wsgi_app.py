import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = tempfile.mkdtemp(prefix="risonanze-wsgi-")
_ENV_KEYS = (
    "RISONANZE_DB_PATH", "RISONANZE_FERNET_KEY", "SPOTIFY_CLIENT_ID",
    "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REDIRECT_URI", "RISONANZE_COOKIE_SECURE",
)
_SAVED_ENV = {key: os.environ.get(key) for key in _ENV_KEYS}


def _load_app():
    for key in _ENV_KEYS:
        os.environ.pop(key, None)
    os.environ["RISONANZE_DB_PATH"] = str(Path(TEMP_DIR) / "test.sqlite3")
    os.environ["SPOTIFY_CLIENT_ID"] = "client-id-di-prova"
    os.environ["SPOTIFY_CLIENT_SECRET"] = "segreto-di-prova"
    os.environ["SPOTIFY_REDIRECT_URI"] = "https://esempio.test/auth/spotify/callback"
    spec = importlib.util.spec_from_file_location("risonanze_app_test", BASE_DIR / "app per musica.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


APP = _load_app()


def tearDownModule():
    shutil.rmtree(TEMP_DIR, ignore_errors=True)
    for key, value in _SAVED_ENV.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


class Client:
    def __init__(self):
        self.cookies = {}

    def request(self, method, path, payload=None, host="esempio.test", origin=None):
        body = json.dumps(payload).encode() if payload is not None else b""
        parsed = urlsplit(path)
        environ = {
            "REQUEST_METHOD": method,
            "PATH_INFO": parsed.path,
            "QUERY_STRING": parsed.query,
            "CONTENT_LENGTH": str(len(body)),
            "CONTENT_TYPE": "application/json",
            "HTTP_HOST": host,
            "HTTP_ORIGIN": origin or "https://" + host,
            "wsgi.input": io.BytesIO(body),
            "REMOTE_ADDR": "127.0.0.1",
        }
        if self.cookies:
            environ["HTTP_COOKIE"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        captured = {}

        def start_response(status, headers):
            captured["status"] = int(status.split()[0])
            captured["headers"] = headers

        chunks = APP.application(environ, start_response)
        for name, value in captured["headers"]:
            if name.lower() == "set-cookie":
                jar = SimpleCookie()
                jar.load(value)
                for key, morsel in jar.items():
                    if morsel.value:
                        self.cookies[key] = morsel.value
                    else:
                        self.cookies.pop(key, None)
        raw = b"".join(chunks)
        headers = {name.lower(): value for name, value in captured["headers"]}
        data = None
        if headers.get("content-type", "").startswith("application/json"):
            data = json.loads(raw.decode())
        return captured["status"], data, headers, raw

    def post(self, path, payload=None):
        return self.request("POST", path, payload if payload is not None else {})

    def get(self, path):
        return self.request("GET", path)

    def signup(self, username):
        status, data, _, _ = self.post("/api/auth/register", {"username": username, "password": "password-lunga-123"})
        assert status == 200, (status, data)


class WsgiAppTests(unittest.TestCase):
    def test_home_page_and_assets(self):
        client = Client()
        status, _, headers, raw = client.get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn(b"app-rating-stars", raw)
        status, _, headers, raw = client.get("/assets/mascot.png")
        self.assertEqual((status, headers["content-type"]), (200, "image/png"))
        self.assertTrue(raw.startswith(b"\x89PNG"))
        self.assertEqual(client.get("/non-esiste")[0], 404)

    def test_star_rating_is_at_the_bottom_of_the_main_area(self):
        page = APP.PAGE
        self.assertEqual(page.count('id="app-rating-stars"'), 1)
        stars = page.index('id="app-rating-stars"')
        self.assertGreater(stars, page.index('id="page-settings"'))
        self.assertLess(stars, page.index("</main>"))

    def test_app_rating_is_single_and_permanent(self):
        client = Client()
        client.signup("stelle1")
        status, data, _, _ = client.post("/api/app-rating", {"rating": 4})
        self.assertEqual(status, 200)
        self.assertEqual(data["my_rating"], 4)
        status, data, _, _ = client.post("/api/app-rating", {"rating": 1})
        self.assertEqual(status, 409)
        other = Client()
        other.signup("stelle2")
        self.assertEqual(other.post("/api/app-rating", {"rating": 9})[0], 400)
        status, data, _, _ = other.post("/api/app-rating", {"rating": 2})
        self.assertEqual((status, data["count"], data["average"]), (200, 2, 3.0))
        status, session, _, _ = client.get("/api/session")
        self.assertEqual(session["app_rating"]["my_rating"], 4)

    def test_rating_requires_login(self):
        self.assertEqual(Client().post("/api/app-rating", {"rating": 5})[0], 401)

    def test_leave_group_flow(self):
        owner, member = Client(), Client()
        owner.signup("capo")
        member.signup("ospite")
        status, data, _, _ = owner.post("/api/groups", {"name": "Test"})
        self.assertEqual(status, 201)
        group_id = data["id"]
        status, data, _, _ = owner.post(f"/api/groups/{group_id}/invite")
        self.assertEqual(status, 201)
        self.assertEqual(member.post("/api/groups/join", {"code": data["code"]})[0], 200)
        # il membro esce
        status, data, _, _ = member.post(f"/api/groups/{group_id}/leave")
        self.assertEqual((status, data["group_deleted"], data["owner_transferred"]), (200, False, False))
        status, groups, _, _ = member.get("/api/groups")
        self.assertEqual(groups["groups"], [])
        # non può uscire due volte
        self.assertEqual(member.post(f"/api/groups/{group_id}/leave")[0], 404)
        # il proprietario, ultimo membro, elimina il gruppo uscendo
        status, data, _, _ = owner.post(f"/api/groups/{group_id}/leave")
        self.assertEqual((status, data["group_deleted"]), (200, True))
        self.assertEqual(owner.get("/api/groups")[1]["groups"], [])

    def test_owner_leaves_and_ownership_moves(self):
        owner, member = Client(), Client()
        owner.signup("capo2")
        member.signup("ospite2")
        group_id = owner.post("/api/groups", {"name": "Passaggio"})[1]["id"]
        code = owner.post(f"/api/groups/{group_id}/invite")[1]["code"]
        member.post("/api/groups/join", {"code": code})
        status, data, _, _ = owner.post(f"/api/groups/{group_id}/leave")
        self.assertEqual((status, data["owner_transferred"], data["group_deleted"]), (200, True, False))
        groups = member.get("/api/groups")[1]["groups"]
        self.assertEqual(len(groups), 1)

    def test_spotify_start_redirects_to_spotify(self):
        client = Client()
        client.signup("spoty")
        status, _, headers, _ = client.get("/auth/spotify/start")
        self.assertEqual(status, 303)
        target = urlsplit(headers["location"])
        self.assertEqual(target.netloc, "accounts.spotify.com")
        query = parse_qs(target.query)
        self.assertEqual(query["client_id"], ["client-id-di-prova"])
        self.assertEqual(query["redirect_uri"], ["https://esempio.test/auth/spotify/callback"])
        self.assertIn("user-read-recently-played", query["scope"][0])

    def test_spotify_start_requires_login(self):
        self.assertEqual(Client().get("/auth/spotify/start")[0], 401)

    def test_cross_origin_post_is_rejected(self):
        status, _, _, _ = Client().request(
            "POST", "/api/auth/login", {"username": "a", "password": "b"}, origin="https://sito-malevolo.test"
        )
        self.assertEqual(status, 403)
        status, _, _, _ = Client().request("POST", "/api/auth/login", {"username": "a", "password": "b"})
        self.assertIn(status, (400, 401))


class ConfigHelpersTests(unittest.TestCase):
    def test_fernet_key_is_created_once_and_reused(self):
        backend_module = importlib.import_module("risonanze_backend")
        path = Path(TEMP_DIR) / "chiavi" / "risonanze.fernet.key"
        first = backend_module.resolve_fernet_key({}, path)
        second = backend_module.resolve_fernet_key({}, path)
        self.assertEqual(first, second)
        backend_module.Fernet(first.encode("ascii"))  # chiave valida
        self.assertEqual(backend_module.resolve_fernet_key({"RISONANZE_FERNET_KEY": "abc"}, path), "abc")

    def test_env_file_does_not_override_existing_values(self):
        backend_module = importlib.import_module("risonanze_backend")
        path = Path(TEMP_DIR) / "prova.env"
        path.write_text('# commento\nA=1\nexport B="due"\nC=\'tre\'\nD=\n', encoding="utf-8")
        env = {"A": "gia"}
        self.assertEqual(backend_module.load_env_file(path, env), 2)
        self.assertEqual(env, {"A": "gia", "B": "due", "C": "tre"})
        self.assertEqual(backend_module.load_env_file(Path(TEMP_DIR) / "manca.env", {}), 0)


if __name__ == "__main__":
    unittest.main()

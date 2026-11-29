import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


PASSWORD_ITERATIONS = 310_000
SESSION_SECONDS = 60 * 60 * 24 * 30
OAUTH_STATE_SECONDS = 600
PROFILE_AVATAR_PRESETS = frozenset(
    {"horse", "snake", "band-olive", "band-studio", "red-art", "color-art"}
)
SPOTIFY_SCOPES = ("user-read-recently-played", "user-read-private")
SPOTIFY_API = "https://api.spotify.com/v1"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_REDIRECT_PATH = "/auth/spotify/callback"
SYNC_INTERVAL_SECONDS = 180
PAGE_SIZE = 50
MAX_PAGES_PER_SYNC = 10
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
LOGGER = logging.getLogger(__name__)


def load_env_file(path, environ=None):
    """Legge un file .env (CHIAVE=valore) senza dipendenze esterne.

    Le variabili già presenti nell'ambiente hanno la precedenza.
    """
    environ = os.environ if environ is None else environ
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return 0
    loaded = 0
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, _, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name and value and not environ.get(name):
            environ[name] = value
            loaded += 1
    return loaded


def resolve_fernet_key(environ=None, key_path=None):
    """Restituisce la chiave Fernet: variabile d'ambiente, altrimenti file persistente.

    Se non esiste nessuna delle due, ne genera una nuova e la salva in `key_path`
    (permessi 600 dove supportato) così i token cifrati restano leggibili tra i riavvii.
    """
    environ = os.environ if environ is None else environ
    configured = (environ.get("RISONANZE_FERNET_KEY") or "").strip()
    if configured:
        return configured
    if key_path is None:
        default_db = Path(__file__).with_name("risonanze.sqlite3")
        key_path = Path(environ.get("RISONANZE_DB_PATH", default_db)).with_name("risonanze.fernet.key")
    key_path = Path(key_path)
    try:
        existing = key_path.read_text(encoding="ascii").strip()
        if existing:
            return existing
    except OSError:
        pass
    key = Fernet.generate_key().decode("ascii")
    key_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        # un altro processo l'ha creata nel frattempo: usa quella
        return key_path.read_text(encoding="ascii").strip()
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(key)
    LOGGER.warning("Creata una nuova chiave di cifratura in %s: conservane una copia.", key_path)
    return key


class ServiceError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class SpotifyAPIError(Exception):
    def __init__(self, status, message, retry_after=None):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class MusicBackend:
    def __init__(self, database_path=None, fernet_key=None, environ=None):
        self.environ = os.environ if environ is None else environ
        default_path = Path(__file__).with_name("risonanze.sqlite3")
        self.database_path = str(database_path or self.environ.get("RISONANZE_DB_PATH", default_path))
        configured_key = fernet_key or self.environ.get("RISONANZE_FERNET_KEY")
        try:
            self.fernet = Fernet(configured_key.encode("ascii")) if configured_key else None
        except (ValueError, TypeError) as error:
            raise RuntimeError("RISONANZE_FERNET_KEY non è una chiave Fernet valida.") from error
        self.initialize()

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.database_path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self):
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    avatar_data BLOB,
                    avatar_mime_type TEXT,
                    avatar_preset TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
                CREATE TABLE IF NOT EXISTS oauth_states (
                    state_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS connected_accounts (
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    provider TEXT NOT NULL,
                    provider_user_id TEXT,
                    spotify_display_name TEXT,
                    access_token BLOB NOT NULL,
                    refresh_token BLOB NOT NULL,
                    expires_at INTEGER NOT NULL,
                    last_sync_at TEXT,
                    sync_status TEXT NOT NULL DEFAULT 'pending',
                    sync_error TEXT,
                    retry_after INTEGER,
                    newest_played_at_ms INTEGER,
                    oldest_played_at_ms INTEGER,
                    backfill_complete INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, provider)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS connected_provider_identity
                    ON connected_accounts(provider, provider_user_id)
                    WHERE provider_user_id IS NOT NULL;
                CREATE TABLE IF NOT EXISTS listening_history (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    provider TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    event_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    artist TEXT NOT NULL,
                    album TEXT NOT NULL,
                    artwork_url TEXT NOT NULL,
                    duration_ms INTEGER,
                    release_year INTEGER,
                    played_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (user_id, provider, event_key)
                );
                CREATE INDEX IF NOT EXISTS history_user_played
                    ON listening_history(user_id, played_at DESC);
                CREATE TABLE IF NOT EXISTS music_groups (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    image_url TEXT NOT NULL DEFAULT '',
                    owner_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    UNIQUE(owner_user_id, name)
                );
                CREATE TABLE IF NOT EXISTS group_members (
                    group_id INTEGER NOT NULL REFERENCES music_groups(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    joined_at TEXT NOT NULL,
                    PRIMARY KEY(group_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS group_invites (
                    code_hash TEXT PRIMARY KEY,
                    group_id INTEGER NOT NULL REFERENCES music_groups(id) ON DELETE CASCADE,
                    created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS group_votes (
                    group_id INTEGER NOT NULL REFERENCES music_groups(id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    song_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    artist TEXT NOT NULL,
                    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 10),
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(group_id, user_id, song_key)
                );
                CREATE TABLE IF NOT EXISTS app_ratings (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS group_members_user ON group_members(user_id, group_id);
                CREATE INDEX IF NOT EXISTS group_votes_user ON group_votes(user_id);
                """
            )
            history_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(listening_history)")
            }
            if "release_year" not in history_columns:
                connection.execute("ALTER TABLE listening_history ADD COLUMN release_year INTEGER")
            account_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(connected_accounts)")
            }
            if "retry_after" not in account_columns:
                connection.execute("ALTER TABLE connected_accounts ADD COLUMN retry_after INTEGER")
            if "spotify_display_name" not in account_columns:
                connection.execute("ALTER TABLE connected_accounts ADD COLUMN spotify_display_name TEXT")
            user_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(users)")
            }
            if "avatar_data" not in user_columns:
                connection.execute("ALTER TABLE users ADD COLUMN avatar_data BLOB")
            if "avatar_mime_type" not in user_columns:
                connection.execute("ALTER TABLE users ADD COLUMN avatar_mime_type TEXT")
            if "avatar_preset" not in user_columns:
                connection.execute("ALTER TABLE users ADD COLUMN avatar_preset TEXT")
        try:
            os.chmod(self.database_path, 0o600)
        except OSError:
            pass

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _hash_secret(value):
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @staticmethod
    def _derive_password(password, salt):
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)

    def register(self, username, password):
        username = username.strip()
        if not re.fullmatch(r"[A-Za-z0-9._]{3,24}", username):
            raise ServiceError(400, "Lo username deve avere 3-24 caratteri: lettere, numeri, punto o underscore.")
        if len(password) < 8 or len(password) > 256:
            raise ServiceError(400, "La password deve contenere almeno 8 caratteri.")
        salt = secrets.token_bytes(16)
        password_hash = self._derive_password(password, salt)
        try:
            with self.connection() as connection:
                cursor = connection.execute(
                    "INSERT INTO users(username, password_salt, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (username, salt, password_hash, self._now()),
                )
                return {"id": cursor.lastrowid, "username": username}
        except sqlite3.IntegrityError as error:
            raise ServiceError(409, "Questo username è già registrato.") from error

    def authenticate(self, username, password):
        with self.connection() as connection:
            user = connection.execute(
                "SELECT id, username, password_salt, password_hash FROM users WHERE username = ?",
                (username.strip(),),
            ).fetchone()
        if user is None or not hmac.compare_digest(
            self._derive_password(password, user["password_salt"]), user["password_hash"]
        ):
            raise ServiceError(401, "Username o password non corretti.")
        return {"id": user["id"], "username": user["username"]}

    def create_session(self, user_id):
        token = secrets.token_urlsafe(32)
        expires_at = int(time.time()) + SESSION_SECONDS
        with self.connection() as connection:
            connection.execute(
                "INSERT INTO sessions(token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
                (self._hash_secret(token), user_id, expires_at, self._now()),
            )
            connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (int(time.time()),))
        return token

    def user_for_session(self, token):
        if not token:
            return None
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT users.id, users.username
                FROM sessions JOIN users ON users.id = sessions.user_id
                WHERE sessions.token_hash = ? AND sessions.expires_at > ?
                """,
                (self._hash_secret(token), int(time.time())),
            ).fetchone()
        return dict(row) if row else None

    def delete_session(self, token):
        if token:
            with self.connection() as connection:
                connection.execute("DELETE FROM sessions WHERE token_hash = ?", (self._hash_secret(token),))

    def profile_avatar(self, user_id):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT avatar_data, avatar_mime_type FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        if not row or not row["avatar_data"] or not row["avatar_mime_type"]:
            return None
        return bytes(row["avatar_data"]), row["avatar_mime_type"]

    def profile_avatar_preset(self, user_id):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT avatar_preset FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
        return row["avatar_preset"] if row else None

    def set_profile_avatar_preset(self, user_id, preset):
        if preset not in PROFILE_AVATAR_PRESETS:
            raise ServiceError(400, "Seleziona un avatar predefinito valido.")
        with self.connection() as connection:
            cursor = connection.execute(
                """
                UPDATE users
                SET avatar_data = NULL, avatar_mime_type = NULL, avatar_preset = ?
                WHERE id = ?
                """,
                (preset, user_id),
            )
        if not cursor.rowcount:
            raise ServiceError(404, "Account non trovato.")

    def update_profile_avatar(self, user_id, mime_type, image_data):
        signatures = {
            "image/png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
            "image/jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
            "image/webp": lambda data: len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP",
        }
        if (
            not isinstance(image_data, bytes)
            or not 1 <= len(image_data) <= 2 * 1024 * 1024
            or mime_type not in signatures
            or not signatures[mime_type](image_data)
        ):
            raise ServiceError(400, "Scegli un'immagine PNG, JPG o WebP valida (massimo 2 MB).")
        with self.connection() as connection:
            cursor = connection.execute(
                """
                UPDATE users
                SET avatar_data = ?, avatar_mime_type = ?, avatar_preset = NULL
                WHERE id = ?
                """,
                (image_data, mime_type, user_id),
            )
        if not cursor.rowcount:
            raise ServiceError(404, "Account non trovato.")

    def remove_profile_avatar(self, user_id):
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE users
                SET avatar_data = NULL, avatar_mime_type = NULL, avatar_preset = NULL
                WHERE id = ?
                """,
                (user_id,),
            )

    def group_member_avatar(self, viewer_id, group_id, member_id):
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT member.avatar_data, member.avatar_mime_type, member.avatar_preset
                FROM group_members AS viewer
                JOIN group_members AS group_member ON group_member.group_id = viewer.group_id
                JOIN users AS member ON member.id = group_member.user_id
                WHERE viewer.group_id = ? AND viewer.user_id = ? AND group_member.user_id = ?
                """,
                (group_id, viewer_id, member_id),
            ).fetchone()
        if not row:
            raise ServiceError(404, "Gruppo o membro non trovato.")
        if row["avatar_data"] and row["avatar_mime_type"]:
            return {"image": bytes(row["avatar_data"]), "mime_type": row["avatar_mime_type"]}
        if row["avatar_preset"] in PROFILE_AVATAR_PRESETS:
            return {"preset": row["avatar_preset"]}
        return None

    def require_spotify_configuration(self):
        if not self.fernet:
            raise ServiceError(503, "Spotify non configurato: imposta RISONANZE_FERNET_KEY sul server.")
        required = ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REDIRECT_URI")
        missing = [name for name in required if not self.environ.get(name)]
        if missing:
            LOGGER.warning("Variabili Spotify mancanti: %s", ", ".join(missing))
            raise ServiceError(503, "Spotify non configurato: mancano le variabili OAuth richieste sul server.")

    def start_spotify_oauth(self, user_id):
        self.require_spotify_configuration()
        state = secrets.token_urlsafe(32)
        with self.connection() as connection:
            connection.execute("DELETE FROM oauth_states WHERE expires_at <= ?", (int(time.time()),))
            connection.execute(
                "INSERT INTO oauth_states(state_hash, user_id, expires_at) VALUES (?, ?, ?)",
                (self._hash_secret(state), user_id, int(time.time()) + OAUTH_STATE_SECONDS),
            )
        params = urllib.parse.urlencode(
            {
                "client_id": self.environ["SPOTIFY_CLIENT_ID"],
                "response_type": "code",
                "redirect_uri": self.environ["SPOTIFY_REDIRECT_URI"],
                "scope": " ".join(SPOTIFY_SCOPES),
                "state": state,
            }
        )
        return f"{SPOTIFY_AUTHORIZE_URL}?{params}"

    def _consume_oauth_state(self, state):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT user_id, expires_at FROM oauth_states WHERE state_hash = ?",
                (self._hash_secret(state),),
            ).fetchone()
            connection.execute("DELETE FROM oauth_states WHERE state_hash = ?", (self._hash_secret(state),))
        if not row or row["expires_at"] <= int(time.time()):
            raise ServiceError(400, "La sessione di autorizzazione è scaduta o non è valida.")
        return row["user_id"]

    @staticmethod
    def _form_request(url, fields, headers=None):
        request = urllib.request.Request(
            url,
            data=urllib.parse.urlencode(fields).encode("utf-8"),
            headers={"Content-Type": "application/x-www-form-urlencoded", **(headers or {})},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            try:
                detail = error.read().decode("utf-8", "replace")[:300]
            except Exception:
                detail = ""
            LOGGER.warning("Spotify OAuth HTTP %s: %s", error.code, detail)
            hint = ""
            if "redirect_uri" in detail:
                hint = " Il Redirect URI nel dashboard Spotify non coincide con SPOTIFY_REDIRECT_URI."
            elif "invalid_client" in detail:
                hint = " Client ID o Client Secret non corretti."
            elif "invalid_grant" in detail:
                hint = " Il codice di autorizzazione è scaduto o già usato: riprova."
            raise ServiceError(502, "Spotify non ha completato la richiesta OAuth." + hint) from error
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            LOGGER.warning("Spotify OAuth non raggiungibile: %s", error)
            raise ServiceError(
                502,
                "Spotify non è raggiungibile durante l'autorizzazione. "
                "Su PythonAnywhere gratuito verifica che accounts.spotify.com sia nella lista dei siti consentiti.",
            ) from error

    def finish_spotify_oauth(self, code, state):
        self.require_spotify_configuration()
        user_id = self._consume_oauth_state(state)
        client_id = self.environ["SPOTIFY_CLIENT_ID"]
        client_secret = self.environ["SPOTIFY_CLIENT_SECRET"]
        credentials = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
        token = self._form_request(
            SPOTIFY_TOKEN_URL,
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.environ["SPOTIFY_REDIRECT_URI"],
            },
            {"Authorization": f"Basic {credentials}"},
        )
        if not set(SPOTIFY_SCOPES).issubset(str(token.get("scope") or "").split()):
            raise ServiceError(403, "Spotify non ha autorizzato l'accesso agli ascolti recenti.")
        if not token.get("access_token") or not token.get("refresh_token"):
            raise ServiceError(502, "Spotify non ha restituito i token richiesti.")
        try:
            profile = self._spotify_get("/me", {}, token["access_token"])
        except SpotifyAPIError as error:
            raise ServiceError(502, "Spotify non ha restituito il profilo dell'account collegato.") from error
        if not isinstance(profile, dict):
            raise ServiceError(502, "Spotify non ha restituito un profilo account valido.")
        spotify_user_id = profile.get("id")
        if not isinstance(spotify_user_id, str) or not spotify_user_id:
            raise ServiceError(502, "Spotify non ha restituito un identificativo account valido.")
        display_name = profile.get("display_name")
        if not isinstance(display_name, str) or not display_name.strip():
            display_name = spotify_user_id
        expires_at = int(time.time()) + int(token.get("expires_in", 3600))
        with self.connection() as connection:
            connection.execute(
                """
                INSERT INTO connected_accounts
                    (user_id, provider, provider_user_id, spotify_display_name, access_token, refresh_token,
                     expires_at, sync_status, sync_error)
                VALUES (?, 'spotify', ?, ?, ?, ?, ?, 'pending', NULL)
                ON CONFLICT(user_id, provider) DO UPDATE SET
                    provider_user_id = excluded.provider_user_id,
                    spotify_display_name = excluded.spotify_display_name,
                    access_token = excluded.access_token,
                    refresh_token = excluded.refresh_token,
                    expires_at = excluded.expires_at,
                    sync_status = 'pending',
                    sync_error = NULL
                """,
                (
                    user_id,
                    spotify_user_id,
                    display_name.strip(),
                    self.fernet.encrypt(token["access_token"].encode("utf-8")),
                    self.fernet.encrypt(token["refresh_token"].encode("utf-8")),
                    expires_at,
                ),
            )
        return user_id

    def _decrypt(self, ciphertext):
        try:
            return self.fernet.decrypt(ciphertext).decode("utf-8")
        except InvalidToken as error:
            raise ServiceError(500, "Impossibile decifrare i token. Verifica la chiave RISONANZE_FERNET_KEY.") from error

    def _refresh_access_token(self, account):
        self.require_spotify_configuration()
        credentials = base64.b64encode(
            f"{self.environ['SPOTIFY_CLIENT_ID']}:{self.environ['SPOTIFY_CLIENT_SECRET']}".encode("utf-8")
        ).decode("ascii")
        token = self._form_request(
            SPOTIFY_TOKEN_URL,
            {"grant_type": "refresh_token", "refresh_token": self._decrypt(account["refresh_token"])},
            {"Authorization": f"Basic {credentials}"},
        )
        if not token.get("access_token"):
            raise ServiceError(502, "Spotify non ha rinnovato l'accesso.")
        refresh_token = token.get("refresh_token") or self._decrypt(account["refresh_token"])
        with self.connection() as connection:
            connection.execute(
                """
                UPDATE connected_accounts SET access_token = ?, refresh_token = ?, expires_at = ?
                WHERE user_id = ? AND provider = 'spotify'
                """,
                (
                    self.fernet.encrypt(token["access_token"].encode("utf-8")),
                    self.fernet.encrypt(refresh_token.encode("utf-8")),
                    int(time.time()) + int(token.get("expires_in", 3600)),
                    account["user_id"],
                ),
            )
        return token["access_token"]

    @staticmethod
    def _response_json(response):
        return json.loads(response.read().decode("utf-8"))

    def _spotify_get(self, path, parameters, token):
        url = f"{SPOTIFY_API}{path}"
        if parameters:
            url += "?" + urllib.parse.urlencode(parameters)
        try:
            request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token})
            with urllib.request.urlopen(request, timeout=20) as response:
                return self._response_json(response)
        except urllib.error.HTTPError as error:
            if error.code == 401:
                raise SpotifyAPIError(401, "Spotify ha rifiutato il token.") from error
            if error.code == 429:
                raise SpotifyAPIError(429, "Spotify ha imposto un limite temporaneo.", error.headers.get("Retry-After")) from error
            raise SpotifyAPIError(error.code, f"Spotify API HTTP {error.code}.") from error
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise SpotifyAPIError(0, "Spotify non è raggiungibile.") from error

    def _spotify_get_with_refresh(self, user_id, path, parameters, account):
        token = self._decrypt(account["access_token"])
        if account["expires_at"] <= int(time.time()) + 60:
            token = self._refresh_access_token(account)
        try:
            return self._spotify_get(path, parameters, token)
        except SpotifyAPIError as error:
            if error.status != 401:
                raise
        refreshed = self._load_spotify_account(user_id)
        token = self._refresh_access_token(refreshed)
        return self._spotify_get(path, parameters, token)

    def _load_spotify_account(self, user_id):
        with self.connection() as connection:
            account = connection.execute(
                "SELECT * FROM connected_accounts WHERE user_id = ? AND provider = 'spotify'",
                (user_id,),
            ).fetchone()
        if account is None:
            raise ServiceError(404, "Collega prima il tuo account Spotify.")
        return account

    @staticmethod
    def _timestamp_ms(value):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)

    @staticmethod
    def _track_event(track, played_at):
        track_id = str(track.get("id") or "")
        if not track_id or not played_at:
            return None
        event_key = hashlib.sha256(f"{track_id}\0{played_at}".encode("utf-8")).hexdigest()
        album_data = track.get("album") or {}
        images = album_data.get("images") or []
        artwork = images[0].get("url", "") if images else ""
        artists = ", ".join(item.get("name", "") for item in track.get("artists") or [] if item.get("name"))
        release_date = str(album_data.get("release_date") or "")
        release_year = int(release_date[:4]) if re.fullmatch(r"\d{4}.*", release_date) else None
        return {
            "track_id": track_id,
            "event_key": event_key,
            "title": track.get("name") or "Titolo sconosciuto",
            "artist": artists or "Artista sconosciuto",
            "album": album_data.get("name") or "",
            "artwork_url": artwork if artwork.startswith("https://") else "",
            "duration_ms": track.get("duration_ms"),
            "release_year": release_year,
            "played_at": played_at,
            "played_at_ms": MusicBackend._timestamp_ms(played_at),
        }

    def _store_events(self, user_id, events, provider="spotify"):
        inserted = 0
        if not events:
            return inserted
        with self.connection() as connection:
            for event in events:
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO listening_history
                        (user_id, provider, track_id, event_key, title, artist, album,
                         artwork_url, duration_ms, release_year, played_at, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        provider,
                        event["track_id"],
                        event["event_key"],
                        event["title"],
                        event["artist"],
                        event["album"],
                        event["artwork_url"],
                        event["duration_ms"],
                        event["release_year"],
                        event["played_at"],
                        self._now(),
                    ),
                )
                inserted += cursor.rowcount
        return inserted

    @staticmethod
    def _safe_itunes_artwork(value):
        if not isinstance(value, str) or len(value) > 2048:
            raise ServiceError(400, "La copertina selezionata non è valida.")
        try:
            parsed = urllib.parse.urlsplit(value)
            port = parsed.port
        except ValueError as error:
            raise ServiceError(400, "La copertina selezionata non è valida.") from error
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not re.fullmatch(r"is\d+-ssl\.mzstatic\.com", parsed.hostname, re.IGNORECASE)
            or port not in (None, 443)
            or parsed.username
            or parsed.password
        ):
            raise ServiceError(400, "La copertina selezionata non è valida.")
        return value

    @staticmethod
    def _safe_itunes_preview(value):
        if not isinstance(value, str) or len(value) > 2048:
            return ""
        try:
            parsed = urllib.parse.urlsplit(value)
            port = parsed.port
        except ValueError:
            return ""
        if (
            parsed.scheme != "https"
            or parsed.hostname != "audio-ssl.itunes.apple.com"
            or port not in (None, 443)
            or parsed.username
            or parsed.password
        ):
            return ""
        return value

    def search_tracks(self, query):
        if not isinstance(query, str):
            raise ServiceError(400, "Scrivi il titolo o l'artista da cercare.")
        query = query.strip()
        if len(query) < 2 or len(query) > 100:
            raise ServiceError(400, "La ricerca deve contenere da 2 a 100 caratteri.")
        request = urllib.request.Request(
            f"{ITUNES_SEARCH_URL}?{urllib.parse.urlencode({'term': query, 'entity': 'song', 'limit': 10})}",
            headers={"Accept": "application/json", "User-Agent": "Risonanze/1.0"},
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            LOGGER.warning("Ricerca catalogo musicale non riuscita (HTTP %s).", error.code)
            raise ServiceError(502, "Il catalogo musicale non è al momento raggiungibile.") from error
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as error:
            LOGGER.warning("Ricerca catalogo musicale non riuscita: %s", error)
            raise ServiceError(502, "Il catalogo musicale non è al momento raggiungibile.") from error

        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise ServiceError(502, "Il catalogo musicale ha restituito una risposta non valida.")
        results = []
        for item in payload.get("results", []):
            if not isinstance(item, dict):
                continue
            track_id = item.get("trackId")
            title = item.get("trackName")
            artist = item.get("artistName")
            artwork = item.get("artworkUrl100")
            if isinstance(track_id, bool) or not isinstance(track_id, int) or not isinstance(title, str) or not isinstance(artist, str):
                continue
            if not title.strip() or not artist.strip():
                continue
            try:
                artwork = self._safe_itunes_artwork(artwork)
            except ServiceError:
                continue
            release_date = item.get("releaseDate", "")
            release_year = int(release_date[:4]) if isinstance(release_date, str) and re.fullmatch(r"\d{4}.*", release_date) else None
            results.append({
                "track_id": str(track_id),
                "title": title.strip(),
                "artist": artist.strip(),
                "album": item.get("collectionName") if isinstance(item.get("collectionName"), str) else "",
                "artwork": artwork,
                "release_year": release_year,
                "duration_ms": item.get("trackTimeMillis") if isinstance(item.get("trackTimeMillis"), int) else None,
                "preview_url": self._safe_itunes_preview(item.get("previewUrl")),
            })
        return results

    def add_manual_listen(
        self, user_id, track_id, title, artist, artwork_url, release_year=None, played_at=None, album="", duration_ms=None
    ):
        if (
            not isinstance(track_id, str)
            or not re.fullmatch(r"\d{1,20}", track_id)
            or not isinstance(title, str)
            or not isinstance(artist, str)
        ):
            raise ServiceError(400, "Seleziona un brano valido dal catalogo.")
        title = title.strip()
        artist = artist.strip()
        if not title or not artist:
            raise ServiceError(400, "Seleziona un brano valido dal catalogo.")
        if len(title) > 200 or len(artist) > 200:
            raise ServiceError(400, "Titolo e artista devono avere al massimo 200 caratteri.")
        if not isinstance(album, str) or len(album) > 200:
            raise ServiceError(400, "L'album selezionato non è valido.")
        if duration_ms is not None and (
            not isinstance(duration_ms, int)
            or isinstance(duration_ms, bool)
            or not 0 < duration_ms <= 86_400_000
        ):
            raise ServiceError(400, "La durata selezionata non è valida.")
        artwork_url = self._safe_itunes_artwork(artwork_url)
        if release_year is not None and (
            not isinstance(release_year, int)
            or release_year < 1900
            or release_year > datetime.now(timezone.utc).year
        ):
            raise ServiceError(400, "L'anno di uscita non è valido.")

        if played_at is not None and played_at != "":
            if not isinstance(played_at, str) or len(played_at) > 64:
                raise ServiceError(400, "La data di ascolto non è valida.")
            try:
                parsed_played_at = datetime.fromisoformat(played_at.replace("Z", "+00:00"))
            except ValueError as error:
                raise ServiceError(400, "La data di ascolto non è valida.") from error
            if parsed_played_at.tzinfo is None:
                parsed_played_at = parsed_played_at.astimezone()
        else:
            parsed_played_at = datetime.now(timezone.utc)

        parsed_played_at = parsed_played_at.astimezone(timezone.utc)
        if parsed_played_at > datetime.now(timezone.utc):
            raise ServiceError(400, "La data di ascolto non può essere nel futuro.")
        played_at = parsed_played_at.isoformat(timespec="seconds").replace("+00:00", "Z")
        event = {
            "track_id": track_id,
            "event_key": hashlib.sha256(f"{track_id}\0{played_at}".encode("utf-8")).hexdigest(),
            "title": title,
            "artist": artist,
            "album": album.strip(),
            "artwork_url": artwork_url,
            "duration_ms": duration_ms,
            "release_year": release_year,
            "played_at": played_at,
        }
        return self._store_events(user_id, [event], provider="manual")

    def sync_user(self, user_id):
        self.require_spotify_configuration()
        account = self._load_spotify_account(user_id)
        if account["retry_after"] and account["retry_after"] > int(time.time()):
            wait_seconds = account["retry_after"] - int(time.time())
            raise ServiceError(429, f"Spotify ha chiesto di attendere ancora {wait_seconds} secondi.")
        inserted = 0
        newest = account["newest_played_at_ms"]
        oldest = account["oldest_played_at_ms"]
        backfill_complete = bool(account["backfill_complete"])
        pages = 0
        seen_cursors = set()

        try:
            after_cursor = str(newest) if newest is not None else None
            while pages < MAX_PAGES_PER_SYNC:
                params = {"limit": str(PAGE_SIZE)}
                if after_cursor is not None:
                    params["after"] = after_cursor
                payload = self._spotify_get_with_refresh(
                    user_id, "/me/player/recently-played", params, self._load_spotify_account(user_id)
                )
                items = payload.get("items") or []
                events = [
                    event
                    for item in items
                    if (event := self._track_event(item.get("track") or {}, item.get("played_at")))
                ]
                pages += 1
                if not events:
                    if newest is None:
                        backfill_complete = True
                    break

                inserted += self._store_events(user_id, events)
                page_newest = max(event["played_at_ms"] for event in events)
                page_oldest = min(event["played_at_ms"] for event in events)
                newest = max(newest or 0, page_newest)
                oldest = page_oldest if oldest is None else min(oldest, page_oldest)

                if len(items) < PAGE_SIZE:
                    if account["newest_played_at_ms"] is None:
                        backfill_complete = True
                    break

                cursor = (payload.get("cursors") or {}).get("after") or str(page_newest)
                if cursor == after_cursor or cursor in seen_cursors:
                    break
                seen_cursors.add(cursor)
                after_cursor = cursor

            before_cursor = str(max(0, oldest - 1)) if oldest is not None else None
            while not backfill_complete and pages < MAX_PAGES_PER_SYNC and before_cursor is not None:
                payload = self._spotify_get_with_refresh(
                    user_id,
                    "/me/player/recently-played",
                    {"limit": str(PAGE_SIZE), "before": before_cursor},
                    self._load_spotify_account(user_id),
                )
                items = payload.get("items") or []
                events = [
                    event
                    for item in items
                    if (event := self._track_event(item.get("track") or {}, item.get("played_at")))
                ]
                pages += 1
                if not events:
                    backfill_complete = True
                    break

                inserted += self._store_events(user_id, events)
                page_oldest = min(event["played_at_ms"] for event in events)
                oldest = min(oldest, page_oldest)
                if len(items) < PAGE_SIZE:
                    backfill_complete = True
                    break

                cursor = (payload.get("cursors") or {}).get("before") or str(page_oldest)
                if cursor == before_cursor or cursor in seen_cursors:
                    break
                seen_cursors.add(cursor)
                before_cursor = cursor

            with self.connection() as connection:
                connection.execute(
                    """
                    UPDATE connected_accounts SET
                        newest_played_at_ms = ?, oldest_played_at_ms = ?,
                        backfill_complete = ?, last_sync_at = ?, sync_status = 'connected',
                        sync_error = NULL, retry_after = NULL
                    WHERE user_id = ? AND provider = 'spotify'
                    """,
                    (newest, oldest, int(backfill_complete), self._now(), user_id),
                )
            return {"inserted": inserted, "backfill_complete": backfill_complete}
        except (SpotifyAPIError, ServiceError) as error:
            status = f"HTTP {error.status}" if isinstance(error, SpotifyAPIError) and error.status else "Errore"
            retry_at = None
            if isinstance(error, SpotifyAPIError) and error.status == 429 and error.retry_after:
                status += f" · riprova tra {error.retry_after}s"
                try:
                    retry_at = int(time.time()) + max(0, int(error.retry_after))
                except (TypeError, ValueError):
                    retry_at = None
            with self.connection() as connection:
                connection.execute(
                    """
                    UPDATE connected_accounts SET sync_status = 'error', sync_error = ?, retry_after = ?
                    WHERE user_id = ? AND provider = 'spotify'
                    """,
                    (status, retry_at, user_id),
                )
            status_code = 429 if isinstance(error, SpotifyAPIError) and error.status == 429 else 502
            raise ServiceError(status_code, str(error)) from error

    def sync_all(self):
        with self.connection() as connection:
            user_ids = [
                row["user_id"]
                for row in connection.execute(
                    """
                    SELECT user_id FROM connected_accounts
                    WHERE provider = 'spotify' AND (retry_after IS NULL OR retry_after <= ?)
                    """,
                    (int(time.time()),),
                ).fetchall()
            ]
        for user_id in user_ids:
            try:
                self.sync_user(user_id)
            except ServiceError as error:
                LOGGER.warning("Sincronizzazione Spotify fallita per utente %s: %s", user_id, error)
                continue

    def spotify_status(self, user_id):
        with self.connection() as connection:
            row = connection.execute(
                """
                SELECT provider_user_id, spotify_display_name, last_sync_at, sync_status, sync_error
                FROM connected_accounts WHERE user_id = ? AND provider = 'spotify'
                """,
                (user_id,),
            ).fetchone()
        if not row:
            return {"connected": False}
        return {
            "connected": True,
            "provider_user_id": row["provider_user_id"],
            "display_name": row["spotify_display_name"] or row["provider_user_id"],
            "last_sync_at": row["last_sync_at"],
            "sync_status": row["sync_status"],
            "sync_error": row["sync_error"],
        }

    def disconnect_spotify(self, user_id):
        with self.connection() as connection:
            connection.execute(
                "DELETE FROM connected_accounts WHERE user_id = ? AND provider = 'spotify'",
                (user_id,),
            )

    def history(self, user_id, limit=500):
        with self.connection() as connection:
            rows = connection.execute(
                """
                SELECT provider, track_id, title, artist, album, artwork_url, duration_ms,
                       release_year, played_at, created_at
                FROM listening_history
                WHERE user_id = ?
                ORDER BY played_at DESC, id DESC
                LIMIT ?
                """,
                (user_id, min(max(int(limit), 1), 1000)),
            ).fetchall()
        result = []
        for row in rows:
            played_at = row["played_at"]
            try:
                at = datetime.fromisoformat(played_at.replace("Z", "+00:00")).astimezone().strftime("%d/%m/%y, %H:%M")
            except ValueError:
                at = played_at
            result.append(
                {
                    "provider": row["provider"],
                    "track_id": row["track_id"],
                    "title": row["title"],
                    "artist": row["artist"],
                    "album": row["album"],
                    "artwork": row["artwork_url"],
                    "duration_ms": row["duration_ms"],
                    "platform": "Manuale" if row["provider"] == "manual" else row["provider"].title(),
                    "person": "",
                    "at": at,
                    "createdAt": played_at,
                    "year": row["release_year"],
                }
            )
        return result

    def total_duration_ms(self, user_id):
        with self.connection() as connection:
            row = connection.execute(
                "SELECT COALESCE(SUM(duration_ms), 0) AS total FROM listening_history WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return int(row["total"])

    @staticmethod
    def _song_key(title, artist):
        def normalized(value):
            return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).casefold()).strip()

        return hashlib.sha256(f"{normalized(title)}\0{normalized(artist)}".encode("utf-8")).hexdigest()

    @staticmethod
    def _safe_group_image(value):
        if not value:
            return ""
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            raise ServiceError(400, "L'immagine del gruppo deve usare un URL HTTPS valido.")
        return value

    def create_group(self, user_id, name, image_url=""):
        name = name.strip()
        if not name or len(name) > 50:
            raise ServiceError(400, "Il nome del gruppo deve avere da 1 a 50 caratteri.")
        image_url = self._safe_group_image(image_url)
        try:
            with self.connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO music_groups(name, image_url, owner_user_id, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (name, image_url, user_id, self._now()),
                )
                group_id = cursor.lastrowid
                connection.execute(
                    "INSERT INTO group_members(group_id, user_id, joined_at) VALUES (?, ?, ?)",
                    (group_id, user_id, self._now()),
                )
                return group_id
        except sqlite3.IntegrityError as error:
            raise ServiceError(409, "Hai già creato un gruppo con questo nome.") from error

    def import_groups(self, user_id, groups):
        if not isinstance(groups, list) or len(groups) > 50:
            raise ServiceError(400, "La lista di gruppi da importare non è valida.")
        imported = 0
        for item in groups:
            if not isinstance(item, dict):
                raise ServiceError(400, "I dati di un gruppo locale non sono validi.")
            name = item.get("name")
            image_url = item.get("imageUrl", "")
            if not isinstance(name, str) or not isinstance(image_url, str):
                raise ServiceError(400, "I dati di un gruppo locale non sono validi.")
            name = name.strip()
            if not name or len(name) > 50:
                continue
            image_url = self._safe_group_image(image_url)
            with self.connection() as connection:
                cursor = connection.execute(
                    """
                    INSERT OR IGNORE INTO music_groups(name, image_url, owner_user_id, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (name, image_url, user_id, self._now()),
                )
                group = connection.execute(
                    "SELECT id FROM music_groups WHERE owner_user_id = ? AND name = ?",
                    (user_id, name),
                ).fetchone()
                connection.execute(
                    "INSERT OR IGNORE INTO group_members(group_id, user_id, joined_at) VALUES (?, ?, ?)",
                    (group["id"], user_id, self._now()),
                )
                imported += cursor.rowcount
        return imported

    def list_groups(self, user_id):
        with self.connection() as connection:
            groups = connection.execute(
                """
                SELECT g.id, g.name, g.image_url, g.owner_user_id, owner.username AS owner
                FROM music_groups AS g
                JOIN group_members AS mine ON mine.group_id = g.id AND mine.user_id = ?
                JOIN users AS owner ON owner.id = g.owner_user_id
                ORDER BY g.created_at, g.id
                """,
                (user_id,),
            ).fetchall()
            rating_summary = connection.execute(
                "SELECT AVG(rating) AS average, COUNT(*) AS count FROM group_votes WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            result = []
            for group in groups:
                group_id = group["id"]
                members = connection.execute(
                    """
                    SELECT users.id, users.username, users.avatar_preset,
                           (users.avatar_data IS NOT NULL AND users.avatar_mime_type IS NOT NULL) AS has_avatar
                    FROM group_members JOIN users ON users.id = group_members.user_id
                    WHERE group_members.group_id = ?
                    ORDER BY users.username COLLATE NOCASE
                    """,
                    (group_id,),
                ).fetchall()
                listens = connection.execute(
                    """
                    SELECT h.provider, h.track_id, h.title, h.artist, h.artwork_url, h.played_at
                    FROM listening_history AS h
                    JOIN group_members AS member ON member.user_id = h.user_id
                    WHERE member.group_id = ?
                    ORDER BY h.played_at DESC, h.id DESC
                    LIMIT 5000
                    """,
                    (group_id,),
                ).fetchall()
                ratings = connection.execute(
                    """
                    SELECT song_key, AVG(rating) AS average, COUNT(*) AS count,
                           MAX(CASE WHEN user_id = ? THEN rating END) AS my_rating
                    FROM group_votes WHERE group_id = ? GROUP BY song_key
                    """,
                    (user_id, group_id),
                ).fetchall()
                rating_by_song = {row["song_key"]: row for row in ratings}
                tracks = {}
                for listen in listens:
                    song_key = self._song_key(listen["title"], listen["artist"])
                    track = tracks.get(song_key)
                    if track is None:
                        track = {
                            "song_key": song_key,
                            "title": listen["title"],
                            "artist": listen["artist"],
                            "artwork": listen["artwork_url"],
                            "listen_count": 0,
                            "provider": listen["provider"],
                            "track_id": listen["track_id"],
                            "played_at": listen["played_at"],
                        }
                        tracks[song_key] = track
                    track["listen_count"] += 1
                    if not track["artwork"] and listen["artwork_url"]:
                        track["artwork"] = listen["artwork_url"]
                for song_key, track in tracks.items():
                    rating = rating_by_song.get(song_key)
                    track["average_rating"] = round(rating["average"], 2) if rating else None
                    track["rating_count"] = rating["count"] if rating else 0
                    track["my_rating"] = rating["my_rating"] if rating else None
                sorted_tracks = sorted(
                    tracks.values(),
                    key=lambda track: (
                        track["average_rating"] is None,
                        -(track["average_rating"] or 0),
                        -track["listen_count"],
                        track["title"].casefold(),
                    ),
                )
                result.append(
                    {
                        "id": group_id,
                        "name": group["name"],
                        "image_url": group["image_url"],
                        "owner": group["owner"],
                        "is_owner": group["owner_user_id"] == user_id,
                        "members": [
                            {
                                **dict(member),
                                "has_avatar": bool(member["has_avatar"] or member["avatar_preset"]),
                                "avatar_url": (
                                    f"/api/groups/{group_id}/members/{member['id']}/avatar"
                                    if member["has_avatar"] or member["avatar_preset"]
                                    else ""
                                ),
                            }
                            for member in members
                        ],
                        "tracks": sorted_tracks,
                        "listen_count": len(listens),
                    }
                )
        return {
            "groups": result,
            "my_rating_average": round(rating_summary["average"], 2) if rating_summary["average"] is not None else None,
            "my_rating_count": rating_summary["count"],
        }

    def create_group_invite(self, user_id, group_id):
        code = secrets.token_urlsafe(24)
        with self.connection() as connection:
            is_member = connection.execute(
                "SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
                (group_id, user_id),
            ).fetchone()
            if not is_member:
                raise ServiceError(404, "Gruppo non trovato.")
            connection.execute(
                "INSERT INTO group_invites(code_hash, group_id, created_by, expires_at) VALUES (?, ?, ?, ?)",
                (self._hash_secret(code), group_id, user_id, int(time.time()) + 30 * 24 * 60 * 60),
            )
        return code

    def join_group(self, user_id, code):
        if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,64}", code):
            raise ServiceError(400, "Codice invito non valido.")
        with self.connection() as connection:
            invite = connection.execute(
                "SELECT group_id FROM group_invites WHERE code_hash = ? AND expires_at > ?",
                (self._hash_secret(code), int(time.time())),
            ).fetchone()
            if not invite:
                raise ServiceError(404, "Invito inesistente o scaduto.")
            connection.execute(
                "INSERT OR IGNORE INTO group_members(group_id, user_id, joined_at) VALUES (?, ?, ?)",
                (invite["group_id"], user_id, self._now()),
            )
        return invite["group_id"]

    def leave_group(self, user_id, group_id):
        with self.connection() as connection:
            group = connection.execute(
                "SELECT owner_user_id FROM music_groups WHERE id = ?",
                (group_id,),
            ).fetchone()
            member = connection.execute(
                "SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?",
                (group_id, user_id),
            ).fetchone()
            if not group or not member:
                raise ServiceError(404, "Non fai parte di questo gruppo.")

            connection.execute(
                "DELETE FROM group_invites WHERE group_id = ? AND created_by = ?",
                (group_id, user_id),
            )
            connection.execute(
                "DELETE FROM group_votes WHERE group_id = ? AND user_id = ?",
                (group_id, user_id),
            )

            if group["owner_user_id"] == user_id:
                next_owner = connection.execute(
                    """
                    SELECT user_id FROM group_members
                    WHERE group_id = ? AND user_id != ?
                    ORDER BY joined_at, user_id
                    LIMIT 1
                    """,
                    (group_id, user_id),
                ).fetchone()
                if not next_owner:
                    connection.execute("DELETE FROM music_groups WHERE id = ?", (group_id,))
                    return {"owner_transferred": False, "group_deleted": True}
                connection.execute(
                    "UPDATE music_groups SET owner_user_id = ? WHERE id = ?",
                    (next_owner["user_id"], group_id),
                )

            connection.execute(
                "DELETE FROM group_members WHERE group_id = ? AND user_id = ?",
                (group_id, user_id),
            )
            return {
                "owner_transferred": group["owner_user_id"] == user_id,
                "group_deleted": False,
            }

    def app_rating_summary(self, user_id):
        with self.connection() as connection:
            summary = connection.execute(
                """
                SELECT ROUND(AVG(rating), 2) AS average, COUNT(*) AS count
                FROM app_ratings
                """
            ).fetchone()
            personal = connection.execute(
                "SELECT rating FROM app_ratings WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return {
            "average": summary["average"],
            "count": summary["count"],
            "my_rating": personal["rating"] if personal else None,
        }

    def submit_app_rating(self, user_id, rating):
        if type(rating) is not int or not 1 <= rating <= 5:
            raise ServiceError(400, "Scegli da 1 a 5 stelle.")
        with self.connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO app_ratings(user_id, rating, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(user_id) DO NOTHING
                """,
                (user_id, rating, self._now()),
            )
            if cursor.rowcount == 0:
                raise ServiceError(409, "Hai già lasciato la tua valutazione: non può essere modificata.")
        return self.app_rating_summary(user_id)

    def rate_group_track(self, user_id, group_id, provider, track_id, played_at, rating):
        if type(rating) is not int or not 1 <= rating <= 10:
            raise ServiceError(400, "Il voto deve essere un numero intero da 1 a 10.")
        with self.connection() as connection:
            track = connection.execute(
                """
                SELECT h.title, h.artist
                FROM listening_history AS h
                JOIN group_members AS listener ON listener.user_id = h.user_id
                JOIN group_members AS voter ON voter.group_id = listener.group_id
                WHERE listener.group_id = ? AND voter.user_id = ?
                  AND h.provider = ? AND h.track_id = ? AND h.played_at = ?
                LIMIT 1
                """,
                (group_id, user_id, provider, track_id, played_at),
            ).fetchone()
            if not track:
                raise ServiceError(404, "Il brano non appartiene alla cronologia del gruppo.")
            song_key = self._song_key(track["title"], track["artist"])
            connection.execute(
                """
                INSERT INTO group_votes(group_id, user_id, song_key, title, artist, rating, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(group_id, user_id, song_key) DO UPDATE SET
                    rating = excluded.rating, updated_at = excluded.updated_at
                """,
                (group_id, user_id, song_key, track["title"], track["artist"], rating, self._now()),
            )


def background_sync_loop(backend, stop_event, interval=SYNC_INTERVAL_SECONDS):
    while not stop_event.is_set():
        backend.sync_all()
        if stop_event.wait(interval):
            break


def start_background_sync(backend):
    stop_event = threading.Event()
    thread = threading.Thread(
        target=background_sync_loop,
        args=(backend, stop_event),
        name="risonanze-music-sync",
        daemon=True,
    )
    thread.start()
    return stop_event, thread

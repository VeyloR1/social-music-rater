import sqlite3
import time
import unittest
from datetime import datetime, timedelta, timezone
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from cryptography.fernet import Fernet

from risonanze_backend import MusicBackend, ServiceError, SpotifyAPIError


class MusicBackendTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.key = Fernet.generate_key()
        self.environ = {
            "SPOTIFY_CLIENT_ID": "test-client",
            "SPOTIFY_CLIENT_SECRET": "test-secret",
            "SPOTIFY_REDIRECT_URI": "https://example.test/auth/spotify/callback",
        }
        database_path = Path(self.temporary_directory.name) / "test.sqlite3"
        self.backend = MusicBackend(database_path, self.key.decode("ascii"), self.environ)

    def register(self, username):
        return self.backend.register(username, "correct-horse-battery")

    def add_spotify_account(self, user_id, expires_at=None):
        with self.backend.connection() as connection:
            connection.execute(
                """
                INSERT INTO connected_accounts
                    (user_id, provider, access_token, refresh_token, expires_at)
                VALUES (?, 'spotify', ?, ?, ?)
                """,
                (
                    user_id,
                    self.backend.fernet.encrypt(b"access-token"),
                    self.backend.fernet.encrypt(b"refresh-token"),
                    expires_at or int(time.time()) + 3600,
                ),
            )

    @staticmethod
    def item(track_id, played_at, title=None):
        return {
            "track": {
                "id": track_id,
                "name": title or f"Track {track_id}",
                "artists": [{"name": "Artist"}],
                "album": {
                    "name": "Album",
                    "release_date": "2020-05-01",
                    "images": [{"url": "https://images.example.test/cover.jpg"}],
                },
                "duration_ms": 212_000,
            },
            "played_at": played_at.isoformat().replace("+00:00", "Z"),
        }

    def test_oauth_state_and_tokens_stay_server_side(self):
        user = self.register("spotifyuser")
        authorization_url = self.backend.start_spotify_oauth(user["id"])
        query = parse_qs(urlsplit(authorization_url).query)
        self.assertEqual(query["scope"], ["user-read-recently-played user-read-private"])

        with (
            patch.object(
                self.backend,
                "_form_request",
                return_value={
                    "access_token": "private-access-token",
                    "refresh_token": "private-refresh-token",
                    "expires_in": 3600,
                    "scope": "user-read-recently-played user-read-private",
                },
            ),
            patch.object(
                self.backend,
                "_spotify_get",
                return_value={"id": "spotify-account-id", "display_name": "Lorenz Music"},
            ) as spotify_get,
        ):
            linked_user_id = self.backend.finish_spotify_oauth("authorization-code", query["state"][0])

        self.assertEqual(linked_user_id, user["id"])
        spotify_get.assert_called_once_with("/me", {}, "private-access-token")
        with self.backend.connection() as connection:
            row = connection.execute(
                "SELECT provider_user_id, spotify_display_name, access_token, refresh_token FROM connected_accounts WHERE user_id = ?",
                (user["id"],),
            ).fetchone()
        self.assertEqual(row["provider_user_id"], "spotify-account-id")
        self.assertEqual(row["spotify_display_name"], "Lorenz Music")
        self.assertNotIn(b"private-access-token", row["access_token"])
        self.assertNotIn(b"private-refresh-token", row["refresh_token"])
        self.assertEqual(self.backend._decrypt(row["access_token"]), "private-access-token")
        self.assertEqual(self.backend._decrypt(row["refresh_token"]), "private-refresh-token")
        self.assertEqual(self.backend.spotify_status(user["id"])["display_name"], "Lorenz Music")

    def test_oauth_requires_all_requested_spotify_scopes(self):
        user = self.register("missingprivate")
        authorization_url = self.backend.start_spotify_oauth(user["id"])
        state = parse_qs(urlsplit(authorization_url).query)["state"][0]
        with (
            patch.object(
                self.backend,
                "_form_request",
                return_value={
                    "access_token": "private-access-token",
                    "refresh_token": "private-refresh-token",
                    "expires_in": 3600,
                    "scope": "user-read-recently-played",
                },
            ),
            self.assertRaisesRegex(ServiceError, "non ha autorizzato"),
        ):
            self.backend.finish_spotify_oauth("authorization-code", state)

    def test_password_authentication_and_sessions(self):
        user = self.register("loginuser")
        authenticated = self.backend.authenticate("LOGINUSER", "correct-horse-battery")
        self.assertEqual(authenticated["id"], user["id"])
        session = self.backend.create_session(user["id"])
        self.assertEqual(self.backend.user_for_session(session)["username"], "loginuser")
        self.backend.delete_session(session)
        self.assertIsNone(self.backend.user_for_session(session))

    def test_existing_database_gets_new_sync_and_track_metadata_columns(self):
        database_path = Path(self.temporary_directory.name) / "existing.sqlite3"
        with closing(sqlite3.connect(database_path)) as connection:
            connection.executescript(
                """
                CREATE TABLE users (id INTEGER PRIMARY KEY);
                CREATE TABLE connected_accounts (
                    user_id INTEGER NOT NULL,
                    provider TEXT NOT NULL,
                    provider_user_id TEXT,
                    access_token BLOB NOT NULL,
                    refresh_token BLOB NOT NULL,
                    expires_at INTEGER NOT NULL,
                    last_sync_at TEXT,
                    sync_status TEXT NOT NULL DEFAULT 'pending',
                    sync_error TEXT,
                    newest_played_at_ms INTEGER,
                    oldest_played_at_ms INTEGER,
                    backfill_complete INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, provider)
                );
                CREATE TABLE listening_history (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    provider TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    event_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    artist TEXT NOT NULL,
                    album TEXT NOT NULL,
                    artwork_url TEXT NOT NULL,
                    duration_ms INTEGER,
                    played_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (user_id, provider, event_key)
                );
                """
            )

        MusicBackend(database_path, self.key.decode("ascii"), self.environ)
        with closing(sqlite3.connect(database_path)) as connection:
            account_columns = {row[1] for row in connection.execute("PRAGMA table_info(connected_accounts)")}
            history_columns = {row[1] for row in connection.execute("PRAGMA table_info(listening_history)")}
            user_columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
        self.assertIn("retry_after", account_columns)
        self.assertIn("spotify_display_name", account_columns)
        self.assertIn("release_year", history_columns)
        self.assertIn("avatar_data", user_columns)
        self.assertIn("avatar_mime_type", user_columns)
        self.assertIn("avatar_preset", user_columns)

    def test_profile_avatar_is_persisted_and_can_be_removed(self):
        user = self.register("avataruser")
        image = b"\x89PNG\r\n\x1a\nprofile-image"

        self.assertIsNone(self.backend.profile_avatar(user["id"]))
        self.backend.update_profile_avatar(user["id"], "image/png", image)
        self.assertEqual(self.backend.profile_avatar(user["id"]), (image, "image/png"))

        reopened = MusicBackend(
            self.backend.database_path,
            self.key.decode("ascii"),
            self.environ,
        )
        self.assertEqual(reopened.profile_avatar(user["id"]), (image, "image/png"))
        reopened.remove_profile_avatar(user["id"])
        self.assertIsNone(reopened.profile_avatar(user["id"]))

    def test_profile_avatar_rejects_mismatched_mime_and_oversize_data(self):
        user = self.register("badavatar")
        with self.assertRaisesRegex(ServiceError, "PNG, JPG o WebP"):
            self.backend.update_profile_avatar(user["id"], "image/svg+xml", b"<svg></svg>")
        with self.assertRaisesRegex(ServiceError, "PNG, JPG o WebP"):
            self.backend.update_profile_avatar(user["id"], "image/jpeg", b"\x89PNG\r\n\x1a\n")
        with self.assertRaisesRegex(ServiceError, "PNG, JPG o WebP"):
            self.backend.update_profile_avatar(user["id"], "image/png", b"\x89PNG\r\n\x1a\n" + b"x" * (2 * 1024 * 1024))

    def test_profile_avatar_preset_is_persisted_and_group_visible_only_to_members(self):
        owner = self.register("avatarowner")
        member = self.register("avatarmember")
        outsider = self.register("avataroutsider")
        group_id = self.backend.create_group(owner["id"], "Avatar amici")
        invite = self.backend.create_group_invite(owner["id"], group_id)
        self.backend.join_group(member["id"], invite)

        self.backend.set_profile_avatar_preset(owner["id"], "horse")
        self.assertEqual(self.backend.profile_avatar_preset(owner["id"]), "horse")
        self.assertIsNone(self.backend.profile_avatar(owner["id"]))
        self.assertEqual(
            self.backend.group_member_avatar(member["id"], group_id, owner["id"]),
            {"preset": "horse"},
        )
        member_data = self.backend.list_groups(member["id"])["groups"][0]["members"]
        owner_data = next(item for item in member_data if item["id"] == owner["id"])
        self.assertTrue(owner_data["has_avatar"])
        self.assertEqual(owner_data["avatar_url"], f"/api/groups/{group_id}/members/{owner['id']}/avatar")
        self.assertFalse(next(item for item in member_data if item["id"] == member["id"])["has_avatar"])

        with self.assertRaises(ServiceError) as raised:
            self.backend.group_member_avatar(outsider["id"], group_id, owner["id"])
        self.assertEqual(raised.exception.status, 404)
        with self.assertRaises(ServiceError) as raised:
            self.backend.group_member_avatar(member["id"], group_id, outsider["id"])
        self.assertEqual(raised.exception.status, 404)

        image = b"\x89PNG\r\n\x1a\nprofile-image"
        self.backend.update_profile_avatar(owner["id"], "image/png", image)
        self.assertIsNone(self.backend.profile_avatar_preset(owner["id"]))
        self.assertEqual(
            self.backend.group_member_avatar(member["id"], group_id, owner["id"]),
            {"image": image, "mime_type": "image/png"},
        )
        self.backend.set_profile_avatar_preset(owner["id"], "snake")
        self.assertIsNone(self.backend.profile_avatar(owner["id"]))
        self.assertEqual(self.backend.profile_avatar_preset(owner["id"]), "snake")

        with self.assertRaisesRegex(ServiceError, "avatar predefinito valido"):
            self.backend.set_profile_avatar_preset(owner["id"], "../secret")

    def test_history_is_private_and_deduplicated_per_user(self):
        first_user = self.register("firstuser")
        second_user = self.register("seconduser")
        played_at = datetime.now(timezone.utc)
        event = self.backend._track_event(self.item("track-one", played_at)["track"], played_at.isoformat())

        self.assertEqual(self.backend._store_events(first_user["id"], [event, event]), 1)
        self.assertEqual(self.backend._store_events(second_user["id"], [event]), 1)
        self.assertEqual(len(self.backend.history(first_user["id"])), 1)
        self.assertEqual(len(self.backend.history(second_user["id"])), 1)
        self.assertEqual(self.backend.history(first_user["id"])[0]["provider"], "spotify")
        self.assertEqual(self.backend.history(first_user["id"])[0]["track_id"], "track-one")
        self.assertEqual(self.backend.total_duration_ms(first_user["id"]), 212_000)
        self.assertEqual(self.backend.total_duration_ms(second_user["id"]), 212_000)
        self.assertEqual(self.backend.history(first_user["id"])[0]["duration_ms"], 212_000)
        self.assertEqual(self.backend.history(first_user["id"])[0]["year"], 2020)

    def test_manual_listen_is_saved_and_deduplicated_per_user(self):
        user = self.register("manualuser")
        other_user = self.register("anotheruser")
        played_at = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()

        artwork = "https://is1-ssl.mzstatic.com/image.jpg"
        self.assertEqual(
            self.backend.add_manual_listen(user["id"], "12345", "  Song  ", "  Artist  ", artwork, 2020, played_at, "Album", 212000),
            1,
        )
        self.assertEqual(
            self.backend.add_manual_listen(user["id"], "12345", "Song", "Artist", artwork, 2020, played_at, "Album", 212000),
            0,
        )
        self.assertEqual(
            self.backend.add_manual_listen(other_user["id"], "12345", "Song", "Artist", artwork, 2020, played_at, "Album", 212000),
            1,
        )

        listen = self.backend.history(user["id"])[0]
        self.assertEqual((listen["title"], listen["artist"], listen["platform"]), ("Song", "Artist", "Manuale"))
        self.assertEqual(listen["artwork"], artwork)
        self.assertEqual(listen["year"], 2020)
        self.assertEqual((listen["album"], listen["duration_ms"]), ("Album", 212000))
        self.assertEqual(len(self.backend.history(other_user["id"])), 1)

    def test_manual_listen_validates_required_fields_and_timestamp(self):
        user = self.register("manualvalidation")
        with self.assertRaisesRegex(ServiceError, "Seleziona un brano valido"):
            self.backend.add_manual_listen(user["id"], "123", "", "Artist", "https://is1-ssl.mzstatic.com/image.jpg")
        with self.assertRaisesRegex(ServiceError, "La data di ascolto non è valida"):
            self.backend.add_manual_listen(
                user["id"], "123", "Song", "Artist", "https://is1-ssl.mzstatic.com/image.jpg", played_at="not-a-date"
            )
        future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
        with self.assertRaisesRegex(ServiceError, "non può essere nel futuro"):
            self.backend.add_manual_listen(
                user["id"], "123", "Song", "Artist", "https://is1-ssl.mzstatic.com/image.jpg", played_at=future
            )

    def test_itunes_track_search_returns_safe_catalog_metadata_and_artwork(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"results":[' \
            b'{"trackId":12345,"trackName":" Song ","artistName":" Artist ","collectionName":"Album",' \
            b'"artworkUrl100":"https://is1-ssl.mzstatic.com/image.jpg","previewUrl":"https://audio-ssl.itunes.apple.com/preview.m4a",' \
            b'"releaseDate":"2020-05-01T00:00:00Z",' \
            b'"trackTimeMillis":212000},' \
            b'{"trackId":23456,"trackName":"Unsafe","artistName":"Artist",' \
            b'"artworkUrl100":"https://example.test/cover.jpg","previewUrl":"https://example.test/audio.m4a"}]}'
        with patch("risonanze_backend.urllib.request.urlopen", return_value=response) as urlopen:
            results = self.backend.search_tracks("Song Artist")

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0], {
            "track_id": "12345",
            "title": "Song",
            "artist": "Artist",
            "album": "Album",
            "artwork": "https://is1-ssl.mzstatic.com/image.jpg",
            "release_year": 2020,
            "duration_ms": 212000,
            "preview_url": "https://audio-ssl.itunes.apple.com/preview.m4a",
        })
        self.assertIn("term=Song+Artist", urlopen.call_args.args[0].full_url)

    def test_itunes_preview_rejects_untrusted_hosts(self):
        self.assertEqual(self.backend._safe_itunes_preview("https://example.test/audio.m4a"), "")
        self.assertEqual(self.backend._safe_itunes_preview("http://audio-ssl.itunes.apple.com/audio.m4a"), "")
        self.assertEqual(
            self.backend._safe_itunes_preview("https://audio-ssl.itunes.apple.com/audio.m4a"),
            "https://audio-ssl.itunes.apple.com/audio.m4a",
        )

    def test_manual_artwork_rejects_nonstandard_ports(self):
        with self.assertRaisesRegex(ServiceError, "copertina selezionata non è valida"):
            self.backend._safe_itunes_artwork("https://is1-ssl.mzstatic.com:444/image.jpg")

    def test_itunes_search_rejects_short_queries(self):
        with self.assertRaisesRegex(ServiceError, "da 2 a 100 caratteri"):
            self.backend.search_tracks("x")

    def test_sync_paginates_recent_and_older_pages_without_duplicates(self):
        user = self.register("syncuser")
        self.add_spotify_account(user["id"])
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        recent_items = [
            self.item(f"recent-{index}", now - timedelta(minutes=50 - index))
            for index in range(50)
        ]
        older_items = [
            self.item("older-1", now - timedelta(minutes=52)),
            self.item("older-2", now - timedelta(minutes=51)),
        ]
        pages = [
            {"items": recent_items, "cursors": {"after": "next-after", "before": "oldest"}},
            {"items": [], "cursors": {}},
            {"items": older_items, "cursors": {"before": "end"}},
        ]
        with patch.object(self.backend, "_spotify_get_with_refresh", side_effect=pages) as fetch:
            result = self.backend.sync_user(user["id"])

        self.assertEqual(result["inserted"], 52)
        self.assertTrue(result["backfill_complete"])
        self.assertEqual(len(self.backend.history(user["id"], 1000)), 52)
        self.assertEqual(self.backend.total_duration_ms(user["id"]), 52 * 212_000)
        self.assertIn("after", fetch.call_args_list[1].args[2])
        self.assertIn("before", fetch.call_args_list[2].args[2])

        with patch.object(
            self.backend,
            "_spotify_get_with_refresh",
            return_value={"items": [], "cursors": {}},
        ):
            repeated = self.backend.sync_user(user["id"])
        self.assertEqual(repeated["inserted"], 0)
        self.assertEqual(len(self.backend.history(user["id"], 1000)), 52)

    def test_expired_access_token_is_refreshed_before_api_call(self):
        user = self.register("refreshuser")
        self.add_spotify_account(user["id"], expires_at=int(time.time()) - 1)
        with patch.object(self.backend, "_refresh_access_token", return_value="new-access") as refresh:
            with patch.object(
                self.backend,
                "_spotify_get",
                return_value={"items": [], "cursors": {}},
            ) as spotify_get:
                self.backend.sync_user(user["id"])
        refresh.assert_called_once()
        self.assertEqual(spotify_get.call_args.args[2], "new-access")

    def test_unauthorized_api_response_refreshes_token_and_retries(self):
        user = self.register("retryuser")
        self.add_spotify_account(user["id"])
        with patch.object(self.backend, "_refresh_access_token", return_value="new-access") as refresh:
            with patch.object(
                self.backend,
                "_spotify_get",
                side_effect=[
                    SpotifyAPIError(401, "expired"),
                    {"items": [], "cursors": {}},
                ],
            ) as spotify_get:
                self.backend.sync_user(user["id"])
        refresh.assert_called_once()
        self.assertEqual(spotify_get.call_count, 2)

    def test_spotify_api_request_uses_server_bearer_token(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"items":[]}'
        with patch("risonanze_backend.urllib.request.urlopen", return_value=response) as urlopen:
            self.backend._spotify_get("/me/player/recently-played", {"limit": "50"}, "access-token")

        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer access-token")

    def test_rate_limit_retry_after_is_respected(self):
        user = self.register("limiteduser")
        self.add_spotify_account(user["id"])
        with patch.object(
            self.backend,
            "_spotify_get_with_refresh",
            side_effect=SpotifyAPIError(429, "rate limited", "600"),
        ):
            with self.assertRaises(ServiceError) as raised:
                self.backend.sync_user(user["id"])
        self.assertEqual(raised.exception.status, 429)

        with patch.object(self.backend, "_spotify_get_with_refresh") as fetch:
            with self.assertRaises(ServiceError) as raised:
                self.backend.sync_user(user["id"])
        self.assertEqual(raised.exception.status, 429)
        fetch.assert_not_called()

    def test_group_invites_are_persistent_and_private(self):
        owner = self.register("groupowner")
        member = self.register("groupmember")
        outsider = self.register("groupoutsider")
        group_id = self.backend.create_group(owner["id"], "Amici")
        invite = self.backend.create_group_invite(owner["id"], group_id)

        self.assertEqual(self.backend.join_group(member["id"], invite), group_id)
        self.assertEqual([group["name"] for group in self.backend.list_groups(member["id"])["groups"]], ["Amici"])
        self.assertEqual(self.backend.list_groups(outsider["id"])["groups"], [])
        with self.assertRaises(ServiceError) as raised:
            self.backend.create_group_invite(outsider["id"], group_id)
        self.assertEqual(raised.exception.status, 404)

        with self.backend.connection() as connection:
            connection.execute(
                "UPDATE group_invites SET expires_at = ? WHERE code_hash = ?",
                (int(time.time()) - 1, self.backend._hash_secret(invite)),
            )
        with self.assertRaises(ServiceError) as raised:
            self.backend.join_group(outsider["id"], invite)
        self.assertEqual(raised.exception.status, 404)

    def test_group_members_can_leave_and_owner_is_transferred_or_group_deleted(self):
        owner = self.register("departowner")
        oldest_member = self.register("oldestmember")
        newest_member = self.register("newestmember")
        outsider = self.register("leaveoutsider")
        group_id = self.backend.create_group(owner["id"], "Gruppo da lasciare")
        invite = self.backend.create_group_invite(owner["id"], group_id)
        self.backend.join_group(oldest_member["id"], invite)
        self.backend.join_group(newest_member["id"], invite)
        with self.backend.connection() as connection:
            connection.execute(
                "UPDATE group_members SET joined_at = ? WHERE group_id = ? AND user_id = ?",
                ("2024-01-01T00:00:00+00:00", group_id, oldest_member["id"]),
            )
            connection.execute(
                "UPDATE group_members SET joined_at = ? WHERE group_id = ? AND user_id = ?",
                ("2024-02-01T00:00:00+00:00", group_id, newest_member["id"]),
            )

        with self.assertRaises(ServiceError) as raised:
            self.backend.leave_group(outsider["id"], group_id)
        self.assertEqual(raised.exception.status, 404)

        result = self.backend.leave_group(owner["id"], group_id)
        self.assertEqual(result, {"owner_transferred": True, "group_deleted": False})
        self.assertEqual(self.backend.list_groups(owner["id"])["groups"], [])
        remaining_group = self.backend.list_groups(oldest_member["id"])["groups"][0]
        self.assertEqual(remaining_group["owner"], oldest_member["username"])
        self.assertTrue(remaining_group["is_owner"])
        self.assertEqual(self.backend.leave_group(newest_member["id"], group_id), {
            "owner_transferred": False,
            "group_deleted": False,
        })
        self.assertEqual(self.backend.leave_group(oldest_member["id"], group_id), {
            "owner_transferred": False,
            "group_deleted": True,
        })
        self.assertEqual(self.backend.list_groups(newest_member["id"])["groups"], [])

    def test_app_rating_is_global_and_cannot_be_changed(self):
        first_user = self.register("ratingfirst")
        second_user = self.register("ratingsecond")
        self.assertEqual(
            self.backend.app_rating_summary(first_user["id"]),
            {"average": None, "count": 0, "my_rating": None},
        )

        self.backend.submit_app_rating(first_user["id"], 5)
        with self.assertRaises(ServiceError) as raised:
            self.backend.submit_app_rating(first_user["id"], 1)
        self.assertEqual(raised.exception.status, 409)

        self.backend.submit_app_rating(second_user["id"], 3)
        self.assertEqual(
            self.backend.app_rating_summary(first_user["id"]),
            {"average": 4.0, "count": 2, "my_rating": 5},
        )
        self.assertEqual(
            self.backend.app_rating_summary(second_user["id"])["my_rating"],
            3,
        )
        for invalid_rating in (0, 6, True):
            with self.assertRaises(ServiceError) as raised:
                self.backend.submit_app_rating(second_user["id"], invalid_rating)
            self.assertEqual(raised.exception.status, 400)

    def test_group_tier_ratings_are_shared_and_personal_average_is_updated(self):
        owner = self.register("tierowner")
        member = self.register("tiermember")
        group_id = self.backend.create_group(owner["id"], "Tier amici")
        invite = self.backend.create_group_invite(owner["id"], group_id)
        self.backend.join_group(member["id"], invite)
        played_at = datetime.now(timezone.utc).replace(microsecond=0)
        first_event = self.backend._track_event(
            self.item("song-one", played_at, "Prima").get("track"),
            played_at.isoformat().replace("+00:00", "Z"),
        )
        second_time = played_at + timedelta(minutes=1)
        second_event = self.backend._track_event(
            self.item("song-two", second_time, "Seconda").get("track"),
            second_time.isoformat().replace("+00:00", "Z"),
        )
        self.backend._store_events(owner["id"], [first_event, second_event])

        self.backend.rate_group_track(
            member["id"], group_id, "spotify", first_event["track_id"], first_event["played_at"], 8
        )
        self.backend.rate_group_track(
            member["id"], group_id, "spotify", second_event["track_id"], second_event["played_at"], 6
        )
        groups = self.backend.list_groups(owner["id"])
        self.assertEqual(groups["my_rating_average"], None)
        member_groups = self.backend.list_groups(member["id"])
        self.assertEqual(member_groups["my_rating_average"], 7)
        self.assertEqual(member_groups["my_rating_count"], 2)
        self.assertEqual(member_groups["groups"][0]["tracks"][0]["title"], "Prima")
        self.assertEqual(member_groups["groups"][0]["tracks"][0]["average_rating"], 8)

        self.backend.rate_group_track(
            member["id"], group_id, "spotify", first_event["track_id"], first_event["played_at"], 10
        )
        updated = self.backend.list_groups(member["id"])
        self.assertEqual(updated["my_rating_average"], 8)
        self.assertEqual(updated["my_rating_count"], 2)
        self.assertEqual(updated["groups"][0]["tracks"][0]["rating_count"], 1)

        outsider = self.register("tieroutsider")
        with self.assertRaises(ServiceError) as raised:
            self.backend.rate_group_track(
                outsider["id"], group_id, "spotify", first_event["track_id"], first_event["played_at"], 5
            )
        self.assertEqual(raised.exception.status, 404)
        with self.assertRaises(ServiceError) as raised:
            self.backend.rate_group_track(
                member["id"], group_id, "spotify", first_event["track_id"], first_event["played_at"], 11
            )
        self.assertEqual(raised.exception.status, 400)


if __name__ == "__main__":
    unittest.main()

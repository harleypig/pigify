"""Unit tests for app/config.py.

Characterization tests for the pure config logic: the secret-file reader,
the ``*_FILE`` override model_validator, the production SECRET_KEY guard,
and the CORS defaults. The module exposes a ``settings`` singleton built
at import time; these tests construct fresh ``Settings`` instances with
``_env_file=None`` so no stray ``.env`` is read.
"""

from __future__ import annotations

import os
import tempfile
import unittest

from app.config import _INSECURE_SECRET_KEY, Settings, read_secret_file


class TestReadSecretFile(unittest.TestCase):
    def test_existing_file_returns_stripped_contents(self):
        with tempfile.NamedTemporaryFile("w", suffix=".secret", delete=False) as fh:
            fh.write("  super-secret-value\n")
            path = fh.name
        try:
            self.assertEqual(read_secret_file(path), "super-secret-value")
        finally:
            os.unlink(path)

    def test_missing_path_returns_none(self):
        self.assertIsNone(read_secret_file("/nonexistent/path/to/secret"))


class TestSecretFileOverride(unittest.TestCase):
    def _write_secret(self, contents: str) -> str:
        fd, path = tempfile.mkstemp(suffix=".secret")
        with os.fdopen(fd, "w") as fh:
            fh.write(contents)
        self.addCleanup(os.unlink, path)
        return path

    def test_spotify_client_id_file_overrides_value(self):
        path = self._write_secret("file-provided-spotify-id\n")
        s = Settings(
            _env_file=None,
            SPOTIFY_CLIENT_ID="env-value",
            SPOTIFY_CLIENT_ID_FILE=path,
        )
        self.assertEqual(s.SPOTIFY_CLIENT_ID, "file-provided-spotify-id")

    def test_spotify_client_secret_file_overrides_value(self):
        path = self._write_secret("file-provided-spotify-secret\n")
        s = Settings(
            _env_file=None,
            SPOTIFY_CLIENT_SECRET="env-value",
            SPOTIFY_CLIENT_SECRET_FILE=path,
        )
        self.assertEqual(s.SPOTIFY_CLIENT_SECRET, "file-provided-spotify-secret")

    def test_secret_key_file_overrides_value(self):
        path = self._write_secret("file-provided-secret-key\n")
        s = Settings(_env_file=None, SECRET_KEY_FILE=path)
        self.assertEqual(s.SECRET_KEY, "file-provided-secret-key")

    def test_lastfm_files_override_values(self):
        key_path = self._write_secret("file-provided-api-key\n")
        secret_path = self._write_secret("file-provided-shared-secret\n")
        s = Settings(
            _env_file=None,
            LASTFM_API_KEY_FILE=key_path,
            LASTFM_SHARED_SECRET_FILE=secret_path,
        )
        self.assertEqual(s.LASTFM_API_KEY, "file-provided-api-key")
        self.assertEqual(s.LASTFM_SHARED_SECRET, "file-provided-shared-secret")

    def test_allowlist_and_dev_files_override_values(self):
        # The access allowlist and dev-bypass identity/token are also
        # file-sourceable (file wins over env).
        ids_path = self._write_secret("user-a,user-b\n")
        dev_id_path = self._write_secret("file-dev-id\n")
        token_path = self._write_secret("file-dev-token\n")
        s = Settings(
            _env_file=None,
            ALLOWED_SPOTIFY_IDS="env-ids",
            ALLOWED_SPOTIFY_IDS_FILE=ids_path,
            DEV_SPOTIFY_ID="env-dev-id",
            DEV_SPOTIFY_ID_FILE=dev_id_path,
            DEV_SPOTIFY_REFRESH_TOKEN_FILE=token_path,
        )
        self.assertEqual(s.ALLOWED_SPOTIFY_IDS, "user-a,user-b")
        self.assertEqual(s.allowed_spotify_ids, ["user-a", "user-b"])
        self.assertEqual(s.DEV_SPOTIFY_ID, "file-dev-id")
        self.assertEqual(s.DEV_SPOTIFY_REFRESH_TOKEN, "file-dev-token")

    def test_empty_lastfm_file_leaves_feature_off(self):
        # The optional Last.fm secrets default to an empty placeholder
        # (e.g. /dev/null); an empty file must not enable the feature.
        path = self._write_secret("")
        s = Settings(_env_file=None, LASTFM_API_KEY_FILE=path)
        self.assertEqual(s.LASTFM_API_KEY, "")

    def test_empty_file_does_not_override(self):
        # read_secret_file returns "" (falsy) for an empty file, so the
        # original value is kept.
        path = self._write_secret("")
        s = Settings(
            _env_file=None,
            SPOTIFY_CLIENT_SECRET="env-value",
            SPOTIFY_CLIENT_SECRET_FILE=path,
        )
        self.assertEqual(s.SPOTIFY_CLIENT_SECRET, "env-value")

    def test_missing_file_path_does_not_override(self):
        s = Settings(
            _env_file=None,
            SECRET_KEY="explicit-key",
            SECRET_KEY_FILE="/nonexistent/secret",
        )
        self.assertEqual(s.SECRET_KEY, "explicit-key")

    def test_secret_key_file_satisfies_production_guard(self):
        path = self._write_secret("a-strong-production-key\n")
        s = Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY_FILE=path,
            SPOTIFY_CLIENT_ID="id",
            SPOTIFY_CLIENT_SECRET="secret",
        )
        self.assertEqual(s.SECRET_KEY, "a-strong-production-key")


class TestProductionSecretKeyGuard(unittest.TestCase):
    def test_production_with_default_key_raises(self):
        with self.assertRaises(ValueError):
            Settings(_env_file=None, ENVIRONMENT="production")

    def test_production_case_insensitive_match_raises(self):
        with self.assertRaises(ValueError):
            Settings(_env_file=None, ENVIRONMENT="Production")

    def test_production_with_real_key_passes(self):
        s = Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY="a-real-strong-key",
            SPOTIFY_CLIENT_ID="id",
            SPOTIFY_CLIENT_SECRET="secret",
        )
        self.assertEqual(s.SECRET_KEY, "a-real-strong-key")

    def test_development_with_default_key_passes(self):
        s = Settings(_env_file=None)
        self.assertEqual(s.ENVIRONMENT, "development")
        self.assertEqual(s.SECRET_KEY, _INSECURE_SECRET_KEY)

    def test_any_nondev_env_with_default_key_raises(self):
        # Regression: the check fired only for exactly "production", so
        # ENVIRONMENT=staging booted with the built-in key while the cookie
        # and dev-endpoint checks already treated it as a deployment.
        with self.assertRaisesRegex(ValueError, "SECRET_KEY"):
            Settings(
                _env_file=None,
                ENVIRONMENT="staging",
                SPOTIFY_CLIENT_ID="id",
                SPOTIFY_CLIENT_SECRET="secret",
            )

    def test_any_nondev_env_with_real_key_passes(self):
        s = Settings(
            _env_file=None,
            ENVIRONMENT="staging",
            SECRET_KEY="a-real-strong-key",
            SPOTIFY_CLIENT_ID="id",
            SPOTIFY_CLIENT_SECRET="secret",
        )
        self.assertEqual(s.ENVIRONMENT, "staging")


class TestProductionSpotifyCredentialsGuard(unittest.TestCase):
    def test_production_without_spotify_creds_raises(self):
        # SECRET_KEY satisfied so the guard under test is the Spotify one.
        with self.assertRaises(ValueError):
            Settings(
                _env_file=None,
                ENVIRONMENT="production",
                SECRET_KEY="a-real-strong-key",
            )

    def test_production_with_spotify_creds_passes(self):
        s = Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY="a-real-strong-key",
            SPOTIFY_CLIENT_ID="id",
            SPOTIFY_CLIENT_SECRET="secret",
        )
        self.assertEqual(s.SPOTIFY_CLIENT_ID, "id")

    def test_any_nondev_env_without_spotify_creds_raises(self):
        with self.assertRaisesRegex(ValueError, "SPOTIFY_CLIENT_ID"):
            Settings(
                _env_file=None,
                ENVIRONMENT="staging",
                SECRET_KEY="a-real-strong-key",
            )

    def test_development_without_spotify_creds_passes(self):
        # Development must boot without Spotify creds (dev-bypass / UI work).
        s = Settings(_env_file=None)
        self.assertEqual(s.ENVIRONMENT, "development")
        self.assertEqual(s.SPOTIFY_CLIENT_ID, "")


class TestDevAuthBypassGuard(unittest.TestCase):
    def test_bypass_enabled_in_development_passes(self):
        s = Settings(_env_file=None, ENVIRONMENT="development", DEV_AUTH_BYPASS=True)
        self.assertTrue(s.DEV_AUTH_BYPASS)

    def test_bypass_enabled_in_production_raises(self):
        with self.assertRaises(ValueError):
            Settings(
                _env_file=None,
                ENVIRONMENT="production",
                SECRET_KEY="a-real-strong-key",
                SPOTIFY_CLIENT_ID="id",
                SPOTIFY_CLIENT_SECRET="secret",
                DEV_AUTH_BYPASS=True,
            )

    def test_bypass_enabled_in_any_nondev_env_raises(self):
        # Anything that isn't development must fail closed (e.g. staging).
        # The key and credentials are set so the bypass guard is the one
        # that fires.
        with self.assertRaisesRegex(ValueError, "DEV_AUTH_BYPASS"):
            Settings(
                _env_file=None,
                ENVIRONMENT="staging",
                SECRET_KEY="a-real-strong-key",
                SPOTIFY_CLIENT_ID="id",
                SPOTIFY_CLIENT_SECRET="secret",
                DEV_AUTH_BYPASS=True,
            )

    def test_bypass_disabled_in_production_passes(self):
        s = Settings(
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY="a-real-strong-key",
            SPOTIFY_CLIENT_ID="id",
            SPOTIFY_CLIENT_SECRET="secret",
        )
        self.assertFalse(s.DEV_AUTH_BYPASS)

    def test_bypass_defaults_off(self):
        self.assertFalse(Settings(_env_file=None).DEV_AUTH_BYPASS)


class TestAllowedSpotifyIdsParsing(unittest.TestCase):
    def test_default_is_empty_list(self):
        self.assertEqual(Settings(_env_file=None).allowed_spotify_ids, [])

    def test_comma_separated_is_parsed_and_trimmed(self):
        s = Settings(_env_file=None, ALLOWED_SPOTIFY_IDS="alice, bob ,, carol")
        self.assertEqual(s.allowed_spotify_ids, ["alice", "bob", "carol"])

    def test_single_id(self):
        s = Settings(_env_file=None, ALLOWED_SPOTIFY_IDS="solo")
        self.assertEqual(s.allowed_spotify_ids, ["solo"])

    def test_gate_defaults_on(self):
        # Fail-closed by default: a fresh install gates access (and, with an
        # empty allowlist, denies everyone) rather than being wide open.
        self.assertTrue(Settings(_env_file=None).BUILTIN_AUTH_ENABLED)


class TestCorsDefaults(unittest.TestCase):
    def test_default_cors_origins(self):
        s = Settings(_env_file=None)
        self.assertEqual(
            s.CORS_ORIGINS,
            [
                "https://127.0.0.1:8080",
                "http://127.0.0.1:5000",
            ],
        )

    def test_default_cors_origin_regex_empty(self):
        s = Settings(_env_file=None)
        self.assertEqual(s.CORS_ORIGIN_REGEX, "")


class TestHostUrlDerivation(unittest.TestCase):
    # Arbitrary ports — deliberately NOT the 8080/8000 defaults and NOT any
    # real .env value — so the derivation is proven, not coincidental.
    FE = 19443
    BE = 19000

    def test_default_ports_derive_8080_8000(self):
        # No ports set -> the documented defaults.
        s = Settings(_env_file=None)
        self.assertEqual(s.FRONTEND_PORT, 8080)
        self.assertEqual(s.BACKEND_PORT, 8000)
        self.assertEqual(s.FRONTEND_URL, "https://127.0.0.1:8080")
        self.assertEqual(
            s.SPOTIFY_REDIRECT_URI,
            "https://127.0.0.1:8080/api/auth/spotify/callback",
        )
        self.assertEqual(s.BACKEND_URL, "http://127.0.0.1:8000")
        self.assertIn("https://127.0.0.1:8080", s.CORS_ORIGINS)

    def test_custom_ports_drive_every_url(self):
        # Setting only the ports drives every host-facing URL — the fix for a
        # redirect that ignored a custom FRONTEND_PORT.
        s = Settings(_env_file=None, FRONTEND_PORT=self.FE, BACKEND_PORT=self.BE)
        self.assertEqual(s.FRONTEND_URL, f"https://127.0.0.1:{self.FE}")
        self.assertEqual(
            s.SPOTIFY_REDIRECT_URI,
            f"https://127.0.0.1:{self.FE}/api/auth/spotify/callback",
        )
        self.assertEqual(
            s.LASTFM_CALLBACK_URI,
            f"https://127.0.0.1:{self.FE}/api/integrations/lastfm/callback",
        )
        self.assertEqual(s.BACKEND_URL, f"http://127.0.0.1:{self.BE}")
        self.assertIn(f"https://127.0.0.1:{self.FE}", s.CORS_ORIGINS)

    def test_explicit_url_overrides_derivation(self):
        # An explicit URL wins over the port-derived default.
        s = Settings(
            _env_file=None,
            FRONTEND_PORT=self.FE,
            FRONTEND_URL="https://pigify.example.com",
            SPOTIFY_REDIRECT_URI="https://pigify.example.com/cb",
        )
        self.assertEqual(s.FRONTEND_URL, "https://pigify.example.com")
        self.assertEqual(s.SPOTIFY_REDIRECT_URI, "https://pigify.example.com/cb")


class TestLimitSettings(unittest.TestCase):
    _NAMES = (
        "RECIPE_MAX_PLAYLISTS",
        "RATE_LIMIT_RECIPE_RESOLVE",
        "RATE_LIMIT_PLAYLIST_HYDRATE",
        "RATE_LIMIT_PLAYLIST_QUEUE",
        "RATE_LIMIT_PLAYLIST_TRACKS_ALL",
    )

    def test_zero_is_accepted_as_off(self):
        for name in self._NAMES:
            with self.subTest(name=name):
                s = Settings(_env_file=None, **{name: 0})
                self.assertEqual(getattr(s, name), 0)

    def test_negative_is_refused(self):
        for name in self._NAMES:
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ValueError, name),
            ):
                Settings(_env_file=None, **{name: -1})


if __name__ == "__main__":  # pragma: no cover
    unittest.main()

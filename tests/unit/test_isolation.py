import os
import subprocess
import sys
import unittest
from secrets import token_hex
from unittest.mock import AsyncMock, MagicMock, Mock, call, patch

from app.core.config import IsolatedTestSettings, TestIsolationError, get_settings
from app.core.isolation import _check_s3, verify_test_isolation


def _environment() -> dict[str, str]:
    return {
        "DOCUMIND_ENV": "test",
        "TEST_POSTGRES_TARGET": "127.0.0.1:5434/documind_test",
        "TEST_POSTGRES_PASSWORD": token_hex(24),
        "TEST_REDIS_ENDPOINT": "127.0.0.1:6380",
        "TEST_REDIS_PASSWORD": token_hex(24),
        "TEST_S3_ENDPOINT": "http://127.0.0.1:8334",
        "TEST_S3_BUCKET": "documind-test",
        "TEST_S3_SECRET_KEY": token_hex(24),
    }


class SettingsIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        get_settings.cache_clear()

    def tearDown(self) -> None:
        get_settings.cache_clear()

    def test_development_url_cannot_supply_missing_test_settings(self) -> None:
        with (
            patch.dict(
                os.environ,
                {
                    "DOCUMIND_ENV": "test",
                    "DATABASE_URL": "postgresql+asyncpg://127.0.0.1:5435/documind",
                },
                clear=True,
            ),
            self.assertRaisesRegex(TestIsolationError, "TEST_POSTGRES_TARGET"),
        ):
            get_settings()

    def test_development_targets_are_rejected(self) -> None:
        wrong_targets = [
            ("TEST_POSTGRES_TARGET", "127.0.0.1:5435/documind"),
            ("TEST_POSTGRES_TARGET", "127.0.0.1:5433/documind"),
            ("TEST_REDIS_ENDPOINT", "127.0.0.1:6379"),
            ("TEST_S3_ENDPOINT", "http://127.0.0.1:8333"),
            ("TEST_S3_BUCKET", "documind-dev"),
        ]
        for field, value in wrong_targets:
            with (
                self.subTest(field=field),
                patch.dict(os.environ, _environment() | {field: value}, clear=True),
                self.assertRaisesRegex(TestIsolationError, field),
            ):
                get_settings()

    def test_migrations_reject_invalid_settings_before_running(self) -> None:
        env = os.environ | _environment() | {"TEST_REDIS_ENDPOINT": "127.0.0.1:6379"}
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "Invalid or missing test settings: TEST_REDIS_ENDPOINT.", result.stderr
        )
        self.assertNotIn("Running upgrade", result.stderr)

    def test_offline_migrations_require_live_verification(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
            env=os.environ | _environment(),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Offline test migrations cannot verify isolation.", result.stderr)
        self.assertEqual(result.stdout, "")


class RemoteIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_unexpected_postgres_identity_stops_before_other_services(
        self,
    ) -> None:
        with patch.dict(os.environ, _environment(), clear=True):
            settings = IsolatedTestSettings()
        connection = AsyncMock()
        connection.execute.return_value.one = Mock(
            return_value=("documind_test", "documind_test", None)
        )

        with (
            patch("app.core.isolation._check_redis") as redis,
            patch("app.core.isolation._check_s3") as s3,
            self.assertRaisesRegex(TestIsolationError, "PostgreSQL identity"),
        ):
            await verify_test_isolation(connection, settings)

        self.assertTrue(str(connection.execute.call_args.args[0]).startswith("SELECT"))
        redis.assert_not_called()
        s3.assert_not_called()

    async def test_unexpected_redis_identity_stops_before_storage(self) -> None:
        with patch.dict(os.environ, _environment(), clear=True):
            settings = IsolatedTestSettings()
        connection = AsyncMock()
        connection.execute.return_value.one = Mock(
            return_value=("documind_test", "documind_test", "documind-fnd-002-test")
        )
        reader = AsyncMock()
        reader.readline.side_effect = [
            b"-NOAUTH Authentication required.\r\n",
            b"+OK\r\n",
        ]
        reader.readexactly.return_value = b"$13\r\ndocumind-dev!\r\n"
        writer = Mock(drain=AsyncMock())
        with (
            patch("asyncio.open_connection", return_value=(reader, writer)),
            patch("app.core.isolation._check_s3") as s3,
            self.assertRaisesRegex(TestIsolationError, "Redis identity"),
        ):
            await verify_test_isolation(connection, settings)

        writer.close.assert_called_once()
        s3.assert_not_called()

    def test_s3_rejects_development_bucket_after_metadata_only_requests(self) -> None:
        with patch.dict(os.environ, _environment(), clear=True):
            settings = IsolatedTestSettings()
        connection = Mock()
        private_response = MagicMock()
        private_response.__enter__.return_value.status = 403
        signed_response = MagicMock()
        signed_response.__enter__.return_value.status = 200
        signed_response.__enter__.return_value.read.return_value = (
            b'<ListAllMyBucketsResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            b"<Buckets><Bucket><Name>documind-dev</Name></Bucket></Buckets>"
            b"</ListAllMyBucketsResult>"
        )
        connection.getresponse.side_effect = [private_response, signed_response]
        with (
            patch("app.core.isolation.HTTPConnection", return_value=connection),
            self.assertRaisesRegex(TestIsolationError, "S3 bucket namespace"),
        ):
            _check_s3(settings)

        self.assertEqual(connection.request.call_args_list[0], call("GET", "/"))
        signed_request = connection.request.call_args_list[1]
        self.assertEqual(signed_request.args, ("GET", "/"))
        self.assertIn(
            "Credential=documind-test/",
            signed_request.kwargs["headers"]["Authorization"],
        )

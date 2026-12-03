import asyncio
import hashlib
import hmac
from argparse import ArgumentParser
from datetime import UTC, datetime
from http.client import HTTPConnection, HTTPException
from xml.etree import ElementTree

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.core.config import IsolatedTestSettings, TestIsolationError, get_settings

PROBE_TIMEOUT = 3


async def _check_postgres(connection: AsyncConnection) -> None:
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            result = await connection.execute(
                text(
                    "SELECT current_database(), session_user, "
                    "shobj_description(oid, 'pg_database') "
                    "FROM pg_database WHERE datname = current_database()"
                )
            )
            identity = result.one()
    except SQLAlchemyError, OSError, TimeoutError:
        raise TestIsolationError("Cannot verify test PostgreSQL.") from None

    if identity != ("documind_test", "documind_test", "documind-fnd-002-test"):
        raise TestIsolationError("Unexpected test PostgreSQL identity.")


async def _check_redis(settings: IsolatedTestSettings) -> None:
    host, port = settings.TEST_REDIS_ENDPOINT.split(":")
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            reader, writer = await asyncio.open_connection(host, int(port))
            try:
                # The service must reject Redis commands without authentication.
                writer.write(b"*1\r\n$4\r\nPING\r\n")
                await writer.drain()
                if not (await reader.readline()).startswith(b"-NOAUTH "):
                    raise TestIsolationError(
                        "Test Redis allows unauthenticated access."
                    )

                password = settings.TEST_REDIS_PASSWORD.get_secret_value().encode()
                writer.write(
                    b"*3\r\n$4\r\nAUTH\r\n$13\r\ndocumind-test\r\n"
                    + f"${len(password)}\r\n".encode()
                    + password
                    + b"\r\n"
                )
                await writer.drain()
                if await reader.readline() != b"+OK\r\n":
                    raise TestIsolationError("Test Redis credentials were rejected.")

                writer.write(b"*2\r\n$3\r\nACL\r\n$6\r\nWHOAMI\r\n")
                await writer.drain()
                if await reader.readexactly(20) != b"$13\r\ndocumind-test\r\n":
                    raise TestIsolationError("Unexpected test Redis identity.")
            finally:
                writer.close()
    except OSError, EOFError, TimeoutError, ValueError:
        raise TestIsolationError("Cannot verify test Redis.") from None


def _list_buckets_headers(host: str, secret: str) -> dict[str, str]:
    # Sign the read-only S3 ListBuckets request without adding an SDK.
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    date = timestamp[:8]
    region = "us-east-1"
    scope = f"{date}/{region}/s3/aws4_request"
    digest = hashlib.sha256(b"").hexdigest()
    headers = {
        "host": host,
        "x-amz-content-sha256": digest,
        "x-amz-date": timestamp,
    }
    signed_headers = ";".join(headers)
    canonical_headers = "".join(f"{key}:{value}\n" for key, value in headers.items())
    canonical_request = f"GET\n/\n\n{canonical_headers}\n{signed_headers}\n{digest}"
    request_hash = hashlib.sha256(canonical_request.encode()).hexdigest()
    to_sign = f"AWS4-HMAC-SHA256\n{timestamp}\n{scope}\n{request_hash}"

    signing_key = f"AWS4{secret}".encode()
    for part in (date, region, "s3", "aws4_request"):
        signing_key = hmac.digest(signing_key, part.encode(), "sha256")
    signature = hmac.digest(signing_key, to_sign.encode(), "sha256").hex()
    headers["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential=documind-test/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return headers


def _check_s3(settings: IsolatedTestSettings) -> None:
    host = settings.TEST_S3_ENDPOINT.removeprefix("http://")
    connection = HTTPConnection(host, timeout=PROBE_TIMEOUT)
    try:
        connection.request("GET", "/")
        with connection.getresponse() as response:
            if response.status != 403:
                raise TestIsolationError(
                    "Test S3 did not deny unauthenticated bucket listing."
                )
        connection.close()

        secret = settings.TEST_S3_SECRET_KEY.get_secret_value()
        connection.request("GET", "/", headers=_list_buckets_headers(host, secret))
        with connection.getresponse() as response:
            if response.status != 200:
                raise TestIsolationError("Test S3 credentials were rejected.")
            root = ElementTree.fromstring(response.read(65536))
    except OSError, HTTPException, ElementTree.ParseError:
        raise TestIsolationError("Cannot verify test S3.") from None
    finally:
        connection.close()

    namespace = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
    buckets = root.findall("s3:Buckets/s3:Bucket/s3:Name", namespace)
    if (
        root.tag != f"{{{namespace['s3']}}}ListAllMyBucketsResult"
        or root.findtext("s3:ContinuationToken", namespaces=namespace)
        or [bucket.text for bucket in buckets] != [settings.TEST_S3_BUCKET]
    ):
        raise TestIsolationError("Unexpected test S3 bucket namespace.")


async def verify_test_isolation(
    connection: AsyncConnection, settings: IsolatedTestSettings
) -> None:
    """Verify all test targets without writing data, publishing jobs, or touching objects."""
    await _check_postgres(connection)
    await _check_redis(settings)
    await asyncio.to_thread(_check_s3, settings)


async def verify_test_environment() -> None:
    settings = get_settings()
    if not isinstance(settings, IsolatedTestSettings):
        raise TestIsolationError("Set DOCUMIND_ENV=test to verify test infrastructure.")

    engine = create_async_engine(
        settings.DATABASE_URL, connect_args={"timeout": PROBE_TIMEOUT}
    )
    try:
        async with engine.connect() as connection:
            await verify_test_isolation(connection, settings)
            distance = await connection.scalar(
                text("SELECT '[1,2]'::vector <-> '[1,2]'::vector")
            )
            if distance != 0:
                raise TestIsolationError("Cannot verify test pgvector.")
    except SQLAlchemyError, OSError, TimeoutError:
        raise TestIsolationError("Cannot connect to test PostgreSQL.") from None
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = ArgumentParser(
        description="Verify the isolated DocuMind test environment."
    )
    parser.add_argument(
        "--config-only",
        action="store_true",
        help="Validate settings without network access.",
    )
    args = parser.parse_args()
    try:
        if args.config_only:
            if not isinstance(get_settings(), IsolatedTestSettings):
                raise TestIsolationError(
                    "Set DOCUMIND_ENV=test to verify test infrastructure."
                )
            print("Test settings validated.")
        else:
            asyncio.run(verify_test_environment())
            print("Test PostgreSQL, pgvector, Redis and S3 identities verified.")
    except TestIsolationError as error:
        raise SystemExit(str(error)) from None

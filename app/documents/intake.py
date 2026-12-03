import codecs
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from email.message import Message
from tempfile import SpooledTemporaryFile
from typing import BinaryIO
from unicodedata import category

from fastapi import Request
from pypdf import PdfReader
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from app.core.http import ApiError

MULTIPART_OVERHEAD = 64 * 1024
CHUNK_BYTES = 64 * 1024
CONTENT_TYPES = {"pdf": "application/pdf", "txt": "text/plain"}

# Parser diagnostics can contain fragments of untrusted input.
for library in ("pypdf", "python_multipart"):
    logging.getLogger(library).setLevel(logging.CRITICAL + 1)


@dataclass
class Upload:
    file: BinaryIO
    filename: str
    content_type: str
    size: int


def invalid_file() -> ApiError:
    return ApiError(415, "unsupported_file", "Unsupported file")


def invalid_form() -> ApiError:
    return ApiError(422, "validation_error", "Invalid multipart upload")


def too_large() -> ApiError:
    return ApiError(413, "file_too_large", "File exceeds the upload limit")


class SingleFilePart:
    def __init__(self, file: BinaryIO, limit: int) -> None:
        self.file = file
        self.limit = limit
        self.started = False
        self.complete = False
        self.size = 0
        self.headers: dict[bytes, bytes] = {}
        self.header_name = bytearray()
        self.header_value = bytearray()
        self.header_bytes = 0
        self.filename = ""

    def on_part_begin(self) -> None:
        if self.started:
            raise invalid_form()
        self.started = True

    def append_header(
        self, header: bytearray, data: bytes, start: int, end: int
    ) -> None:
        self.header_bytes += end - start
        if self.header_bytes > MULTIPART_OVERHEAD:
            raise invalid_form()
        header.extend(data[start:end])

    def on_header_field(self, data: bytes, start: int, end: int) -> None:
        self.append_header(self.header_name, data, start, end)

    def on_header_value(self, data: bytes, start: int, end: int) -> None:
        self.append_header(self.header_value, data, start, end)

    def on_header_end(self) -> None:
        name = bytes(self.header_name).lower()
        if name in self.headers:
            raise invalid_form()
        self.headers[name] = bytes(self.header_value)
        self.header_name.clear()
        self.header_value.clear()

    def on_headers_finished(self) -> None:
        raw = self.headers.get(b"content-disposition", b"")
        try:
            disposition = raw.decode("utf-8")
        except UnicodeDecodeError:
            disposition = raw.decode("latin-1")

        message = Message()
        message["Content-Disposition"] = disposition
        filename = message.get_param("filename", header="Content-Disposition")
        if (
            message.get_content_disposition() != "form-data"
            or message.get_param("name", header="Content-Disposition") != "file"
            or not isinstance(filename, str)
            or not 1 <= len(filename) <= 255
            or any(char in "/\\" or category(char) == "Cc" for char in filename)
        ):
            raise invalid_form()

        self.filename = filename

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        self.size += end - start
        if self.size > self.limit:
            raise too_large()
        self.file.write(data[start:end])

    def on_end(self) -> None:
        self.complete = True

    def parser(self, boundary: bytes) -> MultipartParser:
        return MultipartParser(
            boundary,
            {
                "on_part_begin": self.on_part_begin,
                "on_header_field": self.on_header_field,
                "on_header_value": self.on_header_value,
                "on_header_end": self.on_header_end,
                "on_headers_finished": self.on_headers_finished,
                "on_part_data": self.on_part_data,
                "on_end": self.on_end,
            },
        )

    def validated_upload(self) -> Upload:
        if not self.complete or not self.filename or not self.size:
            raise invalid_form()
        _, dot, extension = self.filename.rpartition(".")
        canonical = CONTENT_TYPES.get(extension.lower()) if dot else None
        declared, _ = parse_options_header(self.headers.get(b"content-type"))
        if canonical is None or (
            b"content-type" in self.headers
            and declared not in (b"application/octet-stream", canonical.encode())
        ):
            raise invalid_file()
        self.file.seek(0)
        if canonical == "application/pdf":
            if self.file.read(5) != b"%PDF-":
                raise invalid_file()
            self.file.seek(0)
            try:
                with PdfReader(self.file, strict=True) as pdf:
                    supported = (
                        not pdf.is_encrypted
                        and pdf.root_object["/Pages"]["/Type"] == "/Pages"
                        and len(pdf.pages) > 0
                    )
            except Exception:  # noqa: BLE001
                # Deep parser failures must also use the safe format response.
                raise invalid_file() from None
            if not supported:
                raise invalid_file()
        else:
            decoder = codecs.getincrementaldecoder("utf-8")()
            try:
                while data := self.file.read(CHUNK_BYTES):
                    decoder.decode(data)
                decoder.decode(b"", final=True)
            except UnicodeDecodeError:
                raise invalid_file() from None
        self.file.seek(0)
        return Upload(self.file, self.filename, canonical, self.size)


@asynccontextmanager
async def read_upload(request: Request, limit: int) -> AsyncIterator[Upload]:
    body_limit = limit + MULTIPART_OVERHEAD
    declared_length = request.headers.get("content-length")
    if declared_length is not None:
        if not declared_length.isascii() or not declared_length.isdecimal():
            raise invalid_form()
        digits = declared_length.lstrip("0") or "0"
        if len(digits) > len(str(body_limit)) or int(digits) > body_limit:
            raise too_large()

    media_type, params = parse_options_header(request.headers.get("content-type"))
    boundary = params.get(b"boundary", b"")
    if (
        media_type != b"multipart/form-data"
        or not 1 <= len(boundary) <= 70
        or not boundary.isascii()
        or any(byte < 32 or byte == 127 for byte in boundary)
    ):
        raise invalid_form()

    with SpooledTemporaryFile(max_size=1024 * 1024) as file:
        part = SingleFilePart(file, limit)
        parser = part.parser(boundary)
        received = 0
        try:
            async for chunk in request.stream():
                received += len(chunk)
                if received > body_limit:
                    raise too_large()
                for start in range(0, len(chunk), CHUNK_BYTES):
                    await run_in_threadpool(
                        parser.write, chunk[start : start + CHUNK_BYTES]
                    )
            if declared_length is not None and received != int(digits):
                raise invalid_form()
            parser.finalize()
        except MultipartParseError, ClientDisconnect:
            raise invalid_form() from None
        yield await run_in_threadpool(part.validated_upload)

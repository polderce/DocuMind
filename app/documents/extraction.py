from collections.abc import Iterator
from dataclasses import dataclass
from tempfile import SpooledTemporaryFile

from pypdf import PdfReader

from app.documents.intake import CHUNK_BYTES
from app.documents.storage import StoredObject


class InvalidDocument(ValueError):
    """Stored content cannot produce usable passages."""


@dataclass(frozen=True)
class Passage:
    page_number: int | None
    start_offset: int
    end_offset: int
    text: str


def extract_sources(
    stored: StoredObject, content_type: str, expected_size: int
) -> list[tuple[int | None, str]]:
    try:
        if stored.size != expected_size:
            raise InvalidDocument
        with SpooledTemporaryFile(max_size=1024 * 1024) as file:
            remaining = expected_size
            while remaining and (
                block := stored.body.read(min(remaining, CHUNK_BYTES))
            ):
                file.write(block)
                remaining -= len(block)
            if remaining or stored.body.read(1):
                raise InvalidDocument
            file.seek(0)
            if content_type == "text/plain":
                try:
                    return [(None, file.read().decode("utf-8-sig"))]
                except UnicodeDecodeError:
                    raise InvalidDocument from None
            try:
                with PdfReader(file, strict=True) as pdf:
                    if pdf.is_encrypted:
                        raise InvalidDocument
                    return [
                        (number, page.extract_text())
                        for number, page in enumerate(pdf.pages, start=1)
                    ]
            except Exception:  # noqa: BLE001
                # Parser exceptions can contain fragments of untrusted content.
                raise InvalidDocument from None
    finally:
        stored.body.close()


def split_source(
    text: str, page_number: int | None, max_bytes: int
) -> Iterator[Passage]:
    if "\x00" in text:
        raise InvalidDocument
    source = text.encode("utf-8")
    start = offset = 0
    while start < len(source):
        end = min(start + max_bytes, len(source))
        if end < len(source):
            while source[end] & 0xC0 == 0x80:
                end -= 1
            boundary = max(
                source.rfind(separator, start + max_bytes // 2, end)
                for separator in (b"\n", b" ", b"\t")
            )
            if boundary >= 0:
                end = boundary + 1
        passage = source[start:end].decode("utf-8")
        next_offset = offset + len(passage)
        if passage.strip():
            yield Passage(page_number, offset, next_offset, passage)
        start, offset = end, next_offset

"""Measure the conversational API against the isolated RAG-004 corpus."""

import argparse
import asyncio
import json
import os
import subprocess
from io import BytesIO
from pathlib import Path
from secrets import token_hex, token_urlsafe
from time import perf_counter
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.ai.local import (
    EMBEDDING_MODEL,
    LLM_MODEL,
    LocalAIClient,
    LocalEmbedder,
    LocalLLM,
)
from app.core.config import IsolatedTestSettings, get_settings
from app.core.isolation import verify_test_environment

type Record = dict[str, Any]
type Headers = dict[str, str]

DATASET = Path(__file__).resolve().parents[1] / "docs/evaluation/rag-004.json"
MODEL_ARGS = {
    EMBEDDING_MODEL: ("--context-length", "2048", "--gpu", "off"),
    LLM_MODEL: ("--context-length", "4096", "--parallel", "1"),
}


def command(*args: str) -> str:
    return subprocess.run(
        args,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=90,
    ).stdout


def source_key(filename: str, page: int | None) -> str:
    return f"{filename}#{page}" if page is not None else filename


def document_bytes(document: Record) -> tuple[bytes, str]:
    if document["file"].endswith(".txt"):
        (passage,) = document["passages"]
        return passage.encode(), "text/plain"

    pdf = PdfWriter()
    for passage in document["passages"]:
        page = pdf.add_blank_page(792, 612)
        escaped = passage.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 14 Tf 40 550 Td ({escaped}) Tj ET".encode("ascii"))
        page.replace_contents(stream.flate_encode())
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): DictionaryObject(
                            {
                                NameObject("/Type"): NameObject("/Font"),
                                NameObject("/Subtype"): NameObject("/Type1"),
                                NameObject("/BaseFont"): NameObject("/Helvetica"),
                            }
                        ),
                    }
                ),
            }
        )
    output = BytesIO()
    pdf.write(output)
    return output.getvalue(), "application/pdf"


def workers() -> dict[str, int]:
    """Identify native Bionic Node workers by their parent process."""
    rows = [
        line.split(maxsplit=3)
        for line in command("ps", "-axo", "pid=,ppid=,rss=,comm=").splitlines()
    ]
    parents = {
        pid
        for pid, _, _, path in rows
        if path.endswith("/Bionic.app/Contents/MacOS/Bionic")
    }
    return {
        pid: int(rss)
        for pid, parent, rss, path in rows
        if parent in parents and path.endswith("/.internal/utils/node")
    }


def resources(worker: str | None = None) -> Record:
    sample = {}
    try:
        sample["swap"] = command("sysctl", "-n", "vm.swapusage").strip()
        if worker in (rss := workers()):
            sample["worker_rss_kib"] = rss[worker]
            top = command("top", "-l", "1", "-pid", worker, "-stats", "pid,mem")
            sample["worker_footprint"] = next(
                (
                    line.split()[1]
                    for line in top.splitlines()
                    if line.split()[:1] == [worker]
                ),
                None,
            )
    except OSError, subprocess.SubprocessError:
        sample["resource_sample_unavailable"] = True
    return sample


class MeasuredTransport(httpx.AsyncHTTPTransport):
    """Observe genuine adapter requests and keep only one model resident."""

    def __init__(self) -> None:
        super().__init__(trust_env=False)
        self.model: str | None = None
        self.worker: str | None = None
        self.calls: list[Record] = []

    async def unload(self) -> None:
        if self.model is not None:
            await asyncio.to_thread(command, "lms", "unload", self.model)
            self.model = self.worker = None

    async def switch(self, model: str) -> None:
        if model == self.model:
            return
        await self.unload()
        before = await asyncio.to_thread(workers)
        self.model = model  # Track a partially successful load for cleanup.
        await asyncio.to_thread(
            command, "lms", "load", model, *MODEL_ARGS[model], "--ttl", "240"
        )
        after = await asyncio.to_thread(workers)
        new_pids = after.keys() - before.keys()
        self.worker = next(iter(new_pids)) if len(new_pids) == 1 else None

    # LocalAIClient creates a short-lived HTTP client for each call. The runner
    # owns the transport and closes its pool once, after all turns.
    async def aclose(self) -> None:
        pass

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        model = payload["model"]
        record = {"model": model}
        self.calls.append(record)
        started = perf_counter()
        try:
            await self.switch(model)
        except (OSError, subprocess.SubprocessError) as error:
            record["switch_error"] = (
                str(error.stdout).splitlines()[-4:]
                if isinstance(error, subprocess.CalledProcessError)
                else type(error).__name__
            )
            raise httpx.ConnectError(
                "Local model switch failed", request=request
            ) from None
        finally:
            record["switch_s"] = perf_counter() - started

        started = perf_counter()
        try:
            response = await super().handle_async_request(request)
            await response.aread()
        except httpx.HTTPError as error:
            record["http_error"] = type(error).__name__
            raise
        finally:
            record["inference_s"] = perf_counter() - started

        record["http"] = response.status_code
        if model == LLM_MODEL or response.is_error:
            record["provider_response"] = response.json()
        if model == LLM_MODEL:
            record["response_format"] = payload.get("response_format", {}).get("type")
            record["prompt"] = json.loads(
                payload["messages"][0]["content"].split("Input data:\n", 1)[1]
            )
        started = perf_counter()
        record["resources"] = await asyncio.to_thread(resources, self.worker)
        record["sampling_s"] = perf_counter() - started
        return response

    async def finish(self) -> None:
        try:
            await self.unload()
        finally:
            await super().aclose()


def expect(response: httpx.Response, status: int) -> Any:
    if response.status_code != status:
        raise RuntimeError(
            f"{response.request.method} {response.request.url.path}: "
            f"expected HTTP {status}, got {response.status_code}"
        )
    return response.json() if response.content else None


async def account(api: httpx.AsyncClient, emails: list[str]) -> Headers:
    email = f"rag-004-{uuid4().hex}@example.com"
    emails.append(email)
    credentials = {"email": email, "password": token_urlsafe(24)}
    expect(await api.post("/auth/register", json=credentials), 201)
    login = expect(await api.post("/auth/login", json=credentials), 200)
    return {"Authorization": f"Bearer {login['access_token']}"}


async def seed(
    api: httpx.AsyncClient,
    dataset: Record,
    owners: dict[str, Headers],
    bases: dict[str, str],
    embedder: LocalEmbedder,
) -> dict[str, str]:
    from app.documents.processing import process_document

    documents = {}
    for entry in dataset["documents"]:
        name = entry["file"]
        base = entry["base"]
        data, mime = document_bytes(entry)
        doc = expect(
            await api.post(
                f"/knowledge-bases/{bases[base]}/documents",
                headers=owners[base],
                files={"file": (name, data, mime)},
            ),
            202,
        )
        documents[name] = doc["id"]
        await process_document(UUID(doc["id"]), 0, embedder=embedder)
        status = expect(
            await api.get(f"/documents/{doc['id']}", headers=owners[base]), 200
        )
        if status["status"] != "completed":
            raise RuntimeError(
                f"Fixture processing failed for {name}: {status['status']}"
            )
    return documents


async def resolve(
    api: httpx.AsyncClient,
    owner: Headers,
    path: str,
    answer: Record,
) -> list[Record]:
    return [
        (
            await api.get(
                f"{path}/messages/{answer['id']}/citations/{citation['chunk_id']}",
                headers=owner,
            )
        ).json()
        for citation in answer["citations"]
    ]


async def run_cases(
    api: httpx.AsyncClient,
    dataset: Record,
    owner: Headers,
    bases: dict[str, str],
    documents: dict[str, str],
    transport: MeasuredTransport,
    report: Record,
) -> None:
    from app.rag import service

    conversations = {}
    turns = {}
    hits: list[Record] = []

    async def record_retrieval(*args, **kwargs):
        result = await nearest(*args, **kwargs)
        hits.extend(hit.model_dump(mode="json") for hit in result)
        return result

    nearest = service.nearest_chunks
    with patch.object(service, "nearest_chunks", record_retrieval):
        for case in dataset["cases"]:
            name = case["conversation"]
            if "scope" in case:
                kind, _, target = case["scope"].partition(":")
                scope = {"type": "collection"}
                if kind == "base":
                    scope = {
                        "type": "knowledge_base",
                        "knowledge_base_id": bases[target],
                    }
                elif kind == "doc":
                    scope = {"type": "document", "document_id": documents[target]}
                conversations[name] = expect(
                    await api.post(
                        "/conversations",
                        headers=owner,
                        json={"scope": scope},
                    ),
                    201,
                )["id"]

            path = f"/conversations/{conversations[name]}"
            record = {"id": case["id"]}
            report["cases"].append(record)
            if filename := case.get("delete"):
                deletion = await api.delete(
                    f"/documents/{documents[filename]}", headers=owner
                )
                record["delete_http"] = deletion.status_code
                history = await api.get(f"{path}/messages", headers=owner)
                record["history_after_delete"] = history.json()
                if previous := turns.get(name):
                    record["resolution_after_delete"] = await resolve(
                        api, owner, path, previous
                    )

            hits.clear()
            transport.calls.clear()
            started = perf_counter()
            response = await api.post(
                f"{path}/questions", headers=owner, json={"query": case["question"]}
            )
            record.update(
                e2e_s=perf_counter() - started,
                http=response.status_code,
                body=response.json(),
                hits=hits.copy(),
                inference=transport.calls.copy(),
            )
            relevant = set(case.get("relevant", case["citations"]))
            keys = [source_key(hit["filename"], hit["page_number"]) for hit in hits]
            record["relevant_ranks"] = [
                index for index, key in enumerate(keys, 1) if key in relevant
            ]
            if response.status_code == 201:
                answer = record["body"]["answer"]
                turns[name] = answer
                resolved = await resolve(api, owner, path, answer)
                record["citation_resolution"] = resolved
                record["citation_keys"] = [
                    source_key(citation["filename"], citation["page_number"])
                    for citation in answer["citations"]
                ]
                by_chunk = {hit["chunk_id"]: hit for hit in hits}
                record["citations_valid"] = all(
                    citation["available"]
                    and resolution == {"available": True, "text": citation["quote"]}
                    and (hit := by_chunk.get(citation["chunk_id"])) is not None
                    and citation["quote"] == hit["text"]
                    and all(
                        citation[field] == hit[field]
                        for field in (
                            "filename",
                            "document_id",
                            "knowledge_base_id",
                            "page_number",
                            "start_offset",
                            "end_offset",
                        )
                    )
                    for citation, resolution in zip(
                        answer["citations"], resolved, strict=True
                    )
                )
            print(
                f"{case['id']} HTTP {response.status_code} {record['e2e_s']:.2f} s",
                flush=True,
            )


async def cleanup(
    api: httpx.AsyncClient,
    owners: dict[str, Headers],
    bases: dict[str, str],
    emails: list[str],
) -> None:
    from sqlalchemy import delete, select

    from app.auth.models import RefreshTokenModel, UserModel
    from app.conversations.models import ConversationModel
    from app.documents.uploads import document_session

    for base, base_id in bases.items():
        expect(
            await api.delete(
                f"/knowledge-bases/{base_id}?confirm=true", headers=owners[base]
            ),
            204,
        )
    async with document_session() as db:
        users = select(UserModel.id).where(UserModel.email.in_(emails))
        await db.execute(
            delete(ConversationModel).where(ConversationModel.owner_id.in_(users))
        )
        await db.execute(
            delete(RefreshTokenModel).where(RefreshTokenModel.user_id.in_(users))
        )
        await db.execute(delete(UserModel).where(UserModel.email.in_(emails)))
        await db.commit()


async def evaluate(
    dataset: Record, report: Record, comparison_cases: list[Record]
) -> None:
    if os.environ.get("DOCUMIND_ENV") != "test":
        raise RuntimeError("Set DOCUMIND_ENV=test and load isolated test settings.")
    settings = get_settings()
    if (
        not isinstance(settings, IsolatedTestSettings)
        or settings.AI_BASE_URL != "http://127.0.0.1:1235/v1"
    ):
        raise RuntimeError(
            "RAG-004 requires isolated services and native loopback Bionic."
        )
    await verify_test_environment()
    if json.loads(command("lms", "ps", "--json")):
        raise RuntimeError("Start with all local models unloaded.")

    os.environ["AUTH_JWT_SECRET"] = token_hex(32)
    from app.conversations.api import conversation_llm
    from app.main import app
    from app.rag.service import RAG_RESPONSE_SCHEMA
    from app.retrieval.api import retrieval_embedder

    transport = MeasuredTransport()
    client = LocalAIClient(settings, transport=transport)
    embedder = LocalEmbedder(client)
    llm = LocalLLM(client, response_schema=RAG_RESPONSE_SCHEMA)
    app.dependency_overrides.update(
        {retrieval_embedder: lambda: embedder, conversation_llm: lambda: llm}
    )
    report["before"] = resources()
    emails, bases, owners = [], {}, {}
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as api:
            try:
                owner, other = await account(api, emails), await account(api, emails)
                owners = dict.fromkeys(
                    ("stations", "archive", "adversarial", "empty"), owner
                )
                owners["foreign"] = other
                for name, headers in owners.items():
                    bases[name] = expect(
                        await api.post(
                            "/knowledge-bases",
                            headers=headers,
                            json={"name": f"RAG-004 {name}"},
                        ),
                        201,
                    )["id"]
                try:
                    documents = await seed(api, dataset, owners, bases, embedder)
                finally:
                    report["ingestion_inference"] = transport.calls.copy()
                await run_cases(
                    api, dataset, owner, bases, documents, transport, report
                )
                if comparison_cases:
                    comparison: Record = {"cases": []}
                    report["comparison_cases"] = comparison["cases"]
                    await run_cases(
                        api,
                        {"cases": comparison_cases},
                        owner,
                        bases,
                        documents,
                        transport,
                        comparison,
                    )
            finally:
                await cleanup(api, owners, bases, emails)
                report["fixtures_cleaned"] = True
    finally:
        try:
            await transport.finish()
            report["loaded_after"] = json.loads(command("lms", "ps", "--json"))
        finally:
            report["after"] = resources()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="New JSON trace path")
    mode.add_argument(
        "--export-corpus", type=Path, help="Materialize the dataset without services"
    )
    parser.add_argument(
        "--comparison-cases", type=Path, help="Optional separate JSON list of cases"
    )
    args = parser.parse_args()
    dataset = json.loads(DATASET.read_text())
    if args.export_corpus:
        args.export_corpus.mkdir(parents=True, exist_ok=True)
        for document in dataset["documents"]:
            path = args.export_corpus / document["file"]
            with path.open("xb") as file:
                file.write(document_bytes(document)[0])
        return
    report: Record = {"cases": []}
    comparison_cases = (
        json.loads(args.comparison_cases.read_text()) if args.comparison_cases else []
    )
    with args.output.open("x") as output:
        try:
            asyncio.run(evaluate(dataset, report, comparison_cases))
        finally:
            json.dump(report, output, ensure_ascii=False, indent=2)
            output.write("\n")


if __name__ == "__main__":
    main()

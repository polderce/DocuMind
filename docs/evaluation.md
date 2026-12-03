# DOC-001 local AI evaluation

## Environment and connectivity

Measured on December 3, 2026 on a MacBook Pro M3 Pro with 11 CPU cores,
14 GPU cores, 18 GiB of unified memory, and macOS 27.2.1. The native server
process was Bionic 1.2.4+8. Its only TCP listener on port 1235 was
`127.0.0.1:1235`. Both candidate IDs were returned by `GET /v1/models` from
macOS loopback and from the existing SeaweedFS Compose container via
`host.docker.internal:1235` on Docker Engine 29.9.2, with proxying disabled
for the container check. [Bionic release notes](https://lmstudio.ai/changelog/bionic-v1.2.4)

| API model ID | Local artifact | Runtime |
|---|---|---|
| `text-embedding-qwen3-embedding-0.6b` | GGUF Q8_0, 639,150,592 bytes | llama.cpp 2.84.0 Apple Metal build, measured on CPU with `--gpu off` |
| `qwen/qwen3.5-9b` | MLX 4-bit, 5,977,257,833 bytes | LM Studio MLX 1.15.2, verified in the running inference worker |

The probes used synthetic input and sequential model loads. Latency was timed
at the HTTP client. Memory snapshots use the inference worker's macOS
`top` `MEM` footprint, `ps` RSS, and host-wide swap usage. These are snapshots
of a running desktop session with Docker active.

## Embeddings

- Automatic loading returned HTTP 400. An explicit load with a 2048-token
  context and `--gpu off` succeeded in 1.11 s. Bionic reported a model size of
  609.54 MiB and the loaded instance reported context 2048. The inference
  worker used 585 MiB of footprint and approximately 969 MiB RSS after four
  short requests. Host swap usage was about 0.88 GiB beforehand and 2.32 GiB
  after the requests, with other desktop processes active.
- The four singleton requests completed in 35–237 ms after load. Each
  returned 1024 floats with L2 norm 1 within 0.000001. Use **cosine distance**
  (`<=>` in pgvector) and `vector(1024)` for the future exact search.
  [pgvector querying](https://github.com/pgvector/pgvector#querying)
- Send plain text for documents and format questions as
  `Instruct: Given a user question, retrieve relevant passages that answer the question\nQuery: {question}`,
  with a literal newline between the two lines. For a synthetic question
  about storing a faulty battery, cosine similarity was 0.605 for the relevant
  passage and 0.170 for an unrelated passage. The raw question scored
  0.664 and 0.243 respectively. The instructed query follows Qwen's retrieval
  recipe. [Qwen model card](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B)
- Repeated-word inputs with 1951 and 2151 words returned vectors in 0.89 s
  and 1.05 s. The endpoint reported zero input tokens in both cases, so the
  complete input coverage and overflow behavior are unverified. Keep inputs
  within the configured 2048-token window, including query formatting. The
  catalog lists an upper context of 32768 tokens.

## Generation

After the developer switched to the standard LM Studio MLX runtime, the
9B model loaded in 14.08 s with the embedding model unloaded. The API
reported engine `mlx-llm`, loaded context 4096, and parallelism 1. The
worker loaded the MLX 1.15.2 runtime libraries. Both requests used
`POST /v1/chat/completions` with `max_tokens=512`, `reasoning_effort="none"`,
and `chat_template_kwargs.enable_thinking=false`. The model was unloaded
after the checks.

| Synthetic request | Input / output tokens | End-to-end | Time to first token | Decode rate |
|---|---:|---:|---:|---:|
| Stream a cabinet inventory summary | 65 / 67 | 2.866 s | 0.536 s | 28.34 tokens/s |
| Recover a code placed before 3450 repetitions of ` test` | 3486 / 6 | 12.426 s | — | — |

Time to first token runs from request start to the first content event. The
decode rate uses the API completion token count minus one, divided by the
time between the first and last content events. The long request used the
non-streaming response format used by the adapter. Both responses reported
`finish_reason=stop` and zero reasoning tokens.

The short response included “The blue cabinet contains three flashlights and
two radios, while a spare radio is stored in the red cabinet. Consequently,
the total inventory includes three flashlights and three radios.” The long
request returned the expected `MAPLE-73`. This verifies a 3486-token
input with room reserved for up to 512 output tokens in the 4096-token
configuration. Behavior beyond the configured window and generation of a full
512-token response were outside these probes.

| Memory snapshot | Worker footprint (`top MEM`) | Worker RSS | Host swap used |
|---|---:|---:|---:|
| Before load | — | — | 2.24 GiB |
| After load | 6.32 GiB | 904 MiB | 3.35 GiB |
| After short request | 6.44 GiB | 801 MiB | 3.35 GiB |
| After long request | 6.80 GiB | 741 MiB | 4.15 GiB |

The highest observed footprint was 6.80 GiB. Keep model residency sequential
on this 18 GiB host. Earlier attempts on oMLX 0.7.0 were rejected because
its dynamic caps of 2.56 GB and 3.09 GB were below the engine's reported
5.82 GB requirement. The successful MLX run used the existing guardrails.

## Automated coverage

DocuMind has separate embedding and generation contracts with deterministic
test doubles. HTTP transport tests use synthetic responses and verify request
formatting, local endpoint validation, redirect refusal, and serialization
across adapters. The local client has no external provider or fallback.

# DOC-005 exact search baseline

## Reproduction

Run from the repository root with the locked Python environment, the isolated
`.env.test` configuration, and the test stack stopped. On a fresh test database,
uncomment the two bootstrap commands to apply the existing Alembic revisions.
[Test environment setup](setup.md#on-demand-testing)

```sh
(
  set -eu
  export DOCUMIND_ENV=test
  test_compose() {
    docker compose -p documind-test -f compose.test.yaml --env-file .env.test "$@"
  }
  trap 'test_compose stop postgres redis s3' EXIT
  # test_compose up -d --wait --wait-timeout 120
  # uv run --locked --env-file .env.test alembic upgrade head
  test_compose up -d --wait --wait-timeout 60 postgres
  uv run --locked --no-sync --env-file .env.test python -m scripts.benchmark_exact_search
)
```

The script verifies the PostgreSQL host configuration, database name, role,
and isolation marker before creating temporary copies of the three retrieval
tables with their current columns, storage settings, and indexes. It loads and
analyzes one corpus at a time, rolls it back after measurement, and prints the
complete text plan for each case with the query vector abbreviated. PostgreSQL
is the only service used during measurement.
[Benchmark script](../scripts/benchmark_exact_search.py)

## Environment and methodology

Measured December 3, 2026 on a MacBook Pro with an Apple M3 Pro (11 CPU cores,
18 GiB unified memory) and macOS 27.2.1. Docker Engine 29.9.2 reported a Linux
arm64 VM with 4 CPUs and 5.78 GiB RAM. The Compose-pinned image ran PostgreSQL
18.7 (Debian 18.7-1.pgdg13+2), pgvector 0.8.7, and Alembic revision
`91dc42b7a316`. Settings were `jit=on`, `shared_buffers=128MB`,
`temp_buffers=8MB`, and `work_mem=4MB`. The client ran on macOS with Python
3.14.4. The reported run took 3.61 s including fixture loading and plan
collection, with PostgreSQL already healthy.

- Each corpus has two owners with five knowledge bases each and two documents
  per base. All documents are accepted, completed, and active. Every document
  has 5, 50, or 500 chunks according to corpus size. The document and knowledge
  base scopes select one document and its parent base. Collection selects all
  documents of the first owner. Selectivity is eligible chunks divided by
  total chunks across both owners.
- Each chunk has 1,060 ASCII characters and a deterministic dense
  `vector(1024)` generated from its chunk number with SHAKE128. The query vector
  comes from a distinct fixed input to the same generator. The script calls
  `nearest_chunks` with top-10, cosine distance (`<=>`), and the existing
  chunk-ID tie-breaker. It checks result count, scope, and ordering during
  warm-up. [Exact retrieval implementation](../app/retrieval/queries.py)
- Each case runs three warm-ups and 30 sequential measured calls on a single
  connection. Client timings include parameter encoding, the database round
  trip, and result validation. p50 is the median and p95 is the 29th observation
  in sorted order. A separate `EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)` runs the
  captured statement with the same bound parameters and reports PostgreSQL
  planning and execution times. HTTP handling, scope preflight, connection
  setup, and embedding inference are outside the timed interval.
- Embedding inference was skipped. DOC-001 separately observed 35–237 ms for
  four singleton embedding requests after model loading, measured at the
  inference HTTP client. Those requests used a different workload.
  [DOC-001 embeddings](#embeddings)

## Results

All times are in milliseconds. PostgreSQL execution time is one instrumented
sample per case. Buffer counts are local hits/reads at the plan's `Limit`.

| Corpus chunks | Scope | Eligible chunks | Client p50 | Client p95 | PG planning | PG execution | Local hits/reads |
|---:|---|---:|---:|---:|---:|---:|---:|
| 100 | Document | 5 (5%) | 0.795 | 1.281 | 0.098 | 0.027 | 16 / 0 |
| 100 | Knowledge base | 10 (10%) | 0.777 | 0.871 | 0.067 | 0.039 | 40 / 0 |
| 100 | Collection | 50 (50%) | 0.839 | 0.943 | 0.095 | 0.121 | 134 / 0 |
| 1,000 | Document | 50 (5%) | 0.850 | 0.984 | 0.061 | 0.102 | 179 / 0 |
| 1,000 | Knowledge base | 100 (10%) | 0.987 | 1.022 | 0.053 | 0.229 | 478 / 0 |
| 1,000 | Collection | 500 (50%) | 1.661 | 2.312 | 0.091 | 0.907 | 1,812 / 0 |
| 10,000 | Document | 500 (5%) | 3.027 | 3.682 | 0.068 | 0.900 | 1,745 / 0 |
| 10,000 | Knowledge base | 1,000 (10%) | 10.300 | 11.807 | 0.104 | 6.516 | 2,667 / 2,097 |
| 10,000 | Collection | 5,000 (50%) | 20.725 | 49.813 | 0.174 | 21.104 | 13,294 / 4,804 |

### Observed query plans

The scan and join choices below held at all three corpus sizes. Each plan
sorted the eligible rows listed above by cosine distance and chunk UUID before
applying `Limit`.

| Scope | Chunk access and joins | Sort |
|---|---|---|
| Document | B-tree index scan on the copied `(document_id, ordinal)` unique index, with `document_id` as the index condition. Nested loops join the document and its base. | Quicksort at 100 chunks, top-N heapsort at 1,000 and 10,000. |
| Knowledge base | Sequential scan of the entire chunk table and hash join to documents in the selected base. Nested loop with the selected base. | Quicksort at 100 chunks, top-N heapsort at 1,000 and 10,000. |
| Collection | Sequential scan of the entire chunk table, with hash joins to document and owner-filtered base rows. | Top-N heapsort at all three sizes. |

At 10,000 chunks the knowledge base and collection each scanned 10,000 chunk
rows and ranked 1,000 and 5,000 eligible vectors, respectively. Their plans
reported local buffer reads even after warm-up. These counters measure misses
in the session's local buffer cache and may include reads served by the
operating system cache. All sorts fit in memory (35–57 kB).

### Limitations and HNSW decision

This is a repeated-query, single-client baseline on synthetic, evenly sized
documents and a fixed ownership distribution. Temporary tables use local
buffers, omit foreign keys, and prevent parallel scans. Real workloads can
differ in cache behavior, joins, document and owner skew, deletion states,
request concurrency, and embedding distributions. Tail estimates use 30 calls
per case. The 10,000-chunk collection p95 was 20.604 ms in the initial run and
49.813 ms in the reported run.

Keep exact search for now under ADR-005. The broadest measured scope had a
20.725 ms client median and a 49.813 ms p95 on this run. The project has no
defined retrieval latency budget, and the test covers one synthetic workload.
If realistic corpus growth or concurrent collection searches exceed an agreed
latency budget, measure exact search again. Evaluate any HNSW proposal using
exact results as the reference for filtered recall@10, and compare result
coverage, latency, and index costs.
[ADR-005](adr/adr-005-database-and-vector-search.md)

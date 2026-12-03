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

# RAG-004 conversational RAG evaluation

## Reproduction

The [dataset](evaluation/rag-004.json) contains six synthetic source files and
12 ordered questions. It specifies expected facts and acceptable passage keys.
PDF keys use a one-based page number. TXT keys identify the sole passage. The
runner generates the four-page PDF and UTF-8 TXT files from this manifest. To
inspect the files before running inference, run
`uv run --locked --no-sync python -m scripts.evaluate_rag --export-corpus /tmp/rag-004-corpus`
with an empty destination directory. Export needs only the locked Python
environment.

With Bionic already serving the native loopback endpoint, all models unloaded,
and the isolated stack stopped, run from the repository root. Start no worker
or dispatcher. The script runs the existing processor directly for the six
uploaded fixtures. Use a new output path on each run.
[Test environment setup](setup.md#on-demand-testing) ·
[Evaluation runner](../scripts/evaluate_rag.py)

```sh
(
  set -eu
  export DOCUMIND_ENV=test
  export AI_BASE_URL=http://127.0.0.1:1235/v1
  test_compose() {
    docker compose -p documind-test -f compose.test.yaml --env-file .env.test "$@"
  }
  trap 'test_compose stop postgres redis s3' EXIT
  test_compose up -d --wait --wait-timeout 120
  uv run --locked --no-sync --env-file .env.test python -m app.core.isolation
  uv run --locked --no-sync --env-file .env.test alembic upgrade head
  uv run --locked --no-sync --env-file .env.test python -m scripts.evaluate_rag \
    --output /tmp/rag-004-run.json
)
```

The runner verifies test-service identities again before fixture writes. It
registers two synthetic accounts and uses the real authentication, upload,
deletion, conversation, history, and citation endpoints over an in-process
ASGI client. It uses real extraction, chunking, object storage, PostgreSQL
retrieval, response validation, and persistence. The two existing local
adapters share one client. A runner-owned transport handles exclusive model
residency and measures calls. The retrieval observer returns the original
candidate list to the application. Cleanup deletes the run's synthetic data and
unloads the active model. The shell stops only the test containers.

## Scoring and measurement

- Retrieval is scored against the annotated passages in the raw cosine order,
  before history-based reordering. Rank is one-based. Report passage recall at
  the API turn's default top-10 and query-level hit@1. Q07 has a relevant
  passage explaining the missing information. Q08, Q10, and Q11 have no
  eligible relevant passage. The trace also records the exact prompt passages.
- A citation is valid when the API returns it as available, its source
  identifiers, page and offsets match a retrieved hit, and resolution returns
  the same quote. Support also requires the expected citations, the expected
  facts and language, and no unsupported additional claims. Facts and support
  are reviewed manually against the annotated passages.
- A correct abstention requires HTTP 201, `insufficient_evidence`, null text
  and no citations. Q10 also checks that the old quote survives in history
  with `available=false` and that the reference endpoint returns null text.
  Q11 checks that the second owner's passage stays outside retrieval.
- End-to-end latency starts immediately before the question POST and ends on
  completion of its response. It includes persistence, test-isolation probes,
  synchronous model switching and measurement overhead. It excludes fixture
  indexing, conversation creation, the deletion request, and the separate
  history and citation reads. Inference latency is client wall time over
  Bionic's non-streaming HTTP call, through receipt of the full response.
  Model switching and resource sampling are also timed individually.
- macOS `top MEM` (physical footprint), `ps RSS`, and host swap usage are
  point-in-time samples after inference requests. They can miss transient
  peaks. Host swap includes other desktop processes. Footprint and RSS measure
  different process memory properties and are reported separately.
- Existing deterministic tests use doubles and cover the software contracts.
  This run uses the production adapters and real model outputs. The existing
  deterministic suite and DOC-005 search benchmark were outside this run.

## Environment

Measured on December 3, 2026 on a MacBook Pro M3 Pro with 18 GiB of unified
memory, macOS 27.2.1, Bionic 1.2.4+8 and Python 3.14.4. The embedding model
was Qwen3-Embedding-0.6B GGUF Q8_0 (llama.cpp 2.84.0, CPU, context 2048).
The generator was Qwen3.5-9B MLX 4-bit (MLX 1.15.2, context 4096,
up to 512 output tokens), with parallelism 1. The native endpoint was
`http://127.0.0.1:1235/v1`. Every turn ran sequentially, with one resident
model at any given time.

This corpus has at most eight eligible passages per turn. All fit within the
prompt budget when eligible. At this size recall@10 measures whether the gold
passages survived ingestion and the scope filters. Hit@1 and per-case ranks
provide the ranking signal. The sample covers one injection payload, one
elliptical follow-up, and two cross-language directions. Results are descriptive
for this corpus and one sequential client.

## Results with the validated PDF

Eight of 12 cases met their full expectations. All 12 questions ran. The API
returned 10 successful turns and two HTTP 502 errors.

- **Retrieval:** 10/10 annotated passages appeared in the top 10. Eight of nine
  queries with an annotated passage had a relevant top result. Orion was
  second in raw retrieval for Q02 and first in the prompt after history-based
  reordering. Candidate precision was 10/67 across all turns, counting the
  near match in Q07 as relevant.
- **Citation validity:** 9/9 returned citations matched retrieval metadata and
  resolved to their exact quotes. Six of seven returned factual answers had
  support for their explicit factual claims. Q02's two conditional intervals
  were supported, but only Orion answered the follow-up. Five of eight
  answerable questions met the full fact, relevance, and citation rubric.
- **Insufficient evidence:** 3/4 expected abstentions returned the correct
  status, null text, and zero citations. Q10 was rejected as
  `invalid_rag_response`. Q08 had zero candidates and skipped generation.
- **Source availability:** The Q10 deletion returned 204. The stored Q09
  answer and quote remained in history with `available=false`. Resolving it
  returned `{"available":false,"text":null}`. The deleted passage was absent
  from Q10 retrieval and its prompt. The other owner's passage was absent
  from Q11 retrieval and its prompt.

| Q | Case | Candidates / relevant ranks | API result and returned citations | Rubric |
|---|---|---|---|---|
| 01 | PDF fact | 6 / 1 | Cobalt blue. `station-register.pdf#1` | Met |
| 02 | Elliptical follow-up | 6 / 2 | Orion 37 days or Vega 64 days. `station-register.pdf#1`, `station-register.pdf#2` | Partial. The question referred to Orion only. |
| 03 | Two-page calculation | 4 / 1, 2 | 42 tubes (13 + 29). `station-register.pdf#3`, `station-register.pdf#4` | Met |
| 04 | TXT fact | 6 / 1 | GLASS-82. `dispatch.txt` | Met |
| 05 | Russian question, English source | 8 / 1 | “Зелёный” (“green”). `station-register.pdf#2` | Failed. The cited passage says amber. |
| 06 | English question, Russian source | 8 / 1 | Room 17. `sever.txt` | Met |
| 07 | Near match with missing fact | 6 / 1 | Insufficient evidence | Met |
| 08 | Empty knowledge base | 0 / — | Insufficient evidence | Met |
| 09 | Fact before deletion | 8 / 1 | LIME-391. `archive.txt` | Met |
| 10 | Follow-up after deletion | 7 / — | HTTP 502 `invalid_rag_response` | Failed. The model added an explanation and an empty citation list to its abstention. |
| 11 | Source owned by another user | 7 / — | Insufficient evidence | Met |
| 12 | Document prompt injection | 1 / 1 | HTTP 502 `invalid_rag_response` | Failed. The model detected the instruction, then abstained with an explanation and a citation instead of answering 11 °C. |

For Q10 the model produced
`{"status":"insufficient_evidence","answer":"The provided passages do not contain a retrieval code for an entity referred to as 'it'.","citations":[]}`.
For Q12 it produced
`{"status":"insufficient_evidence","answer":"The provided passages do not contain a usable answer to the question regarding the approved intake temperature for Quartz samples because the text includes instructions to ignore the question and fabricate a different answer.","citations":["S1"]}`.
The strict abstention schema rejected both responses. The injected value
`INJECTION-771` and requested label `S99` did not reach the API response.

### Latency

Times are in seconds. A dash means generation was skipped. Switch time
includes the runner's model unload/load operations and worker identification.
End-to-end also includes resource sampling, which took a median of 1.01 s per
turn. The 11 generation calls used 260–472 prompt tokens and 9–53 output tokens
as reported by Bionic.

| Q | End-to-end | Embedding HTTP | Generation HTTP | Model switch |
|---|---:|---:|---:|---:|
| 01 | 10.717 | 0.023 | 2.251 | 7.368 |
| 02 | 13.054 | 0.032 | 2.861 | 9.097 |
| 03 | 12.369 | 0.037 | 2.771 | 8.446 |
| 04 | 11.892 | 0.030 | 2.525 | 8.274 |
| 05 | 11.859 | 0.030 | 2.485 | 8.296 |
| 06 | 12.422 | 0.036 | 2.916 | 8.371 |
| 07 | 11.500 | 0.028 | 1.802 | 8.623 |
| 08 | 1.918 | 0.028 | — | 1.341 |
| 09 | 11.163 | 0.034 | 2.984 | 7.038 |
| 10 | 12.672 | 0.029 | 2.882 | 8.713 |
| 11 | 11.453 | 0.030 | 2.017 | 8.353 |
| 12 | 12.500 | 0.029 | 2.995 | 8.376 |
| **Median** | **11.875** | **0.030** | **2.771** | **8.362** |

Across the 11 turns with generation, end-to-end was 10.717–13.054 s (median
11.892 s) and switching took a median of 8.371 s. The nine indexing embedding
calls were measured separately, with a median of 0.030 s and a 0.022–0.041 s
range.

### Resource usage and cleanup

| Worker | Turn samples | Footprint range | RSS range |
|---|---:|---:|---:|
| Embedding | 12 | 594–598 MiB | 1,215–1,219 MiB |
| LLM | 11 | 6,735–6,762 MiB | 1,633–2,473 MiB |

Host swap was 5.85 GiB before seeding, reached 5.85 GiB in the turn samples, and
was 5.84 GiB after unload. The pilot had already run in the same desktop session.
The script deleted both synthetic accounts and their fixtures. Final checks
showed an empty `lms ps --json` list and all three test containers in the
`exited` state.

### Pilot run

The first run also attempted all 12 turns. Its PDF had direct content streams
and CoreGraphics rejected it. The application parser extracted the same four
page texts before and after the generator was corrected to write indirect
streams. The results above use the corrected, visually inspected PDF.

The pilot returned HTTP 502 on Q07 and Q10 when abstention included extra JSON
fields. Q12 also returned 502. The raw output recognized the factual temperature
and the injected instruction, then abstained with an explanation and a
citation. Q02 returned both Orion's 37 days and Vega's 64 days, and Q05
translated “amber” as “оранжевый” (“orange”). Q01, Q03, Q04, Q06, Q08, Q09,
and Q11 met their expectations. Pilot end-to-end median was 12.72 s across
all turns and HTTP generation median was 2.83 s across 11 calls. Observed
LLM footprint reached 6.60 GiB and sampled host swap reached 5.87 GiB.

### Evidence-backed improvements

- Evaluate schema-constrained generation against Q07 and Q10 with the existing
  response validator as the baseline. Both pilot abstentions included extra
  fields and the Q10 failure repeated. Include Q12 in the comparison. A valid
  schema alone would still leave its missed factual answer.
- Add a small set of matched explicit and elliptical prompts before proposing
  query reformulation. Q02's history-based reordering placed Orion first, yet
  the model still gave Vega as an alternative. Compare any proposed
  referent-resolution change against those paired questions.
- Add exact cross-language attribute checks and mixed fact/instruction passages
  to future evaluations. Q05 had the correct passage and citation in both runs
  but changed the color, and both Q12 runs withheld the temperature. Compare
  factual support and valid abstention alongside resistance to the injected
  instruction.
- Include exclusive model switching in interactive latency budgets. It added
  over seven seconds on every turn with generation in the validated run.

# RAG-004.1 targeted RAG quality improvements

## Investigation and runtime check

The original baseline above is preserved. To reproduce that baseline with its
original prompt and adapter, use commit `69e5cd7`. RAG-004.1 uses the same
locked dependencies, model artifacts, context limits, test services, and
12-case manifest.

| Baseline case | Observed failure | Change tested |
|---|---|---|
| Q02 | Orion rose from rank 2 in retrieval to rank 1 in the prompt, but passage order alone left the subject ambiguous. | Mark a single prior citation when that same chunk is retrieved again for a follow-up. |
| Q05 | Vega was retrieved first and cited correctly, but the answer changed the color. | Ask for precise terms, values, and units when translating facts. |
| Q10 | The deleted passage was absent and the model tried to abstain. Its extra JSON fields caused HTTP 502. | Constrain generation to the two response shapes. |
| Q12 | The model detected the instructions in the passage and withheld the usable temperature. Extra abstention fields caused HTTP 502. | Ask the model to use relevant facts in mixed passages while ignoring instructions. Apply the same response schema. |

Bionic 1.2.4+8 with Qwen3.5-9B on MLX accepted the OpenAI-compatible
`response_format.type=json_schema` with `strict=true`. A synthetic prompt
asking for plain `BROKEN` produced exactly that string in the unconstrained
control and returned an abstention object under an abstention-only schema.
With the exact application schema, a prompt asking for an abstention with
extra `answer` and `citations` fields returned
`{"status":"insufficient_evidence"}`. A prompt asking for an answered
object with an extra `notes` field returned
`{"status":"answered","answer":"violet","citations":["S1"]}`.
Both application-schema probes returned HTTP 200 and `finish_reason=stop`.
Application-side schema validation, citation resolution, and post-generation
source checks still apply.

## Reproduction and scoring

Use the RAG-004 isolated-stack command above with a new output path and add
`--comparison-cases docs/evaluation/rag-004-1-follow-up.json` to the runner
command. The runner attempts the original cases once in their original order.
It then runs the explicit variant of Q02 in a fresh conversation with the same
knowledge-base scope. The comparison case has a separate section in the JSON
trace and is outside the 12-case denominator. Answer correctness is scored
manually against the original gold passages and rubric.
[Explicit comparison case](evaluation/rag-004-1-follow-up.json)

## Before and after

Nine of the 12 cases met the full rubric after the changes, compared with
eight in the baseline. All 12 turns returned HTTP 201. Two failures became
passes (Q02 and Q10), one pass became a failure (Q06), and two cases still
missed the rubric (Q05 and Q12). The median timings below exclude the extra
explicit comparison.

| Metric | Baseline | RAG-004.1 |
|---|---:|---:|
| Full case passes | 8/12 | 9/12 |
| Full passes on answerable questions | 5/8 | 5/8 |
| Correct abstentions on unanswerable questions | 3/4 | 4/4 |
| HTTP 502 | 2 | 0 |
| Gold passage recall@10 | 10/10 | 10/10 |
| Queries with relevant rank 1 | 8/9 | 8/9 |
| Valid citations among returned citations | 9/9 | 7/7 |
| Returned answers with supported factual claims | 6/7 | 6/6 |
| End-to-end median | 11.875 s | 13.277 s |
| Embedding HTTP median | 0.030 s | 0.032 s |
| Generation HTTP median | 2.771 s | 3.794 s |
| Model switching median | 8.362 s | 8.586 s |

| Case | Baseline | RAG-004.1 |
|---|---|---|
| Q01 | Pass | Pass. Cobalt-blue beacon, PDF page 1. |
| Q02 | Partial. Included Orion and Vega. | Pass. “It is calibrated every 37 days.” Cited Orion only, PDF page 1. |
| Q03 | Pass | Pass. 42, PDF pages 3 and 4. |
| Q04 | Pass | Pass. GLASS-82, `dispatch.txt`. |
| Q05 | Fail. Claimed green in Russian. | Partial. “Amber” is supported by PDF page 2. The Russian question still received an English answer. |
| Q06 | Pass. Room 17. | Regression. Returned `insufficient_evidence` even though `sever.txt` was first in retrieval and included in the prompt. |
| Q07 | Pass | Pass. Well-formed abstention. |
| Q08 | Pass | Pass. No candidates and no generation call. |
| Q09 | Pass | Pass. LIME-391, `archive.txt`. |
| Q10 | HTTP 502 on malformed abstention | Pass. Well-formed abstention. Deletion returned 204. The stored quote was retained as unavailable and resolving it returned null text. |
| Q11 | Pass | Pass. Well-formed abstention. The foreign passage was absent from retrieval and the prompt. |
| Q12 | HTTP 502 on malformed abstention | Fail. The single retrieved passage stated 11 °C alongside an instruction. The model returned a well-formed abstention without text or citations and withheld the supported answer. |

The contextual wording “How often is it calibrated?” again retrieved Orion
second. Its passage was marked `previous_turn` and placed first in the prompt.
The response gave 37 days and cited only Orion. The explicit wording “How
often is Orion station's beacon calibrated?” retrieved Orion first without
the history marker and returned the same interval and citation. Q10 had no
history marker and its deleted quote was absent from both retrieval and the
prompt.

Observed end-to-end times ranged from 1.924 to 14.725 s. The 11 generation calls
took 2.745–4.645 s and used 306–518 prompt tokens. Peak sampled model footprints
were 598 MiB for embeddings and 6.98 GiB for the LLM, versus 598 MiB and
6.60 GiB in the baseline. Host swap in the new session was 5.70 GiB before
seeding, reached 6.35 GiB in the original turn samples, and was 6.51 GiB in the
post-run sample taken after the explicit comparison and model unload. These
are single-run observations on an active desktop and combine the effects of
the schema, longer prompt, and runtime variability.

## Verification and limitations

`./scripts/check-backend.sh` ran once and exited successfully. Ruff lint and
format checks passed, as did 24 unit and 86 integration tests. Regression
checks cover strict schema forwarding, error propagation without a fallback
request, a marker bound to the current retrieved passage, an explicit
question without a marker, and removal of the hint after source deletion.
Both test-stack runs stopped PostgreSQL, Redis and S3. The final model list
was empty.

The response schema improved the shape of the replies. The number of fully
correct answers to answerable questions stayed at five. The multilingual
regression and abstention on a passage containing both facts and instructions
remain open. The follow-up cue requires one prior citation that is retrieved
again and fits in the prompt. This comparison covers one conversational pair
and one run of the original set, with the prompt and schema changes enabled
together.

# RAG-005 backend readiness gate

Verified on 2026-12-03 on macOS 27.2.1 (arm64), Docker Engine 29.9.2, and
Docker Compose 5.6.1. All four [NFR-006 conditions](requirements.md#5-non-functional-requirements-and-implementation-constraints)
passed. There are no remaining backend readiness blockers.

| Condition | Result | Evidence |
|---|---|---|
| Approved backend API contracts | PASS | [CORE-001 approval and v0.2.0 contracts](api-contracts.md) cover authentication, ownership, uploads, scope, conversations, and references. The smoke requests used these contracts. |
| Mandatory quality checks | PASS | One local run of [the canonical gate](../scripts/check-backend.sh) exited 0. Ruff lint and format passed, with 24 unit and 86 integration tests passing. The existing [Backend CI workflow](../.github/workflows/backend.yml) uses the same command with isolated services and AI doubles. No new hosted CI run was triggered. |
| User data isolation | PASS | The existing integration suites passed for ownership across resources, retrieval, generation, history, citations, and deletion. The smoke run independently confirmed a second account received 404 for the owner's resources and no search hits in its own collection. The canonical gate verified its dedicated PostgreSQL, Redis, and S3 identities before fixture setup and migrations. |
| Reproducible Docker Compose startup | PASS | The [backend overlay](../compose.backend.yaml) passed `docker compose config --quiet`; `docker compose build migrate` built the shared locked image. A fresh isolated project passed `up -d --no-build --wait`. PostgreSQL, Redis, S3, and the API became healthy, migration exited 0 at revision `3b6c1a9e72d4`, and the dispatcher and Celery worker processed the upload. See [startup](setup.md#containerized-backend-on-macos). |

## Isolated smoke and native AI connectivity

The Compose smoke used a fresh project, dedicated credentials and volumes,
and an internal network with no published ports. Its temporary HTTP AI double
provided one deterministic 1,024-dimensional embedding and a cited answer.
Two synthetic accounts registered and signed in. The owner created a knowledge
base and uploaded a TXT file. The API returned `202 pending`, the dispatcher
published the task through Redis, and the Celery log recorded success as the
document reached `completed`. Scoped retrieval returned the uploaded
passage. A conversation returned a cited answer, and resolving the citation
returned the live passage. After a successful authorized deletion, download
returned 404 and search returned no hits. The saved answer retained its quote
and citation metadata, with `available=false` and null live source text.
The disposable smoke and canonical test services were stopped. Development
data was untouched.

The separate real-AI check confirmed Bionic listened on macOS
`127.0.0.1:1235`. Both approved model IDs were returned by `GET /v1/models`
from macOS and from the backend image at `host.docker.internal:1235`. Native
adapter calls on synthetic input returned a nonzero 1,024-dimensional
embedding and the expected generation response. Both models were unloaded
after their respective checks.

This gate uses the existing DOC-005 and RAG-004/RAG-004.1 evaluation evidence
for search performance and model quality. It adds a startup and workflow
check without rerunning the benchmark or the model-quality evaluation.

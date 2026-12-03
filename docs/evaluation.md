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

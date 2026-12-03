# ADR-006 — Local-first AI with independent provider interfaces

**Status** — Accepted

**Context.** DocuMind needs embedding and generation on the target Mac without paid APIs. Automated tests need reproducible model behavior.

**Decision.** Define independent embedding and LLM interfaces with mock implementations. Retain the approved native macOS LM Studio Bionic setup as the primary runtime direction, using an OpenAI-compatible local API. Confirm the exact server component and version that serve both endpoints. Evaluate Qwen3-Embedding-0.6B and quantized Qwen3.5-9B, with Qwen3.5-4B as the lighter candidate. Ollama is optional. Disable external providers by default and require separate approval before external data transmission. Bound concurrency and context size using measured resource usage. [LM Studio API](https://lmstudio.ai/docs/developer/openai-compat) · [Bionic release notes](https://lmstudio.ai/changelog/bionic-v1.1.8) · [Embedding model](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) · [9B model](https://huggingface.co/Qwen/Qwen3.5-9B) · [4B model](https://huggingface.co/Qwen/Qwen3.5-4B)

**Alternatives considered.** Hosted AI APIs, direct model execution inside the backend, or using the optional local runtime as the primary integration.

**Consequences and trade-offs.** Provider boundaries support local operation and deterministic tests. Functional model support and viable latency depend on the exact runtime, artifact, quantization, context, and concurrent workloads. Published model cards do not establish this combination's behavior.

**Verification strategy.** Before implementing the real adapters, verify embedding and generation calls, output dimensions, model loading, native and container connectivity, memory use, latency, context limits, and absence of external fallback. Run CI with mocks and record real-model measurements separately.

**Related SRS requirements.** `FR-006`, `FR-008`, `FR-011`, `NFR-006`, `NFR-008`, `NFR-009`. [SRS](../requirements.md)

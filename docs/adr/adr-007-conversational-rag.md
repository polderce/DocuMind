# ADR-007 — Native Python conversational RAG

**Status** — Accepted

**Context.** Conversations require persistent history, three retrieval scopes, and verifiable references. Retrieval eligibility can change after a conversation starts.

**Decision.** Build a Python retrieval-and-generation baseline, then add persisted conversations and bounded authorized context. Fix the scope at creation and recompute eligibility each turn. Validate citations against authorized retrieved evidence, communicate insufficient evidence, and exclude deleted sources from new answers. Add query reformulation only if evaluation justifies it. Start without LangChain, LlamaIndex, or agentic RAG.

**Alternatives considered.** A RAG framework, an agentic pipeline, or introducing query reformulation before measuring a baseline.

**Consequences and trade-offs.** Explicit pipeline steps make eligibility and citations easier to inspect. The application owns prompt assembly, historical context filtering, and citation checks. The evaluation dataset must distinguish successful citation resolution from actual support for an answer.

**Verification strategy.** Use a reproducible corpus with expected passages, follow-up questions, insufficient evidence, unauthorized content, and deleted sources, including deleted material quoted in old turns. Compare reformulation against the baseline if it is proposed.

**Related SRS requirements.** `FR-007`–`FR-009`, `FR-011`, `FR-013`, `FR-015`, `NFR-001`, `NFR-009`. [SRS](../requirements.md)

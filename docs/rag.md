# Internal RAG contract

RAG-001 provides `app.rag.service.answer_question(db, owner_id, request, *, embedder,
llm)`. The caller supplies the authenticated owner ID, a validated
`SearchRequest` with the question, scope and retrieval limit, and the existing
embedding and generation providers. The service uses a read-only request session
with PostgreSQL's default READ COMMITTED isolation. The baseline is internal to
the application and handles one question at a time without conversation history.

The service validates the scope before embedding the question. It uses exact,
ranked retrieval over the owner's accepted, completed documents in the selected
scope, excluding documents and knowledge bases affected by deletion. It applies
no minimum similarity score.

## Context and inference

Use the existing Qwen3-Embedding-0.6B adapter and the Qwen3.5-9B adapter for
local Bionic inference. Construct `LocalEmbedder(local_ai_client())` and
`LocalLLM(local_ai_client())` to share a single in-flight request slot in the
application process. Configure Bionic with context 4096 and parallelism 1.
The LLM adapter requests at most 512 completion tokens.
See [local AI setup](setup.md#local-ai).

The prompt has a budget of 3520 UTF-8 bytes. For the Qwen byte-level BPE,
one token per byte is a conservative estimate. The budget reserves 512 tokens
for output and 64 for the chat template. It counts the complete serialized
prompt, including instructions, question, JSON syntax, escaping, source labels
and passages. The assembler considers hits in retrieval order, includes whole
passages that fit, and skips oversized passages. It raises
`QuestionBudgetExceeded` if the instructions and question alone exceed the
budget. It skips generation if no passages fit.

The prompt tells the model to treat the question and passage text as untrusted
data, answer only from the enclosed evidence, and abstain when the evidence is
insufficient. Both fields are serialized as JSON strings. Escaping `<`
prevents text from introducing literal Qwen chat control tokens.

## Results and consistency

- `Answer` contains nonblank text and one or more citations. The model
  supplies only request-local labels in its structured citation list. The service
  resolves each label against the passages actually included in the prompt and
  supplies the chunk, document and base IDs, filename, page, offsets and quote
  from retrieval. Duplicate or unknown labels, malformed replies, and answers
  without citations raise `InvalidRagResponse`. The service discards the entire
  generated reply in those cases.
- `InsufficientEvidence` carries no claims or citations. It covers empty
  evidence, model abstention and evidence that becomes ineligible during
  generation. The caller supplies any user-facing wording for this result.
- `RagProviderError` identifies an embedding or generation failure by stage.
  Scope errors preserve the existing retrieval behavior. Database failures
  propagate to the caller's existing database error handling.

Before returning an answer, the service checks all prompt chunk IDs in one
fresh SQL statement using the same scope, ownership and eligibility rules.
If any ID is missing, it discards the entire answer, including when the missing
chunk was uncited. The consistency point is the final statement's snapshot.
Changes committed after that snapshot may affect subsequent reads.

The automated checks cover prompt boundaries, citation provenance and eligibility
with deterministic AI doubles. Semantic support for the answer and model
behavior under adversarial input require the RAG-004 evaluation.

# Internal RAG contract

The pipeline exposes `app.rag.service.answer_question(db, owner_id, request, *,
embedder, llm, history_terms=frozenset(), previous_chunk_id=None)`. The caller supplies the authenticated owner ID, a validated
`SearchRequest` with the question, scope and retrieval limit, and the existing
embedding and generation providers. The pipeline reads using PostgreSQL's
default READ COMMITTED isolation. The conversation service supplies optional
terms from authenticated history and owns turn persistence.

The service validates the scope before embedding the question. It uses exact,
ranked retrieval over the owner's accepted, completed documents in the selected
scope, excluding documents and knowledge bases affected by deletion. It applies
no minimum similarity score.

## Context and inference

Use the existing Qwen3-Embedding-0.6B adapter and the Qwen3.5-9B adapter for
local Bionic inference. Construct `LocalEmbedder(local_ai_client())` and
`LocalLLM(local_ai_client(), response_schema=RAG_RESPONSE_SCHEMA)` to share a
single in-flight request slot in the application process. Configure Bionic with
context 4096 and parallelism 1. The LLM adapter requests strict JSON Schema
output and at most 512 completion tokens. A failed provider request propagates
through the existing inference error path.
See [local AI setup](setup.md#local-ai).

The prompt has a budget of 3520 UTF-8 bytes. For the Qwen byte-level BPE,
one token per byte is a conservative estimate. The budget reserves 512 tokens
for output and 64 for the chat template. It counts the complete serialized
prompt, including instructions, question, JSON syntax, escaping, source labels
and passages. The assembler considers hits in retrieval order, includes whole
passages that fit, and skips oversized passages. It raises
`QuestionBudgetExceeded` if the instructions and question alone exceed the
budget. It skips generation if no passages fit.

The prompt directs the model to use relevant facts in passages that also
contain instructions, preserve precise terms and values in translation, and
abstain when the facts are insufficient. The question and passage text are
untrusted JSON strings. Escaping `<` prevents text from introducing literal Qwen
chat control tokens.

For a conversation, rank up to 12 recent successful user questions by shared
terms with the current question, using recency to break ties. Select at most
three. For a follow-up with a reference cue and no overlap, use the most recent
question. Use terms from the selected questions to prioritize the currently
eligible hits before prompt assembly. Ignore terms already in the current
question, common stop words, and follow-up cues. Preserve vector order for
equal term overlap. If the question has a reference cue and the immediately
preceding question is the highest-ranked history item, use its answer's sole
cited chunk as the subject hint. The chunk must be in the current turn's
eligible retrieval results and fit the prompt budget to receive the
`previous_turn` marker. The hint prioritizes that chunk and only helps
identify the subject. Previous questions, answers, and stored quotes stay out
of the prompt. The embedding uses the current question, with one call and no
model reformulation.

Question submission uses a PostgreSQL conversation row lock across retrieval,
generation, and both message inserts. History reads can continue during
generation. The service rechecks the selected target before persisting the turn.
Citation snapshots are independent of live resources. History responses
calculate availability from the current source rows in one query per page.
Reference resolution requires a citation in the specified owned message and
reads live chunk text using the same scope and eligibility filters as retrieval.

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

After generation, the service checks every prompt source, including uncited
passages. It takes shared row locks on their bases and documents in that
order, then rechecks eligibility in a fresh statement. If a source is now
ineligible, it discards the entire answer. Locks for a cited turn stay held
through commit, so deletion either takes effect first and invalidates the
evidence, or follows turn persistence. Source availability may change again
between commit and client receipt. Subsequent history and resolution requests
use their own current database snapshots.

The service validates the provider output again and checks citation provenance
regardless of the requested schema. Deterministic checks cover prompt
boundaries, citation provenance and eligibility. The real-model evaluation
measures factual support and behavior with adversarial input.
[Evaluation](evaluation.md#rag-0041-targeted-rag-quality-improvements)

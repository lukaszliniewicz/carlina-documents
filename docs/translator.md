# Translator product contract

This document is the current product and runtime contract for Carlina's
Translator add-on. Release notes identify the version and platform limits of
published builds.

## MCP adapter ownership

Translator registers all 49 product tools through the shared `McpToolRuntime`
port. Four modules own the tools: project and export, review (including
numbering and notes), glossary, and context. The gateway injects the client,
serialisation and source-page rendering callbacks. Translator's `mcp_execution`
module owns execution admission and the association of deferred
source-ingestion jobs. Neither it nor the registration modules can import the
gateway.

Creation normalises language names, common aliases and ISO spellings before
persistence and idempotency comparison, so `Hebrew`/`he` and `English`/`en`
share an identity. Source accepts `auto`, `auto-detect` and `detect`; the target
must name a language. Unknown inputs must match the bounded tag shape. This is
syntactic validation, not a closed language registry or a model-capability
guarantee.

MCP creation settings use the closed, strict
[`TranslatorSettings` schema](../iarf_assistant/addons/translator/mcp_settings.py).
Supply creation options instead of copying the settings JSON of a returned
project. Source references, captured provenance, settings and export versions,
and MCP execution bindings are derived state. `annotation_profile` takes
precedence over the compatibility input `enable_translator_notes`, and its
persisted boolean is normalised from that profile. Managed model identifiers and
passive executor capabilities have separate readiness rules.

The optional `translation_brief` records the commission: `register` (formal,
neutral or informal), `target_variety` (a BCP 47 tag with a region or script,
such as `en-GB` or `pt-BR`), `translation_type` (`overt` keeps the source's
references and conventions; `covert` adapts them where the text's purpose
requires it), `form_of_address` (formal, informal or impersonal), and free-text
`purpose` and `readers` of at most 300 characters each. Empty fields are dropped
and an empty brief is not stored. MCP accepts it at creation; the workspace
settings dialog edits it at an idle boundary. The brief is frozen into the
block workflow configuration when an operation starts. The enumerated fields
become trusted project policy in the packet: register, variety, translation
type and address are rendered as instructions. `purpose` and `readers` are owner
text and travel only as an untrusted `translation-brief-reference-v1` metadata
slot, so they inform the translation without being able to instruct it. Packets
for a project without a brief render exactly as before.

Admission commits the MCP execution before initialising the client or starting
product work, which releases SQLite's writer slot. Initialisation, startup and
binding failures mark that execution failed. A projection error after
successful binding does not change the queued execution. Creation still returns
after the frozen snapshot is captured and the queue item is published. Its
ingestion execution, deduplicated by owner and queue, tracks source planning
separately from translation.

## Operation admission and delivery

`operation_delivery` commits generic operation admission before it lazily
resolves the product queue and publishes to it. `block_admission` freezes and
persists the block workflow configuration in that admission transaction,
including its source pins, context mode and optional research dossier. The
client supplies owner-scoped callbacks and keeps forwarding methods. The queue,
the operation ledger and the MCP execution ledger keep separate
responsibilities.

An enqueue exception records `queue_publish_failed` and fails the operation.
That code describes a failed publication call, not proof that no queue item
exists. Once an initial document has a durable operation, both synchronous and
deferred creation keep its frozen project, snapshot, plan and creation key. A
retry with the same explicit creation key recovers from those pins without
refetching the source. A late delivery of the failed attempt cannot claim it.
If initial planning fails before any operation exists, Carlina still removes
the incomplete project.

A binding conflict rolls back and rereads the operation. An existing worker
binding supplies the authoritative queue identity; if there is no binding, the
operation stays queued and unbound. A fresh queued operation keeps the
single-flight fence. If no worker binds it within the five-minute delivery
grace, admission reconciles it to `queue_delivery_lost`, which allows a fenced
recovery operation. Bound queued work has a separate two-hour grace.

## Passive transport and revision-bound review

New aligned runs use writable-source v9. Compact content and field values
appear once, with ordered sentence locators `{n, spans: [{field, start, end}]}`.
Offsets are half-open Unicode character offsets into each actual string value,
not into its JSON-escaped form. Compact `content` is addressed before HTML
entity decoding; named field values are already plain text. Entity lexemes,
`<br/>`, protected markup and field order are resolved against the immutable
native plan. Completions keep v8's single target copy, `<sb/>` boundaries and
ordinal N:M groups. Saved v1–v8 packets keep their original bytes and replay
rules.

Retained-mode MCP claims advertise `mcp-retained-context-v1` fragment hashes.
`known_context` acknowledges exact reusable fragments; `known_target_revisions`
acknowledges precedent target revisions. Only acknowledged content is omitted;
there is no inferred worker or session cache. Clear acknowledgements after
compaction or transfer unless the content remains available. `work_get` full
mode or an exact request path recovers the frozen original. Trust delimiters and
current writable source are preserved. Sentence precedent remains advisory
source-wording similarity, with bounded token differences and lexical warnings
for changed negation, modals and numbers. These warnings do not prove semantic
equivalence or translation quality. Full mode remains exact, and self-contained
mode does not use acknowledgements. Compact dispatch exposes measured input,
estimated output and frozen block and token limits without saying which limit
applied.

For JSON tools, clients consume MCP `structuredContent` once, using the text
content only as a compatibility fallback. Passing both representations back to
a model duplicates the same evidence. The wire keeps the protocol's text
representation for clients that require it, as compact JSON rather than an
indented copy. `tools/list` omits generated schema titles, null defaults and
placeholder output schemas; parameter names, bounds and descriptions are kept.

MCP QA defaults to repeated-token groups and omits excerpts. Counts and
capability limitations stay scan-wide. Group drill-down paginates every
occurrence with block, version and character locators. Individual findings and
excerpts are opt-in. A common token never collapses integrity findings.
Dictionary identity, target revisions and query options bind cached diagnostics
and cursors.

Review decisions keep the identity of the target they reviewed. When the
translation changes, an earlier approval becomes stale and its effective
decision is pending. Review-fetch cursors include target and review-head
versions. `include_alignment=true` adds verified N:M groups when needed. Compact
target updates return the exact edit receipt's revision, version, editor hash
and review state; explicit full mode keeps the existing block readback.

Declared review coverage is append-only encrypted evidence, separate from
approval. Record structural checking, target-language reading or bilingual
comparison only after performing it, using exact target-version fences and a
stable idempotency key. For one kind, completion is established by whole-block
coverage or by the union of reviewed source anchors. Whether an agent or a
human did the review is recorded explicitly, and older prose is never
retroactively marked reviewed. A new target revision makes the coverage of
earlier revisions historical. Coverage reads default to 100 blocks and to
counts without anchor-ID lists.

## Bilingual reading editions

Document-block exports accept a separate `bilingual_layout` option: `none`
(default), `parallel` for HTML, DOCX and PDF, and `alternating` for EPUB. This
is independent of `review_requirement=bilingual`, which records source
comparison coverage and does not put both languages in the exported file. The
browser presents one bilingual-edition checkbox, and
`carlina_translator_export` accepts the same explicit option. The original
source comes from the immutable, verified source plan, and the target from the
persisted, revision-checked translation. Export makes no model call and fetches
no new source.

The current edition pairs matching semantic blocks, including headings, prose,
list items and table cells. It keeps the target's stable IDs, notes,
navigational links and document structure; source snippets do not duplicate
IDs. The exported file marks source and target spans with language attributes.
Structural drift, dangling links and duplicate IDs cause an explicit export
failure instead of silently losing or misaligning passages. This is structural
block alignment, not a claim of sentence-level correspondence in an N:M
translation.

EPUB uses alternating original and translation passages for reflowable reading.
No EPUB text-layer switch that works across readers is supported. HTML, PDF and
DOCX use two-column layouts, with stacked language passages inside existing
data-table cells. The HTML layout tables carry `role="presentation"` so that
screen readers do not announce prose as data-table rows. DOCX keeps genuine Word
tables to get side-by-side geometry. This has a screen-reader navigation
tradeoff, and a reader-specific accessibility check is required before claiming
fully accessible DOCX output. In EPUB, the translated heading stays the
navigational heading, immediately followed by the original heading as a
non-heading line, so that each chapter keeps its correct boundary. Prose pairs
instead place the original before the translation. Bilingual EPUB preflight
composes the exact verified bilingual reading edition and returns a review hash
bound to its content and options. A bilingual EPUB cannot be queued without that
hash, and the worker rejects a stale hash. EPUBCheck and optional accessibility
checks still run on the exported artefact. The default monolingual path is
unchanged. The existing EPUB publication gates, note and table tests, and reader
checks remain necessary for a release; synthetic format smoke tests alone do
not certify complex historical books or all reading systems.

Exports default to draft (`review_requirement=none`). A required kind rejects
incomplete current coverage. Server admission freezes target identities and
coverage witnesses in the trusted operation checkpoint; its SHA-256 identifies
content rather than authenticating arbitrary caller-provided snapshots. The
worker checks admission and targets before rendering, then fences target writes
while it validates and commits publication. Additive coverage does not alter an
existing export snapshot. Exact retries keep the admitted manifest. Export
metadata exposes its requirement, hash and summary without expanding prose.

## Snapshot-first creation and page-boundary repair

Carlina provides asynchronous creation through MCP and the shipped browser. The
internal `TranslatorClient.create_from_document` and direct HTTP callers keep
the synchronous path unless `defer_source_planning=true` is supplied. MCP always
opts in; the browser derives the flag from the selected source type.
Creation captures and validates the source snapshot, then commits the project,
Creation captures and validates the source snapshot. It then commits the
project, captured HTML, attestation and planning checkpoint, and queued
operation before delivery. Content follows the
[data-root storage policy](adr/0011-root-bound-ordinary-content-policy.md).
Queue payloads contain identity metadata, not source prose. Sentence
segmentation runs only in the visible `plan_document_blocks` worker. Progress
distinguishes source preparation, segmenter startup and connection, and
segmentation, with counts of processed projections and discovered sentences. An
unknown sentence total is not shown as a measured percentage. The workspace
waits for the plan instead of requesting nonexistent blocks. Premature starts
return `source_planning_not_ready`. The owner-only HTTP retry at
`POST /api/projects/<id>/source-planning/retry` reuses the captured source of a
setup that failed or was stopped. It does not fetch a newer extraction. So does
`carlina_translator_create` when it is called again with the same
`idempotency_key`; without one, a changed extraction gets a project of its own.

MCP accepts an optional stable `idempotency_key`. When omitted, asynchronous
creation derives an owner-scoped key from the exact source content hash and the
normalised creation request. An identical retry reuses the project and its
outbox delivery. A changed extraction or a new explicit key permits a distinct
project. Ingestion execution receipts are also deduplicated by owner, add-on and
queue identity, including concurrent inserts. Separate projects can reuse the
owner-scoped projection cache described below, but their immutable source plans
and identities remain distinct.

A project keeps the snapshot it captured. Later corrections in Document
Processor (`carlina_document_review_apply`, the repair tools or the web editor)
do not reach it. Snapshots record the document's review revision and
`REVIEW_SCHEMA` in provenance, and Document Processor's read-only
`get_document_revision` returns the current pair. For block-engine projects,
`carlina_translator_get` reports `source_sync`
(`translator-source-sync-state-v1`):

- `current` or `changed`, with the captured and current revisions;
- `unknown` with a `reason`: `revision_not_recorded` (captured before revisions
  were recorded), `review_schema_changed`, `revision_unsupported` (an older
  Document Processor), `source_plan_pending`, `source_plan_unreadable` or
  `operation_active`;
- `unavailable` with `document_unavailable` or `document_not_completed`.

The comparison loads and hashes the document's output, so it is skipped while an
operation is active, when clients poll for progress, and job reads never make
it. A provider error reads as `unavailable`. `changed` is advisory: the project
still translates the captured text. Carrying work onto the corrected document is
proposed in [ADR 0013](adr/0013-revised-source-translation-projects.md).

Before creating a translation, Document Processor can inspect physical-page
continuations with `carlina_document_repair_boundaries` or **Repair page
continuations…** in the document preview. A scan is read-only and returns
bounded, revision-scoped candidates. Select up to 50 `{id, action}` decisions,
where the action is `join_with_space`, `join_without_space` (for scripts written
without spaces), `dehyphenate`, `keep_hyphen` or `remove_space` (a space left
inside joined Japanese, Chinese or Thai text at a page anchor). For a repeated
repair, `accept_suggested` (for example `["remove_space"]`) accepts every
candidate with that suggested join or `remove_space` action, up to 1,000 per
save, optionally within `page_numbers`. Hyphen decisions are always made one by
one. Saving requires the preview's `expected_revision`, a stable
`idempotency_key` and `dry_run=false`. The HTTP equivalent is
`POST /api/documents/<id>/repair-boundaries`. Pagination uses physical page
numbers and shows at most 50 candidates at a time.

No candidate is selected automatically, because even a plausible split-word
hyphen may be intentional. Only adjacent paragraphs in the same context with
matching attributes are eligible. The repair does not cross headings, notes,
lists, quotations, figures, verse, intervening furniture or incompatible
layouts. Remove marked headers and footers separately when they obstruct
adjacency. Original physical page markers, inline markup and reference IDs
survive. One selected batch produces one revision and one encrypted exact-undo
history entry. Existing Translator snapshots and plans remain immutable, so
source repair affects only later snapshot capture.

Passive Translator claims and renewals without an explicit lease duration use a
30-60 minute allowance, based on frozen output-token allowances and bounded by
the existing one-hour maximum. Document packets use 15-60 minutes, two for each
page image; other products keep five-minute defaults. Explicit requests of
30-3600 seconds override the policy, and an implicit renewal never shortens a
longer existing lease. Token, owner, version and cancellation fences remain
mandatory, and a lapsed lease ends when somebody else claims the work.

A work submission's `status=accepted` is an acceptance receipt, not a target
commit. `receipt_state=schema_validated` and `product_commit_confirmed=false`
mark that boundary. Passive Translator packets also get a pure, packet-local
preflight before acceptance, in both translation unit modes. It checks result
cardinality, inline and protected-literal preservation, field names and reader
notes, and for aligned sentences also marker shape, complete nonempty units and
monotonic N:M alignment coverage. It refuses only what the worker would refuse
too. Failures identify a local block number, JSON path and bounded code, name
every wrong note, and leave the lease available for correction. `dry_run=true` performs the same checks without recording a
submission. A native add-on hook supplies this validation; core does not import
product normalisers. Preflight does not reload the whole source plan, call a
provider or commit targets. The worker still performs full source-bound product
validation and activation. Historical packet transports keep their original
worker path.

New durable retries carry a versioned identity in their authenticated
preparation event. Passive dispatch includes that identity and bounded validator
codes, so a post-accept normalisation failure produces fresh claimable work
instead of replaying the rejected completion. Default and reduced MCP claim
views keep `request.dispatch.translator_window_retry`, including the attempt
identity and safe validator codes, so the worker can correct its next response.
Re-entering the same retry keeps its work ID. Previously prepared retries
without that marker keep their original dispatch and leases. Historical events
and frozen provider packets are not rewritten.

The translating executor owns linguistic sentence boundaries. The punctuation
heuristic no longer vetoes a model-authored unit because it contains a domain
name, abbreviation, note label, quoted aside or several grammatical sentences,
and it does not silently resplit the target. Exact projection coverage,
nonempty ordered ranges, complete source and target alignment, protected
resources, markup validity and stored integrity receipts remain mandatory. This
is a structural validator, not a claim to certify grammar or translation
quality. The versioned deterministic splitter and already-saved partitions are
unchanged.

MCP job polling exposes bounded `block_failure` metadata and separate
`translation_progress` counters: total, translated and remaining blocks, fixed
source-anchor count, and an actual translation percentage. Counters use
persisted active targets with valid revisions. They do not count
schema-accepted submissions, staged candidates or the operation's 50-percent
setup milestone. They do not decrypt book text, and they are explicitly not a
fresh integrity audit or export-readiness test. Fine-grained attribution for
every final worker validator remains future work.

`carlina_job_get` selects the operation by the requested execution's owned
project and queue. It preserves terminal execution truth and withholds
current-project output and progress after reuse. It never falls back to another
run's operation. `waiting_external` requires pending or leased work on that
passive execution, which is bound to an owner, project and queue. Once the
response is accepted, polling reports `running` while Carlina stages and
finalises it, even before the queue consumes the handoff. A terminal operation
reports its terminal outcome. If finalisation fails, Carlina preserves the
accepted evidence for recovery instead of asking another model worker to wait on
a nonexistent lease.

`carlina_translator_configure_batches` changes the input-token budget and block
cap on the same project, using the returned settings-version fence.
`max_blocks=null` removes the cap, so windows are sized by their text. It requires
no active operation and no pending or leased passive work. It preserves the
existing source plan and translations and affects only a subsequently resumed
operation. Do not create another translation project merely to tune batch size.

## Reusable sentence segmentation

New asynchronous aligned-source planning uses an add-on-owned SQLite offset
cache, separate from projects, targets and the main database schema. Keys bind
the owner, exact projection, source language, planner settings, strict offset
adapter and splitter identity. Target language, prompts, annotation choices and
translation windows do not affect reuse. Unchanged projections can also be
reused across corrected snapshots; project-specific plans and identities are
never copied.

The first-party splitter identity hashes the loaded ONNX artefact, tokenizer,
model configuration, service code, package versions, active execution
providers, inference batch size and CPU threads. The adapter freezes the stride
and block size once and verifies the identity on every response. An identity
change during retry of an interrupted plan is rejected. Providers without this
identity API remain uncached, and completed historical plans are never
resegmented or enrolled retroactively.

Entries contain keyed opaque witnesses and authenticated sentence offsets, not
source or target text. Exact coverage and receipts are validated on cache hits,
and corruption causes recomputation. Writes are batched every 16 distinct
projections. Committed batches survive interruption; up to 15 unflushed entries
may be recomputed. Retention is capped at 100,000 entries at planning
admission.

An expiring, data-root-wide SQLite lease serialises new aligned-source plans
before segmenter startup. Waiters report resource waits and renew their product
lease. Inference holds no SQLite write transaction. The cache lease expires in
15 minutes, is refreshed during processing and fences stale writers. The service
separately allows one active inference and at most four waiting calls, with four
CPU threads and batches of four model windows by default. Health reports
resource counts, and planning reports cache hits and misses. DOM and final
source-plan persistence are not yet fully streaming. No whole-book RAM or
throughput improvement is claimed.

## Product boundary

Translator turns one immutable semantic document into a source-bound target
document. Translation is an editorial workflow, not a fire-and-forget text
completion:

- the normal workspace presents source and target side by side;
- source and target use the same editorial body typography and render inline
  structure as formatting rather than transport markers;
- headings, lists, tables, captions, notes, links, inline structure, protected
  literals, and block order remain part of the translation contract;
- completed or human-edited targets are never silently regenerated by
  `Translate remaining`; an owner may explicitly select one block, a
  Ctrl/Cmd-click set, or a Shift-click range for retranslation;
- glossary usage guidance and reader-facing translator annotations are distinct,
  durable editorial objects rather than prose hidden only in a model prompt;
- attention states come from actionable validation or conflict evidence, not
  merely from unapproved model-reported or count-only alignment evidence.

The document-block runtime also provides these review boundaries:

- a project may accept externally prepared analysis and research conclusions,
  provided their source-plan scope and unverified provenance remain explicit;
- accountless capability links may grant bounded viewing or human review without
  granting project administration or model-spend authority; and
- humans and governed model clients may inspect, search, and revise a partial or
  complete translation through bounded document-native contracts, while hashes,
  candidate signatures, token IDs, locators, and internal alignment receipts
  stay out of the ordinary review surface.

The canonical block editor presents each semantic target block as one continuous
editing surface. In aligned-sentence mode, clicking a target sentence opens a
focused editor that keeps the segment boundary even when punctuation changes.
The explicit **Split at cursor** and **Merge with next** actions change that
partition; merging across groups combines their source membership. The complete
block editor remains available for broader changes. A safe source presentation
keeps visible inline formatting. The target renders protected formatting
semantically and exact literals as quiet immutable inline content. Candidate
text-part boundaries, token and literal markers, and button-like chips are
transport detail, not document sections. Saving flattens the editor projection
back to the strict candidate contract without changing source-owned identities.

The current source implements this through `translator-block-workspace-v5` for
block mode, `translator-block-workspace-v6` for aligned-sentence review and
`translation-block-editor-v1` for canonical edits. Source and target are
projected into the same restricted inline-markup shape, and the browser renders
that markup as formatting. The block editor remains one continuous editing
surface. In aligned-sentence mode, verified model-reported groups appear as
quiet child rows of their semantic block and support keyboard movement across
the loaded document. Each row pairs its source and target sentence ranges on one
shared grid, including one-to-many and many-to-one groups, and sentence text
uses its own writing direction. Only phone-sized layouts stack the two sides.
Block cards keep notes, review decisions and the formatted-block toggle in a
compact icon header. The notes icon shows the current note count and marks
annotations needing review; opening it reveals the existing editor. Inline note
links can still expand that panel. Review choices open from the status icon, and
the saved decision is reflected in its label and appearance. Pairing provenance
remains available from the header information icon. Source and translation
labels appear once per card, and arrow-key navigation works without a repeated
instruction row. Saving a note or review applies the API's returned entity
projection directly, keeping its version without reloading the page.

A process reads the blocks and anchors of a source plan once, verifies them
completely and then keeps the immutable plan in memory (`verified_source_plans`, up
to 8,000 blocks for all books together, about 60 MB). Every later use verifies the
plan's own row, its project, owner, source pins, counts and hashes, which takes
about 0.1 ms instead of seconds. A row of a block that is damaged while a process
runs is therefore noticed at the next full reading: in another process, after a
restart, and wherever a translation, a correction or an export begins
(`rehydrate_source_plan(…, fresh=True)`). The semantic census and proposed glossary
terms are also read completely once per process, but not again when a run or an
export begins. Targets and alignments are still verified on every read.

Lookups that follow from the plan alone (`source_indexes.py`: blocks by ID, notes and
their references, the sentences of the book) are built at their first use and stay
with the plan object. The sentences of a book of 6,000 blocks take about 30 MB.

The server reparses every save through the same allowlist and restores the full
source-bound candidate before validation. A manual edit creates a new target
revision. Focused sentence edits keep the chosen partition under
`editor-segment-v1`, with reader-edit provenance that requires review. Block
edits keep valid previous boundaries or use a labelled automatic fallback.
Neither claims that the earlier model report still describes changed prose.
Sentence saves use the version from when the editor opened, plus a stable retry
identity; conflicts keep the draft visible. Immutable literals, formatting,
attribute suffixes and untouched text survive replace, split and merge
operations.

Human editors may add only target-local emphasis (`em`/`strong`, including
their `i`/`b` equivalents), underline, superscript or subscript through
selection controls. Bold, italic and underline also have their standard
keyboard shortcuts. These formats are stored as narrow target parts and ignored
by text alignment. Strikethrough, highlight, arbitrary elements, attributes,
layout and active markup remain forbidden because they carry editorial or
structural meaning beyond ordinary inline typography. Provider output stays on
the smaller source-owned formatting contract, so manual styling adds no prompt
or schema work for the translation model.

Workspace v5 sends only the authenticated access role, the active source-plan ID
and version, block identity, order and role, safe source and target editor
projections, the target compare-and-set version, current reader annotations and
review state, and user-facing validation state. Workspace v6 adds only the
review mode and verified alignment groups, expressed as ordered source and
target sentence text. Internal anchor and span identities, confidence, methods,
evidence and receipts stay on the server. Raw fragments, planner slots, tokens
and wire data, candidate lineage, rendered target evidence and alignment
receipts also stay on the server. Complete-document preview and export remain
separately gated on a complete, valid target projection.

The toolbar's **Glossary** button opens a large, centred, scrollable modal, so
no persistent glossary rail takes up bilingual reading width. Entries load on
first opening. Closing and reopening the modal preserves an unfinished term
draft and restores focus to the launcher. Reader annotations remain attached to
their blocks. Image descriptions use the same plain editorial source and target
treatment as other text, instead of repeating `Image description`,
`Accessible text` and `Alt` chrome around one value. Boundary-only fixed
whitespace remains canonical in the editor DOM and save payload but is hidden
from the visual baseline.

Document Processor owns semantic ingestion. Translator consumes its immutable
processed-document snapshot and does not maintain a parallel lossy extractor.
Only semantic source blocks are writable. Page headers and footers, including
running ones, are context or marginalia, never target prose.

New aligned-sentence projects prepare their source inventory with the
configured, owner-scoped Sentence Segmenter before the immutable plan is
created. Each exact block projection is segmented once, and duplicate
projections share the result. The returned strings must preserve all
non-whitespace source characters in order; whitespace remains in the
contiguous, full-coverage anchor spans. Unavailable, malformed, rewritten or
incomplete results fail project creation without publishing a partial project.
Block mode does not require the segmenter.

The plan stores a versioned `source_sentence_manifest` of projection hashes and
end offsets, not duplicate source prose. Its bounded contents participate in the
plan's settings fingerprint and identity. Canonical validation, persistence
rehydration and source-correction replay use those saved boundaries without
calling the segmenter again. Existing plans keep their original anchors.
Changing an unprepared block-mode project to sentence mode is rejected with an
instruction to create a new project. Existing sentence-mode projects remain
readable without silently rewriting translations, alignments or notes.
Alignment-only regeneration for those older projects is deferred.

## Source-structure corrections

Workspace v5 exposes **Merge with previous**, **Merge with next** and **Exclude
from translation** through one quiet block-header menu. Each action is an
owner-authored, append-only successor source plan over the same attested
document snapshot. The predecessor plan and correction receipt remain durable.
No action edits source bytes or deletes source evidence.

Merge is deliberately strict. Adjacent blocks must have the same semantic role,
the same element, and either a whitespace-only gap or the same exact enclosing
semantic wrapper. Table cells are not merged, because the rest of the row would
move.
The successor presents one natural translation unit while source identity still
reconstructs byte for byte. A complete inline wrapper shared by both inputs is
omitted from the model-facing fragment and reapplied once by the host, while the
editor still renders its typography. A pair such as two fully italicised
paragraphs therefore does not spend model attention on ceremonial close and open
tags. Exclusion reclassifies the selected coverage as explicit owner marginalia
and omits its exact standalone wrapper from target rendering. It is not
deletion. The body of the document, a wrapper with a translated label, and an
excluded cell, term or definition stay as empty elements. An image that only the
excluded block shows leaves the export with it.

Both actions first assemble the successor document from its own source text, with
the renderer that the export uses. If it could be exported before and could not be
afterwards, nothing changes and the answer gives the reason
(`correction-unexportable`). A correction may always be made to a document that
cannot be exported, since it can be the way to repair it. During assembly, a link
to an element that a correction removed leads to an empty anchor in the block that
now stands in its place, and the mark of an excluded note becomes plain text. Both
also apply to corrections made by earlier versions.

The operation is unavailable while translation or export work is active, while
the numbering projection has entries, or while the browser has unsaved target
drafts. A numbering change for a list that merged or excluded items no longer
match is listed for manual review instead of being offered. An explicit active-plan ID and version provide the compare-and-set
fence.

Translator is trusted native code owned by the Documents repository. Private
Carlina consumes the same source through a pinned composition. Source ownership
is separate from the later installed-generation ownership transfer.

### What a correction preserves

Nearly every per-block record is scoped to a source plan, so a correction
carries the project's translation work to the successor explicitly. It first
verifies a block map against the text, anchors and document order of both
plans, so even two identical paragraphs cannot swap their work. Each record is
then copied in its current state as a new record on the successor. Its history
and attribution stay on the predecessor plan, which is never written to, and the
correction receipt links every old identity to the new one. Everything happens
in one transaction, so a failure leaves the active plan unchanged.

- **Targets.** A block whose semantic source identity is unchanged carries its
  verified active target, repersisted as a `system` revision with a reuse
  receipt. Its alignment is re-derived and needs review. Excluded blocks become
  pending.
- **Merged targets.** When both merged blocks have a verified target and the
  first block ends a sentence, the two targets are joined: the first target, a
  space, then the second. References to the outer formatting the two blocks
  shared are dropped, because the merge keeps that wrapper in the source. The
  joined target is validated like any carried target and saved with the reuse
  reason `joined`. If a part is untranslated, the first block stops
  mid-sentence, or the join does not validate, the merged block starts
  untranslated. `carried.merged_target` gives the outcome as `state` (`joined`
  or `retranslate`) and `reason` (`joined`, `mid_sentence`,
  `part_untranslated` or `validation_failed`).
- **Earlier translations.** A merged block left untranslated records the
  targets its parts had. The workspace block and the review fetch then show
  them as `previous_translation`: `reason` `merged` and one plain-text
  `source_text` and `target_text` per part, each capped at 4,000 characters
  with a `truncated` flag. A later correction passes the record on while the
  block maps unchanged and stays untranslated, so the receipt that created the
  active plan always holds it. Merging such a block again lists its earlier
  parts in place of its own target. Translating the block ends it. Model
  packets do not include it. A process verifies the creating receipt once and
  reuses the result while every stored column of the receipt's row stays the
  same. It verifies each earlier plan once per plan hash and does not read
  that plan's block and anchor rows again, because plan rows are immutable by
  contract; a changed row still fails closed when the plan is rehydrated
  directly or in a new process. Corrections use neither cache and always
  verify the receipt they carry forward.
- **Translator notes** travel with the carried target, and a joined target
  takes the notes of both parts. Activation recreates the
  reader notes that mirror them, and each takes the state, body, citations and,
  where it still fits, the anchor of its predecessor.
- **Glossary.** Every visible concept carries its current revision. Its
  observations and occurrences move through the block map. Unlocked proposals
  keep their authorship. Superseded, reviewed and rejected revisions stay
  behind.
- **Locked terms** are locked again on the successor by the owner's own save,
  the same approval path as a lock made in the workspace. The source text has
  not changed, only its grouping, so the owner's decision still applies. The
  correction therefore requires the authenticated owner and writes nothing
  without one.
- **Shared-glossary binding.** The binding is rebound to the successor through
  the concept map. A binding already left stale by an earlier plan is not
  touched.
- **Reader notes** keep their body, citations and state, with `system`
  authorship. A source anchor keeps its exact occurrence inside a merged block,
  and a target anchor follows a carried target. An anchor that cannot be kept
  exactly becomes a block anchor, and an active note then needs review. That
  includes a note mirroring a translator note whose target did not carry. A
  note mirroring a translator note of an earlier target revision is carried
  like any other note. A target anchor on either part of a joined target falls
  back to the block.
- **Flags** are reopened with the owner as actor, as flags returned by a
  translating model are. They keep their kind, origin, body, excerpt and current
  state.
- **Reviewer glossary suggestions** still pending are copied in queue order,
  with their terms, notes, reviewer and creation time, and start again at
  version 1. The workspace and `list_glossary_suggestions` show pending
  suggestions of the active plan only. Deciding a suggestion left on an earlier
  plan fails with `glossary-suggestion-plan-superseded`. Resolved suggestions
  stay as history and remain listable with `include_resolved`.

The reader notes and flags of an excluded block are not carried, and nor are
the glossary observations inside it. The result lists those notes and flags
under `carried.not_carried`, at most 50 of them, with `not_carried_total`.
`carried.reanchored_reader_notes` names the notes whose anchor fell back to the
block. For display, each item adds the block's 1-based `block_order` and an
`excerpt` of at most 160 characters. A flag also adds `flag_kind` and `state`,
and a re-anchored note adds its new `block_id`. These are read from the
receipt's identities when the result is built, so an idempotent replay returns
the same records with their current text and state. An item whose record can
no longer be read keeps its identity without the display fields.

Attestations stay with the plan they describe: review decisions, coverage, QA
dispositions, share attributions, edit reasons and retranslation requests.
Operation, analysis and research evidence and translation memory stay too, and
the next operation runs analysis again for the successor. An external
glossary suggestion from a research dossier stays with its dossier revision.
The term it proposed still carries, as the ordinary model proposal the working
glossary already treated it as.
`source_plan_carry.PLAN_SCOPED_TABLE_POLICY`
records the decision for every plan-scoped table, and a test fails when a new
table is not classified.

Correction receipts keep the `translation-source-plan-correction-v1` contract.
A receipt written since per-block state is carried also holds a `carried`
section in its `change`. Older receipts have none, and they still verify and
replay.

### What holds the writer

SQLite has one writer for the whole database, so every other write waits while
somebody holds it. Work that grows with the book is therefore done first:

- The source plan of a new project, its blocks and anchors, and the semantic census
  are encoded before the transaction begins and then written as plain rows
  (`prepare_insert`). A correction of the source still encodes its plan under the
  writer, as described below.
- A run freezes the translations to keep before it takes the writer
  (`freeze_protected_targets`). Under it only the pointers are compared, and the
  freezing is repeated if somebody edited a block in between.
- An edit takes the writer first, and then reads and verifies its own block only.
  If the database stays busy, it answers 503 with `database_busy` and has stored
  nothing.
- An export writes its file under a temporary name. It then takes the writer,
  checks that the exported texts are still in use, and publishes the file.
- A glossary upload takes the writer and then compares its rows with the glossary,
  which takes less than a second for 10,000 rows. If the database stays busy, it
  also answers 503 with `database_busy`.
- The use of a shared link is stored before the request does anything else, and only
  every five minutes. While the database is busy it is left out, and the guest is
  let in all the same.

`tests/test_translator_work_counts.py` checks that the number of texts encoded or
decoded under the writer does not grow with the book.

### Cost of a correction

A correction holds the writer briefly. The successor plan is built and verified
before the writer is taken. Every connection requests WAL
mode, and when the correction's connection is actually in it, the predecessor's
targets, glossary, reader notes and flags are then read and verified too, inside
one deferred transaction, so they all come from one snapshot. Taking the
active-plan pointer lock upgrades that transaction to the writer. SQLite grants
the upgrade only if nothing was committed after the snapshot began, so a granted
upgrade proves that the records read are the records under the lock. If anything
was committed meanwhile, or another writer holds the lock, SQLite refuses at
once; the correction rolls the snapshot back, takes the lock first and reads
afterwards, as it does outside WAL mode. A commit anywhere in the database
during those reads therefore repeats them under the lock. Under the lock it
checks again that the plan, its version and the absence of an active operation
still hold, and writes.

Each carry routine reads the predecessor's rows table by table, unless the
snapshot already did, verifies them in memory and writes each table in one
batch. Every carried record keeps its own receipt bound to the successor plan,
built by the same code that persists a single record, and the checks that follow
a write, such as activating the carried targets or confirming each reopened
flag's state, run once over the whole plan. Block lookups and structural
fingerprints are indexed once per plan for the whole correction. The number of
statements therefore does not grow with the book, and the work grows with the
records carried. Locked glossary terms are the exception: each is locked again
through the owner's approval path, one concept at a time.

Block identities stay plan-scoped. Every carried receipt binds its plan, and an
anchor must not cross plan versions, so a stable block identity across plans
would weaken those receipts rather than save work.

`tests/test_translator_correction_scaling.py` pins the statement count against
book size. With `CARLINA_CORRECTION_BENCHMARK=100,300` it also corrects dense
synthetic books, every block translated with a glossary concept, a flag and one
or two reader notes, and prints how long the writer was held.

#### Known limit: the writer time still grows with the book

On the dense benchmark book a correction still holds the writer for roughly
6 ms per block: about 0.7 s at 100 blocks, 2.3 s at 300 and 3.6 s at 600 on
an idle machine, which extrapolates to about 18 s at 3,000 blocks. Any other
write in the database waits that long, and a writer whose SQLite busy timeout
(`CARLINA_SQLITE_BUSY_TIMEOUT_MS`, 5,000 ms by default, at most 30,000 ms) runs
out first fails with "database is locked". Installations that correct large
books while other work writes should raise that timeout.

Most of the time under the writer is not writing. At 300 blocks (2.37 s held,
measured on 2.14.0) the ORM flushes took 0.58 s, of which SQLite itself spent
0.11 s on 42 statements; the remaining 1.79 s builds the successor rows,
computes their receipts and keyed digests, encrypts them and verifies the
written rows again. That work could run before the upgrade, inside the same
snapshot, leaving only the inserts and the pointer update under the writer;
bulk Core inserts of prepared rows would shrink the flushes further. The
expected result is about 0.2 to 0.6 s at 300 blocks and 2 to 6 s at 3,000.

It was deferred because build and write are interleaved throughout the carry,
so the change means splitting every routine into a phase that only reads and
builds and a phase that only writes:

- targets flush their revisions, build span sets from them and alignments from
  the span sets, then activation runs its own savepoint and read-back;
- revised reader notes go through the single-note persist path;
- locked glossary terms are locked again through the owner's approval path, one
  concept at a time;
- flags and the successor plan each flush inside a nested transaction.

Nothing built before the upgrade may write, because a write takes the writer
early and ends the snapshot's proof, and no value may depend on database state
that can change between the snapshot and the upgrade. Revisit this when real
corrections on large books make other writers wait noticeably, and start from
the race tests in `tests/test_translator_source_plan_correction_carry.py`.

## Durable workflow

One document-block operation follows this order:

1. Verify the processed-document snapshot and persist an immutable ordered
   source plan with source hashes, protected slots and structural anchors.
2. Freeze model identities and capability profiles, workflow settings, research
   tool declarations, source lineage, every already-active target pair, and
   either the pending-block scope or one exact owner-selected block set. The
   next operation may override the project's translation model and reasoning
   preference without changing project defaults or an operation already in
   flight.
3. Derive the analyser's exact ordered scope plan. An operation may adopt a
   verified historical analysis trio only when the source, execution identity,
   phase contract, budget and scope plan match exactly. Otherwise, analyse the
   document, using one whole-document packet when the frozen counter admits it,
   or heading-aware complete-block packets that cover the whole source without
   prefix truncation.
4. If preliminary research is enabled, reuse one exact completed historical
   run when eligible, or create one durable document research run after
   analysis. Fresh research must run even when analysis reports no explicit
   unresolved items. In that case the task seeks terminology, entities, genre
   conventions, cultural or historical context, references and translation
   traps. It must use at least one selected read-only tool and report
   irrelevant evidence honestly rather than manufacturing support.
5. Freeze the operation baseline from analysis, research evidence when present,
   and currently active human-locked glossary revisions.
6. Plan adjacent translation windows with the frozen model counter and the
   project's independent batch-input target. `Translate remaining` treats every
   already-active target as a protected boundary. Explicit retranslation instead
   omits every unselected block, so a selected active target may advance by
   compare-and-set while its previous revision stays visible and durable until
   the replacement succeeds.
7. Assemble each window from typed context slots: trusted control instructions;
   untrusted source, structure, research, metadata, memory and exact-repeat
   precedent evidence; host-verified source lineage; and frozen human glossary
   constraints. Exact-repeat precedent does not require an embedding model: a
   current human-edited wording is preferred, then the nearest preceding active
   target. It is strong advice rather than substitution, so local context may
   justify a variant and no prior occurrence is silently rewritten. Profile v5
   continuity likewise sends only the predecessor's natural source text, role,
   and compact target markup and fields. Durable candidate IDs, hashes, token
   IDs and lineage remain host-side. Writable source v4 exposes each complete
   block as natural inline markup plus named lexical fields. Complete outer
   formatting and link wrappers are implicit because their placement is
   deterministic, and the host restores them around the accepted target. Only
   packet-local block numbers and references for internal structure cross this
   writable boundary. The canonical planner DTO, durable IDs, hashes, offsets,
   source-owned attributes and immutable source values remain private
   validation evidence.
8. Require one compact result for every local writable-block number.
   Native-schema providers receive a closed JSON schema; strict-text providers
   receive that same closed result contract and the exact local result count.
   The host binds each local number to the frozen window, restores source-owned
   structure, and normalises the result to the durable target candidate before
   validation.
9. Normalise, validate and stage candidates before compare-and-set activation.
   Preview and export remain unavailable until the source plan has a complete,
   structurally valid active target projection. A complete source document
   keeps its existing document shell; an attested semantic fragment receives
   exactly one target-only language and body envelope after reconstruction. The
   immutable source snapshot, hashes and block offsets are never rewritten to
   manufacture that export shell.

   The same assembly is tried with the source text when a project is created. What
   would stop its export is kept in the project settings as `export_problem`
   (`code`, `message` and the `blocks` it concerns) and shown in the workspace. The
   project is created all the same. The notice goes when a correction solves the
   problem.

   Projects planned before version 4 (see [Blocks](#blocks)) can have a block that
   holds another one, such as `<dd>Intro<p>More.</p></dd>`. It is rebuilt from the
   text it owns, and text on both sides of the nested block cannot be placed.
   Unusual lists, tables and figures,
   and a table or label attribute that names a missing element, do not stop an export
   if the source document has them as well. Dead links, note references without their
   note, duplicate ids and unsafe addresses always do, because every format refuses
   them; they have to be repaired in the source document. Control characters appear as
   spaces in translation packets and are left out of the assembled document.

Provider output is evidence, never authority. Every candidate is checked
against immutable source lineage and protected structure before it can become
active.

Image alternatives remain lexical attribute fields. Marked short alternatives
for editable diagrams and structured image descriptions use the same ordinary
paragraph, list and table blocks as other prose. Their marker classes, IDs,
links, caption structure and literal graph template stay source-owned. Only
their text and graph labels translate. Target validation checks the closed
description structure and local references before accepting the candidate. The
common export then derives complete node and connection tables from translated
labels, preserving inner language changes and leaving the source snapshot
immutable. This uses the existing provider contract rather than a separate
description response channel; the
[EPUB contract](epub-export.md#structure-and-accessibility) governs projection
and human review.

### Blocks

`text_units.py` cuts a new project's document into blocks (planner version 4). A
block is a run of text and inline elements. Every other element starts a new one, so
text before and after a nested list gives two blocks, and quotations, addresses and
code keep their shape. Empty anchors, page marks and pictures do not divide a
sentence; at the edge of a block they stay in the source and are not shown.

- **Fixed text:** code, note marks, printed page numbers, templates such as
  `{{name}}` and equations in `\(…\)` or `\[…\]`, each as one piece. Text that
  consists only of an equation and its number gives no block. An equation with words,
  such as `\text{Profit}`, is ordinary text. A class such as `pagebreak` marks a page
  number only if the text looks like one, because it can also begin a chapter.
- **Ordinary text:** spaces of every kind, and the dates in `<time>`. `abbr` on a
  table cell and `summary` on a table are translated like other labels. So are words
  with `aria-hidden`, which a reader sees.
- **Hidden text:** it is not shown to a translator and returns to its place, such as
  the number in a page mark. Symbols with `aria-hidden` and the drawn form of a
  formula are treated in the same way.
- **Other languages:** a passage marked with another language stays as it is. Codes
  are compared by language (`deu` is `de`, `nb` is `no`), and the mark on a whole
  document, an EPUB chapter or the notes is ignored, because it is often a leftover
  of the program that made the file. A label such as `title` stays too if the words below it do.
  With an unknown source language (`und`) all text is translated.

If at least a tenth of the text would stay untranslated because of such a mark,
because it is hidden or because it is set as code, the project settings get
`text_left_out` (`reason`, `percent` and `message`, without any words of the
document), which the workspace shows.

A stored plan is rebuilt with the version that made it and compared, so the rules of
a version never change. Existing projects keep theirs. An earlier release cannot open
a project that was created with version 4.

An inline `img` inside a prose block is not part of the writable block
content: translators see only its alt text, so a target never records where
the image belongs. Complete-document preview and every export restore each
such image once. A translated alt text replaces the source alt and takes the
target `lang` and `xml:lang`, as standalone accessibility attributes do; an
untranslated alt keeps its source attributes. Images inside running marginalia
or ruby readings stay excluded with them, and those in hidden text return with
it. An image's own `hidden` or `aria-hidden` does not exclude it: a decorative
`aria-hidden` image is still visible, so it is restored with its attributes
intact. Empty inline elements that no block owns, such as a page mark between two
merged paragraphs, are restored in the same way. An `hr` inside a paragraph of an
older plan is not.

An element around translated text, such as a chapter, gets the language of the
translation if it was marked with the source language.

Placement is exact when the target text equals the source text. Otherwise an
image at the start or end of its run of text stays against the neighbouring
protected markup or literal, such as the edge of a link, an emphasis or a
code span. An image inside a run goes to the allowed target position nearest
its relative position in the source text between the same anchors. Allowed
positions are the edges of protected markup and word boundaries: whitespace,
a full-width clause mark such as `。` or `，`, or a point between two Han,
Hiragana or Katakana characters. ASCII punctuation is a boundary only when
whitespace or the end of the text follows, so numbers, times and URLs never
split. The source's spacing only chooses within the whitespace next to the
nearest allowed positions on either side: an image with whitespace on both
sides in the source takes a position with whitespace on both sides there if
one exists, but a double space elsewhere never draws it past a nearer word.
No position may fall inside a translator note's anchor. Placement is approximate when the translation
reorders the sentence. The per-revision rendered fragment stored with each
target revision does not contain these images, so existing revisions keep
their exact witnesses.

Strict-text output must be either the exact JSON object or one otherwise-empty
JSON Markdown fence. The host first parses it as ordinary strict JSON. If that
alone fails, it may escape only a bounded unescaped quote that cannot legally
close its current JSON string, for example the ASCII closing half of a
typographic quotation in translated prose, and parse once more. This changes
serialisation only: decoding restores the model's exact character. The host
never repairs missing delimiters, prose wrappers, invented fields, cardinality
drift, malformed compact markup or source-owned structure. The complete closed
response contract and deterministic candidate validators still run before
anything can be staged.

The default writable contract is `translation-block-writable-source-v4`; new
aligned-sentence operations select v8. Their `content` is the same deliberately
small XML-like fragment:

- ordinary prose and pure formatting use natural tags such as `<em>`, `<b>`,
  `<sup>` or `<br/>` without IDs or classes;
- a chain of formatting or link elements that wraps the complete block is
  omitted from the provider packet and restored exactly by the host, because it
  has no target-language placement choice;
- an element receives a short local `r` reference only when the host must
  restore source-owned attributes or a link or reference target and that
  element remains inside the writable fragment;
- exact visible source text that must not be translated uses
  `<lit r="N">…</lit>`;
- translatable attributes such as approved alternate text or labels are named
  entries in `fields`;
- block mode does not ask the model to report sentence splits or merges. It
  translates one semantic block naturally, and the host derives target sentence
  spans and a count-based alignment after acceptance; and
- optional aligned-sentence mode freezes `translation-block-writable-source-v8`
  for new operations. Source sentence anchors remain read-only. The provider
  writes target prose once in the formatted `content`, adds empty `<sb/>`
  sentence-end markers (including the final unit), and returns `alignment` with
  exactly `groups`. Each group has ordered `source` and `target` ordinal arrays.
  The host derives target sentences and exact spans from its normal canonical
  text projection, then validates complete noncrossing coverage. The model
  cannot write durable IDs, character offsets, hashes, confidence or review
  state.

A v8 result can contain `First.<sb/> Second.<sb/>` with
`"alignment": {"groups": [{"source": [1], "target": [1, 2]}]}`. There is no
`target_sentences` response field. Markers may sit inside existing emphasis or
link wrappers that span sentences; wrappers and protected references are never
duplicated. Place closing punctuation, quotations and attached footnote
references before markers. The host rejects empty units, missing final markers,
nonempty, attributed or namespaced markers, markers inside literals or void
elements, and active XML. Escaped literal text spelling `<sb/>` is not a marker.
Existing canonical entity decoding, immutable literal expansion and whitespace
and span rules remain in force.

For a field-only block (for example image alternate text), its single
translatable `fields[].value` is an XML-escaped text fragment containing only
text and `<sb/>`; `content` stays empty. The field is decoded and markers
removed before the ordinary lexical attribute candidate is created. Markers
never reach target revisions, reader content or exports; the encrypted provider
transcript keeps the original wire response for verification and recovery. The
internal sentence-manifest and span contracts are unchanged. New output budgets
charge prose and marker overhead once, not a second complete target copy.

Frozen v7 operations keep their original duplicated `content` and
`target_sentences` response contract, prompts, schema and budget on dispatch and
recovery. Existing source plans, anchors, translated revisions and their hashes
are not migrated. Starting another operation on an existing project selects v8
without replanning.

Aligned sentence validation permits clear English and Polish continuations after
a quoted question or statement, including an explanatory dash or lowercase
speech attribution. This validation is separate from the versioned deterministic
splitter: historical target-span boundaries and their receipts keep their
original behaviour.

No source class, durable ID, hash, locator, token ID or attribute value is
model-writable under either mode. Omitting a complete outer wrapper does not
discard its tag, link target, attributes or provenance: those remain
source-owned host evidence and are restored before validation. Internal or
partial formatting, void elements, literals and lexical fields remain explicit
and exact. The compact fragment is not persisted as target truth: it is restored
to `target-block-result-v1`, deterministically validated, and only then staged.
This keeps exact provenance without making the language model spend attention on
deterministic wrapper ceremony. Writable v1, v2 and v3 packets stay replayable
for attempts that froze them, and response normalisation is bound to the exact
frozen writable version, including crash recovery. v3 still requires every
wrapper it originally exposed.

Model capacity is a hard safety ceiling, not the desired translation batch size.
Each project stores its own translation-batch controls. New projects default to
a 16,000-token total-input target and size each translation call by its text:
blocks are added up to 32 blocks or 8,000 bytes of source text, and the first
four always go together however long they are. Short list items, headings and
table cells therefore share a call, while long paragraphs still come four at a
time. Owners may configure 2,048–1,000,000 tokens and 1–256 blocks for that
project's next operation. A configured block limit is taken literally and
replaces the sizing by text. The effective token target is clamped to the
selected model's frozen usable input capacity. Planning measures the fully
rendered prompt, including shared analysis, research, glossary, metadata and
structure evidence, and chooses the largest adjacent set of complete source
blocks that satisfies every limit. It never slices a block. The token target
remains the primary size control. The block ceiling prevents a context-heavy
operation from suddenly packing dozens of individually small headings, notes or
labels into one unwieldy response. Selected operation-baseline and per-window
structure evidence remain required.

New `translation-context-v2` runs reduce optional continuity, segment precedents
and memory before shrinking writable source. Historical v1 packets keep their
original non-discardable continuity, exact-repeat and memory behaviour.
Output-shape estimation independently prevents a window whose source-bound JSON
result is unlikely to fit the model's frozen output ceiling.

The lower bound is an operational attention and latency control, not a
model-capacity claim. Small targets may produce singleton windows. An
indivisible block whose fully rendered required packet exceeds the chosen target
is rejected explicitly, so the owner can raise the target instead of silently
slicing source structure. The effective input target, actual measurement,
counter method and model capacity remain frozen with the operation. The reserve
is admission evidence, not a generation instruction: current translation calls
omit the provider output limit and let the model stop naturally. Historical
window profiles v1-v3 keep their original bounded provider projection; v4 keeps
its unbounded provider projection, while current v5 adds exact-repeat precedent.
Writable-source v1, v2 and v3 attempts likewise keep their original projection
for exact reconstruction. Analysis and research keep their independent bounded
output policies.

Reasoning effort is an explicit per-phase preference, not a hidden project
preset. Translator exposes separate controls for translation, terminology
analysis and research. A preference is bound to the selected model, persists for
the owner across Translator projects, and is frozen into the next operation;
changing it cannot affect work already in flight. The UI offers only levels
recorded in that model's capability metadata. If a model claims reasoning
support without declaring configurable levels, Translator uses the provider
default instead of inventing choices. An explicit `off` is sent through the
shared model adapter as the provider's no-reasoning setting when the model
advertises it.

The workspace also offers a compact next-run model and reasoning control. Its
override belongs only to the newly created operation. Stopping an operation does
not rewrite its frozen config, and resuming means starting a fresh scoped
operation after cancellation becomes terminal. Stopping in the browser also ends
the execution of an agent and fences its packets. An export has no such run, and
its end leaves the state of the translation alone. The owner can then keep the saved
reasoning preference, request the model or provider default, or choose one
advertised level for the selected model.

## Passive MCP execution

Managed and passive execution share the same `TranslationOperation`, frozen
source plan and configuration, cancellation, partial and no-replay behaviour,
active-pair compare-and-set fences, preview, export and evidence graph. Passive
execution freezes a declared, task-authorised external executor profile. Its
client claims a versioned completion packet under an owner-scoped lease and
submits the exact closed result shape. It does not write target rows, durable
IDs, source attributes or active pointers directly.

Supported packets receive contract preflight before submission acceptance. An
accepted answer wakes the waiting job at once, and the five-second retry remains
as the fallback. The product worker then performs source-bound normalisation, structure restoration,
validation, staging and activation. An accepted submission remains a receipt,
not a committed translation. Lease expiry, cancellation and revision fences
protect activation; exact retries preserve accepted work and human edits. See
[failure and continuation](#failure-retry-and-continuation) and the
[MCP execution contract](mcp-integration-architecture.md#execution-model).

After every accepted packet the run starts again in a worker and continues where it
stopped. It does not go through its finished work each time:

- Analysis and research are read from the operation's context baseline as soon as
  that exists (`frozen_operation_evidence`).
- The windows that are translated already are compared with two queries, however
  many there are (`finished_window_receipts`). A window counts as finished if its
  last attempt is staged and the texts and alignments of all its blocks are still
  the ones in use. The first window for which this is not plain is read and
  recovered in full.
- Once nothing is left to translate, every finished window is read and verified
  completely one time, and so are the answers that the analysis was made from. The
  same happens before a run ends with a part of its windows. A damaged row stops
  the run there, before anything is reported as completed.

A window can quote translations that are in use, for example of the same sentence
elsewhere. They have to stay in use until the window takes its place. After that
they may be replaced, also by a later window of the same run.

When a window's packet does not fit its input budget, admission drops whole
optional context slots in a fixed order and never truncates the source. For
newly prepared windows, passive dispatch metadata then names the dropped slot
types in `translator_context_omitted_slots`, in drop order, including in compact
claims. The executor can recover what it needs through the review tools (for
example the preceding target with `carlina_translator_context_get`). The list is
dispatch metadata only: frozen messages and persisted attempt evidence are
unchanged, and it is absent when nothing was dropped.

### Passive pre-analysis

A passive project may enable pre-analysis (`enable_pre_analysis`). The analysis
phase then freezes the same external executor identity as translation, with no
reasoning configuration, and runs before the first window as leased work. The
packets are the same as in managed mode ([below](#analysis-packets)). Carlina
owns their division, the response schema, validation and artefact persistence;
the executor only answers the leased requests.

Each analysis work item carries `request.dispatch.translator_analysis`
(`translator-analysis-dispatch-v1`): `step` (`map` or `reduce`), the
`attempt_id` and, for a map, its `part` (with contract v2 also the number of
`parts`). An answer is read at submission as the worker will read it, so a mistake
comes back under the same lease with its path and a code
(`/content/terms/3/blocks`, `analysis-answer-blocks`). If the worker still rejects
an accepted response, that attempt fails and is retried once as a new work item.
Its dispatch adds
`retry_of_attempt_id`, `previous_state` and the stable `rejected_code`. A second
rejection fails the operation. The dispatch is derived from durable attempt
evidence only, so re-entering a pending attempt rebuilds the same request
fingerprint and resolves the same work item.

A locked database leaves an attempt where it is: `dispatched` or
`external_pending` while the answer is awaited, and `response_received` when its
blocks could not be stored. The operation stays `running`, and the same queue
delivery goes on from there after a few seconds. Only an attempt of the same queue
job is continued like this.

A dispatched analysis attempt belongs to the whole queue delivery, not to the
generation that issued it. When the suspended delivery resumes under a renewed
operation claim, the runtime polls the leased item again under a lineage fence
(same queue job, version at least the attempt's, live lease) instead of
reconciling it as an uncertain managed call. Re-entry is refused for any attempt
not sealed with an external identity, or outside an active passive execution. A
later operation does not yet reuse completed passive analysis: evidence reuse
matches managed model identities only, so each passive run analyses the document
again. Research remains managed-only, and a pinned research dossier still
replaces pre-analysis: start rejects a dossier pin while pre-analysis or
research is enabled.

Harness-side browsing and tools are outside Carlina's execution-policy receipts.
Externally authored research conclusions remain external and unverified. If the
harness separately invoked a governed Carlina tool, its receipt may prove only
the cited source retrieval and retained content hash, not the harness's
synthesis. Neither can be silently promoted to the operation's ordinary verified
research graph. The [MCP integration architecture](mcp-integration-architecture.md)
specifies the shared gateway, protocol compatibility, source ingress,
human-review handoff, authentication and external-work ledger.

## Analysis and research

### Analysis packets

Operations with the frozen planner contract
`document-block-analysis-scope-planner-v3` (`numbered_analysis.py`) analyse a book
like this:

- **Parts.** The whole book is one part if it fits the input limit of the model.
  Otherwise it is divided into as few parts as fit, each ending before a heading
  where there is one in its second half. A part that was asked for stays as it is.
- **Packets** number the blocks as they follow each other in the book, and name its
  title, both languages and the translation brief. A later part also gets the last
  eight headings before it.
- **Answers** name blocks by number, and have the same form for a part and for the
  whole book. The schema states every limit. Of the blocks that an entry names, up
  to twelve are kept.
- **Putting parts together.** With one part there is nothing to put together, and
  no second request. With several, a second request (`reduce`) shows the findings
  of all parts in the form of an answer. If they do not fit one packet, the host
  puts them together by name and term, and gives each part's summary the same room.
- **Several meanings.** A term that an answer lists with two renderings keeps both. In
  the glossary it becomes one proposal, whose note names every rendering.

An accepted answer is stored as `analysis-map-v1` or `analysis-reduce-v1`, with
block IDs and hashes that the host adds. Operations with the earlier contract v2
keep their packets, which repeat the block IDs, and their analysis is not reused
by newer operations.

### What the two phases do

Preliminary analysis and preliminary research are distinct phases. Analysis
derives a document brief, style guidance, entity observations, terminology
proposals and unresolved questions. Research may use only the exact frozen
read-only tools selected by the owner; live provider, tool, connection,
function-binding and schema identity are revalidated before dispatch. A worker
loads the exact immutable add-on roots and compatible dependency closure needed
by those frozen declarations. It does not assume that Translator's own static
runtime closure contains Web or Library providers.

The ordinary research picker has three presentation groups:

- **Web** recommends provider-declared general search and page-reading tools;
  Jina is the default preference for ordinary text search and scraping when the
  declared surface offers it;
- **Library** is reserved for owner-scoped Knowledge collections; its executable
  host picker and collection manager are not implemented yet; and
- **Advanced** contains connector-specific or specialist tools, so provider
  plumbing is not the default user experience.

Current block-research limits are deliberately generous: at most 128 model
calls, 64 tool calls and 128,000 requested output tokens per model call,
clamped to the selected model's verified native maximum. Each retained result
may occupy up to 2 MiB. These are ceilings, not a target consumption level.

Schema-invalid tool arguments are rejected before claim or I/O and kept as
witnessed correction feedback for the model. Other valid calls from the same
assistant turn still run. A completed research conclusion may keep that
pre-dispatch correction history, but only successful tool calls count as
external evidence. Claimed failures, uncertainty, policy blocks, cancellation
or an uncorrected final tool request keep the run non-admissible.

New operations freeze `document-block-research-input-planner-v3`. The planner
renders the real provider request, including the selected read-only tool
schemas and frozen reasoning configuration, and admits it against the research
model's frozen native-context profile and runtime token counter. A research
source message has a 4 MiB hard transport limit inside the existing 8 MiB
provider-packet envelope; ordinary analysis, provider responses, tool results
and events keep their smaller bounds. Model-facing blocks use the same compact,
language-first inline markup as translation windows, plus their durable citation
ID. Internal locators, hashes, anchor IDs, slot IDs and protected-token IDs do
not consume model attention. The planner supplies every ordered semantic source
block when the full document fits both the model and transport envelopes.
Otherwise it supplies the largest source-ordered prefix of complete blocks that
fits, and records the exact included IDs and omitted count. It never uses a
fixed four-block limit or slices a block. The semantic brief, document
metadata, source scope, and exact request plus its admission evidence remain
encrypted durable evidence. A run uses tools selectively and stops once material
uncertainties have sufficient evidence; the generous limits are safety ceilings,
not a research quota. A frozen operation is never silently upgraded to a
different source projection; an operation using an unsupported earlier planner
must be restarted.

Cross-operation reuse is direct reference, not evidence copying. The new
operation owns an authenticated selection receipt that pins the origin
operation and workflow, three immutable analysis artefact revisions, and an
optional completed research graph. Analysis eligibility requires exact owner,
project, source plan and content, languages, engine and analysis contracts,
model revision, profile and reasoning, non-secret endpoint transport, output
budget, and ordered token-aware scope plan. A pure secret rotation at the same
endpoint does not invalidate already-produced evidence; an endpoint, API
version, model, profile, planner or scope change does. Snapshots created before
the transport or scope-planner witnesses existed are not eligible.

Research is selected independently. It adds exact research model, reasoning,
budget, provider, add-on, connection and tool declarations, plus a fully
completed, receipt-verified conclusion graph. Current source-seeing evidence
must also verify the initial v2 packet, exact source scope and projection,
effective output request and packet hash. Thus exact analysis may be reused
while changed or disabled research is omitted or run afresh. Partial,
nonterminal, legacy brief-only, ambiguous, cross-owner, drifted or tampered
evidence fails closed. Only the signed operation receipt may authorise a
baseline to reference a research run owned by another operation.

Current limitations are explicit:

- when the whole document does not fit, preliminary research currently sees
  one maximum admitted complete-block prefix rather than a map-reduce scan of
  every source block;
- there is one document-level research run per operation; translation windows
  cannot initiate research for newly discovered local ambiguities;
- passive translation responses cannot mutate glossary policy directly; live
  terminology edits use the separate model-glossary API, while optional research
  dossiers supply a deliberately pinned preparatory baseline; and
- Library collections cannot yet be selected, created or managed from
  Translator.

The implementation plan orders proposal review, window-scoped research and
Knowledge collection binding so that none of them mutates a frozen baseline or
an already-prepared window packet.

### Externally prepared scholarly context

Status: **implemented for externally submitted, explicitly unverified
conclusions.**

Carlina-managed analysis and tool-using research are one way to create
evidence, not the only way. An owner or authorised orchestration client must be
able to submit one immutable **research dossier revision** after doing the work
elsewhere. This supports a coordinator that asks several specialist agents to
investigate terminology, bibliography, allusions, historical context and
translation traps, then records the synthesised conclusions without asking
Carlina to repeat the same web research.

Each dossier revision is bound to the owner, project, exact source plan and
language pair, plus a whole-document or exact block scope. Its closed payload
may contain a document brief, style guidance, entities, terminology proposals,
references and allusions, unresolved questions, proposed reader annotations, and
bounded citations or evidence claims. It records the submission time, a client
submission ID and digest, the declared external method and models when
supplied, and whether Carlina has independent tool receipts for any cited
evidence. Raw agent transcripts are optional and are not required merely to
make the conclusions durable.

The conclusion provenance of an externally submitted dossier remains
`external_unverified`. A governed Carlina receipt may separately prove that a
cited source was fetched and bind the retained source bytes and hash, but it
does not certify the external agent's synthesis or recommendations. Only a fully
Carlina-governed dossier-generation or validation run whose receipt binds the
exact dossier content hash may assign stronger managed conclusion provenance.
This distinction limits the claim, not the dossier's usefulness: external
conclusions remain reviewable, reusable, and eligible to be deliberately frozen
into a later operation. Terminology and note proposals remain proposals until an
authorised human promotes them. Replacing a dossier appends a revision; it never
changes the baseline or packets of an operation already in flight.

Every externally supplied field is untrusted evidence, not executable policy.
Submission cannot enable a tool, choose a provider, broaden authority or inject
control instructions into the workflow. The context assembler keeps dossier
content in a typed, length-bounded evidence slot. Only an explicit owner action
may promote a conclusion into glossary policy or select a dossier revision for a
later operation.

The payload keys are `document_brief`, `standing_decisions`, `style_guidance`,
`entities`, `terminology`, `references`, `allusions`, `unresolved_questions` and
`annotation_proposals`. `standing_decisions` is the run's style sheet in short
lines (form of address, spelling variant, name forms, quotation handling): at
most 40, each up to 400 characters after whitespace is collapsed, 8,000 in all.
An empty list is dropped, so dossiers without decisions keep their digests. When
a pinned revision has decisions, the baseline moves them out of the research
evidence slot into their own required `document_style_brief` slot
(`translation-standing-decisions-v1`, resolver
`phase5-external-dossier-decisions-v1`), which reduction never drops. The
system message tells the model to apply them in every block unless the source
plainly contradicts one. They stay external, unverified reference data.

#### What a window gets from the analysis and the dossier

Both are made once, for the whole book. Repeated in every packet they would cost more
than the text, and with a few hundred terms no block would fit beside them.
Operations with the frozen policy `window_evidence: relevant-to-window-v1` therefore
give each window the part that concerns it (`window_evidence.py`):

- The brief, the style guidance and the open questions about the whole book come with
  every window, up to 8,000 characters each.
- Entities come if their name or an alias occurs in the text of the window, whole or
  by one of its words, or if a dossier recorded them for one of its blocks. Recorded
  ones come first, then whole names, then single words.
- Terms come from the live glossary, which already holds the proposals of both. In
  these operations it also finds a term in a form that nobody recorded. Added to it
  are terms that were recorded for a block whose text has nothing like them, and the
  notes about terms that have no translation yet.
- Allusions, note proposals, questions and the references that they cite come with the
  blocks that they were recorded for, as block numbers of the window.

Names and terms are found in inflected forms without a dictionary
(`InflectedText` in `term_matching.py`): the beginnings of words are compared, without
accents, and in Arabic, Hebrew and Korean also what is written together with a word.
This can show a name too many. A form with another stem ("go" and "went") is found if
the analysis noted it (`variants`). A dossier should name the blocks of such a term.
Each kind of evidence has its own room in a packet. What does not fit is counted under
`omitted`.

The stored analysis and dossier stay complete. A dossier is split into a part that is
the same for all windows and one for the blocks, so a retained context does not have
to be sent the first part again. Operations without the policy keep their packets. An
item without `source_block_ids` is not shown where the text has nothing like its name,
so an executor should record the blocks.

An external executor may organise its own agents and tools, then submit bounded
conclusions through the owner-scoped HTTP or Translator MCP dossier contract.
Carlina does not pretend that passive translation windows are native research
roles. It owns source scope, immutable artefact persistence, validation,
provenance labels, review state, selection receipts and operation freezing. For
an initial passive translation, the owner may select one exact dossier revision
at start. Carlina accepts it only when it belongs to the same owner, project and
active source plan, covers the complete plan, passes its retained-key integrity
receipt, and remains explicitly `external_unverified` and `unverified`. The
selected revision and digests are then frozen into the operation config and
bound to the MCP execution request, operation checkpoint and idempotency
identity before any translation work is queued.

## Glossary and reader annotations

### Shared glossaries across books

Shared glossaries are Translator-owned, private assets with an explicit language
pair, stable concept identities and immutable revisions. They outlive the
project that supplied their first terms. A project may link one shared glossary
revision and keep local additions and exceptions, or copy selected terms without
an ongoing update relationship. Origins are kept in either case. Source quotes,
occurrence anchors and reader annotations remain with their source project;
importing a term never fabricates evidence in the destination book.

The glossary dialog separates **This book** from owner-only **Shared
glossaries**. Choose terms from the current book to create an asset or prepare a
contribution. Choose an existing asset to preview a link, copy or update.
Updates compare the previously adopted choice, the current local choice and the
proposed shared choice. Changed rows require explicit decisions; local
exceptions and human locks are not silently overwritten. A matching headword is
only a candidate match: contextual senses remain distinct. Shared revisions are
advisory publications. Publishing, copying, linking or accepting a contribution
never creates a human lock. Existing authenticated owner approval in **This
book** establishes binding terminology for a subsequent run.

Import, adoption and unlinking require an idle project and a fresh comparison.
Already-issued packets, operation baselines, target text and historical receipts
remain unchanged. Unlinking preserves the book's imported terms and their
origin. Changing the active source plan invalidates a comparison; bindings must
not be silently moved to a different source plan. Publication is not
synchronisation: each linked book explicitly reviews and adopts a later
revision.

For example, Volume I publishes revision 1 and Volume II adopts it. A refinement
made during Volume II becomes a pending contribution with a reason and before
and after values. Reviewing and accepting it publishes revision 2. Volume I may
then adopt that revision, keeping any intentional local exceptions, and use
**Check existing translation** to find candidate passages for contextual editing
or selected retranslation. Glossary adoption itself never rewrites prose.
Glossary-divergence diagnostics are review evidence, not a complete semantic
consistency proof.

An author-wide asset is a reusable reference, not a claim that the same spelling
has the same meaning in every work. There is no implicit inheritance hierarchy
of author, series or collection. The first implementation supports one linked
asset per project plus independent copies and project-local decisions.

### MCP and passive shared-glossary workflow

The owner-scoped `mcp.translator` surface exposes the same service as the UI:

| Tool suffix after `carlina_translator_shared_glossary_` | Purpose |
| --- | --- |
| `list`, `get` | Discover assets and read a selected immutable revision and pending contributions. Follow pagination. |
| `project` | Read the project's adopted revision, available revision, local terminology, and origin mappings. |
| `create` | Create an independent shared asset from explicitly selected current project concept IDs. |
| `preview` | Compare a selected revision using `link`, `copy`, or `update`; obtain a version-bound preview token. |
| `apply` | Submit explicit `incoming` or `local` decisions against that exact preview. |
| `detach` | Remove the update relationship while preserving project terminology and origins. |
| `contribute` | Freeze selected project refinements and a reason into a pending shared proposal. |
| `review` | Accept a proposal as a new advisory shared revision, or reject it. |

Before starting a translation, list and get the desired glossary, read the
destination project state, and preview the exact revision. Review the returned
base, local and incoming terms, resolve every changed row for a link or update
(or select a subset for a copy), and apply with the returned token and a stable
idempotency key. After import, use the destination project's concept IDs and
revision fences, not IDs copied from the source book. Check the returned
authority and applicability. Approving a shared contribution does not authorise
bypassing a human-locked destination term.

During passive translation, keep using `carlina_translator_glossary_get` and
`carlina_translator_glossary_propose` for local working terminology. Save
refinements before submitting a window when practical; newly prepared windows
can use them, but leased or prepared packets and retries keep their frozen
terminology. A shared contribution may be prepared and reviewed during
execution, but import and adoption wait for an idle boundary. Never restart or
recreate a project merely to pick up a glossary change. After completion,
reconcile the shared revision and, when requested, explicitly review affected
existing prose.

For a contribution, send the selected current local concept IDs, the expected
shared head revision, and a reason explaining where the refinement applies. Read
its proposed changes before accepting. A later shared edit makes an old
contribution stale: reconcile and prepare a fresh proposal instead of repeatedly
submitting an old acceptance. Retirement is an explicit shared proposal; it does
not silently delete a destination project's term. UI and agent requests use
owner isolation, revision and source-plan fences, encrypted provenance and exact
retry receipts. Retry an uncertain mutation with the same key and identical
arguments; changed intent requires a new key. Stale previews must be
regenerated and reviewed.

Limits are explicit: at most 2,000 terms per asset or selected mutation, 100
items per read page, and 2 MiB per retained shared payload. Larger inputs fail
instead of silently dropping terminology. Materialisation uses bounded existing
glossary batches inside one atomic action. Cross-owner sharing, automatic
propagation, arbitrary multilingual ontologies and translation-memory reuse are
not part of this contract.

### Working glossary during translation

Passive document-block translation uses three distinct stages: inspect the
source; optionally research and pin an external dossier (or instead enable
[passive pre-analysis](#passive-pre-analysis)); then translate while maintaining
live terminology. Source review, search and fetch tools remain available to the
external executor, which may also use its own research tools. No managed
researcher is required.

`carlina_translator_glossary_get` reads and searches paginated current concepts
and revision fences. `carlina_translator_glossary_propose` atomically adds or
edits up to 32 model concepts, including during active translation. It requires
the exact source plan and a stable retry key; edits require a concept ID and
expected revision. The returned items verify the saved delta. Prefer saving
changes before submitting a translation window so that subsequent preparation
can include them. Repeated unchanged terms require neither another write nor
another dossier.

Canonical source and target terms use dictionary citation forms. Contextual
senses remain distinct; preferred target renderings permit grammatical
inflection, while an explicit exact policy requests fixed spelling. Exact source
quotes are resolved server-side to source-projection offsets, with a one-based
occurrence index when ambiguous and an optional fixed sentence anchor. Observed
forms may differ from the headword. Eligible-span validation excludes protected
text; lexical association is model evidence, not a machine-certified
morphological analysis. New usage metadata is encrypted and receipt-bound, while
legacy payload serialisation remains unchanged.

Usage v3 adds `kind` (`term`, `name`, `title`, `formula` or `do_not_translate`,
whose target must equal its source) and `verification` (`verified`, `unverified`,
`coined`, or not stated). Both are optional on `glossary_propose` and on owner
edits; an edit that omits them keeps the current values. A request without them
fingerprints as before, so earlier exact retries still replay. Entries, packet
terminology and locked constraints carry `kind` when it is not `term`, and
`verification` when stated. `glossary_get` reports `summary.by_verification` for
the whole glossary and filters with `verification` (`unstated` for entries that
state nothing). The workspace glossary sets both and can show unverified entries
only, and the export dialog lists unverified entries before export. v1 and v2
payloads are unchanged and read as `term` with no stated verification.

Newly prepared windows select bounded relevant model terminology. Windows that
are already prepared or leased, including retries, reuse their retained lexical
snapshot. Human-locked constraints remain authoritative; a model cannot
overwrite or fabricate a human lock. Saving advice does not rewrite the frozen
research baseline or earlier translations.

An operation keeps the locked terms of its baseline until it ends. A term the
owner locks meanwhile, newly or by approving a proposal, reaches later windows
through the live terminology slot with the authority `human_locked`, and so does a
later change to it, and their prompt calls it binding, as it does the terms of the baseline; a change to a term in the baseline waits for the next operation. Neither stops the run.

Analysis and dossiers add a plain proposal only for a headword that has no locked
or described entry, in any sense. Otherwise the entry stays as it is, and the
dossier's term remains a suggestion for the owner. Approving a suggestion revises
the entry that has the same translation and keeps its sense, forms, kind and
verification unless the owner states others. Where it would replace another
translation, the resolve route asks for `concept_id` (`glossary-suggestion-meaning`):
the entry to revise, or null with a `sense` for a meaning of its own. With
`expected_active_version` or `expected_proposal_id` it refuses an entry that
changed since the owner saw it (`glossary-active-conflict`,
`glossary-proposal-conflict`), also when the translation alone found that entry. An
entry holds 128 spellings; a new headword that would push one out is refused
(`glossary-source-forms`).

Duplicates are judged by current entries, so a headword that was corrected is free
again. A refused batch names every entry at fault and, for a term that exists, the
concept that holds it.

Completion, cancellation and restart keep project terminology. The older
`translator_get(include_glossary=true)` review projection remains supported.

Adaptive sizing keeps the optional pinned preparatory dossier separate from the
live lemma, sense and forms glossary. Lookup uses a script-aware,
Unicode-canonical (NFKC plus casefold plus whitespace) duplicate guard that
compares current lemmas and senses without changing legacy stored hashes,
profiles or receipts. Exact source quotes resolve server-side to
canonical-projection offsets. The selected glossary is snapshotted once per
sizing pass and refreshed once at each newly issued boundary. Issued scopes are
immutable facts that reject corrupt overlap and order gaps, while only the
unissued tail is repartitioned and shrinks as the glossary grows. A singleton
oversized block is explicit (`oversized_entry`). Validation stays structural,
not punctuation-based, with same-lease preflight feedback. No extra NLP library
or model service is involved.

When final assembly overflows because continuity, precedent or selected memory
adds context, the next unissued-window retry includes that known context in its
fit checks. It must not repeat the cheaper initial planning estimate and select
the same oversized scope. The input-token limit remains unchanged, already-issued
packets stay immutable, and a complete singleton that still cannot fit fails
explicitly rather than discarding required evidence.

Sentence alignment validates exact coverage, nonempty units, complete monotonic
N:M partitions, markup and protected references. A punctuation heuristic does
not veto executor-authored linguistic boundaries. The deterministic legacy
splitter remains available for its original purposes; stored spans are not
rewritten. Passive submissions additionally run packet-local structural
preflight and return per-block errors under the same active lease. This is not
full source-integrity validation or a target-commit receipt; worker validation
and activation remain authoritative.

Polling exposes persisted active-target counters in `translation_progress`,
distinct from operation-stage percentages and explicitly not a fresh integrity
audit. `carlina_translator_configure_batches` permits version-fenced budget
changes only at an idle boundary, without duplicating the project or replanning
source sentences.

The workspace's icon toolbar precedes the project heading and sticks to the top
edge of the viewport. It opens the preview, glossary, research, sharing,
settings, requests and export dialogs, all with accessible labels.
Retranslation selection and pending-block translation also live there;
execution inherits the saved project model and reasoning settings. Opening the
glossary refreshes externally added terms while preserving an unfinished local
draft. Export progress and download readiness remain available from the
toolbar. MCP output remains available when an export follows a completed
translation on the current verified source plan. A newer unfinished translation
suppresses it.

The authoritative block glossary already persists concepts, append-only
revisions, human approval, and a compare-and-set active revision for the next
operation. Duplicate terms and stale edits fail closed. Active human-locked
revisions override advisory terminology; model or externally submitted output
never creates a human lock implicitly.

Every accepted analysis or research terminology conclusion must enter this
durable proposal and review path, including bulk external submissions. A custom
prompt may add stylistic instructions, but it is not a substitute for database
glossary rows: reviewers must be able to see where a term came from, edit it,
approve it, retire it, and determine which exact revision an operation used.
Glossary `notes` are private editorial guidance on usage, register or context
for a term. They are not reader-facing translator's notes, and the workspace
must not present the two as though they were one object.

Reader-facing translator annotations are separate, source-linked project state.
The block path persists multiple model or human notes with stable identities and
append-only revisions. The workspace can add, edit, retire, restore, approve and
re-anchor them. Source, target and whole-block anchors are revalidated when
target truth advances, and stale notes are kept as `needs_review`.

The boolean `enable_translator_notes` becomes a versioned annotation profile:

- **None** asks the model for no notes, while existing and human-authored notes
  remain visible and editable;
- **Restrained** permits occasional notes only when a culture-bound term,
  unmarked reference, necessary retained source expression or material
  ambiguity cannot be handled cleanly in the translation itself; and
- **Study** treats explanatory annotation as part of the deliverable. It invites
  bounded notes for scriptural and rabbinic allusions, unusual technical terms,
  deliberate source-language retention, consequential ambiguities and editorial
  interventions, without turning the translation into a line-by-line
  commentary.

Existing `false` and `true` values migrate to **None** and **Restrained**. The
profile controls model generation, not whether a human may annotate or whether a
reader may see an existing note. A study profile may return several notes for a
block under explicit per-window count and byte ceilings; it is not constrained
by the current one-note projection.

Passive projects do not select a Carlina-managed translator model in workspace
settings. Their external executor capability and reasoning profile are
confirmed and frozen when the passive operation starts, so changing the
annotation profile or batch limits must not require a configured Carlina model.
The settings dialog offers preliminary analysis without an analyser model (the
executor receives it as leased work) and shows research as unavailable.

Every note has a stable project note ID and append-only revisions, an author
type, share-grant or user provenance, an active, retired or needs-review state,
document order, optional references to entries in the selected research
dossier's bibliography, and one of these anchors:

- a whole-block anchor for an explanation about the unit as a whole;
- a stable source anchor when the note explains the source rather than one target
  wording; or
- a target-revision anchor consisting of the target revision plus a verified text
  occurrence and bounded surrounding witness.

Visible `anchor_text` alone is never the note's identity. Manual editing or
retranslation revalidates attached notes. A note that no longer attaches becomes
`needs_review`; it is not silently deleted or suppressed. A note that is still
`proposed` stays so, because readers cannot see it. Giving a note under review a
new place makes it active again. A retired note that is restored looks for its
words in the current translation, and needs review if they are gone. Authorised
humans may add, edit, re-anchor, retire or restore a note with optimistic concurrency, and
may keep a useful model note while replacing its wording with a human revision.
Active reader notes render in the workspace and in the same semantic note and
endnote structure used by preview and every export format. Authorial source
notes and translator-supplied annotations remain visibly and semantically
distinct; a translator citation must never masquerade as a reference supplied
by the source author.

Added annotations use a separate `[T1]`, `[T2]` sequence in semantic HTML and
EPUB, and every body visibly begins with a translator's note label in the target
language (English, marked as such, for languages without one). A new model
translation of a block retires the earlier model notes that nobody edited. A note
mark that would fall inside a link follows the link. Imported source-note
labels, bodies and protected reference identities remain source content. A
translator annotation anchored to source wording is still a translator note.
Only active annotations enter exports; proposed, retired and stale anchors
remain review state. An anchor is found in the exported text by the same
compatibility comparison (NFKC) as when it was saved, so that an ordinary space
matches a no-break space. A note whose text is no longer there stands at the end of
its block. Note text may hold joiners, direction marks and soft hyphens, but no
control characters and no bidirectional overrides. The bilingual workspace offers hover and focus reading and
click-to-pin note popovers, with Escape, close and full-note navigation. The
document preview uses the same controller in an opaque sandbox, permitting only
its exact hashed script and keeping local note and backlink navigation.

Reader-note bodies support limited inline Markdown: italics, bold, inline code
and backslash escapes. Raw bodies and integrity receipts are unchanged. The
derived `body_html` projection and semantic export use the same restricted
inline parser. Only `em`, `strong`, `code` and line breaks are emitted, with no
attributes, links, images or raw HTML. Other markup remains literal. The browser
accepts only this inert vocabulary, and popovers also keep safe inline
formatting from source notes. The preview fills the viewport and searches the
whole rendered document, including phrases across inline formatting, with
previous and next navigation and a bounded 2,000-match display.

Export uses a centred modal with queued and building status, elapsed time,
bounded failure messages and a retained download link. Hiding the dialog does
not cancel the job or start another export when it is reopened. Durable failed,
cancelled or partial operations override stale queue status; successful delivery
still waits for the prepared artefact. The download is offered before a
background workspace refresh completes. HTML, EPUB, DOCX and PDF use the same
active semantic reader notes. DOCX normalises semantic and legacy backlinks to
its generated footnote reference IDs while preserving ordinary internal links
and rejecting unresolved references.

Exported endnote collections use native lists or explicit `list` and `listitem`
wrappers, keeping custom reader-note labels without adding another visible
numbering sequence. Publishing omits deprecated endnote roles and redundant
footnote roles inside those collections; EPUB note types, IDs and links keep
their meaning. Ordinary in-body footnotes keep their footnote role. This export
projection does not rewrite historical source snapshots or accepted targets.

Source `note_arrangement` metadata travels through the bounded snapshot and
edition-metadata projection to EPUB export. When chapter or section numbering
and its governing heading level are established, notes whose incoming links
belong to that one unit appear after its final fragment. Shared, unreferenced or
conflicting notes keep their position. Printed labels and return links survive
this placement; export does not repair ambiguous source relationships. Existing
snapshots without the extension keep their previous placement.

The export dialog supports translated-edition title, subtitle, authors,
translators, editors, other contributor names and MARC roles, description,
subjects, publisher, publication date, rights, identifiers, series and volume.
Project target language is authoritative, for the writing direction too.
Passages left in another language keep theirs. Source edition publication metadata
and contributor credits remain immutable evidence; they are not silently
attributed to the translated edition. Source authors remain defaults. Without
an edition title, the translation of the title is taken from the opening heading,
if the source opens with its title, or from a translated `<title>`. A book that
opens with a chapter keeps the source title.
HTML receives escaped head metadata; EPUB receives the same normalised metadata
through the semantic provider. Body text, structural IDs and note links are
preserved. EPUB keeps meaningful body siblings outside the main wrapper,
including source endnotes.

The internal export request binds the original source metadata, provenance and
resource manifest with canonical-JSON SHA-256 digests (plus the resource count),
rather than duplicating those records in size-limited publication metadata. The
full records remain in the immutable source plan and are verified during
rehydration. Resources needed for rendering still travel as the separately
validated resource manifest; replacing a cover does not change the digest of the
original manifest. Only publication fields enter the metadata projection, and
internal witnesses are not written into the EPUB. Metadata size limits are the
same for all formats.

DOCX maps author, title and language to native document properties and keeps
contributor roles and edition fields in custom properties. Repeated DC values
are joined for Word's scalar properties, so Pandoc does not silently drop
subjects or multiple translators.

Semantic DOCX and PDF exports use a monochrome A4 reading layout with serif
type, 25 mm margins and page numbers. DOCX uses the immutable Document
Processor reference template, which that add-on's individual and project exports
also use. `scripts/build_document_reference.py` rebuilds it with Pandoc and
python-docx; runtime export never writes into the installed package. Source
illustrations keep their colours.

When the leading source H1 matches the edition title after normalising Unicode,
whitespace, case and terminal punctuation, DOCX removes only Pandoc's redundant
generated title and author block. The original H1, source prose, bookmarks,
notes and document properties remain. An unrelated chapter heading or a matching
title later in the text does not trigger removal. Concatenated Document
Processor exports similarly keep an existing source title and its heading
hierarchy.

H1 starts a new page. **Start H2 headings on a new page** is an optional DOCX
and PDF export setting, off by default. Enable it when H2 represents chapters,
letters or a preface; leave it off for ordinary subsections. It changes only the
export projection, not stored heading levels or source page boundaries. Empty
leading Word bookmark paragraphs cannot manufacture a blank title page.

PDF is a searchable reading edition rendered in Document Processor's locked
runtime, with heading bookmarks and clickable references. Notes keep their
semantic position as linked endnotes; they are not laid out as Word footnotes.
The renderer receives only exact owned or embedded raster image bytes in an
in-memory resource archive, cannot fetch source URLs, and runs with a bounded
timeout. Missing image resources or missing text fail the export. PDF metadata includes title,
authors, description and language; full edition metadata remains available in
HTML, EPUB and DOCX properties. The historical segment-engine export path keeps
its existing formats and behaviour.

The export dialog can suggest missing title, subtitle, author names, description
and subjects with a selected, configured model. A bounded source packet contains
whitelisted metadata, selected source excerpts and verified translated headings.
The strict response schema permits empty values when evidence is insufficient.
Suggestions fill only blank fields, preserve credits and publication facts, and
remain an unsaved proposal for review in the dialog. No model is called merely
by opening export, and manual editing remains available without a ready model.
MCP exposes the same packet through
`carlina_translator_export_metadata_prepare`, so the calling executor authors
the suggestions itself, then saves the merged metadata with the existing
versioned update tool. Preparation and managed generation do not persist
metadata.

Owner MCP creation accepts `settings.export_metadata`; the optional
`include_export_metadata` read exposes defaults and their version.
`carlina_translator_export_metadata_update` replaces the complete override set
with optimistic version checking and identical-retry recognition. Active work
blocks changed defaults. Each admitted export freezes its effective metadata in
its request fingerprint, so queue payload drift cannot alter the edition. UI
dialog choices apply to that export. `include_output` continues to expose the
raw verified target projection, not the packaged edition.

Owner-key MCP supports document packaging through `carlina_translator_export`
(`project_id`; `format`, one of `epub`, `docx`, `html` or `pdf`; and a nonblank
`idempotency_key` of at most 128 characters). It freezes saved metadata, cover,
source-plan and semantic-provider witnesses through the existing export
operation and queue; there is no model call or separate translation execution.
Admission keeps the project's single-flight fence. Retry uncertain submissions
with the same key and payload; changed requests conflict rather than replace an
earlier export. The optional strict boolean `start_h2_on_new_page` is valid when
true only for DOCX and PDF. It is frozen in the operation fingerprint when
enabled; omitted or false preserves legacy request identity. The browser sends
the same option in its export request. Document Processor accepts it on
individual and project export routes as the query value `true`, `false`, `1` or
`0`.

`carlina_translator_export_get` polls the exact `project_id` and `operation_id`,
even after later project work. The `translator-mcp-export-v1` projection exposes
safe status and returns `ready: false` while queue delivery is pending. Once
ready, it includes filename, media type, byte length and the creation SHA-256
witness. Metadata reads contain no bytes. Set `include_content: true` for base64
chunks using byte `offset` and `limit` (1–65,536, default 65,536); follow
`next_offset` until `eof`. `expected_sha256` pins the witness across requests.
Verify chunk checksums and the assembled file's total length and SHA-256 before
declaring a successful download. Reads check regular-file identity, size and
stability; the stored digest is a creation witness, not a fresh whole-file hash
on every chunk. Chunking imposes no whole-file size cap.

Both tools require `mcp.translator` and resolve the owner before operation or
artefact lookup. Retrieval checks the exact operation's queue result and opens
its artefact only inside its own export directory, rejecting symlinks and paths
outside that directory. It fails closed on platforms without the required
no-follow directory-descriptor primitives. Responses contain no server paths or
raw worker exceptions. These MCP tools are source capabilities; activation on an
existing managed service requires a release and connector rediscovery.

Owners may upload a JPEG or PNG cover in the dialog, or import one through
`carlina_translator_cover_import` from the caller's authorised local roots. Only
owner-scoped upload paths are accepted. Inputs are bounded to 10 MiB and 25
megapixels; image metadata is stripped, and a JPEG up to 1600 by 2400 pixels and
700 KiB is pinned by SHA-256. Workers verify the canonical bytes again. The
replacement preserves source evidence and fails on ambiguous cover markup; an
empty override keeps the original cover. Carlina does not fetch remote URLs for
covers.

EPUB exports also offer a physical source PDF page or a static generated cover.
Both use the Document Processor packager. Generated covers use the translated
edition's book details, including translators. The PDF choice uses the source
page's original language and can show a model-suggested physical page. The
per-export choice does not overwrite saved uploaded covers. MCP clients use
`epub_cover_mode=generated` or `epub_cover_mode=pdf_page` with
`epub_cover_page` counted from 1. These options participate in the immutable
request fingerprint; changed retries cannot replace an admitted export.

Translator and asynchronous Document Processor exports prepare an authenticated,
same-origin blob before offering an explicit user-clicked download link. Links
remain available after completion and are revoked when replaced or unmounted.
Job completion, artefact preparation and a browser's local save are distinct.
Word uses one continuous native footnote sequence, keeping the visible
translator attribution. Repeated references to one source note use a bookmarked
`NOTEREF` field rather than duplicate note bodies. Adjacent references are
comma-separated. DOCX removes explicit presentation-marker spans only; an
unmarked leading date, quantity or citation remains part of the note body.

## Accountless review and sharing

Status: **digest-only Viewer and Reviewer grants are implemented.**

The older plaintext project `share_token` remains a deprecated compatibility
read path for existing links. New links are created and managed only through the
capability-grant workflow below; the workspace never displays or reuses the
legacy token.

The replacement is a set of independently revocable project share grants. Each
grant has a public ID, an installation-keyed token digest, an owner-supplied
label, a role, creation and optional expiry times, last-used metadata, and a
revocation state. The raw secret is shown only when the link is created. After
initial redemption it must be removed from ordinary API URLs, referrers, browser
history, diagnostics and stored rows. Every write is attributed to the grant ID,
never to an invented user account or to the raw token.

A browser share URL carries the high-entropy raw secret in its fragment, never
in its query string. The workspace redeems it once through a rate-limited route
for a short-lived HttpOnly, SameSite capability session, and immediately
replaces the fragment-bearing history entry. Ordinary requests then use that
session rather than replaying the secret. State-changing requests keep
Carlina's origin and CSRF checks. A non-browser governed HTTP client presents
the secret in a dedicated authorisation header and receives the same role and
scope checks. Neither route turns a project share grant into an owner-scoped
MCP key.

Standalone review pages load the host's current theme and CSRF fetch helper.
Redemption and session restoration send the host `X-CSRF-Token`; cookie-based
reviewer mutations also send the session's `X-Translator-CSRF`. Neither layer
is exempted. The sharing dialog uses the shared theme's defined button colours,
and supports both click and Enter submission.

The first roles are deliberately narrow:

- **Viewer** can read the bounded source and target workspace, active glossary,
  research conclusions and active reader annotations, but not unapproved
  terminology or annotation proposals, private provider settings, prompts,
  metrics, receipts or dormant evidence; and
- **Reviewer** adds version-fenced target corrections, note authoring, editing
  and retirement, glossary proposals, review decisions and durable
  retranslation requests.

A reviewer link does not change project settings or source structure, manage
shares, build exports, or start billable model or research work. It may request
a new run with a scope and rationale; the owner decides whether to execute it.
Future model-spend authority, if needed, is a separate explicit capability and
is never implied by `Reviewer`. Owner and token-authenticated writes use the
same validation, idempotency, optimistic concurrency, audit and active-operation
fences.

## Document-native review and model access

Status: **implemented for bounded reads and the initial editorial mutation
surface.**

A governed model client can work on a retained partial or complete translation
without screen-scraping the workspace. One principal-scoped review service,
reached through owner-key Translator MCP or through owner or Reviewer HTTP,
provides bounded contracts to:

- fetch the outline or exact blocks by stable block IDs, document-order range,
  or human-facing paragraph or heading reference;
- search source text, active target text, glossary terms, reader annotations and
  selected research dossiers, with bounded preceding and following block
  context;
- return safe source and target editor projections, block role and heading path,
  active target version, active notes, applicable glossary entries, review
  state, and concise provenance, without exposing internal hashes, locators,
  receipts or dormant model packets;
- append a version-fenced target correction, add, edit, re-anchor or retire a
  note, propose a glossary change, or create a scoped retranslation request; and
- paginate and enforce block, byte and token ceilings rather than returning an
  unbounded private document by accident.

The first search contract is deterministic Unicode-normalised literal and phrase
search with explicit field and block-role filters, stable document-order
results, match spans, a cursor, and caller-selected before and after block
counts within a server ceiling. A request producing more than 10,000 literal
matches fails as too broad instead of allocating an unbounded result set. It
does not depend on embeddings and does not pretend fuzzy or semantic similarity
is an exact textual hit. Semantic retrieval may later be an explicitly different
mode with its own evidence and limits.

Outline and exact fetch select and paginate the requested page before loading
its note, review, glossary or research projections. Document-wide annotation
search may inspect every block, but calls the scholarly note and review boundary
in chunks of at most 512 verified block IDs. This keeps a 725-block book inside
the same bounded service contract instead of weakening the downstream scope
guard.

A fetch result is also held to 1 MiB of JSON. A page that would exceed it, for
example merged blocks showing long earlier translations, is shortened from its
end, and `pagination.next_cursor` resumes at the first block left out, so
following the cursor still reads every block. Only a single block that alone
exceeds the bound fails with `review-result-too-large`. An explanation packet
has no cursor, so it takes at most 50 block IDs and fails with
`review-result-too-large` rather than explain fewer blocks than it was asked
for.

Read, annotation, target-edit, glossary-proposal, review-decision and
run-request authority are separate scopes. All mutations require an idempotency
key plus the expected target, note or glossary version, and fail with the latest
safe projection on conflict. No review tool may mutate the immutable source plan
or silently activate a model-generated glossary lock.

Finished projects remain editable. Exact review fetches expose each current
reader note's canonical ID, head `version`, complete body (up to 4,000
characters), safe formatted projection, anchor and public citations. These are
the same note identities and versions used by the mutation tools; the older flat
`anchor_text` and `author_type` fields remain reading aliases. Retired notes are
omitted and cannot be resurrected by immutable model-note fallbacks. Annotation
search uses the full current body and returns bounded excerpts. A body-only note
revision keeps its persisted target identity and checks it against the current
target; callers need not resubmit the anchor.

The owner-key MCP surface names the read tools
`carlina_translator_review_outline`, `carlina_translator_review_fetch`,
`carlina_translator_review_search` and `carlina_translator_review_explain`.
Search defaults to literal Unicode NFKC and casefold matching; bounded regex
mode accepts only explicit flags and has both per-value and whole-document time
limits. Review projections expose physical source page numbers where the
immutable snapshot contains PDF page markers, and
`carlina_translator_review_source_pages` renders up to four resolved source
pages through Document Processor's existing bounded image path.
`carlina_translator_review_fetch` with `view="target_only"` returns targets,
reader notes and review state without source text, source-derived heading paths,
glossary or alignment, so the source does not steer the target-alone reading
recorded as `target_reading` coverage. It rejects `include_research` and
`include_alignment`, and its cursors do not carry over to the bilingual view.

`carlina_translator_qa_diagnostics` runs a deterministic, read-only QA pass over
active targets. It reports structural evidence, citation-key changes, repeated
punctuation, script-aware length anomalies, glossary divergence, joined or split
tokens, source-language leakage and optional Enchant or Hunspell spelling
advice. Findings are paginated, revision-bound, severity-capped and explicitly
separate from target validity and human review decisions. Per-block results are
cached by source plan, active target version, enabled rules, dictionary
capability and glossary fingerprint. Glossary source forms are indexed before
block scanning, so ordinary terminology QA scales with plausible local
candidates rather than every document term. Accepted contextual target variants
remain subordinate to the preferred glossary rendering and may be edited by the
owner.

Ruleset `translator-qa-rules-v2` adds three source-against-target checks, all
evidence for review and none a verdict:

- `number-mismatch` (category `content`) compares the numbers in each block
  after normalising digit scripts, grouping and decimal separators and leading
  zeros, ignoring URLs, DOIs and citation keys. A separator followed by three
  digits continues a value only when the value began with one to three digits,
  so `2019 250` is a year and a count; a value joined by an ordinary space is
  read as two numbers when only that reading occurs on the other side. A number
  on one side only is advisory; when both sides have unmatched numbers (a
  changed value) the findings are warnings. A missing source number of one or
  two digits up to 12 is marked `possibly_spelled_out`, and a four-digit year
  matched by its last two digits on the other side (`1990s` as `90.`) is
  advisory and marked `possibly_shortened`. Reordering, such as US to German
  date order, produces no finding.
- `pairing-mismatch` (category `punctuation`) reports a bracket left open in the
  target or closed by a different kind of bracket (warnings) or closed without
  an opener (advisory), only where the source block is itself balanced, and an
  odd number of double quotation marks where the source has an even number.
- `alignment-coverage` (category `length`) compares each sentence-alignment group
  with the median ratio of the other groups in its block and reports a group
  under 60% of it, so one sentence dropped inside a paragraph shows even when
  the block's overall length ratio looks normal. Groups under 40 source
  characters are not judged and groups under 12 do not serve as the reference
  (16 and 5 where the source block is at least a quarter Chinese or Japanese).
  Blocks with fewer than two groups are skipped; a block whose every group is
  compressed is left to `abnormal-length-ratio`. `summary.alignment_coverage`
  states whether alignment was `checked`, `unavailable` (alignment could not be
  rehydrated, other checks still ran; `summary.alignment_coverage_error` names
  the integrity code and the dialog says the comparison did not run) or
  `disabled` (the `length` category was not requested).

Ruleset `translator-qa-rules-v3` adds the advisory `style` category:

- `typography-straight-quotes` once per block with straight double quotation
  marks in the target when the source block has none, for target languages whose
  running text uses typographic quotes (most European languages; not CJK);
- `typography-french-spacing` in French targets for `; : ! ?` without a no-break
  space before them (none, or an ordinary space) and for guillemets without
  no-break spaces inside, skipping times such as `10:30` and `://` in URLs; and
- `owner-pattern` for each match of the owner's house-style patterns
  (`qa_patterns` in project settings: at most 30 `{pattern, message,
  ignore_case}` items, a pattern of up to 200 characters in `regex` syntax that
  must not match the empty string, a message of up to 200). Patterns are
  validated when saved through settings or MCP creation, evaluated with a 50 ms
  time limit per block, and report at most three matches per pattern per block.
  The workspace settings dialog edits them under House style checks.

Style findings are capped at twelve per block. The pattern list's fingerprint
and the target language are part of the per-block cache key. Bumping the ruleset
changes finding identities, so dismissals recorded under v2 lapse.

None of the checks compares negation, modality or meaning.

## Translator's report and review sample

`carlina_translator_report` (read-only) assembles what a run hands back:
untranslated blocks, open flags by kind with block references, unverified and
coined glossary renderings with the counts by verification, review coverage by
kind (complete, partial, missing blocks), the QA summary with
`dismissed_total`, and a consistency section that groups open terminology
findings by glossary concept with the divergent blocks, worst first. Names and
terms outside the glossary are not compared. Every list is capped at 100 items
(20 block references per term) and says when it was cut short.

`carlina_translator_review_sample` draws a reproducible, risk-weighted sample of
translated blocks not yet completely covered for `bilingual` or
`target_reading`. Each block weighs 1 plus 3, 2 and 0.5 per open integrity,
warning and advisory QA finding (spelling excluded), 2 per open flag, and 1
each for a heading, digits in the source and more than 1,200 source characters.
Selection is weighted sampling without replacement (Efraimidis and Spirakis)
with each block's key derived from a SHA-256 of the seed, block and target
version, so the same seed over the same targets yields the same sample and an
edited block is re-drawn. The response carries a `sample_id` and a
`coverage_comment` naming it; the sample itself is not stored. The reviewer
records coverage only for blocks actually read, quoting that comment, so
coverage states which sample it came from.

A finding can be dismissed as a `false_positive` or as `intended`, with a
reason of up to 500 characters, through `carlina_translator_qa_disposition_set`
or the QA dialog; `reopen` withdraws the dismissal. Decisions are an encrypted,
append-only event log in `translation_qa_disposition`, fenced on
`expected_sequence` (0 for a finding never decided) and checked against a fresh
scan of the block, so only a finding that exists on the current target can be
decided. Finding ids hash the ruleset, plan, block, target version, code, spans
and evidence: when the target or the ruleset changes, a recurring problem gets a
new id and shows again, and the old decision simply lapses. QA lists open
findings by default; `dispositions` selects `dismissed` or `all`, matching
findings carry their `disposition`, and `summary.dismissed_total` counts
dismissed findings in the scan, so a clean run says how much was set aside.

## Translator flags

Flags hold what a translator or reviewer knows but the text does not show: an
`assumption` (a reading the text does not settle), a `source_defect`, an
`unverified` name, date or quotation, a deliberate `departure` and a point to
`revisit`. Each flag is anchored to one block, records the active target version
when opened, and carries a body of up to 1,000 characters and an optional
source or target excerpt of up to 300. Its origin is `agent` (MCP), `human` (the
workspace) or `translation`. Flags are an encrypted, append-only event log in
`translation_review_flag_event`: `open` is always sequence 1, then `resolve` or
`dismiss` (each with a note) and `reopen`, each fenced on the flag's current
`sequence`. The tools are `carlina_translator_flag_create`,
`carlina_translator_flag_update` and `carlina_translator_flag_list` (open flags
in document order by default, filterable by state, kind and block, with counts).
Bilingual `review_fetch` shows a block's open flags; the target-only view omits
them, since they can quote the source. The workspace lists flags in a dialog,
shows a count on each flagged block, and lets owners and reviewers add, resolve,
dismiss and reopen them. Flags never enter exported text.

The translating model can raise flags itself. Operations frozen from now on carry
`response_flags_contract = "translator-response-flags-v1"`, which the packet
builder copies into the writable payload as `response_flags`. That one switch
works with every compact writable contract (block and aligned-sentence modes,
any annotation profile). The schema and strict-text grammar give each result a
`flags` array of at most two `{kind, body, excerpt}` items (body up to 600
characters, excerpt up to 200 or empty). The instruction asks for flags only for
doubts a reviewer must settle, never inside `content` or notes. The array is
required in the schema, which strict providers need, but a result that omits it
simply has no flags; a malformed array rejects the result at the model-output
boundary like any other contract error. Normalisation validates the flags and
then drops them; they are not part of a target candidate. On activation, inside
the same transaction that makes the window current,
`finalize_staged_window_attempt` re-reads the retained response and opens each
flag with origin `translation`, the project owner as actor and a key derived
from the attempt and result position. A replayed activation is therefore
idempotent, and a window that never activates leaves no flags. Operations frozen
before this contract keep their exact historical packets and response shape.

`carlina_translator_target_update` accepts one block candidate, the expected
active target version and a required idempotency key. Its encrypted,
actor-scoped receipt binds the canonical request and retains the original safe
block projection, so an exact retry returns the same result even after a later
edit, while different reuse fails closed. The MCP tool also requires `reason`,
`{"defect", "note"}`: the defect the change removes (`meaning`, `omission`,
`addition`, `language`, `terminology`, `consistency`, `brief`, `misreading` or
`formatting`) and one line on what was wrong. The reason is stored encrypted in
`translation_target_edit_reason` beside the new revision, so revision hashes are
unchanged. It joins the receipt's canonical request, and review projections show
it as `target.provenance.edit_reason`. Owner edits in the workspace may omit it.
A freshly started external client must accept the current tool catalogue. Target
editing and source-plan correction take the same active-plan pointer lock: the
edit is either visible to the correction's target carry-forward or fails as
stale, never reporting success for a newly superseded plan.

Manual target edits keep verified provider sentence boundaries and split and
merge groups when text changes remain inside the existing sentences and leave
sentence delimiters unchanged. New spans and memberships belong to the new
target revision; their origin is `carried_forward` and they still require
review. Boundary-changing edits use the labelled automatic fallback, which stays
labelled as fallback through subsequent edits. Oversized or expensive text
comparisons also use fallback: input length, cumulative matcher work and span
mapping are bounded before a pairing is kept. The owner-only MCP option
`restore_parent_alignment=true` explicitly recovers the immediate parent
target's pairing, which is useful for edits saved by older versions. Recovery
requires exactly one verified parent alignment and a safe text rebase; missing,
ambiguous, corrupt or unsafe evidence is rejected atomically. The option is
included in the edit's idempotency identity. It does not restore old wording or
approve the translation, and does not alter source-plan correction behaviour.

A `whole_block` reader-note anchor is represented publicly by `text: null` and
`occurrence_index: null`; source and target anchors require non-empty bounded
text plus a non-negative occurrence index. Browser and service validation must
branch on the anchor kind rather than rejecting the null whole-block witness.

An explanation request is read-only. Carlina does not retain or expose private
model chain-of-thought: a model answers from the visible source and target,
glossary, annotation, dossier and concise operation provenance. If those records
do not contain the original reason for a wording choice, the answer must
identify its explanation as a reconstruction rather than inventing historical
intent. Adding a note or changing the translation is a separate explicit
mutation requested by the user.

The required acceptance scenario is intentionally mundane and now covered: a
model searches heading blocks for a retained Hebrew letter, fetches the relevant
source and target range and nearby context, and can explain the section marker
from the visible record. After a separate explicit request, the owner-scoped
note tool adds a versioned reader note without requiring a full export, database
access or visual-page traversal.

## Scoped retranslation and context refresh

The current workspace and review service freeze one or more exact block IDs, or
an inclusive document-order range resolved against the active source plan. A
retranslation request carries an operation-only custom prompt, an annotation
profile, and one of three research choices: reuse an exact saved dossier, run
fresh whole-document research, or await a new externally supplied dossier.
Selection-scoped external research is first recorded as a scoped dossier, so its
evidence remains reviewable instead of disappearing inside one model call.

These choices create a new operation and context revision. They never mutate
project defaults, an in-flight baseline or an already prepared window. Only the
selected targets may advance; every predecessor revision and unselected active
target remains protected. Relevant notes are carried over only after anchor
revalidation; otherwise they remain visible as `needs_review`. An accountless
reviewer may create this request, but only the owner, or an agent of the owner,
carries it out.

The workspace starts a request with the project's model. Where no model is
chosen, it records the request and shows a message for the owner's agent.
`carlina_translator_get` lists the requests that can start now under
`retranslation_requests`, and `carlina_translator_start` carries one out in
passive mode with its `retranslation_request_id`. An agent brings its own
research, so a request that reuses no dossier first needs one for its blocks
(`carlina_translator_research_dossier_submit`, then
`research_dossier_revision_id`). Both ways read the request through
`retranslation.py`. Its run has a key of its own, so the ordinary start goes on
with the rest of the book. After a failed or partial run the same request can
start again. A stopped run closes its request, and the owner can close one that is
not wanted any more (`POST …/retranslation-requests/<id>/close`).

## Translation memory

### Context retention and aligned segment advice

New runs freeze `translation-context-v2`. Passive projects default to
`translation_context_mode: self_contained`: each batch can include at most three
complete aligned source and target groups from the preceding relevant prose
block, within 6,000 UTF-8 bytes. Headings, navigation and accessibility text do
not replace the preceding passage. A group is never cut to meet the limit.

Choose `retained` when the same conversation already contains the preceding
translation. Its packets omit the continuity excerpt and keep a small
source-plan and block lookup instead. After compaction or transfer to another
translator, `carlina_translator_context_get(project_id, before_block_id,
source_plan_id, max_segments=3)` retrieves that bounded excerpt without changing
the project or an issued packet. The getter checks ownership, current source
plan and block identity and is safe during active work.

`carlina_translator_start(context_mode=...)` overrides the saved policy for one
passive run. `carlina_translator_configure_batches(context_mode=...)` saves it at
an idle boundary using the existing settings-version fence. Managed calls always
use self-contained context because each model call starts afresh. A changed
effective policy starts a new operation; identical idle retries remain
idempotent. Historical frozen runs keep their original contract and bytes.

V2 reuse advice matches source sentences and returns their complete verified
alignment groups, including merged many-source and many-target groups. Query
occurrences point to deduplicated matches. Exact and character-trigram lexical
matches are labelled separately; a lexical score does not establish semantic
equivalence. Limits remain 32 source queries, 64 candidate blocks, two matches
per query, six distinct groups and 8,000 UTF-8 bytes. Continuity and reuse advice
are optional during admission, so repeated context cannot displace writable
source merely to preserve a suggestion.

When a managed run explicitly pins an existing semantic-memory generation, v2
queries natural source sentences rather than a JSON representation of a whole
window. It uses at most six distinct queries, two results per query, six unique
complete memory groups and 8,000 UTF-8 bytes. Query and memory witnesses are
frozen and checked during replay. This does not create or activate memory
automatically, and does not introduce semantic retrieval into passive packets.

### Historical context contracts

Exact repeated source text is handled before semantic memory. Historical windows
receive compact active target precedents for the same source string after
Unicode and whitespace normalisation, plus same-window repetition markers. This
path is embedding-independent and deliberately advisory: it promotes
consistency without preventing a contextually justified variant or rewriting
earlier targets behind the owner's back.

`translation-context-v1` runs also supply bounded sentence precedents in
managed and passive packets. Matches after NFC, casefold and whitespace
normalisation preserve punctuation for exact matching; approximate candidates
use character-trigram Dice similarity of at least 0.85. This is wording
similarity, not semantic equivalence. Context and negation still require model
judgement. Matching consults current, verified target and alignment pairs, never
untranslated candidates or stale target revisions. One source sentence may map
to several target segments; many-source groups are excluded because their
individual translations cannot be attributed safely. At most 32 query sentences,
64 candidate blocks, two matches per query, six matches total and 8,000 UTF-8
bytes enter this advisory slot. Notes with identical labels or wording keep
separate occurrence identities. Ordinary edits are visible on the next packet
without re-embedding; prepared packets keep their original evidence and
dependency fences.

Note relationship parsing is reused for the exact immutable plan object during
one planning or packet-assembly call, including its nested fit probes. The scope
ends on return or failure; mutable target evidence keeps its normal current-state
checks. Preparation performance and model latency are separate measurements;
fallback token estimates do not establish provider accuracy or semantic
retrieval quality.

The same frozen context policy bundles explicitly linked source-note blocks with
the passage that cites them when the complete bundle fits admission. Each
selected note is writable once, and exports keep original document order. A note
outside the requested scope is never made writable implicitly. Oversized bundles
use bounded source and active-target context in both directions and translate
the note separately. References resolve from canonical source IDs, including
EPUB's unique member-scoped rewrite, never from visible markers or text
similarity. Ambiguous PDF symbolic references remain visibly unlinked, with all
note bodies preserved. Retained runs without the new marker keep their original
packet and planning policy.

New runs freeze `foreign_language_policy: preserve-passages-v2`. Retained configs
without this marker keep the original v1 instruction bytes. Both policies keep
foreign passages in their original language, including passages inside notes.
The v2 policy distinguishes originals already in the target language from
passages in a third language:

- Use an existing target-language original instead of back-translating its gloss.
  A reading edition renders a redundant inline original and gloss pair once,
  regardless of order or punctuation. Diplomatic and bilingual editions keep
  their explicit editorial policy. Meaningful differences, commentary and
  wordplay survive.
- Keep a third-language passage in place and translate it directly in a
  translator's note when no author-supplied translation exists and the annotation
  profile permits notes. No separate request is needed; `none` still forbids
  notes.
- When an author-supplied translated note exists, translate its quotation
  directly from the foreign original, keeping the note's identity and added
  commentary. Identify meaningful discrepancies instead of silently correcting
  the author. Inline third-language glosses likewise use the original as their
  translation source. Do not add a duplicate translated note.

Linked notes are checked before deciding a translation is absent. Required
blocks, protected literals, references and alignment anchors remain mandatory.
This is model and editorial guidance, not permission for a deterministic
deduplication pass or for deleting source notes. Unavailable originals cannot be
presented as verified.

The current block path can retrieve context from one pre-existing active vector
generation for the exact owner, project, source plan and embedding projection.
That capability is not yet an end-to-end memory product:

- normal translation does not derive eligible entries from approved targets;
- it does not build, verify or activate a replacement generation;
- retrieval has no accepted semantic-similarity threshold;
- it is not cross-document translation memory; and
- a missing or unusable generation normally degrades to no memory context
  without a useful workspace status.

Therefore Carlina must not claim that previous translations are automatically
embedded and reused with high confidence. That becomes true only after the
approved-entry lifecycle, explicit similarity policy, scope, and visible ready or
degraded state pass the rollout gate.

## Failure, retry, and continuation

A provider or normalisation failure receives one witnessed same-operation retry.
Exhausting that budget produces an explicit partial result while keeping all
previously activated windows. A later operation freezes and verifies those
active pairs, plans only pending blocks, and protects subsequent human edits. The
owner may instead explicitly retranslate selected active blocks. The attempt
freezes their exact predecessor revisions, and finalisation accepts only the
complete predecessor state or the complete new attempt state. A mixed window,
intervening edit, stale pointer or partial activation still fails closed.

Unknown provider outcomes, stale operation or source fences, cancellation races
and staging failures are not replayed as ordinary model retries. Normalisation
events keep the exact safe `BlockContractError` code and bounded, source-free
target-validation finding codes. Strict-text output may contain one
otherwise-empty Markdown JSON fence. Prose wrappers, multiple objects, malformed
JSON, a response for the wrong frozen writable version, wrong historical
lineage, unknown or duplicated local references, altered fixed literals and
invalid target structure still fail closed. A malformed response can pause
progress; it cannot corrupt source lineage, erase completed work, or be silently
accepted.

The compact v3 and v4 normaliser also tolerates one narrow strict-text echo: a
result may repeat the input-only semantic `role` only when it exactly equals the
source-owned role for that numbered block. The host discards it before candidate
normalisation, so no model-authored metadata survives. A changed role, any other
extra field, or any formatting or reference drift still fails closed. This keeps
a semantically and structurally valid translation from being discarded over
redundant source metadata, without weakening provenance.

Cancellation is cooperative and durable. A queued operation can stop
immediately; a running operation records `cancel_requested`, prevents later
work from being dispatched, and becomes terminal only at a safe worker
boundary. A provider request already in flight may therefore finish or time out
before the UI reports `cancelled`. The cancellation fence wins any late
finalisation race, so late work cannot turn the operation into a successful
completion or activate another window after the owner's stop request. The
workspace keeps cancellation visibly active and blocks conflicting settings or
new work until that terminal state is durable.

The stop route signals the managed task queue before attempting the durable
operation transition. This lets an in-process worker observe cancellation even
when SQLite is temporarily locked by finalisation. If that durable write loses
the lock race after the queue accepted the signal, the route reports the
accepted cooperative stop, and the worker persists terminal state at its next
safe boundary. Finalisation checks that boundary before dependency material,
between blocks, and before every active-pointer change; its nested transaction
rolls back any span and alignment work created after the last boundary.

Within one worker invocation, the conductor keeps a value-only verified
evidence witness for the immutable source plan and exact baseline research slot.
Discovery, retry persistence, dispatch, recovery and finalisation can reuse
that witness. Attempt receipts and transcripts, active continuity and memory
pointers, operation, cancellation and lease claims, and post-response fences
still read current database state. A worker restart has no witness and therefore
performs full durable rehydration again.

Source-plan correction uses the same principle at a larger granularity:
predecessor pointers, revisions, translator notes and alignments are
batch-loaded; immutable
rehydration is memoised for that transaction; and all successor version-one
target and alignment pairs are sealed under one dependency lock and savepoint.
Each carried target still receives its own successor-bound revision, alignment,
pair receipt and correction reuse witness.

Across operations, an exact reuse receipt is durable and restart-safe. Reusing
it still rehydrates the original attempt, artefact and research graph and the
current operation scope. It is not a process cache and never transfers the
origin operation's queue, lease or mutable state.

Ordinary workspace reads batch-load and verify every active target and alignment
pair, plus the active target's complete parent lineage. Request-scoped
memoisation may reuse only already-verified immutable rows for the same source
plan. Dormant attempt history and superseded revisions remain durable evidence,
but scrolling does not re-audit all of it; those rows fail closed when recovery
or another consumer actually selects them. Pagination therefore changes the
rendered page without hiding an active-pair integrity failure or producing a
query-per-row walk.

## Regression anchors

The following behaviours require focused tests whenever their surfaces change:

- semantic source planning, marginalia exclusion, structure and protected
  literals;
- exact-token whole-document analysis and complete-block fallback;
- exact cross-operation analysis and research reuse, including secret-only key
  rotation, endpoint and scope-plan drift, ambiguity, tampering and restart;
- unconditional enabled preliminary research and frozen read-only tool identity;
- witnessed pre-dispatch argument correction with valid sibling-call
  continuation and successful-evidence accounting;
- exact worker loading for frozen research add-on roots and dependency closure;
- externally submitted research dossiers with exact scope, digest and
  provenance, explicit `external_unverified` conclusion labelling, separately
  scoped cited-source receipts, reviewable terminology and annotation
  proposals, and no mutation of an already-frozen operation;
- strict-text closed schemas; exact durable lineage for analysis and historical
  writable v1, v2 and v3 windows; and exact local block, reference and field
  cardinality for writable v4 windows, including deterministic restoration of
  complete outer wrappers, without exposing durable lineage in the writable or
  result transport;
- configurable token-aware translation batch targets plus a bounded
  semantic-block ceiling, provider-capacity clamping, required baseline
  retention, and output-aware whole-block packing;
- one-retry, partial and no-replay semantics, and crash and reclaim behaviour;
- queued and in-flight cancellation, late-result fencing, and visibly active
  `cancel_requested` state;
- active-pair freezing, human-edit protection, pending-only continuation, and
  exact selected-block or cross-page range retranslation with operation-only
  model, reasoning, prompt, annotation and research choices; predecessor-aware
  idempotency; and no mutation of unselected active targets;
- glossary append, approval and activation conflicts, plus bulk external
  proposal ingress that never promotes itself to a human lock;
- migration of the note boolean to None, Restrained and Study; multiple
  versioned reader annotations; explicit add, edit, re-anchor and retire
  behaviour; stale-anchor review; and equal preview and export rendering;
- digest-only viewer and reviewer grants, expiry, revocation and audit, redacted
  guest projections, version-fenced reviewer edits, and owner-only model-spend
  authority;
- bounded block and range reads and cross-surface search with before and after
  context, plus scoped model review mutations under separate read, edit and
  request scopes;
- side-by-side workspace routing, honest attention states, preview and export,
  including matching source and target typography, formatted inline
  presentation, one editing surface per semantic block regardless of
  transport-part count, quiet immutable literals, and a persisted attested
  semantic-fragment source; and
- memory generation ownership and similarity policy once implemented.

Where the source and tests disagree with this page, they are authoritative.

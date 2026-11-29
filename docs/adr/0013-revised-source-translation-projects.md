# ADR 0013: Revised-source translation projects

- Status: Proposed
- Date: 2026-11-29

## Context

A Translator project freezes its Document Processor snapshot at creation.
Corrections made later with `carlina_document_review_apply`, the repair tools
or the web editor never reach it. Today the only remedy is a new project,
started from nothing. This hurts most when a cheap model extracted the document
and a stronger model finds extraction errors while translating. It can see the
page (`carlina_translator_review_source_pages`) and fix the document, but its
project keeps the wrong text.

Facts that shape the design:

- **One immutable snapshot per project, by design.** Plan rows rehydrate HTML
  from `translation_project.source_snapshot`. Operations are stamped with
  `project.source_content_hash` (`operation_delivery.py:50`, `routes.py:1244`),
  and the export, start and workspace paths compare it with the plan. About
  fifteen fences depend on this. The documentation already says that a changed
  extraction permits a distinct project.
- **IDs change with the snapshot.** Block, slot, token and anchor IDs all change
  when the snapshot changes, including for untouched text: the planner
  namespace includes `snapshot.content_hash` (`block_planner.py:1621-1624`), and
  IDs embed absolute offsets and sibling-indexed locators.
- **Edits cannot be replayed; only snapshots can be compared.** Document
  Processor element IDs (`n000123`) are positional and absent from snapshot
  HTML. Its history keeps at most 32 inverse splices, and the web editor, crops
  and recovery write none.
- **Per-block state is scoped to a source plan** (about 40 tables), and much of
  it is attested:
  - glossary locks are bound to an approval that names the plan
    (`glossary_persistence.py:897-910`);
  - QA finding IDs hash the plan and the target version;
  - coverage, disposition and review decisions bind a target revision and an
    actor under HMAC receipts.
- **Plan hashes are unique per project** (`models.py:570-574`).
- **Merge and exclude already lose state.** They carry targets and alignments
  only. Glossary, reader notes, flags, translator notes and the shared-glossary
  binding stay on the old plan. This is a separate defect with its own fix.

## Options considered

1. **Successor plan inside the same project.** Every pin check would have to
   accept a lineage of snapshots. Operations, exports and workspace payloads
   would need restamping. An A→B→A source sequence collides with existing plans.
   Undo would have to restore project-wide rows. Attested records would have to
   be re-minted in place, claiming reviews and approvals that never happened.
   Rejected.
2. **Per-block source overlay over the pinned plan.** Every consumer of
   projections (packets, review, QA, alignment, glossary occurrences, bilingual
   export) would need to apply it, and plan and fingerprint hashes would stop
   describing the text. Rejected.
3. **A new project seeded from the old one.** Chosen.

## Decision

A translation is revised onto a corrected document by creating a new project
from the document's current snapshot and **seeding** it from the existing
project.

1. Document Processor remains the only place where source text is corrected.
2. The source project is never written to. It stays readable, exportable and
   usable. Undoing a revision means deleting the new project.
3. The new project has an ordinary single snapshot, so every existing pin,
   fence, idempotency key and export path applies unchanged. The new project ID
   in the planner namespace rules out plan-hash collisions.
4. Blocks are matched by content, never by ID.
5. **Translation work carries; attestations do not.** Targets, notes, flags and
   glossary entries are copied as new records. Provenance lives in the seed
   receipt, because target and flag rows have no citation column. Reviews,
   approvals, coverage, QA decisions and translation memory stay with the
   project they describe. Terminology locks are re-minted under the owner,
   as owner merges already do.
6. Changed blocks start untranslated. Afterwards `carlina_translator_start`
   (pending mode) translates exactly those blocks, and
   `carlina_translator_target_update` with `expected_active_version=0` can write
   one by hand.

## Design

### Matching

The seed compares the source project's active plan with the new plan
(`source_match.py`, contract `translator-source-match-v1`). Both plans must come
from the same base planner version, source language and language profile,
because otherwise identical text can be planned differently; the match refuses
with `source-match-incomparable`. Each block has:

- a **text key**: its translatable text and a structural skeleton. Adjacent text
  and entity slots form one run of decoded text, so `&mdash;` and `—` compare
  equal. Other slots and inline tokens appear by kind, disposition, policy and
  tag. Only blocks with equal text keys are carried.
- **detail**: literal and structural slot text, token attributes (parsed and
  canonicalised, so a re-serialisation is not a change) and excluded text inside
  the block, such as ruby readings. Targets render these from the source, so a
  difference is carried with the target and reported.
- **shape**: the role and the first slot's ancestor tag path, without sibling
  indices.
- **sentence anchors**, compared separately: when spans differ, the target
  carries and alignments are re-derived.

IDs, offsets and wire text are not part of any key.

Text keys are aligned patience-style. Keys unique on both sides anchor first
(longest increasing subsequence), and the remaining gaps fall back to an exact
longest-common-subsequence table of at most 250,000 cells. The whole alignment
spends at most 5,000,000 element visits and table cells, which ordinary books
never approach. Within what is left, blocks of similar text (character-bigram
Dice of at least 0.7, length ratio of at least 0.6) pair in order as revised,
comparing at most 2,500 pairs in one gap and 60,000 in one match. A block whose
text key is unique among the removed and inserted blocks is moved. A gap too
large to analyse, or beyond these budgets, is reported as restructured, never
paired by position.

| Result | Condition | Seeding |
|---|---|---|
| equal | equal text key and detail | carry |
| relabelled | equal text key; shape, literals, attributes or excluded text differ | carry; changes reported |
| moved | equal text key, outside the alignment | carry at the new position |
| revised | similar text, paired in a gap | untranslated; previous source and target kept |
| restructured | unpaired blocks whose joined text is similar, or a gap too large to analyse | untranslated; previous blocks kept |
| inserted, removed | one side only | new block untranslated; removed block reported |

Equal text keys fix the count and order of inline tokens and of every slot
outside a text run. That covers every slot a target references: literal-preserved
and structural-only slots and translatable attribute slots such as alt text. Carried
pairs therefore map those IDs by position. Anchor IDs map only when the spans are
equal.

### What carries

The steps run in this order:

1. **Owner merges and exclusions.** Matching compares the old project's base
   plan, before any correction, with the fresh plan. Each step is then replayed
   on the new plan through a factored, non-committing step function. The plan
   at each old step comes from iterating the recorded corrections, and each
   step's block map follows old IDs from the base plan to that step. A step
   replays only if every
   block it references matched, and if for a merge the new neighbour is the
   match of the old neighbour. Otherwise it is reported as not replayed. A
   replayed merge joins its parts' targets by the rule owner merges use: only
   when both parts carry and the first ends a sentence.
2. **Targets.** Parts are rewritten through the token and slot maps and
   re-validated against the new structure. Translator notes are copied with the annotation
   profile, which is inherited. Activation re-derives span sets, alignments
   (`needs_review`) and the reader notes that mirror target notes, as merge
   does today.
3. **Kept revised blocks.** `keep_previous_block_ids` lists source-project
   block IDs; typically these are blocks flagged `source_defect` that were
   translated from the page. Each one carries only if the new block has the
   same structure: inline tokens in kind, tag and order, and the same slots
   outside text runs (literal, structural and attribute) in kind and order, so
   the token and slot maps are exact. Otherwise the block is reported as
   `seed-keep-incompatible` and left untranslated.
4. **Reader notes.**
   - Notes that cite a legacy target note (`legacy-target-note-v1:<id>`) are
     not copied. Their state and edits are applied to the notes that activation
     created, by mapping the IDs.
   - Other notes on carried blocks are created in their current state with
     `system` authorship.
5. **Flags** are created with the owner actor, as `record_translation_flags`
   does. Open flags go on carried and kept blocks. On other revised blocks an
   open `source_defect` flag is created and then resolved with a note saying the
   source was revised.
6. **Glossary.** The seed uses the routine that owner merges use
   (`source_plan_carry.py`).
   - Each visible concept carries its current revision. Unlocked proposals
     keep their authorship.
   - Locked terms are locked again under the owner. A terminology decision
     does not depend on the corrected text, and the owner asked for the
     revision. Copying them as unlocked `system` proposals is not possible:
     the workspace treats any pending proposal not authored by `model` as
     corrupt (`block_workspace_api.py`) and can only lock `model` proposals.
     The seed runs in the planning worker, so the create call must capture the
     owner's authority for it. The seed report lists locked terms that no
     longer occur in the corrected document.
   - Pending reviewer glossary suggestions carry; dossier suggestions and
     resolved ones stay.
   - Concepts adopted from a shared glossary are not copied. The shared binding
     is written directly instead.
   - Occurrences are recomputed with the existing occurrence writer.
7. **Settings.** These are inherited unless the request overrides them: brief,
   models, unit mode, annotation profile, QA patterns and export metadata. The
   source's planner version and frozen planner settings (without the sentence
   manifest) are plumbed through `freeze_planning_checkpoint`, so the new plan
   is comparable. Today creation always uses `BLOCK_PLANNER_VERSION`.

**Not carried:** review coverage, QA dispositions, review decisions, approvals,
edit-reason history, retranslation requests, share grants, research dossiers,
analysis artefacts and translation memory. Memory is sealed per project, so the
new project starts empty and fills from newly approved alignments.

Evidence inheritance is phase 3. It lets the new project reuse the source's
brief and style guide instead of re-analysing the whole document. Until then
the seed report says that analysis was not inherited.

### Seeding operation

- **Request.** `carlina_translator_create` gains `seed_from_project_id` and
  `keep_previous_block_ids`, available only on the deferred planning path.
  Seeding requires the same owner, document, target language and block engine.
  The idempotency request includes the seed parameters plus the source's active
  plan ID and version. A seeded create never reuses an unseeded project, and
  seeding from a project that has moved on never returns a stale seed.
- **Placement.** Seeding is a stage of the planning job: after `plan_verified`,
  before `_finish` (`worker.py:1796-1820`). It calls internal primitives that do
  not refuse on the job's own operation. The public correction and
  shared-glossary entry points do.
- **Consistency.**
  1. At stage start the source must be idle (`seed-source-busy`). A digest is
     taken of its active plan ID and version, target pointers (as
     `numbering_sync._target_digest`), and note, flag and glossary heads.
  2. The whole seed is computed in memory.
  3. The writes happen in one short transaction, which first re-checks the
     digest (`seed-source-moved`).
  4. If measurements show that transaction holds the SQLite writer too long,
     writes move to chunked commits under an idempotent per-record ledger.
- **State.** `translation_project_seed` (migration `031_project_seed`) records:
  - state `pending`, `applied` or `failed`;
  - the source project, plan ID and hash, the upstream review revision and
    schema;
  - per-block results and the block map;
  - carried counts by kind, kept and incompatible blocks, replayed and dropped
    corrections, and locked terms that no longer occur;
  - the previous source projection and target of each revised or restructured
    block, as `ContentType`, so `previous` survives edits to or deletion of the
    source project;
  - an integrity receipt.

  It has no FK cascade to the source project.
- **Failure.** While a seed is `pending` or `failed`, `start` and target writes
  refuse. Recovery retries the seed stage from a clean point, because nothing
  is written until the final transaction. Continuing unseeded needs an explicit
  owner action. The source project gains no column and no write; `superseded_by`
  is derived from receipts.

### Drift signal

Document Processor exposes a read-only `get_document_revision(document_id)`,
which returns the status, the review revision (`None` until the extraction is
complete) and the `REVIEW_SCHEMA` ID without capturing resources. New snapshots
record both in provenance (allow-listed on both sides; unknown provenance keys
are already dropped). `carlina_translator_get` reports `source_sync`
(`translator-source-sync-state-v1`) on block-engine project reads:

- `current` or `changed`, with both revisions;
- `unknown` with a reason: `revision_not_recorded` (older snapshots),
  `review_schema_changed`, `revision_unsupported` (an older Document
  Processor), `source_plan_pending` or `operation_active`;
- `unavailable` with `document_unavailable` or `document_not_completed`.

The comparison loads and hashes up to 20 MB of output. Clients poll
`carlina_translator_get` for progress during runs, so it is skipped while an
operation is active, and job reads never make it. Provider errors read as
`unavailable`. Phase 2 adds `superseded_by` and `seeded_from`.

### Surfaces and guidance

- **MCP and HTTP:**
  - the create parameters;
  - the `get` fields;
  - `previous_translation` on revised and restructured blocks in the
    workspace and `review_fetch`, in the shape owner merges already use
    (`reason: "source_revised"`, plain-text source and target parts);
  - a paged `carlina_translator_seed_report`.

  Results keep one compact text block plus `structuredContent`; excerpts are
  trimmed only at the MCP layer.
- **Workspace:**
  - a banner when the source changed, with an *Update to corrected source*
    dialog (a new revision is created and the current one is kept);
  - job progress, then a summary with links;
  - a *Source revised* badge with the previous translation on affected blocks;
  - superseded projects grouped under their newest revision;
  - a source-page link on every block card.
- **Guidance** (server instructions and the Carlina skill): when a block looks
  wrong, check the page, correct the document with a minimal `review_apply`,
  translate from the page and flag `source_defect`. After the run, create the
  revised project with those blocks in `keep_previous_block_ids`, then start
  it.
- **Prompts.** Any packet prompt change, such as offering the previous target
  as context, goes behind a frozen per-execution policy marker.

## Phases

1. Document Processor revision API and provenance; drift signal; matcher with
   unit tests covering:
   - inserted, removed, revised, relabelled, moved and restructured blocks;
   - a deletion beside a correction;
   - duplicates and owner-merged blocks;
   - re-serialised links and images, entity spelling and changed sentence
     spans;
   - incomparable plans and large repetitive documents.
2. Seed stage, receipt and failure states. Carrying of targets, notes, flags
   and glossary. Keep-previous, correction replay, the create parameters, the
   seed report and `previous_translation`. Two matcher refinements belong here:
   - Flag relabelled pairs whose literals or excluded text changed. A changed
     foreign-language quotation or ruby reading can invalidate a target that
     glossed it, although the text key is equal.
   - Removing a span of excluded text, such as a running header left inside a
     paragraph, keeps its tokens in the old text key, so the block reads as
     revised with an identical projection. Treat such a pair as keepable
     rather than asking for a new translation.
3. Evidence inheritance for analysis and research.
4. Workspace UI and guidance.
5. Optional: report `source_defect` flags to the Document Processor issue
   ledger by physical page (`import_extraction_issues` exists).

## Consequences

- Fixed extraction errors reach translations without discarding work and
  without loosening any existing integrity fence.
- Each revision is a new project ID. Clients follow `superseded_by`; share
  grants must be granted again; old projects stay until the owner deletes them.
- Reviews, approvals, QA decisions and memory do not transfer. Carried work
  arrives as `needs_review`. That is the honest state for work checked
  against a different source revision. Terminology locks are the exception:
  they are the owner's decisions about terms, not about the corrected text.
- A revision adopts the document's whole current state. To leave an edit out,
  undo it in Document Processor first. During a run the translator corrects
  the document, translates from the page and flags, and revises the project
  afterwards.
- Out of scope: editing source text inside Translator, choosing individual
  edits, legacy segment-engine projects, synchronous HTTP creation and page
  images for non-PDF sources.
- The merge and exclude state loss is fixed separately, in
  `source_plan_carry.py` and the per-module copy routines it drives. The seed
  reuses them, and its block map comes from the matcher instead of a
  correction.

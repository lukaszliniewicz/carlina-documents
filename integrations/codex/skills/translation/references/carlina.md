# Using this skill inside Carlina

Read this when the translation runs through Carlina's Translator (MCP tools named
`carlina_translator_*`, work claimed in block windows). It maps the craft rules in this skill
onto what Carlina provides and, more importantly, onto what it does not.

How to operate Carlina (creating projects, claiming and submitting work, recovery, exports)
is in the `carlina-document-workflows` skill. Where that skill, a tool schema or a claimed
packet differs from anything here, they win: this file describes the workflow as it stood in
November 2026 and packets can carry an older frozen contract.

## 1. Who does what

| Craft step in this skill | In Carlina |
|---|---|
| Purpose, readers, quality level | Target language, annotation profile and the translation brief (register, variety, overt or covert, form of address, purpose, readers) are project settings. Everything else is yours to establish and record in a research dossier. |
| Orientation read, style analysis, term harvest | Managed mode: Carlina's pre-analysis and research. Passive mode: optional pre-analysis that you answer as leased work, and no research. **Otherwise nothing does this unless you do.** |
| Style sheet and standing decisions | Research dossier, pinned when the run starts. |
| Glossary | Project glossary: human-locked rows are binding; rows you propose are advice to later packets. |
| State across blocks | Packet context: preceding excerpt, exact and sentence precedents, linked notes, glossary selection. |
| Flags, assumptions, source defects | Translator flags, raised in the window result (`flags`) or with the flag tools. See section 4. |
| Completeness, numbers, names, meaning | Numbers, bracket and quotation pairing and (with aligned sentences) short sentence groups are checked by QA; names and meaning are not. See section 5. |
| Two review readings | Review tools plus coverage records (`target_reading`, `bilingual`). |

## 2. Before creation and before the first window (passive mode)

### At creation

Through MCP the settings are given when the project is created, so decide them before
calling create:

- **The brief** (`translation_brief`): `register`, `target_variety` (`en-GB`, `pt-BR`,
  `nl-BE`), `translation_type` (`overt`: readers know it is a translation and keep its
  references; `covert`: it should read as if written for them), `form_of_address` (`formal`,
  `informal`, `impersonal`; leave it out to follow the source), and short `purpose` and
  `readers`. The first four reach every packet as instructions; purpose and readers arrive
  as reference data only. Packets frozen before the brief existed carry none of it, and a
  field you leave out falls back to the default (neutral register, no variety). Anything the
  brief cannot express (spelling of names, quotation conventions, tense of narration, whose
  gender is marked how) belongs in the dossier.
- **House-style checks** (`qa_patterns`): up to 30 regular expressions that QA reports as
  advisory `style` findings on the target. Section 6 of the German, Japanese, Polish and
  Dutch language files has tested sets. Add one for each standing decision that a pattern
  can watch (the form of address not chosen, a banned spelling, a name's rejected form):
  drift between windows is what they catch. Later changes are made by the owner in the
  workspace settings.
- **The annotation profile is the notes policy.** `none` means no notes and no inline
  substitute for them; `restrained` allows at most one per block; `study` several. Decide it
  from the brief ("in the text or in a note: one policy").
- **A custom prompt is delivered to the translating model as reference data, not as an
  instruction.** Do not rely on it to enforce style or terminology. Terms belong in the
  glossary; decisions belong in the dossier and in your own execution.

### Before start

A passive run starts translating at block one with no document brief, no style guide and no
terminology unless you supply them. There are two ways to supply them, and a run takes one:

- **Pre-analysis** (`enable_pre_analysis`): before the first window Carlina leases you its
  analysis requests, one map per part of the document and, if there are several parts, one
  reduce. It builds a brief, style guide and entity register from your answers, and puts the
  terms into the working glossary. It saves orientation work on a long book, but
  it cannot carry standing decisions, and start rejects a dossier pin while it is on.
- **A pinned dossier**, prepared as below. Prefer it whenever you have read the document and
  settled decisions that every window must apply.

For a dossier, do the work of `long-documents.md`, section 1, with the review tools (outline,
search, fetch) before calling start:

1. Read enough of the whole document to state its genre, purpose, voice and the classes of
   problem it will produce.
2. Write the standing decisions down: form of address, register, tense of narration,
   handling of names, titles and quotations, spelling variant, transliteration, notes policy,
   how each class of problem is treated. Section 1 of each language file lists the decisions
   that language forces, and section 6 gives them as ready lines.
3. Harvest recurring terms and names and settle their equivalents.
4. Save 1 and 2 as a research dossier and pass its revision when starting, so that every
   window receives it. Put the standing decisions in `standing_decisions`: at most 40 lines
   of at most 400 characters, 8,000 in all. Every window receives that list in its own slot
   with an instruction to apply it, rather than as one more item in the research evidence.
   Write each line so that a worker who has read nothing else can apply it: the decision,
   not the reasoning. Conversation memory does not survive compaction or a change of worker,
   and a dossier that is saved but not pinned reaches no packet. Keep the payload you
   submitted: it is your copy if a window arrives without the slot.
5. Save 3 as glossary entries before the run, with `sense` to separate concepts, the source
   forms you observed, and in `notes` what a later window needs to use the term correctly:
   grammatical gender and citation form in a gendered target language, register, when an
   alternative applies. Set `kind` for names, titles of works, fixed formulae and strings
   kept untranslated, and `verification` whenever you know it: `verified` when you checked
   the rendering against a reference edition or authority, `unverified` when you could not,
   `coined` when no established rendering exists and the one given is yours.

With pre-analysis (managed, or passive answered by you) Carlina produces a document brief,
style guide and entity register. Treat them as hypotheses from a first read (see
`machine-output.md`, section 3) and correct them before they steer a whole book.

## 3. Working a window

**If the window was handed to you by another agent** (you are a subagent or one of several
workers), you hold a lease, not the project. Apply the packet's instructions, standing
decisions and glossary as given; raise a `revisit` flag for a decision that looks wrong
instead of translating around it; propose terms, but change no settings and no decisions.
Load section 2 of `SKILL.md` and the target-language file, not the whole skill.

**If you hand windows to other agents,** give each the execution id and tell it to load the
`translation` skill as above. Do not restate the standing decisions in your prompt: the
packet carries them verbatim, and a second version drifts.

- **Check which context slots actually arrived.** When a packet does not fit its budget,
  whole optional slots are dropped: memory first, then precedents, linked notes and the
  continuity excerpt. The source, the glossary, the standing decisions, the analysis and a
  pinned dossier are never dropped. The last two arrive as the part that concerns the
  window: entities that occur in its text, and the allusions, questions, note proposals and
  references recorded for its blocks. So give `source_block_ids` wherever you can when you
  write a dossier, and keep what every window must obey in `standing_decisions`. In passive
  mode a newly prepared window names what was dropped in
  `request.dispatch.translator_context_omitted_slots`; recover what you need through the
  review tools before translating (a dropped continuity excerpt with
  `carlina_translator_context_get`).
  Older packets carry no such list: read the packet, do not assume.
- **Re-anchor at every boundary.** In self-contained mode the packet carries a bounded
  preceding excerpt: read its source and target before the first sentence of the window. In
  retained mode, after compaction or a transfer, fetch the preceding aligned groups with
  `carlina_translator_context_get` before continuing. The first sentence of a window is
  where reference, tense and address go wrong.
- **Precedents and memory are proposals.** Exact repeats, sentence precedents and memory
  matches come with similarity scores and lexical flags (changed tokens, negation, modals,
  numbers). Those are string evidence. Check each proposal in the new context as
  `long-documents.md`, section 4, describes.
- **Advisory glossary terms are advice the draft may ignore.** After drafting a window, check
  that each supplied term appears where its source term occurs. Propose new or corrected
  terms before submitting, so that the next packet can carry them.
- **Restructuring is allowed inside a block and nowhere else.** Sentence alignment is N to M,
  so splitting and merging sentences within a block is expressible. Content cannot move
  between blocks, blocks cannot be merged or reordered, and every protected literal, inline
  token and field must be returned. Where the craft rules call for a larger rearrangement,
  translate within the structure and record the problem for review.
- **Headings and titles cannot wait until the end of a run.** Translate them when their
  window comes, list them, and revisit all of them in review once the body is done.
- **Foreign-language passages** follow Carlina's own policy in the packet (preserve the
  passage, translate the surrounding prose, with defined cases for existing translations and
  author-supplied glosses). That policy overrides the general advice in this skill.
- **One rendering, nothing else, in `content`.** No alternatives, no bracketed queries, no
  commentary, no markers for doubt.

## 4. Where doubts go

A reader note is addressed to the reader of the book, capped in number and tied to an anchor in
the target: it is not a place for a translator's doubt. Doubts go into Translator flags, one per
doubt, anchored to its block. When the packet's schema has a `flags` array in each result, raise
them there while translating (at most two per block, `excerpt` empty when there is nothing to
quote); they open when the window is accepted. Otherwise, or for a doubt that arises later, use
`carlina_translator_flag_create`. The kinds:

- `assumption`: a reading the text does not settle, with the alternative rejected and why;
- `source_defect`: a misprint, gap or garbled passage in the source;
- `unverified`: a name, date, quotation or fact not yet checked;
- `departure`: a deliberate change of form or content, such as a passage translated closely
  because it could not be construed, or a joke replaced;
- `revisit`: a heading, term or passage to come back to once more of the text is done.

State the doubt and what would settle it; add a short excerpt when it helps find the place. Use a
stable idempotency key per doubt so a retry does not duplicate it. Flags can be raised while a
passive run is active; the block need not have a translation yet. Also:

- suspected defects in the extracted source (structure, missing text) go to the document issue
  tools as well, with the excerpt and candidate readings;
- term decisions and their reasons go into the glossary entry's notes, not a flag;
- after the run reaches a terminal state, work through `carlina_translator_flag_list`, resolve
  or dismiss each flag with a note (`carlina_translator_flag_update`, fenced on its
  `sequence`), and report whatever stays open to the user with block references.

Do not resolve a doubt silently because it was inconvenient to record.

## 5. After the last window

- **Know what the QA diagnostics cover.** They are deterministic checks of structure,
  citation keys, repeated punctuation, unpaired brackets and quotation marks, abnormal
  length ratio, glossary terms missing or diverging, spelling, joined and split tokens, runs
  of source-language words, (ruleset `translator-qa-rules-v2` and later) numbers present
  on one side only, and (v3) target-language typography and the owner's house-style
  patterns in the `style` category. In aligned-sentence projects they also report a sentence group much
  shorter than the rest of its block; `summary.alignment_coverage` says whether that check
  ran, and when it is `unavailable` you compare sentence coverage yourself. They do not
  compare names with the source, do not see an omission inside a sentence group of normal
  length, and say nothing about negation, modality or meaning. A clean diagnostics run is
  not a review, and a finding is evidence to look at, not a verdict.
- **Read house-style findings as a density.** QA reports at most three matches of a pattern
  per block and twelve style findings per block. A pattern that fires in most blocks means a
  decision was not applied: find out why (a line missing from the dossier, a slot dropped, a
  worker that ignored it) before correcting block by block. Run the checks of the
  target-language file that have no pattern with `carlina_translator_review_search` in regex
  mode on `fields=["target"]`.
- **Dismiss a finding only after looking at it,** with `carlina_translator_qa_disposition_set`:
  `false_positive` when the check misread the text, `intended` when the translation departs on
  purpose, and a reason either way. A dismissal holds for that version of the block; if an edit
  brings the finding back, it shows again. Report `summary.dismissed_total` with a clean run,
  since a clean run after dismissals is a different claim from one without.
- **Do the checks they leave out** with review search and fetch: names against the source;
  numbers QA marks `possibly_spelled_out` or `possibly_shortened`; each recurring term with
  every form used for it; form of address; passages that recur verbatim in the source; the
  headings you listed; open `revisit` and `unverified` flags. If the ruleset is older than v2, compare
  numbers and dates yourself as well.
- **Record coverage honestly, by kind.** The target-alone reading of `revision.md` is
  `target_reading` (fetch with `view="target_only"`, which withholds the source); the
  comparison with the source is `bilingual`. A sample covers the anchors sampled. Neither
  diagnostics nor a heading check amounts to bilingual review of the book. When the book is
  too long to read whole, draw the sample with `carlina_translator_review_sample` (it weights
  blocks with findings, flags, headings and numbers, and is reproducible from its seed), read
  those blocks, and record coverage for the ones actually read with its `coverage_comment`.
- **Edit only at an idle boundary,** through the version-fenced review tools, and apply the
  restraint rules of `revision.md`: `target_update` requires the defect class and a line on
  what was wrong, and both stay with the revision. If no class fits, the change is a
  preference: leave the text.
- **Settle the unverified glossary entries before export.** Read
  `carlina_translator_glossary_get(verification="unverified")`; check each rendering and
  mark it `verified`, or tell the user which renderings remain unconfirmed. Mention
  `coined` renderings too: a reader may need a note for them.
- **Report with the scope stated:** which coverage kinds, over which blocks, how many findings
  were dismissed, and which flags remain open. `carlina_translator_report` assembles these
  (with untranslated blocks, unverified and coined renderings, and glossary terms rendered
  inconsistently); report from it, and add what you checked by hand that it cannot see.

## 6. Multi-volume and shared work

Terminology shared between volumes goes through shared glossaries, adopted at an idle
boundary. Before adopting a shared term, check that it is the same concept in this book
(`names-terms-quotations.md`, section 4), and contribute corrections back; frequency in a
shared glossary is not evidence of correctness.

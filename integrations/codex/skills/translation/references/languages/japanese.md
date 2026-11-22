# Japanese

For Japanese on either side of the pair. Sections 1 and 4 apply to every job; read 2 when
Japanese is the source and 3 when it is the target. English is the other language in the
examples, but only the points marked "from English" depend on it.

Unmarked points come from the literature listed in `sources.md`. `[house]` marks a vendor
house rule (Microsoft, Netflix): a default where the client has no guide, not a norm of
Japanese. `[seen]` marks an error observed in unaided model output in November 2026. Repairs
for errors that current models no longer make (inverted bound negatives, noun stacks,
"As for X") are left out on purpose.

## 1. Settle and record before drafting

Each of these is a document-wide choice that gets made without noticing and made differently
three chapters later. Write each choice into the style sheet; on delivery state only those
the client might have wanted otherwise.

Out of Japanese:

- **Name order and romanisation.** Family name first or Western order; modified Hepburn with
  macrons and the apostrophe (Shin'ichirō) or a plainer system; which place names keep their
  English form (Tokyo). One system for names, terms and titles alike.
- **Readings.** Kanji do not fix the reading of a personal name (東海林 is Shōji or
  Tōkairin). A reading you cannot confirm is given once with the kanji and reported as
  unverified, and the same reading is used everywhere. `[seen]` Models chose one silently.
- **Titles of works and names of bodies.** Romanised original with a gloss in brackets,
  unless a published translation or the body's own English name exists (帰一協会 is the
  Association Concordia). `[seen]` Models wrote *The Essence of Religion* as if it were a
  published title and coined "Association of Unity". If you cannot check, romanise, gloss and
  flag; never coin a name that looks official.
- **Dates and ages.** Era year, Western year, or both. Dates before 1873 are lunisolar: the
  month and day do not carry over when the year is converted, so either keep "the fourteenth
  day of the tenth month" or convert the whole date. Say whether an age is by traditional
  count (数え年).
- **Titles and honorifics.** 先生, 氏, 翁, 師, さん: translate by the person's role, keep in
  romanisation, or drop, one policy per text. `[seen]` "Sensei" was left standing in one item
  and translated in the next.
- **神.** Japanese marks neither number nor capital, so "God", "a god", "the gods" and "kami"
  are four theological claims. Fix the rendering by tradition and context, record it, and
  flag the places where the text leaves it open.
- **Supplied subjects.** A subject that follows from the grammar or the context is simply
  supplied. Only a real guess, where two readings fit, is marked: in brackets in a scholarly
  edition, in a note elsewhere. `[seen]` Given a looser rule, a model bracketed every pronoun
  in a paragraph.

Into Japanese:

- **Sentence-ending style.** である for expository and academic prose, だ for narration,
  です・ます for letters, essays, members' and children's texts. One style per document,
  quoted speech apart.
- **Reference to people.** Name, role noun or nothing; decide which role noun stands for each
  recurring person (博士, 同氏, 牧師) and how the reader is named (皆さま, 会員の方).
- **Foreign names and terms.** The established katakana form, verified, with ・ between parts
  of a name; whether the Latin form follows at first mention; loanword or Sino-Japanese
  equivalent by what the item is in Japanese usage, not by its English shape.
- **Numerals and layout.** Arabic numerals in horizontal text where a number is a quantity,
  kanji in fixed words (一度, 一部) and normally in vertical text. Era year, Western year or
  both, by how close the subject is to Japan.
- **Glosses.** A reader's gloss is given once, as ruby or in brackets: decide which, and test
  what the gloss teaches.

## 2. Japanese as the source

- **The subject is carried, not stated.** A topic holds across sentences until another
  replaces it. Restore subjects from the last-mentioned participant, the participant in focus,
  then logic, and return to the first person when the comment is the narrator's. When a block
  opens on a subjectless sentence, its subject is in the previous block: read back to the last
  は or が before translating the first line.
- **A name or title can be "you" or "I".** 田中さんはどう思われますか said to Tanaka is "What
  do you think, Mr Tanaka?". A speaker who names themselves by role (お母さんは…) is saying
  "I".
- **Vague numbers have ranges.** 十数年 is eleven to nineteen years ("more than ten years"),
  数十年 several decades, 数年 a few years, 百余り a little over a hundred. `[seen]` 十数年
  became "barely a decade or two", which is wrong on both counts.
- **Equivocation is content.** 前向きに検討します, 善処します, 考えておきます and 難しいですね
  commit to nothing, and the last usually declines. Keep the English as open as the Japanese;
  in a scholarly text say so once in a note. A sentence that trails off (…が。 …けれど。) stays
  unfinished.
- **Markers of hearsay and explanation carry meaning.** という, とのこと, そうだ and らしい say
  the writer has it from others. のだ and わけだ say the sentence explains the one before:
  render the link (a colon, "because", "you see"), not "it is that".
- **Discourse particles are not adverbs to translate.** やはり, とにかく, まあ, なんか, ね and よ
  manage the exchange. Render the effect once or not at all.
- **An essay may move by association.** A string of anecdotes with a turn before the
  conclusion is a form, not incoherence. Adding connectives claims a logic the author did not
  state; whether to bridge is the brief's decision.
- **Know which Japanese you are reading.** A modern edition of a premodern text carries its
  editor's punctuation, glosses and supplied subjects. A modern source may itself be written
  in translation style, with explicit subjects and pronouns: that is the author's voice.

## 3. Japanese as the target

- **彼 and 彼女 are the first mark of a translation.** Use the name, a role noun or nothing;
  never あなた for the reader and never 彼 for a generic person. `[seen]` Drafts used 彼女
  four times in six sentences and 彼は彼女の隣に in fiction; only the strongest models
  avoided it. After removing pronouns, check that third-person narration has
  not turned into a first-person voice (自分).
- **Not a subject in every sentence, and not one ending.** A subject once set is dropped.
  English pasts do not each become た: a run of 彼は…た。 sentences reads as translation.
  Vary with る, ている, だった and のだ as Japanese narration does, and split long sentences
  that were joined in English.
- **English grammar that shows through (from English).** Inanimate subjects of transitive
  verbs, have/make/let causatives, clefts, "it" as それ, plural たち and ら on every plural,
  その and ある for the articles, stacked ている and た modifiers before a noun.
- **Every added adverb adds a claim.** やはり, さすが, せっかく and まさか assert an
  expectation. Do not add them for naturalness. Where they are right, give them their partner:
  まさか with a negative or a question, どうやら with らしい or ようだ, 決して and なにも with a
  negative.
- **は in a negative sentence contrasts.** 会員は反対しなかった suggests that others did. Use が,
  or わけではない and のではない, when no contrast is meant.
- **Role language is a statement.** わし…じゃ for an old man reads as caricature; わ, かしら
  and のよ for every woman is a convention of older translations (`[seen]` "Maybe he will come
  tomorrow" became 来ると思うわ). Use them only where the source marks the speech. Do not mix contractions (ちゃう, って) with stiff Sino-Japanese
  verbs in one voice.
- **Formulae belong to a religion.** ご冥福をお祈りします, 成仏 and 供養 are Buddhist. A
  Christian or secular source needs its own wording (安らかな眠り, 神のもとで).
- **Models invent plausible Japanese.** Kanji compounds that do not exist, katakana forms no
  one uses, a ministry with the wrong name. Verify every institution, title and coined
  compound.
- **Translation style can be the norm.** Translated philosophy and some fiction have a
  register Japanese readers expect. In an overt translation of such a text a degree of it is
  correct; the brief decides how much.

## 4. Checkable surface

Search the finished target for these; the patterns in section 6 automate most of them.

| Convention | Typical error |
|---|---|
| Full-width 、 。 ？ ！ in running text, no space after them. | half-width marks; a space between Japanese characters |
| 「」 for speech and for titles of articles and chapters, 『』 for books and for a quotation inside 「」. No 。 before or after a closing 」 in dialogue. | `[seen]` 」。 after every line of speech; Western quotation marks |
| A dash is doubled (――) and rare. | `[seen]` every English dash carried over |
| ？ and ！ are marked in prose; a comma is not owed at every English comma. | question marks on every question in formal prose |
| ・ between the parts of a foreign name: ジェーン・カーター. | a space |
| One sentence-ending style per document. | です・ます and だ・である mixed outside quotations |

## 5. Software, interface text and subtitles

All `[house]` unless the client's guide says otherwise.

- Interface text: a half-width space between full-width and half-width characters; UI labels
  in [ ]; the long-vowel mark kept at the end of loanwords (コンピューター) with listed
  exceptions (メモリ); plain questions (～しますか), not ～してもよろしいですか.
- Subtitles: at most 13 full-width units per horizontal line and 11 per vertical line, a
  half-width character counting as half. 、 and 。 are replaced by a half-width and a
  full-width space. ？ and ！ are full-width, followed by a full-width space. A double dash
  shows a sentence continuing into the next subtitle. Speaker and sound labels go in
  full-width parentheses: （電話:大介）.
- Subtitles for children: only kanji taught by the viewer's school year.

## 6. In Carlina

Templates for `standing_decisions` lines in the pinned dossier (`carlina.md`, section 2).
They are not defaults: choose inside each bracket and write the line out. A line with a
bracket left in it is not a decision.

```text
Names: [family name first | Western order], modified Hepburn [with | without] macrons.
Unconfirmed name readings: reading given once with the kanji, unverified flag raised.
Titles of works: romanised original, gloss in square brackets; no invented English title.
Dates: [era year with the Western year in brackets | Western year only]; lunisolar dates are not converted by year alone.
先生: [by role: teacher, professor, doctor | "Sensei"]. 氏: [dropped | "Mr"].
神: [God | the kami | the gods] in [which context]; other occurrences flagged.
A supplied subject is bracketed only where two readings fit.
```

```text
Style: [です・ます | だ・である] throughout; quoted speech as the source has it.
No 彼, 彼女 or あなた: name, role noun [which] or nothing. Readers are [皆さま | 会員の方].
Foreign names in katakana with ・; Latin form [in brackets at first mention | not given].
Numerals [Arabic | kanji]; years [Western | era with the Western year in brackets].
```

`qa_patterns` for a Japanese target, passed in `settings` when the project is created.
Carlina's own typography checks do not cover Japanese. The last two are alternatives: keep
the one that matches the style you chose.

```json
[
  {"pattern": "彼女|彼(?![岸方我氏])", "message": "彼/彼女: use the name, a role noun or nothing; runs of these mark a translation."},
  {"pattern": "あなた", "message": "あなた: use a name, a role noun or nothing unless the source marks intimacy or distance."},
  {"pattern": "(?<=[\\p{Han}\\p{Hiragana}\\p{Katakana}ー])[,.!?]", "message": "Half-width punctuation after Japanese text: set 、 。 ？ ！."},
  {"pattern": "[“”\"]", "message": "Western quotation marks: Japanese sets 「」 and 『』."},
  {"pattern": "(?<![—―])[—―](?![—―])", "message": "Single dash: Japanese doubles the dash (――) and uses it rarely."},
  {"pattern": "(?<=[\\p{Han}\\p{Hiragana}\\p{Katakana}]) (?=[\\p{Han}\\p{Hiragana}\\p{Katakana}])", "message": "Space inside Japanese text."},
  {"pattern": "(?:だ|である|だった|であった)。", "message": "Plain ending in a text set to です・ます."},
  {"pattern": "(?:です|ます|でした|ました|ません)。", "message": "Polite ending in a text set to plain style."}
]
```

For an English target from Japanese, one pattern finds script left behind:

```json
[
  {"pattern": "[\\p{Han}\\p{Hiragana}\\p{Katakana}]+", "message": "Japanese script in the English target: expected only where an original is quoted in brackets."}
]
```

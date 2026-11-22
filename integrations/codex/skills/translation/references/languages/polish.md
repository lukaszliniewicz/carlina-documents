# Polish

For Polish on either side of the pair. Sections 1 and 4 apply to every job; read 2 when Polish
is the source and 3 when it is the target. English is the other language in the examples, but
only the points marked "from English" depend on it.

Unmarked points come from the literature listed in `sources.md`. `[house]` marks a vendor
house rule (Microsoft, Netflix): a default where the client has no guide, not a norm of Polish.
`[seen]` marks an error observed in unaided model output in November 2026. The literature on
Polish prose in the corpus is thin: this file is short because the evidence is, and what
strong models already do unprompted (declining foreign names, number formats, false friends,
numeral government) is left out on purpose.

## 1. Settle and record before drafting

Each of these is a document-wide choice that gets made without noticing and made differently
three chapters later. Write each choice into the style sheet; on delivery state only those
the client might have wanted otherwise.

Into Polish:

- **The gender of everyone the source leaves open.** Past-tense verbs, adjectives and
  participles mark it in nearly every sentence: the first-person author (urodziłem się or
  urodziłam się), the reader addressed as "you", the minister, the secretary. Decide each
  from the whole text and keep the chain consistent. Where the text does not say: ask,
  recast to avoid the marked forms (present tense, impersonal and nominal turns: workable
  for a paragraph, stilted over a book), or choose and report. `[seen]` A secretary became
  sekretarka "as the common default"; "the minister" was masculine in one sentence and
  pastorka Jane Carter "again" in the next.
- **Feminine forms of titles and professions.** pastorka, profesorka, psycholożka, or the
  masculine form with a feminine verb (pastor Carter wygłosiła, pani profesor). Usage is
  divided and readers notice either choice, so it is the client's decision; apply one.
- **Address.** ty, wy, or Pan, Pani and Państwo with third-person verbs; whether Ty, Ci and
  Twój take the courtesy capital (usual in letters, optional elsewhere). Copy addressed to an
  unknown reader avoids gendered forms: Jeśli jesteś z nami od niedawna, not nowy or nowa.
- **Quoted scripture and liturgy.** Quote an existing Polish version, chosen by the readers'
  church (Biblia Tysiąclecia, Biblia warszawska, Biblia ekumeniczna), name it, and report a
  quotation given from memory as unverified.
- **Pivot.** If the Polish is made from an English version of another original, gender,
  aspect and forms of address must be taken from the original: English has erased them.

Out of Polish:

- **Names.** One person appears as Jan, Janek and Jaś, as Aleksandra and Ola: keep the forms
  with a gloss at the first, or normalise. Polonised foreign names (Karol Marks, Jerzy
  Waszyngton) are restored. Place names with several historical forms (Lwów, Lviv, Lemberg;
  Cieszyn, Teschen) follow one rule tied to period and readers.
- **Chains of titles.** ks. prof. dr hab. is reduced by the target's conventions; decide once
  what happens to dr hab., mgr and inż.
- **Administrative and historical terms.** zabór, województwo, powiat, gmina, Kresy: one
  rendering each, with the Polish at first mention in a scholarly text.

## 2. Polish as the source

- **Pan or Pani with a first name is not "Mr Jan".** Panie Janie marks polite familiarity.
  English has the first name alone ("Do sit down, Jan"), the surname where distance matters,
  or, in an overt translation, the Polish form kept (Pan Jan). Titles used in address (panie
  dyrektorze, pani profesor) become the name, "Professor", or nothing; never "Mr Director".
  `[seen]` Three of four models, one of the strongest among them, wrote "Mr Jan".
- **Church words differ by denomination.** ewangelicki is Protestant (Lutheran or Reformed),
  not "evangelical", which is ewangelikalny. In the Lutheran church of Poland the clergy are
  styled ks. and a parish has a proboszcz, so ks. before a name does not make a Catholic
  priest or a "Father". zbór is a Protestant congregation or its building. `[seen]` Two
  models wrote "an Evangelical family" and "Faculty of Evangelical Theology".
- **Advice in the imperative is not brusque.** Polish gives advice and offers with a bare
  imperative where English hedges. Rendered literally it reads as an order: restore the
  indirection the English situation needs. A Polish directive phrased as a question is, by
  contrast, markedly careful.
- **The article depends on facts Polish does not state.** Before choosing "a" or "the" for an
  office or a relative, find out how many there are: "the nephew" claims there is one. zeszły
  and ubiegły are "last", ostatni is "the last"; przyszły is "next", następny "the next".
- **A name can hide in a common noun and a common noun in a name.** Check every capitalised
  word and every adjective formed from a name against the context before accepting it:
  machine output has turned a breed of dog into a surname and a regional culture into an
  invented people.

## 3. Polish as the target

- **Where machine Polish breaks.** In annotated literary output the errors were grammatical
  far more often than in English: case after a preposition or a verb that governs one,
  adjective and participle agreement at a distance, the gender of pronouns, aspect. Read for
  these on the target-alone pass.
- **Pronouns follow the Polish noun.** A thing takes the gender of the Polish word chosen for
  it, whatever "it" or the source noun was. When revision replaces a noun (książka by tom),
  every later pronoun, adjective and past-tense verb that refers to it changes with it.
- **A loanword's gender is a fact to look up.** Models give a borrowed noun a plausible gender
  and then agree with it consistently, which hides the error.
- **Speech needs spoken syntax.** Slang and colloquial words set in bookish grammar are the
  usual failure of dubbed and subtitled Polish: no iż, bowiem, gdyż or aczkolwiek and no
  chains of -ąc participles in a casual speaker's mouth.
- **nigdy and nikt need a negated verb, not a negative adjective.** "Never on time" is nigdy
  nie przychodziła na czas or wiecznie spóźniona. `[seen]` It became nigdy niepunktualna,
  which says the opposite.
- **Possessives (from English).** Drop "your" and "my" where Polish needs none (umyj ręce),
  and use swój when the owner is the subject.

## 4. Checkable surface

Search the finished target for these; the patterns in section 6 automate most of them.

| Convention | Typical error |
|---|---|
| Quotation marks „…” (U+201E, U+201D), inner »…«. The full stop follows the closing mark. | `[seen]` „…" with a straight closing mark; “…” |
| Dialogue in fiction is set with dashes, not quotation marks: — Wychodzę — powiedziała. | English quotation marks kept |
| The dash is spaced, an en or em dash by house choice, one kind throughout; ranges take an unspaced en dash (236–238). | spaced hyphen; both kinds mixed |
| Numbers 12 480 and 1250,50; dates 4 marca 2025 r.; time 17.30 or 17:30; a year takes roku or r. | 12,480; "w 2019" with nothing after it |
| dr, mgr, nr take no full stop when the abbreviation ends in the word's last letter; prof., ks., godz. do. | dr. Kowalski |
| Titles, days, months and names of languages in lowercase; only the first word of a title capitalised. | English title case |

## 5. Software, interface text and subtitles

All `[house]` unless the client's guide says otherwise.

- Second person singular for instructions, never użytkownik; wording that does not expose
  the user's gender (Nie pamiętasz hasła?, not Zapomniałeś hasła?); Ty and Twój capitalised.
- Product names stay uninflected behind a category noun (system Windows, funkcja BitLocker).
  This is trademark policy: ordinary Polish inflects them.
- Check what fills a placeholder (a name, a number) and build the sentence so that its case
  and number do not matter (Grupy: %u). Error formulas in the present: Nie można …
- A fixed two-word technical term puts the noun first (dysk twardy, pamięć trwała).
- Subtitles: the dialogue dash is followed by a space. With a single voice-over reader
  (lektor) the audience hears one flat voice for all speakers, so a change of speaker has to
  be clear from the wording.

## 6. In Carlina

Templates for `standing_decisions` lines in the pinned dossier (`carlina.md`, section 2).
They are not defaults: choose inside each bracket and write the line out. A line with a
bracket left in it is not a decision.

```text
The narrator is a [woman | man]: first-person past forms are [feminine | masculine] throughout.
Readers are addressed as [ty | wy | Państwo], [lower case | with a capital], in forms that do not mark gender.
Women's titles: [feminine noun (pastorka) | masculine noun with feminine verb (pastor Carter wygłosiła)].
Bible quotations from [Biblia Tysiąclecia | Biblia warszawska | Biblia ekumeniczna]; any quoted from memory is reported.
Quotation marks „…”, inner »…«; dialogue with spaced [em | en] dashes.
Foreign names are declined (Luke'a, George'owi); women's surnames are not.
```

```text
Panie Janie and the like: [first name alone | kept as "Pan Jan"]; never "Mr Jan".
ewangelicki is Protestant, [Lutheran | Reformed] only where the text shows which; ks. is "the Rev." unless the text shows a Catholic priest.
Place names in [their Polish form | the form of the period], the other at first mention.
```

`qa_patterns` for a Polish target, passed in `settings` when the project is created. Carlina
already reports straight double quotation marks in Polish targets.

```json
[
  {"pattern": "“", "message": "Mark “ is English: Polish opens with „ (U+201E) and closes with ” (U+201D)."},
  {"pattern": "(?<=\\S) - (?=\\S)", "message": "Spaced hyphen used as a dash: set a dash."},
  {"pattern": "\\b[Ww] (?:1\\d|20)\\d\\d\\b(?! ?r\\b| roku)", "message": "A year without roku or r.: Polish writes w 2019 roku."},
  {"pattern": "\\d,\\d{3}\\b(?!,)", "message": "Possible English thousands separator: Polish sets 12 480."},
  {"pattern": "\\b[Dd]r\\. (?=\\p{Lu})", "message": "dr takes no full stop in the nominative."}
]
```

For an English target from Polish, two patterns find the errors of section 2:

```json
[
  {"pattern": "\\bM(?:r|rs|s)\\.? (?:Jan|Adam|Piotr|Andrzej|Stanisław|Józef|Maria|Anna|Zofia|Ewa)\\b", "message": "Title with a first name: English uses the first name alone or the surname."},
  {"pattern": "\\b[Ee]vangelical\\b", "message": "Check against the source: ewangelicki is Protestant, not evangelical."}
]
```

Extend the first pattern with the first names that occur in your text.

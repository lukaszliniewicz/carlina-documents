# Dutch

For Dutch on either side of the pair. Sections 1 and 4 apply to every job; read 2 when Dutch
is the source and 3 when it is the target. English is the other language in the examples, but
only the points marked "from English" depend on it.

Unmarked points come from the literature listed in `sources.md`. `[house]` marks a vendor
house rule (Microsoft, Netflix): a default where the client has no guide, not a norm of Dutch.
`[seen]` marks an error observed in unaided model output in November 2026. The corpus holds
no study of Dutch prose translation, only vendor guides and scattered examples, and strong
models passed nearly every Dutch test unaided (false friends, academic titles, church
terms, Flemish vocabulary when asked for it). This file is therefore a short list of
decisions and checks, not a description of Dutch.

## 1. Settle and record before drafting

Each of these is a document-wide choice that gets made without noticing and made differently
three chapters later. Write each choice into the style sheet; on delivery state only those
the client might have wanted otherwise.

- **Variety.** Netherlandic or Belgian Dutch. The difference is vocabulary (mobiel and gsm,
  in de bijlage and in bijlage, pinnen and geld afhalen), administrative and legal terms, and
  how readily u is used. A text about Belgium or for Belgian readers is not automatically
  recognised as such: `[seen]` only the models told "for Flanders" adapted.
- **Address.** u or je, one throughout. Flemish readers expect u in more situations than
  Dutch readers do. `[seen]` Models chose silently.
- **Quotation marks.** Single ‘…’ with double inside, or double “…” with single inside: both
  are Dutch, publishers and newspapers mostly use single. Low opening marks („) are German.
- **Role nouns.** Feminine forms (oprichtster, schrijfster) or the neutral form for everyone
  (oprichter, schrijver): usage is moving to the neutral form in the Netherlands and less so
  in Belgium. For a person of unknown gender choose between a plural, a role noun or die.
  Client's decision; apply one.
- **Names.** Established Dutch forms of foreign names and places are used (Alexandrië,
  Alexander de Grote). Dutch surname particles follow the Dutch rule in the Netherlands
  (Jan van den Berg, but de heer Van den Berg) and are fixed in Belgium (Jan Van den Berg):
  decide whether an English target keeps the rule.
- **Out of Dutch: titles and church names.** mr. is a law degree and drs. a pre-Bologna
  master's, not "Mr" and not a doctorate; keep them with a gloss or drop them, one policy.
  hervormd and gereformeerd both come out as "Reformed": keep the Dutch at first mention so
  that the two stay apart.

## 2. Dutch as the source

- **in principe is "normally" or "as things stand".** De vergadering is in principe morgen
  means it is scheduled for tomorrow unless something changes, not that it is tomorrow in
  theory.
- **Emphasis by fronting may need a cleft.** Dutch moves the stressed element to the front of
  the clause; English word order cannot always follow, and "it was … that" carries the stress.
- **Test a rendered compound by looking for it.** A Dutch compound translated part by part can
  give an English term nobody uses. If the term is meant to be an established one and you can
  find no instance of it, it is a calque.

## 3. Dutch as the target

- **Compounds are written as one word (from English).** langetermijnplanning,
  klanttevredenheidsonderzoek, creditcardfraude. English spacing is the commonest
  interference error in Dutch. `[seen]` "24-uurs hulplijn".
- **Reflexive verbs keep their pronoun (from English).** zich herinneren, zich realiseren,
  zich voelen. `[seen]` "Haar collega's herinneren haar als".
- **Modal and attitude markers get lost (from English).** Machine translation into Dutch has
  dropped "would like to", "might" and "I think" without trace. Compare them with the source
  one by one.
- **A thing does not perform an action.** "The program displays", "this option lets you":
  make the affected object the subject or use a passive (De gegevens kunnen niet worden
  weergegeven in …).
- **"Made with" is gemaakt van or uit; "will" is usually the present tense.** zullen is for
  what really lies in the future or is promised.
- **A polysemous word needs its sense checked.** "Drug" became geneesmiddel where the text
  meant narcotics.

## 4. Checkable surface

Search the finished target for these; the patterns in section 6 automate most of them.

| Convention | Typical error |
|---|---|
| Parenthetical dash: spaced en dash ( – ). | `[seen]` em dash carried over |
| Quotation marks ‘…’ or “…” by the choice in section 1; the comma goes inside when the quoted sentence continues: ‘Je kunt,’ schreef ze, ‘…’ | `[seen]` German „…"; straight marks |
| Numbers 1.000.000 and 3,5; four-digit numbers may stay solid (3300); time 16.00 uur or 16:00 uur. | 3,300; a comma after a year |
| Days, months and names of languages in lowercase; only the first word of a title capitalised. | English title case |
| The trema stays on capitals (BELGIË, GEÏNTEGREERD). | dropped in headings |
| vóór and één take accents only to prevent misreading. | accents on every een |

## 5. Software, interface text and subtitles

All `[house]` unless the client's guide says otherwise.

- No "please" (alstublieft) and no "sorry" in instructions; the waiting formula is Een
  ogenblik geduld. Open an instruction with the action, the condition after it.
- No English dashes at all: commas or brackets. Sequencing "then" is vervolgens, not dan.
  In a subordinate clause the finite verb comes before the participle (hebt geïnstalleerd).
- No article before an untranslated product name; no article or agreeing adjective before a
  placeholder; drop "your" (uw) before settings, devices and files.
- Status messages as an infinitive phrase with suspension points (Tijdelijke bestanden
  verwijderen...); notices as full clauses (Er is geen netwerkadapter gevonden.).
- Numerals and letter acronyms join the noun with a hyphen (HDMI-poort, 230V-aansluiting);
  "non-X" is niet-X.
- Subtitles: a sentence split over two subtitles takes an ellipsis at the end of the first
  and the start of the second; the hyphen stands before the second speaker's line only;
  unstressed possessives are m'n and z'n, stressed ones mijn and zijn.

## 6. In Carlina

Templates for `standing_decisions` lines in the pinned dossier (`carlina.md`, section 2).
They are not defaults: choose inside each bracket and write the line out. A line with a
bracket left in it is not a decision.

```text
Variety: [Netherlandic | Belgian] Dutch; [u | je] throughout.
Quotation marks [‘…’ with “…” inside | “…” with ‘…’ inside]; spaced en dash for a break; no em dash.
Role nouns: [neutral form for everyone (oprichter) | feminine forms (oprichtster)].
mr. and drs.: [kept as written, glossed at first mention | dropped].
hervormd: Dutch Reformed (hervormd); gereformeerd: Reformed (gereformeerd).
```

`qa_patterns` for a Dutch target, passed in `settings` when the project is created. Carlina
already reports straight double quotation marks in Dutch targets. The last two are
alternatives: keep the one that matches the address you chose.

```json
[
  {"pattern": "—", "message": "Em dash: Dutch sets a spaced en dash ( – )."},
  {"pattern": "(?<=\\S) - (?=\\S)", "message": "Spaced hyphen used as a dash: set an en dash."},
  {"pattern": "„", "message": "Low opening mark is German: Dutch opens with ‘ or “."},
  {"pattern": "\\d,\\d{3}\\b(?!,)", "message": "Possible English thousands separator: Dutch sets 3.300 or 3300."},
  {"pattern": "\\b(?:jij|jou|jouw|jullie)\\b", "ignore_case": true, "message": "Informal address in a text set to u."},
  {"pattern": "\\b(?:u|uw)\\b", "ignore_case": true, "message": "Formal address in a text set to je."}
]
```

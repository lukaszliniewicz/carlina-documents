"""The units that a new translation project cuts a document into."""

from __future__ import annotations

import hashlib
import random
import re
from dataclasses import replace
from importlib import import_module

import pytest
from test_translator_block_workspace_api import _project
from test_translator_block_workspace_api import app as fixture_app  # noqa: F401
from test_translator_empty_attribute_rendering import _plan, compact_markup
from test_translator_exportable import _candidates, _database_plan, _render

_TRANSLATOR = "iarf" + "_assistant.addons.translator"
_contract = import_module(f"{_TRANSLATOR}.block_contract")
_corrections = import_module(f"{_TRANSLATOR}.source_plan_corrections")
_language = import_module(f"{_TRANSLATOR}.source_language")
_left_out = import_module(f"{_TRANSLATOR}.text_left_out")
_planner = import_module(f"{_TRANSLATOR}.block_planner")
_rendering = import_module(f"{_TRANSLATOR}.block_rendering")
_targets = import_module(f"{_TRANSLATOR}.target_rendering")
_trial = import_module(f"{_TRANSLATOR}.trial_render")
_workspace = import_module(f"{_TRANSLATOR}.block_workspace_api")
_V3 = _contract.BLOCK_PLANNER_V3


def _units(plan):
    """Return the role of each block, and what a translator is shown of it."""

    shown = []
    for number, block in enumerate(plan.blocks, 1):
        wire = compact_markup.compact_source_block(
            block, number=number, implicit_outer_wrappers=True
        )
        content = wire["content"] or "|".join(
            f"{field['name']}={field['value']}" for field in wire["fields"]
        )
        shown.append((block.role, content))
    return shown


def _unchanged(plan):
    """Assemble the document from its source text, without the language marks."""

    document = _trial.source_as_translation(plan)
    document = re.sub(r' (?:xml:)?lang="und"', "", document)
    return document.split("<body>")[1].split("</body>")[0]


# Where a unit ends.


@pytest.mark.parametrize(
    ("body", "units"),
    [
        (
            "<ul><li>Run:<pre><code>ls -l\n  x</code></pre>then stop.</li></ul>",
            [("list_item", "Run:"), ("list_item", "then stop.")],
        ),
        (
            "<address>12 Main Street</address><address>Other Town</address>",
            [("direct_prose", "12 Main Street"), ("direct_prose", "Other Town")],
        ),
        (
            "<blockquote><div>First.</div><div>Second.</div></blockquote>",
            [("blockquote", "First."), ("blockquote", "Second.")],
        ),
        (
            "<table><tr><td><div>Monday</div><div>Tuesday</div></td></tr></table>",
            [("table_cell", "Monday"), ("table_cell", "Tuesday")],
        ),
        (
            "<blockquote><p>Quote</p><footer>Author</footer></blockquote>",
            [("blockquote", "Quote"), ("blockquote", "Author")],
        ),
        (
            "<ul><li>A<ul>\n<li>a<br/>b</li>\n</ul>B</li></ul>",
            [("list_item", "A"), ("list_item", "a<br/>b"), ("list_item", "B")],
        ),
        (
            "<dl><dt>T</dt><dd>Intro<p>a<br/>b</p> tail</dd></dl>",
            [
                ("definition_term", "T"),
                ("definition_body", "Intro"),
                ("definition_body", "a<br/>b"),
                ("definition_body", " tail"),
            ],
        ),
        (
            '<aside role="doc-footnote">See <div>this.</div></aside>',
            [("note_body", "See "), ("note_body", "this.")],
        ),
        ("<p>One<hr/>two</p>", [("paragraph", "One"), ("paragraph", "two")]),
        ("Loose text <p>A</p>", [("direct_prose", "Loose text "), ("paragraph", "A")]),
    ],
)
def test_each_block_element_is_a_unit_and_keeps_its_place(body, units):
    plan = _plan(body)
    assert _units(plan) == units
    assert _trial.export_problem(plan) is None
    assert _unchanged(plan) == body


@pytest.mark.parametrize(
    ("body", "content"),
    [
        (
            '<div>The quick <span class="pagebreak"></span>brown fox.</div>',
            'The quick <span r="1"></span>brown fox.',
        ),
        ('<div>One <img src="a.png" alt=""/>two.</div>', "One two."),
        ('<div>One <a id="here"></a>two.</div>', 'One <a r="1"></a>two.'),
        # At an edge the same things stay where they are, without a question.
        ('<p><a id="here"></a>Text.<br/></p>', "Text."),
        ("<div>\n<em>Some</em> text.<br/>\n</div>", "<em>Some</em> text."),
    ],
)
def test_nothing_inside_a_sentence_divides_it(body, content):
    plan = _plan(body)
    assert [shown for _role, shown in _units(plan)] == [content]
    assert _canonical(_unchanged(plan)) == body


def test_an_outline_entry_has_no_line_breaks_of_the_list_below_it():
    entries = "\n".join(f"<li>Entry {number}</li>" for number in range(30))
    plan = _plan(f"<ul><li>Parent\n<ul>\n{entries}\n</ul>\n</li></ul>")
    assert _units(plan)[0] == ("list_item", "Parent\n")
    assert len(plan.blocks) == 31


# What a translator may change.


@pytest.mark.parametrize(
    ("body", "content"),
    [
        (
            "<p>\u00ab&nbsp;Vraiment&nbsp;?&nbsp;\u00bb dit-il.</p>",
            "\u00ab\u00a0Vraiment\u00a0?\u00a0\u00bb dit-il.",
        ),
        (
            "<p>See <em>Title</em> <em>Other</em> now.</p>",
            "See <em>Title</em> <em>Other</em> now.",
        ),
        (
            '<p>Born <time datetime="1920-03-05">5 March 1920</time>.</p>',
            'Born <time r="1">5 March 1920</time>.',
        ),
    ],
)
def test_spaces_and_dates_are_ordinary_text(body, content):
    assert [shown for _role, shown in _units(_plan(body))] == [content]


def test_a_translation_may_leave_out_the_space_between_two_elements():
    plan = _plan("<p>See <em>Title</em> <em>Other</em> now.</p>")
    candidate = compact_markup.normalize_compact_result(
        plan=plan,
        plan_id="plan-1",
        block=plan.blocks[0],
        expected_number=1,
        value={"n": 1, "content": "<em>A</em><em>B</em>.", "fields": []},
    )
    texts = [part.text for part in candidate.parts if part.kind == "text"]
    assert texts == ["A", "B", "."]


@pytest.mark.parametrize(
    "equation",
    [
        "\\(E = mc^2\\)",
        "\\(a &lt; b&nbsp;c\\)",
        "\\[x \\\\[4pt] y\\]",
        "\\[f(x) = \\{1, 2\\}\\]",
        # A backslash of its own before the equation.
        "\\\\\\(x\\)",
    ],
)
def test_an_equation_is_one_fixed_piece(equation):
    plan = _plan(
        f"<p>The sum {equation} holds.</p><p>{equation}</p><p>{equation} (1)</p>"
    )
    ((_role, content),) = _units(plan)
    assert re.fullmatch(r'The sum (\\\\)?<lit r="1">.*</lit> holds\.', content)
    assert content.count("<lit") == 1
    assert {
        entry.policy_code
        for entry in plan.coverage.entries
        if entry.block_id is None and entry.kind == "text"
    } == {"equation"}


@pytest.mark.parametrize("text", ["\\(open", "costs \\$5 (net)", "a \\\\(b\\) c"])
def test_text_that_only_resembles_an_equation_is_translated(text):
    plan = _plan(f"<p>{text}</p>")
    assert "<lit" not in _units(plan)[0][1]


@pytest.mark.parametrize(
    "equation",
    [
        "\\[\\text{Profit} = \\text{Cost}\\]",
        "\\(x \\text{ if } y\\)",
        "\\[x = 1 \\quad\\text{if}\\quad y = 0\\]",
        "\\(\\text{\u5229\u6da6}\\)",
    ],
)
def test_an_equation_with_words_is_translated(equation):
    assert _units(_plan(f"<p>{equation}</p>")) == [("paragraph", equation)]


@pytest.mark.parametrize("equation", ["\\(5\\,\\text{kg}\\)", "\\(\\mathrm{abc}\\)"])
def test_the_name_of_a_unit_is_no_word(equation):
    assert _plan(f"<p>{equation}</p>").blocks == ()


def test_page_numbers_are_not_translated():
    mark = (
        '<span epub:type="pagebreak" role="doc-pagebreak" title="12" '
        'aria-label="12">{}</span>'
    )
    plan = _plan(f"<p>foo {mark.format('')}bar</p><p>{mark.format('13')}baz</p>")
    assert _units(plan) == [
        ("paragraph", 'foo <span r="1"></span>bar'),
        ("paragraph", '<span r="1"><lit r="2">13</lit></span>baz'),
    ]


@pytest.mark.parametrize(
    "label",
    ["12", "[xii]", "p. 12", "Page 12\u201313", "12r", "\u7b2c12\u9801", "S. 4"],
)
def test_a_page_number_can_have_only_a_class(label):
    mark = f'<span class="pagenum" title="{label}">{label}</span>'
    plan = _plan(f"<p>{mark} Text.</p>")
    assert _units(plan) == [
        ("paragraph", f'<span r="1"><lit r="2">{label}</lit></span> Text.')
    ]


@pytest.mark.parametrize("text", ["For Ada", "Chapter One", "Chapter 1", "Part II"])
def test_text_that_only_begins_a_page_is_translated(text):
    plan = _plan(f'<h2 class="pagebreak" title="Top">{text}</h2>')
    assert _units(plan) == [("heading", text), ("accessibility_text", "title=Top")]
    plan = _plan(f'<div class="page-break"><p>{text}</p><p>More.</p></div>')
    assert len(plan.blocks) == 2


def test_words_that_a_reader_sees_are_translated():
    plan = _plan('<p><span aria-hidden="true" class="cap">T</span>he rain.</p>')
    assert _units(plan) == [("paragraph", '<span r="1">T</span>he rain.')]


_DRAWN = '<span class="katex"><span aria-hidden="true"><b>E</b>=m</span></span>'
_NUMBER = '<span role="doc-pagebreak" id="p2"><span hidden="hidden">xi</span></span>'


def test_words_after_many_symbols_are_still_found():
    symbols = "<span>*</span>" * 300
    plan = _plan(f'<div aria-hidden="true">{symbols}<p>Words.</p></div>')
    assert ("paragraph", "Words.") in _units(plan)


def test_a_label_is_translated_wherever_its_words_are():
    body = '<p{} title="A title">Text.</p>'
    hidden = _plan(body.format(' aria-hidden="true"'))
    assert len(hidden.blocks) == 2
    assert _units(hidden) == _units(_plan(body.format("")))


@pytest.mark.parametrize(
    "mark", [_DRAWN, _NUMBER, '<span aria-hidden="true">&bull;</span>']
)
def test_what_a_translator_cannot_see_returns_to_its_place(mark):
    plan = _plan(f"<p>One {mark} two.</p>")
    assert _units(plan) == [("paragraph", "One  two.")]
    assert _render(plan) == f"<p>ONE {mark} TWO.</p>"
    plan = _plan(f"<p>{mark}Three.</p>")
    assert _units(plan) == [("paragraph", "Three.")]
    assert _render(plan) == f"<p>{mark}THREE.</p>"


def test_the_short_forms_of_a_table_are_translated():
    plan = _plan(
        '<table summary="Sums"><tr><th abbr="No">Number</th></tr></table>'
        '<p title="Tip">A</p>'
    )
    assert sorted(shown for _role, shown in _units(plan)) == [
        "A",
        "Number",
        "abbr=No",
        "summary=Sums",
        "title=Tip",
    ]


# Languages.


@pytest.mark.parametrize(
    ("chosen", "marked"),
    [
        ("de", "deu"),
        ("de", "ger-AT"),
        ("en-GB", "en-US"),
        ("he", "iw"),
        ("no", "nb"),
        ("nn", "no"),
        ("zh", "cmn-Hans"),
        ("la", "und"),
        ("hr", "sh"),
        ("ku", "kmr"),
        ("tl", "fil"),
    ],
)
def test_the_same_language_is_translated_however_it_is_written(chosen, marked):
    plan = _plan(f'<p lang="{marked}">Text.</p>', source_language=chosen)
    assert len(plan.blocks) == 1


def test_an_unknown_source_language_translates_everything():
    html = '<html lang="en"><body><p>A</p><p lang="fr">B</p></body></html>'
    digest = hashlib.sha256(html.encode()).hexdigest()
    plan = _planner.plan_document_blocks(
        replace(
            _plan("").snapshot,
            output_html=html,
            content_hash=digest,
            semantic_content_hash=digest,
        ),
        project_id="project-1",
        source_attestation=_plan("<p>A</p>").source_attestation,
        source_language="und",
    )
    assert len(plan.blocks) == 2
    _planner.validate_canonical_plan(plan)


def test_a_quotation_in_another_language_stays_as_it_is():
    plan = _plan('<p>He said <span lang="la">alea iacta est</span>.</p>')
    assert _units(plan) == [
        ("paragraph", 'He said <span r="1"><lit r="2">alea iacta est</lit></span>.')
    ]
    assert _plan('<p lang="la">Alea iacta est.</p>').blocks == ()


def test_a_label_stays_only_if_the_words_below_it_do():
    table = '<table lang="la" summary="Pretia"><tr><td>Unus</td></tr></table>'
    assert _plan(table).blocks == ()
    assert len(_plan(table.replace(' lang="la"', "")).blocks) == 2
    image = '<blockquote lang="la">Unus <img src="a.png" alt="A map"/></blockquote>'
    assert _units(_plan(image)) == [("accessibility_text", "alt=A map")]


def test_the_language_of_a_whole_chapter_is_not_trusted():
    chapter = '<section id="epub-document-3" lang="en-US"><p>Ala ma kota.</p></section>'
    assert len(_plan(chapter, source_language="pl").blocks) == 1
    part = chapter.replace("epub-document-3", "letter")
    assert _plan(part, source_language="pl").blocks == ()
    notes = part.replace("<section", '<section role="doc-endnotes"')
    assert len(_plan(notes, source_language="pl").blocks) == 1


def test_a_translation_marks_its_language_and_no_other():
    body = (
        '<section lang="en"><div>See <i lang="la">Sic</i>.</div>'
        '<blockquote lang="la">Alea</blockquote></section>'
    )
    plan = _plan(body)
    document = _targets.render_target_document(
        plan, "plan-1", _candidates(plan, str.upper), target_language="fr"
    )
    assert document.split("<body>")[1].split("</body>")[0] == (
        '<section lang="fr"><div>SEE <i lang="la">Sic</i>.</div>'
        '<blockquote lang="la">Alea</blockquote></section>'
    )


@pytest.mark.parametrize(
    ("language", "section"),
    [
        # These marks did not keep the text from being translated.
        ("pl", 'id="epub-document-3" lang="en-US"'),
        ("und", 'lang="en"'),
        ("pl", 'lang="und"'),
    ],
)
def test_a_mark_that_was_not_trusted_does_not_stay(language, section):
    plan = _plan(
        f"<section {section}><div>Ala ma kota.</div></section>",
        source_language=language,
    )
    document = _targets.render_target_document(
        plan, "plan-1", _candidates(plan, str.upper), target_language="fr"
    )
    assert "ALA MA KOTA." in document
    assert re.findall(r'<section[^>]* lang="([^"]*)"', document) == ["fr"]


def test_every_language_has_one_code():
    table = _language._OTHER_CODES
    assert not set(table) & set(_language._CODES)
    others = [other for value in table.values() for other in value.split()]
    assert len(others) == len(set(others)) == len(_language._CODES)


def test_an_older_plan_keeps_out_the_image_of_text_that_it_left_out():
    body = (
        '<p>A text <span aria-hidden="true">Gone <img src="a.png" alt="Map"/></span>'
        " here.</p>"
    )
    images = []
    for version in (_V3, _contract.BLOCK_PLANNER_VERSION):
        plan = _plan(body, planner_version=version)
        document = _targets.render_target_document(
            plan, "plan-1", _candidates(plan, str.upper), target_language="fr"
        )
        images.append(document.count("<img"))
    assert images == [0, 1]


# Text that stays untranslated.


@pytest.mark.parametrize(
    ("body", "language", "reason", "expected"),
    [
        (
            '<p>Ala ma kota.</p><p lang="en">The whole of this is marked wrongly.</p>',
            "pl",
            "foreign-language",
            "language other than Polish",
        ),
        (
            "<p>Short.</p><p hidden>A long paragraph that is hidden.</p>",
            "en",
            "hidden-or-nonprose",
            "is hidden in the document",
        ),
        (
            "<p>Short.</p><pre>A letter that is set line by line.</pre>",
            "en",
            "literal-element",
            "code or as preformatted text",
        ),
    ],
)
def test_much_text_without_a_block_is_reported(body, language, reason, expected):
    noted = _left_out.text_left_out(_plan(body, source_language=language))
    assert noted.reason == reason
    assert 60 < noted.percent < 90
    assert expected in noted.message
    assert not {"whole", "hidden."} & set(noted.message.split())


def test_several_reasons_count_together():
    body = (
        f'<p>{"a" * 73}</p><p>{"b" * 9} <i lang="la">{"c" * 9}</i></p>'
        f"<p hidden>{'d' * 9}</p>"
    )
    noted = _left_out.text_left_out(_plan(body))
    assert noted.percent == 18
    assert "18 % of the text would stay untranslated, mainly because" in noted.message


def test_hidden_text_of_an_excluded_passage_is_not_reported():
    plan = _plan(f"<p>Kept words.</p><p>Gone <i hidden>{'many words ' * 9}</i></p>")
    assert _left_out.text_left_out(plan).reason == "hidden-or-nonprose"
    result = _corrections.build_successor_plan(
        plan, block_id=plan.blocks[1].id, action="exclude"
    )
    assert _left_out.text_left_out(result.plan) is None


def test_a_short_quotation_is_not_reported():
    body = f'<p>{"Many words. " * 20}<span lang="la">Sic.</span></p>'
    assert _left_out.text_left_out(_plan(body)) is None
    assert _left_out.text_left_out(_plan("<p>A</p>")) is None


@pytest.mark.parametrize(("foreign", "percent"), [(96, None), (100, 10)])
def test_a_share_is_compared_before_it_is_rounded(foreign, percent):
    body = f'<p>{"a" * (1000 - foreign)} <i lang="la">{"b" * foreign}</i></p>'
    noted = _left_out.text_left_out(_plan(body))
    assert (noted and noted.percent) == percent


@pytest.mark.usefixtures("fixture_app")
def test_a_new_project_says_what_stays_untranslated():
    project = _project("left-out")
    _database_plan(
        project,
        '<html><body><p>A</p><p lang="la">Gallia est omnis divisa.</p></body></html>',
    )
    shown = _workspace._safe_project(project)["text_left_out"]
    assert shown == project.settings[_left_out.TEXT_LEFT_OUT_SETTING]
    assert shown["reason"] == "foreign-language"

    fine = _project("left-out-fine")
    _database_plan(fine, "<html><body><p>A</p></body></html>")
    assert _workspace._safe_project(fine)["text_left_out"] is None


# Long paragraphs.


_PROSE = f"{'Many words ' * 20}here. "
_FIXED = f"<code>{'x ' * 240}.</code> "


@pytest.mark.parametrize(
    ("body", "parts", "version"),
    [
        (_PROSE * 2 + _FIXED, 1, _V3),
        (_PROSE * 2 + _FIXED, 1, _contract.BLOCK_PLANNER_VERSION),
        (_FIXED + _PROSE * 2, 1, _contract.BLOCK_PLANNER_VERSION),
        (_PROSE * 2 + _FIXED + _PROSE * 2, 2, _contract.BLOCK_PLANNER_VERSION),
        (_PROSE * 2 + _FIXED * 2 + _PROSE * 4, 3, _contract.BLOCK_PLANNER_VERSION),
    ],
    ids=["version-3", "last", "first", "between", "two-between"],
)
def test_no_part_of_a_long_paragraph_is_only_fixed_text(body, parts, version):
    def segment(text):
        return re.findall(r"[^.]+\.\s*", text)

    plan = _plan(
        f"<p>{body}</p>",
        settings={"translation_max_block_chars": 500},
        sentence_segmenter=segment,
        planner_version=version,
    )
    assert len(plan.blocks) == parts
    _planner.validate_canonical_plan(plan)
    assert _unchanged(plan) == f"<p>{body}</p>"


def test_a_long_equation_is_not_cut():
    equation = f"\\({'x + y. ' * 200}\\)"
    plan = _plan(
        f"<p>{_PROSE}{equation} {_PROSE}</p>",
        settings={"translation_max_block_chars": 500},
        sentence_segmenter=lambda text: re.findall(r"[^.]+\.\s*", text),
    )
    assert "".join(content for _role, content in _units(plan)).count("<lit") == 1


# Corrections.


@pytest.mark.parametrize(
    ("body", "merged"),
    [
        (
            '<p>A</p><p><span epub:type="pagebreak" id="p2" title="2"></span>B</p>',
            '<p>A<span epub:type="pagebreak" id="p2" title="2"></span> B</p>',
        ),
        (
            '<p>A</p><p><span class="pagebreak" id="p2">&nbsp;</span>B</p>',
            '<p>A<span class="pagebreak" id="p2">&nbsp;</span> B</p>',
        ),
        (f"<p>A</p><p>{_NUMBER}B</p>", f"<p>A{_NUMBER} B</p>"),
        (
            '<p>A<br/></p><p><a id="n"><img src="a.png" alt=""/></a>B</p>',
            '<p>A<br/><a id="n"><img src="a.png" alt=""/></a> B</p>',
        ),
    ],
)
def test_a_merge_keeps_the_marks_between_two_paragraphs(body, merged):
    plan = _plan(body)
    plan = _corrections.build_successor_plan(
        plan, block_id=plan.blocks[0].id, action="merge_next"
    ).plan
    assert _unchanged(plan) == merged
    assert _corrections.rebuild_corrected_plan(plan).plan_hash == plan.plan_hash


def test_an_excluded_unit_leaves_its_neighbours():
    plan = _plan("<ul><li>A<ul><li>x</li></ul>B</li></ul>")
    plan = _corrections.build_successor_plan(
        plan, block_id=plan.blocks[0].id, action="exclude"
    ).plan
    assert _unchanged(plan) == "<ul><li><ul><li>x</li></ul>B</li></ul>"


# Any document.


_TEXTS = (
    "Alpha beta. ",
    "Gamma",
    "&nbsp;",
    " ",
    "\n",
    "delta &amp; eps",
    "{{name}}",
    "\\(x &lt; y\\)",
    "12",
    "\u6f22\u5b57\u3002",
    "\u200b",
)
_EMPTY = ("<br/>", '<img src="a.png" alt="A map"/>', '<img src="b.png"/>', "<hr/>")
_INLINE = ("em", "strong", "span", "a", "code", "sup", "time", "q")
_BLOCKS = (
    *("p", "div", "li", "ul", "blockquote", "section", "pre", "address", "table"),
    *("dl", "dd", "figure", "figcaption", "h2", "aside", "footer", "td", "caption"),
)
_ATTRIBUTES = (
    *("", "", "", ' lang="la"', ' lang="eng"', ' class="pagebreak"', ' title="Tip"'),
    *(' role="doc-footnote"', ' class="toc-entry-title"', ' epub:type="pagebreak"'),
)


def _random_content(chance, depth, tags=_BLOCKS + _INLINE):
    if depth == 0 or chance.random() < 0.3:
        return chance.choice(_EMPTY if chance.random() < 0.15 else _TEXTS)
    tag = chance.choice(tags)
    inner = tags if tag in _BLOCKS or chance.random() < 0.05 else _INLINE
    content = "".join(
        _random_content(chance, depth - 1, inner) for _ in range(chance.randint(0, 4))
    )
    return f"<{tag}{chance.choice(_ATTRIBUTES)}>{content}</{tag}>"


@pytest.mark.parametrize("seed", range(4))
def test_any_document_is_covered_and_comes_back_unchanged(seed):
    chance = random.Random(seed)
    checked = 0
    for _ in range(150):
        body = "".join(_random_content(chance, 4) for _ in range(chance.randint(1, 4)))
        try:
            plan = _plan(body)
        except _contract.BlockContractError as error:
            assert error.code == "coverage-empty", body
            continue
        _planner.validate_canonical_plan(plan)
        _rendering.render_source_identity(plan)
        entries = plan.coverage.entries
        texts = [entry for entry in entries if entry.kind in {"text", "entity"}]
        covered = sum(entry.raw_end - entry.raw_start for entry in texts)
        assert covered == len(re.sub(r"<[^>]*>", "", body)), body
        assert _trial.export_problem(plan) is None, body
        assert _canonical(_unchanged(plan)) == _canonical(body), body
        checked += 1
    assert checked > 100


def _canonical(document):
    document = re.sub(r' (?:xml:)?lang="[^"]*"', "", document)
    return document.replace("&nbsp;", "\u00a0").replace(" />", "/>")


def test_the_whole_document_can_be_translated():
    plan = _plan(
        "<h2>Title<p>One</p></h2><ul><li>Two<pre>three</pre>four</li></ul>"
        "<blockquote><div>five</div>six</blockquote>"
    )
    assert _render(plan) == (
        "<h2>TITLE<p>ONE</p></h2><ul><li>TWO<pre>three</pre>FOUR</li></ul>"
        "<blockquote><div>FIVE</div>SIX</blockquote>"
    )

"""The text of a PDF is evidence about a page, and it does not overrule the page."""
# ruff: noqa: RUF001 - real prose in several scripts is the point of these tests.

from __future__ import annotations

import textwrap
import threading
from importlib import import_module
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

_ROOT = "iarf" + "_assistant.addons.doc_processor"
_layer = import_module(f"{_ROOT}.parsers.text_layer")
_parser = import_module(f"{_ROOT}.parsers.pdf_parser")
_batch = import_module(f"{_ROOT}.page_batch_response")
_repair = import_module(f"{_ROOT}.reference_repair")
_validation = import_module(f"{_ROOT}.parsers.semantic_validation")

ENGLISH = (
    "The harbour had been quiet since the morning, and the old ferryman sat on an "
    "upturned crate mending his nets. Nobody had asked him to cross the river for three "
    "days. He did not complain about it, because the summer had been generous and his "
    "daughter would return from the city before the first frost. When the bell rang on "
    "the far bank he stood up slowly, folded the net over his arm and looked across the "
    "water. A woman in a green coat was waving at him. She carried a long wooden case, "
    "and beside her stood a boy who was holding a cage with two white birds. "
)
OTHER_ENGLISH = (
    "Concrete reaches most of its strength within four weeks. Engineers therefore take "
    "cylinders from every batch, keep them under damp cloths and crush them in a press "
    "after seven and after twenty-eight days. The results decide whether formwork may be "
    "removed early. A wall which looks perfect can still fail this examination, since "
    "surplus mixing water leaves capillary pores behind that no inspector would notice "
    "from outside. Additives reduce that danger but increase expenses considerably. "
)
GERMAN = (
    "Der Nachtzug nach Norden fuhr pünktlich ab, obwohl der Schnee schon seit Stunden auf "
    "die Gleise fiel. In meinem Abteil saß ein älterer Herr mit einer Tasche voller Äpfel, "
    "der mir von seiner Werkstatt erzählte. Früher habe er Uhren gebaut, sagte er, heute "
    "repariere er nur noch Spieldosen für Sammler. Als wir die Grenze erreichten, schlief "
    "er längst, und die Äpfel rollten leise zwischen unseren Schuhen hin und her. "
)
CZECH = (
    "Starý mlýn stál na kraji vsi a kolo se v něm už dávno netočilo. Děti tam chodily "
    "krást hrušky a vyprávěly si o vodníkovi, který prý bydlí pod jezem. Jednou v zimě "
    "zmrzl celý náhon a chlapci vytáhli z ledu prázdnou truhlu. Nikdo nevěděl, komu kdy "
    "patřila, ale starosta ji dal postavit do školy, aby v ní učitel mohl zamykat křídy. "
)
GREEK = (
    "Το παλιό σπίτι στεκόταν μόνο του πάνω από τη θάλασσα και τα παράθυρά του ήταν "
    "κλειστά από τον περασμένο χειμώνα. Ο δάσκαλος του χωριού περνούσε κάθε απόγευμα "
    "μπροστά από την πόρτα και άφηνε λίγο νερό για τις γάτες. Κανείς δεν τον ρώτησε ποτέ "
    "γιατί το κάνει. Ένα πρωί βρήκε στο κατώφλι ένα γράμμα χωρίς όνομα, γραμμένο με "
    "μπλε μελάνι, και το κράτησε στην τσέπη του μέχρι να τελειώσει το μάθημα. "
)
HEBREW = (
    "הספרייה הישנה עמדה ליד הנהר וחלונותיה היו פתוחים כל הקיץ. הספרן ישב ליד שולחן עץ "
    "גדול ותיקן כריכות קרועות בסבלנות רבה. ילדים באו אחרי בית הספר וביקשו ממנו סיפורים "
    "על ימאים ועל ארצות רחוקות. בערב הוא סגר את השערים, כיבה את המנורות והלך הביתה "
    "לאורך המים. בחורף הגיעו פחות אורחים, אבל הוא המשיך לפתוח את הדלת בכל בוקר. "
)
JAPANESE = (
    "村のはずれにある古い水車小屋では、もう長いあいだ粉をひく音が聞こえなかった。"
    "ある冬の朝、雪をかき分けて来た若い職人が、戸口に立って中をのぞきこみ、"
    "歯車の一つ一つを手でなでながら、まだ使えそうだとつぶやいた。"
    "近所の人々は笑ったけれども、彼は春までに屋根を直し、"
    "川の流れを少し変えて、止まっていた輪をふたたび回してみせたのである。"
    "それからは毎週土曜日になると、子どもたちが焼きたてのパンを買いに集まり、"
    "年寄りは縁側に腰をおろして昔の収穫祭の話をするようになった。"
)
OTHER_JAPANESE = (
    "金属の疲労とは、繰り返し加えられる力によって微細な亀裂が進む現象をいう。"
    "設計者は試験片に数百万回の荷重を与え、破断に至るまでの回数を記録する。"
    "表面の傷や腐食は寿命を大きく縮めるため、航空機の部品には定期的な検査が義務づけられ、"
    "超音波や磁粉を用いて内部の欠陥を調べることになっている。"
)
CHINESE = (
    "老桥下面的水流得很慢，船夫每天清晨把渔网晒在石栏上。有一年秋天下了很久的雨，"
    "河水涨到了第三级台阶，村里的人连夜把粮食搬到山坡上的庙里。第二天太阳出来了，"
    "大家才发现桥还好好地立在那里，只是栏杆上多了一圈泥痕。后来教书先生在泥痕旁边"
    "刻下日期，孩子们路过的时候总要伸手比一比自己有没有长过那条线。"
)
THAI = (
    "บ้านไม้หลังเก่าริมคลองมีต้นมะม่วงใหญ่ให้ร่มเงาตลอดปี คุณยายนั่งร้อยมาลัยอยู่ที่ระเบียงทุกเช้า "
    "และเล่าเรื่องเรือขายของที่เคยผ่านมาให้หลานฟัง วันหนึ่งฝนตกหนักจนน้ำท่วมถึงบันได "
    "เพื่อนบ้านจึงช่วยกันยกข้าวของขึ้นชั้นบน แล้วนั่งกินข้าวด้วยกันใต้แสงตะเกียง"
)


def _page(main: str, footnotes: str = "") -> str:
    return f"<main_content>{main}</main_content><footnotes>{footnotes}</footnotes>"


def _lines(text: str, width: int) -> str:
    """Break a text as a printed page does, here at any character."""

    return "\n".join(text[at : at + width] for at in range(0, len(text), width))


def _accepted(source: str, output: str, **options: bool) -> bool:
    return _layer.validate_extraction_grounding(source, output, **options).valid


@pytest.mark.parametrize("width", [1, 15, 25, 38, 42])
@pytest.mark.parametrize("text", [JAPANESE, CHINESE, THAI])
def test_an_exact_transcription_is_accepted_without_spaces_between_words(text, width):
    assert _accepted(_lines(text, width), _page(f"<p>{text}</p>"))


def test_a_wrong_or_short_page_is_still_noticed_without_spaces_between_words():
    source = _lines(JAPANESE, 25)
    assert not _accepted(source, _page(f"<p>{OTHER_JAPANESE}</p>"))
    assert not _accepted(source, _page(f"<p>{JAPANESE[: len(JAPANESE) // 2]}</p>"))


@pytest.mark.parametrize(
    ("text", "other"),
    [
        (ENGLISH, OTHER_ENGLISH),
        (GERMAN, OTHER_ENGLISH),
        (CZECH, OTHER_ENGLISH),
        (GREEK, "Η τιμή του χαλκού ανέβηκε ξανά, λένε οι έμποροι μετάλλων. " * 5),
        (HEBREW, "מחיר הנחושת עלה שוב, אומרים סוחרי המתכות באירופה. " * 5),
    ],
)
def test_a_page_of_another_text_is_refused_in_every_script(text, other):
    source = "\n".join(textwrap.wrap(text, 60))
    assert _accepted(source, _page(f"<p>{text}</p>"))
    assert not _accepted(source, _page(f"<p>{other}</p>"))


@pytest.mark.parametrize("text", [ENGLISH, GERMAN, CZECH])
def test_a_garbled_text_layer_says_nothing_about_the_page(text):
    # Fonts without a table of characters come out shifted: "WKH ROG IHUUBPDQ".
    shifted = "".join(
        chr(ord(character) - 29) if character.isalpha() else character
        for character in text
    )
    assert _accepted(shifted, _page(f"<p>{text}</p>"))


def test_a_text_layer_in_the_wrong_script_says_nothing_about_the_page():
    # Recognition that knew only Latin letters, on a Greek page.
    latin = "To naXio oniti orexorav povo rou navw ano rn OaXaooa kai " * 8
    assert _accepted(latin, _page(f"<p>{GREEK}</p>"))
    assert _accepted(_lines(JAPANESE, 25), _page(f"<p>{THAI}</p>"))
    # Chinese characters are a part of Japanese.
    assert not _accepted(_lines(JAPANESE, 25), _page(f"<p>{CHINESE}</p>"))


def test_text_stored_from_left_to_right_is_recognised():
    lines = textwrap.wrap(HEBREW, 50)
    backwards = "\n".join(line[::-1] for line in lines)
    assert _accepted(backwards, _page(f"<p>{HEBREW}</p>"))


def test_the_text_layer_accepts_faithful_reflow_and_dehyphenation():
    source = """
    The science of logic examines the forms through which thought determines
    itself. This determina-\n tion is not imposed from outside, because the
    concept develops through its own movement. A printed page may divide words
    at the margin, vary whitespace, and retain running matter which extraction
    is expected to remove. The visible philosophical argument nevertheless
    remains stable through those presentational repairs and ordinary optical
    character recognition corrections.
    """
    extracted = _page(
        "<p>The science of logic examines the forms through which thought "
        "determines itself. This determination is not imposed from outside, "
        "because the concept develops through its own movement.</p>"
        "<p>A printed page may divide words at the margin, vary whitespace, "
        "and retain running matter which extraction is expected to remove. "
        "The visible philosophical argument nevertheless remains stable "
        "through those presentational repairs and ordinary optical character "
        "recognition corrections.</p>"
    )

    assert _layer.validate_extraction_grounding(source, extracted).valid


def test_the_text_layer_rejects_unrelated_complete_page():
    source = " ".join(
        "absolute spirit develops through concept judgment syllogism logic "
        "freedom consciousness dialectic substance subject philosophy reason"
        for _ in range(5)
    )
    unrelated = _page(
        "<p>"
        + " ".join(
            "wireless beacon indoor positioning sensor calibration antenna "
            "network protocol signal measurement localization algorithm survey"
            for _ in range(4)
        )
        + "</p>"
    )

    result = _layer.validate_extraction_grounding(source, unrelated)

    assert not result.valid
    assert result.diagnostics[0].startswith("source grounding mismatch")


def test_the_text_layer_rejects_a_grounded_but_truncated_prefix():
    source_tokens = [f"sourceword{index}" for index in range(300)]
    source = " ".join(source_tokens)
    truncated = _page("<p>" + " ".join(source_tokens[:190]) + "</p>")

    result = _layer.validate_extraction_grounding(source, truncated)

    assert not result.valid
    assert result.diagnostics[0].startswith("source extraction appears incomplete")


def test_the_text_layer_allows_expected_large_source_omissions():
    source_tokens = [f"sourceword{index}" for index in range(300)]
    source = " ".join(source_tokens)
    partial = _page("<p>" + " ".join(source_tokens[:190]) + "</p>")

    assert _layer.validate_extraction_grounding(
        source,
        partial,
        allow_expected_source_omissions=True,
    ).valid


def test_the_text_layer_requires_explicit_policy_for_empty_output():
    source = "sourceword " * 60
    empty = _page("")

    rejected = _layer.validate_extraction_grounding(source, empty)

    assert not rejected.valid
    assert _layer.validate_extraction_grounding(
        source,
        empty,
        allow_empty_output=True,
    ).valid


def test_the_text_layer_defers_to_vision_for_sparse_text_layer():
    source = "Illustrated plate with no usable embedded text."
    vision_output = _page(
        "<p>A complete transcription reconstructed from the supplied page image "
        "rather than from a sparse or absent PDF text layer.</p>"
    )

    assert _layer.validate_extraction_grounding(source, vision_output).valid


def _places(count: int) -> str:
    return "\n".join(f"Placename{number:03d}" for number in range(count))


def test_labels_inside_a_picture_are_not_expected_in_the_text():
    source = f"{ENGLISH[:330]}\n{_places(80)}"
    text = f"<p>{ENGLISH[:330]}</p>"
    picture = '<figure><img src="[300, 0, 1000, 1000]" alt="Map"></figure>'
    description = (
        '<p class="image-alt-v1">A map.</p>'
        '<div class="image-description-v1"><p>'
        "Coastal settlements with rivers and mountains drawn in brown ink.</p></div>"
    )
    assert not _accepted(source, _page(text))
    assert _accepted(source, _page(text + picture + description))
    # A page that is nothing but a picture has no text to compare.
    whole = '<figure><img src="[0, 0, 1000, 1000]" alt="Map"></figure>'
    assert _accepted(source, _page(whole + description))
    assert not _accepted(source, _page(""))


def test_a_small_picture_is_no_excuse_for_a_page_that_stops_half_way():
    picture = '<figure><img src="[0, 0, 100, 100]" alt="Seal"></figure>'
    half = f"<p>{ENGLISH[: len(ENGLISH) // 2]}</p>"
    assert not _accepted(ENGLISH, _page(picture + half))
    assert not _accepted(ENGLISH, _page(picture))


def _make_parser(**settings: object) -> Any:
    parser = object.__new__(_parser.PdfParser)
    parser.settings = {"pdf_options": {}, **settings}
    parser.metrics_lock = threading.Lock()
    parser.metrics = {}
    parser.extraction_issues_by_page = {}
    return parser


def _run_batch(parser: Any, answers: list[dict[int, str]], sources: dict[int, str]):
    """Send answers through the loop of one batch and return its requests."""

    replies = iter(answers)
    requests: list[list[dict[str, Any]]] = []

    def complete(_service: object, **request: Any) -> Any:
        requests.append(request["messages"])
        pages = [
            {"page_number": number, "html": html}
            for number, html in next(replies).items()
        ]
        message = SimpleNamespace(content=_parser.json.dumps({"pages": pages}))
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")]
        )

    parser._completion_with_structured_json = complete
    parser._image_file_to_data_url = lambda *_args, **_options: "data:image/png;base64,"
    parser._thinking_config = MagicMock(return_value=None)
    parser._completion_kwargs = MagicMock(return_value={})
    parser._record_model_use = MagicMock()
    parser._record_response_metrics = MagicMock()
    parser._build_cached_system_message = MagicMock(return_value={"role": "system"})
    result = parser._call_page_batch_model(
        {number - 1: ("page.png", text) for number, text in sources.items()},
        {"context": "", "stable_instruction": "Extract."},
        "test/model",
        MagicMock(),
    )
    return result, requests


def test_the_same_answer_given_twice_is_kept_and_listed_for_a_person():
    parser = _make_parser(mcp_batch_feedback="validation-v2")
    right = _page(f"<p>{ENGLISH}</p>")
    unlike = _page(f"<p>{OTHER_ENGLISH}</p>")
    sources = {1: ENGLISH, 2: GERMAN, 3: CZECH}
    answer = {1: right, 2: unlike, 3: unlike}

    result, requests = _run_batch(parser, [answer, answer], sources)

    assert "Concrete" in result[1]
    assert "Concrete" in result[2]
    assert len(requests) == 2
    told = requests[1][-1]["content"]
    assert "submit it again unchanged" in told
    feedback = _parser.json.loads(told.split("):\n", 1)[1])
    assert (feedback["page"], feedback["stage"]) == (2, "source_grounding")
    assert [item["page"] for item in feedback["other_pages"]] == [3]
    assert parser.metrics["text_layer_differences"] == [2, 3]
    issues = _repair.with_repair_issues([], _repair.page_findings(parser.metrics))
    assert [(page["page_number"], len(page["issues"])) for page in issues] == [
        (2, 1),
        (3, 1),
    ]
    assert "Compare this page with the source" in issues[0]["issues"][0]["reason"]


def test_an_older_run_builds_the_packet_that_may_exist_already():
    """It names the first page in doubt, even if the answer settles that page."""

    def third_packet(version: str) -> tuple[int, str]:
        parser = _make_parser(mcp_batch_feedback=version)
        unlike = _page(f"<p>{OTHER_ENGLISH}</p>")
        answers = [
            {1: unlike, 2: unlike},
            {1: unlike, 2: _page(f"<p>{CZECH}</p>")},
            {1: unlike, 2: _page(f"<p>{GERMAN}</p>")},
        ]
        _result, requests = _run_batch(parser, answers, {1: ENGLISH, 2: GERMAN})
        told = requests[2][-1]["content"]
        feedback = _parser.json.loads(told.split("):\n", 1)[1])
        return feedback["page"], feedback["stage"]

    assert third_packet("validation-v1") == (1, "source_grounding")
    assert third_packet("validation-v2") == (2, "source_grounding")


@pytest.mark.parametrize(
    ("box", "valid"), [("0, 0, 9, 9", True), ("0, 0, 1, 900", False)]
)
def test_a_picture_has_to_be_wider_than_a_line(box, valid):
    page = _page(f'<figure><img src="[{box}]" alt="Map"></figure>')
    assert _validation.validate_picture_places(page).valid is valid


@pytest.mark.parametrize(
    ("second", "same"), [("17 \u2192 18", True), ("17 \u2192 19", False)]
)
def test_short_answers_are_compared_as_they_stand(second, same):
    first = _page("<p>17 \u2192 18</p>")
    assert _layer.same_transcription(first, _page(f"<p>{second}</p>")) is same


@pytest.mark.parametrize(
    ("second", "same"),
    [
        ((12, 7, 30, 45, 8), True),
        # One doubtful figure of many may be read in another way.
        ((12, 7, 30, 45, 9), True),
        ((13, 9, 31, 54, 6), False),
    ],
)
def test_the_figures_of_a_table_have_to_agree(second, same):
    def table(*figures: int) -> str:
        rows = "".join(
            f"<tr><td>Region number {at}</td><td>{figure}</td></tr>"
            for at, figure in enumerate(figures)
        )
        return _page(f"<table><tr><th>Region</th><th>Cases</th></tr>{rows}</table>")

    first = table(12, 7, 30, 45, 8)
    assert _layer.same_transcription(first, table(*second)) is same


def test_overlapping_pictures_count_once():
    """Two boxes over the same half leave half of the words to transcribe."""

    source = _lines(ENGLISH, 12)
    words = ENGLISH.split()
    pictures = (
        '<img src="[0, 0, 500, 1000]" alt="A"><img src="[0, 0, 500, 1000]" alt="B">'
    )
    short = " ".join(words[: len(words) // 4])
    assert not _accepted(source, _page(f"{pictures}<p>{short}</p>"))


def test_a_corrected_answer_leaves_nothing_to_check():
    parser = _make_parser()
    wrong = _page(f"<p>{OTHER_ENGLISH}</p>")
    right = _page(f"<p>{ENGLISH}</p>")
    _run_batch(parser, [{1: wrong}, {1: right}], {1: ENGLISH})
    assert not parser.metrics.get("text_layer_differences")


def test_three_different_wrong_answers_still_stop_the_batch():
    parser = _make_parser()
    parser._batch_attempt_limit = lambda _batch: 3
    answers = [{1: _page(f"<p>{text}</p>")} for text in (OTHER_ENGLISH, GERMAN, CZECH)]
    with pytest.raises(_batch.PageBatchValidationError):
        _run_batch(parser, answers, {1: ENGLISH})


def test_a_retained_run_gets_the_reasons_that_it_began_with():
    """The reasons are part of the packet that an agent may already hold."""

    parser = _make_parser(mcp_batch_feedback="validation-v1")
    wrong = _page(f"<p>{OTHER_ENGLISH}</p>")
    answer = {1: wrong, 2: wrong}
    _result, requests = _run_batch(parser, [answer, answer], {1: ENGLISH, 2: GERMAN})
    feedback = _parser.json.loads(requests[1][-1]["content"].split("):\n", 1)[1])
    assert "other_pages" not in feedback
    assert feedback["reason"] == (
        "Transcription does not match the page text; verify the correct page and all "
        "visible text."
    )


@pytest.mark.parametrize(
    ("stage", "diagnostic", "expected"),
    [
        ("semantic_contract", "unsupported element <marquee>", "vocabulary"),
        ("semantic_contract", "list_invalid_start", "whole number"),
        ("semantic_contract", "SVG extraction input is not retained", "SVG"),
        ("semantic_contract", "diagram-label-unused", "label"),
        ("semantic_contract", "picture without a place", "[ymin, xmin, ymax, xmax]"),
        ("model_response", "blocked or MAX_TOKENS-like model response", "remark"),
    ],
)
def test_a_retry_names_the_rule_that_was_broken(stage, diagnostic, expected):
    reason = _batch.batch_validation_reason(
        stage, (diagnostic,), feedback_version="validation-v2"
    )
    assert expected in reason
    assert "roots, IDs" not in reason


@pytest.mark.parametrize(
    "sentence",
    [
        "The usual safety filter for chlorine.",
        "Set max_tokens to 4096.",
        "It was blocked by the content of the law.",
    ],
)
def test_a_book_may_print_what_a_blocked_answer_says(sentence):
    check = _validation.validate_model_response_content
    assert check(_page(f"<p>{sentence}</p>"), "stop").valid
    assert check(f'{{"toc": ["{sentence}"]}}', "stop").valid
    assert not check(sentence, "stop").valid
    assert not check(_page(f"<p>{sentence}</p>"), "content_filter").valid

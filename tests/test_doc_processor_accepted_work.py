"""A book whose pages are all accepted becomes a document, whatever happens last."""

from __future__ import annotations

import errno
import sqlite3
import sys
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from passive_run_support import (
    ISSUES_POLICY,
    claim_next_work,
    page_html,
    passive_run,
    submit_work,
)
from sqlalchemy.exc import OperationalError
from test_doc_processor_assembly_recovery import (
    AssemblyRecoveryService,
    DocProcessorMcpServiceError,
    assembly_recovery,
)
from test_doc_processor_execution_recovery import suspend_execution
from test_doc_processor_image_crops import image_crops
from test_doc_processor_issue_ledger import IssueLedgerService
from test_doc_processor_recovery_fences import JobRetryLaterError
from test_doc_processor_resume_integration import (
    McpExecution,
    PdfParser,
    db,
    resume_execution,
    worker,
)

pdf_parser = sys.modules[PdfParser.__module__]
McpWorkItem = sys.modules[McpExecution.__module__].McpWorkItem
PICTURES = {"extract_images": True, "correct_images": True}
MAP = (
    '<figure><img src="[100, 100, 500, 500]" alt="Map"/>'
    "<figcaption>A <i>map</i></figcaption></figure>"
)
FIRST = (
    '<p>See <a href="#chapter-9">chapter 9</a>.</p>'
    '<p id="rule">First rule, see <a href="#rule">above</a>.</p>'
)
LAST = '<p id="rule">Last rule, see <a href="#rule">above</a>.</p>'


def _book(run, *, picture=False):
    run.answers = {
        1: page_html("<p>Page one.</p>" + (MAP if picture else "") + FIRST),
        4: page_html("<p>Page four.</p>" + LAST),
    }


def _check_repaired(document):
    html = document.output_html
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    for passage in ("See chapter 9", "First rule", "Last rule", "passage number 2"):
        assert passage in text
    assert "#chapter-9" not in html
    first, last = (
        link for link in soup.find_all("a") if link.get_text(strip=True) == "above"
    )
    assert first["href"] == "#rule"
    assert last["href"] == "#rule-p4"
    assert last.parent["id"] == "rule-p4"


@pytest.fixture
def plain(tmp_path):
    with passive_run(tmp_path, pages=4, batches=[(1, 2), (3, 4)]) as run:
        yield run


@pytest.fixture
def illustrated(tmp_path):
    with passive_run(
        tmp_path, pages=4, batches=[(1, 2), (3, 4)], pdf_options=PICTURES
    ) as run:
        yield run


def _service(run):
    return AssemblyRecoveryService(run.service())


def _break_last_step(monkeypatch, error):
    """Make the last step of the run fail; return the way to repair it."""

    original = worker._store_semantic_output

    def broken(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(worker, "_store_semantic_output", broken)
    return lambda: monkeypatch.setattr(worker, "_store_semantic_output", original)


def _locked():
    return OperationalError(
        "UPDATE", {}, sqlite3.OperationalError("database is locked")
    )


def test_a_dead_link_and_a_repeated_id_do_not_lose_the_book(plain):
    _book(plain)
    plain.extract()
    document, execution = plain.state()
    assert document.error_message is None
    assert (document.status, execution.status) == ("completed", "completed")
    _check_repaired(document)
    check = plain.service().job_projection("synthetic")["assembly_check"]
    assert "references_repaired" in check["advisories"]
    assert check["reference_repairs"] == [
        {"code": "repeated_id_renamed", "page": 4},
        {"code": "dead_link_removed", "page": 1},
    ]


def test_a_book_with_pictures_is_repaired_after_the_review(illustrated):
    _book(illustrated, picture=True)
    illustrated.extract()
    assert illustrated.state()[0].status == "reviewing_images"
    illustrated.finish_review(illustrated.review_pictures())
    document, execution = illustrated.state()
    assert document.error_message is None
    assert (document.status, execution.status) == ("completed", "completed")
    _check_repaired(document)
    assert "<figcaption>A <i>map</i></figcaption>" in document.output_html
    assert '<img alt="Map" src="/uploads/1/' in document.output_html


def test_a_dead_link_is_listed_as_an_issue_of_its_page(tmp_path):
    with passive_run(
        tmp_path,
        pages=4,
        batches=[(1, 4)],
        settings={"mcp_extraction_issues_policy": ISSUES_POLICY},
    ) as run:
        _book(run)
        run.extract()
        document, _ = run.state()
        assert document.error_message is None
        listed = IssueLedgerService(run.service()).list("synthetic")["items"]
        assert [
            (item["page_number"], item["report"]["excerpt"]) for item in listed
        ] == [(1, "chapter 9")]


OLD_TEXT = "Rusty anchors lined the forgotten quay while gulls argued overhead. " * 8
OTHER_TEXTS = (
    "Bakers knead their dough before sunrise and let it rest beside warm ovens. " * 6,
    "Glaciers grind valleys slowly, leaving polished rocks and turquoise lakes. " * 6,
    "Typesetters once locked metal letters into frames with wooden wedges. " * 6,
)


def _give_text_layer(monkeypatch, pages):
    """Let pages of the PDF hold a text that their picture does not show."""

    original = pdf_parser._native_page_text
    monkeypatch.setattr(
        pdf_parser,
        "_native_page_text",
        lambda page: OLD_TEXT if page.number + 1 in pages else original(page),
    )


def _listed(run):
    return [
        (item["page_number"], item["report"]["reason"])
        for item in IssueLedgerService(run.service()).list("synthetic")["items"]
    ]


@pytest.mark.parametrize(
    "policy", [{}, {"mcp_extraction_issues_policy": ISSUES_POLICY}]
)
def test_a_page_read_twice_alike_is_kept_and_listed(tmp_path, monkeypatch, policy):
    _give_text_layer(monkeypatch, {2, 3})
    with passive_run(
        tmp_path, pages=4, batches=[(1, 2), (3, 4)], settings=policy
    ) as run:
        run.answers = {
            number: page_html(f"<p>{OTHER_TEXTS[number - 2]}</p>") for number in (2, 3)
        }
        run.extract()
        document, _ = run.state()
        assert document.error_message is None
        assert document.status == "completed"
        for text in OTHER_TEXTS[:2]:
            assert text.strip() in document.output_html
        listed = _listed(run)
        assert [page for page, _reason in listed] == [2, 3]
        assert all("Compare this page with the source" in text for _, text in listed)


def test_an_older_run_keeps_the_answer_that_followed_a_repeated_one(
    tmp_path, monkeypatch
):
    """Earlier versions refused the repeated answer too, and asked once more."""

    _give_text_layer(monkeypatch, {1})
    alike = pdf_parser.same_transcription
    with passive_run(tmp_path, pages=2, batches=[(1, 2)]) as run:
        monkeypatch.setattr(pdf_parser, "same_transcription", lambda *_answers: False)
        run.answers = {1: page_html(f"<p>{OTHER_TEXTS[0]}</p>")}
        for _ in range(2):
            assert run.poll() is None
            assert run.answer_all() == 1
        assert run.poll() is None
        run.answers = {1: page_html(f"<p>{OLD_TEXT}</p>")}
        assert run.answer_all() == 1
        monkeypatch.setattr(pdf_parser, "same_transcription", alike)
        run.extract()
        document, _ = run.state()
        assert document.error_message is None
        assert OLD_TEXT.strip() in document.output_html
        assert OTHER_TEXTS[0].strip() not in document.output_html


def test_a_check_of_an_accepted_answer_does_not_ask_for_it_again(tmp_path, monkeypatch):
    _give_text_layer(monkeypatch, {1})
    with passive_run(
        tmp_path, pages=2, batches=[(1, 2)], pdf_options={"evaluate": True}
    ) as run:
        run.answers = {1: page_html(f"<p>{OTHER_TEXTS[0]}</p>")}
        for _ in range(2):
            assert run.poll() is None
            assert run.answer_all() == 1
        # The answer is accepted, and its pages are evaluated one after the other.
        assert run.poll() is None
        claim = claim_next_work(run.principal, "agent", execution_id=run.execution_id)
        answer = {"content": run.answers[1], "finish_reason": "stop"}
        submit_work(run.principal, claim.work_item_id, claim.lease_token, answer)
        assert run.poll() is None
        db.session.remove()
        packets = McpWorkItem.query.order_by(McpWorkItem.created_at).all()
        assert [(item.unit_index, item.is_batch_terminal_unit) for item in packets] == [
            (2, False),
            (2, False),
            (1, False),
            (2, True),
        ]


def test_what_was_found_about_a_kept_page_outlives_a_failure(tmp_path, monkeypatch):
    _give_text_layer(monkeypatch, {2, 3})
    with passive_run(tmp_path, pages=4, batches=[(1, 2), (3, 4)]) as run:
        run.answers = {2: page_html(f"<p>{OTHER_TEXTS[0]}</p>")}
        rounds = iter(OTHER_TEXTS)
        for _ in range(8):
            if run.poll() is not None:
                break
            document, _ = run.state()
            if (document.settings.get("pdf_state") or {}).get("html_parts", [None])[0]:
                run.answers[3] = page_html(f"<p>{next(rounds)}</p>")
            run.answer_all()
        document, execution = run.state()
        assert execution.status == "suspended"
        assert document.settings["pdf_state"]["html_parts"][1]
        assert document.settings["metrics"]["text_layer_differences"] == [2]


@pytest.mark.parametrize("reviewed", [False, True])
def test_a_picture_without_a_usable_place_is_kept_as_its_page(tmp_path, reviewed):
    options = {"extract_images": True, "correct_images": reviewed}
    with passive_run(tmp_path, pages=2, batches=[(1, 2)], pdf_options=options) as run:
        pixels = MAP.replace("[100, 100, 500, 500]", "[200, 141, 1500, 1200]")
        slightly_over = MAP.replace("[100, 100, 500, 500]", "[100, 100, 500, 1014]")
        run.answers = {
            1: page_html(pixels + "<p>Page one.</p>"),
            2: page_html(slightly_over + "<p>Page two.</p>"),
        }
        run.extract()
        if reviewed:
            # The reviewer sees the whole page marked, and can set the borders.
            places = []
            payload = run.review_pictures(
                lambda review: places.extend(
                    page["images"][0]["bbox"] for page in review
                )
            )
            assert places == [[0, 0, 1000, 1000], [100, 100, 500, 1000]]
            run.finish_review(payload)
        document, _ = run.state()
        assert document.error_message is None
        soup = BeautifulSoup(document.output_html, "html.parser")
        sources = [image["src"] for image in soup.find_all("img")]
        assert len(sources) == 2
        assert all(source.startswith("/uploads/1/") for source in sources)
        crops = document.settings["image_crops"]
        assert [crops[source]["bbox"] for source in sources] == [
            [0.0, 0.0, 1000.0, 1000.0],
            [100.0, 100.0, 500.0, 1000.0],
        ]
        assert [page for page, _reason in _listed(run)] == [1]


def test_a_formula_survives_and_lost_text_is_listed(tmp_path, monkeypatch):
    original = worker._store_semantic_output

    def lossy(document, html, **options):
        return original(document, html.replace("passage number 2", ""), **options)

    with passive_run(
        tmp_path,
        pages=4,
        batches=[(1, 4)],
        settings={
            "mcp_extraction_issues_policy": ISSUES_POLICY,
            "mcp_literal_text_policy": "literal-text-v1",
        },
    ) as run:
        monkeypatch.setattr(worker, "_store_semantic_output", lossy)
        run.answers = {1: page_html(r"<p>Assume \(a<b \le c\) and continue.</p>")}
        run.extract()
        document, _ = run.state()
        assert document.error_message is None
        assert r"Assume \(a&lt;b \le c\) and continue." in document.output_html
        listed = IssueLedgerService(run.service()).list("synthetic")["items"]
        assert [item["page_number"] for item in listed] == [2]


def test_a_locked_database_after_the_review_postpones_the_job(illustrated, monkeypatch):
    _book(illustrated, picture=True)
    illustrated.extract()
    payload = illustrated.review_pictures()
    repair = _break_last_step(monkeypatch, _locked())
    with pytest.raises(JobRetryLaterError):
        illustrated.finish_review(payload)
    document, execution = illustrated.state()
    assert document.status == "processing"
    assert execution.status not in {"failed", "suspended"}
    repair()
    illustrated.finish_review(payload)
    document, execution = illustrated.state()
    assert (document.status, execution.status) == ("completed", "completed")


def test_a_full_disk_after_the_review_suspends_and_needs_no_second_review(
    illustrated, monkeypatch
):
    _book(illustrated, picture=True)
    illustrated.extract()
    payload = illustrated.review_pictures()
    repair = _break_last_step(monkeypatch, OSError(errno.ENOSPC, "No space left"))
    illustrated.finish_review(payload)
    document, execution = illustrated.state()
    assert (document.status, execution.status) == ("suspended", "suspended")
    repair()
    resumed = resume_execution(
        illustrated.service(), illustrated.execution_id, "after-cleaning-up"
    )
    job = illustrated.work_off()
    assert job["task_name"] == "resume_pdf_parsing"
    assert illustrated.queue.get_status(resumed["queue_job_id"]) == job
    document, execution = illustrated.state()
    assert document.error_message is None
    assert (document.status, execution.status) == ("completed", "completed")


@pytest.mark.parametrize("picture", [False, True])
def test_a_stranded_run_is_recovered_whatever_the_error_was(
    tmp_path, monkeypatch, picture
):
    with passive_run(
        tmp_path,
        pages=4,
        batches=[(1, 2), (3, 4)],
        pdf_options=PICTURES if picture else None,
    ) as run:
        _book(run, picture=picture)
        repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
        with pytest.raises(ValueError, match="unforeseen"):
            run.extract()
            run.finish_review(run.review_pictures())
        repair()
        document, execution = run.state()
        assert (document.status, execution.status) == ("error", "failed")
        offered = run.service().job_projection("synthetic")["assembly_recovery"]
        assert offered["call"]["tool"] == "carlina_document_recover"

        service = _service(run)
        inspected = service.run(run.execution_id)
        assert inspected["ready"] is True
        assert inspected["pictures"] == int(picture)
        revision = inspected["snapshot_revision"]
        preview = service.run(run.execution_id, "preview", expected_revision=revision)
        request = {
            "expected_revision": revision,
            "preview_token": preview["preview_token"],
            "idempotency_key": "rescue",
        }
        applied = service.run(run.execution_id, "apply", **request)
        if picture:
            assert applied["state"] == "queued"
            assert run.state()[0].status == "error"
            assert (
                service.run(run.execution_id, "apply", **request)["state"] == "queued"
            )
            assert run.work_off()["status"] == "completed"
            applied = service.run(run.execution_id, "apply", **request)
        assert applied["state"] == "completed"
        document, execution = run.state()
        assert document.status == "completed"
        assert document.error_message is None
        assert execution.status == "failed"
        _check_repaired(document)
        successor = db.session.get(McpExecution, applied["new_execution_id"])
        assert successor is not None
        assert successor.status == "completed"
        if picture:
            assert '<img alt="Map" src="/uploads/1/' in document.output_html
            assert document.settings["image_crops"]


def test_corrections_from_the_picture_review_survive_a_recovery(
    illustrated, monkeypatch
):
    _book(illustrated, picture=True)
    illustrated.extract()

    def correct(review):
        (image,) = review[0]["images"]
        image["bbox"] = [200, 200, 600, 600]

    payload = illustrated.review_pictures(correct)
    repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
    with pytest.raises(ValueError, match="unforeseen"):
        illustrated.finish_review(payload)
    repair()
    fetched = _service(illustrated).run(
        illustrated.execution_id, "fetch", page_numbers=[1]
    )
    assert 'src="[200.0, 200.0, 600.0, 600.0]"' in fetched["pages"][0]["html"]


def test_a_caption_from_the_picture_review_survives_a_recovery(
    illustrated, monkeypatch
):
    illustrated.answers = {
        1: page_html(
            '<p>One.</p><p><a href="#x"><img src="[100, 100, 500, 500]"/></a></p>'
            '<p id="x">Two.</p>'
        )
    }
    illustrated.extract()

    def add_caption(review):
        (image,) = review[0]["images"]
        image["caption"] = "The gate"

    payload = illustrated.review_pictures(add_caption)
    repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
    with pytest.raises(ValueError, match="unforeseen"):
        illustrated.finish_review(payload)
    repair()
    fetched = _service(illustrated).run(
        illustrated.execution_id, "fetch", page_numbers=[1]
    )
    assert "<figcaption>The gate</figcaption>" in fetched["pages"][0]["html"]


def test_a_picture_deleted_in_the_review_stays_deleted(illustrated, monkeypatch):
    illustrated.answers = {
        1: page_html(
            '<p>One.</p><p><img src="[100, 100, 300, 300]"/></p>'
            '<p>Two.</p><p><img src="[400, 400, 600, 600]"/></p>'
        )
    }
    illustrated.extract()

    def correct(review):
        first, second = review[0]["images"]
        first["keep"] = False
        second["bbox"] = [400, 400, 700, 700]

    payload = illustrated.review_pictures(correct)
    repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
    with pytest.raises(ValueError, match="unforeseen"):
        illustrated.finish_review(payload)
    repair()
    fetched = _service(illustrated).run(
        illustrated.execution_id, "fetch", page_numbers=[1]
    )
    html = fetched["pages"][0]["html"]
    assert html.count("<img") == 1
    assert 'src="[400.0, 400.0, 700.0, 700.0]"' in html


def _recover(run, key):
    service = _service(run)
    revision = service.run(run.execution_id)["snapshot_revision"]
    preview = service.run(run.execution_id, "preview", expected_revision=revision)
    return service.run(
        run.execution_id,
        "apply",
        expected_revision=revision,
        preview_token=preview["preview_token"],
        idempotency_key=key,
    )


@pytest.fixture
def stranded(illustrated, monkeypatch):
    """A book with a picture whose last step failed."""

    _book(illustrated, picture=True)
    illustrated.extract()
    payload = illustrated.review_pictures()
    repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
    with pytest.raises(ValueError, match="unforeseen"):
        illustrated.finish_review(payload)
    repair()
    return illustrated


@pytest.mark.parametrize("step", ["picture", "page"])
def test_a_picture_that_cannot_be_written_stops_the_recovery(
    stranded, monkeypatch, step
):
    def full(*_args, **_kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    def refused(*_args, **_kwargs):
        raise image_crops.ImageCropError("Could not retain the page.")

    with monkeypatch.context() as patched:
        if step == "picture":
            patched.setattr(image_crops.Image.Image, "save", full)
        else:
            patched.setattr(image_crops, "retain_source_png", refused)
        assert _recover(stranded, "first")["state"] == "queued"
        assert stranded.work_off()["status"] == "failed"
    assert stranded.state()[0].status == "error"
    assert _recover(stranded, "second")["state"] == "queued"
    assert stranded.work_off()["status"] == "completed"
    assert 'src="/uploads/1/' in stranded.state()[0].output_html


@pytest.mark.parametrize("step", ["second picture", "document"])
def test_a_failed_recovery_leaves_no_pictures_behind(
    illustrated, monkeypatch, tmp_path, step
):
    illustrated.answers = {
        1: page_html(
            '<p>One.</p><img src="[100, 100, 300, 300]"/>'
            '<img src="[400, 400, 600, 600]"/>'
        )
    }
    illustrated.extract()
    payload = illustrated.review_pictures()
    repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
    with pytest.raises(ValueError, match="unforeseen"):
        illustrated.finish_review(payload)
    repair()
    before = set(tmp_path.rglob("extracted_*.png"))
    save = image_crops.Image.Image.save
    saved = []

    def save_once(image, *args, **kwargs):
        if saved:
            raise OSError(errno.ENOSPC, "No space left on device")
        saved.append(args)
        return save(image, *args, **kwargs)

    def refuse(*_args, **_kwargs):
        raise ValueError("something unforeseen")

    _recover(illustrated, "first")
    with monkeypatch.context() as patched:
        if step == "document":
            patched.setattr(assembly_recovery, "semantic_settings", refuse)
        else:
            patched.setattr(image_crops.Image.Image, "save", save_once)
        assert illustrated.work_off()["status"] == "failed"
    assert set(tmp_path.rglob("extracted_*.png")) == before
    _recover(illustrated, "second")
    assert illustrated.work_off()["status"] == "completed"
    assert len(set(tmp_path.rglob("extracted_*.png")) - before) == 2


def test_a_recovered_picture_is_cut_from_the_page_the_agent_saw(stranded):
    document, _ = stranded.state()
    document.settings = {**document.settings, "crop_box": [0.5, 0.5, 1.0, 1.0]}
    db.session.commit()
    seen = []
    original = PdfParser._render_page_to_png

    def render(self, page, crop_box=None):
        seen.append(crop_box)
        return original(self, page, crop_box)

    with patch.object(PdfParser, "_render_page_to_png", render):
        _recover(stranded, "first")
        assert stranded.work_off()["status"] == "completed"
    assert seen == [None]


def test_a_failed_picture_job_says_so_and_a_new_key_starts_another(
    illustrated, monkeypatch
):
    _book(illustrated, picture=True)
    illustrated.extract()
    payload = illustrated.review_pictures()
    repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
    with pytest.raises(ValueError, match="unforeseen"):
        illustrated.finish_review(payload)
    repair()

    def apply(key):
        service = _service(illustrated)
        revision = service.run(illustrated.execution_id)["snapshot_revision"]
        preview = service.run(
            illustrated.execution_id, "preview", expected_revision=revision
        )
        return service.run(
            illustrated.execution_id,
            "apply",
            expected_revision=revision,
            preview_token=preview["preview_token"],
            idempotency_key=key,
        )

    original = PdfParser._render_page_to_png

    def unreadable(*_args, **_kwargs):
        raise RuntimeError("/private/path/of/the/page")

    monkeypatch.setattr(PdfParser, "_render_page_to_png", unreadable)
    assert apply("first")["state"] == "queued"
    assert illustrated.work_off()["status"] == "failed"
    with pytest.raises(DocProcessorMcpServiceError) as failed:
        apply("first")
    assert failed.value.code == "recovery_failed"
    assert "private" not in failed.value.detail
    assert illustrated.state()[0].status == "error"

    monkeypatch.setattr(PdfParser, "_render_page_to_png", original)
    assert apply("second")["state"] == "queued"
    read_status = illustrated.queue.get_status

    def finish_first(job_id):
        """The worker finishes while the repeated call is still being answered."""

        monkeypatch.setattr(illustrated.queue, "get_status", read_status)
        illustrated.work_off()
        return read_status(job_id)

    monkeypatch.setattr(illustrated.queue, "get_status", finish_first)
    assert apply("second")["state"] == "completed"
    assert illustrated.state()[0].status == "completed"


def test_a_run_whose_replay_was_refused_is_offered_recovery(plain):
    _book(plain)
    for _ in range(2):
        assert plain.poll() is None
        plain.answer_all()
    document, _ = plain.state()
    assert suspend_execution(
        document.id,
        plain.execution_id,
        "initial",
        {"error_code": "recovery_replay_conflict"},
    )
    product = plain.service().job_projection("synthetic")
    assert product["recovery"]["resumable"] is False
    assert product["recovery"]["call"]["tool"] == "carlina_document_recover"
    assert product["assembly_recovery"]["supported"] is True
    assert _service(plain).run(plain.execution_id)["ready"] is True


def test_a_run_that_left_pages_out_is_recovered_without_them(tmp_path, monkeypatch):
    with passive_run(
        tmp_path,
        pages=5,
        batches=[(1, 2), (3, 5)],
        pdf_options={"excluded_pages": [2, 4]},
    ) as run:
        run.answers = {1: page_html("<p>Page one.</p>")}
        repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
        with pytest.raises(ValueError, match="unforeseen"):
            run.extract()
        repair()
        inspected = _service(run).run(run.execution_id)
        assert inspected["ready"] is True
        assert inspected["validated_pages"] == 3
        assert inspected["excluded_pages"] == [3, 5]


def test_a_run_with_an_open_page_is_not_recoverable(plain, monkeypatch):
    _book(plain)
    assert plain.poll() is None
    plain.answer_all()
    document, execution = plain.state()
    worker._mark_document_error(
        document.id,
        ValueError("something unforeseen"),
        payload={"mcp_execution_id": execution.id},
        job_id="initial",
    )
    assert "assembly_recovery" not in plain.service().job_projection("synthetic")
    with pytest.raises(DocProcessorMcpServiceError) as refused:
        _service(plain).run(plain.execution_id)
    assert refused.value.code == "recovery_incomplete"


def test_a_checkpoint_from_an_older_version_does_not_block_recovery(plain, monkeypatch):
    _book(plain)
    repair = _break_last_step(monkeypatch, ValueError("something unforeseen"))
    with pytest.raises(ValueError, match="unforeseen"):
        plain.extract()
    repair()
    document, _ = plain.state()
    state = dict(document.settings["pdf_state"])
    state["html_parts"] = [page_html("<p>Page one, cut short.</p>"), None, None, None]
    document.settings = {**document.settings, "pdf_state": state}
    db.session.commit()
    fetched = _service(plain).run(plain.execution_id, "fetch", page_numbers=[1])
    assert "First rule" in fetched["pages"][0]["html"]


def test_a_finished_managed_run_is_kept_when_the_pause_comes_too_late(
    plain, monkeypatch
):
    document, _ = plain.state()
    settings = {**document.settings, "active_job_id": "managed"}
    for key in ("mcp_execution_id", "mcp_execution_mode"):
        settings.pop(key)
    document.settings = settings
    document.status = "pausing"
    db.session.commit()
    assert worker._reserve_document_result_persistence(document, {}, "managed")
    db.session.rollback()
    assert worker._mark_document_error(
        "synthetic", ValueError("too late"), payload={}, job_id="managed"
    )
    assert plain.state()[0].status == "error"

"""The pending image review writes only what the reviewer changed."""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from PIL import Image
from test_doc_processor_projects import (
    FakeQueue,
    ProcessedDocument,
    User,
    _make_app,
    db,
    routes,
)

ImageReviewError = routes.ImageReviewError
apply_image_review = routes.apply_image_review
build_page_image_payload = routes._build_pending_page_image_payload
normalize_image_review_payload = routes._normalize_pending_image_review_payload

RICH = (
    '<main><figure><img src="[100, 100, 400, 400]"/><figcaption><em>Fig. 1.</em> The '
    "<ruby>漢字<rt>かんじ</rt></ruby> gate, 10<sup>3</sup> years"
    '<a href="#fn3" role="doc-noteref"><sup>3</sup></a></figcaption></figure></main>'
)
PANELS = (
    '<main><figure><img src="[1, 1, 9, 9]"/><img src="[1, 11, 9, 19]"/>'
    "<figcaption>Two panels</figcaption></figure></main>"
)
PLAIN = '<main><figure><img src="[1, 1, 9, 9]"/><figcaption>Teh gate</figcaption></figure></main>'


@pytest.fixture
def load(tmp_path):
    """Return the images of one page exactly as the review dialog receives them."""

    def _load(html: str) -> list[dict]:
        (tmp_path / "page.png").write_bytes(b"png")
        pages = build_page_image_payload(
            [html], [tmp_path / "page.png"], uploads_dir=tmp_path
        )
        return deepcopy(pages[0]["images"])

    return _load


def _submit(html: str, images: list[dict]) -> str:
    pages, error = normalize_image_review_payload(
        [{"page_index": 0, "images": images}], [html]
    )
    assert error is None
    assert pages is not None
    return apply_image_review(html, pages[0]["images"])


def _caption(html: str) -> str:
    return BeautifulSoup(html, "html.parser").find("figcaption").decode_contents()


@pytest.mark.parametrize(
    "html", [RICH, PANELS, PLAIN, "<main><img src='[0.1,0.1,0.4,0.4]'></main>"]
)
def test_an_unedited_review_leaves_the_page_as_it_was(load, html):
    assert _submit(html, load(html)) == html


def test_a_missing_caption_field_means_unchanged(load):
    images = load(RICH)
    del images[0]["caption"]
    images[0]["bbox"] = [50, 50, 500, 500]
    result = _submit(RICH, images)
    assert _caption(result) == _caption(RICH)
    assert 'src="[50.0, 50.0, 500.0, 500.0]"' in result


def test_an_edit_inside_plain_words_keeps_the_markup_around_them(load):
    images = load(RICH)
    images[0]["caption"] = images[0]["caption"].replace("gate", "old gate")
    assert _caption(_submit(RICH, images)) == _caption(RICH).replace("gate", "old gate")


def test_an_edit_inside_emphasis_stays_inside_it(load):
    images = load(RICH)
    images[0]["caption"] = images[0]["caption"].replace("Fig. 1.", "Fig. 12.")
    assert "<em>Fig. 12.</em>" in _submit(RICH, images)


@pytest.mark.parametrize(
    "edit",
    [
        lambda text: text.replace("漢字", "漢詩"),
        lambda text: text[:-1] + "4",
        lambda text: "A new caption",
        lambda text: "",
    ],
    ids=["ruby base", "note marker", "whole caption", "emptied"],
)
def test_an_edit_that_would_break_the_markup_is_refused(load, edit):
    images = load(RICH)
    images[0]["caption"] = edit(images[0]["caption"])
    with pytest.raises(ImageReviewError, match="finished document"):
        _submit(RICH, images)


def test_plain_captions_can_be_corrected_emptied_and_added(load):
    images = load(PLAIN)
    images[0]["caption"] = "The gate"
    assert _caption(_submit(PLAIN, images)) == "The gate"
    images[0]["caption"] = ""
    assert "figcaption" not in _submit(PLAIN, images)
    bare = '<main><figure><img src="[1, 1, 9, 9]"/></figure></main>'
    images = load(bare)
    images[0]["caption"] = "The gate"
    assert _caption(_submit(bare, images)) == "The gate"


def test_removing_one_panel_keeps_the_other_and_the_caption(load):
    images = load(PANELS)
    images[0]["keep"] = False
    soup = BeautifulSoup(_submit(PANELS, images), "html.parser")
    assert [img["src"] for img in soup.find_all("img")] == ["[1, 11, 9, 19]"]
    assert soup.find("figcaption").get_text() == "Two panels"
    images[1]["keep"] = False
    assert _submit(PANELS, images) == "<main></main>"


def test_removing_the_image_of_a_figure_with_a_table_keeps_the_table(load):
    html = (
        '<figure><img src="[1, 1, 9, 9]"/><table><tr><td>1</td></tr></table></figure>'
    )
    images = load(html)
    images[0]["keep"] = False
    assert (
        _submit(html, images) == "<figure><table><tr><td>1</td></tr></table></figure>"
    )


def test_a_caption_edited_on_one_panel_is_not_reverted_by_the_next(load):
    images = load(PANELS)
    assert images[0]["figure_idx"] == images[1]["figure_idx"] == 0
    images[0]["caption"] = "Both panels"
    assert _caption(_submit(PANELS, images)) == "Both panels"
    images[1]["caption"] = "Other panels"
    with pytest.raises(ImageReviewError, match="share its caption"):
        _submit(PANELS, images)


def test_a_caption_for_an_image_without_a_figure_is_kept(load):
    alone = '<main><p>Before.</p><p><img src="[1, 1, 9, 9]"/></p><p>After.</p></main>'
    images = load(alone)
    images[0]["caption"] = "The gate"
    assert _submit(alone, images) == (
        '<main><p>Before.</p><figure><img src="[1, 1, 9, 9]"/>'
        "<figcaption>The gate</figcaption></figure><p>After.</p></main>"
    )
    inline = '<main><p>See <img src="[1, 1, 9, 9]"/> here.</p></main>'
    images = load(inline)
    images[0]["caption"] = "The gate"
    assert _submit(inline, images) == (
        '<main><p>See  here.</p><figure><img src="[1, 1, 9, 9]"/>'
        "<figcaption>The gate</figcaption></figure></main>"
    )


IMG = '<img src="[1, 1, 9, 9]"/>'
CAPTION = "<figcaption>The gate</figcaption></figure>"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (
            f'<p><a href="#full">{IMG}</a></p>',
            f'<figure><a href="#full">{IMG}</a>{CAPTION}',
        ),
        (
            f'<p>See <a href="#full" id="link">{IMG} the plan</a>.</p>',
            (
                '<p>See <a href="#full" id="link"> the plan</a>.</p>'
                f'<figure><a href="#full">{IMG}</a>{CAPTION}'
            ),
        ),
        (f'<p id="picture">{IMG}</p>', f'<figure id="picture">{IMG}{CAPTION}'),
        (
            f'<p id="picture"><span id="inner">{IMG}</span></p>',
            f'<figure id="picture"><span id="inner">{IMG}</span>{CAPTION}',
        ),
    ],
)
def test_a_new_caption_keeps_the_links_from_and_to_the_image(load, before, after):
    images = load(f"<main>{before}</main>")
    images[0]["caption"] = "The gate"
    assert _submit(f"<main>{before}</main>", images) == f"<main>{after}</main>"


def test_the_length_limit_applies_to_edited_captions_only(load):
    html = PLAIN.replace("Teh gate", "x" * 2_500)
    images = load(html)
    assert _submit(html, images) == html
    images[0]["caption"] = "y" * 2_500
    with pytest.raises(ImageReviewError, match="2000"):
        _submit(html, images)


def test_the_review_shows_the_whole_page_where_it_would_be_saved(tmp_path):
    Image.new("RGB", (600, 800)).save(tmp_path / "page.png")
    html = "<main><img src='[100, 100, 200, 101]'/><img src='[100, 100, 200, 200]'/></main>"
    (page,) = build_page_image_payload(
        [html], [tmp_path / "page.png"], uploads_dir=tmp_path
    )
    assert [image["bbox"] for image in page["images"]] == [
        [0, 0, 1000, 1000],
        [100, 100, 200, 200],
    ]


def test_an_added_box_gets_an_index_that_no_image_on_the_page_has(tmp_path):
    html = '<main><img src="[1, 1, 9, 9]"/><img alt="no box"/></main>'
    (tmp_path / "page.png").write_bytes(b"png")
    page = build_page_image_payload(
        [html], [tmp_path / "page.png"], uploads_dir=tmp_path
    )[0]
    assert page["next_img_idx"] == 2
    added = {"img_idx": 2, "bbox": [20, 20, 90, 90], "caption": "New", "keep": True}
    soup = BeautifulSoup(_submit(html, [*page["images"], added]), "html.parser")
    assert [img.get("src") for img in soup.find_all("img")] == [
        "[1, 1, 9, 9]",
        None,
        "[20.0, 20.0, 90.0, 90.0]",
    ]


def test_the_route_stores_no_page_when_one_edit_is_refused(tmp_path):
    app = _make_app(str(tmp_path))
    uploads = tmp_path / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    (uploads / "test.pdf").write_bytes(b"%PDF")
    (uploads / "page.png").write_bytes(b"png")
    with app.app_context():
        db.create_all()
        db.session.add(User(id=1, email="p@example.test", password_hash="x"))
        document = ProcessedDocument(
            user_id=1,
            filename="test.pdf",
            file_path="/uploads/test.pdf",
            status="reviewing_images",
            settings={
                "pdf_state": {
                    "phase": "PAUSED_IMAGE_REVIEW",
                    "included_pages": [0, 1],
                    "html_parts": [PLAIN, RICH],
                    "png_paths": [str(uploads / "page.png")] * 2,
                }
            },
        )
        db.session.add(document)
        db.session.commit()
        queue = FakeQueue()

        def call(method, view, body=None):
            with (
                app.test_request_context("/x", method=method, json=body),
                patch.object(routes, "current_user", SimpleNamespace(id=1)),
                patch.object(routes, "_get_task_queue", return_value=queue),
                patch.object(routes, "_ensure_workers"),
            ):
                return app.make_response(view.__wrapped__(document.id))

        pages = call("GET", routes.get_pdf_images).get_json()
        edited = deepcopy(pages)
        edited[0]["images"][0]["caption"] = "The gate"
        edited[1]["images"][0]["caption"] = "Flat"
        refused = call("PUT", routes.update_pdf_images, edited)
        assert refused.status_code == 400
        assert refused.get_json()["error"].startswith("Page 2: ")
        db.session.expire_all()
        assert document.settings["pdf_state"]["html_parts"] == [PLAIN, RICH]
        assert document.status == "reviewing_images"

        assert call("PUT", routes.update_pdf_images, pages).status_code == 200
        db.session.expire_all()
        assert document.settings["pdf_state"]["html_parts"] == [PLAIN, RICH]
        assert len(queue.enqueued) == 1
        db.session.remove()
        db.engine.dispose()

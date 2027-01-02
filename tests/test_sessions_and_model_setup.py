"""What happens when a session ends, and what a new key or model is good for."""

from __future__ import annotations

import os
from importlib import import_module
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
import test_doc_processor_entered_choices as choices
from flask import Flask
from flask_login import LoginManager, login_required
from werkzeug.security import generate_password_hash

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

db = choices.db
_ROOT = choices._routes.__name__.partition(".")[0]
_auth = import_module(f"{_ROOT}.auth")
_llm = import_module(f"{_ROOT}.llm_routes")
_models = import_module(f"{_ROOT}.models")
_settings = import_module(f"{_ROOT}.settings_frontend")
_encryption = import_module(f"{_ROOT}.core.encryption")


@pytest.fixture
def application(tmp_path: Path) -> Iterator[Flask]:
    app = Flask(__name__, instance_path=str(tmp_path))
    app.config.update(
        SECRET_KEY="synthetic-sessions",
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path / 'a.db'}",
    )
    db.init_app(app)
    app.extensions["carlina_encryption"] = _encryption.EncryptionService(
        _encryption.InstallationKeyStore.ephemeral()
    )
    manager = LoginManager(app)
    manager.login_view = "login"  # pyright: ignore[reportAttributeAccessIssue]
    manager.user_loader(lambda user_id: db.session.get(_models.User, int(user_id)))
    manager.unauthorized_handler(_auth.sign_in_needed)
    app.add_url_rule("/", "index", lambda: "home")
    app.add_url_rule("/login", "login", lambda: "sign in")
    for rule in ("/documents/<name>", "/api/<name>", "/addons/x/api/<name>"):
        app.add_url_rule(
            rule, rule, login_required(lambda name: name), methods=["GET", "POST"]
        )
    with app.app_context():
        db.create_all()
        password_hash = generate_password_hash("synthetic-pass")
        db.session.add(
            _models.User(id=1, email="reader@example.test", password_hash=password_hash)
        )
        db.session.add(
            _models.LLMProvider(id=3, name="openai", supports_custom_models=True)
        )
        db.session.commit()
        yield app


@pytest.mark.parametrize("path", ["/api/things", "/addons/x/api/things"])
def test_a_program_is_told_that_its_session_has_ended(
    application: Flask, path: str
) -> None:
    answer = application.test_client().get(path)

    assert answer.status_code == 401
    assert answer.headers["X-Carlina-Session"] == "ended"
    assert answer.get_json()["code"] == "signed-out"


def test_a_person_comes_back_to_the_page_after_signing_in(application: Flask) -> None:
    client = application.test_client()

    asked = client.get("/documents/a?page=3")
    sent = client.post("/documents/a")
    download = client.get("/api/file", headers={"Accept": "text/html,*/*"})

    assert asked.status_code == sent.status_code == download.status_code == 302
    assert asked.location == "/login?next=%2Fdocuments%2Fa%3Fpage%3D3"
    assert sent.location == "/login"
    assert download.location.startswith("/login")


@pytest.mark.parametrize(
    ("wanted", "reached"),
    [
        ("/documents/a?page=3", "/documents/a?page=3"),
        ("https://elsewhere.test/", "/"),
        ("//elsewhere.test/", "/"),
        ("/\\elsewhere.test/", "/"),
        ("/a\r\nSet-Cookie: x", "/"),
        ("/api/things", "/"),
        ("/logout", "/"),
        ("/logout#top", "/"),
        ("/documents/a#note-2", "/documents/a#note-2"),
        ("", "/"),
    ],
)
def test_only_pages_of_the_application_are_reached_after_signing_in(
    application: Flask, wanted: str, reached: str
) -> None:
    with application.test_request_context("/login", query_string={"next": wanted}):
        assert _auth.page_after_sign_in() == reached


def _call(
    application: Flask, view: Any, body: dict[str, Any], *, admin: bool = True
) -> tuple[Any, int]:
    user = SimpleNamespace(id=1, is_admin=admin)
    while hasattr(view, "__wrapped__"):
        view = view.__wrapped__
    with (
        application.test_request_context(json=body),
        patch.object(_llm, "current_user", user),
    ):
        answer = view()
    response, status = answer if isinstance(answer, tuple) else (answer, 200)
    return response.get_json(), status


def test_the_first_key_is_used_and_a_second_one_waits(application: Flask) -> None:
    for name in ("first", "second"):
        body = {"provider_id": 3, "name": name, "api_key": "synthetic"}
        assert _call(application, _llm.create_api_key, body)[1] in {200, 201}

    stored = {key.name: key.is_active for key in _models.ApiKey.query.all()}
    assert stored == {"first": True, "second": False}


@pytest.mark.parametrize(
    ("admin", "released", "active"),
    [(False, False, True), (True, False, False), (True, True, True)],
)
def test_a_model_of_ones_own_can_be_used_at_once(
    application: Flask, *, admin: bool, released: bool, active: bool
) -> None:
    answer, status = _call(
        application,
        _llm.add_manual_model,
        {
            "provider_id": 3,
            "model_string": "m",
            "display_name": "M",
            "is_active": released,
        },
        admin=admin,
    )

    assert status == 201, answer
    assert _models.LLMModel.query.one().is_active is active


def test_a_catalogue_update_keeps_what_was_set_by_hand(application: Flask) -> None:
    db.session.add_all(
        [
            _models.LLMModel(
                provider_id=3, model_id="gpt-9", display_name="Our favourite"
            ),
            _models.ApiKey(
                provider_id=3, name="k", api_key="synthetic", is_active=True
            ),
        ]
    )
    db.session.commit()
    known = {
        "gpt-9": {"supports_reasoning": True},
        "gpt-9-mini": {"mode": "chat"},
        "picture-9": {"mode": "image_generation"},
    }
    catalogue = SimpleNamespace(
        get_valid_models=lambda **_options: list(known),
        get_model_info=known.get,
        supports_vision=lambda _model: False,
    )
    with (
        patch.object(_llm, "litellm", catalogue),
        patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic"}),
    ):
        answer, status = _call(
            application, _llm.sync_models_from_litellm, {"provider_id": 3}
        )

    assert status == 200, answer
    stored = {model.model_id: model for model in _models.LLMModel.query}
    assert "picture-9" not in stored
    assert "gpt-9-mini" in stored
    assert stored["gpt-9"].display_name == "Our favourite"
    assert stored["gpt-9"].supports_reasoning
    assert "medium" in stored["gpt-9"].supported_reasoning_levels.split(",")
    assert "xhigh" not in stored["gpt-9"].supported_reasoning_levels.split(",")


def test_providers_have_the_names_that_people_know() -> None:
    assert _models.LLMProvider(name="openai").label == "OpenAI"
    assert _models.LLMProvider(name="my_server").label == "My Server"
    assert _models.LLMProvider(name="openai", display_name="Work").label == "Work"

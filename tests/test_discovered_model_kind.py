"""A model that an endpoint offers keeps its kind when it is put to use."""

from __future__ import annotations

from importlib import import_module
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
import test_doc_processor_entered_choices as choices
from flask import Flask

if TYPE_CHECKING:
    from pathlib import Path

db = choices.db
_ROOT = choices._routes.__name__.partition(".")[0]
_routes = import_module(f"{_ROOT}.llm_routes")
_models = import_module(f"{_ROOT}.models")


@pytest.mark.parametrize(
    ("offered", "stored"),
    [("embedding", "embedding"), ("chat", "chat"), (None, "chat"), ("other", "chat")],
)
def test_an_offered_model_keeps_its_kind(
    tmp_path: Path, offered: str | None, stored: str
) -> None:
    application = Flask(__name__, instance_path=str(tmp_path))
    application.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{tmp_path / 'a.db'}"
    db.init_app(application)
    body: dict[str, Any] = {
        "provider_id": 3,
        "model_id": "stub/m",
        "display_name": "m",
        "is_active": True,
    }
    if offered is not None:
        body["model_type"] = offered
    user = SimpleNamespace(id=1, is_admin=True)
    with application.app_context():
        db.create_all()
        db.session.add_all(
            [
                _models.User(
                    id=1, email="reader@example.test", password_hash="synthetic"
                ),
                _models.LLMProvider(id=3, user_id=1, name="stub", display_name="Stub"),
            ]
        )
        db.session.commit()
        with (
            application.test_request_context(json=body),
            patch.object(_routes, "current_user", user),
        ):
            activate: Any = _routes.activate_discovered_model
            activate.__wrapped__()
        model = _models.LLMModel.query.one()
        assert (model.model_type, model.is_active) == (stored, True)


def test_the_name_of_an_endpoint_does_not_decide_what_its_models_are(
    tmp_path: Path,
) -> None:
    application = Flask(__name__, instance_path=str(tmp_path))
    application.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{tmp_path / 'a.db'}"
    db.init_app(application)
    offered = {"data": [{"id": "qwen2.5:latest"}, {"id": "nomic-embed-text"}]}
    answer = SimpleNamespace(raise_for_status=lambda: None, json=lambda: offered)
    key = SimpleNamespace(api_base="http://127.0.0.1:9/v1", api_key="not-required")
    found = SimpleNamespace(first=lambda: key)
    keys = SimpleNamespace(query=SimpleNamespace(filter_by=lambda **_by: found))
    with application.app_context():
        db.create_all()
        db.session.add_all(
            [
                _models.User(
                    id=1, email="reader@example.test", password_hash="synthetic"
                ),
                _models.LLMProvider(
                    id=3,
                    user_id=1,
                    name="custom_u1_embedding_server",
                    display_name="Embedding server",
                    provider_kind="openai_compatible",
                ),
            ]
        )
        db.session.commit()
        with (
            application.test_request_context("/?provider_id=3&model_type=all"),
            patch.object(_routes, "current_user", SimpleNamespace(id=1, is_admin=True)),
            patch.object(_routes, "ApiKey", keys),
            patch.object(_routes.requests, "get", return_value=answer),
        ):
            listed: Any = _routes.get_managed_models
            models = listed.__wrapped__().get_json()
    assert {item["name"]: item["model_type"] for item in models} == {
        "qwen2.5:latest": "chat",
        "nomic-embed-text": "embedding",
    }

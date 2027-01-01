"""An agent translates blocks again that already have a translation."""

from __future__ import annotations

from collections.abc import Sequence
from importlib import import_module
from types import SimpleNamespace
from typing import Any

import test_translator_block_workflow_e2e as workflow
from test_translator_block_workflow_e2e import app as app
from test_translator_research_selection import (
    _Manager,
    _provider,
    _selection_for,
    _tool,
)

_translator = workflow.__dict__["_translator"]
_admission = import_module(f"{_translator}.block_admission")
_client = import_module(f"{_translator}.api_client")
_models = import_module(f"{_translator}.models")
_retranslation = import_module(f"{_translator}.retranslation")
_review = import_module(f"{_translator}.scholarly_review")
db = workflow.db

SAME = "<p>The same sentence comes back later in the book.</p>"


class _Agent:
    def __init__(self, application: Any) -> None:
        user, project, self.record, operation, self.plan = workflow._state(
            passive=True, extra_html=f"{SAME}<p>Something else.</p>{SAME}"
        )
        self.harness = workflow._PassiveHarness(application, user, project, operation)
        self._end("cancelled", None)

    def _end(self, state: str, result: Any) -> None:
        workflow._operations.finish_operation(
            self.harness.operation, state, result=result
        )
        db.session.commit()

    def translate(self, block_ids: Sequence[str]) -> int:
        """Translate these blocks, one in each window, and count the packets."""

        harness = self.harness
        profile = workflow._window_execution.execution_profile_from_frozen_phase(
            {
                "model": workflow._workflow_config._external_executor_identity(
                    workflow._PASSIVE_EXECUTOR_PROFILE
                )
            }
        )
        key = f"again-{len(block_ids)}-{harness.operation.id}"
        started: list[Any] = []

        def publish(_project: Any, operation: Any, **_delivery: Any) -> str:
            operation.queue_job_id = key
            db.session.commit()
            started.append(operation)
            return key

        _admission.record_block_translation_job(
            harness.project,
            owner_user_id=harness.user.id,
            source_plan=self.record,
            execution_profile={
                "window_profile": workflow._translator_window_profile(profile),
                "executor_profile": workflow._PASSIVE_EXECUTOR_PROFILE,
            },
            request_payload={},
            idempotency_key=key,
            context_mode="self_contained",
            settings={
                **harness.project.settings,
                "enable_pre_analysis": False,
                "enable_research": False,
            },
            translation_scope={
                "contract_version": "translator-translation-scope-v1",
                "mode": "explicit",
                "block_ids": list(block_ids),
            },
            publish=publish,
        )
        (harness.operation,) = started
        harness.reenter()
        provider = workflow._DeterministicProvider(self.plan, self.record)
        packets = 0
        while True:
            try:
                _operation, result = harness.run()
            except workflow.ExternalWorkPending as pending:
                packets += 1
                claimed, request = harness.claim(pending.work_item_id)
                answer = workflow._generated(
                    provider, claimed.request["source"], request
                )
                harness.submit(claimed, answer)
                harness.reenter()
            else:
                self._end("completed", result)
                return packets

    def versions(self) -> dict[str, int]:
        targets = _models.TranslationTargetBlockActive.query.populate_existing()
        return {
            target.block_id: target.version
            for target in targets.filter_by(source_plan_id=self.record.id)
        }


def test_an_agent_translates_several_translated_blocks_again(app: Any) -> None:
    agent = _Agent(app)
    first, _between, last = passage = [block.id for block in agent.plan.blocks[-3:]]
    assert agent.translate([last]) == 1
    # The first packet quotes the translation that the last window then replaces.
    assert agent.translate(passage) == 3
    quoted = (
        _models.TranslationWindowAttempt.query.filter_by(
            operation_id=agent.harness.operation.id, window_order=1
        )
        .one()
        .context_manifest_json
    )
    assert last in str([item for item in quoted if "precedent" in item["type"]])
    assert agent.translate(passage) == 3
    versions = agent.versions()
    assert [versions[item] for item in passage] == [2, 2, 3]
    assert set(versions) == {first, *passage}


def test_carlina_researches_a_retranslation_that_an_agent_starts(app: Any) -> None:
    user, project, _record, operation, plan = workflow._state()
    workflow._operations.finish_operation(operation, "completed", result={})
    app.addon_manager = _Manager([_tool("tool.search", "search")], [_provider("alpha")])
    project.settings = {
        **project.settings,
        "analyzer_model": "e2e-provider/chat",
        "researcher_model": "e2e-provider/chat",
        "research_tool_selections": [_selection_for("tool.search", "alpha")],
    }
    wanted = plan.blocks[1].id
    request = _review.create_retranslation_request(
        project,
        scope={"kind": "blocks", "block_ids": [wanted]},
        custom_prompt=None,
        annotation_profile="none",
        research_choice="fresh_document",
        dossier_revision_id=None,
        rationale=None,
        idempotency_key="with-research",
        actor=_review.ReviewActor("owner", user.id),
    )
    db.session.commit()
    context = SimpleNamespace(
        application=app,
        get_task_queue=lambda _addon: SimpleNamespace(
            enqueue=lambda _task, _payload: "job-1"
        ),
        ensure_worker_pool=lambda *_args, **_options: None,
    )
    client = _client.TranslatorClient(context, {"current_user_id": user.id})
    client.start_block_translation(project.id, retranslation_request_id=request["id"])
    started = db.session.get(_models.TranslationRetranslationRequest, request["id"])
    config = (
        _models.TranslationBlockWorkflowConfig.query.filter_by(
            operation_id=started.operation_id
        )
        .one()
        .config_json
    )
    assert config["translation_scope"]["block_ids"] == [wanted]
    (tool,) = config["research"]["selected"]["tool_declarations"]
    assert (tool["tool_id"], tool["provider_id"]) == ("tool.search", "alpha")


def test_an_agent_sees_all_blocks_that_a_request_names(app: Any) -> None:
    passages = "".join(f"<p>Passage {number}.</p>" for number in range(60))
    user, project, _record, _operation, plan = workflow._state(extra_html=passages)
    wanted = [block.id for block in plan.blocks[-60:]]
    _review.create_retranslation_request(
        project,
        scope={"kind": "blocks", "block_ids": wanted},
        custom_prompt=None,
        annotation_profile="none",
        research_choice="await_external",
        dossier_revision_id=None,
        rationale=None,
        idempotency_key="many-blocks",
        actor=_review.ReviewActor("owner", user.id),
    )
    db.session.commit()
    (listed,) = _retranslation.open_requests(project)
    assert listed["block_count"] == 60
    assert sorted(listed["block_ids"]) == sorted(wanted)

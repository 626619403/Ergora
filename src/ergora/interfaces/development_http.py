"""Formal development task, handoff download, template, and draft HTTP routes."""

import hashlib
import shutil
import tempfile
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query
from fastapi import Path as PathParameter
from fastapi.responses import StreamingResponse
from pydantic import Field
from starlette.background import BackgroundTask

import ergora.development.application as tasks
import ergora.development.drafts as drafts
import ergora.development.handoff as handoff
import ergora.native.compiler as native_compiler
import ergora.native.resources as native_resources
from ergora.development import envelopes as task_envelopes
from ergora.interfaces.http_models import Payload, RevisionPayload
from ergora.storage.state import State


class TaskDefinitionPayload(Payload):
    definition: dict
    revision: int = Field(strict=True, ge=1)


class TaskCreationPayload(TaskDefinitionPayload):
    preview_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    prepare_sha256: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class TaskResumePayload(Payload):
    revision: int = Field(strict=True, ge=1)
    intent_sha256: str = Field(pattern="^[0-9a-f]{64}$")


class TaskStartPayload(Payload):
    revision: int = Field(strict=True, ge=1)
    creation_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TaskResumeStartPayload(TaskResumePayload):
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TaskRunDecisionPayload(Payload):
    revision: int = Field(strict=True, ge=1)
    run_id: str = Field(min_length=1, max_length=128)
    confirm: bool = Field(strict=True)
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TaskApprovePayload(TaskRunDecisionPayload):
    plan_sha256: str = Field(pattern="^[0-9a-f]{64}$")


class TaskWorkPriorityPayload(TaskRunDecisionPayload):
    plan_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    work_unit_id: str = Field(pattern="^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")


WorkPriorityDecisionId = Annotated[str, PathParameter(pattern="^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")]


class TaskResumeDecisionPayload(TaskResumeStartPayload):
    confirm: bool = Field(strict=True)


class TaskCancelPayload(Payload):
    revision: int = Field(strict=True, ge=1)
    run_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=1000)
    confirm: bool = Field(strict=True)
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TaskExportPayload(Payload):
    revision: int = Field(strict=True, ge=1)
    run_id: str = Field(min_length=1, max_length=128)
    candidate_sha: str = Field(pattern="^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
    branch: str = Field(min_length=1, max_length=1024)
    confirm: bool = Field(strict=True)
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TaskHandoffPayload(Payload):
    run_id: str = Field(min_length=1, max_length=128)
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class DraftPayload(RevisionPayload):
    id: str
    kind: str
    input: dict


def build_development_router(state: State) -> APIRouter:
    router = APIRouter()

    @router.get("/api/projects/{project_id}/tasks")
    def formal_tasks(project_id: str, limit: int = 50, after: str | None = None):
        return tasks.listing(state, project_id, limit=limit, after=after)

    @router.post("/api/projects/{project_id}/tasks/prepare")
    def prepare_formal_task(project_id: str, body: TaskDefinitionPayload):
        return tasks.prepare(state, project_id, body.definition, body.revision)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/preparation")
    def formal_task_preparation(project_id: str, task_id: str,
                                prepare_sha256: str | None = None, preview_sha256: str | None = None):
        if prepare_sha256 is not None or preview_sha256 is not None:
            if prepare_sha256 is None or preview_sha256 is None:
                raise ValueError("Select both the original preparation and prepared preview digests")
            return tasks.preparation_readiness(state, project_id, task_id,
                                               prepare_sha256=prepare_sha256, preview_sha256=preview_sha256)
        return tasks.preparation(state, project_id, task_id)

    @router.post("/api/projects/{project_id}/tasks/preview")
    def preview_formal_task(project_id: str, body: TaskDefinitionPayload):
        snapshot = tasks.preview(state, project_id, body.definition, body.revision)
        if snapshot["status"] == "preview":
            document = snapshot["files"]["task.spec.json"]
            if "context" in document:
                snapshot["selected_context"] = task_envelopes.selected_context(document)
        return snapshot

    @router.post("/api/projects/{project_id}/tasks")
    def create_formal_task(project_id: str, body: TaskCreationPayload):
        return tasks.create(state, project_id, body.definition, body.revision, body.preview_sha256,
                            prepare_sha256=body.prepare_sha256)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/creation")
    def formal_task_creation(project_id: str, task_id: str):
        return tasks.creation(state, project_id, task_id)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/status")
    def formal_task_status(project_id: str, task_id: str, run_id: str | None = None, timeout: int = 20):
        return tasks.status(state, project_id, task_id, run_id=run_id, timeout=timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/plan")
    def formal_task_plan(project_id: str, task_id: str, run_id: str, plan_sha256: str, timeout: int = 20):
        return tasks.plan(state, project_id, task_id, run_id=run_id, plan_sha256=plan_sha256, timeout=timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/events")
    def formal_task_events(project_id: str, task_id: str, run_id: str, limit: int = 20,
                           after: str | None = None, timeout: int = 20):
        return tasks.events(state, project_id, task_id, run_id=run_id, limit=limit, after=after, timeout=timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/jobs/{event_id}")
    def formal_task_job(project_id: str, task_id: str, event_id: int, run_id: str,
                        artifact: str | None = None, receipt_sha256: str | None = None,
                        offset: int = 0, limit: int = 8192, timeout: int = 20):
        return tasks.job(state, project_id, task_id, run_id=run_id, event_id=event_id,
                         artifact=artifact, receipt_sha256=receipt_sha256, offset=offset,
                         limit=limit, timeout=timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/external-status")
    def formal_task_external_status(project_id: str, task_id: str, run_id: str, timeout: int = 20):
        return tasks.external_status(state, project_id, task_id, run_id=run_id, timeout=timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/evidence")
    def formal_task_evidence(project_id: str, task_id: str, run_id: str, timeout: int = 20):
        return tasks.evidence(state, project_id, task_id, run_id=run_id, timeout=timeout)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/handoff")
    def download_formal_task_handoff(project_id: str, task_id: str, body: TaskHandoffPayload):
        directory = Path(tempfile.mkdtemp(prefix='ergora-handoff-'))
        try:
            output = directory / 'handoff.zip'
            metadata = tasks.handoff(state, project_id, task_id, run_id=body.run_id,
                                     output=output, timeout=body.timeout)
            size = output.stat().st_size
            if size > handoff.PACKET_LIMIT:
                raise ValueError('Handoff download exceeds 72 MiB')
            with output.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            if digest != metadata['sha256']:
                raise ValueError('Handoff download bytes changed after collection')
        except BaseException:
            shutil.rmtree(directory, ignore_errors=True)
            raise

        def chunks():
            try:
                with output.open('rb') as stream:
                    while chunk := stream.read(65_536):
                        yield chunk
            finally:
                shutil.rmtree(directory, ignore_errors=True)

        return StreamingResponse(
            chunks(),
            media_type='application/zip',
            background=BackgroundTask(shutil.rmtree, directory, ignore_errors=True),
            headers={
                'Content-Disposition': 'attachment; filename="ergora-handoff.zip"',
                'Content-Length': str(size),
                'X-Ergora-Handoff-SHA256': digest,
            },
        )

    @router.get("/api/projects/{project_id}/tasks/{task_id}/reconciliation")
    def formal_task_reconciliation(project_id: str, task_id: str):
        return tasks.reconciliation(state, project_id, task_id)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/reconcile")
    def reconcile_formal_task(project_id: str, task_id: str, body: TaskRunDecisionPayload):
        return tasks.reconcile(state, project_id, task_id, body.revision,
                               run_id=body.run_id, confirm=body.confirm, timeout=body.timeout)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/resume-reconcile")
    def resume_formal_task_reconciliation(project_id: str, task_id: str, body: TaskResumeDecisionPayload):
        return tasks.resume_reconcile(state, project_id, task_id, body.revision,
                                      body.intent_sha256, confirm=body.confirm, timeout=body.timeout)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/resume-create")
    def resume_formal_task_creation(project_id: str, task_id: str, body: TaskResumePayload):
        return tasks.resume_create(state, project_id, task_id, body.revision, body.intent_sha256)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/start")
    def start_formal_task(project_id: str, task_id: str, body: TaskStartPayload):
        return tasks.start(state, project_id, task_id, body.revision, body.creation_sha256, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/submission")
    def formal_task_submission(project_id: str, task_id: str):
        return tasks.submission(state, project_id, task_id)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/resume-start")
    def resume_formal_task_start(project_id: str, task_id: str, body: TaskResumeStartPayload):
        return tasks.resume_start(state, project_id, task_id, body.revision, body.intent_sha256, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/approvals")
    def formal_task_approval_records(project_id: str, task_id: str,
                                     run_id: Annotated[str, Query(min_length=1, max_length=128)]):
        return tasks.approval_records(state, project_id, task_id, run_id=run_id)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/approvals/{decision_id}")
    def formal_task_approval(project_id: str, task_id: str, decision_id: str):
        return tasks.approval(state, project_id, task_id, decision_id)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/approvals/{decision_id}")
    def approve_formal_task(project_id: str, task_id: str, decision_id: str, body: TaskApprovePayload):
        return tasks.approve(state, project_id, task_id, decision_id, body.revision,
                             run_id=body.run_id, plan_sha256=body.plan_sha256, confirm=body.confirm, timeout=body.timeout)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/approvals/{decision_id}/resume")
    def resume_formal_task_approval(project_id: str, task_id: str, decision_id: str, body: TaskResumeDecisionPayload):
        return tasks.resume_approve(state, project_id, task_id, decision_id, body.revision,
                                    body.intent_sha256, confirm=body.confirm, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/work-priority/{decision_id}")
    def formal_task_work_priority(project_id: str, task_id: str, decision_id: WorkPriorityDecisionId,
                                  run_id: Annotated[str, Query(min_length=1, max_length=128)],
                                  timeout: Annotated[int, Query(ge=1, le=60)] = 20):
        return tasks.work_priority(state, project_id, task_id, decision_id, run_id=run_id, timeout=timeout)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/work-priority/{decision_id}")
    def prioritize_formal_task_work(project_id: str, task_id: str, decision_id: WorkPriorityDecisionId,
                                    body: TaskWorkPriorityPayload):
        return tasks.prioritize_work_unit(state, project_id, task_id, body.work_unit_id, body.revision,
                                          run_id=body.run_id, plan_sha256=body.plan_sha256, decision_id=decision_id,
                                          confirm=body.confirm, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/cancellations/{request_id}")
    def formal_task_cancellation(project_id: str, task_id: str, request_id: str):
        return tasks.cancellation(state, project_id, task_id, request_id)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/cancellations/{request_id}")
    def cancel_formal_task(project_id: str, task_id: str, request_id: str, body: TaskCancelPayload):
        return tasks.cancel(state, project_id, task_id, request_id, body.revision,
                            run_id=body.run_id, reason=body.reason, confirm=body.confirm, timeout=body.timeout)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/cancellations/{request_id}/resume")
    def resume_formal_task_cancellation(project_id: str, task_id: str, request_id: str, body: TaskResumeDecisionPayload):
        return tasks.resume_cancel(state, project_id, task_id, request_id, body.revision,
                                   body.intent_sha256, confirm=body.confirm, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}/export")
    def formal_task_export(project_id: str, task_id: str):
        return tasks.export_status(state, project_id, task_id)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/export")
    def export_formal_task(project_id: str, task_id: str, body: TaskExportPayload):
        return tasks.export(state, project_id, task_id, body.revision, run_id=body.run_id,
                            candidate_sha=body.candidate_sha, branch=body.branch,
                            confirm=body.confirm, timeout=body.timeout)

    @router.post("/api/projects/{project_id}/tasks/{task_id}/export/resume")
    def resume_formal_task_export(project_id: str, task_id: str, body: TaskResumeDecisionPayload):
        return tasks.resume_export(state, project_id, task_id, body.revision, body.intent_sha256,
                                   confirm=body.confirm, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/tasks/{task_id}")
    def formal_task(project_id: str, task_id: str):
        snapshot = tasks.show(state, project_id, task_id)
        document = snapshot.get("admission_envelope", {})
        if "context" in document:
            snapshot["selected_context"] = task_envelopes.selected_context(document)
        return snapshot

    @router.get("/api/templates/{kind}")
    def template(kind: str):
        return native_resources.template_details(kind)

    @router.post("/api/projects/{project_id}/drafts/validate")
    def validate_draft(project_id: str, body: DraftPayload):
        state.project(project_id)
        return native_compiler.validate_input(body.kind, body.input)

    @router.post("/api/projects/{project_id}/drafts")
    def save_draft(project_id: str, body: DraftPayload):
        return drafts.save(state, project_id, body.id, body.kind, body.input, body.revision)

    return router

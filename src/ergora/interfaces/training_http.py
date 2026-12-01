"""Training experiment and training-cycle HTTP routes."""

from fastapi import APIRouter
from pydantic import Field

import ergora.training.application as training
from ergora.interfaces.http_models import Payload
from ergora.storage.state import State


class TrainingBaselinePreviewPayload(Payload):
    baseline: dict


class TrainingBaselineInitPayload(TrainingBaselinePreviewPayload):
    revision: int = Field(strict=True, ge=1)
    baseline_sha256: str = Field(pattern="^[0-9a-f]{64}$")


class TrainingRunnerPreviewPayload(Payload):
    runner: dict


class TrainingRunnerRegistrationPayload(TrainingRunnerPreviewPayload):
    revision: int = Field(strict=True, ge=1)
    runner_sha256: str = Field(pattern="^[0-9a-f]{64}$")


class TrainingExperimentPreviewPayload(Payload):
    experiment: dict
    runner_template_id: str
    max_run_seconds: int | None = Field(default=None, strict=True, ge=60, le=86400)


class TrainingPreparationPayload(TrainingExperimentPreviewPayload):
    revision: int = Field(strict=True, ge=1)
    preview_sha256: str = Field(pattern="^[0-9a-f]{64}$")


class TrainingPreparationResumePayload(Payload):
    revision: int = Field(strict=True, ge=1)
    intent_sha256: str = Field(pattern="^[0-9a-f]{64}$")


class TrainingStartPayload(Payload):
    revision: int = Field(strict=True, ge=1)
    manifest_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TrainingResumeStartPayload(Payload):
    revision: int = Field(strict=True, ge=1)
    intent_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TrainingApprovalPayload(Payload):
    revision: int = Field(strict=True, ge=1)
    run_id: str = Field(min_length=1, max_length=128)
    evidence_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    confirm: bool = Field(strict=True)
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TrainingResumeApprovalPayload(TrainingResumeStartPayload):
    confirm: bool = Field(strict=True)


class TrainingCancelPayload(Payload):
    revision: int = Field(strict=True, ge=1)
    request_id: str = Field(min_length=1, max_length=120)
    run_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=1000)
    timeout: int = Field(default=20, strict=True, ge=1, le=60)


class TrainingResumeCancelPayload(TrainingResumeStartPayload):
    request_id: str = Field(min_length=1, max_length=120)


def build_training_router(state: State) -> APIRouter:
    router = APIRouter()

    @router.get("/api/projects/{project_id}/training")
    def training_experiments(project_id: str, limit: int = 50, after: str | None = None):
        return training.inspect(state, project_id, limit=limit, after=after)

    @router.get("/api/projects/{project_id}/training-cycles/{cycle_id}")
    def training_cycle_status(project_id: str, cycle_id: str, authorization_sha256: str | None = None):
        import ergora.training.cycles as training_cycles

        return training_cycles.status(state, project_id, cycle_id, authorization_sha256=authorization_sha256)

    @router.post("/api/projects/{project_id}/training/baseline-preview")
    def training_baseline_preview(project_id: str, body: TrainingBaselinePreviewPayload):
        return training.preview_baseline(state, project_id, body.baseline)

    @router.post("/api/projects/{project_id}/training/init-baseline")
    def training_baseline_init(project_id: str, body: TrainingBaselineInitPayload):
        return training.initialize_baseline(state, project_id, body.baseline, body.revision, body.baseline_sha256)

    @router.post("/api/projects/{project_id}/training/runner-preview")
    def training_runner_preview(project_id: str, body: TrainingRunnerPreviewPayload):
        return training.preview_runner(state, project_id, body.runner)

    @router.post("/api/projects/{project_id}/training/register-runner")
    def training_runner_registration(project_id: str, body: TrainingRunnerRegistrationPayload):
        return training.register_runner(state, project_id, body.runner, body.revision, body.runner_sha256)

    @router.post("/api/projects/{project_id}/training/experiment-preview")
    def training_experiment_preview(project_id: str, body: TrainingExperimentPreviewPayload):
        return training.preview_experiment(state, project_id, body.experiment, body.runner_template_id,
                                           max_run_seconds=body.max_run_seconds)

    @router.post("/api/projects/{project_id}/training/prepare")
    def training_prepare(project_id: str, body: TrainingPreparationPayload):
        return training.prepare_experiment(state, project_id, body.experiment, body.runner_template_id,
                                           body.revision, body.preview_sha256, max_run_seconds=body.max_run_seconds)

    @router.get("/api/projects/{project_id}/training/{experiment_id}/preparation")
    def training_preparation(project_id: str, experiment_id: str):
        return training.preparation(state, project_id, experiment_id)

    @router.post("/api/projects/{project_id}/training/{experiment_id}/resume-prepare")
    def training_preparation_resume(project_id: str, experiment_id: str, body: TrainingPreparationResumePayload):
        return training.resume_prepare(state, project_id, experiment_id, body.revision, body.intent_sha256)

    @router.get("/api/projects/{project_id}/training/{experiment_id}")
    def training_experiment(project_id: str, experiment_id: str):
        return training.inspect(state, project_id, experiment_id)

    @router.get("/api/projects/{project_id}/training/{experiment_id}/status")
    def training_status(project_id: str, experiment_id: str, run_id: str | None = None, timeout: int = 20):
        return training.status(state, project_id, experiment_id, run_id=run_id, timeout=timeout)

    @router.get("/api/projects/{project_id}/training/{experiment_id}/evidence")
    def training_evidence(project_id: str, experiment_id: str, artifact: str | None = None,
                          evidence_sha256: str | None = None, screen_result_sha256: str | None = None,
                          offset: int = 0, limit: int = 12_000, retained_archive: bool = False,
                          profile_attempt_sha256: str | None = None, profile_capture_sha256: str | None = None):
        recovering_profile = profile_attempt_sha256 is not None or profile_capture_sha256 is not None
        evidence_state = State(state.root, read_only=True) if recovering_profile else state
        return training.evidence(evidence_state, project_id, experiment_id, artifact=artifact,
                                 evidence_sha256=evidence_sha256, screen_result_sha256=screen_result_sha256,
                                 offset=offset, limit=limit, retained_archive=retained_archive,
                                 profile_attempt_sha256=profile_attempt_sha256, profile_capture_sha256=profile_capture_sha256)

    @router.get("/api/projects/{project_id}/training/{experiment_id}/submission")
    def training_submission(project_id: str, experiment_id: str):
        return training.submission(state, project_id, experiment_id)

    @router.post("/api/projects/{project_id}/training/{experiment_id}/start")
    def training_start(project_id: str, experiment_id: str, body: TrainingStartPayload):
        return training.start(state, project_id, experiment_id, body.revision, body.manifest_sha256, timeout=body.timeout)

    @router.post("/api/projects/{project_id}/training/{experiment_id}/resume-start")
    def training_resume_start(project_id: str, experiment_id: str, body: TrainingResumeStartPayload):
        return training.resume_start(state, project_id, experiment_id, body.revision, body.intent_sha256, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/training/{experiment_id}/approval")
    def training_approval(project_id: str, experiment_id: str):
        return training.approval(state, project_id, experiment_id)

    @router.post("/api/projects/{project_id}/training/{experiment_id}/approve")
    def training_approve(project_id: str, experiment_id: str, body: TrainingApprovalPayload):
        return training.approve(state, project_id, experiment_id, body.revision, run_id=body.run_id,
                                evidence_sha256=body.evidence_sha256, confirm=body.confirm, timeout=body.timeout)

    @router.post("/api/projects/{project_id}/training/{experiment_id}/resume-approve")
    def training_resume_approve(project_id: str, experiment_id: str, body: TrainingResumeApprovalPayload):
        return training.resume_approve(state, project_id, experiment_id, body.revision, body.intent_sha256,
                                       confirm=body.confirm, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/training/{experiment_id}/cancellations/{request_id}")
    def training_cancellation(project_id: str, experiment_id: str, request_id: str):
        return training.cancellation(state, project_id, experiment_id, request_id)

    @router.post("/api/projects/{project_id}/training/{experiment_id}/cancel")
    def training_cancel(project_id: str, experiment_id: str, body: TrainingCancelPayload):
        return training.cancel(state, project_id, experiment_id, body.request_id, body.revision,
                               run_id=body.run_id, reason=body.reason, timeout=body.timeout)

    @router.post("/api/projects/{project_id}/training/{experiment_id}/resume-cancel")
    def training_resume_cancel(project_id: str, experiment_id: str, body: TrainingResumeCancelPayload):
        return training.resume_cancel(state, project_id, experiment_id, body.request_id, body.revision,
                                      body.intent_sha256, timeout=body.timeout)

    @router.get("/api/projects/{project_id}/training/{experiment_id}/stop-status")
    def training_stop_status(project_id: str, experiment_id: str, timeout: int = 20):
        return training.stop_status(state, project_id, experiment_id, timeout=timeout)

    return router

import { api } from "./api.js";
import { $, button, node, pre, panel, empty, field, form, modal, table } from "./ui.js";

const facts = (rows) => node("dl", { className: "task-facts" },
  rows.map(([name, value]) => [node("dt", {}, name), node("dd", {}, String(value ?? "未返回"))]));
const record = (title, value) => value == null ? null :
  node("details", {}, node("summary", {}, title), pre(value));
const dependencySources = {
  workflow: "已核对的 Workflow",
  history: "原 History",
  frozen_plan: "原计划",
  unavailable: "未读取到",
};
const readbackFollowupLabels = {
  ergora_campaign_fixed_check_receipt_recovery: "回执核对",
  ergora_campaign_training_full_result_reobserve: "守卫重读",
  ergora_campaign_training_full_result_recover_receipt: "回执核对",
  ergora_campaign_training_screen_result_recover_receipt: "回执核对",
};
const firstWaitBlockerLabels = new Map([
  ["original_job_terminal", "原 Job 已结束"],
  ["original_wait_due_elapsed", "已过首次自动等待时点"],
  ["original_wait_window_elapsed", "已过原所有者通知窗口"],
]);
const externalNoticeLabels = {
  received: "已保存签名提示",
  not_received: "尚无已保存的提示",
  unavailable: "已保存提示无法核对",
};

const historyTimingLabels = {
  ready_to_scheduled: "History 就绪至 Activity 调度",
  scheduled_to_worker_started: "History Activity 调度至 Worker 开始",
  worker_started_to_delivery_terminal: "History Worker 开始至 Activity 终止",
};

function historyTimingFacts(history) {
  const timing = history?.timing;
  if (timing?.clock !== "temporal_history") return [];
  return Object.entries(historyTimingLabels).flatMap(([name, label]) => {
    const nanoseconds = timing.intervals_ns?.[name];
    return Number.isInteger(nanoseconds) && nanoseconds >= 0 ? [[label, `${nanoseconds / 1_000_000} ms`]] : [];
  });
}

function readbackTerminal(label, terminal) {
  const cause = terminal.cause;
  const disposition = terminal.status === "timed_out" ? "超时" : "终止";
  return panel(`${label} Activity 终态`, null,
    facts([
      [`${label}状态`, terminal.status],
      [`${label}所属 Run ID`, terminal.run_id],
      [`${label} Activity ID`, terminal.activity_id],
      ...(terminal.activity_type ? [[`${label} Activity 类型`, terminal.activity_type]] : []),
      [`${label} Activity 调度事件 ID`, terminal.scheduled_event_id],
      [`${label} Activity 开始事件 ID`, terminal.started_event_id],
      [`${label} Activity ${disposition}事件 ID`, terminal.terminal_event_id],
      ...(terminal.original_timeout_event_id == null ? [] :
        [["关联原读取 Activity 超时事件 ID", terminal.original_timeout_event_id]]),
      ...(terminal.cancel_requested_event_id == null ? [] :
        [[`${label} Activity 取消请求事件 ID`, terminal.cancel_requested_event_id]]),
      ...(cause ? [
        [`${label}原因类别`, cause.kind],
        ...(cause.type ? [[`${label}原因类型`, cause.type]] : []),
        ...(cause.non_retryable == null ? [] : [[`${label}原因不可重试`, cause.non_retryable]]),
      ] : []),
    ]),
    record(`History 核对的${label}终态`, terminal));
}

function readbackCompletionFacts(completion, terminal, label) {
  const recovery = completion?.recovery_history;
  if (!recovery) return [[label, completion?.completed_event_id]];
  const recoveryLabel = completion.reobservation_activity_id ? "守卫重读" : "回执核对";
  return [
    ...(terminal ? [] : [["原读取 Activity 超时事件 ID", recovery.original_timeout_event_id]]),
    [`${recoveryLabel} Activity 完成事件 ID`, recovery.completed_event_id],
  ];
}

const screenNoticeLabels = {
  saved: "已保存",
  not_saved: "未保存",
  unavailable: "无法核对",
};

function trainingEvidence({ locator, source_kind, screen_owner_notice: notice }, completion, terminal, conflict) {
  const lease = completion?.local_gpu_lease;
  const screen = source_kind === "training_screen_result";
  const gpuRelease = source_kind === "training_gpu_release";
  const trigger = completion?.original_trigger;
  return [
    panel(gpuRelease ? "原资源释放" : screen ? "原筛选决定" : "原训练结果", null,
      conflict,
      facts([
        ["原实验 ID", locator.experiment_id],
        ["原训练 Job ID", locator.job_id],
        ["原训练 Workflow ID", locator.workflow_id],
        ["原训练 Run ID", locator.run_id],
        ["原训练尝试 SHA256", locator.attempt_sha256],
        ["原训练请求 SHA256", locator.native_request_sha256],
        ...(gpuRelease ? [
          ["原池会话 ID", locator.session_id],
          ["原租约 ID", locator.lease_id],
          ["原释放序号", lease?.release_ref?.sequence],
          ["原 guard 停止证明 SHA256", lease?.release_ref?.proof_ref?.raw_sha256],
        ] : [
          ["原训练结果 SHA256", completion?.native_result_sha256],
        ]),
        ...(screen ? [
          ["原筛选状态", completion?.native_result_state],
          ["原筛选决定", completion?.decision],
          ["筛选结果 SHA256", completion?.screen_result_sha256],
          ...(notice ? [
            ["本地筛选通知", screenNoticeLabels[notice.status]],
            ["通知对应的原到期时间（UTC）", new Date(notice.due_at * 1000).toISOString()],
            ...(notice.reap_record_sha256 ? [["通知中的原执行器回收记录 SHA256", notice.reap_record_sha256]] : []),
          ] : []),
          ...(trigger?.kind === "screen_owner_notice" ? [
            ["原筛选读取来源", "已核对的所有者通知"],
            ["原 Signal 事件 ID", trigger.signal_event_id],
            ["原通知核验完成事件 ID", trigger.check_completed_event_id],
          ] : trigger?.kind === "due_time" ? [["原筛选读取来源", "按原到期时间读取"]] : []),
        ] : []),
        ...(!gpuRelease ? [["训练执行回收记录 SHA256", completion?.reap_record_sha256]] : []),
        ["读取守卫清理 SHA256", completion?.reader_cleanup_sha256],
        ...readbackCompletionFacts(completion, terminal, "训练读取 Activity 完成事件 ID"),
      ]),
      record("History 核对的原训练读取回执", completion)),
    panel("原训练资源租约", null,
      facts([["本地 GPU 租约观测", lease === null ? "源记录返回 null" : lease?.status]]),
      record("源返回的原租约观测", lease)),
  ];
}

function nativePayloadTimingFacts(native) {
  const timing = native?.payload_timing;
  const elapsed = timing?.authorization_to_observed_exec_ns;
  return timing?.clock === "linux_boottime" && Number.isSafeInteger(elapsed) && elapsed >= 0
    ? [["原生授权至首次执行观测", `${elapsed / 1_000_000} ms`]] : [];
}

function recipientEvidence(recipient) {
  if (!recipient) return [];
  const { history, native_receipt: native } = recipient;
  return [
    panel("原接手唤醒", recipient.reason,
      facts([
        ["唤醒读取状态", recipient.status],
        ["原唤醒 ID", recipient.wake_id],
        ["History 唤醒 Activity 状态", history?.status],
        ["唤醒 Activity 调度事件 ID", history?.scheduled_event_id],
        ["唤醒 Activity 开始事件 ID", history?.started_event_id],
        ["唤醒 Activity 终止事件 ID", history?.completed_event_id],
        ...historyTimingFacts(history),
      ])),
    panel("原接手原生回执", null,
      native ? facts([
        ["原接手会话 ID", native?.session_id],
        ["原接手父 Run ID", native?.parent_run_id],
        ["原接手意图 ID", native?.intent_id],
        ["原接手 Run ID", native?.run_id],
        ["原接手派发", native?.dispatch],
        ["原接手进程启动", native?.start_status],
        ...nativePayloadTimingFacts(native),
        ["原接手结果", native?.status],
        ...(native.campaign_recipient_blocker ? [["原接手阻塞原因", native.campaign_recipient_blocker]] : []),
        ["原接手执行已停止", native?.execution_stopped],
        ["原接手退出码", native?.returncode],
        ["原接手结果 SHA256", native?.result_sha256],
      ]) : empty("未返回原接手原生回执。")),
  ];
}

function assignmentEvidence({ task_id, assignee, slot_status, claim, history, native_receipt: native, release, refusal,
  release_observation_failed, release_unobserved }) {
  return panel("原独立任务分配", null,
    facts([
      ["独立任务 ID", task_id],
      ["原分配角色", assignee.role],
      ["原权限代次", assignee.generation],
      ["原共享分配槽状态", slot_status],
      ["原独立任务认领 Run ID", claim?.native_run_id],
      ["原独立任务唤醒 ID", claim?.wake_id],
      ["独立任务 History 状态", history?.status],
      ...(history?.training_wait_started_event_id == null ? [] : [
        ["训练等待绑定的 Workflow 启动事件 ID", history.training_wait_started_event_id],
      ]),
      ...(history?.reason ? [["原独立任务 History 原因", history.reason]] : []),
      ["独立任务 Activity 调度事件 ID", history?.scheduled_event_id],
      ["独立任务 Activity 开始事件 ID", history?.started_event_id],
      ...(history?.completed_event_id == null ? [] : [["独立任务 Activity 完成事件 ID", history.completed_event_id]]),
      ...(history?.terminal_event_id == null ? [] : [
        ["独立任务 Activity 终止状态", history.terminal_status],
        ["独立任务 Activity 终止事件 ID", history.terminal_event_id],
      ]),
      ...historyTimingFacts(history),
      ["原独立任务原生 Run ID", native?.run_id],
      ["原独立任务原生派发", native?.dispatch],
      ["原独立任务原生启动", native?.start_status],
      ...nativePayloadTimingFacts(native),
      ["原独立任务原生结果", native?.status],
      ...(native?.campaign_recipient_blocker ? [["原独立任务原生阻塞原因", native.campaign_recipient_blocker]] : []),
      ...(refusal ? [["原独立任务拒绝原因", refusal.reason]] : []),
      ...(release?.status ? [["原独立任务释放状态", release.status]] : []),
      ["原独立任务释放 Run ID", release?.run_id],
    ]),
    history?.verification_failed ? node("p", { className: "form-note", role: "status" },
      "原独立任务 History 核验失败。") : null,
    release_observation_failed ? node("p", { className: "form-note", role: "status" },
      "原独立任务释放读回失败。") : null,
    release_unobserved ? node("p", { className: "form-note", role: "status" },
      "尚未核实原独立任务槽位释放。再次读取时间线可核对原释放回执。") : null,
    record("原独立任务认领", claim),
    record("原独立任务释放证据", release));
}

function timeline(result) {
  const evidence = result.task_evidence;
  const training = result.training_task;
  const selected = training ?? evidence;
  const job = evidence?.native_job;
  const current = result.task_state;
  const currentReadback = current?.readback_observation;
  const history = result.task_observation_history;
  const completion = result.readback_completion;
  const { stop, rollover, external_notice: notice, readback_terminal: terminal,
    readback_followup_terminal: followup } = result;
  const conflict = result.task_observation_history_status === "contradictory" ?
    node("p", { className: "form-note", role: "status" },
      `History 证据冲突（contradictory）。${result.task_observation_history_error}`) : null;
  const update = (title, attempt) => attempt == null ? null :
    node("section", {},
      node("h3", {}, title),
      facts([
        ["读取结果", attempt.status],
        ...(attempt.status === "failed" && attempt.reason ? [["原 Update 失败原因", attempt.reason]] : []),
        ["原 Update ID", attempt.update_id],
        ["原 Update 所属 Run ID", attempt.run_id],
        ["History 接受事件 ID", attempt.accepted_event_id],
        ["History 完成事件 ID", attempt.completed_event_id],
        ["原观测 SHA256", attempt.receipt?.observation_sha256],
      ]),
      record("History 核对的原 Update 回执", attempt.receipt));
  return [
    panel("原 Campaign 与任务", result.acceptance,
      facts([
        ["项目", result.project],
        ["原 Campaign ID", result.campaign],
        ["原任务 ID", selected.task_id],
        ["原计划 SHA256", result.plan_sha256],
        ["原项目修订", result.project_revision],
        ["原操作者 EUID", result.operator_euid],
        ["原截止时间（UTC）", new Date(result.expires_at * 1000).toISOString()],
      ])),
    result.direct_dependencies?.length ? panel("直属依赖", null,
      table(["原任务 ID", "状态", "证据来源"], result.direct_dependencies.map((dependency) => [
        dependency.task_id, dependency.status ?? "未返回", dependencySources[dependency.state_source],
      ]))) : null,
    panel("Workflow 读取状态", result.remote_error,
      facts([
        ["原 Workflow ID", result.workflow_id],
        ["原 Run ID", result.run_id],
        ...(result.current_run_id ? [["已核对的后继 Run ID", result.current_run_id]] : []),
        ["原启动尝试 SHA256", result.attempt_sha256],
        ["原启动回执已保存", result.result_saved],
        ["远端读取", result.remote_status],
        ["Temporal 状态", result.temporal_status],
        ["Workflow 状态读取", result.workflow_state_status],
        ["已核对的 Workflow 阶段", result.workflow_phase],
        ["任务状态", current?.status],
        ...(current?.state_source ? [["任务状态来源", dependencySources[current.state_source]]] : []),
        ["任务观测准入（eligible）", current?.eligible],
        ["当前任务的原尝试状态", current?.attempt_status],
        ["当前任务的原 Update ID", current?.update_id],
      ]),
      (stop.status !== "not_recorded" || rollover) ? node("section", {},
        node("h3", {}, "原 STOP 与 rollover"),
        facts([
          ["STOP 记录状态", stop.status],
          ["STOP 远端读取", stop.remote_status],
          ["原 STOP Update ID", stop.update_id],
          ["原 STOP 决定", stop.decision],
          ["原 STOP 回执所属 Run ID", stop.receipt_run_id],
          ...(stop.local_fence_saved == null ? [] : [["原本地 STOP 已保存", stop.local_fence_saved]]),
          ...(rollover ? [["rollover 读取结果", rollover.status], ["原 rollover Update ID", rollover.update_id]] : []),
        ])) : null,
      currentReadback ? node("section", {},
        node("h3", {}, "Workflow 定时读取状态"),
        facts([
          ["当前定时读取结果", currentReadback.status],
          ...(currentReadback.reason ? [["当前定时读取原因", currentReadback.reason]] : []),
          ...(currentReadback.activity_id ? [["原定时读取 Activity ID", currentReadback.activity_id]] : []),
        ]),
        record("Workflow 返回的定时读取记录", currentReadback)) : null,
      record("Workflow 返回的原等待回执", current?.state_source ? null : current?.waiting_receipt),
      record("Workflow 返回的原终态回执", current?.state_source ? null : current?.receipt)),
    terminal ? readbackTerminal("原读取", terminal) : null,
    followup ? readbackTerminal(readbackFollowupLabels[followup.activity_type] ?? "后续读取", followup) : null,
    notice ? panel("外部就绪提示", null, facts([
      ["提示状态", externalNoticeLabels[notice.status]],
      ["原到期时间（UTC）", new Date(notice.due_at * 1000).toISOString()],
      ...(notice.status === "received" ? [
        ["投递 ID", notice.delivery_id],
        ["接收时间（UTC）", new Date(notice.received_at_ms).toISOString()],
        ["签名正文 SHA256", notice.body_sha256],
      ] : []),
    ])) : null,
    ...(training ? trainingEvidence(training, completion, terminal, conflict) : [
      panel("原 Update 与 History", null, conflict,
        history.waiting || history.terminal ? null : empty("该任务未返回已保存的 Update 尝试。"),
        update("等待 Update", history.waiting),
        completion ? facts(readbackCompletionFacts(completion, terminal, "原定时读取 Activity 完成事件 ID")) : null,
        record("History 核对的原定时读取 Activity 回执", completion),
        update("终态 Update", history.terminal)),
      panel("原固定检查 Job", evidence.native_read_error,
        facts([
          ["证据关联", evidence.correlation],
          ...(firstWaitBlockerLabels.has(evidence.first_wait_blocker?.reason) ? [
            ["自动等待状态", firstWaitBlockerLabels.get(evidence.first_wait_blocker.reason)],
            ...(evidence.first_wait_blocker.reason === "original_wait_due_elapsed" ? [
              ["首次自动等待时点（UTC）", new Date(evidence.first_wait_blocker.due_at * 1000).toISOString()],
            ] : []),
            ...(evidence.first_wait_blocker.reason === "original_wait_window_elapsed" ? [
              ["原所有者通知截止（UTC）", new Date(evidence.first_wait_blocker.cutoff_at * 1000).toISOString()],
            ] : []),
            ["阻塞证据 SHA256", evidence.first_wait_blocker.observation_sha256],
          ] : []),
          ...(evidence.different_fields?.length ? [["冲突字段", evidence.different_fields.join("、")]] : []),
          ["冻结的 Job ID", evidence.source.job_id],
          ["冻结的 Job SHA256", evidence.source.job_sha256],
          ["原操作 ID", evidence.source.operation_id],
          ["原 Job 状态", job?.status],
          ["原 Job 清理已确认", job?.cleanup_confirmed],
          ["本次原 Job 读取 SHA256", evidence.native_observation_sha256],
        ]),
        record("冻结的原 Job 选择", evidence.source),
        record("原 Job 所有者返回的证据", job)),
    ]),
    ...recipientEvidence(training ? training.recipient : result.recipient),
    ...(result.assignment ? [assignmentEvidence(result.assignment)] : []),
  ];
}

function taskList(result, selectTask) {
  const assignment = result.assignment;
  const rows = result.tasks.map((task) => [
    button(task.task_id, () => selectTask(task.task_id)),
    node("div", {}, task.status ?? "未读取",
      task.attempt_status ? node("small", {}, `Update ${task.attempt_status}`) : null),
    dependencySources[task.state_source],
    task.eligible ? "是" : "否",
    task.depends_on.join("、") || "—",
    node("div", {}, task.job_id,
      task.lease_id ? node("div", {},
        node("small", {}, `资源池会话 ${task.session_id}`),
        node("br"),
        node("small", {}, `租约 ${task.lease_id}`)) : null),
  ]);
  return panel("Campaign 任务列表", null,
    facts([
      ["原 Run ID", result.run_id],
      ...(result.current_run_id ? [["当前 Run ID", result.current_run_id]] : []),
      ["远端读取", result.remote_status],
      ["过期时间（UTC）", new Date(result.expires_at * 1000).toISOString()],
      ["验收条件", result.acceptance],
      ...(result.task_observation_history_status === "contradictory" ? [["History 核验", "原记录存在冲突"]] : []),
    ]),
    table(["任务", "状态", "状态来源", "可提交观察", "直属依赖", "原 Job ID"], rows),
    assignment ? node("section", {},
      node("h3", {}, "原独立任务"),
      facts([
        ["原任务 ID", assignment.task_id],
        ["原角色", assignment.role],
        ["共享分配槽状态", assignment.slot_status],
        ["原接手 Run ID", assignment.native_run_id],
      ]),
      button("查看独立任务证据", () => selectTask(assignment.waiting_task_id))) : null,
  );
}

export function campaignTimeline({ base, projectId, controlDirectory, isCurrent }) {
  const key = `ergora-campaign-timeline:${JSON.stringify([controlDirectory, projectId])}`;
  const [previousCampaign = "", previousTask = ""] = JSON.parse(sessionStorage.getItem(key) || "[]");
  const list = node("div", { "aria-live": "polite" });
  const detail = node("div", { "aria-live": "polite" });
  const idInput = { pattern: "[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}", maxlength: 64, autocomplete: "off" };
  let selection = 0;
  const active = () => isCurrent() && content.isConnected && $("#dialog").open;
  const read = async (url, target, label, render) => {
    if (!active()) return;
    const reading = ++selection;
    target.replaceChildren(empty(`正在读取${label}…`));
    try {
      const data = await api(url);
      if (active() && reading === selection) target.replaceChildren(...render(data));
    } catch (error) {
      if (active() && reading === selection)
        target.replaceChildren(panel(`${label}读取失败`, error.message));
    }
  };
  const readTask = (campaignId, taskId) => {
    if (!active()) return;
    $("input[name=task]", content).value = taskId;
    sessionStorage.setItem(key, JSON.stringify([campaignId, taskId]));
    return read(`${base}/campaigns/${encodeURIComponent(campaignId)}/tasks/${encodeURIComponent(taskId)}/timeline`,
      detail, "原任务时间线", (data) => timeline(data).filter(Boolean));
  };
  const content = node("div", {},
    form([
      field("原 Campaign ID", "campaign", previousCampaign, "text", { ...idInput, required: true }),
      field("原任务 ID（留空查看列表）", "task", previousTask, "text", idInput),
    ], "读取", async (values) => {
      if (!active()) return;
      const campaignId = values.get("campaign");
      const taskId = values.get("task");
      if (taskId) {
        await readTask(campaignId, taskId);
        return;
      }
      sessionStorage.setItem(key, JSON.stringify([campaignId, ""]));
      detail.replaceChildren();
      await read(`${base}/campaigns/${encodeURIComponent(campaignId)}/tasks`, list, "Campaign 任务列表",
        (data) => [taskList(data, (selected) => readTask(campaignId, selected))]);
    }),
    list, detail);
  content.addEventListener("input", () => {
    selection++;
    list.replaceChildren();
    detail.replaceChildren();
  });
  modal("Campaign 任务时间线", content);
}

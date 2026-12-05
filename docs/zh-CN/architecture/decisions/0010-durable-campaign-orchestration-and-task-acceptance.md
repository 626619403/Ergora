# ADR 0010：持久 Campaign 编排、回读恢复与任务验收契约

[English](../../../architecture/decisions/0010-durable-campaign-orchestration-and-task-acceptance.md) · 简体中文 · [文档索引](../../../README.zh-CN.md)

- **状态**：已采纳
- **日期**：2026-12-01

下文中的包路径与写入入口描述决策当日的实现。当前 STOP、后继、验收与释放的责任归属见[图决策指南](../../improvement/campaigns.md)。

## 背景

多轮优化 Campaign 往往跨越长时间运行的外部作业、Worker 重启以及并发专家跟进。早期的纯记录跟踪机制缺乏持久化并发控制，无法在不产生队头阻塞（head-of-line blocking）或重复启动的前提下安全地完成工作单元验收、命名后继认领以及所有者签发资源释放的核验。

## 决策

1. **单一权威写入网关（`campaigns/application.py` → `campaigns/workflow.py`）**：
   - 全部变更 Campaign 状态的写操作（`start`、`send_check`、`send_stop`、`send_rollover`、`send_screen_owner_notice`、`send_acceptance`、`send_claim`）均唯一经由 `campaigns/application.py` 路由（由 `_AUTHORITATIVE_WRITE_GATES` 静态强制守护）。
   - 共享文件锁（`files.lock`）严格限定为同步本地预留临界区（锁内零 `await`、零网络 RPC）；并发冲突裁决全部在 Temporal Workflow Updates 内确定性完成。
2. **四事实分离的任务验收与后继认领契约（`task-acceptance-contract.json`）**：
   - 执行状态、验收决策、后继续接以及所有者核验的资源释放被严格拆分为四项独立事实。
   - 规范证据身份（`evidence_ref_id`）、后继去重键（`successor_dedup_key`）、冲突拒绝规则（`require_same_successor`，覆盖 `verifiable_endpoint` 与 `required_resource_releases`）以及终态结果集合统一归属单一所有者（`campaigns/records.py`），由 Temporal 工作流与离线回放模块（`campaigns/task_acceptance.py`）共同复用。
   - 消费方自报的资源释放绝不解锁冲突工作，只有经所有者核验的释放回执才具备解锁效力。在 `STOP`、暂停、撤销或过期状态下，已提交裁决与处于 `claimed` 状态的后继记录仍保持可读，同时阻断任何新启动。
3. **基于历史的冷恢复与 Continue-As-New 交接滚动**：
   - 确认应答丢失时通过读取原始 Temporal History（`read_acceptance_history`）完成对账，而非盲目重提交，从而在 Worker 重启与交接滚动（rollover）期间保持精确血缘连续。

## 影响

- 并发验收与认领请求在零共享锁队头阻塞的前提下执行，并保持与 Temporal 确定性回放的完全一致。
- 直接离线契约回放与托管 Temporal 执行共享同一套不变量，彻底消除双实现漂移。

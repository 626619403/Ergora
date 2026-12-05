from temporalio import workflow

from ergora.graph.durable_temporal import wait_for_next_round
from ergora.graph.loop import LoopNode


@workflow.defn(name="BoundedGraphWait", sandboxed=False)
class Wait:
    def __init__(self):
        self.stopped = False
        self.waiting = False

    @workflow.query
    def armed(self) -> bool:
        return self.waiting

    @workflow.signal
    def stop(self):
        self.stopped = True

    @workflow.run
    async def run(self, checkpoint: dict) -> dict:
        info = workflow.info()
        if not checkpoint:
            checkpoint = {"workflow_id": info.workflow_id, "first_run_id": info.first_execution_run_id,
                          "round": 1, "max_rounds": 3, "deadline": workflow.time() + 60, "evidence": ["trial"]}
        elif checkpoint["previous_run_id"] != info.continued_run_id:
            raise ValueError("Round did not continue its original workflow")
        self.waiting = True
        decision = await LoopNode(3).wait(
            checkpoint, hook=wait_for_next_round, stopped=lambda: self.stopped, wake_at=workflow.time() + 2,
            continue_as_new=checkpoint["round"] == 1)
        return {**checkpoint, "decision": decision}

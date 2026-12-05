# Managed training execution and recovery

English · [简体中文](../../zh-CN/architecture/execution/training.md) · [Documentation](../../README.md)

## Original training-budget submission and deadline owner

The experiment submission owner persists the original intent before sending. `experiments.budget` owns nonrenewable slots and the stop fence. `experiments.execution` binds one explicit launch to the original request and deadline. `experiments.execution_records` retains the complete chain for offline observation. Terminal status, confirmed stop and executor cleanup are separate facts.

The finite selector admits only frozen candidates, subject to the original parent permit and measurement contract. `graph.loop.LoopNode` bounds repetition around an acyclic body. The optional Temporal worker can resume at the original boundary. [Training execution](../../training/execution.md) · [Bounded rounds](../../training/controllers.md)

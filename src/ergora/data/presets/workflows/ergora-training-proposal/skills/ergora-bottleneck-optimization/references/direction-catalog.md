# Sixteen optimization directions and three support roles

Keep all nineteen method entrypoints and logical expert roles distinct across tasks. Never merge TP/DP/PP overlap, MoE dispatcher selection, and MoE overlap into one communication expert. Keep performance diagnosis and profiling separate even when both reuse the `ergora-performance-analyst` Agent definition.

| Optimization direction owner | Existing method entrypoint | Tasks routed to this owner |
| --- | --- | --- |
| 1. Memory tuning | `optimization-memory-tuning` | Capacity, allocation lifetime, workspace, and fragmentation |
| 2. Activation recomputation | `optimization-activation-recompute` | Selective/full recompute and replay tradeoffs |
| 3. CPU offloading | `optimization-cpu-offloading` | Activation/optimizer offload and host transfer costs |
| 4. CUDA graphs | `optimization-cuda-graphs` | Capture/replay scopes and launch overhead |
| 5. Sequence packing | `optimization-sequence-packing` | Packing boundaries, effective tokens, and loss semantics |
| 6. Parallelism layout | `optimization-parallelism` | Dense/expert meshes, rank layout, and topology |
| 7. Megatron FSDP | `optimization-megatron-fsdp` | Sharded state, communication, and checkpoint behavior |
| 8. Hierarchical context parallelism | `optimization-hierarchical-cp` | Hierarchical groups and long-context dependencies |
| 9. TP/DP/PP communication overlap | `optimization-tp-dp-overlap` | Exposed tensor/data/pipeline communication and overlap |
| 10. MoE dispatcher selection | `optimization-moe-dispatcher` | Token dispatch/combine and dispatcher/backend comparisons |
| 11. MoE communication overlap | `optimization-moe-overlap` | Expert-parallel overlap and delayed weight-gradient scheduling |
| 12. Recipe and model configuration | `optimization-recipe-model` | Recipe/model construction and execution configuration |
| 13. Model verification | `optimization-model-verification` | Weights, logits, gradients, quality, and resume parity |
| 14. Cluster and resiliency | `optimization-cluster-resiliency` | Rank launch, checkpoint durability, and recovery |
| 15. Low precision | `optimization-low-precision` | Formats, quantization, precision/runtime, and quality tradeoffs |
| 16. Kernel and attention implementation | `optimization-kernel` | Efficient SDPA, attention kernels, and other operators |

| Support expert role | Existing method entrypoint | Support tasks |
| --- | --- | --- |
| Performance diagnosis | `optimization-performance-diagnosis` | Reproduce a symptom, select report readers, and attribute bottlenecks |
| Profiling analysis | `optimization-profiling` | Interpret trusted trace evidence, timing windows, and dependency coverage |
| Memory snapshot analysis | `optimization-memory-snapshot` | Interpret allocator timelines, reconstructed peaks, and snapshot differences |

Routing rules:
- Route efficient SDPA tasks to direction 16 (`optimization-kernel`).
- Route communication tasks to direction 9 (`optimization-tp-dp-overlap`), 10 (`optimization-moe-dispatcher`), or 11 (`optimization-moe-overlap`) by exact scope.
- Queue extra techniques under the existing direction owner instead of spawning a second expert for the same direction.
- Select only needed directions and support roles before preview and freeze so every leaf inherits the shared root Skills and `environment-change-record.md`.

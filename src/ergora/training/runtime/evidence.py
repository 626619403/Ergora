"""Observe original content-addressed training evidence without evaluating or releasing it."""

import sys

import ergora.training.execution_protocol as protocol
from ergora.runtime import budget_clock
from ergora.storage.assets import decode_record
from ergora.training.materials import profile_selection, read_profile_capture
from ergora.training.native import _training_records
from ergora.training.runtime.evidence_impl.baseline import (
    _accepted_archive,
    _baseline_reference,
    _managed_archive,
    _measurement,
    _receipt_coverage,
    _reference_projection,
    _resource_coverage,
    _retained_tracking,
    baseline_reference,
)
from ergora.training.runtime.evidence_impl.common import (
    _PROFILE_RECEIPT_FIELDS,
    _artifact_refs,
    _artifact_window,
    _cpu_observations,
    _cpu_window_contract,
    _InventoriedFile,
    _Inventory,
    _InventoryArtifact,
    _read_inventory_file,
    _reason,
    _screen_artifact_index,
    bind_facade,
    build_analysis_packet,
    read_cpu_preparation_admission,
    validate_cpu_applicability,
    validate_trial_diagnostics,
)
from ergora.training.runtime.evidence_impl.cycles import (
    _failure_actual_identities,
    _historical_failure,
    _trial_entry_sources,
    _trial_predecessors,
    authenticate_cycle_binding,
    authenticate_cycle_candidate,
    make_skip_decision,
    read_skip_decision,
    validate_context,
    validate_skip_decision,
)
from ergora.training.runtime.evidence_impl.inspection import (
    _anchored_profile_receipt,
    _managed_full_result,
    _managed_gpu_release,
    _managed_pending_execution,
    _managed_screen_decision,
    _observe_tracking,
    _pending_training_authority,
    _recover_profile_capture,
    _retained_archive,
    _selected_managed_result,
    _wait_for_managed_full_result,
    inspect,
    main,
)
from ergora.training.runtime.evidence_impl.profiles import (
    _checked_profile_capture,
    _profile_contents,
    cpu_contract_evidence,
    cpu_reuse_identity,
    profile_bundle,
)
from ergora.training.runtime.evidence_impl.screen import (
    _native_screen_read,
    _screen_bundle,
    _screen_data,
    _screen_result,
)

bind_facade(sys.modules[__name__])

__all__ = [
    '_PROFILE_RECEIPT_FIELDS',
    '_InventoriedFile',
    '_Inventory',
    '_InventoryArtifact',
    '_accepted_archive',
    '_anchored_profile_receipt',
    '_artifact_refs',
    '_artifact_window',
    '_baseline_reference',
    '_checked_profile_capture',
    '_cpu_observations',
    '_cpu_window_contract',
    '_failure_actual_identities',
    '_historical_failure',
    '_managed_archive',
    '_managed_full_result',
    '_managed_gpu_release',
    '_managed_pending_execution',
    '_managed_screen_decision',
    '_measurement',
    '_native_screen_read',
    '_observe_tracking',
    '_pending_training_authority',
    '_profile_contents',
    '_read_inventory_file',
    '_reason',
    '_receipt_coverage',
    '_recover_profile_capture',
    '_reference_projection',
    '_resource_coverage',
    '_retained_archive',
    '_retained_tracking',
    '_screen_artifact_index',
    '_screen_bundle',
    '_screen_data',
    '_screen_result',
    '_selected_managed_result',
    '_training_records',
    '_trial_entry_sources',
    '_trial_predecessors',
    '_wait_for_managed_full_result',
    'authenticate_cycle_binding',
    'authenticate_cycle_candidate',
    'baseline_reference',
    'budget_clock',
    'build_analysis_packet',
    'cpu_contract_evidence',
    'cpu_reuse_identity',
    'decode_record',
    'inspect',
    'main',
    'make_skip_decision',
    'profile_bundle',
    'profile_selection',
    'protocol',
    'read_cpu_preparation_admission',
    'read_profile_capture',
    'read_skip_decision',
    'validate_context',
    'validate_cpu_applicability',
    'validate_skip_decision',
    'validate_trial_diagnostics',
]

if __name__ == '__main__':
    main()

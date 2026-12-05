"""Bind native selection activities to their authorized Agent reader in the isolated worker."""

from ergora.agents import runs
from ergora.experiments import selection_dispatch


def run_activity(supervisor=True):
    selection_dispatch.run_activity(runs, supervisor=supervisor)

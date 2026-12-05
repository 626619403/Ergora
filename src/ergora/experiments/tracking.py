"""Read selected effects through the managed exporter's original local MLflow route."""

from http.client import HTTPConnection

from ergora.experiments import mlflow
from ergora.experiments.mlflow import selected_metric as selected_metric


def _read(path, limit, *, query=None, search=None):
    return mlflow.read_response(path, limit, query=query, search=search, connect=HTTPConnection)


def _document(endpoint, *, query=None, search=None):
    return mlflow.document(endpoint, query=query, search=search, read=_read)


def _metric_history(run_id, key, value):
    return mlflow.metric_history(run_id, key, value, _document)


def observe(project_id, binding, job_id, run_id, metric_key, metric_value, artifact):
    return mlflow.observe(project_id, binding, job_id, run_id, metric_key, metric_value, artifact,
                          read_document=_document, read_bytes=_read)

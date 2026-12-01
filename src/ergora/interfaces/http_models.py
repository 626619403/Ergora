"""Shared strict request models for the local control-plane HTTP routers."""

from pydantic import BaseModel, ConfigDict


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RevisionPayload(Payload):
    revision: int

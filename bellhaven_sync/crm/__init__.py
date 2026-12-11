"""Meridian CRM client subpackage (separate read-only and controlled write clients)."""

from bellhaven_sync.crm.client import MeridianCRMReadClient
from bellhaven_sync.crm.writer import MeridianCRMWriteClient

__all__ = ["MeridianCRMReadClient", "MeridianCRMWriteClient"]

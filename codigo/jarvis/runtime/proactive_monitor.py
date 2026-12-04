"""Reexportación retrocompatible del Monitor Proactivo Omnicanal en runtime."""

from jarvis.gateway.proactive_monitor import ProactiveCheckResult, ProactiveOmnichannelMonitor

__all__ = ["ProactiveCheckResult", "ProactiveOmnichannelMonitor"]

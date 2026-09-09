"""
Contratos Inmutables de Resiliencia Enterprise (codigo/resilience/).
Fase III — Programa E.
"""

from dataclasses import dataclass
from enum import Enum, auto


class CircuitState(Enum):
    CLOSED = auto()
    OPEN = auto()
    HALF_OPEN = auto()


@dataclass(frozen=True)
class RetryPolicy:
    """Política inmutable de reintentos."""
    max_retries: int = 3
    initial_delay_seconds: float = 0.1
    backoff_factor: float = 2.0
    exponential_backoff: bool = True

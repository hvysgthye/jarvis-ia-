"""
Contratos inmutables para la Capa de Capacidades (Capability Layer).
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional
import copy


class CapabilityTrustLevel(Enum):
    """Niveles de confianza ADR para capacidades internas y externas."""

    CORE_INTERNAL = "core_internal"
    WORKSPACE_SCOPED = "workspace_scoped"
    EXTERNAL_INTEGRATION = "external_integration"
    UNTRUSTED_PLUGIN = "untrusted_plugin"


@dataclass(frozen=True)
class CapabilityResult:
    """
    Resultado inmutable devuelto por una capability.
    Diseñado para garantizar un contrato determinista y estricto.
    """
    success: bool
    output_text: str
    data: Dict[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None
    confirmation_reason: Optional[str] = None

    def __post_init__(self):
        # Invariantes booleanos de completitud
        if self.success:
            if self.error_message is not None:
                raise ValueError("CapabilityResult con success=True no puede tener error_message.")
        else:
            if not self.error_message:
                raise ValueError("CapabilityResult con success=False DEBE tener un error_message descriptivo.")
        
        # Proteger 'data' contra mutaciones posteriores copiándolo en la inicialización
        # Utilizamos object.__setattr__ porque la dataclass es frozen.
        object.__setattr__(self, 'data', copy.deepcopy(self.data))

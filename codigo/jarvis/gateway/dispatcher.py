"""
Despachador del Core (CoreDispatcher) del Gateway Oficial.
"""

import sys
from pathlib import Path

codigo_path = Path(__file__).resolve().parent.parent
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.core import CoreEngine, CoreRequest, CoreResponse, CoreState
from .exceptions import GatewayDispatchError


class CoreDispatcher:
    """Encargado de entregar solicitudes al CoreEngine de forma segura."""

    def __init__(self, core_engine: CoreEngine):
        self._core_engine = core_engine

    def dispatch(self, core_request: CoreRequest) -> CoreResponse:
        if not self._core_engine:
            raise GatewayDispatchError("Instancia de CoreEngine no disponible para el despacho.")

        if self._core_engine.state != CoreState.READY:
            raise GatewayDispatchError(
                f"El CoreEngine no se encuentra en estado READY (Estado actual: {self._core_engine.state.name})."
            )

        try:
            return self._core_engine.process(core_request)
        except Exception as e:
            raise GatewayDispatchError(
                f"Fallo durante la comunicación/procesamiento en el Core: {str(e)}"
            )

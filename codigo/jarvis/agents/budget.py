"""
Presupuesto Compartido Atómico por Misión (`SharedMissionBudget`) para Swarm 2.0 (ADR-020).

Controla de forma thread-safe (`threading.RLock`) las 4 dimensiones simultáneas:
- `max_tokens`
- `max_cost_usd`
- `max_steps`
- `max_wall_time_s`

Garantía: ninguna combinación de reservas concurrentes ni commits puede exceder jamás el presupuesto asignado.
"""

import threading
import time
from typing import Any, Callable, Dict, Optional
import uuid

from .contracts import (
    BudgetReservation,
    BudgetSnapshot,
    MissionBudgetSpec,
    SwarmAgentRole,
)
from .exceptions import AgentException

_FLOAT_EPSILON = 1e-12


class BudgetExhaustedError(AgentException):
    """Lanzada antes de comprometer cuota cuando cualquier dimensión del presupuesto sería excedida."""

    def __init__(
        self,
        dimension: str,
        message: str,
        *,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        merged = dict(details or {})
        merged["dimension"] = dimension
        super().__init__(message, code="BUDGET_EXHAUSTED", details=merged)
        self.dimension = dimension


class SharedMissionBudget:
    """Controlador atómico y thread-safe de presupuesto compartido entre agentes de una misión."""

    def __init__(
        self,
        mission_id: str,
        spec: MissionBudgetSpec,
        *,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        if not isinstance(mission_id, str) or not mission_id.strip():
            raise ValueError("mission_id no puede estar vacío.")
        self.mission_id = mission_id.strip()
        self.spec = spec
        self._clock: Callable[[], float] = clock or time.monotonic
        self._started_at: float = float(self._clock())
        self._lock = threading.RLock()

        self._committed_tokens: int = 0
        self._committed_cost_usd: float = 0.0
        self._committed_steps: int = 0
        self._committed_tool_calls: int = 0
        self._active_reservations: Dict[str, BudgetReservation] = {}
        self._settled_ids: set = set()

    def _in_flight_totals(self, exclude_id: Optional[str] = None) -> tuple:
        tokens = 0
        cost = 0.0
        steps = 0
        tool_calls = 0
        for res_id, res in self._active_reservations.items():
            if exclude_id is not None and res_id == exclude_id:
                continue
            tokens += res.reserved_tokens
            cost += res.reserved_cost_usd
            steps += res.reserved_steps
            tool_calls += res.reserved_tool_calls
        return tokens, cost, steps, tool_calls

    def _elapsed_wall_time(self) -> float:
        return max(0.0, float(self._clock()) - self._started_at)

    def reserve(
        self,
        *,
        agent_role: SwarmAgentRole,
        tokens: int = 0,
        cost_usd: float = 0.0,
        steps: int = 1,
        tool_calls: int = 0,
    ) -> BudgetReservation:
        """Reserva atómicamente tokens, coste USD, pasos y tool_calls validando el tiempo transcurrido."""
        req_tokens = int(tokens)
        req_cost = float(cost_usd)
        req_steps = int(steps)
        req_tool_calls = int(tool_calls)
        if req_tokens < 0 or req_cost < 0.0 or req_steps < 0 or req_tool_calls < 0:
            raise ValueError("tokens, cost_usd, steps y tool_calls deben ser >= 0.")

        with self._lock:
            elapsed = self._elapsed_wall_time()
            if elapsed >= self.spec.max_wall_time_s - _FLOAT_EPSILON:
                raise BudgetExhaustedError(
                    "wall_time_s",
                    f"Presupuesto de tiempo agotado ({elapsed:.3f}s >= {self.spec.max_wall_time_s:.3f}s).",
                    details={"elapsed_wall_time_s": elapsed, "max_wall_time_s": self.spec.max_wall_time_s},
                )

            in_tokens, in_cost, in_steps, in_tool_calls = self._in_flight_totals()

            if self._committed_tokens + in_tokens + req_tokens > self.spec.max_tokens:
                raise BudgetExhaustedError(
                    "tokens",
                    f"Cuota de tokens excedida (solicitado={req_tokens}, usado+reservado={self._committed_tokens + in_tokens}, max={self.spec.max_tokens}).",
                    details={
                        "requested_tokens": req_tokens,
                        "used_and_reserved_tokens": self._committed_tokens + in_tokens,
                        "max_tokens": self.spec.max_tokens,
                    },
                )

            if self._committed_cost_usd + in_cost + req_cost > self.spec.max_cost_usd + _FLOAT_EPSILON:
                raise BudgetExhaustedError(
                    "cost_usd",
                    f"Cuota de coste USD excedida (solicitado={req_cost:.6f}, usado+reservado={self._committed_cost_usd + in_cost:.6f}, max={self.spec.max_cost_usd:.6f}).",
                    details={
                        "requested_cost_usd": req_cost,
                        "used_and_reserved_cost_usd": self._committed_cost_usd + in_cost,
                        "max_cost_usd": self.spec.max_cost_usd,
                    },
                )

            if self._committed_steps + in_steps + req_steps > self.spec.max_steps:
                raise BudgetExhaustedError(
                    "steps",
                    f"Cuota de pasos excedida (solicitado={req_steps}, usado+reservado={self._committed_steps + in_steps}, max={self.spec.max_steps}).",
                    details={
                        "requested_steps": req_steps,
                        "used_and_reserved_steps": self._committed_steps + in_steps,
                        "max_steps": self.spec.max_steps,
                    },
                )

            if (
                self.spec.max_tool_calls is not None
                and self._committed_tool_calls + in_tool_calls + req_tool_calls > self.spec.max_tool_calls
            ):
                raise BudgetExhaustedError(
                    "tool_calls",
                    f"Cuota de tool_calls excedida (solicitado={req_tool_calls}, usado+reservado={self._committed_tool_calls + in_tool_calls}, max={self.spec.max_tool_calls}).",
                    details={
                        "requested_tool_calls": req_tool_calls,
                        "used_and_reserved_tool_calls": self._committed_tool_calls + in_tool_calls,
                        "max_tool_calls": self.spec.max_tool_calls,
                    },
                )

            reservation = BudgetReservation(
                reservation_id=f"res_{uuid.uuid4().hex[:12]}",
                mission_id=self.mission_id,
                agent_role=agent_role,
                reserved_tokens=req_tokens,
                reserved_cost_usd=req_cost,
                reserved_steps=req_steps,
                created_at=time.time(),
                reserved_tool_calls=req_tool_calls,
            )
            self._active_reservations[reservation.reservation_id] = reservation
            return reservation

    def commit(
        self,
        reservation_id: str,
        actual_tokens: int,
        actual_cost_usd: float,
        *,
        actual_steps: Optional[int] = None,
        actual_tool_calls: Optional[int] = None,
    ) -> BudgetSnapshot:
        """Liquida una reserva con el consumo real, devolviendo al pool cualquier saldo no utilizado."""
        act_tokens = int(actual_tokens)
        act_cost = float(actual_cost_usd)
        if act_tokens < 0 or act_cost < 0.0:
            raise ValueError("actual_tokens y actual_cost_usd deben ser >= 0.")
        if actual_steps is not None and int(actual_steps) < 0:
            raise ValueError("actual_steps debe ser >= 0.")
        if actual_tool_calls is not None and int(actual_tool_calls) < 0:
            raise ValueError("actual_tool_calls debe ser >= 0.")

        with self._lock:
            res = self._active_reservations.get(reservation_id)
            if res is None:
                if reservation_id in self._settled_ids:
                    raise ValueError(f"La reserva '{reservation_id}' ya fue liquidada o liberada.")
                raise KeyError(f"Reserva desconocida: '{reservation_id}'.")

            eff_steps = res.reserved_steps if actual_steps is None else int(actual_steps)
            eff_tool_calls = (
                res.reserved_tool_calls if actual_tool_calls is None else int(actual_tool_calls)
            )
            other_tokens, other_cost, other_steps, other_tool_calls = self._in_flight_totals(
                exclude_id=reservation_id
            )

            if self._committed_tokens + other_tokens + act_tokens > self.spec.max_tokens:
                raise BudgetExhaustedError(
                    "tokens",
                    f"Commit excede max_tokens ({self._committed_tokens + other_tokens + act_tokens} > {self.spec.max_tokens}).",
                )
            if self._committed_cost_usd + other_cost + act_cost > self.spec.max_cost_usd + _FLOAT_EPSILON:
                raise BudgetExhaustedError(
                    "cost_usd",
                    f"Commit excede max_cost_usd ({self._committed_cost_usd + other_cost + act_cost:.6f} > {self.spec.max_cost_usd:.6f}).",
                )
            if self._committed_steps + other_steps + eff_steps > self.spec.max_steps:
                raise BudgetExhaustedError(
                    "steps",
                    f"Commit excede max_steps ({self._committed_steps + other_steps + eff_steps} > {self.spec.max_steps}).",
                )
            if (
                self.spec.max_tool_calls is not None
                and self._committed_tool_calls + other_tool_calls + eff_tool_calls > self.spec.max_tool_calls
            ):
                raise BudgetExhaustedError(
                    "tool_calls",
                    f"Commit excede max_tool_calls ({self._committed_tool_calls + other_tool_calls + eff_tool_calls} > {self.spec.max_tool_calls}).",
                )

            del self._active_reservations[reservation_id]
            self._settled_ids.add(reservation_id)
            self._committed_tokens += act_tokens
            self._committed_cost_usd = round(self._committed_cost_usd + act_cost, 10)
            self._committed_steps += eff_steps
            self._committed_tool_calls += eff_tool_calls
            return self.snapshot()

    def release(self, reservation_id: str) -> BudgetSnapshot:
        """Libera la cuota reservada de una operación cancelada o fallida (idempotente si ya fue liberada)."""
        with self._lock:
            if reservation_id in self._active_reservations:
                del self._active_reservations[reservation_id]
                self._settled_ids.add(reservation_id)
                return self.snapshot()
            if reservation_id in self._settled_ids:
                return self.snapshot()
            raise KeyError(f"Reserva desconocida: '{reservation_id}'.")

    def snapshot(self) -> BudgetSnapshot:
        """Retorna una instantánea inmutable (`BudgetSnapshot`) del estado actual del presupuesto."""
        with self._lock:
            in_tokens, in_cost, in_steps, in_tool_calls = self._in_flight_totals()
            elapsed = self._elapsed_wall_time()

            rem_tokens = max(0, self.spec.max_tokens - (self._committed_tokens + in_tokens))
            rem_cost = max(0.0, round(self.spec.max_cost_usd - (self._committed_cost_usd + in_cost), 10))
            rem_steps = max(0, self.spec.max_steps - (self._committed_steps + in_steps))
            rem_time = max(0.0, round(self.spec.max_wall_time_s - elapsed, 6))
            rem_tool_calls = (
                max(0, self.spec.max_tool_calls - (self._committed_tool_calls + in_tool_calls))
                if self.spec.max_tool_calls is not None
                else None
            )

            exhausted = (
                rem_tokens <= 0
                or rem_cost <= _FLOAT_EPSILON
                or rem_steps <= 0
                or rem_time <= _FLOAT_EPSILON
                or (rem_tool_calls is not None and rem_tool_calls <= 0)
            )

            return BudgetSnapshot(
                mission_id=self.mission_id,
                spec=self.spec,
                committed_tokens=self._committed_tokens,
                reserved_tokens=in_tokens,
                remaining_tokens=rem_tokens,
                committed_cost_usd=self._committed_cost_usd,
                reserved_cost_usd=round(in_cost, 10),
                remaining_cost_usd=rem_cost,
                committed_steps=self._committed_steps,
                reserved_steps=in_steps,
                remaining_steps=rem_steps,
                elapsed_wall_time_s=round(elapsed, 6),
                remaining_wall_time_s=rem_time,
                active_reservations=len(self._active_reservations),
                exhausted=exhausted,
                captured_at=time.time(),
                committed_tool_calls=self._committed_tool_calls,
                reserved_tool_calls=in_tool_calls,
                remaining_tool_calls=rem_tool_calls,
            )

"""
Pruebas Unitarias de Resiliencia y Tolerancia a Fallos (codigo/resilience/).
Fase III — Programa E.
"""

import sys
import unittest
from pathlib import Path

# Añadir directorio 'codigo' al path
codigo_path = Path(__file__).resolve().parent.parent / "codigo"
if str(codigo_path) not in sys.path:
    sys.path.insert(0, str(codigo_path))

from jarvis.resilience import (
    Bulkhead,
    BulkheadFullException,
    ChaosInjectionException,
    ChaosTestingEngine,
    CircuitBreaker,
    CircuitBreakerOpenException,
    RateLimiter,
    RateLimiterExceededException,
    RetryEngine,
    RetryPolicy,
)


class TestEnterpriseResilience(unittest.TestCase):

    def test_01_retry_engine_success_after_retries(self):
        attempts = []

        def failing_action():
            attempts.append(1)
            if len(attempts) < 2:
                raise ValueError("Fallo temporal")
            return "OK"

        retry_engine = RetryEngine(policy=RetryPolicy(max_retries=3, initial_delay_seconds=0.01))
        res = retry_engine.execute_with_retry(failing_action)
        self.assertEqual(res, "OK")
        self.assertEqual(len(attempts), 2)

    def test_02_circuit_breaker_transitions(self):
        cb = CircuitBreaker(failure_threshold=2, reset_timeout_seconds=0.1)

        def bad_action():
            raise RuntimeError("Error de servicio")

        with self.assertRaises(RuntimeError):
            cb.execute(bad_action)
        with self.assertRaises(RuntimeError):
            cb.execute(bad_action)

        # Ahora debe estar en estado OPEN
        with self.assertRaises(CircuitBreakerOpenException):
            cb.execute(bad_action)

    def test_03_rate_limiter(self):
        limiter = RateLimiter(max_calls_per_window=2, window_seconds=1.0)
        limiter.acquire("api")
        limiter.acquire("api")

        with self.assertRaises(RateLimiterExceededException):
            limiter.acquire("api")

    def test_04_chaos_testing_engine(self):
        chaos = ChaosTestingEngine()
        chaos.inject_failure("MemoryEngine", "TIMEOUT")
        chaos.enable_chaos()

        with self.assertRaises(ChaosInjectionException):
            chaos.evaluate_chaos("MemoryEngine")

    def test_05_bulkhead_limit(self):
        bh = Bulkhead(max_concurrent=1)
        bh.enter()
        with self.assertRaises(BulkheadFullException):
            bh.enter()
        bh.leave()
        bh.enter()

    def test_06_retry_exhaustion_raises_last_exception(self):
        def permanent_failure():
            raise ValueError("Fallo permanente")

        retry_engine = RetryEngine(policy=RetryPolicy(max_retries=2, initial_delay_seconds=0.01))
        with self.assertRaises(ValueError):
            retry_engine.execute_with_retry(permanent_failure)


if __name__ == "__main__":
    unittest.main()

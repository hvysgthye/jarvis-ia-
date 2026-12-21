"""
Pruebas Unitarias de Resiliencia y Tolerancia a Fallos (codigo/resilience/).
Fase III — Programa E.
"""

import threading
import time
import unittest

from jarvis.resilience import (
    Bulkhead,
    BulkheadFullException,
    ChaosInjectionException,
    ChaosTestingEngine,
    CircuitBreaker,
    CircuitBreakerOpenException,
    CircuitState,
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

    def test_07_circuit_breaker_resets_failure_count_on_success_in_closed(self):
        cb = CircuitBreaker(failure_threshold=3, reset_timeout_seconds=1.0)

        def fail_once():
            raise RuntimeError("transient error")

        for _ in range(5):
            with self.assertRaises(RuntimeError):
                cb.execute(fail_once)
            with self.assertRaises(RuntimeError):
                cb.execute(fail_once)
            # Dos fallos seguidos de un éxito en CLOSED deben resetear _failure_count a 0
            self.assertEqual(cb.execute(lambda: "ok"), "ok")
            self.assertEqual(cb.state, CircuitState.CLOSED)
            self.assertEqual(cb._failure_count, 0)

    def test_08_circuit_breaker_half_open_allows_only_single_concurrent_probe(self):
        cb = CircuitBreaker(failure_threshold=1, reset_timeout_seconds=0.03)
        with self.assertRaises(RuntimeError):
            cb.execute(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertEqual(cb.state, CircuitState.OPEN)

        time.sleep(0.05)
        self.assertEqual(cb.state, CircuitState.HALF_OPEN)

        probe_started = threading.Event()
        release_probe = threading.Event()
        results = []
        rejected = []

        def slow_probe():
            probe_started.set()
            release_probe.wait(timeout=2.0)
            return "recovered"

        t1 = threading.Thread(target=lambda: results.append(cb.execute(slow_probe)))
        t1.start()
        self.assertTrue(probe_started.wait(timeout=2.0))

        # Mientras la sonda única está en vuelo en HALF_OPEN, cualquier otra petición es rechazada
        def competing_call():
            try:
                cb.execute(lambda: "should_not_run")
            except CircuitBreakerOpenException as exc:
                rejected.append(str(exc))

        t2 = threading.Thread(target=competing_call)
        t3 = threading.Thread(target=competing_call)
        t2.start()
        t3.start()
        t2.join(timeout=2.0)
        t3.join(timeout=2.0)

        self.assertEqual(len(rejected), 2)
        release_probe.set()
        t1.join(timeout=2.0)

        self.assertEqual(results, ["recovered"])
        self.assertEqual(cb.state, CircuitState.CLOSED)
        self.assertEqual(cb._failure_count, 0)


if __name__ == "__main__":
    unittest.main()

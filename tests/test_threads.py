import threading
import time

from sim.engine import Airport
from sim.sync import RWLock


def test_engine_survives_concurrent_threads():
    """Plusieurs threads font step/inject/snapshot/metrics en même temps ; les invariantes tiennent."""
    ap = Airport(seed=11, policy="FCFS", scenario="demo")
    ap.step_size = 5.0
    errors, stop = [], threading.Event()
    last_t = []

    def stepper():
        try:
            while not stop.is_set() and not ap.is_finished():
                ap.step(5)
        except Exception as e:                      # pragma: no cover
            errors.append(("step", repr(e)))

    def injector():
        try:
            names = [("VEHICLE_BREAKDOWN", {"vehicle": "BAGGAGE1"}),
                     ("SAFETY_ALERT", {"stand": "S3", "seconds": 30}),
                     ("MAINTENANCE_ALERT", {"rotation": "R1", "extra_min": 2})]
            i = 0
            while not stop.is_set() and not ap.is_finished():
                n, d = names[i % 3]
                ap.inject(n, d)
                i += 1
                time.sleep(0.002)
        except Exception as e:                      # pragma: no cover
            errors.append(("inject", repr(e)))

    def reader():
        try:
            while not stop.is_set() and not ap.is_finished():
                s = ap.snapshot()
                last_t.append(s["t"])
                ap.metrics()
                ap.check_invariants()
        except Exception as e:                      # pragma: no cover
            errors.append(("read", repr(e)))

    threads = [threading.Thread(target=f) for f in (stepper, stepper, injector, reader, reader)]
    for t in threads:
        t.start()
    deadline = time.time() + 60
    for t in threads:
        t.join(max(0.1, deadline - time.time()))
    stop.set()
    assert not errors, errors
    assert ap.is_finished()
    assert last_t == sorted(last_t)                 # le temps ne recule jamais pour un lecteur
    ap.check_invariants()


def test_wait_job_done_condition():
    ap = Airport(seed=1)
    ap.step_size = 5.0
    result = {}

    def waiter():
        result["ok"] = ap.wait_job_done("R1", "deboard", timeout=20)

    th = threading.Thread(target=waiter)
    th.start()
    for _ in range(200):
        ap.step(5)
        time.sleep(0.001)
        if not th.is_alive():
            break
    th.join(5)
    assert result.get("ok") is True


def test_wait_job_done_times_out():
    ap = Airport(seed=1)
    assert ap.wait_job_done("R6", "pushback", timeout=0.1) is False


def test_wait_job_done_does_not_deadlock_with_completion():
    ap = Airport(seed=1)
    waiter_started = threading.Event()
    completion_done = threading.Event()
    result = {}

    def waiter():
        waiter_started.set()
        result["done"] = ap.wait_job_done("R1", "deboard", timeout=1.0)

    def complete():
        with ap._rw.write():
            ap.rotations["R1"].job("deboard").status = "DONE"
            with ap._cond:
                ap._cond.notify_all()
        completion_done.set()

    with ap._rw.write():
        waiting = threading.Thread(target=waiter, daemon=True)
        waiting.start()
        assert waiter_started.wait(1)

        # With the old lock order, the waiter owns _cond while blocked on the
        # write lock. Give it time to reach that point before queuing completion.
        until = time.monotonic() + 0.2
        condition_held = False
        while time.monotonic() < until:
            if not ap._cond.acquire(blocking=False):
                condition_held = True
                break
            ap._cond.release()
            time.sleep(0.001)
        if not condition_held:
            time.sleep(0.02)

        completer = threading.Thread(target=complete, daemon=True)
        completer.start()
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            with ap._rw._cond:
                if ap._rw._waiting_writers:
                    break
            time.sleep(0.001)

    waiting.join(1)
    completer.join(1)
    assert completion_done.is_set()
    assert result.get("done") is True
    assert not waiting.is_alive() and not completer.is_alive()


def test_rwlock_readers_share_writers_exclude():
    lock = RWLock()
    inside, max_inside, shared = [0], [0], []

    def reader():
        with lock.read():
            inside[0] += 1
            max_inside[0] = max(max_inside[0], inside[0])
            time.sleep(0.02)
            inside[0] -= 1

    ts = [threading.Thread(target=reader) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert max_inside[0] > 1                        # plusieurs lecteurs en parallèle

    counter = [0]

    def writer():
        for _ in range(2000):
            with lock.write():
                v = counter[0]
                counter[0] = v + 1                  # section critique

    ws = [threading.Thread(target=writer) for _ in range(4)]
    [t.start() for t in ws]
    [t.join() for t in ws]
    assert counter[0] == 8000

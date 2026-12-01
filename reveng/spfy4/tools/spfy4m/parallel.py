"""Parallel execution helpers — with mandatory per-item progress.

RULE: every long-running loop in this project shows a tqdm bar. Silent loops
have repeatedly looked like hangs, and a script that might be wedged is a
script nobody trusts enough to leave running.

Renders are SUBPROCESS calls, so threads are the right tool (the GIL is
released while the child runs) and the cap is the machine's core count.
Pure-Python numeric work (pyworld F0) is GIL-bound and wants processes
instead — `pmap_proc`.
"""
import os
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
from concurrent.futures import as_completed

try:
    from tqdm import tqdm
except ImportError:                                   # pragma: no cover
    def tqdm(it=None, **kw):                          # minimal shim
        return it if it is not None else _Null()

    class _Null:
        def update(self, *_a):
            pass

        def close(self):
            pass


def default_workers(reserve=4):
    """Leave headroom so the desktop stays responsive during a long run."""
    return max(1, (os.cpu_count() or 8) - reserve)


def pmap(fn, items, workers=None, desc="working", unit="item", ordered=True):
    """Thread-parallel map with a live progress bar.

    Results come back in INPUT order by default -- unordered results have
    silently mismatched labels to values in this project before.
    Exceptions are captured per item and returned as ('__error__', repr) so
    one bad item cannot kill a whole sweep.
    """
    items = list(items)
    if not items:
        return []
    workers = workers or default_workers()
    out = [None] * len(items)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_guard, fn, it): i for i, it in enumerate(items)}
        with tqdm(total=len(items), desc=desc, unit=unit,
                  dynamic_ncols=True, leave=False) as bar:
            for f in as_completed(futs):
                out[futs[f]] = f.result()
                bar.update(1)
    return out if ordered else [o for o in out]


def pmap_proc(fn, items, workers=None, desc="working", unit="item"):
    """Process-parallel map for GIL-bound numeric work. `fn` must be a
    module-level function (picklable)."""
    items = list(items)
    if not items:
        return []
    workers = workers or default_workers()
    out = [None] * len(items)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fn, it): i for i, it in enumerate(items)}
        with tqdm(total=len(items), desc=desc, unit=unit,
                  dynamic_ncols=True, leave=False) as bar:
            for f in as_completed(futs):
                try:
                    out[futs[f]] = f.result()
                except Exception as e:                # noqa: BLE001
                    out[futs[f]] = ("__error__", repr(e))
                bar.update(1)
    return out


def _guard(fn, item):
    try:
        return fn(item)
    except Exception as e:                            # noqa: BLE001
        return ("__error__", repr(e))


def gpu_available():
    """True if a CUDA torch is importable. The CREPE venv
    (/home/wags/ctmp/spfy4_crepe_venv, torch cu126) is the only GPU path here;
    pyworld/harvest is CPU-only, so most F0 work cannot use the GPU."""
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:                                 # noqa: BLE001
        return False

"""fe_dur_step / fe_pau_target_ms (spfy/src/fe_host/fe_parse.c) in float32, for a pau of P ms starting at clock T ms.
  python fe_pau_target.py P T [T ...]"""
import sys

import numpy as np

K = np.float64(np.float32(0.001))


def target(p, t0):
    prev_end = np.float32(np.float64(t0) * K)
    end = np.float32(np.float64(t0 + p) * K)
    mid = (np.float64(end) + np.float64(prev_end)) * 0.5
    h1 = np.float32(mid - np.float64(prev_end))
    h2 = np.float32(np.float64(end) - mid)
    acc = np.float32(np.float32(0.0) + h1)
    acc = np.float32(acc + h2)
    return np.float32(np.float32(acc / np.float32(2.0)) * np.float32(1000.0))


def main():
    p = int(sys.argv[1])
    for t in sys.argv[2:]:
        v = target(p, int(t))
        print(f"clock {t:>5s} ms: target {float(v):.9f}  round-half-even {int(np.rint(v))}  ceil {int(np.ceil(v))}")


if __name__ == "__main__":
    main()

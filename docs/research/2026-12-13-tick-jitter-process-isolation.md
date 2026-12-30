# Tick jitter: perception in the Governor's process vs its own process

Date: 2026-12-13. Label: SYNTHETIC, cloud Linux (4 CPUs, Python 3.13), not the MSI.

## Finding

Perception-like work in the same Python process as the 120 Hz Governor loop makes the tick uneven; moving that work into its own process removes it. Tuning the garbage collector helps a little but does not fix it.

| Mode (30 s each, `scripts/bench/tick_contention.py`) | Tick interval median | p99 | max |
| --- | --- | --- | --- |
| Tick loop alone | 8.47 ms | 8.59 ms | 10.3 ms |
| Perception thread in the same process | 8.46 ms | 21.2 ms | 43.3 ms |
| Same, with `gc.freeze()` and a raised gen-0 threshold | 8.48 ms | 18.3 ms | 30.9 ms |
| Perception in a separate process | 8.46 ms | 8.56 ms | 12.0 ms |

An earlier 60 s run of the same setup gave p99 23.2 ms and max 56.0 ms in the same-process case, with garbage-collection pauses up to 53 ms. The perception load is synthetic: NumPy work on a random 1080p frame plus Python object churn at 30 fps.

## Why it matters

E-06 proposes p99 ≤ 12 ms. On this machine the same-process case fails that and the separate-process case passes. The cause is the GIL plus collector pauses, not Python's speed: the tick itself takes about 0.04–0.13 ms (`docs/architecture/RUNTIME.md`).

## Next

1. Run `PYTHONPATH=src python scripts/bench/tick_contention.py --seconds 600` on the MSI.
2. If the same-process case fails E-06 there too, keep perception, supervision and model clients out of the Governor's process. The signed ZMQ intent ingress already lets them run elsewhere.
3. Consider a Rust or C++ tick loop only if E-06 still fails with the Governor alone in its process.

#!/bin/sh
# Build the join-cost C tools natively (64-bit: the table can exceed 2 GB of working set on a 3.1M-unit voice).
# -fopenmp on vb_hash_cost: the per-right-unit loop is independent (guarded by #ifdef _OPENMP in the source).
set -e
D="$(cd "$(dirname "$0")" && pwd)"
gcc -O2 -Wall -Wextra -o "$D/vb_hash_pack" "$D/vb_hash_pack.c" -lm
echo "built $D/vb_hash_pack"
gcc -O2 -Wall -Wextra -fopenmp -o "$D/vb_hash_cost" "$D/vb_hash_cost.c" -lm
echo "built $D/vb_hash_cost"

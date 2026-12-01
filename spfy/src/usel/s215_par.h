#ifndef SPFY_USEL_S215_PAR_H
#define SPFY_USEL_S215_PAR_H

#include <stdint.h>

/* fn(ctx, k) for every k in [0, n), spread over threads. The jobs must not
 * depend on one another: each writes only its own outputs, so the result is
 * the same whatever the thread count or timing.
 *
 * Threads: SPFY_S215_THREADS if set (1 = none), else the machine's
 * processors, at most 16. */
typedef void (*spfy_s215_job_fn)(void *ctx, uint32_t k);
void spfy_s215_parallel(uint32_t n, spfy_s215_job_fn fn, void *ctx);

#endif

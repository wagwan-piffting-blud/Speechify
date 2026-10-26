/* Pitch-mark store - reads the engine's own pmindex/pmdata pair. */

#ifndef SPFY_PROSODY_PMARKS_H
#define SPFY_PROSODY_PMARKS_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    uint32_t  rate;
    uint32_t  n_units;
    uint32_t *index;
    int16_t  *data;
    size_t    n_data;
} spfy_pmarks_t;

/* Load "<stem>.pmindex" + "<stem>.pmdata". */
int  spfy_pmarks_load(const char *stem, spfy_pmarks_t *out);

void spfy_pmarks_free(spfy_pmarks_t *t);

/* Re-express every period at `rate` (the VDB's), so marks measured on the
 * 8 kHz bank drive a sample-locked 16 kHz one. No-op when the rates agree. */
int  spfy_pmarks_set_rate(spfy_pmarks_t *t, uint32_t rate);

/* The pmindex/pmdata stem for a VDB path: `<dir>/tom8.vdb` -> `<dir>/tom8`.
 * When that pair is absent and the name ends in a rate (`tom16`), the 8 kHz
 * sibling `<dir>/tom8` is tried. Returns 0 when a .pmindex exists at the
 * stem written to `out`; -1 otherwise, with `out` holding the plain stem. */
int  spfy_pmarks_stem_for_vdb(const char *vdb_path, char *out, size_t out_n);

/* Periods for one unit. */
int  spfy_pmarks_get(const spfy_pmarks_t *t, uint32_t uid,
                     const int16_t **periods);

#ifdef __cplusplus
}
#endif

#endif

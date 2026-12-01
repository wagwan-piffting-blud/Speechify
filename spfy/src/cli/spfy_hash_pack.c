/* Pack (uid_right, uid_left, cost) triples into a VIN `hash` chunk payload with
 * the builder's own packer (largest row first), for tools that prune a voice's
 * join table without re-costing it.
 *   spfy_hash_pack PAIRS.bin N_ROWS OUT.bin
 * PAIRS.bin: little-endian records {u32 uid_right, u32 uid_left, f32 cost}. */
#include "../usel/hash_build.h"

#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv)
{
    if (argc != 4) {
        fprintf(stderr, "usage: %s PAIRS.bin N_ROWS OUT.bin\n", argv[0]);
        return 2;
    }
    FILE *f = fopen(argv[1], "rb");
    if (!f) { perror(argv[1]); return 1; }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    size_t n_pairs = (size_t)n / sizeof(spfy_hash_pair);
    spfy_hash_pair *p = (spfy_hash_pair *)malloc(n_pairs ? n_pairs * sizeof *p : 1u);
    if (!p || fread(p, sizeof *p, n_pairs, f) != n_pairs) { fclose(f); return 1; }
    fclose(f);
    spfy_hash_table t;
    if (spfy_hash_build(p, n_pairs, (uint32_t)strtoul(argv[2], NULL, 10), SPFY_HASH_ORDER_FFD, &t) != 0) {
        fprintf(stderr, "hash_build failed\n");
        return 1;
    }
    uint8_t *out = NULL;
    size_t out_n = 0;
    if (spfy_hash_serialise(&t, &out, &out_n) != 0) return 1;
    FILE *o = fopen(argv[3], "wb");
    if (!o || fwrite(out, 1, out_n, o) != out_n) return 1;
    fclose(o);
    printf("%zu pairs -> %u cells (%.1f%% fill), %zu bytes\n", n_pairs, t.n_cells,
           t.n_cells ? 100.0 * (double)n_pairs / t.n_cells : 0.0, out_n);
    spfy_hash_table_free(&t);
    free(out);
    free(p);
    return 0;
}

/* Score rows with a packed tree model, for checking usel/gbdt.c against
 * LightGBM (reveng/s215/gbdt_check.py).
 *   spfy_gbdt_eval MODEL.sgbt ROWS.f64 OUT.f64 [--raw]
 * ROWS.f64: little-endian doubles, n_rows x the model's feature count.
 * OUT.f64: one double per row (the transformed score, or the raw sum). */
#include "../usel/gbdt.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv)
{
    if (argc < 4) {
        fprintf(stderr, "usage: %s MODEL.sgbt ROWS.f64 OUT.f64 [--raw]\n", argv[0]);
        return 2;
    }
    int raw = argc > 4 && strcmp(argv[4], "--raw") == 0;
    spfy_gbdt_t m;
    if (spfy_gbdt_load(argv[1], &m) != 0) {
        fprintf(stderr, "%s: cannot load\n", argv[1]);
        return 1;
    }
    FILE *f = fopen(argv[2], "rb");
    if (!f) { perror(argv[2]); return 1; }
    fseek(f, 0, SEEK_END);
    long bytes = ftell(f);
    fseek(f, 0, SEEK_SET);
    size_t n_rows = (size_t)bytes / (sizeof(double) * m.n_features);
    double *x = (double *)malloc(n_rows ? n_rows * m.n_features * sizeof *x : 1u);
    double *y = (double *)malloc(n_rows ? n_rows * sizeof *y : 1u);
    if (!x || !y || fread(x, sizeof(double) * m.n_features, n_rows, f) != n_rows) {
        fclose(f);
        return 1;
    }
    fclose(f);
    for (size_t r = 0; r < n_rows; ++r) {
        const double *row = x + r * m.n_features;
        y[r] = raw ? spfy_gbdt_raw(&m, row) : spfy_gbdt_predict(&m, row);
    }
    FILE *o = fopen(argv[3], "wb");
    if (!o || fwrite(y, sizeof *y, n_rows, o) != n_rows) return 1;
    fclose(o);
    printf("%zu rows, %u trees, %u features\n", n_rows, m.n_trees, m.n_features);
    free(x);
    free(y);
    spfy_gbdt_free(&m);
    return 0;
}

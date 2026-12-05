#include "s215.h"
#include "s215_par.h"

#include "../../include/spfy/spfy.h"
#include "../common/file_io.h"
#include "../common/le.h"
#include "../common/log.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

/* Every number below is computed the way reveng/s215/tom_chain.py computes
 * it (numpy, float32 unless noted), in the same order, so the rows handed to
 * the tree models are the same bits. This file is compiled for SSE
 * arithmetic for that reason (see CMakeLists.txt). */

typedef struct {
    const uint8_t *p;
    uint32_t       type, ndim, dims[4];
    uint64_t       bytes;
} entry_t;

static uint64_t le_u64(const uint8_t *p)
{
    return (uint64_t)spfy_le_u32(p) | ((uint64_t)spfy_le_u32(p + 4) << 32);
}

static int find_opt(const spfy_s215_t *m, const char *name, uint32_t type, entry_t *e)
{
    uint32_t n = spfy_le_u32(m->buf + 8);
    for (uint32_t i = 0; i < n; ++i) {
        const uint8_t *r = m->buf + 16 + (size_t)i * 64u;
        if (strncmp((const char *)r, name, 24) != 0) continue;
        e->type = spfy_le_u32(r + 24);
        e->ndim = spfy_le_u32(r + 28);
        for (int k = 0; k < 4; ++k) e->dims[k] = spfy_le_u32(r + 32 + 4 * k);
        uint64_t off = le_u64(r + 48);
        e->bytes = le_u64(r + 56);
        if (e->type != type || off > m->n_buf || e->bytes > m->n_buf - off || (off & 7u)) return -1;
        e->p = m->buf + off;
        return 1;
    }
    return 0;
}

static int find(const spfy_s215_t *m, const char *name, uint32_t type, entry_t *e)
{
    if (find_opt(m, name, type, e) == 1) return SPFY_OK;
    spfy_log_err("s215: entry '%s' missing or malformed", name);
    return SPFY_E_FORMAT;
}

static int get_i32(const spfy_s215_t *m, const char *name, const int32_t **out, uint64_t want, entry_t *e)
{
    int rc = find(m, name, 1u, e);
    if (rc != SPFY_OK) return rc;
    if (want && e->bytes != want * 4u) {
        spfy_log_err("s215: '%s' has the wrong size", name);
        return SPFY_E_FORMAT;
    }
    *out = (const int32_t *)(const void *)e->p;
    return SPFY_OK;
}

static int get_f32(const spfy_s215_t *m, const char *name, const float **out, uint64_t want, entry_t *e)
{
    int rc = find(m, name, 2u, e);
    if (rc != SPFY_OK) return rc;
    if (want && e->bytes != want * 4u) {
        spfy_log_err("s215: '%s' has the wrong size", name);
        return SPFY_E_FORMAT;
    }
    *out = (const float *)(const void *)e->p;
    return SPFY_OK;
}

static int get_scalar(const spfy_s215_t *m, const char *name, int32_t *out)
{
    entry_t e;
    const int32_t *p;
    int rc = get_i32(m, name, &p, 1u, &e);
    if (rc == SPFY_OK) *out = p[0];
    return rc;
}

static int get_model(const spfy_s215_t *m, const char *name, spfy_gbdt_t *out)
{
    entry_t e;
    int rc = find(m, name, 4u, &e);
    if (rc != SPFY_OK) return rc;
    return spfy_gbdt_parse(e.p, (size_t)e.bytes, out);
}

static const int32_t *g_sort_units;

static int by_unit(const void *a, const void *b)
{
    int32_t x = *(const int32_t *)a, y = *(const int32_t *)b;
    if (g_sort_units[x] != g_sort_units[y]) return g_sort_units[x] < g_sort_units[y] ? -1 : 1;
    return x < y ? -1 : (x > y);
}

int spfy_s215_load(const char *path, spfy_s215_t *m)
{
    const union { uint32_t u; uint8_t b[4]; } endian = { 1u };
    if (!path || !m) return SPFY_E_INVAL;
    memset(m, 0, sizeof *m);
    if (!endian.b[0]) return SPFY_E_NOTSUP;
    int rc = spfy_map_file(path, &m->buf, &m->n_buf, &m->mapped);
    if (rc != SPFY_OK) return rc;
    if (m->n_buf < 16 || memcmp(m->buf, "S215", 4) != 0 || spfy_le_u32(m->buf + 4) != 1u
        || (uint64_t)16 + (uint64_t)spfy_le_u32(m->buf + 8) * 64u > m->n_buf) {
        spfy_log_err("s215: %s is not a version 1 model file", path);
        spfy_s215_free(m);
        return SPFY_E_FORMAT;
    }
    entry_t e;
    int32_t v[11] = { 0 };
    static const char *const names[11] = { "nl", "K", "LA", "EXT", "NF", "O_BRK", "O_PROP", "NPROP",
                                           "pau", "curve_off", "curve_max" };
    for (int i = 0; i < 11 && rc == SPFY_OK; ++i) rc = get_scalar(m, names[i], &v[i]);
    if (rc == SPFY_OK) rc = get_i32(m, "cls", &m->cls, 0, &e);
    if (rc != SPFY_OK) { spfy_s215_free(m); return rc; }
    m->nl = (uint32_t)v[0];  m->K = (uint32_t)v[1];  m->LA = (uint32_t)v[2];  m->EXT = (uint32_t)v[3];
    m->NF = (uint32_t)v[4];  m->O_BRK = (uint32_t)v[5];  m->O_PROP = (uint32_t)v[6];  m->NPROP = (uint32_t)v[7];
    m->pau = v[8];  m->curve_off = v[9];  m->curve_max = v[10];
    m->n_units = e.dims[0];
    uint64_t n = m->n_units, nl = m->nl;

    rc = get_i32(m, "ctx", &m->ctx, n * 4u, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "f0_start", &m->f0_start, n, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "f0_mid", &m->f0_mid, n, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "f0_end", &m->f0_end, n, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "dur_like", &m->dur_like, n, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "file_idx", &m->file_idx, n, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "jt_ptr", &m->jt_ptr, n + 1u, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "jt_left", &m->jt_left, 0, &e);
    if (rc == SPFY_OK) rc = get_f32(m, "jt_cost", &m->jt_cost, e.bytes / 4u, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "l2f", &m->l2f, nl, &e);
    if (rc == SPFY_OK) rc = get_i32(m, "list_keys", &m->list_keys, 0, &e);
    if (rc == SPFY_OK) {
        m->n_lists = e.dims[0];
        rc = get_i32(m, "list_ptr", &m->list_ptr, (uint64_t)m->n_lists + 1u, &e);
    }
    if (rc == SPFY_OK) rc = get_i32(m, "list_units", &m->list_units, 0, &e);
    size_t n_list_units = rc == SPFY_OK ? (size_t)(e.bytes / 4u) : 0u;
    if (rc == SPFY_OK) rc = get_f32(m, "T", &m->T, 2u * nl * 4u * nl * nl, &e);
    if (rc == SPFY_OK) rc = get_f32(m, "llr", &m->llr, (uint64_t)SPFY_S215_SP * 960u * 16u, &e);
    if (rc == SPFY_OK) rc = get_f32(m, "U", &m->U, 0, &e);
    if (rc == SPFY_OK) {
        m->n_ucols = e.dims[1];
        if (e.dims[0] != m->n_units) rc = SPFY_E_FORMAT;
    }
    if (rc == SPFY_OK) rc = get_f32(m, "uprops", &m->uprops, n * m->NPROP, &e);
    if (rc == SPFY_OK) rc = get_f32(m, "prop_sd", &m->prop_sd, m->NPROP, &e);
    if (rc == SPFY_OK) rc = get_f32(m, "acz", &m->acz, 0, &e);
    if (rc == SPFY_OK) {
        m->n_ac = e.dims[1];
        if (e.dims[0] != m->n_units) rc = SPFY_E_FORMAT;
    }
    if (rc == SPFY_OK) rc = get_f32(m, "phone_dur", &m->phone_dur, n, &e);
    if (rc == SPFY_OK) rc = find(m, "cont", 0u, &e);
    if (rc == SPFY_OK) { m->cont = e.p; if (e.bytes != n) rc = SPFY_E_FORMAT; }
    if (rc == SPFY_OK) {
        int fk = find_opt(m, "keep", 0u, &e);
        if (fk < 0 || (fk == 1 && e.bytes != n)) rc = SPFY_E_FORMAT;
        else if (fk == 1) m->keep = e.p;
    }
    if (rc == SPFY_OK) {
        int fc = find_opt(m, "carrier", 0u, &e);
        if (fc < 0 || (fc == 1 && e.bytes != n)) rc = SPFY_E_FORMAT;
        else if (fc == 1) m->carrier = e.p;
    }
    if (rc == SPFY_OK) rc = find(m, "sp", 0u, &e);
    if (rc == SPFY_OK) { m->sp = e.p; if (e.bytes != n * SPFY_S215_SP) rc = SPFY_E_FORMAT; }
    if (rc == SPFY_OK) rc = find(m, "curve", 3u, &e);
    if (rc == SPFY_OK) { m->curve = (const double *)(const void *)e.p; if (e.bytes != (uint64_t)m->curve_max * 8u) rc = SPFY_E_FORMAT; }
    if (rc == SPFY_OK) {
        int fv = find_opt(m, "v2_flags", 1u, &e);
        if (fv < 0 || (fv == 1 && e.bytes != 4u)) rc = SPFY_E_FORMAT;
        else if (fv == 1) m->v2_flags = (uint32_t)((const int32_t *)(const void *)e.p)[0];
    }
    if (rc == SPFY_OK && m->v2_flags) {
        int32_t ka = 0, mu = 0, pu = 0;
        rc = get_scalar(m, "K_alt", &ka);
        if (rc == SPFY_OK) rc = get_scalar(m, "M_unlisted", &mu);
        if (rc == SPFY_OK) rc = get_scalar(m, "P_unlisted", &pu);
        if (rc == SPFY_OK) {
            m->K_alt = ka > 0 ? (uint32_t)ka : 0u;
            m->M_unlisted = mu > 0 ? (uint32_t)mu : 0u;
            m->P_unlisted = pu > 0 ? (uint32_t)pu : 0u;
        }
        if (rc == SPFY_OK) {
            int fk = find_opt(m, "K_prop", 1u, &e);
            if (fk < 0 || (fk == 1 && e.bytes != 4u)) rc = SPFY_E_FORMAT;
            else if (fk == 1) {
                int32_t kp = ((const int32_t *)(const void *)e.p)[0];
                m->K_prop = kp > 0 ? (uint32_t)kp : 0u;
            }
        }
    }
    if (rc == SPFY_OK) {
        int fj = find_opt(m, "j_end", 2u, &e);
        if (fj < 0) rc = SPFY_E_FORMAT;
        else if (fj == 1) {
            if (e.ndim != 2u || e.dims[0] != m->n_units || e.dims[1] == 0u
                || e.bytes != n * (uint64_t)e.dims[1] * 4u) {
                rc = SPFY_E_FORMAT;
            } else {
                m->has_jnet = 1u;
                m->j_dim = e.dims[1];
                m->j_end = (const float *)(const void *)e.p;
                rc = get_f32(m, "j_start", &m->j_start, n * (uint64_t)m->j_dim, &e);
                if (rc == SPFY_OK) rc = find(m, "j_scal", 3u, &e);
                if (rc == SPFY_OK) {
                    if (e.bytes != 48u) rc = SPFY_E_FORMAT;
                    else {
                        const double *js = (const double *)(const void *)e.p;
                        m->j_scale = exp(js[0]);
                        m->j_off = js[1];
                        for (int q = 0; q < 4; ++q) {
                            double z = js[2 + q];
                            double spv = z == 0.0 ? log(2.0) : (z < 0.0 ? log1p(exp(z)) : z + log1p(exp(-z)));
                            m->j_sp[q] = (float)spv;
                        }
                    }
                }
            }
        }
    }
    if (rc == SPFY_OK) rc = find(m, "weights", 3u, &e);
    if (rc == SPFY_OK && (e.bytes == 56u || e.bytes == 64u || e.bytes == 72u || e.bytes == 96u || e.bytes == 120u)) {
        const double *w = (const double *)(const void *)e.p;
        m->w_E = w[0];  m->w_bL = w[1];  m->w_U = w[2];  m->w_jtb = w[3];
        m->w_jtc = w[4];  m->w_cw = w[5];  m->w_P = w[6];
        m->w_J = e.bytes >= 64u ? w[7] : 0.0;
        m->w_T = e.bytes >= 72u ? w[8] : 0.0;
        m->w_Low = e.bytes >= 96u ? w[9] : 0.0;
        m->w_LowFree = e.bytes >= 96u ? w[10] : 0.0;
        m->w_LowVoiced = e.bytes >= 96u ? w[11] : 0.0;
        m->w_F = e.bytes >= 120u ? w[12] : 0.0;
        m->w_Free = e.bytes >= 120u ? w[13] : 0.0;
        m->w_f0Gain = e.bytes >= 120u && w[14] > 0.0 ? w[14] : 1.0;
        /* SPFY_S215_W="cw=0.3,wU=1.0,...": experiment, search weights other
         * than the model file's (wE bL wU jtb jtc cw wP wJ wT wLow wLowFree wLowVoiced wF wFree f0Gain) */
        const char *ov = getenv("SPFY_S215_W");
        static const char *const wname[15] = { "wE", "bL", "wU", "jtb", "jtc", "cw", "wP", "wJ", "wT",
                                               "wLow", "wLowFree", "wLowVoiced", "wF", "wFree", "f0Gain" };
        double *const dst[15] = { &m->w_E, &m->w_bL, &m->w_U, &m->w_jtb, &m->w_jtc, &m->w_cw, &m->w_P, &m->w_J, &m->w_T,
                                  &m->w_Low, &m->w_LowFree, &m->w_LowVoiced, &m->w_F, &m->w_Free, &m->w_f0Gain };
        while (ov && *ov) {
            for (int q = 0; q < 15; ++q) {
                size_t L = strlen(wname[q]);
                if (strncmp(ov, wname[q], L) == 0 && ov[L] == '=') *dst[q] = atof(ov + L + 1u);
            }
            ov = strchr(ov, ',');
            if (ov) ++ov;
        }
    } else if (rc == SPFY_OK) {
        rc = SPFY_E_FORMAT;
    }
    uint32_t v2_extra = m->v2_flags ? 2u : 0u;
    if (rc == SPFY_OK && (m->NF != m->O_PROP + m->NPROP + 8u || m->O_BRK + SPFY_S215_NBRK != m->O_PROP
                          || m->O_BRK != 14u + m->n_ucols + 23u + v2_extra)) {
        spfy_log_err("s215: the feature layout is not the one this build implements");
        rc = SPFY_E_FORMAT;
    }
    if (rc == SPFY_OK) rc = find(m, "labels", 4u, &e);
    if (rc == SPFY_OK) {
        m->labels = (const char *)e.p;
        m->labels_len = (size_t)e.bytes;
        size_t zeros = 0;
        for (size_t i = 0; i < m->labels_len; ++i) zeros += m->labels[i] == '\0';
        if (zeros != m->nl) rc = SPFY_E_FORMAT;
    }
    if (rc == SPFY_OK) rc = get_model(m, "m_stay", &m->stay);
    if (rc == SPFY_OK) rc = get_model(m, "m_entry", &m->entry);
    if (rc == SPFY_OK) rc = get_model(m, "m_pair", &m->pair);
    if (rc == SPFY_OK) rc = get_model(m, "m_unit", &m->unit);
    if (rc == SPFY_OK) {
        m->prop = (spfy_gbdt_t *)calloc(m->NPROP ? m->NPROP : 1u, sizeof *m->prop);
        if (!m->prop) rc = SPFY_E_NOMEM;
    }
    for (uint32_t k = 0; k < m->NPROP && rc == SPFY_OK; ++k) {
        char nm[24];
        snprintf(nm, sizeof nm, "m_prop%u", k);
        rc = get_model(m, nm, &m->prop[k]);
    }
    if (rc != SPFY_OK) { spfy_s215_free(m); return rc; }

    for (uint32_t u = 0; u < m->n_units; ++u) {
        if (m->cls[u] < 0) { spfy_s215_free(m); return SPFY_E_FORMAT; }
        if ((uint32_t)m->cls[u] >= m->n_classes) m->n_classes = (uint32_t)m->cls[u] + 1u;
    }
    if (m->v2_flags) {
        rc = find(m, "compat", 0u, &e);
        if (rc == SPFY_OK) {
            m->compat = e.p;
            if (e.bytes != (uint64_t)m->n_classes * (uint64_t)m->n_classes) rc = SPFY_E_FORMAT;
        }
        if (rc == SPFY_OK) rc = get_i32(m, "short_alt", &m->short_alt, (uint64_t)m->n_classes * 4u, &e);
        if (rc != SPFY_OK) { spfy_s215_free(m); return rc; }
    }
    m->class_ptr   = (uint32_t *)calloc((size_t)m->n_classes + 2u, sizeof *m->class_ptr);
    m->class_units = (int32_t *)malloc((size_t)m->n_units * sizeof *m->class_units);
    m->list_sorted = (int32_t *)malloc((n_list_units ? n_list_units : 1u) * sizeof *m->list_sorted);
    m->list_place  = (int32_t *)malloc((n_list_units ? n_list_units : 1u) * sizeof *m->list_place);
    if (!m->class_ptr || !m->class_units || !m->list_sorted || !m->list_place) {
        spfy_s215_free(m);
        return SPFY_E_NOMEM;
    }
    for (uint32_t u = 0; u < m->n_units; ++u) ++m->class_ptr[m->cls[u] + 2];
    for (uint32_t c = 0; c < m->n_classes; ++c) m->class_ptr[c + 2] += m->class_ptr[c + 1];
    for (uint32_t u = 0; u < m->n_units; ++u) m->class_units[m->class_ptr[m->cls[u] + 1]++] = (int32_t)u;
    for (uint32_t i = 0; i < m->n_lists; ++i) {
        int32_t a = m->list_ptr[i], z = m->list_ptr[i + 1];
        if (a < 0 || z < a || (uint64_t)z > n_list_units) { spfy_s215_free(m); return SPFY_E_FORMAT; }
        for (int32_t j = a; j < z; ++j) m->list_place[j] = j - a;
        g_sort_units = m->list_units + a;
        qsort(m->list_place + a, (size_t)(z - a), sizeof(int32_t), by_unit);
        for (int32_t j = a; j < z; ++j) m->list_sorted[j] = m->list_units[a + m->list_place[j]];
    }
    return SPFY_OK;
}

void spfy_s215_free(spfy_s215_t *m)
{
    if (!m) return;
    spfy_gbdt_free(&m->stay);
    spfy_gbdt_free(&m->entry);
    spfy_gbdt_free(&m->pair);
    spfy_gbdt_free(&m->unit);
    if (m->prop) {
        for (uint32_t k = 0; k < m->NPROP; ++k) spfy_gbdt_free(&m->prop[k]);
        free(m->prop);
    }
    free(m->class_ptr);
    free(m->class_units);
    free(m->list_sorted);
    free(m->list_place);
    spfy_release_file(m->buf, m->n_buf, m->mapped);
    memset(m, 0, sizeof *m);
}

void spfy_s215_target(const spfy_s215_t *m, const spfy_s215_text_t *t, uint32_t s,
                      int32_t *c, int32_t tl[4], int32_t *cat, int32_t *edge)
{
    static const int off[4] = { -2, -1, 1, 2 };
    int32_t p = (int32_t)(s / 2u), h = (int32_t)(s & 1u);
    *c = t->label[p] >= 0 ? t->label[p] * 2 + h : -1;
    for (int k = 0; k < 4; ++k) {
        int32_t q = p + off[k];
        tl[k] = (q >= 0 && (uint32_t)q < t->n_phones && t->phrase[q] == t->phrase[p]) ? t->label[q] : m->pau;
    }
    *cat = t->cat[p];
    *edge = h ? 0 : t->edge[p];
}

/* The vendor candidate list for (left, centre, right), or -1. */
static int32_t list_for(const spfy_s215_t *m, int32_t c, const int32_t tl[4])
{
    if (tl[1] < 0 || tl[2] < 0 || (uint32_t)tl[1] >= m->nl || (uint32_t)tl[2] >= m->nl) return -1;
    int32_t h = c & 1, a = m->l2f[tl[1]], b = m->l2f[c / 2], r = m->l2f[tl[2]];
    if (a < 0 || b < 0 || r < 0) return -1;
    int32_t key = (a * 2 + h) * 10000 + (b * 2 + h) * 100 + r * 2 + h;
    uint32_t lo = 0, hi = m->n_lists;
    while (lo < hi) {
        uint32_t mid = (lo + hi) / 2u;
        if (m->list_keys[mid] < key) lo = mid + 1u; else hi = mid;
    }
    return (lo < m->n_lists && m->list_keys[lo] == key) ? (int32_t)lo : -1;
}

static float ctx_cost(const spfy_s215_t *m, uint32_t hcc, int k, int32_t tlk, int32_t u)
{
    uint32_t cu = (uint32_t)m->ctx[(size_t)u * 4u + (size_t)k];
    if (cu >= m->nl) return 0.0f;
    return m->T[(((size_t)hcc * 4u + (size_t)k) * m->nl + (size_t)tlk) * m->nl + cu];
}

typedef struct { float cost; int32_t unit; } ranked_t;

static int by_cost(const void *a, const void *b)
{
    const ranked_t *x = (const ranked_t *)a, *y = (const ranked_t *)b;
    if (x->cost != y->cost) return x->cost < y->cost ? -1 : 1;
    return x->unit < y->unit ? -1 : (x->unit > y->unit);
}

static int by_i32(const void *a, const void *b)
{
    int32_t x = *(const int32_t *)a, y = *(const int32_t *)b;
    return x < y ? -1 : (x > y);
}

static int is_compat(const spfy_s215_t *m, int32_t target_c, int32_t unit_c)
{
    if (target_c < 0 || unit_c < 0 || (uint32_t)target_c >= m->n_classes || (uint32_t)unit_c >= m->n_classes)
        return 0;
    if (!m->v2_flags) return target_c == unit_c;
    return m->compat[(size_t)target_c * m->n_classes + (size_t)unit_c] != 0;
}

static uint32_t dedup_sorted(int32_t *buf, uint32_t k)
{
    if (!k) return 0;
    qsort(buf, k, sizeof *buf, by_i32);
    uint32_t w = 0;
    for (uint32_t i = 0; i < k; ++i)
        if (!w || buf[i] != buf[w - 1]) buf[w++] = buf[i];
    return w;
}

static int rank_class_into(const spfy_s215_t *m, int32_t cc, const int32_t tl[4], uint32_t lim,
                           int32_t *buf, uint32_t *k_io)
{
    const int32_t *units = m->class_units + m->class_ptr[cc];
    uint32_t n_cls = m->class_ptr[cc + 1] - m->class_ptr[cc];
    if (!n_cls) return SPFY_OK;
    if (n_cls <= lim) {
        memcpy(buf + *k_io, units, n_cls * sizeof *buf);
        *k_io += n_cls;
        return SPFY_OK;
    }
    ranked_t *r = (ranked_t *)malloc(n_cls * sizeof *r);
    if (!r) return SPFY_E_NOMEM;
    uint32_t hcc = (uint32_t)(cc & 1) * m->nl + (uint32_t)(cc / 2);
    for (uint32_t i = 0; i < n_cls; ++i) {
        int32_t u = units[i];
        float cost = 0.0f;
        for (int q = 1; q <= 2; ++q) {
            if (tl[q] >= 0) {
                int32_t tq = tl[q];
                int32_t cu = m->ctx[(size_t)u * 4u + (size_t)q];
                if (m->v2_flags && cu != tq && cu >= 0 && (uint32_t)cu < m->nl && is_compat(m, tq * 2, cu * 2))
                    tq = cu;
                cost += ctx_cost(m, hcc, q, tq, u);
            }
        }
        r[i].cost = cost;
        r[i].unit = u;
    }
    qsort(r, n_cls, sizeof *r, by_cost);
    for (uint32_t i = 0; i < lim; ++i) buf[(*k_io)++] = r[i].unit;
    free(r);
    return SPFY_OK;
}

int spfy_s215_candidates(const spfy_s215_t *m, int32_t c, const int32_t tl[4],
                         const int32_t *prev, uint32_t n_prev, int32_t **out, uint32_t *out_n)
{
    *out = NULL;
    *out_n = 0;
    if (c < 0 || (uint32_t)c >= m->n_classes) return SPFY_OK;
    uint32_t n_cls = m->class_ptr[c + 1] - m->class_ptr[c];
    if (!n_cls) return SPFY_OK;
    int32_t li = n_cls > m->K ? list_for(m, c, tl) : -1;
    uint32_t n_list = li >= 0 ? (uint32_t)(m->list_ptr[li + 1] - m->list_ptr[li]) : 0u;
    size_t alt_cap = (m->v2_flags && m->K_alt) ? (size_t)m->K_alt * 4u : 0u;
    size_t cap = (size_t)(n_cls > m->K ? m->K : n_cls) + n_list + alt_cap + n_prev + 4u;
    int32_t *buf = (int32_t *)malloc((cap ? cap : 1u) * sizeof *buf);
    if (!buf) return SPFY_E_NOMEM;
    uint32_t k = 0;
    int rc = rank_class_into(m, c, tl, m->K, buf, &k);
    if (rc != SPFY_OK) { free(buf); return rc; }
    if (n_cls > m->K) {
        for (uint32_t i = 0; i < n_list; ++i) {
            int32_t u = m->list_sorted[m->list_ptr[li] + (int32_t)i];
            if (m->cls[u] == c) buf[k++] = u;
        }
    }
    if (m->v2_flags && m->K_alt) {
        for (int a = 0; a < 4; ++a) {
            int32_t ca = m->short_alt[(size_t)c * 4u + (size_t)a];
            if (ca < 0 || (uint32_t)ca >= m->n_classes) break;
            rc = rank_class_into(m, ca, tl, m->K_alt, buf, &k);
            if (rc != SPFY_OK) { free(buf); return rc; }
        }
    }
    for (uint32_t i = 0; i < n_prev; ++i) {
        int64_t u = (int64_t)prev[i] + 1;
        if (u < (int64_t)m->n_units && m->cont[u] && is_compat(m, c, m->cls[u])) buf[k++] = (int32_t)u;
    }
    if (m->keep) {
        int has_kept = 0;
        for (uint32_t i = 0; i < k; ++i) if (m->keep[buf[i]]) { has_kept = 1; break; }
        if (!has_kept) {
            for (uint32_t i = m->class_ptr[c]; i < m->class_ptr[c + 1]; ++i) {
                int32_t u = m->class_units[i];
                if (m->keep[u]) { buf[k++] = u; break; }
            }
        }
    }
    *out = buf;
    *out_n = dedup_sorted(buf, k);
    return SPFY_OK;
}

static float prop_dist_sq(const spfy_s215_t *m, int32_t u, const float *pv)
{
    const uint32_t NP = m->NPROP;
    const int vf0 = (m->v2_flags & 2u) != 0u;
    const float *up = m->uprops + (size_t)u * NP;
    float all = 0.0f;
    if (NP < 8u) {
        for (uint32_t j = 0; j < NP; ++j) {
            float zj = (vf0 && j < 3u && up[j] == 0.0f) ? 0.0f : (up[j] - pv[j]) / m->prop_sd[j];
            all += zj * zj;
        }
    } else {
        float r[8];
        uint32_t j;
        for (j = 0; j < 8u; ++j) {
            float zj = (vf0 && j < 3u && up[j] == 0.0f) ? 0.0f : (up[j] - pv[j]) / m->prop_sd[j];
            r[j] = zj * zj;
        }
        for (j = 8u; j < NP - (NP % 8u); j += 8u) {
            for (uint32_t q = 0; q < 8u; ++q) {
                float zj = (up[j + q] - pv[j + q]) / m->prop_sd[j + q];
                r[q] += zj * zj;
            }
        }
        all = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        for (; j < NP; ++j) {
            float zj = (up[j] - pv[j]) / m->prop_sd[j];
            all += zj * zj;
        }
    }
    return all;
}

static int add_prop_cands(const spfy_s215_t *m, const spfy_s215_text_t *t, uint32_t s, int32_t c,
                          int32_t **cand_io, uint32_t *n_io)
{
    if (!m->v2_flags || !m->K_prop || !m->NPROP || !t->props || c < 0 || (uint32_t)c >= m->n_classes)
        return SPFY_OK;
    uint32_t n_tot = 0;
    for (uint32_t cc = 0; cc < m->n_classes; ++cc) {
        if (is_compat(m, c, (int32_t)cc))
            n_tot += m->class_ptr[cc + 1] - m->class_ptr[cc];
    }
    if (!n_tot) return SPFY_OK;
    const float *pv = t->props + (size_t)s * m->NPROP;
    ranked_t *rk = (ranked_t *)malloc((size_t)n_tot * sizeof *rk);
    if (!rk) return SPFY_E_NOMEM;
    uint32_t idx = 0;
    for (uint32_t cc = 0; cc < m->n_classes; ++cc) {
        if (!is_compat(m, c, (int32_t)cc)) continue;
        const int32_t *units = m->class_units + m->class_ptr[cc];
        uint32_t nc = m->class_ptr[cc + 1] - m->class_ptr[cc];
        for (uint32_t i = 0; i < nc; ++i) {
            rk[idx].cost = prop_dist_sq(m, units[i], pv);
            rk[idx].unit = units[i];
            ++idx;
        }
    }
    uint32_t take = n_tot < m->K_prop ? n_tot : m->K_prop;
    if (n_tot > m->K_prop) qsort(rk, n_tot, sizeof *rk, by_cost);
    int32_t *merged = (int32_t *)malloc(((size_t)*n_io + (size_t)take) * sizeof *merged);
    if (!merged) { free(rk); return SPFY_E_NOMEM; }
    if (*n_io) memcpy(merged, *cand_io, (size_t)*n_io * sizeof *merged);
    for (uint32_t i = 0; i < take; ++i) merged[*n_io + i] = rk[i].unit;
    free(rk);
    free(*cand_io);
    *cand_io = merged;
    *n_io = dedup_sorted(merged, *n_io + take);
    return SPFY_OK;
}

/* How many slots the unit's own recording keeps matching the text, to the
 * left (side 0) and to the right (side 1), at most EXT each. */
static float extent(const spfy_s215_t *m, const spfy_s215_text_t *t, uint32_t s, int32_t u, int d)
{
    int32_t n_slots = (int32_t)(2u * t->n_phones), phr = t->phrase[s / 2u];
    float count = 0.0f;
    for (int32_t i = 1; i <= (int32_t)m->EXT; ++i) {
        int32_t ts = (int32_t)s + d * i;
        if (ts < 0 || ts >= n_slots || t->phrase[ts / 2] != phr || t->label[ts / 2] < 0) break;
        int64_t uc = (int64_t)u + d * i;
        if (uc < 0 || uc >= (int64_t)m->n_units) break;
        int32_t want_c = t->label[ts / 2] * 2 + (ts & 1);
        if (!is_compat(m, want_c, m->cls[uc])) break;
        int64_t link = d < 0 ? uc + 1 : uc;
        if (link >= (int64_t)m->n_units) link = (int64_t)m->n_units - 1;
        if (!m->cont[link]) break;
        count += 1.0f;
    }
    return count;
}

void spfy_s215_feats(const spfy_s215_t *m, const spfy_s215_text_t *t, uint32_t s,
                     int32_t c, const int32_t tl[4], int32_t cat, int32_t edge,
                     const int32_t *units, uint32_t n, float *F)
{
    const uint32_t NF = m->NF, b = 14u + m->n_ucols, NP = m->NPROP;
    const uint32_t hcc = (uint32_t)(c & 1) * m->nl + (uint32_t)(c / 2);
    int32_t li = list_for(m, c, tl);
    uint32_t n_list = li >= 0 ? (uint32_t)(m->list_ptr[li + 1] - m->list_ptr[li]) : 0u;
    const int32_t *ls = n_list ? m->list_sorted + m->list_ptr[li] : NULL;
    const int32_t *lp = n_list ? m->list_place + m->list_ptr[li] : NULL;
    const float *tg = t->tg ? t->tg + (size_t)s * 5u : NULL;
    if (tg && isnan(tg[0])) tg = NULL;
    const float *pv = t->props ? t->props + (size_t)s * NP : NULL;

    memset(F, 0, (size_t)n * NF * sizeof *F);
    for (uint32_t i = 0; i < n; ++i) {
        float *f = F + (size_t)i * NF;
        int32_t u = units[i];
        uint32_t uhcc = m->v2_flags ? ((uint32_t)(m->cls[u] & 1) * m->nl + (uint32_t)(m->cls[u] / 2)) : hcc;
        int32_t eff_tl[4] = { tl[0], tl[1], tl[2], tl[3] };
        for (int k = 0; k < 4; ++k) {
            if (tl[k] < 0) continue;
            int32_t cu = m->ctx[(size_t)u * 4u + (size_t)k];
            if (m->v2_flags && cu != tl[k] && cu >= 0 && (uint32_t)cu < m->nl && is_compat(m, tl[k] * 2, cu * 2))
                eff_tl[k] = cu;
            f[k] = ctx_cost(m, uhcc, k, eff_tl[k], u);
            f[4 + k] = cu == eff_tl[k] ? 1.0f : 0.0f;
        }
        f[8] = f[1] + f[2];
        f[9] = f[5] + f[6];
        for (uint32_t fi = 0; fi < SPFY_S215_SP; ++fi)
            f[10 + fi] = m->llr[((size_t)fi * 960u + (size_t)cat) * 16u + m->sp[(size_t)fi * m->n_units + (size_t)u]];
        memcpy(f + 14, m->U + (size_t)u * m->n_ucols, m->n_ucols * sizeof *f);
        f[b]     = (float)c;
        f[b + 1] = (float)(s & 1u);
        f[b + 2] = (float)(cat % 12);
        f[b + 3] = (float)((cat / 12) % 5);
        f[b + 4] = (float)((cat / 60) % 4);
        f[b + 5] = (float)(cat / 240);
        f[b + 6] = extent(m, t, s, u, -1);
        f[b + 7] = extent(m, t, s, u, 1);
        f[b + 8] = f[b + 6] + f[b + 7];
        f[b + 9] = (float)edge;
        f[b + 11] = -1.0f;
        f[b + 12] = 1.5f;
        int32_t u_li = m->v2_flags ? list_for(m, m->cls[u], eff_tl) : li;
        uint32_t u_n_list = m->v2_flags ? (u_li >= 0 ? (uint32_t)(m->list_ptr[u_li + 1] - m->list_ptr[u_li]) : 0u) : n_list;
        if (u_n_list) {
            const int32_t *uls = m->v2_flags ? (m->list_sorted + m->list_ptr[u_li]) : ls;
            const int32_t *ulp = m->v2_flags ? (m->list_place + m->list_ptr[u_li]) : lp;
            uint32_t lo = 0, hi = u_n_list;
            while (lo < hi) {
                uint32_t mid = (lo + hi) / 2u;
                if (uls[mid] < u) lo = mid + 1u; else hi = mid;
            }
            if (lo < u_n_list && uls[lo] == u) {
                float place = (float)ulp[lo];
                f[b + 10] = 1.0f;
                f[b + 11] = place;
                f[b + 12] = (place + 0.5f) / (float)u_n_list;
            }
            f[b + 13] = (float)u_n_list;
        }
        if (tg) {
            /* numpy: float32 throughout, except the last term, where an
             * int64 column meets a float32 scalar and the result is float64 */
            float dm = tg[0], dv = tg[1], fm = tg[2], fv = tg[3];
            float fb = (float)m->f0_start[u];
            float zf = fb > 0.0f ? (fb - fm) * fv : 0.0f;
            float *g = f + b + 14;
            g[0] = 1.0f;  g[1] = dm;  g[2] = dv;  g[3] = fm;  g[4] = fv;
            g[5] = zf;
            g[6] = zf * zf;
            g[7] = (m->phone_dur[u] - dm) * dv;
            g[8] = (float)(((double)(2 * (int64_t)m->dur_like[u]) - (double)dm) * (double)dv);
        }
        if (m->v2_flags) {
            f[b + 23] = m->cls[u] == c ? 1.0f : 0.0f;
            f[b + 24] = (float)m->cls[u];
        }
        if (t->brk) memcpy(f + m->O_BRK, t->brk + (size_t)(s / 2u) * SPFY_S215_NBRK, SPFY_S215_NBRK * sizeof *f);
        if (pv) {
            const int vf0 = (m->v2_flags & 2u) != 0u;
            float *z = f + m->O_PROP;
            const float *up = m->uprops + (size_t)u * NP;
            for (uint32_t j = 0; j < NP; ++j)
                z[j] = (vf0 && j < 3u && up[j] == 0.0f) ? 0.0f : (up[j] - pv[j]) / m->prop_sd[j];
            float d5 = 0.0f;
            for (uint32_t j = 0; j < 5u && j < NP; ++j) d5 += z[j] * z[j];
            z[NP] = d5;
            /* numpy's pairwise sum: eight running sums, combined in pairs,
             * then the leftover terms one at a time */
            float all = 0.0f;
            if (NP < 8u) {
                for (uint32_t j = 0; j < NP; ++j) all += z[j] * z[j];
            } else {
                float r[8];
                uint32_t j;
                for (j = 0; j < 8u; ++j) r[j] = z[j] * z[j];
                for (j = 8u; j < NP - (NP % 8u); j += 8u)
                    for (uint32_t q = 0; q < 8u; ++q) r[q] += z[j + q] * z[j + q];
                all = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
                for (; j < NP; ++j) all += z[j] * z[j];
            }
            z[NP + 1] = all;
            if (t->propx) memcpy(z + NP + 2, t->propx + (size_t)s * SPFY_S215_NPX + 7u, 6u * sizeof *z);
        }
    }
}

/* numpy's logaddexp(0, z) = log(1 + exp(z)), with its branches. */
static double softplus(double z)
{
    if (z == 0.0) return log(2.0);
    return z < 0.0 ? log1p(exp(z)) : z + log1p(exp(-z));
}

static double logaddexp(double x, double y)
{
    if (x == y) return x + log(2.0);
    double d = x - y;
    if (d > 0.0) return x + log1p(exp(-d));
    if (d <= 0.0) return y + log1p(exp(d));
    return d;
}

static int32_t find_unit(const int32_t *a, uint32_t n, int32_t u)
{
    uint32_t lo = 0, hi = n;
    while (lo < hi) {
        uint32_t mid = (lo + hi) / 2u;
        if (a[mid] < u) lo = mid + 1u; else hi = mid;
    }
    return (lo < n && a[lo] == u) ? (int32_t)lo : -1;
}

static const uint32_t LCOLS[4] = { 2u, 3u, 6u, 7u };

/* numpy's 8-lane pairwise sum of (a[j] - b[j])^2 over float32 vectors. */
static float sqdist(const float *a, const float *b, uint32_t D)
{
    if (D < 8u) {
        float s = 0.0f;
        for (uint32_t j = 0; j < D; ++j) {
            float d = a[j] - b[j];
            s += d * d;
        }
        return s;
    }
    float r[8] = { 0.0f };
    uint32_t j = 0;
    for (; j < D - (D % 8u); j += 8u) {
        for (uint32_t q = 0; q < 8u; ++q) {
            float d = a[j + q] - b[j + q];
            r[q] += d * d;
        }
    }
    float s = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
    for (; j < D; ++j) {
        float d = a[j] - b[j];
        s += d * d;
    }
    return s;
}

/* The edge-net join cost of unit r after unit l from its three distances
 * (end-start, end-end, start-start; the last two count only where the
 * neighbouring unit continues the recording). Every step rounds the same way
 * whatever the distances are, so a smaller distance never gives a larger
 * cost: with 0 for a distance not worked out yet this is a floor under the
 * true cost, which spfy_s215_decode uses to leave most of them out. */
static float net_cost(const spfy_s215_t *m, int32_t l, int32_t r, int c1, int c2,
                      float d_es, float d_ee, float d_ss)
{
    float d = (2.0f * d_es + (c1 ? d_ee : m->j_sp[0])) + (c2 ? d_ss : m->j_sp[1]);
    int vlu = m->f0_start[l] > 0, vru = m->f0_start[r] > 0;
    float df0 = (vlu && m->f0_mid[l] > 20 && vru && m->f0_end[r] > 20)
              ? fabsf((float)m->f0_mid[l] - (float)m->f0_end[r]) / 10.0f : 0.0f;
    float vmis = (vlu != vru) ? 1.0f : 0.0f;
    d = (d + m->j_sp[2] * df0) + m->j_sp[3] * vmis;
    return (float)(m->j_scale * (double)d + m->j_off);
}

static float net_parts_one(const spfy_s215_t *m, int32_t l, int32_t r,
                           float *out_es, float *out_ee, float *out_ss)
{
    const uint32_t D = m->j_dim;
    int32_t l1 = (uint32_t)(l + 1) < m->n_units ? l + 1 : (int32_t)(m->n_units - 1u);
    int32_t r1 = r > 0 ? r - 1 : 0;
    float d_es = sqdist(m->j_end + (size_t)l * D, m->j_start + (size_t)r * D, D);
    float d_ee = sqdist(m->j_end + (size_t)l * D, m->j_end + (size_t)r1 * D, D);
    float d_ss = sqdist(m->j_start + (size_t)l1 * D, m->j_start + (size_t)r * D, D);
    int c1 = m->cont[r] != 0, c2 = m->cont[l1] != 0;
    if (out_es) *out_es = d_es;
    if (out_ee) *out_ee = c1 ? d_ee : -1.0f;
    if (out_ss) *out_ss = c2 ? d_ss : -1.0f;
    return net_cost(m, l, r, c1, c2, d_es, d_ee, d_ss);
}

/* How a candidate meets the unit played before it: the pair model's extra
 * columns (n_ac + 9, or n_ac + 13 with edge-net vectors). */
static void join_feats(const spfy_s215_t *m, int32_t gp, int32_t u, float cost, double *x)
{
    const uint32_t A = m->n_ac;
    int32_t pv = u > 0 ? u - 1 : 0;
    int nat = m->cont[u] && m->cls[pv] == m->cls[gp];
    float d[64], mean = -1.0f;
    for (uint32_t j = 0; j < A; ++j)
        d[j] = nat ? fabsf(m->acz[(size_t)pv * A + j] - m->acz[(size_t)gp * A + j]) : -1.0f;
    if (nat) {
        float sum = 0.0f;
        if (A < 8u) {
            for (uint32_t j = 0; j < A; ++j) sum += d[j];
        } else {
            float r[8];
            uint32_t j;
            for (j = 0; j < 8u; ++j) r[j] = d[j];
            for (j = 8u; j < A - (A % 8u); j += 8u)
                for (uint32_t q = 0; q < 8u; ++q) r[q] += d[j + q];
            sum = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
            for (; j < A; ++j) sum += d[j];
        }
        mean = sum / (float)A;
    }
    for (uint32_t j = 0; j < A; ++j) x[j] = (double)d[j];
    x[A]     = nat ? 1.0 : 0.0;
    x[A + 1] = (double)mean;
    if (m->v2_flags) {
        x[A + 2] = (m->f0_end[u] > 20 && m->f0_mid[gp] > 20) ? (double)(m->f0_end[u] - m->f0_mid[gp]) : -99.0;
        x[A + 3] = (nat && m->f0_mid[pv] > 20 && m->f0_mid[gp] > 20) ? (double)(m->f0_mid[pv] - m->f0_mid[gp]) : -99.0;
    } else {
        x[A + 2] = (m->f0_start[u] > 0 && m->f0_end[gp] > 0) ? (double)(m->f0_start[u] - m->f0_end[gp]) : -99.0;
        x[A + 3] = (nat && m->f0_end[pv] > 0 && m->f0_end[gp] > 0) ? (double)(m->f0_end[pv] - m->f0_end[gp]) : -99.0;
    }
    int same = m->file_idx[u] == m->file_idx[gp];
    int32_t step = u - gp;
    if (step < -60) step = -60;
    if (step > 60) step = 60;
    x[A + 4] = same ? 1.0 : 0.0;
    x[A + 5] = same ? (double)step : 0.0;
    x[A + 6] = (double)m->dur_like[gp];
    x[A + 7] = cost >= 0.0f ? 1.0 : 0.0;
    x[A + 8] = (double)cost;
    if (m->has_jnet) {
        float es, ee, ss;
        float nc = net_parts_one(m, gp, u, &es, &ee, &ss);
        x[A + 9]  = (double)es;
        x[A + 10] = (double)ee;
        x[A + 11] = (double)ss;
        x[A + 12] = (double)nc;
    }
}

void spfy_s215_slots_free(spfy_s215_slot_t *sl, uint32_t n_slots)
{
    if (!sl) return;
    for (uint32_t k = 0; k < n_slots; ++k) {
        free(sl[k].cand);  free(sl[k].F);  free(sl[k].z);  free(sl[k].look);
        free(sl[k].e);  free(sl[k].uc);  free(sl[k].c_stay);  free(sl[k].c_leave);
        free(sl[k].pair_cand);  free(sl[k].pair_prev);  free(sl[k].pair_cost);  free(sl[k].pair_e);
    }
    memset(sl, 0, (size_t)n_slots * sizeof *sl);
}

/* The slots of a stretch are scored on several threads (s215_par.h). What
 * one slot needs from another is settled serially around the two parallel
 * passes: candidates before the first, the look-ahead between them. */
typedef struct {
    const spfy_s215_t      *m;
    const spfy_s215_text_t *t;
    const int32_t          *slots;
    spfy_s215_slot_t       *out;
    int32_t               (*tgt)[7];
    int                     rc;
} prep_t;

/* feature rows, stay/leave and per-unit scores of one slot */
static void prep_rows(void *ctx, uint32_t k)
{
    prep_t *p = (prep_t *)ctx;
    const spfy_s215_t *m = p->m;
    spfy_s215_slot_t *o = &p->out[k];
    if (!o->n) return;
    const size_t n = o->n, NF = m->NF;
    const int32_t *g = p->tgt[k];
    o->F = (float *)malloc(n * NF * sizeof *o->F);
    o->z = (double *)malloc(n * sizeof *o->z);
    o->look = (float *)malloc(n * SPFY_S215_LOOK * sizeof *o->look);
    o->e = (float *)malloc(n * sizeof *o->e);
    o->uc = (float *)malloc(n * sizeof *o->uc);
    o->c_stay = (float *)malloc(n * sizeof *o->c_stay);
    o->c_leave = (float *)malloc(n * sizeof *o->c_leave);
    double *x = (double *)malloc(n * NF * sizeof *x);
    double *s = (double *)malloc(n * sizeof *s);
    if (!o->F || !o->z || !o->look || !o->e || !o->uc || !o->c_stay || !o->c_leave || !x || !s) {
        free(x);
        free(s);
        p->rc = SPFY_E_NOMEM;
        return;
    }
    spfy_s215_feats(m, p->t, (uint32_t)p->slots[k], g[0], g + 1, g[5], g[6], o->cand, o->n, o->F);
    /* the tree models take the rows a column at a time (gbdt.h) */
    for (size_t i = 0; i < n; ++i)
        for (size_t j = 0; j < NF; ++j) x[j * n + i] = (double)o->F[i * NF + j];
    if (spfy_gbdt_raw_cols(&m->stay, x, n, o->z) != SPFY_OK || spfy_gbdt_raw_cols(&m->unit, x, n, s) != SPFY_OK) {
        free(x);
        free(s);
        p->rc = SPFY_E_NOMEM;
        return;
    }
    for (size_t i = 0; i < n; ++i) {
        o->uc[i] = (float)-s[i];
        o->c_stay[i] = (float)softplus(o->z[i]);
        o->c_leave[i] = (float)softplus(-o->z[i]);
    }
    free(x);
    free(s);
}

/* landing scores of one slot, and its listed (plus v2 top unlisted) pairs with the previous unit known */
static void prep_landing(void *ctx, uint32_t k)
{
    prep_t *p = (prep_t *)ctx;
    const spfy_s215_t *m = p->m;
    spfy_s215_slot_t *o = &p->out[k];
    if (!o->n) return;
    const size_t n = o->n, NF = m->NF, NL = SPFY_S215_LOOK, NE = NF + NL;
    const size_t NJ = m->n_ac + (m->has_jnet ? 13u : 9u);
    double *x = (double *)malloc(n * NE * sizeof *x);
    double *raw = (double *)malloc(n * sizeof *raw);
    if (!x || !raw) { free(x); free(raw); p->rc = SPFY_E_NOMEM; return; }
    for (size_t i = 0; i < n; ++i) {
        for (size_t j = 0; j < NF; ++j) x[j * n + i] = (double)o->F[i * NF + j];
        for (size_t j = 0; j < NL; ++j) x[(NF + j) * n + i] = (double)o->look[i * NL + j];
    }
    int rc_entry = spfy_gbdt_raw_cols(&m->entry, x, n, raw);
    free(x);
    if (rc_entry != SPFY_OK) { free(raw); p->rc = SPFY_E_NOMEM; return; }
    double zk = 0.0;
    float e_min = 0.0f;
    for (size_t i = 0; i < n; ++i) zk = i ? logaddexp(zk, raw[i]) : raw[i];
    for (size_t i = 0; i < n; ++i) {
        o->e[i] = (float)(zk - raw[i]);
        if (!i || o->e[i] < e_min) e_min = o->e[i];
    }
    free(raw);
    const spfy_s215_slot_t *pr = (k && p->out[k - 1].n) ? &p->out[k - 1] : NULL;
    if (!pr) return;
    float keep = e_min + 8.0f;
    int32_t *top_prev = NULL;
    uint8_t *in_top_cur = NULL;
    uint32_t n_tp = 0, n_tc = 0;
    if (m->v2_flags && m->M_unlisted && m->P_unlisted) {
        ranked_t *rp_arr = (ranked_t *)malloc(pr->n * sizeof *rp_arr);
        ranked_t *rc_arr = (ranked_t *)malloc(n * sizeof *rc_arr);
        top_prev = (int32_t *)malloc(m->P_unlisted * sizeof *top_prev);
        in_top_cur = (uint8_t *)calloc(n, 1u);
        if (!rp_arr || !rc_arr || !top_prev || !in_top_cur) {
            free(rp_arr); free(rc_arr); free(top_prev); free(in_top_cur);
            p->rc = SPFY_E_NOMEM;
            return;
        }
        for (uint32_t q = 0; q < pr->n; ++q) {
            rp_arr[q].cost = pr->uc[q] + pr->c_leave[q];
            rp_arr[q].unit = (int32_t)q;
        }
        qsort(rp_arr, pr->n, sizeof *rp_arr, by_cost);
        n_tp = pr->n < m->P_unlisted ? pr->n : m->P_unlisted;
        for (uint32_t q = 0; q < n_tp; ++q) top_prev[q] = rp_arr[q].unit;
        qsort(top_prev, n_tp, sizeof *top_prev, by_i32);
        for (uint32_t i = 0; i < n; ++i) {
            rc_arr[i].cost = o->e[i];
            rc_arr[i].unit = (int32_t)i;
        }
        qsort(rc_arr, n, sizeof *rc_arr, by_cost);
        uint32_t lim_c = (uint32_t)n < m->M_unlisted ? (uint32_t)n : m->M_unlisted;
        for (uint32_t i = 0; i < lim_c; ++i) {
            if (rc_arr[i].cost <= keep) {
                in_top_cur[rc_arr[i].unit] = 1u;
                ++n_tc;
            }
        }
        free(rp_arr);
        free(rc_arr);
    }
    size_t cap = (size_t)n_tc * (size_t)n_tp, n_sel = 0;
    for (size_t i = 0; i < n; ++i) cap += (size_t)(m->jt_ptr[o->cand[i] + 1] - m->jt_ptr[o->cand[i]]);
    o->pair_cand = (int32_t *)malloc((cap ? cap : 1u) * sizeof *o->pair_cand);
    o->pair_prev = (int32_t *)malloc((cap ? cap : 1u) * sizeof *o->pair_prev);
    o->pair_cost = (float *)malloc((cap ? cap : 1u) * sizeof *o->pair_cost);
    o->pair_e    = (float *)malloc((cap ? cap : 1u) * sizeof *o->pair_e);
    uint32_t *sel = (uint32_t *)malloc((cap ? cap : 1u) * sizeof *sel);
    if (!o->pair_cand || !o->pair_prev || !o->pair_cost || !o->pair_e || !sel) {
        free(sel); free(top_prev); free(in_top_cur);
        p->rc = SPFY_E_NOMEM;
        return;
    }
    for (size_t i = 0; i < n; ++i) {
        uint32_t w0 = o->n_pairs;
        for (int32_t q = m->jt_ptr[o->cand[i]]; q < m->jt_ptr[o->cand[i] + 1]; ++q) {
            int32_t pos = find_unit(pr->cand, pr->n, m->jt_left[q]);
            if (pos < 0) continue;
            uint32_t w = o->n_pairs++;
            o->pair_cand[w] = (int32_t)i;
            o->pair_prev[w] = pos;
            o->pair_cost[w] = m->jt_cost[q];
            o->pair_e[w] = o->e[i];
            if (o->e[i] <= keep) sel[n_sel++] = w;
        }
        uint32_t w_listed_end = o->n_pairs;
        if (in_top_cur && in_top_cur[i]) {
            int32_t u_cur = o->cand[i];
            int is_c = m->cont[u_cur] != 0;
            for (uint32_t t = 0; t < n_tp; ++t) {
                int32_t pos = top_prev[t];
                if (is_c && pr->cand[pos] + 1 == u_cur) continue;
                int dup = 0;
                for (uint32_t w2 = w0; w2 < w_listed_end; ++w2) {
                    if (o->pair_prev[w2] == pos) { dup = 1; break; }
                }
                if (dup) continue;
                uint32_t w = o->n_pairs++;
                o->pair_cand[w] = (int32_t)i;
                o->pair_prev[w] = pos;
                o->pair_cost[w] = -1.0f;
                o->pair_e[w] = o->e[i];
                sel[n_sel++] = w;
            }
        }
    }
    free(top_prev);
    free(in_top_cur);
    if (n_sel) {
        /* The pairs of one candidate are one group to the pair model: they
         * share the candidate's own NE columns and differ in the join's NJ
         * (sel lists them candidate by candidate). */
        size_t n_grp = 1;
        for (size_t j = 1; j < n_sel; ++j) n_grp += o->pair_cand[sel[j]] != o->pair_cand[sel[j - 1u]];
        double *same = (double *)malloc(n_grp * NE * sizeof *same);
        double *own = (double *)malloc(n_sel * NJ * sizeof *own);
        double *rp = (double *)malloc(n_sel * sizeof *rp);
        uint32_t *first = (uint32_t *)malloc((n_grp + 1u) * sizeof *first);
        if (!same || !own || !rp || !first) {
            p->rc = SPFY_E_NOMEM;
        } else {
            double jf[64 + 13];
            size_t g = 0;
            for (size_t j = 0; j < n_sel; ++j) {
                uint32_t w = sel[j];
                size_t i = (size_t)o->pair_cand[w];
                if (!j || o->pair_cand[sel[j - 1u]] != o->pair_cand[w]) {
                    for (size_t c = 0; c < NF; ++c) same[c * n_grp + g] = (double)o->F[i * NF + c];
                    for (size_t c = 0; c < NL; ++c) same[(NF + c) * n_grp + g] = (double)o->look[i * NL + c];
                    first[g++] = (uint32_t)j;
                }
                join_feats(m, pr->cand[o->pair_prev[w]], o->cand[i], o->pair_cost[w], jf);
                for (size_t c = 0; c < NJ; ++c) own[c * n_sel + j] = jf[c];
            }
            first[n_grp] = (uint32_t)n_sel;
            if (spfy_gbdt_raw_groups(&m->pair, same, own, first, n_grp, NE, rp) == SPFY_OK) {
                for (size_t j = 0; j < n_sel; ++j) o->pair_e[sel[j]] = (float)(zk - rp[j]);
            } else {
                p->rc = SPFY_E_NOMEM;
            }
        }
        free(same);
        free(own);
        free(rp);
        free(first);
    }
    free(sel);
}

int spfy_s215_prepare(const spfy_s215_t *m, const spfy_s215_text_t *t,
                      const int32_t *slots, uint32_t n_slots, spfy_s215_slot_t *out)
{
    const uint32_t NF = m->NF, NL = SPFY_S215_LOOK, NE = NF + NL;
    const uint32_t NJ = m->n_ac + (m->has_jnet ? 13u : 9u);
    if (m->entry.n_features != NE || m->stay.n_features != NF || m->unit.n_features != NF
        || m->pair.n_features != NE + NJ || m->n_ac > 64u)
        return SPFY_E_FORMAT;
    memset(out, 0, (size_t)n_slots * sizeof *out);
    prep_t job = { m, t, slots, out, NULL, SPFY_OK };
    job.tgt = (int32_t (*)[7])malloc((n_slots ? n_slots : 1u) * sizeof *job.tgt);
    float *run = NULL;
    int rc = job.tgt ? SPFY_OK : SPFY_E_NOMEM;

    /* candidates: shortlists + L->R continuations (prev + 1), then R->L continuations (next - 1) in v2 */
    for (uint32_t k = 0; k < n_slots && rc == SPFY_OK; ++k) {
        int32_t *g = job.tgt[k];
        spfy_s215_target(m, t, (uint32_t)slots[k], &g[0], g + 1, &g[5], &g[6]);
        const spfy_s215_slot_t *pr = (k && out[k - 1].n) ? &out[k - 1] : NULL;
        rc = spfy_s215_candidates(m, g[0], g + 1, pr ? pr->cand : NULL, pr ? pr->n : 0u, &out[k].cand, &out[k].n);
        if (rc == SPFY_OK && m->K_prop)
            rc = add_prop_cands(m, t, (uint32_t)slots[k], g[0], &out[k].cand, &out[k].n);
    }
    if (m->v2_flags && n_slots > 1u && rc == SPFY_OK) {
        for (uint32_t kk = n_slots - 1u; kk-- > 0 && rc == SPFY_OK;) {
            if (!out[kk].n || !out[kk + 1u].n) continue;
            int32_t c_k = job.tgt[kk][0];
            const spfy_s215_slot_t *nx = &out[kk + 1u];
            int32_t *merged = (int32_t *)malloc(((size_t)out[kk].n + (size_t)nx->n) * sizeof *merged);
            if (!merged) { rc = SPFY_E_NOMEM; break; }
            memcpy(merged, out[kk].cand, (size_t)out[kk].n * sizeof *merged);
            uint32_t w = out[kk].n;
            for (uint32_t i = 0; i < nx->n; ++i) {
                int32_t u = nx->cand[i];
                if (u > 0 && m->cont[u] && is_compat(m, c_k, m->cls[u - 1]))
                    merged[w++] = u - 1;
            }
            if (w > out[kk].n) {
                w = dedup_sorted(merged, w);
                free(out[kk].cand);
                out[kk].cand = merged;
                out[kk].n = w;
            } else {
                free(merged);
            }
        }
    }
    if (rc == SPFY_OK) {
        spfy_s215_parallel(n_slots, prep_rows, &job);
        rc = job.rc;
    }

    /* The run each candidate would start if the selector stayed wherever the
     * stay/leave score says it stays, built right to left. run: per
     * candidate of the slot to the right, unclipped length, summed stay
     * cost, the run's last neighbour-fit columns (4), summed label fits and
     * flag (5), why it stops. */
    const uint32_t NR = 12u;
    uint32_t n_next = 0;
    for (uint32_t kk = n_slots; kk-- > 0 && rc == SPFY_OK;) {
        spfy_s215_slot_t *o = &out[kk];
        if (!o->n) { n_next = 0; continue; }
        const spfy_s215_slot_t *nx = (n_next && kk + 1u < n_slots) ? &out[kk + 1] : NULL;
        float *cur = (float *)malloc((size_t)o->n * NR * sizeof *cur);
        if (!cur) { rc = SPFY_E_NOMEM; break; }
        for (uint32_t i = 0; i < o->n; ++i) {
            const float *f = o->F + (size_t)i * NF;
            float *q = cur + (size_t)i * NR;
            q[0] = 1.0f;
            q[1] = 0.0f;
            for (int j = 0; j < 4; ++j) q[2 + j] = f[LCOLS[j]];
            for (int j = 0; j < 5; ++j) q[6 + j] = f[10 + j];
            q[11] = 2.0f;
            if (nx && m->LA) {
                int64_t u1 = (int64_t)o->cand[i] + 1;
                int32_t j = u1 < (int64_t)m->n_units ? find_unit(nx->cand, nx->n, (int32_t)u1) : -1;
                int pres = j >= 0 && m->cont[u1];
                q[11] = 1.0f;
                if (pres && nx->z[j] < 0.0) {
                    const float *p = run + (size_t)j * NR;
                    q[0] = 1.0f + p[0];
                    q[1] = (float)(softplus(nx->z[j]) + (double)p[1]);
                    for (int c2 = 0; c2 < 4; ++c2) q[2 + c2] = p[2 + c2];
                    for (int c2 = 0; c2 < 5; ++c2) q[6 + c2] += p[6 + c2];
                    q[11] = p[11];
                } else if (pres) {
                    q[11] = 0.0f;
                }
            }
            float *lk = o->look + (size_t)i * NL;
            float cap = (float)(m->LA + 1u);
            lk[0] = q[0] < cap ? q[0] : cap;
            lk[1] = q[1];
            for (int j = 0; j < 4; ++j) lk[2 + j] = q[2 + j];
            for (int j = 0; j < 5; ++j) lk[6 + j] = q[6 + j] / q[0];
            lk[11] = q[11];
        }
        free(run);
        run = cur;
        n_next = o->n;
    }
    free(run);

    if (rc == SPFY_OK) {
        spfy_s215_parallel(n_slots, prep_landing, &job);
        rc = job.rc;
    }
    free(job.tgt);
    if (rc != SPFY_OK) spfy_s215_slots_free(out, n_slots);
    return rc;
}

/* The voice's pitch-step cost for a recording change: left unit's middle
 * pitch byte against the right unit's end pitch byte. */
static double step_cost(const spfy_s215_t *m, int32_t left_mid, int32_t right_end)
{
    if (left_mid < 21 || right_end <= 20) return 0.0;
    int32_t ix = right_end - m->curve_off - left_mid;
    if (ix < 0) ix = 0;
    if (ix > m->curve_max - 1) ix = m->curve_max - 1;
    return m->curve[ix];
}

/* Under v2_flags & 8u (--cohesive-v4), recording jumps pay extra when slicing
 * inside a voiced phoneme (h0 -> h1), splicing into/out of <15ms slivers that
 * starve WSOLA, or landing in non-prose carrier prompts (dip*, letter*, etc.). */
static double cohesive_jump_pen(const spfy_s215_t *m, int32_t lu, int32_t ru)
{
    int32_t lc = m->cls[lu], rc_u = m->cls[ru];
    int32_t lp = lc >> 1, rp = rc_u >> 1;
    double pen = 0.0;
    if ((lc & 1) == 0 && (rc_u & 1) == 1 && lp == rp && lp != m->pau) {
        int v_mid = (m->f0_start[lu] > 20 || m->f0_mid[lu] > 20
                  || m->f0_start[ru] > 20 || m->f0_mid[ru] > 20);
        pen += v_mid ? 4.5 : 2.2;
    }
    if ((lc & 1) == 1 && (rc_u & 1) == 0 && lp != m->pau && rp != m->pau
            && (uint32_t)lp < m->nl && (uint32_t)rp < m->nl) {
        int v_lu = (m->f0_start[lu] > 20 || m->f0_mid[lu] > 20);
        int v_ru = (m->f0_start[ru] > 20 || m->f0_mid[ru] > 20);
        if (!v_lu && v_ru) {
            uint32_t rhcc = (uint32_t)(rc_u & 1) * m->nl + (uint32_t)rp;
            float tl = ctx_cost(m, rhcc, 1, lp, ru);
            if (tl > 2.0f) pen += 0.60 * (double)(tl - 2.0f);
        }
    }
    if (lp != m->pau && m->dur_like[lu] < 15)
        pen += 0.35 * (double)(15 - m->dur_like[lu]);
    if (rp != m->pau && m->dur_like[ru] < 15)
        pen += 0.35 * (double)(15 - m->dur_like[ru]);
    if (m->carrier && rp != m->pau && m->carrier[ru])
        pen += 0.75 * (double)m->carrier[ru];
    return pen;
}

static float slot_td(const spfy_s215_t *m, const spfy_s215_slot_t *o, uint32_t c, float wT)
{
    /* SPFY_S215_WF=<w>: experiment, an own weight for the distance to the
     * learned pitch + voicing + length targets (unset: not in the search) */
    /* SPFY_S215_WF_FREE=<d>: that distance costs nothing up to d, only the
     * part beyond it is weighted */
    /* SPFY_S215_WLOW=<w> [SPFY_S215_WLOW_FREE=<d>]: experiment, a cost only
     * for a voiced unit pitched BELOW its target, per target-error spread
     * beyond d (mean of start / middle / end) */
    /* SPFY_S215_WLOW_END=<n>: no such cost in the last n phones of a phrase */
    /* SPFY_S215_WLOW_VOICED=<v>: nor at a half-phone whose voicing target is
     * under v (a flap or stop: its pitch target is not to be relied on) */
    static int wf_read;
    static float wF, wFree, wLow, wLowFree, wLowEnd, wLowVoiced;
    if (!wf_read) {
        const char *e = getenv("SPFY_S215_WF");
        wF = (e && *e) ? (float)atof(e) : 0.0f;
        e = getenv("SPFY_S215_WF_FREE");
        wFree = (e && *e) ? (float)atof(e) : 0.0f;
        e = getenv("SPFY_S215_WLOW");
        wLow = (e && *e) ? (float)atof(e) : 0.0f;
        e = getenv("SPFY_S215_WLOW_FREE");
        wLowFree = (e && *e) ? (float)atof(e) : 0.0f;
        e = getenv("SPFY_S215_WLOW_END");
        wLowEnd = (e && *e) ? (float)atof(e) : 0.0f;
        e = getenv("SPFY_S215_WLOW_VOICED");
        wLowVoiced = (e && *e) ? (float)atof(e) : 0.0f;
        wf_read = 1;
    }
    if (!m->NPROP) return 0.0f;
    const float *z = o->F + (size_t)c * m->NF + m->O_PROP + m->NPROP;
    float t = 0.0f;
    if (wT != 0.0f) t = wT * (z[1] > 0.0f ? sqrtf(z[1]) : 0.0f);
    float wf = wF != 0.0f ? wF : (float)m->w_F;
    float wfr = wF != 0.0f ? wFree : (float)m->w_Free;
    float wl = wLow != 0.0f ? wLow : (float)m->w_Low;
    float wlf = wLow != 0.0f ? wLowFree : (float)m->w_LowFree;
    float wlv = wLow != 0.0f ? wLowVoiced : (float)m->w_LowVoiced;
    if (wf != 0.0f) {
        if ((m->v2_flags & 4u) && m->NPROP >= 3u) {
            const float *zp = z - m->NPROP;
            int is_v = !(wlv > 0.0f && m->NPROP >= 4u
                         && m->uprops[(size_t)o->cand[c] * m->NPROP + 3u] - zp[3] * m->prop_sd[3] < wlv);
            if (is_v) {
                float s2 = ((zp[0] * zp[0] + zp[1] * zp[1]) + zp[2] * zp[2]) / 3.0f;
                float pf = (s2 > 0.0f ? sqrtf(s2) : 0.0f) - wfr;
                if (pf > 0.0f) t += wf * pf;
            }
            if (m->NPROP >= 5u) {
                if (m->v2_flags & 8u) {
                    float pd = fabsf(zp[4]) - 2.0f;
                    if (pd > 3.5f) pd = 3.5f;
                    if (pd > 0.0f) t += (0.15f * wf) * pd;
                } else {
                    float pd = fabsf(zp[4]) - 0.75f;
                    if (pd > 0.0f) t += (0.5f * wf) * pd;
                }
            }
        } else {
            float d = (z[0] > 0.0f ? sqrtf(z[0]) : 0.0f) - wfr;
            if (d > 0.0f) t += wf * d;
        }
    }
    if (wl != 0.0f && m->NPROP >= 3u
            && (wLowEnd <= 0.0f || o->F[(size_t)c * m->NF + m->O_BRK + 7u] >= wLowEnd)) {
        const float *zp = z - m->NPROP;
        float d = -((zp[0] + zp[1]) + zp[2]) / 3.0f - wlf;
        /* the slot's own voicing target, back from the unit's value and its distance */
        if (wlv > 0.0f && m->NPROP >= 4u
                && m->uprops[(size_t)o->cand[c] * m->NPROP + 3u] - zp[3] * m->prop_sd[3] < wlv) d = 0.0f;
        if (d > 0.0f) t += wl * d;
    }
    return t;
}

typedef struct {
    const spfy_s215_t      *m;
    const spfy_s215_slot_t *o;
    const int32_t          *next;
    int32_t                 lu;
    int                     c2;
    double                  wJ;
    float                   wP;
    int                     use_pen;
} join_t;

/* What reaching candidate c (unit ru) from the state whose unit is j->lu
 * costs in the search: `pre` so far, the edge-net join cost of the three
 * distances, the jump penalty, then the pair scores chained from w. */
static double join_total(const join_t *j, uint32_t c, int32_t ru, double pre, double pen, int32_t w,
                         int c1, float d_es, float d_ee, float d_ss)
{
    double v = pre;
    v += j->wJ * (double)net_cost(j->m, j->lu, ru, c1, j->c2, d_es, d_ee, d_ss);
    if (j->use_pen) v += pen;
    for (; w >= 0; w = j->next[w]) v += (double)(j->wP * (j->o->pair_e[w] - j->o->e[c]));
    return v;
}

/* The search compares a floor (distances at 0) with a real total, which is
 * only sound if both come out of the same machine code: a second copy built
 * for the zeros could round a step the other way. Calling through this
 * pointer leaves the compiler one copy. */
static double (*volatile const g_join_total)(const join_t *, uint32_t, int32_t, double, double, int32_t,
                                             int, float, float, float) = join_total;

void spfy_s215_cand_cost(const spfy_s215_t *m, const spfy_s215_slot_t *o, uint32_t c, float *local, float *td)
{
    const float t = slot_td(m, o, c, (float)m->w_T);
    *td = t;
    *local = (float)m->w_E * o->e[c] + (float)m->w_U * o->uc[c] + t;
}

/* The trace's split of a slot's own cost, worked out apart from the search's
 * own sums (not inlined, so the search's arithmetic is compiled as before). */
#if defined(__GNUC__)
__attribute__((noinline))
#endif
static void trace_parts(const spfy_s215_t *m, const spfy_s215_slot_t *o, uint32_t c, float *land, float *own)
{
    *land = (float)m->w_E * o->e[c];
    *own = (float)m->w_U * o->uc[c] + slot_td(m, o, c, (float)m->w_T);
}

static void trace_free(spfy_s215_step_t **rec, uint32_t n)
{
    if (!rec) return;
    for (uint32_t k = 0; k < n; ++k) free(rec[k]);
    free(rec);
}

int spfy_s215_decode(const spfy_s215_t *m, const spfy_s215_slot_t *sl, uint32_t n_slots, int32_t *picks)
{
    return spfy_s215_decode_ex(m, sl, n_slots, picks, NULL);
}

int spfy_s215_decode_ex(const spfy_s215_t *m, const spfy_s215_slot_t *sl, uint32_t n_slots, int32_t *picks,
                        spfy_s215_step_t *steps)
{
    const float wE = (float)m->w_E, bL = (float)m->w_bL, wU = (float)m->w_U, wT = (float)m->w_T;
    const float ja = 0.0f, jb = (float)m->w_jtb, wP = (float)m->w_P;
    const double jc = m->w_jtc, cw = m->w_cw, wJ = m->w_J;
    for (uint32_t k = 0; k < n_slots; ++k) picks[k] = -1;
    float *full = (float *)malloc(((size_t)m->n_units + 1u) * sizeof *full);
    int32_t **back = (int32_t **)calloc(n_slots ? n_slots : 1u, sizeof *back);
    if (!full || !back) { free(full); free(back); return SPFY_E_NOMEM; }
    /* trace only: every candidate's step per slot, kept until its run is walked back */
    spfy_s215_step_t **rec = NULL;
    if (steps) {
        for (uint32_t k = 0; k < n_slots; ++k) memset(&steps[k], 0, sizeof steps[k]);
        rec = (spfy_s215_step_t **)calloc(n_slots ? n_slots : 1u, sizeof *rec);
    }
    for (size_t u = 0; u <= m->n_units; ++u) full[u] = INFINITY;
    int rc = SPFY_OK;
    uint32_t i = 0;
    while (i < n_slots && rc == SPFY_OK) {
        if (!sl[i].n) { ++i; continue; }
        uint32_t j = i;
        while (j + 1u < n_slots && sl[j + 1u].n) ++j;
        float *D = NULL;
        for (uint32_t k = i; k <= j && rc == SPFY_OK; ++k) {
            const spfy_s215_slot_t *o = &sl[k];
            float *Dn = (float *)malloc((size_t)o->n * sizeof *Dn);
            if (!Dn) { rc = SPFY_E_NOMEM; break; }
            if (k == i) {
                for (uint32_t c = 0; c < o->n; ++c)
                    Dn[c] = (m->keep && !m->keep[o->cand[c]]) ? INFINITY
                          : (wE * o->e[c] + wU * o->uc[c] + slot_td(m, o, c, wT));
                D = Dn;
                if (rec && (rec[k] = (spfy_s215_step_t *)malloc((size_t)o->n * sizeof **rec)) != NULL) {
                    for (uint32_t c = 0; c < o->n; ++c) {
                        spfy_s215_step_t *r = &rec[k][c];
                        trace_parts(m, o, c, &r->land, &r->own);
                        r->move = (m->keep && !m->keep[o->cand[c]]) ? SPFY_S215_MV_DROP : SPFY_S215_MV_START;
                        r->from = -1;
                        r->cum = Dn[c];
                        r->prev = 0.0f;
                        r->stay = INFINITY;
                        r->jump = r->land;
                        r->trans = 0.0f;
                        r->leave = 0.0f;
                    }
                }
                continue;
            }
            const spfy_s215_slot_t *p = &sl[k - 1];
            float *Dl = (float *)malloc((size_t)p->n * sizeof *Dl);
            float *arrive = (float *)malloc((size_t)o->n * sizeof *arrive);
            int32_t *src = (int32_t *)malloc((size_t)o->n * sizeof *src);
            back[k] = (int32_t *)malloc((size_t)o->n * sizeof **back);
            if (!Dl || !arrive || !src || !back[k]) { free(Dl); free(arrive); free(src); free(Dn); rc = SPFY_E_NOMEM; break; }
            for (uint32_t q = 0; q < p->n; ++q) { full[p->cand[q]] = D[q]; Dl[q] = 0.0f; }
            /* leaving a recording that could have gone on costs the leave score */
            for (uint32_t c = 0; c < o->n; ++c) {
                if (!m->cont[o->cand[c]]) continue;
                int32_t q = find_unit(p->cand, p->n, o->cand[c] - 1);
                if (q >= 0) Dl[q] = o->c_leave[c] + bL;
            }
            float *lv = NULL;
            uint8_t *pw = NULL;
            if (rec) {
                lv = (float *)malloc((size_t)p->n * sizeof *lv);
                pw = (uint8_t *)calloc(o->n ? o->n : 1u, 1u);
                if (lv) memcpy(lv, Dl, (size_t)p->n * sizeof *lv);
            }
            for (uint32_t q = 0; q < p->n; ++q) Dl[q] = D[q] + Dl[q];
            if (!m->v2_flags) {
                /* Legacy v1 path: cheapest state of the slot before, per middle pitch byte */
                int32_t rep[256];
                for (int b = 0; b < 256; ++b) rep[b] = -1;
                for (uint32_t q = 0; q < p->n; ++q) {
                    int32_t b = m->f0_mid[p->cand[q]] & 255;
                    if (rep[b] < 0 || Dl[q] < Dl[rep[b]]) rep[b] = (int32_t)q;
                }
                for (uint32_t c = 0; c < o->n; ++c) {
                    int32_t ce = m->f0_end[o->cand[c]];
                    double best = 0.0;
                    int32_t bq = -1;
                    for (int b = 0; b < 256; ++b) {
                        if (rep[b] < 0) continue;
                        double tot = (double)Dl[rep[b]] + cw * step_cost(m, b, ce);
                        if (bq < 0 || tot < best) { best = tot; bq = rep[b]; }
                    }
                    arrive[c] = (float)(best + jc);
                    src[c] = bq;
                }
            } else {
                /* v2 path: 48 cheapest Dl states scored with pitch curve, edge-net join cost, and unlisted pair_m */
                ranked_t *rk = (ranked_t *)malloc((size_t)p->n * sizeof *rk);
                int32_t *inv_top = (int32_t *)malloc((size_t)p->n * sizeof *inv_top);
                uint32_t kt = p->n < 48u ? p->n : 48u;
                int32_t *head = (int32_t *)malloc((size_t)kt * (size_t)o->n * sizeof *head);
                int32_t *next = (int32_t *)malloc((o->n_pairs ? o->n_pairs : 1u) * sizeof *next);
                double *best = (double *)malloc((size_t)o->n * sizeof *best);
                if (!rk || !inv_top || !head || !next || !best) {
                    free(rk); free(inv_top); free(head); free(next); free(best);
                    free(Dl); free(arrive); free(src); free(Dn); free(lv); free(pw);
                    rc = SPFY_E_NOMEM;
                    break;
                }
                for (uint32_t q = 0; q < p->n; ++q) {
                    rk[q].cost = Dl[q];
                    rk[q].unit = (int32_t)q;
                    inv_top[q] = -1;
                }
                qsort(rk, p->n, sizeof *rk, by_cost);
                int32_t top[48];
                for (uint32_t t = 0; t < kt; ++t) {
                    top[t] = rk[t].unit;
                    inv_top[top[t]] = (int32_t)t;
                }
                free(rk);
                /* the unlisted pairs' own scores, by (state, candidate): head starts a chain through next */
                const size_t cells = (size_t)kt * (size_t)o->n;
                for (size_t q = 0; q < cells; ++q) head[q] = -1;
                if (wP != 0.0f) {
                    for (uint32_t w = o->n_pairs; w-- > 0;) {
                        if (o->pair_cost[w] >= 0.0f) continue;
                        int32_t rt = inv_top[o->pair_prev[w]];
                        if (rt < 0) continue;
                        size_t cell = (size_t)rt * (size_t)o->n + (size_t)o->pair_cand[w];
                        next[w] = head[cell];
                        head[cell] = (int32_t)w;
                    }
                }
                const int use_net = wJ != 0.0 && m->has_jnet;
                const uint32_t JD = m->j_dim;
                join_t jn = { m, o, next, 0, 0, wJ, wP, (m->v2_flags & 8u) != 0u };
                for (uint32_t t = 0; t < kt; ++t) {
                    int32_t lu = p->cand[top[t]];
                    int32_t lc = m->cls[lu];
                    int32_t pm = m->f0_mid[lu];
                    double base_t = (double)Dl[top[t]] + jc;
                    int32_t l1 = (uint32_t)(lu + 1) < m->n_units ? lu + 1 : (int32_t)(m->n_units - 1u);
                    const float *l_end = use_net ? m->j_end + (size_t)lu * JD : NULL;
                    const float *l1_start = use_net ? m->j_start + (size_t)l1 * JD : NULL;
                    const int32_t *chain = head + (size_t)t * (size_t)o->n;
                    jn.lu = lu;
                    jn.c2 = m->cont[l1] != 0;
                    for (uint32_t c = 0; c < o->n; ++c) {
                        int32_t ru = o->cand[c];
                        int32_t rc_u = m->cls[ru];
                        double v;
                        if ((lc & 1) == 0 && (rc_u & 1) == 1 && (lc >> 1) != (rc_u >> 1)) {
                            v = INFINITY;
                        } else {
                            double pre = base_t;
                            if (cw != 0.0) pre += cw * step_cost(m, pm, m->f0_end[ru]);
                            double pen = jn.use_pen ? cohesive_jump_pen(m, lu, ru) : 0.0;
                            if (!use_net) {
                                v = pre;
                                if (jn.use_pen) v += pen;
                                for (int32_t w = chain[c]; w >= 0; w = next[w])
                                    v += (double)(wP * (o->pair_e[w] - o->e[c]));
                            } else {
                                /* Every state but the first has to beat best[c] to count. The
                                 * total with a distance left at 0 is a floor under the real one
                                 * (join_total), so when even that does not beat it the distance is
                                 * not worked out. Not for a negative weight, where it is no floor. */
                                const int floor_ok = t && wJ > 0.0;
                                const int c1 = m->cont[ru] != 0;
                                if (floor_ok && g_join_total(&jn, c, ru, pre, pen, chain[c], c1, 0.0f, 0.0f, 0.0f) >= best[c])
                                    continue;
                                float d_es = sqdist(l_end, m->j_start + (size_t)ru * JD, JD);
                                if (floor_ok && (c1 || jn.c2)
                                        && g_join_total(&jn, c, ru, pre, pen, chain[c], c1, d_es, 0.0f, 0.0f) >= best[c])
                                    continue;
                                int32_t r1 = ru > 0 ? ru - 1 : 0;
                                float d_ee = c1 ? sqdist(l_end, m->j_end + (size_t)r1 * JD, JD) : 0.0f;
                                float d_ss = jn.c2 ? sqdist(l1_start, m->j_start + (size_t)ru * JD, JD) : 0.0f;
                                v = g_join_total(&jn, c, ru, pre, pen, chain[c], c1, d_es, d_ee, d_ss);
                            }
                        }
                        if (!t || v < best[c]) {
                            best[c] = v;
                            src[c] = (int32_t)t;
                        }
                    }
                }
                for (uint32_t c = 0; c < o->n; ++c) {
                    arrive[c] = (float)best[c];
                    src[c] = top[src[c]];
                }
                free(inv_top);
                free(head);
                free(next);
                free(best);
            }
            /* a pair the join table lists has its own price */
            for (uint32_t w = 0; w < o->n_pairs;) {
                int32_t c = o->pair_cand[w];
                int32_t rc_u = m->cls[o->cand[c]];
                double best = 0.0;
                int32_t bq = -1;
                for (; w < o->n_pairs && o->pair_cand[w] == c; ++w) {
                    if (o->pair_cost[w] < 0.0f) continue;
                    int32_t q = o->pair_prev[w];
                    int32_t lc = m->cls[p->cand[q]];
                    if (m->v2_flags && (lc & 1) == 0 && (rc_u & 1) == 1 && (lc >> 1) != (rc_u >> 1)) continue;
                    float v = (Dl[q] + ja) + jb * o->pair_cost[w];
                    if (wP != 0.0f) v = v + wP * (o->pair_e[w] - o->e[c]);
                    double tot = (double)v + (cw != 0.0 ? cw * step_cost(m, m->f0_mid[p->cand[q]], m->f0_end[o->cand[c]]) : 0.0);
                    if (m->v2_flags & 8u) {
                        if (wJ != 0.0 && m->has_jnet)
                            tot += 0.5 * wJ * (double)net_parts_one(m, p->cand[q], o->cand[c], NULL, NULL, NULL);
                        tot += cohesive_jump_pen(m, p->cand[q], o->cand[c]);
                    }
                    if (bq < 0 || tot < best) { best = tot; bq = q; }
                }
                if (bq >= 0 && best < (double)arrive[c]) {
                    arrive[c] = (float)best;
                    src[c] = bq;
                    if (pw) pw[c] = 1;
                }
            }
            spfy_s215_step_t *rk_out = NULL;
            if (rec && lv && pw) rk_out = rec[k] = (spfy_s215_step_t *)malloc((size_t)o->n * sizeof **rec);
            for (uint32_t c = 0; c < o->n; ++c) {
                int32_t u = o->cand[c];
                if (m->keep && !m->keep[u]) {
                    back[k][c] = p->cand[src[c] >= 0 ? src[c] : 0];
                    Dn[c] = INFINITY;
                    if (rk_out) {
                        memset(&rk_out[c], 0, sizeof rk_out[c]);
                        rk_out[c].move = SPFY_S215_MV_DROP;
                        rk_out[c].from = back[k][c];
                        rk_out[c].cum = INFINITY;
                    }
                    continue;
                }
                float stay = (m->cont[u] ? full[u - 1] : INFINITY) + o->c_stay[c];
                float jump = arrive[c] + wE * o->e[c];
                back[k][c] = (isfinite(stay) && stay <= jump) ? u - 1 : p->cand[src[c]];
                Dn[c] = (stay < jump ? stay : jump) + wU * o->uc[c] + slot_td(m, o, c, wT);
                if (rk_out) {
                    spfy_s215_step_t *r = &rk_out[c];
                    trace_parts(m, o, c, &r->land, &r->own);
                    r->cum = Dn[c];
                    r->stay = stay;
                    r->jump = jump;
                    r->from = back[k][c];
                    if (isfinite(stay) && stay <= jump) {
                        r->move = SPFY_S215_MV_STAY;
                        r->prev = full[u - 1];
                        r->trans = o->c_stay[c];
                        r->leave = 0.0f;
                    } else {
                        int32_t q = src[c];
                        r->move = pw[c] ? SPFY_S215_MV_PAIR : SPFY_S215_MV_JUMP;
                        r->prev = q >= 0 ? D[q] : INFINITY;
                        r->trans = q >= 0 ? arrive[c] - D[q] : INFINITY;
                        r->leave = q >= 0 ? lv[q] : 0.0f;
                    }
                }
            }
            for (uint32_t q = 0; q < p->n; ++q) full[p->cand[q]] = INFINITY;
            free(Dl);
            free(lv);
            free(pw);
            free(arrive);
            free(src);
            free(D);
            D = Dn;
        }
        if (rc == SPFY_OK) {
            uint32_t best = 0;
            for (uint32_t c = 1; c < sl[j].n; ++c)
                if (D[c] < D[best]) best = c;
            int32_t u = sl[j].cand[best];
            for (uint32_t k = j + 1u; k-- > i;) {
                picks[k] = u;
                if (back[k]) {
                    int32_t c = find_unit(sl[k].cand, sl[k].n, u);
                    u = back[k][c];
                }
            }
            if (rec) {
                for (uint32_t k = i; k <= j; ++k) {
                    int32_t c = find_unit(sl[k].cand, sl[k].n, picks[k]);
                    if (rec[k] && c >= 0) steps[k] = rec[k][c];
                    free(rec[k]);
                    rec[k] = NULL;
                }
            }
        }
        free(D);
        i = j + 1u;
    }
    for (uint32_t k = 0; k < n_slots; ++k) free(back[k]);
    free(back);
    free(full);
    trace_free(rec, n_slots);
    return rc;
}

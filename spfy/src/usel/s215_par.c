#include "s215_par.h"

#include <stdlib.h>

#if defined(_WIN32)
#include <windows.h>
#elif !defined(__EMSCRIPTEN__)
#include <pthread.h>
#include <unistd.h>
#endif

#define S215_MAX_THREADS 16

typedef struct {
    uint32_t         next;
    uint32_t         n;
    spfy_s215_job_fn fn;
    void            *ctx;
} work_t;

static void drain(work_t *w)
{
    for (;;) {
        uint32_t k = __sync_fetch_and_add(&w->next, 1u);
        if (k >= w->n) return;
        w->fn(w->ctx, k);
    }
}

static uint32_t thread_count(void)
{
    static uint32_t n = 0;
    if (n) return n;
    long want = 0;
    const char *e = getenv("SPFY_S215_THREADS");
    if (e && *e) want = strtol(e, NULL, 10);
    if (want < 1) {
#if defined(_WIN32)
        SYSTEM_INFO si;
        GetSystemInfo(&si);
        want = (long)si.dwNumberOfProcessors;
#elif !defined(__EMSCRIPTEN__)
        want = sysconf(_SC_NPROCESSORS_ONLN);
#else
        want = 1;
#endif
    }
    if (want < 1) want = 1;
    if (want > S215_MAX_THREADS) want = S215_MAX_THREADS;
    n = (uint32_t)want;
    return n;
}

#if defined(_WIN32)
static DWORD WINAPI entry(LPVOID p) { drain((work_t *)p); return 0; }
#elif !defined(__EMSCRIPTEN__)
static void *entry(void *p) { drain((work_t *)p); return NULL; }
#endif

void spfy_s215_parallel(uint32_t n, spfy_s215_job_fn fn, void *ctx)
{
    work_t w = { 0u, n, fn, ctx };
    uint32_t extra = thread_count() - 1u;
    if (extra > n) extra = n ? n - 1u : 0u;
#if defined(_WIN32)
    HANDLE th[S215_MAX_THREADS];
    uint32_t made = 0;
    for (uint32_t i = 0; i < extra; ++i) {
        th[made] = CreateThread(NULL, 0, entry, &w, 0, NULL);
        if (th[made]) ++made;
    }
    drain(&w);
    for (uint32_t i = 0; i < made; ++i) {
        WaitForSingleObject(th[i], INFINITE);
        CloseHandle(th[i]);
    }
#elif !defined(__EMSCRIPTEN__)
    pthread_t th[S215_MAX_THREADS];
    uint32_t made = 0;
    for (uint32_t i = 0; i < extra; ++i)
        if (pthread_create(&th[made], NULL, entry, &w) == 0) ++made;
    drain(&w);
    for (uint32_t i = 0; i < made; ++i) pthread_join(th[i], NULL);
#else
    (void)extra;
    drain(&w);
#endif
}

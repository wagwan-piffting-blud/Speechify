add_library(spfy_usel STATIC
    cost_d.c
    cost_f0.c
    cost_sp.c
    cost_s.c
    prsl.c
    hash.c
    # ⛔ hash_build.c IS NOT HERE. It builds the S4 join table and every caller
    # is builder-side (vb_stages.c, spfy_vb_hashgen, spfy_hash_roundtrip); the
    # engine never references it. It lives in spfy_vb so it can be compiled
    # with OpenMP -- the packer was 546.6 s of a 579 s build, single-threaded
    # -- WITHOUT putting -fopenmp on a translation unit spfy_synth links, which
    # would put byte-identity at risk for a stage the engine does not run.
    viterbi.c
    build_graph.c
    slot_ctx.c
    syl_span.c
    anchor_score.c
    gbdt.c
    s215.c
    s215_text.c
    s215_par.c
)
# gbdt.c sums tree outputs in plain IEEE double, as LightGBM does, and s215.c
# builds the models' input rows in plain IEEE single, as numpy does. The x87
# stack the rest of the engine is pinned to rounds twice and lands one bit off
# (about 1 summed score in 1000), so these files are compiled for SSE
# arithmetic. -fno-lto with it: inlining an SSE-math function into an
# x87-math caller at link time is an internal compiler error in GCC 14.
# Not under Emscripten: its toolchain reports the processor as x86, but
# WebAssembly arithmetic is plain IEEE already and emcc rejects -msse2
# without -msimd128.
if(CMAKE_C_COMPILER_ID MATCHES "GNU|Clang" AND NOT EMSCRIPTEN
   AND CMAKE_SYSTEM_PROCESSOR MATCHES "x86|i.86|amd64|AMD64|X86|i686")
    set_source_files_properties(gbdt.c s215.c s215_text.c PROPERTIES COMPILE_OPTIONS "-msse2;-mfpmath=sse;-fno-lto")
endif()

target_include_directories(spfy_usel
    PUBLIC  ${CMAKE_SOURCE_DIR}/include
    PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}
            ${CMAKE_SOURCE_DIR}/src/voice
            ${CMAKE_SOURCE_DIR}/src/cart
            ${CMAKE_SOURCE_DIR}/src/common
)
target_link_libraries(spfy_usel PUBLIC spfy_voice spfy_cart)
# s215_par.c scores the learned selector's slots on several threads.
find_package(Threads)
if(Threads_FOUND)
    target_link_libraries(spfy_usel PUBLIC Threads::Threads)
endif()

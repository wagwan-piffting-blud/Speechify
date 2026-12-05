"""Headless smoke test of the running visualizer: opens every tab and viewer, counts script errors, saves screenshots.
Then the synthesis options: a 16 kHz bank on a voice that has one, Speechify 2 mode in both tracers, and both boxes
disabled with the missing files named on a voice that has neither (tomnoaa and felix, when present).
Needs playwright (pip install playwright) and a Chromium binary.
  python viz/run_viz.py                      # in another terminal (or SPFY_VIZ_PORT=5057 python viz/app.py)
  python viz/check_page.py [http://localhost:5000] [--shots DIR] [--chromium /usr/bin/chromium]"""
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright


def arg(k, d):
    return sys.argv[sys.argv.index(k) + 1] if k in sys.argv else d


def main():
    base = next((a for a in sys.argv[1:] if a.startswith("http")), "http://localhost:5000")
    out = Path(arg("--shots", tempfile.mkdtemp(prefix="viz_shots_")))
    out.mkdir(parents=True, exist_ok=True)
    errors = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=arg("--chromium", "/usr/bin/chromium"), args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1600, "height": 950})
        pg.on("console", lambda m: errors.append(f"console: {m.text}") if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        pg.goto(base)
        pg.wait_for_selector("#chunk-list li", timeout=30000)
        n = 0

        def shot(name):
            nonlocal n
            n += 1
            pg.wait_for_timeout(900)
            pg.screenshot(path=str(out / f"{n:02d}_{name}.png"))

        voices = [o.get_attribute("value") for o in pg.query_selector_all("#voice-select option")]
        for tag in [x.get_attribute("data-tag") for x in pg.query_selector_all("#chunk-list li")]:
            pg.click(f'#chunk-list li[data-tag="{tag}"]')
            shot(f"vin_{tag.strip()}")
        pg.click('#chunk-list li[data-tag="unit"]')
        pg.fill("#uq-lo", "1000")
        pg.fill("#uq-hi", "1100")
        pg.click("#uq-go")
        shot("units_range")
        pg.evaluate("openUnit(1001)")
        shot("unit_page")
        pg.click('#chunk-list li[data-tag="prsl"]')
        pg.fill("#prsl-uid", "1001")
        pg.click("#prsl-uid-go")
        shot("prsl_uid")
        pg.click('#chunk-list li[data-tag="hash"]')
        pg.fill("#hash-left", "1000")
        pg.fill("#hash-right", "1001")
        pg.click("#hash-go")
        shot("hash_pair")
        pg.click('[data-tab="trees"]')
        shot("trees_f0tr")
        pg.click('.tree-tab[data-tree="durt"]')
        pg.select_option("#durt-phone-select", index=3)
        shot("trees_durt")
        pg.click('[data-tab="vdb-explorer"]')
        pg.wait_for_selector("#rec-list li", timeout=20000)
        pg.fill("#rec-search", "uid:1001")
        shot("vdb_by_uid")
        pg.fill("#jump-input", "1001")
        pg.click("#jump-btn")
        shot("jump_number")
        pg.click('[data-tab="vcf-explorer"]')
        shot("vcf")
        pg.click('[data-tab="voice-files"]')
        shot("voice")
        other = next((v for v in voices if not v.startswith("en-US/")), None)
        if other:
            pg.select_option("#voice-select", other)
            pg.click('[data-tab="vin-explorer"]')
            pg.wait_for_selector("#chunk-list li", timeout=30000)
            pg.click('#chunk-list li[data-tag="unit"]')
            shot("other_language_units")
            pg.click('[data-tab="vdb-explorer"]')
            pg.wait_for_selector("#rec-list li", timeout=20000)
            pg.click("#rec-list li")
            shot("other_language_vdb")
        pg.click('[data-tab="synth-tracer"]')
        pg.click("#synth-btn")
        pg.wait_for_timeout(7000)
        shot("synth_tracer")
        pg.click('[data-tab="live-tracer"]')
        shot("live_tracer")
        print("tracer status:", pg.inner_text("#live-status"))

        def expect(ok, what):
            print(f"   {'ok  ' if ok else 'FAIL'} {what}")
            if not ok:
                errors.append(f"check: {what}")

        if "en-US/tomnoaa" in voices:
            pg.select_option("#voice-select", "en-US/tomnoaa")
            pg.click('[data-tab="synth-tracer"]')
            # only tomnoaa's model enables this box; the voice before it has none
            pg.wait_for_function("!document.querySelector('#synth-tracer .opt-s2m').disabled", timeout=60000)
            expect(pg.is_checked("#synth-tracer .opt-s2m"), "tomnoaa: Speechify 2 mode on by default (.s2m-enable)")
            pg.check("#synth-tracer .opt-k16")
            expect(pg.is_checked("#live-tracer .opt-k16"), "the live tracer shows the same 16 kHz choice")
            pg.evaluate("document.getElementById('synth-tracer-status').textContent = ''")
            pg.click("#synth-btn")
            pg.wait_for_function("document.getElementById('synth-tracer-status').textContent.includes('kHz')", timeout=120000)
            st = pg.inner_text("#synth-tracer-status")
            expect("16 kHz, Speechify 2 mode" in st, f"synthesis tracer ran 16 kHz + Speechify 2 mode: {st!r}")
            shot("synth_tracer_16k_s2m")
            pg.click('[data-tab="live-tracer"]')
            pg.evaluate("document.getElementById('live-status').textContent = ''")
            pg.click("#live-instant-btn")
            pg.wait_for_function("/^(Done|spfy|Speechify|Stream)/.test(document.getElementById('live-status').textContent)", timeout=120000)
            st = pg.inner_text("#live-status")
            expect(st.startswith("Done") and "16 kHz, Speechify 2 mode" in st, f"live tracer ran 16 kHz + Speechify 2 mode: {st!r}")
            shot("live_tracer_16k_s2m")
            pg.uncheck("#live-tracer .opt-s2m")
            pg.reload()
            # filled once the selector is wired up; a selection before that is undone by the page's own start-up
            pg.wait_for_function("document.getElementById('voice-info').textContent.length > 0", timeout=60000)
            pg.select_option("#voice-select", "en-US/tomnoaa")
            pg.click('[data-tab="synth-tracer"]')
            pg.wait_for_function("!document.querySelector('#synth-tracer .opt-s2m').disabled", timeout=60000)
            expect(pg.is_checked("#synth-tracer .opt-k16") and not pg.is_checked("#synth-tracer .opt-s2m"),
                   "tomnoaa: the choice (16 kHz on, Speechify 2 mode off) is remembered over a reload")
            pg.click('[data-tab="vdb-explorer"]')
            pg.wait_for_selector("#rec-list li", timeout=30000)
            pg.select_option("#vdb-file", "tomnoaa16.vdb")
            pg.click("#rec-list li")
            pg.wait_for_function("document.getElementById('rec-info').textContent.includes('kHz')", timeout=60000)
            info = pg.inner_text("#rec-info")
            src = pg.get_attribute("#rec-audio audio", "src") or ""
            expect("at 16 kHz" in info and "vdb=tomnoaa16.vdb" in src, f"VDB tab reads the 16 kHz bank: {info.splitlines()[-1][:120]!r}")
            shot("vdb_16k")
        if "fr-CA/felix" in voices:
            pg.select_option("#voice-select", "fr-CA/felix")
            pg.wait_for_function("document.querySelector('#synth-tracer .opt-help').textContent.includes('felix')", timeout=60000)
            help_text = pg.inner_text("#synth-tracer .opt-help")
            expect(pg.is_disabled("#synth-tracer .opt-k16") and pg.is_disabled("#synth-tracer .opt-s2m")
                   and pg.is_disabled("#live-tracer .opt-k16") and pg.is_disabled("#live-tracer .opt-s2m"),
                   "felix: both boxes disabled in both tracers")
            expect("felix16.vdb" in help_text and "felix.s215" in help_text, f"felix: help names the missing files: {help_text!r}")
            shot("felix_options")
        b.close()
    print(f"{n} views, {len(errors)} script errors or failed checks; screenshots in {out}")
    for e in errors[:30]:
        print("  ", e[:300])
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()

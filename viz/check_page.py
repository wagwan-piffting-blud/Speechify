"""Headless smoke test of the running visualizer: opens every tab and viewer, counts script errors, saves screenshots.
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
        b.close()
    print(f"{n} views, {len(errors)} script errors; screenshots in {out}")
    for e in errors[:30]:
        print("  ", e[:300])
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()

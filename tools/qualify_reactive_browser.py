#!/usr/bin/env python3
"""Run real browser qualification against the loopback evaluator.

Requires Playwright and the requested browser. Evidence records executed checks,
source file hashes, screenshots and an actual canvas recording when supported.
This does not qualify a physical Windows Terminal or a hardware display rate.
"""
import argparse
from contextlib import ExitStack
import copy
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import time
import traceback
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reactive_control import ControlServer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", choices=("chromium", "firefox"), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--executable", help="Optional installed browser path for local runs")
    parser.add_argument("--skip-video", action="store_true", help="Explicitly omit the approximately 8-second canvas capture")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    report = {"suite": "reactive-browser", "browser": args.browser, "result": "running",
              "checks": [], "page_errors": [], "external_requests": [], "artifacts": []}
    source_paths = ["instrument-v2.json", "reactive_control.py",
                    "instrument-web/reactive.html", "instrument-web/reactive.css",
                    "instrument-web/reactive-app.mjs", "instrument-web/reactive-fields.mjs",
                    "instrument-web/reactive-modulation.mjs", "instrument-web/reactive-document.mjs",
                    "instrument-web/reactive-presentation.mjs"]
    report["source_sha256"] = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                               for name in source_paths}
    try:
        report["source_commit"] = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, timeout=10).strip()
    except (OSError, subprocess.SubprocessError):
        report["source_commit"] = None
    original = json.loads((ROOT / "instrument-v2.json").read_text(encoding="utf-8"))
    original_v1 = json.loads((ROOT / "instrument-v1.json").read_text(encoding="utf-8"))

    def check(name, condition, detail=None):
        entry = {"name": name, "passed": bool(condition)}
        if detail is not None:
            entry["detail"] = detail
        report["checks"].append(entry)
        if not condition:
            raise AssertionError(name + (": " + str(detail) if detail is not None else ""))

    from playwright.sync_api import sync_playwright
    token = "plasmaterm-browser-qualification-local-token"
    page = None
    stack = ExitStack()
    try:
        server = stack.enter_context(ControlServer(port=0, token=token, control_enabled=True,
                                                   static_root=ROOT, expiry=.5))
        playwright = stack.enter_context(sync_playwright())
        browser_type = getattr(playwright, args.browser)
        launch = {"headless": True}
        if args.executable:
            launch["executable_path"] = args.executable
        if args.browser == "chromium":
            launch["args"] = ["--no-sandbox", "--disable-dev-shm-usage"]
        browser = browser_type.launch(**launch)
        report["browser_version"] = browser.version
        context = browser.new_context(viewport={"width": 1440, "height": 1000},
                                      device_scale_factor=1, color_scheme="dark",
                                      reduced_motion="no-preference", accept_downloads=True)
        page = context.new_page()
        page.set_default_timeout(12_000)
        controls = []
        page.on("pageerror", lambda error: report["page_errors"].append(str(error)))

        def observed(request):
            if "/v1/" in request.url:
                controls.append(request.url)
            if not request.url.startswith(server.url) and not request.url.startswith(("data:", "blob:")):
                report["external_requests"].append(request.url)
        page.on("request", observed)
        page.goto(server.url + "/instrument-web/reactive.html", wait_until="networkidle")
        page.wait_for_function("window.plasmaReactive?.snapshot().ready === true")
        snapshot = lambda: page.evaluate("window.plasmaReactive.snapshot()")
        frame_hash = lambda: page.evaluate("window.plasmaReactive.frameHash()")
        page.wait_for_function("window.plasmaReactive.snapshot().time > .15")
        check("catalogue loads all 24 compositions", page.locator("#compositions button").count() == 24)
        check("document is reactive v2", snapshot()["documentVersion"] == 2)
        check("no implicit external control connection", not snapshot()["external"]["connected"] and not controls)
        check("all evaluator resources stay on loopback", not report["external_requests"],
              report["external_requests"])
        first = frame_hash()
        page.wait_for_timeout(250)
        check("actual canvas input changes while running", frame_hash() != first)
        check("renderer reports no errors after initial animation", snapshot()["errorCount"] == 0)
        page.screenshot(path=str(args.out / "desktop-instrument.png"), full_page=True)
        report["artifacts"].append("desktop-instrument.png")

        def pause(value):
            if snapshot()["paused"] != value:
                page.locator("#pause").click()
            page.wait_for_function("(value) => window.plasmaReactive.snapshot().paused === value", arg=value)
            page.wait_for_timeout(80)

        pause(True)
        paused_time, paused_hash = snapshot()["time"], frame_hash()
        page.wait_for_timeout(180)
        check("pause freezes evolution and displayed frame",
              snapshot()["time"] == paused_time and frame_hash() == paused_hash)
        page.locator("#reset").click()
        page.wait_for_function("window.plasmaReactive.snapshot().time === 0 && window.plasmaReactive.frameHash() !== null")
        reset_hash = frame_hash()
        page.locator("#reset").click()
        page.wait_for_function("window.plasmaReactive.frameHash() !== null")
        check("reset deterministically reproduces initial frame", frame_hash() == reset_hash)
        page.keyboard.press("]")
        page.wait_for_function("window.plasmaReactive.snapshot().scene === 1")
        page.keyboard.press("[")
        page.wait_for_function("window.plasmaReactive.snapshot().scene === 0")
        check("keyboard composition navigation works", snapshot()["scene"] == 0)
        frequency = page.get_by_role("spinbutton", name="Frequency", exact=True)
        frequency.fill("6.5")
        frequency.press("]")
        check("shortcuts do not hijack field editing", snapshot()["scene"] == 0)
        frequency.fill("6.5")
        frequency.press("Tab")
        check("direct field editing is applied", snapshot()["edited"])
        page.locator('[data-panel="document"]').click()
        edited_doc = json.loads(page.locator("#document-editor").input_value())
        check("field edit persists in editable document", edited_doc["scenes"][0]["layers"][0]["f"] == 6.5)

        with page.expect_download() as captured:
            page.locator("#export").click()
        export_path = args.out / "edited-instrument.json"
        captured.value.save_as(str(export_path))
        check("JSON export retains complete editable catalogue",
              json.loads(export_path.read_text(encoding="utf-8")) == edited_doc)
        report["artifacts"].append(export_path.name)

        # Reject ambiguous text before JSON.parse can discard earlier values.
        # Both boundaries must leave the complete currently edited document
        # and its paused display intact, including escaped duplicate names.
        admission_hash = frame_hash()
        duplicate_editor = '{"version": 1,' + json.dumps(edited_doc)[1:]
        page.locator("#document-editor").fill(duplicate_editor)
        page.locator("#apply-document").click()
        check("editor rejects duplicate JSON keys before admission",
              "Duplicate JSON key" in page.locator("#status").inner_text()
              and snapshot()["edited"] and frame_hash() == admission_hash)
        page.locator("#refresh-document").click()
        check("duplicate-key editor rejection retains the complete document",
              json.loads(page.locator("#document-editor").input_value()) == edited_doc)
        duplicate_import = json.dumps(edited_doc).replace(
            '"f": 6.5', '"f": 6.5, "\\u0066": 14.8', 1)
        assert duplicate_import != json.dumps(edited_doc), "escaped-key fixture was not constructed"
        page.locator("#import").set_input_files({
            "name": "duplicate-key.json", "mimeType": "application/json",
            "buffer": duplicate_import.encode("utf-8")})
        page.wait_for_function("document.getElementById('import').value === ''")
        check("file import rejects escaped duplicate keys without replacing the display",
              "Duplicate JSON key" in page.locator("#status").inner_text()
              and snapshot()["edited"] and frame_hash() == admission_hash)
        page.locator("#refresh-document").click()
        check("duplicate-key import rejection retains the complete document",
              json.loads(page.locator("#document-editor").input_value()) == edited_doc)
        page.locator("#document-editor").fill("{")
        page.locator("#apply-document").click()
        check("invalid document is rejected transactionally",
              "error" in (page.locator("#status").get_attribute("class") or "") and snapshot()["ready"])
        page.locator("#import").set_input_files({"name": "too-large.json", "mimeType": "application/json",
                                                "buffer": b" " * 1_000_001})
        check("oversized import is refused before parsing",
              "exceeds 1 MB" in page.locator("#status").inner_text())
        page.locator("#import").set_input_files(str(ROOT / "instrument-v1.json"))
        page.wait_for_function("window.plasmaReactive.snapshot().documentVersion === 1")
        page.wait_for_function("window.plasmaReactive.frameHash() !== null")
        check("original v1 catalogue imports without conversion",
              page.locator("#compositions button").count() == len(original_v1["scenes"]))
        check("original v1 frames render through the untouched v1 path", snapshot()["errorCount"] == 0)
        with page.expect_download() as captured:
            page.locator("#export").click()
        v1_export = args.out / "v1-roundtrip.json"
        captured.value.save_as(str(v1_export))
        check("v1 configuration exports with exact values",
              json.loads(v1_export.read_text(encoding="utf-8")) == original_v1)
        report["artifacts"].append(v1_export.name)
        page.locator('[data-panel="fields"]').click()
        v1_initial_frame = frame_hash()
        frequency = page.get_by_role("spinbutton", name="Frequency", exact=True)
        frequency.fill("12.3")
        frequency.press("Tab")
        page.wait_for_function("(before) => window.plasmaReactive.frameHash() !== before", arg=v1_initial_frame)
        check("v1 field editing updates the rendered source", snapshot()["errorCount"] == 0)
        page.locator('[data-panel="document"]').click()
        page.locator("#import").set_input_files(str(ROOT / "instrument-v2.json"))
        page.wait_for_function("window.plasmaReactive.snapshot().documentVersion === 2")
        page.locator('[data-panel="modulation"]').click()
        source_count = page.locator("#sources .source-card").count()
        route_count = page.locator("#routes .route-card").count()
        page.locator("#add-source").click()
        check("interactive source authoring adds an LFO",
              page.locator("#sources .source-card").count() == source_count + 1)
        page.locator("#add-route").click()
        check("interactive route authoring adds a bounded route",
              page.locator("#routes .route-card").count() == route_count + 1)
        page.locator('[data-panel="document"]').click()
        authored = json.loads(page.locator("#document-editor").input_value())
        check("source and routing edits remain in exported configuration",
              len(authored["scenes"][0]["modulation"]["signals"]) == source_count + 1
              and len(authored["scenes"][0]["modulation"]["routes"]) == route_count + 1)
        page.locator("#import").set_input_files(str(ROOT / "instrument-v2.json"))
        page.wait_for_function("window.plasmaReactive.snapshot().documentVersion === 2")
        pause(False)
        page.locator(".presentation-panel > summary").click()
        page.locator("#resolution").select_option("80,26")
        page.wait_for_function("window.plasmaReactive.snapshot().cols === 80")
        for index in range(24):
            page.locator('#compositions [data-scene="' + str(index) + '"]').click()
            page.wait_for_function("(index) => window.plasmaReactive.snapshot().scene === index", arg=index)
            page.wait_for_timeout(35)
        check("all 24 compositions survive rapid interrupted transitions",
              snapshot()["errorCount"] == 0 and snapshot()["scene"] == 23)
        morph_pause_hash = page.evaluate("""() => {
            const displayed=window.plasmaReactive.frameHash();
            document.getElementById('pause').click();
            return displayed;
        }""")
        page.wait_for_timeout(180)
        check("pause preserves the exact displayed intermediate crossfade",
              snapshot()["paused"] and frame_hash() == morph_pause_hash)
        pause(False)
        page.locator("#resolution").select_option("160,52")
        page.wait_for_function("window.plasmaReactive.snapshot().cols === 160")
        check("resize preserves valid rendering", snapshot()["rows"] == 52 and snapshot()["errorCount"] == 0)
        page.locator("#colour").select_option("ansi256")
        page.wait_for_timeout(100)
        page.locator("#colour").select_option("ansi16")
        page.wait_for_timeout(100)
        page.locator("#colour").select_option("truecolor")
        page.locator("#levels").select_option("256")
        page.locator("#resolution").select_option("120,40")
        check("all presentation modes remain usable", snapshot()["errorCount"] == 0)

        page.locator("#input-demo").select_option("synthetic")
        page.wait_for_function("window.plasmaReactive.snapshot().demoMode === 'synthetic'")
        page.wait_for_timeout(180)
        check("explicit synthetic demonstration routes external channels",
              snapshot()["name"] == "Spectral Relay" and bool(snapshot()["signals"])
              and not snapshot()["external"]["connected"])
        page.locator("#input-demo").select_option("recorded")
        page.wait_for_function("window.plasmaReactive.snapshot().demoMode === 'recorded'")
        page.wait_for_timeout(180)
        check("recorded modulation fixture plays without a live connection",
              bool(snapshot()["signals"]) and not snapshot()["external"]["connected"])
        page.locator("#input-demo").select_option("off")
        check("demo playback performs no control polling", not controls)

        page.locator('[data-panel="modulation"]').click()
        page.locator(".external-panel > summary").click()
        page.locator("#control-token").fill(token)
        request = urllib.request.Request(server.url + "/v1/control",
                data=json.dumps({"version": 1, "sequence": 0,
                                 "channels": {"energy": .8, "kick": .4, "tilt": -.2}}).encode(),
                headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            check("actual loopback control message is accepted", response.status == 200)
        page.locator("#control-connect").click()
        page.wait_for_function("window.plasmaReactive.snapshot().external.connected && !window.plasmaReactive.snapshot().external.stale")
        check("manual token connection receives live validated channels", bool(controls))
        check("access token is cleared from form and absent from URLs",
              not page.locator("#control-token").input_value()
              and all(token not in url for url in controls) and token not in page.url)
        check("access token is not written to browser storage",
              page.evaluate("localStorage.length === 0 && sessionStorage.length === 0"))
        page.wait_for_function("window.plasmaReactive.snapshot().external.stale", timeout=5000)
        check("expired input returns to explicit stale state", snapshot()["external"]["stale"])
        page.locator("#control-connect").click()
        page.wait_for_timeout(100)
        requests_after_disconnect = len(controls)
        page.wait_for_timeout(300)
        check("disconnect stops polling", len(controls) == requests_after_disconnect
              and not snapshot()["external"]["connected"])

        # Abort one poll and start its successor in the same browser task.
        # A late callback from the old connection must not create a second
        # polling loop or mutate the new connection's diagnostics.
        reconnect_before = len(controls)
        reconnect_start = time.perf_counter()
        page.evaluate("""(token) => {
            const input=document.getElementById('control-token');
            const button=document.getElementById('control-connect');
            input.value=token;button.click();button.click();
            input.value=token;button.click();
        }""", token)
        page.wait_for_timeout(650)
        reconnect_duration = time.perf_counter() - reconnect_start
        reconnect_polls = len(controls) - reconnect_before
        check("rapid reconnect fences callbacks and preserves one polling loop",
              snapshot()["external"]["connected"]
              and reconnect_polls <= math.ceil(reconnect_duration / .1) + 3,
              {"requests": reconnect_polls, "seconds": reconnect_duration})
        page.locator("#control-connect").click()

        pause(True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.wait_for_timeout(100)
        check("mobile authoring remains within viewport",
              page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))
        page.screenshot(path=str(args.out / "mobile-instrument.png"), full_page=True)
        report["artifacts"].append("mobile-instrument.png")
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.locator("#input-demo").select_option("synthetic")
        pause(False)
        page.wait_for_timeout(500)
        with page.expect_download() as captured:
            page.locator("#capture").click()
        png = args.out / "actual-canvas.png"
        captured.value.save_as(str(png))
        check("actual canvas PNG capture produces a real image",
              png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n") and png.stat().st_size > 1000)
        report["artifacts"].append(png.name)
        if args.skip_video:
            report["video"] = {"status": "explicitly skipped"}
        elif page.locator("#record").is_enabled():
            with page.expect_download(timeout=20_000) as captured:
                page.locator("#record").click()
            video = args.out / "actual-canvas.webm"
            captured.value.save_as(str(video))
            check("actual animated canvas recording produces video",
                  video.stat().st_size > 2000 and video.read_bytes()[:4] == b"\x1aE\xdf\xa3")
            report["video"] = {"status": "captured", "bytes": video.stat().st_size,
                               "requested_seconds": 8, "audio": False}
            report["artifacts"].append(video.name)
        else:
            report["video"] = {"status": "browser reports capture unsupported"}

        # Observe submitted software frames from the running application. The
        # rAF observer does not estimate a physical monitor's presentation rate.
        # A requested rate is a cap; coarse browser scheduling may submit less.
        report["pacing"] = []
        for requested_rate in (24, 40):
            page.locator("#fps").select_option(str(requested_rate))
            page.wait_for_timeout(150)
            pacing = page.evaluate("""(duration) => new Promise(resolve => {
                const api=window.plasmaReactive, initial=api.snapshot();
                const start=performance.now(), submissions=[], rafIntervals=[];
                let previousTime=initial.time, previousRaf=null;
                const summary=values=>{
                    if(!values.length)return null;
                    const sorted=[...values].sort((a,b)=>a-b);
                    const quantile=p=>sorted[Math.ceil((sorted.length-1)*p)];
                    return {count:values.length,min:sorted[0],median:quantile(.5),
                            p95:quantile(.95),max:sorted.at(-1)};
                };
                function observe(now){
                    const state=api.snapshot();
                    if(previousRaf!==null)rafIntervals.push(now-previousRaf);
                    previousRaf=now;
                    if(state.time!==previousTime){
                        submissions.push(now);previousTime=state.time;
                    }
                    if(now-start<duration){requestAnimationFrame(observe);return;}
                    const elapsed=now-start, intervals=submissions.slice(1)
                        .map((value,index)=>value-submissions[index]);
                    resolve({requested_cap:Number(document.getElementById('fps').value),
                        observed_seconds:elapsed/1000,submissions:submissions.length,
                        observed_submissions_per_second:submissions.length*1000/elapsed,
                        submission_interval_ms:summary(intervals),
                        observer_raf_interval_ms:summary(rafIntervals),
                        evolution_seconds:state.time-initial.time,
                        render_average_ms:state.renderAverage,
                        scene:state.name,cols:state.cols,rows:state.rows,
                        method:'rAF observation of logical time changes; software submission only'});
                }
                requestAnimationFrame(observe);
            })""", 2100)
            report["pacing"].append(pacing)
            check("animation remains live within the " + str(requested_rate) + " submissions/s cap",
                  pacing["submissions"] >= 4
                  and pacing["submissions"] <= math.ceil(pacing["observed_seconds"] * requested_rate) + 3,
                  pacing)
            interval = 1000 / requested_rate
            steady_headroom = (
                pacing["observer_raf_interval_ms"]["max"] < interval * .8
                and pacing["render_average_ms"] < interval * .3)
            pacing["steady_callback_headroom"] = steady_headroom
            if steady_headroom:
                check("phase-preserving pacing reaches " + str(requested_rate)
                      + " submissions/s when callbacks and rendering have headroom",
                      pacing["submissions"] >= math.floor(
                          pacing["observed_seconds"] * requested_rate) - 2,
                      pacing)
        page.locator("#fps").select_option("30")

        # The canvas's intrinsic size is only the cell raster (480x320 at the
        # default grid). Fullscreen must fit the viewport while preserving that
        # raster's aspect ratio rather than leaving it at intrinsic pixel size.
        if page.evaluate("document.fullscreenEnabled"):
            page.locator("#fullscreen").click()
            page.wait_for_function("document.fullscreenElement === document.getElementById('stage')")
            fullscreen = page.evaluate("""() => {
                const stage=document.getElementById('stage'),canvas=stage.querySelector('canvas');
                const rect=element=>{
                    const {x,y,width,height}=element.getBoundingClientRect();
                    return {x,y,width,height};
                };
                return {status:'entered',viewport:{width:innerWidth,height:innerHeight},
                        stage:rect(stage),canvas:rect(canvas),
                        intrinsic:{width:canvas.width,height:canvas.height},
                        object_fit:getComputedStyle(canvas).objectFit};
            }""")
            report["fullscreen"] = fullscreen
            page.screenshot(path=str(args.out / "fullscreen-instrument.png"))
            report["artifacts"].append("fullscreen-instrument.png")
            check("fullscreen canvas fills available viewport with aspect-preserving fitting",
                  abs(fullscreen["canvas"]["width"] - fullscreen["viewport"]["width"]) <= 1
                  and abs(fullscreen["canvas"]["height"] - fullscreen["viewport"]["height"]) <= 1
                  and fullscreen["object_fit"] == "contain"
                  and fullscreen["intrinsic"]["width"] == snapshot()["cols"] * 4
                  and fullscreen["intrinsic"]["height"] == snapshot()["rows"] * 8,
                  fullscreen)
            page.evaluate("document.exitFullscreen()")
            page.wait_for_function("document.fullscreenElement === null")
            check("fullscreen exit restores authoring controls", page.locator("#pause").is_visible())
        else:
            report["fullscreen"] = {"status": "browser reports fullscreen unsupported"}
        check("no uncaught browser errors", not report["page_errors"], report["page_errors"])
        check("no rendering errors after adversarial authoring", snapshot()["errorCount"] == 0)
        report["final_snapshot"] = snapshot()

        bootstrap_page = context.new_page()
        bootstrap_page.on("pageerror", lambda error: report["page_errors"].append(str(error)))
        bootstrap_page.goto(server.url + "/?scene=4&demo=synthetic",
                            wait_until="networkidle")
        bootstrap_page.wait_for_function("window.plasmaReactive?.snapshot().ready && window.plasmaReactive.snapshot().demoMode === 'synthetic'")
        bootstrap_state = bootstrap_page.evaluate("window.plasmaReactive.snapshot()")
        check("bare-origin redirect loads assets and preserves explicit scene alongside synthetic demo",
              bootstrap_page.url == server.url + "/instrument-web/reactive.html?scene=4&demo=synthetic"
              and bootstrap_state["scene"] == 4 and bootstrap_state["name"] == original["scenes"][4]["name"]
              and bootstrap_page.locator("#scene-select").input_value() == "4"
              and bootstrap_page.locator("#input-demo").input_value() == "synthetic")
        bootstrap_page.goto(server.url + "/instrument-web/reactive.html?scene=999", wait_until="networkidle")
        bootstrap_page.wait_for_function("window.plasmaReactive?.snapshot().ready === true")
        check("invalid startup scene is refused visibly and motion is paused",
              bootstrap_page.evaluate("window.plasmaReactive.snapshot().paused")
              and "error" in (bootstrap_page.locator("#status").get_attribute("class") or "")
              and "Startup scene" in bootstrap_page.locator("#status").inner_text())
        bootstrap_page.close()
        custom_catalogue = copy.deepcopy(original)
        custom_catalogue["scenes"] = custom_catalogue["scenes"][2:4]
        custom_catalogue["scenes"][1]["name"] = "Custom catalogue proof"
        custom_server = stack.enter_context(ControlServer(
            port=0, token=token, control_enabled=False, static_root=ROOT,
            catalogue=custom_catalogue))
        custom_page = context.new_page()
        custom_page.on("pageerror", lambda error: report["page_errors"].append(str(error)))
        custom_page.goto(custom_server.url + "/instrument-web/reactive.html?scene=1&demo=none",
                         wait_until="networkidle")
        custom_page.wait_for_function("window.plasmaReactive?.snapshot().ready && window.plasmaReactive.snapshot().scene === 1")
        custom_state = custom_page.evaluate("window.plasmaReactive.snapshot()")
        check("server-provided custom catalogue is the rendered authoring document",
              custom_page.locator("#compositions button").count() == 2
              and custom_state["name"] == "Custom catalogue proof"
              and custom_state["demoMode"] == "off")
        custom_page.close()
        check("bootstrap and custom catalogue introduce no browser errors",
              not report["page_errors"], report["page_errors"])

        reduced_context = browser.new_context(viewport={"width": 1200, "height": 800},
                                              reduced_motion="reduce")
        reduced_page = reduced_context.new_page()
        reduced_page.goto(server.url + "/instrument-web/reactive.html", wait_until="networkidle")
        reduced_page.wait_for_function("window.plasmaReactive?.snapshot().ready === true")
        check("reduced-motion preference starts paused",
              reduced_page.evaluate("window.plasmaReactive.snapshot().paused"))
        reduced_context.close()
        context.close()
        browser.close()
        report["result"] = "pass"
    except Exception as exc:
        report["result"] = "fail"
        report["error"] = str(exc)
        report["traceback"] = traceback.format_exc()
        if page is not None:
            try:
                page.screenshot(path=str(args.out / "failure.png"), full_page=True, timeout=3000)
                report["artifacts"].append("failure.png")
            except Exception:
                pass
    finally:
        stack.close()
        (args.out / "browser-report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"browser": args.browser, "result": report["result"],
                      "passed": sum(check["passed"] for check in report["checks"]),
                      "checks": len(report["checks"]), "report": str(args.out / "browser-report.json")}))
    return 0 if report["result"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

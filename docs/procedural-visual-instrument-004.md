# PROCEDURAL-VISUAL-INSTRUMENT-004 — experimental evaluator

Draft/HOLD; no mainline admission requested.

## Provenance and entry points

Native main was frozen at 10afd8bbbc1ae8996eb58021ea983af5601d3efa.
The original plasma.py, plasma_config_gen.py, examples, documentation and LICENSE are unchanged.
Browser PR 1 merged into web-v0.1a (dfad2ddbdaa62438194a771ad4086ed1c2cfbff0).
Browser PR 2 merged into feat/web-lut-spatial-winamp-modern (2395f07d8f12b4a0c33752b75385931f26603a0b), not native main.
Every blob from that cumulative donor is preserved under browser-legacy/; the historical workflow is inert in that directory. The historical Pyodide browser path still uses its paired Python sources and network CDN, as before.

From the checkout root, in Windows Terminal:

    py -m venv .venv
    .venv\Scripts\python -m pip install -r requirements-instrument.txt
    .venv\Scripts\python plasma_instrument.py --list
    .venv\Scripts\python plasma_instrument.py --scene 0 --fps 60

Original renderer: python plasma.py
Opt-in vectorized legacy renderer: python plasma_instrument.py --legacy
The latter retains all original config watching, keyboard ownership, modifier scaling, INI and ten LUT banks.
The optimized path is a candidate: matched byte comparisons are required; no universal exactness claim.

Experimental native controls: [ / ] previous/next scene, +/- speed, comma/period modulation depth, space pause, q quit. A scene change uses an 800 ms RGB crossfade; repeated switches during a morph may jump. Escape sequences, resize and Windows terminal interaction require owner validation.

Browser: run from root:

    python -m http.server 8765 --bind 127.0.0.1

Open http://127.0.0.1:8765/instrument-web/ for the new standalone JavaScript evaluator, or http://127.0.0.1:8765/browser-legacy/web/ for the preserved historical interface. This is only a static loopback server; no control receiver or remote-control capability.
The new browser uses a separate Canvas cell preview, not the original spatial editor. JSON import/export offers bounded field and palette authoring; spatial selection and UI colourway editing remain in the preserved donor.

## Field contract

instrument-v1.json defines 16 compositions, 20 palettes, up to four layers per scene, and a validated versioned representation. Palette lists contain 2–256 RGB hex anchors; exact 256-entry imports are retained without resampling. Field colour lookup uses cyclic linear interpolation. Layer frequency, angle, phase, warp, symmetry, colour-cycle, LFO depth/rate, weight and coupling are bounded. Analytic cellular boundaries are not Voronoi noise. Fractal-like fields are finite harmonic sums. Inter-layer coupling is stateless spatial phase modulation, not temporal feedback.

NumPy uses bounded viewport coordinates, cached radial coefficients on the legacy route, separable horizontal/vertical evaluation and a scalar re-evaluation near palette index boundaries. Full ANSI truecolour frames use adjacent-run compression, synchronized update, and bounded colour sequence caching. No C++ path or differential terminal output is included.

## Qualification

    python -m unittest -v test_plasma_config_gen.py test_plasma_instrument.py
    python qualify_instrument.py --out instrument-evidence --frames 90

Node is required for cross-runtime tests. The suite specifies 120 matched legacy frames (ten slots, three viewports, four times), exact 256-entry historical LUT round trips, deterministic animation, bounds refusal, morph endpoint tests and 48 JavaScript/Python comparison frames with a one-channel-value tolerance. The benchmark measures full software frame computation, serialization and null-sink writes, not physical presentation. It writes per-cohort medians/p99s and 16 genuine 24-frame PPM sequences.

Executed embedded JS checks are recorded in docs/instrument-js-execution.json. This is not a live Firefox test. Native numerical qualification, actual Windows Terminal rendering, extended sustained operation, the original browser UI and package extraction require independent evidence before admission. No physical display FPS claim, native C++ claim, network modulation interface, temporal feedback, or completed spatial-editor convergence is made.

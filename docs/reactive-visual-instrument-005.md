# PLASMATERM — REACTIVE-VISUAL-INSTRUMENT-RENAISSANCE-005

**Experimental / Draft / HOLD.** This is a cumulative successor to PR #3, pinned at
ba43389519a73d69a158d6dcc02eb921485ab232. It adds a separate reactive instrument.
The original native renderer, original configuration generator, v1 evaluator and
preserved browser LUT editor retain their original entry points and source bytes.

The product is a keyboard-first visual instrument with 24 authored compositions,
four-layer field synthesis, deterministic modulation, genuine temporal state,
bounded incremental ANSI output and an independent browser authoring surface.

## Start with the evaluator

The Windows artifact contains a portable folder, source archive, source identity,
per-file checksums and software smoke results. Extract the complete archive before
running **000-START.cmd**. It offers the terminal instrument, browser instrument,
original native renderer, a synthetic reactive demonstration and an explicitly
selected own-process CPU demonstration.
The sixth menu entry explicitly enables the browser's authenticated loopback
receiver; ordinary browser launch leaves that receiver disabled.

The reactive and legacy executables include their Python runtimes. Keep their
adjacent internal directories intact. The new browser evaluator is served from
IPv4 loopback and needs no CDN. Its console remains open while serving; Ctrl+C
stops the server. The preserved original browser authoring path retains its
historical Pyodide/CDN dependency.

**001-TERMINAL.cmd** opens the instrument with its help/status rows visible.
The default uses fixed xterm colours 16–255 to reduce output traffic. Press C to
cycle colour modes. Truecolour remains available, including exact 256-level RGB.
**002-BROWSER.cmd** opens the new browser interface on an automatically selected
local port. **003-ORIGINAL-LEGACY.cmd** runs the unchanged original native program.
**006-BROWSER-CONTROL.cmd** opens Spectral Relay with control enabled. Its console
shows the selected origin and per-run token for an explicitly chosen sender.

The portable evaluator is a test candidate. Windows CI executes the frozen
binary and re-extracted archive, including keyboard input through Windows ConPTY,
but does not certify physical Windows Terminal
presentation, owner display throughput or subjective motion comfort.

## Run from source

From the checkout root:

~~~powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements-reactive.txt
.venv\Scripts\python plasma_reactive.py --list
.venv\Scripts\python plasma_reactive.py --scene 0 --hud
~~~

On Linux/macOS, replace the executable prefix with the Python environment you use.
The original commands remain available:

~~~text
python plasma.py
python plasma_instrument.py --legacy
python plasma_instrument.py --scene 0
~~~

The first two native legacy entry points retain the original INI watcher, keyboard
modifiers, ten preset slots and exact 256-entry LUT handling. The reactive path
does not repurpose or silently rewrite plasma.conf.

Start the browser evaluator:

~~~text
python plasma_reactive.py --web --open --port 0
~~~

Or serve the checkout with an ordinary static loopback server and open
/instrument-web/reactive.html. A static-only server cannot receive control
packets. The original v1 browser entry is /instrument-web/index.html; the original
spatial LUT/colourway editor is /browser-legacy/web/.

## Native performance controls

| Key | Action |
|---|---|
| [ / ] | Previous / next composition; interrupted transitions start from the displayed frame |
| Space | Pause / resume transport |
| + / - | Adjust transport speed |
| , / . | Adjust intrinsic modulation depth |
| Tab | Select the next layer |
| J / K | Select an editable field parameter |
| U / I | Decrease / increase that parameter |
| R | Reset state and transport |
| H or ? | Show / hide keyboard help and status |
| A | Toggle a 45-second composition tour |
| C | Cycle fixed xterm256, theme-dependent ANSI16 and truecolour |
| S | Save the complete document to the explicitly configured save destination |
| Q / Ctrl+C | Exit and restore terminal modes |

The default save destination is reactive-session.json. Use --save-to for another
path; saving happens only on S. The JSON document stores resolved base values,
palettes, seeds and modulation routes. Runtime feedback buffers and the current
playhead are intentionally not a saved-session snapshot.

The CLI uses zero-based scene indices: --scene 19 selects Spectral Relay, while
--scene 21 selects Machine Garden. The gallery labels compositions 01–24.

Useful quality and traffic choices:

~~~text
python plasma_reactive.py --colour ansi256 --fps 40 --cols 160 --rows 60
python plasma_reactive.py --colour truecolor --levels 256 --threshold 0
python plasma_reactive.py --colour truecolor --levels 64 --threshold 2
python plasma_reactive.py --colour ansi256 --bandwidth 256 --cols 120 --rows 40
~~~

The byte ceiling applies to field packets. Optional HUD and terminal lifecycle
control bytes are outside that ceiling. The HUD is cached and rate-limited.
An enabled budget must allow at least 64 bytes per submission (2.5 KiB/s at
40 submissions per second); a smaller request is rejected rather than exceeded.
Budgeted output retains actual emitted screen state and rotates pending work;
it does not build an unbounded queue. A strict small budget can leave cells behind
the current simulation, so it is an explicit quality tradeoff. No byte saving is
labelled a matched-quality speedup when colour precision or screen age differs.

Truecolour levels and the change threshold are explicit approximation controls.
An unchanged frame emits no field bytes. Exact-delta mode and full truecolour
serialization represent the same RGB when no budget is applied. ANSI16 colours
depend on the terminal theme; its browser preview uses a stated reference theme.

## Browser authoring

The new browser interface has a live viewport, composition browser, layer
controls, palette anchors, source and route editors, signal meters, transport and
presentation controls. It preserves the previous browser authoring surface as a
separate linked entry point.

Import/export accepts the original v1 field document or the new v2 document.
All admission occurs before replacing a working document. A 256-entry imported
palette is preserved exactly. JSON input is bounded to one million UTF-8 bytes;
duplicate object members, unknown schema keys, invalid targets and non-finite
numbers are rejected at the shared document boundary.

The browser supports PNG snapshots and a canvas recording targeting eight seconds
when MediaRecorder/WebM is supported. These are captures of the running canvas,
not generated illustrations. The supplied gallery is rendered independently by
the native engine from a documented reset/pre-roll history.
The browser requests recording to stop after eight seconds; scheduling and
encoder flushing can change the decoded duration, which the evidence reports.

Reduced-motion preference starts playback paused. Keyboard shortcuts do not take
over active text/number controls. Resolution and submission-rate controls remain
visible. Browser timing is labelled as rendering/submission work, not a measured
physical display rate.

See [rendering and authoring](reactive-rendering-and-authoring.md) for detailed
controls, quantization assumptions, transition behavior and browser qualification.

## The 24 authored compositions

These are deliberate field arrangements, not random seed or palette substitutions.
Each has editable layers, a seed, a palette arrangement and an explicit modulation
score. The source score book is tools/reactive-scores.json; the expanded portable
document is instrument-v2.json.

| # | Composition | Structure and behavior |
|---|---|---|
| 01 | Aurora Loom | Interacting wave curtains, fine silk and an advected undertow |
| 02 | Tidal Glass | Persistent currents beneath luminous caustic ridges |
| 03 | Ember Weather | Fine retained streaks, angled ember bands and dark cellular gaps |
| 04 | Noctilucent Silk | Sparse fibres crossing a broad indigo field |
| 05 | Copper Estuary | Green tidal channels and copper contours |
| 06 | Moonlit Isobars | Quiet contour bands and overlapping wavefronts |
| 07 | Cathedral Fold | Recursive arches, fivefold petals and harmonic tracery |
| 08 | Prismatic Engine | Faceted interference planes, ribs and a recursive aperture |
| 09 | Clockwork Petals | Sevenfold warm petals around a driven membrane |
| 10 | Topographic Echo | Nested contour shelves and thin luminous highlights |
| 11 | Phase Origami | Folded ribbons, finite recursion and translucent striations |
| 12 | Obsidian Lattice | Mineral cells, silver nodes and narrow bridges |
| 13 | Cyan Mycelium | Seeded reaction colonies and turquoise filaments |
| 14 | Porcelain Bloom | Pale cellular blooms inside rounded interference lobes |
| 15 | Ink Confluence | Dark interacting currents with retained afterimages |
| 16 | Vortex Archive | Violet spiral history and folded golden accents |
| 17 | Sonorous Membrane | Damped standing-wave lobes in blue metal and pearl |
| 18 | Rift Current | Long red currents, nested seams and bright fissures |
| 19 | Pulse Observatory | An explicit synthetic ADSR envelope drives a membrane |
| 20 | Spectral Relay | Energy, kick and tilt channels control warp, bloom and angle |
| 21 | Recorded Weather | A labelled 24-second authored score steers cloud fronts |
| 22 | Machine Garden | Seeded growth with an optional own-process CPU input |
| 23 | Night Transit | Dark lateral feedback bands and slow arrival/departure light |
| 24 | Afterimage Atlas | Distributed harmonic ridges, retained currents, reaction and fine filaments |

Rebuild or check the score book:

~~~text
python tools/build_reactive_catalogue.py
python tools/build_reactive_catalogue.py --check
~~~

Reaction and membrane compositions evolve after reset. A first isolated frame at
a late timestamp is a warm start; it is not equivalent to a replay from time zero.
Use the offline replay command or supplied gallery for reproducible histories.

## Reactive demonstrations and future DashMinimix interface

No other repository is modified. The receiver contract is documented independently
so a future DashMinimix adapter can send normalized channels without depending on
PlasmaTerm's internal fields or UI.

Direct, explicitly synthetic playback:

~~~text
python plasma_reactive.py --scene 19 --demo synthetic --hud
python plasma_reactive.py --scene 19 --demo recorded --hud
~~~

The recorded demonstration is labelled synthetic data. Recorded Weather also
contains an authored timeline; it is not a historical weather measurement.

Explicitly selected local telemetry:

~~~text
python plasma_reactive.py --scene 21 --demo self-cpu --hud
~~~

Only this renderer process's CPU-time delta is sampled. No other process, network
interface, file contents, device telemetry or personal account is inspected.
The separate sender tool can explicitly sample its own process instead and record
those observations for later replay.

To enable the browser and receiver together:

~~~text
python plasma_reactive.py --web --open --control --port 8765
~~~

The console prints an ephemeral token. Enter it in the browser's explicit
connection control, and pass it to the demonstration sender through its prompt or
the PLASMATERM_CONTROL_TOKEN environment variable. Tokens are never put into URLs
or exported composition documents.

~~~text
python tools/reactive_signal_demo.py --mode synthetic --url http://127.0.0.1:8765
python tools/reactive_signal_demo.py --mode recorded --url http://127.0.0.1:8765
python tools/reactive_signal_demo.py --mode self-cpu --seconds 12 --record-to own-cpu.json
python tools/reactive_signal_demo.py --mode recorded --recording own-cpu.json
~~~

For native receiving, use --control with --token-file so the token is available
before entering the alternate screen. There is no remote-host bind option.
Control reception is disabled by default, even when static browser serving is
enabled.

The v1 wire packet has version, increasing sequence and a complete channels
snapshot. Channels range from -1 to +1. The receiver permits at most 16 channels,
8,192 bytes and 60 accepted packets per second. It retains one snapshot, expires
it after two seconds and applies each scene's declared fallback through route
smoothing. Packets cannot select paths, execute code, switch presets or mutate
saved configuration.

See [the complete interface](reactive-control-v1.md) for endpoints, admission,
ordering, origin/host checks, timeout behavior, examples and recording limits.

The self-contained [future adapter example](../examples/dashminimix-control-v1.py)
imports no PlasmaTerm or DashMinimix modules. It maps explicit mixer envelopes to
normalized channels, resumes the receiver's sequence, checks acknowledgements
and sends at 20 Hz without accumulating a backlog. Its executable demonstration
uses synthetic stand-ins:

~~~text
python plasma_reactive.py --web --open --scene 19 --control
python examples/dashminimix-control-v1.py --origin http://127.0.0.1:8765
~~~

Keep the receiver console running and enter its token in the sender's masked
prompt and the browser's explicit connection control. The server console keeps
the token visible; native receiving should use the documented --token-file flow.

The input qualifier separates real acquisition from reproducible graphics:

~~~text
python tools/qualify_reactive_inputs.py capture --out input-evidence/captures --include-self-cpu
python tools/qualify_reactive_inputs.py render --capture-dir input-evidence/captures --out input-evidence/replays
~~~

The first command explicitly opens the receiver and sends synthetic channels,
replays the resulting actual recording, then samples only its sender process's
CPU time. Omit --include-self-cpu for the two synthetic cases. Captures include
authenticated HTTP status snapshots through signal expiry, channel data and
source hashes; tokens are excluded. The second command renders those exact
snapshot times against an otherwise identical scene using declared fallbacks.
Paired GIF/MP4 previews, CSV/JSON traces and resolved parameter values distinguish
accepted input, visual response, expiry and retained temporal history. The
20 Hz preview normalizes capture jitter; the trace preserves actual timestamps.

## Deterministic fields and bounded work

V2 adds interference and finite recursive analytic fields plus four genuinely
stateful families: flow, feedback, reaction and membrane. It retains all ten v1
analytic field types. Fields use up to four composited layers.

Temporal simulation is fixed at 60 Hz, with at most eight solver steps per layer
per render call, lattices capped at 128×64 and a bounded eight-slot state cache.
Presentation is capped at 400×200 cells. A late frame never creates an unbounded
catch-up queue; skipped work is counted. Fractional readout interpolation smooths
slow transport with one simulation tick of presentation lag.

Rate, palette-cycle and intrinsic LFO clocks are integrated. Editing an oscillator
at a late transport time does not multiply its new rate by the entire elapsed
epoch. Backward seek/reset, resize, structural edits and cache eviction have
explicit deterministic policies; see [field contracts](reactive-fields.md).

The reaction system is a controlled Gray–Scott-inspired visual model. It is not
a claim about physical plasma or calibrated chemical behavior. Fixed-parameter
cadence parity is tested separately from modulation histories: changing the
frequency of external control snapshots can legitimately change a sampled,
smoothed modulation trajectory.

## Reproduce qualification and animated outputs

~~~text
python -m unittest discover -v
node instrument-web/test-reactive-fields.mjs
node instrument-web/test-reactive-modulation.mjs
node instrument-web/test-reactive-presentation.mjs
node instrument-web/test-reactive-catalogue.mjs
python tools/qualify_terminal_session.py --out reactive-evidence/terminal
python qualify_reactive.py --out reactive-evidence --frames 120 --animations
python tools/build_evaluator.py --out reactive-delivery
~~~

For a source-matched Windows build, use a Windows Python 3.12 environment:

~~~text
python -m pip install -r requirements-reactive-build.txt
python tools/build_evaluator.py --windows --out reactive-delivery
~~~

Actual browser qualification uses Playwright and its installed Chromium/Firefox:

~~~text
python -m pip install playwright==1.56.0
python -m playwright install chromium firefox
python tools/qualify_reactive_browser.py --browser chromium --out browser-evidence/chromium
python tools/qualify_reactive_browser.py --browser firefox --out browser-evidence/firefox
~~~

The workflow checks out the PR head itself, records the Git commit/tree and
individual runtime SHA-256 hashes, verifies preserved source custody, executes
cross-runtime histories and packages source alongside binaries. It also executes
the extracted Windows archive from a path containing spaces. Pseudoterminal
sessions exercise pause/resume, an ordered composition/edit/save input batch,
resize, colour changes, quit and Ctrl+C restoration. The source session uses a
POSIX PTY on Linux and ConPTY on Windows; the extracted Windows executable is
tested again through ConPTY. The frozen server is also queried for seventeen
byte-exact browser/legacy assets, its catalogue, canonical redirect and an
authenticated control exchange; the same checks run after extraction.
This verifies actual interactive process IO without
claiming to measure physical screen presentation.

The benchmark compares full truecolour, exact delta, approximate truecolour,
fixed xterm256 and a capped-output mode using the same incoming RGB histories.
It records field/serialization median, p99 and maximum times, bytes, pending cells,
screen error, idle traffic and solver statistics. Physical terminal output,
GPU/display compositing and owner hardware are outside that software measurement.

The animation artifact contains 24 actual GIF sequences and stills, a contact
sheet, a simultaneous animated atlas and an MP4. CI installs ffmpeg explicitly;
local gallery export includes MP4 when that encoder is available. Each
sequence records its source identity, seed/document, 12-second pre-roll, 8-second
capture, 15 Hz output rate and RGB digest. The captured excerpts repeat in GIF
playback; they are not promised to form seamless mathematical loops.
GIF timestamps use cumulative centisecond rounding so the encoded excerpt lasts
eight seconds. A stable per-clip palette avoids independently quantizing each
frame. Export spools native RGB to bounded temporary files and encodes one frame
at a time; it does not retain all 24 movies in memory. Encoded dimensions, frame
counts and durations are checked after writing.

## Admission and owner evaluation

Keep this candidate Draft/HOLD until the owner has evaluated the extracted
Windows/browser package. The checks to resolve on the actual target are continuous
motion at comfortable settings, terminal bandwidth and responsiveness, resize and
focus behavior, keyboard authoring, palette fidelity, disconnect fallback and
the original native/LUT workflows.

CI and local evidence are reported with their actual scope. A successful
headless/frozen-binary test is not described as Windows Terminal presentation.
A browser module test is not described as a browser UI test. Failed or unexecuted
gates remain visible in the workflow and delivery report.

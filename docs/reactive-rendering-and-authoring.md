# Reactive rendering and authoring

This guide covers the opt-in reactive instrument. The original `plasma.py`, its
INI configuration, the v1 evaluator, and the original browser LUT/colourway
studio remain separate entry points. A field-document import does not edit an
INI file or overwrite the original browser's authoring state.

## Choosing a terminal presentation

For a useful starting point at modest terminal bandwidth:

```console
python plasma_reactive.py --cols 120 --rows 40 --colour ansi256 --fps 40 --hud
```

The target rate describes software submissions. The terminal, its font, the
viewport, and the host determine physical presentation. Use the headless report
and the evaluator's visible behavior together when comparing configurations.

| Mode | Colour contract | Practical tradeoff |
| --- | --- | --- |
| `ansi256` | Nearest colour among fixed xterm indices **16–255** | Shorter escape sequences and fewer small colour changes; useful for continuous terminal motion. |
| `truecolor` | Quantised RGB, with `--levels 2..256` per channel | Finer gradients, with more changed cells and longer colour sequences. |
| `ansi16` | Conventional sixteen-colour reference palette | Small output; the terminal's theme can redefine these colours. |

The browser's corresponding cell preview uses the same quantisation. ANSI256
deliberately excludes theme-dependent entries 0–15. Its nearest-colour search
compares the exact nearest RGB-cube entry against the nearest grey-ramp entry.
The implementation does not add temporal dithering, so steady input stays
steady. Exact RGB rendering is available with `--colour truecolor --levels 256
--threshold 0`; a 256-entry source LUT is still retained exactly in every mode.

The terminal encoder keeps the colours it actually emitted. It visits changed
cells, compresses same-colour runs, and uses explicit cursor positions without
newlines that could scroll the last row. An unchanged image produces no frame
packet. The optional threshold compares a candidate with the last emitted
colour, so a sequence of tiny changes accumulates until it becomes visible;
the cache does not drift with skipped requests.

An optional `--bandwidth` setting bounds render-packet bytes per frame. Pending
cells rotate through the viewport and remain pending until emitted. A static
target therefore converges across packets even when its first full redraw does
not fit. A moving target can outrun the selected budget: reducing the grid,
choosing ANSI256, or increasing the budget improves freshness. The optional HUD
and terminal setup/teardown are separate output. A byte limit is not a promised
display frame rate.

## Browser performance and composition

```console
python plasma_reactive.py --web --open
```

The evaluator serves its own local assets and opens the reactive instrument.
The composition rail contains the complete catalogue. Previous/next controls
crossfade from the currently displayed image, so selecting a third scene during
a transition begins from the actual intermediate image. The stage preserves
the terminal cell aspect ratio. PNG and WebM captures contain that aspect ratio,
rather than a vertically compressed cell buffer.

The **Presentation** section exposes cell-grid size, submission cap, colour mode,
channel levels, render budget, and optional adaptive resolution. Adaptation is
off initially. When explicitly enabled it reduces the cell grid after sustained
over-budget rendering and cautiously restores detail when there is room. The
readout identifies an adapted grid. Hidden tabs suspend animation; the operating
system's reduced-motion preference starts the instrument paused.

Submission deadlines retain their phase across browser animation callbacks, so
24 and 40 submissions per second do not silently round down to 20 and 30 on a
60 Hz callback schedule. Each callback can submit at most one frame; missed
deadlines are skipped with constant work. Evolution integrates elapsed time
independently of the selected cap. Browser scheduling and rendering cost can
still reduce the measured submission rate, which is shown separately from render
time and does not measure a physical display.

**Fields** edits the selected layer's synthesis kind, palette, blend operator,
frequency, motion, warp, angle, phase, coupling and internal modulation. Temporal
fields expose their memory, flow, diffusion, feed, kill and excitation settings.
Edits pass through the same field bounds as imported documents. Up to four layers
can be combined. Removing a layer with active routes or parameter references
requires removing those links first, preventing accidental retargeting.

Palette-anchor editing accepts two to 256 hexadecimal RGB entries. A full
256-entry LUT is not resampled. The header's **Original LUT studio** link opens
the preserved original spatial LUT and colourway interface.

## Modulation and deliberate input

**Signals** contains source controls and routes. The strict limits are sixteen
sources and thirty-two routes. LFOs, envelopes, editable recorded curves, external
channels and the catalogue's parameter relationships share one versioned model.
A route chooses a source, layer, target parameter, amount, offset and follow time.
The signal monitor shows current values and a bounded recent history. Base layer
values stay in the document rather than being overwritten by the evaluated
modulation.

The **Input** selector has three explicit choices:

- **Off:** external sources use their declared fallback values.
- **Synthetic demo:** selects Spectral Relay and drives energy, a synthetic
  90-BPM kick envelope, and tilt with reproducible functions.
- **Recorded demo:** plays a labelled twelve-second capture of those synthetic
  signals, then holds its final value. Reset restarts playback.

Neither demonstration records microphones, listens to an audio device, or reads
host telemetry. The separately documented self-process CPU demonstration is an
explicit CLI choice. See [the control protocol](reactive-control-v1.md) for its
input contract and the future DashMinimix integration boundary.

Live input requires launching with control explicitly enabled, opening the
**Loopback input** section, and pasting the printed bearer token. The browser
polls only its own loopback origin, has one request in flight, and never persists
the token in a URL, local storage or session storage. A connection generation
fences late callbacks after disconnect/reconnect. Expired signals show **Stale**
and use declared fallbacks; disconnect stops polling. No other repository is
needed for this interface.

## Keyboard, documents and captures

| Browser key | Action |
| --- | --- |
| `Space` | Pause/resume motion |
| `[` / `]` | Previous/next composition |
| `0–9` | First ten compositions |
| `+` / `-` | Speed |
| `,` / `.` | Modulation depth |
| `R` | Reset deterministic evolution |
| `S` | Export editable JSON |
| `F` | Fullscreen stage |
| `?` | Keyboard help |

Shortcuts do not intercept typing in inputs, text areas or selections. The native
instrument's HUD documents its own layer/parameter editing keys; the original
native renderer retains its historical key bindings.

**Document** exports the complete catalogue, palette data and modulation. JSON
imports and edits are validated before replacing the active document. Invalid
or oversized imports leave the current document usable. A v1 document imports
and exports with its original values. Choosing a new reactive field or adding
reactive modulation explicitly upgrades that imported document to v2 with
metadata and an initially empty modulation model.

**Save PNG** captures the actual canvas. **Record ≈8 s** captures only that canvas,
without audio, when the browser supports MediaRecorder. An eight-second timer
requests the stop; browser scheduling and encoder flushing can make the encoded
duration differ. A 16 MB chunk threshold also requests a stop. Recording stops
when the page is hidden and can be stopped early. Keep the JSON export alongside
a capture for reproducibility.

## Reproducing qualification

```console
python -m unittest -v test_reactive_terminal.py
node instrument-web/test-reactive-presentation.mjs
python tools/qualify_reactive_browser.py --browser chromium --out browser-evidence/chromium
python tools/qualify_reactive_browser.py --browser firefox --out browser-evidence/firefox
```

The terminal tests replay ANSI into an independent screen model. They cover full
and incremental frames, exact cursor semantics, resize/invalidation, strict byte
caps, eventual static convergence, round-robin progress under moving targets,
accumulated threshold behavior, fixed-palette nearest colour and Python/JS colour
byte parity. Presentation tests cover quantisation, morph endpoints, interrupted
transition continuity and cell resampling.

The real-browser qualifier uses the actual loopback control server. It exercises
all compositions, pause/reset, keyboard interaction, live edits, v1 round trips,
invalid imports, source/route authoring, interrupted transitions, resizing,
explicit synthetic/recorded input, token connection, expiry, rapid reconnect,
mobile layout, reduced motion, PNG and supported WebM capture. Its report records
source hashes, browser version, checks actually executed and any failure. Browser
installation failure or an unavailable capture API is recorded explicitly; it
is not evidence of Windows Terminal presentation.

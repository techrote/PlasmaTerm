# Reactive field engine

The v2 instrument adds six field families and persistent temporal state. The
original Python renderer, v1 field files and historical browser LUT authoring
remain separate and unchanged. Passing a v1 document to the new engine delegates
to the v1 renderer; passing per-frame resolved layers to that v1 route is refused.

## Field families

| Kind | Visual mechanism | Persistent state |
| --- | --- | --- |
| interference | Three moving radial wave sources, with independent phase speeds | None |
| recursive | Four fixed domain-warp octaves, with decreasing amplitude | None |
| flow | Bilinear advection of an injected wave field, with controlled diffusion | Scalar dye field |
| feedback | Advected dye also bends the phase of its own injected field | Scalar feedback field |
| reaction | Seeded, driven two-component reaction/diffusion pattern | Two concentrations |
| membrane | Two moving exciter regions drive a damped wave lattice | Displacement and velocity |

The ten v1 analytic kinds also work in v2 layers. Four blend operators remain
available: mix, add, multiply and mask. Each scene has one to four layers.
A layer's spatial coupling reads the preceding layer; for temporal kinds it
changes the displayed field, not the preceding layer's simulation history.

Interference and recursive fields are continuous functions of time and position.
The recursive family always evaluates four octaves: zoom or frequency edits do
not grow an iteration budget. The reaction and membrane families are artistic
numerical systems; their parameters do not constitute measured material or
physical simulation models.

## Layer and dynamics contracts

A v2 layer retains every required v1 layer key. It may additionally contain a
dynamics object with any subset of the following keys. Omitted values use these
defaults; unknown keys, booleans, non-finite values and out-of-range values are
rejected.

V2 integral values accept finite JSON numbers such as 2.0 when mathematically
integral; booleans are rejected. Seeds are normalized to unsigned 32-bit integer
values before hashing. Names are limited to 64 Unicode codepoints, with lone
surrogates rejected consistently in both runtimes. These admission rules do
not change the preserved v1 validator.

| Dynamics key | Default | Range | Used by |
| --- | ---: | ---: | --- |
| memory | 0.92 | 0 to 0.995 | Flow/feedback retention; membrane damping |
| flow | 0.35 | −2 to 2 | Flow and feedback advection |
| diffusion | 0.16 | 0 to 0.24 | Flow/feedback smoothing; reaction diffusion; membrane propagation |
| feed | 0.036 | 0 to 0.08 | Reaction |
| kill | 0.061 | 0 to 0.09 | Reaction |
| excitation | 0.6 | 0 to 1 | Injection or driving strength in all temporal kinds |

Dynamics values on analytic kinds are retained but have no effect. Field-specific
controls should expose these distinctions to the author. A high memory setting
lengthens a trail or resonance; it does not remove the work limit.

Flow and feedback use a periodic lattice and bilinear backward sampling. The
diffusion update uses the four direct neighbours. At the allowed diffusion
bounds its stencil remains a convex combination before injection. Feedback adds
the previous dye value to the injected wave's phase, producing a temporal
relationship that cannot be reconstructed by evaluating a stateless function
only at the current time.

Reaction uses bounded concentrations A and B, the local term A B squared,
four-neighbour diffusion, feed replenishment of A, and feed-plus-kill removal
of B. B diffuses at half A's rate. The code adds a small explicit synthetic
wave stimulus, clamps the state to [0, 1], and initializes twelve deterministic
seed deposits. This is a reaction-diffusion-inspired visual system, with no
chemical calibration claim.

Membrane stores signed displacement and velocity. Each step adds a bounded
Laplacian propagation term and two smooth moving local exciters to damped
velocity, then integrates displacement. Both stored quantities are bounded.
The display maps displacement through a smooth hyperbolic tangent before
palette lookup.

A fixed restoring force of `-0.002 * displacement` also enters the velocity
update at each 60 Hz step. Velocity damping alone leaves the uniform
displacement mode free to accumulate against the clamp, eventually hiding the
wave structure behind a nearly uniform field. The restoring force brings that
mode back toward rest. It adds no configuration key and does not change the
work, state-size or seek limits. For a periodic-lattice mode with Laplacian
magnitude between 0 and 8, the resulting stiffness lies between 0.002 and 1.922;
this stays below the discrete stability limit `2 * (1 + memory)` throughout the
admitted diffusion and memory ranges. The long-history visual evidence is
recorded separately from this model description.

## Time, continuity and replay

Time is nonnegative, finite transport time in seconds, capped at ten million.
Temporal simulation uses a 60 Hz fixed clock. Each layer advances at most eight
steps per render call. If an input gap requests more work, the engine counts
the omitted steps, advances only the newest eight steps and leaves no backlog.
This preserves a bounded render cost; a skipped trajectory is explicitly not
equivalent to a fully replayed trajectory.

Temporal readout interpolates the previous and current fixed-step fields. This
adds one simulation tick of presentation lag while allowing very slow transport
to change smoothly between solver steps. It does not run speculative future
steps. Palette motion and analytic fields use the current continuous time.

Phase rate, palette cycle speed and LFO frequency have integral clocks. A rate
edit at a late transport time changes the subsequent motion without multiplying
the new rate by the whole elapsed epoch. Clocks integrate linearly between
successive parameter snapshots using a trapezoid rule. At a repeated time they
do not advance. Changing phase or another spatial parameter remains an
intentional direct edit.

With constant parameters and no dropped steps, 30 Hz and 60 Hz render schedules
visit the same fixed simulation states. Time-varying externally sampled
parameters can differ with their sample schedule; a finite sequence of control
snapshots is part of the replay input.

Lifecycle rules:

- The first requested time creates a deterministic warm state at that time.
  Starting at 20 seconds is not a 20-second simulation pre-roll.
- A backward time request restarts that slot and its oscillator clocks.
- Resizing or changing a layer's kind reseeds its temporal state. Oscillator
  integrals continue across those edits.
- Visiting more than eight active layer slots evicts least recently used
  clocks and their associated state. Returning to an evicted slot warm-starts.
- Explicit reset clears state, integral clocks and statistics.
- With unchanged parameters, rendering an identical timestamp twice is
  idempotent.

For reproducible mature reaction colonies, render from zero in increments no
greater than 8/60 seconds, then begin recording. A regular 30 Hz recording
schedule is suitable. Store the seed, document, parameter snapshots, resolution
and sample times with the output.

## Resource limits and diagnostics

Output is bounded to 400 columns by 200 rows. Terminal cells are treated as
approximately twice as tall as wide. A temporal lattice preserves the requested
aspect as closely as integer cells allow, at no more than 128 by 64 cells.
Larger views use bilinear interpolation of that fixed lattice. Small lattice
dimensions and one-cell viewports are supported.

At most eight temporal slots and eight oscillator clocks are retained. The
largest possible aggregate temporal cell count is 65,536. Statistics expose:

| Statistic | Meaning |
| --- | --- |
| simulation_steps | Total executed layer steps since reset |
| skipped_steps | Requested steps deliberately omitted by the per-call cap |
| last_steps | Executed steps in the latest render, across all its layers |
| warm_starts | New or restarted temporal states |
| backward_resets | Temporal states restarted by a backward seek |
| evictions | Temporal states removed by capacity eviction |
| states / clocks | Currently retained state/clock slots |
| state_cells | Aggregate retained temporal lattice cells |
| state_bytes | Retained numeric arrays, including coordinate references |
| max_steps_per_layer | Eight; a four-layer frame can execute up to 32 steps |
| simulation_hz | Sixty |
| max_state_cells | 65,536 |

The Python and JavaScript implementations use different scratch-buffer
strategies, so their byte counters can differ. The counter is not process RSS:
it excludes temporary render arrays, palette tables, interpreter overhead and
separately cached viewport coordinates. It conservatively counts coordinates
held by states even if shared with a cache.

## Integration APIs

Python:

    engine = ReactiveEngine(document)
    rgb = engine.render(scene_index, columns, rows, time_seconds,
                        modulation=1, layers=resolved_layers)
    telemetry = engine.stats
    engine.reset()

JavaScript:

    const render = compileReactive(document);
    const rgb = render(sceneIndex, columns, rows, timeSeconds,
                       modulation, resolvedLayers);
    const telemetry = render.stats;
    render.reset();

The optional layers argument is a complete validated snapshot with exactly the
scene's original layer count. It allows routing and authoring to retain temporal
state during numeric edits. Omit it to use the document's own layers. Python
returns a rows-by-columns-by-three uint8 array; JavaScript returns row-major
interleaved RGB bytes. Both engines own a copy of the supplied document.

Field-owned validation exports are validate_layers in Python and validateLayers
in JavaScript. The parent document validator owns scene metadata and modulation
schema validation. Both field modules also export KINDS, STATEFUL, BOUNDS,
DYNAMICS_BOUNDS, DYNAMICS_DEFAULTS, SIM_HZ and MAX_STEPS.

## Qualification and evidence

Run:

    python -m unittest -v test_reactive_fields.py
    node instrument-web/test-reactive-fields.mjs

Tests cover v1 delegation, document ownership, invalid schemas, deterministic
history, reset/seek/resize, kind-edit invalidation, bounded caches, bounded
catch-up, late-time oscillator edits, fractional-speed interpolation,
100 simulated seconds at extreme dynamics, fixed-step 30/60 Hz sampling and
cross-runtime RGB comparisons including lattice upsampling.

An initial local implementation passed eleven Python tests and the JavaScript
suite, with 80 complete RGB frames across sixteen kinds having zero maximum
channel difference. That run preceded the later fractional-readout and
state-cache refinements. After recovery, the revised source passed fifteen
Python tests and the JavaScript suite, including 140 complete cross-runtime
RGB comparisons with zero maximum channel difference. The source blob IDs and
execution details are recorded in reactive-fields-execution.json. The separate
embedded V8 report records an earlier bounded-scope run and retains its own
source identity. The repository workflow additionally qualifies the integrated
application and delivered catalogue against its final commit.
No Windows Terminal, browser presentation, or physical-display FPS claim
follows from numerical tests.

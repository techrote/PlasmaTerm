# Reactive control and modulation v1

This interface belongs to the opt-in Reactive Visual Instrument 005. The original
PlasmaTerm INI watcher, native keyboard controls, v1 field document and original
browser LUT editor retain their existing contracts.

## What the receiver accepts

Control is disabled by default. A browser evaluator can serve its static files
without accepting any external control packets. The operator must explicitly
enable control, then give a sender the per-run bearer token. Tokens are entered
manually in the evaluator or sender prompt; they are never placed in a URL,
persisted by the browser, or printed by the transport's request logger.

The only bind address is IPv4 loopback, 127.0.0.1. No discovery, public listener,
Internet service, remote execution, host configuration, filesystem API or
DashMinimix change is provided. A future DashMinimix sender can implement the
contract below without importing PlasmaTerm code.

| Property | Contract |
| --- | --- |
| Protocol | HTTP, JSON, protocol version 1 |
| Write endpoint | POST /v1/control |
| Read endpoints | GET /v1/signals and GET /v1/status (same snapshot) |
| Authentication | Authorization: Bearer followed by the per-run token |
| Packet body | At most 8,192 UTF-8 bytes; Content-Length required |
| Signals | At most 16 normalized channels per packet |
| Value range | Finite numbers in [-1, 1]; booleans are not numbers |
| Sequence | Integer 0 through 9,007,199,254,740,991; strictly increasing |
| Accepted rate | At most 60 packets in a rolling one-second window |
| Retention | Latest complete packet only; no event queue |
| Expiry | Two seconds by default; expired channels are absent |
| Static serving | Enumerated evaluator/catalogue/legacy assets only |
| Origin policy | Same loopback origin by default; no wildcard CORS |

The HTTP server uses one bounded worker, a small connection backlog and a
one-second socket timeout. A client holding that worker can delay other clients;
this is an evaluator interface for a small number of cooperating local programs,
not a multi-tenant server. The visual renderer reads a small protected snapshot
and does not wait for HTTP processing. Bearer authentication is not a sandbox
against malicious programs already running as the same operating-system user.

## Packet and response examples

A sender posts this complete snapshot:

~~~json
{
  "version": 1,
  "sequence": 17,
  "channels": {
    "energy": 0.35,
    "kick": -0.8,
    "tilt": 0.12
  }
}
~~~

A successful write returns:

~~~json
{"version":1,"accepted":true,"sequence":17}
~~~

A read returns the current channels and diagnostics:

~~~json
{
  "version": 1,
  "sequence": 17,
  "age_ms": 25.0,
  "stale": false,
  "channels": {"energy":0.35,"kick":-0.8,"tilt":0.12},
  "accepted": 18,
  "rejected": 0,
  "rate_limited": 0,
  "control_enabled": true
}
~~~

Before any packet arrives, sequence is -1, age_ms is null, stale is true and
channels is empty. At expiry, channels becomes empty while the last sequence
remains available. Every accepted packet replaces the complete channel map;
omitting a channel removes it. Each external modulation signal supplies its own
fallback for missing or expired channels.

The intended model is one active sender stream. A newly started sender reads
/v1/status and begins at the last sequence plus one. The supplied demonstration
tool does this automatically. Multiple unsynchronized senders are not merged.
Rejected or rate-limited packets do not consume a sequence number or alter the
latest accepted channels. A sender can retry that sequence later.

Channel names are 1–48 ASCII characters, begin with a lowercase letter, and then
contain lowercase letters, digits, period, underscore or hyphen. Reserved
prototype names are refused. Extra packet keys, unsupported versions, duplicate
JSON keys, invalid UTF-8, non-finite numbers and unbounded channels are refused.

HTTP errors use a small JSON error code. Typical statuses are 400 for an invalid
packet, 401 for missing/incorrect authentication, 403 for disabled control or
unapproved Host/Origin, 409 for a stale sequence, 413 for excess size, 415 for a
non-JSON body and 429 for the accepted-rate limit. Read endpoints reject query
parameters so credentials cannot be supplied through a query-string alternative.
No executable expression, path, command or document replacement is accepted.

## Explicit demonstrations

With an explicitly enabled receiver running on port 8765, run:

~~~powershell
python tools/reactive_signal_demo.py --mode synthetic
python tools/reactive_signal_demo.py --mode recorded
python tools/reactive_signal_demo.py --mode self-cpu --seconds 12
~~~

The sender asks for the token without echoing it. For a controlled script, the
PLASMATERM_CONTROL_TOKEN environment variable can supply it; the sender never
prints that value. Its HTTP client disables environment proxies and accepts
only an explicit http://127.0.0.1:PORT origin.

To inspect synthetic packets without opening a socket:

~~~powershell
python tools/reactive_signal_demo.py --mode synthetic --preview
python tools/reactive_signal_demo.py --mode recorded --preview
~~~

The three sources are deliberately labelled:

- **Synthetic:** an explicit test conductor. Energy combines two slow sine waves;
  kick is a 90 BPM exponential onset signal; tilt follows a thirteen-second sine.
  No microphone, audio-device capture or external sensor is involved.
- **Recorded:** a twelve-second, 61-sample-per-channel capture of that synthetic
  conductor, using the checked-in examples/recorded-modulation-v1.json fixture.
  It is a reproducible recorded control timeline, not measured audio or machine
  telemetry. Smooth interpolation is applied between samples. Playback holds
  its endpoint after twelve seconds; restarting or resetting replays it.
- **Self CPU:** an explicitly selected observation of the sender process's own
  process CPU time divided by elapsed wall time. It sends only cpu, where -1
  means idle and +1 means one fully occupied logical CPU. It reads no process
  list, user files, credentials, host-wide CPU counters or remote telemetry.
  An idle sender normally remains near -1; this is not a host utilization meter.

The Spectral Relay composition consumes energy, kick and tilt. Machine Garden
consumes cpu. Both retain autonomous motion and explicit fallbacks.

The native evaluator's explicit --demo self-cpu option samples its own renderer
process with the same normalization. This makes Machine Garden respond to the
instrument's computational load. It constructs no telemetry sampler unless
that mode is selected, and does not measure other applications or host-wide CPU.

Capture a permitted local session for later playback with:

~~~powershell
python tools/reactive_signal_demo.py --mode self-cpu --seconds 12 --record-to my-cpu-capture.json
python tools/reactive_signal_demo.py --mode recorded --recording my-cpu-capture.json
~~~

The capture destination must not already exist. Recording is bounded to 4,096
samples per channel and one megabyte for the complete readable JSON document,
using the same versioned recorded-signal representation. The sender checks a
conservative sample/channel estimate before acquisition and validates the final
encoded size before creating a file. Oversized requests are refused explicitly;
no samples are silently dropped to fit a file.
No capture occurs without --record-to. The captured measurements depend on the
machine and workload; no example telemetry file is represented as measured
unless its acquisition actually ran.

Pure Python imports are also available for offline rendering:
synthetic_channels(t), recorded_channels(t) and default_recording() in
tools/reactive_signal_demo.py. Importing the module has no file, socket or
telemetry side effect.

## Scene modulation document

Each v2 scene has a modulation member:

~~~json
{
  "version": 1,
  "signals": [
    {"id":"breath","type":"lfo","wave":"sine","rate":0.08,"phase":0},
    {"id":"energy","type":"external","channel":"energy","fallback":0}
  ],
  "routes": [
    {"source":"breath","layer":0,"parameter":"warp","amount":0.12,"offset":0,"smoothing":0},
    {"source":"energy","layer":1,"parameter":"weight","amount":0.2,"offset":0,"smoothing":0.15}
  ]
}
~~~

All listed keys are required unless explicitly described as optional. Unknown
keys are refused. Empty signals/routes are valid. There are at most sixteen
signals and thirty-two routes.

| Signal type | Required fields in addition to id/type | Meaning |
| --- | --- | --- |
| lfo | wave, rate, phase | sine, triangle, saw, pulse or smooth_noise; rate is 0–8 cycles/s, phase 0–1 cycle |
| envelope | period, attack, decay, sustain, gate, release, phase | Periodic cubic ADSR-shaped envelope |
| recorded | duration, loop, interpolation, points | Ordered [time,value] pairs, linear or smooth interpolation |
| external | channel, fallback | Explicit normalized channel, or fallback when absent |
| parameter | layer, parameter | Normalize an unchanged base layer parameter to [-1,1] |
| combine | operation, a, b | Combine two earlier signal IDs |

LFOs may additionally specify a 32-bit unsigned integer seed. Smooth noise
interpolates a deterministic integer hash using cubic smoothstep. No mutable
random generator or wall-clock seed is used. Sine, triangle, saw and pulse use
analytical transport time. Saw and pulse deliberately contain discontinuities;
use route smoothing when those discontinuities should become visual glides.

An envelope's period is 0.05–600 seconds. Attack plus decay must fit within gate,
and gate plus release must fit within period. Sustain lies in [0,1]; phase is a
fraction of the period. Attack rises from zero to one, decay falls to sustain,
the gate holds sustain and release returns it to zero. Each ramp uses cubic
smoothstep. Zero-duration segments are legal and do not divide by zero. This is
a periodic control envelope, not an audio-rate triggered MIDI ADSR.

A recorded signal contains 2–4,096 strictly increasing sample times, including
zero and duration. Duration is 0.001–3,600 seconds. Values lie in [-1,1].
Non-looping playback holds the final value. A looping track must have equal
endpoint values so restarting cannot introduce a value discontinuity; smooth
interpolation also has zero derivative at each sample. Imported data that
does not close can be played once or edited into a deliberate loop.

Parameter relationships read the scene's base values, before routes are added.
They cannot recursively read their own results. Combine signals can reference
only earlier signals, which makes the graph acyclic and bounds evaluation work.
Operators are multiply, average, difference (half of a minus b), min and max.

## Route semantics and transport

Every route has source, layer, parameter, amount, offset and smoothing.
Layer indices are 0–3 and must refer to an existing layer. Routable parameters
are f, rate, angle, phase, warp, weight, cycle, depth, lfo and couple, with the
same bounds as their field counterparts. Integral symmetry and field identity
are not continuously modulated.

For each route, the source is optionally smoothed, then the route contributes:

~~~text
offset + amount * smoothed_source
~~~

All contributions for one parameter are added to its unchanged base value,
then clamped once to the legal parameter interval. Routes never accumulate
into the saved document. Negative amounts invert a relationship. Amount and
offset are bounded to [-80,80]; smoothing is a time constant in [0,10] seconds.
The evaluator reports which parameters were clamped.

Smoothing uses the exact first-order update coefficient 1-exp(-dt/tau).
Repeated transport time freezes that filter's state. Rewind resets filters to
the current analytical source values. A long time gap is one algebraic update,
not a catch-up loop. Stateful smoothing is reproducible for a matching time
sequence; arbitrary seeks do not reconstruct an unseen history of external
events. Raw signals and unsmoothed analytical routes remain functions of time.

In Python, ModulationEngine(config).evaluate(t,layers,external) returns copied
layers plus a diagnostics dictionary. In JavaScript, compileModulation(config)
returns an evaluate function whose result is {layers,signals,clamped,reset}.
Both expose reset(). Validate scene references with validate_scene_modulation
in Python or validateSceneModulation in JavaScript.

## Qualification and practical limits

Run the numerical, refusal, transport and demonstration tests with:

~~~powershell
python -m unittest -v test_reactive_modulation.py test_reactive_control.py test_reactive_signal_demo.py
node instrument-web/test-reactive-modulation.mjs
~~~

The suites exercise known waveform/envelope values, recorded interpolation,
add-before-clamp behavior, base-document preservation, pause/seek filtering,
Python/JavaScript sequences, real local HTTP exchanges, authentication, origin
and host checks, rate/size/sequence caps, stale fallback, JSON refusal and static
asset isolation. CI results and the source identity in the evaluator evidence
determine the qualified state; a test definition is not a claim that it ran.

This interface currently transports normalized control snapshots at visual
rates. It does not promise sample-accurate audio synchronization, reliable
delivery of discrete triggers, automatic device discovery or arbitrary binary
streaming. An eventual DashMinimix sender should downsample or envelope its
signals, map them explicitly into [-1,1], and send complete snapshots at a
bounded rate such as 20–30 Hz. Integration remains confined to this repository.

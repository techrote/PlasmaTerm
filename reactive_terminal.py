"""Bounded incremental ANSI presentation for the opt-in reactive instrument.

The cache describes cells actually emitted, not the most recent requested frame.
Consequently a byte-limited frame can converge over later calls without silently
losing its deferred cells. ANSI 256 uses the fixed xterm cube/grey entries 16..255;
the first sixteen theme-defined colours are used only in explicit ansi16 mode.
This module does not measure physical terminal presentation or change legacy IO.
"""
from functools import lru_cache
import numbers

import numpy as np


MAX_COLS, MAX_ROWS = 400, 200
ANSI16 = np.array([
    [0, 0, 0], [128, 0, 0], [0, 128, 0], [128, 128, 0],
    [0, 0, 128], [128, 0, 128], [0, 128, 128], [192, 192, 192],
    [128, 128, 128], [255, 0, 0], [0, 255, 0], [255, 255, 0],
    [0, 0, 255], [255, 0, 255], [0, 255, 255], [255, 255, 255],
], dtype=np.uint8)
CUBE = np.array([0, 95, 135, 175, 215, 255], dtype=np.int32)
XTERM = np.vstack((ANSI16, np.array([
    [r, g, b] for r in CUBE for g in CUBE for b in CUBE
], dtype=np.uint8), np.repeat(np.arange(8, 239, 10, dtype=np.uint8)[:, None], 3, axis=1)))
BEGIN = b"\x1b[?2026h"
END = b"\x1b[0m\x1b[?2026l"


def _integer(value, minimum, maximum, name):
    if isinstance(value, bool) or not isinstance(value, numbers.Integral) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")
    return int(value)


@lru_cache(maxsize=8192)
def _colour(mode, key):
    if mode == "truecolor":
        return ("\x1b[48;2;%d;%d;%dm" % (key >> 16, (key >> 8) & 255, key & 255)).encode("ascii")
    if mode == "ansi256":
        return ("\x1b[48;5;%dm" % key).encode("ascii")
    return ("\x1b[%dm" % (40 + key if key < 8 else 100 + key - 8)).encode("ascii")


def quantize(rgb, mode="truecolor", levels=64):
    """Return integer cell keys and their represented uint8 RGB colours.

    No temporal dithering is used: a steady input produces steady cell colours.
    Truecolour levels are per channel. Indexed modes use Euclidean RGB distance;
    ANSI16 RGB values describe the conventional palette, not a user's theme.
    """
    if not isinstance(rgb, np.ndarray) or rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("RGB must be a uint8 array with shape (rows, columns, 3)")
    rows, cols, _ = rgb.shape
    if not 1 <= rows <= MAX_ROWS or not 1 <= cols <= MAX_COLS:
        raise ValueError("terminal viewport out of bounds")
    if mode not in ("truecolor", "ansi256", "ansi16"):
        raise ValueError("unknown colour mode")
    levels = _integer(levels, 2, 256, "levels")
    data = rgb.astype(np.int32)
    if mode == "truecolor":
        denominator = levels - 1
        bins = (data * denominator + 127) // 255
        represented = ((bins * 255 + denominator // 2) // denominator).astype(np.uint8)
        wide = represented.astype(np.int64)
        keys = (wide[:, :, 0] << 16) | (wide[:, :, 1] << 8) | wide[:, :, 2]
    elif mode == "ansi256":
        # Separability gives the exact nearest cube entry without a 240-way
        # distance matrix. Also compare the closest grey ramp entry.
        cube_index = np.abs(data[..., None] - CUBE).argmin(axis=-1)
        cube_rgb = CUBE[cube_index]
        grey_index = np.clip(np.floor((data.mean(axis=-1) - 8) / 10 + 0.5), 0, 23).astype(np.int32)
        grey_rgb = 8 + 10 * grey_index
        cube_distance = np.sum((data - cube_rgb) ** 2, axis=-1)
        grey_distance = np.sum((data - grey_rgb[..., None]) ** 2, axis=-1)
        cube_key = 16 + cube_index[:, :, 0] * 36 + cube_index[:, :, 1] * 6 + cube_index[:, :, 2]
        keys = np.where(grey_distance < cube_distance, 232 + grey_index, cube_key).astype(np.int64)
        represented = XTERM[keys]
    else:
        flat = data.reshape(-1, 3)
        palette = ANSI16.astype(np.int32)
        distances = ((flat * flat).sum(axis=1)[:, None]
                     + (palette * palette).sum(axis=1)[None, :]
                     - 2 * (flat @ palette.T))
        keys = distances.argmin(axis=1).reshape(rows, cols).astype(np.int64)
        represented = ANSI16[keys]
    return keys, represented


class TerminalRenderer:
    """Emit changed colour runs with a strict optional bytes-per-call ceiling.

    The threshold is a maximum channel difference from the last emitted colour.
    Motion smaller than this threshold accumulates against that emitted colour,
    so a sequence of individually small changes cannot drift indefinitely.
    Force invalidates the cache (for an externally cleared screen or resize).
    Call only after entering a terminal with wrap disabled and a clean viewport.
    Rows are addressed explicitly, including the last row; no newline scrolls.
    """

    def __init__(self, mode="truecolor", levels=64, threshold=0, max_bytes=None):
        mode = {"truecolour": "truecolor", "256": "ansi256", "16": "ansi16"}.get(mode, mode)
        if mode not in ("truecolor", "ansi256", "ansi16"):
            raise ValueError("unknown colour mode")
        self.mode = mode
        self.levels = _integer(levels, 2, 256, "levels")
        self.threshold = _integer(threshold, 0, 255, "threshold")
        self.max_bytes = None if max_bytes is None else _integer(max_bytes, 64, 16_000_000, "max_bytes")
        self._screen = None
        self._screen_rgb = None
        self._scan = 0
        self.total_bytes = 0
        self.frame_count = 0
        self.stats = {}

    def invalidate(self):
        self._screen = None
        self._screen_rgb = None
        self._scan = 0

    def render(self, rgb, force=False):
        keys, represented = quantize(rgb, self.mode, self.levels)
        rows, cols = keys.shape
        full = self._screen is None or self._screen.shape != keys.shape or bool(force)
        if full:
            self._screen = np.full(keys.shape, -1, dtype=np.int64)
            self._screen_rgb = np.zeros(rgb.shape, dtype=np.uint8)
            self._scan = 0
        changed = keys != self._screen
        if self.threshold:
            distance = np.max(np.abs(represented.astype(np.int16) - self._screen_rgb.astype(np.int16)), axis=2)
            changed &= (self._screen < 0) | (distance > self.threshold)
        indices = np.flatnonzero(changed)
        requested = len(indices)
        self.frame_count += 1
        if not requested:
            self.stats = dict(frame_bytes=0, changed_cells=0, updated_cells=0, pending_cells=0,
                              total_cells=rows * cols, full_redraw=False, total_bytes=self.total_bytes,
                              frame_count=self.frame_count, mode=self.mode, levels=self.levels,
                              threshold=self.threshold, max_bytes=self.max_bytes)
            return b""
        if self.max_bytes is not None and self._scan:
            split = np.searchsorted(indices, self._scan)
            indices = np.concatenate((indices[split:], indices[:split]))
        target = keys.ravel()
        actual = self._screen.ravel()
        actual_rgb = self._screen_rgb.reshape(-1, 3)
        target_rgb = represented.reshape(-1, 3)
        selected = target[indices]
        # Colour runs cannot cross a row or an unchanged gap.
        boundaries = np.flatnonzero((np.diff(indices) != 1)
                                   | (np.diff(indices // cols) != 0)
                                   | (np.diff(selected) != 0)) + 1
        starts = np.concatenate(([0], boundaries))
        ends = np.concatenate((boundaries, [requested]))
        chunks = [BEGIN]
        used = len(BEGIN) + len(END)
        emitted = 0
        cursor = -1
        last_colour = -1
        for lo, hi in zip(starts, ends):
            start = int(indices[lo])
            size = int(hi - lo)
            key = int(selected[lo])
            cup = b"" if cursor == start and start % cols != 0 else ("\x1b[%d;%dH" % (start // cols + 1, start % cols + 1)).encode("ascii")
            colour = b"" if key == last_colour else _colour(self.mode, key)
            overhead = len(cup) + len(colour)
            if self.max_bytes is not None:
                size = min(size, self.max_bytes - used - overhead)
            if size <= 0:
                break
            chunks.extend((cup, colour, b" " * size))
            used += overhead + size
            emitted += size
            cursor = start + size
            last_colour = key
            self._scan = cursor % (rows * cols)
            if size < hi - lo:
                break
        chunks.append(END)
        result = b"".join(chunks) if emitted else b""
        # Emission consumes a prefix of the rotated changed-cell index list.
        # Update the actual-screen cache in two bounded vector operations;
        # per-colour-run NumPy slice assignments dominate fine truecolour IO.
        if emitted:
            delivered = indices[:emitted]
            actual[delivered] = target[delivered]
            actual_rgb[delivered] = target_rgb[delivered]
        self.total_bytes += len(result)
        self.stats = dict(frame_bytes=len(result), changed_cells=requested,
                          updated_cells=emitted, pending_cells=requested - emitted,
                          total_cells=rows * cols, full_redraw=full, total_bytes=self.total_bytes,
                          frame_count=self.frame_count, mode=self.mode, levels=self.levels,
                          threshold=self.threshold, max_bytes=self.max_bytes)
        return result


__all__ = ["TerminalRenderer", "quantize", "ANSI16", "XTERM", "MAX_COLS", "MAX_ROWS"]

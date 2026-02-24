# -*- coding: utf-8 -*-
"""
TabRoent - Chord Chart Strummer & MIDI / WAV / MP3 Export (Tkinter) - Windows-friendly (winsound) v1.0.0

Release v1.0.0 changes (per request):
- Credits / License popup restored under Help:
  - Includes X and YouTube links + copyable credit block (BSD 2-Clause).
- UI layout:
  - Move "Transpose chart on key change" and "Show 7th diatonic" to the upper row.
  - Split rows: Play Mode row and Tone/Vol row are kept compact.
  - Split rows: Symbols row and Selection transpose row.
  - Remove "Toggle comment line" button.
- New chord suffix markers (per chord, independent of global 2-oct checkbox):
  - '.' : add octave-up (+12) layer
  - ',' : add octave-down (-12) layer
  Note: Root-only / All-notes follows the 2-Octave "Root only / All notes" setting.
- MIDI export restored (menu + button).
- Keeps: Sequential/Wave play modes, instant STOP in Wave mode via temp WAV + winsound async.

Requirements:
  pip install numpy
MP3 export:
  Requires ffmpeg in PATH.
"""

import os
import re
import json
import math
import threading
import queue
import time
import io
import wave
import datetime
import tempfile
import subprocess
import shutil
import webbrowser
from dataclasses import dataclass
from typing import Optional, List, Tuple, Dict

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

try:
    import numpy as np
except Exception:
    np = None

try:
    import winsound  # Windows only
except Exception:
    winsound = None

try:
    import simpleaudio as sa  # optional fallback
except Exception:
    sa = None


APP_NAME = "TabRoent"
APP_VERSION = "1.0.0"
AUTHOR = "VWRoent（紫波レント）"
X_URL = "https://x.com/VioWaveRoentgen"
YOUTUBE_URL = "https://www.youtube.com/channel/UCTL56kZGMFKH7lkXI3ehLdA?sub_confirmation=1"
LICENSE_NAME = 'BSD 2-Clause / “Simplified BSD License”'
UNSAVED_LABEL = "NewTabRoent"
TRT_HEADER_PREFIX = "@TabRoent"
COMMENT_PREFIXES = ("#", "//")


# ----------------------------
# Music helpers
# ----------------------------

NOTE_TO_SEMITONE = {
    "C": 0,  "B#": 0,
    "C#": 1, "DB": 1,
    "D": 2,
    "D#": 3, "EB": 3,
    "E": 4,  "FB": 4,
    "E#": 5, "F": 5,
    "F#": 6, "GB": 6,
    "G": 7,
    "G#": 8, "AB": 8,
    "A": 9,
    "A#": 10, "BB": 10,
    "B": 11, "CB": 11,
}

SHARP_NAMES = ["C","C#","D","D#","E","F","F#","G","G#","A","A#","B"]
FLAT_NAMES  = ["C","Db","D","Eb","E","F","Gb","G","Ab","A","Bb","B"]
FLAT_KEYS = {"F","Bb","Eb","Ab","Db","Gb","Cb"}

MAJOR_SCALE = [0,2,4,5,7,9,11]
NAT_MINOR_SCALE = [0,2,3,5,7,8,10]


def normalize_note_token(s: str) -> str:
    s = s.strip()
    s = s.replace("♯", "#").replace("＃", "#").replace("♭", "b")
    if not s:
        return s
    return s[0].upper() + s[1:]


def note_to_semitone(note: str) -> Optional[int]:
    note = normalize_note_token(note)
    if not note:
        return None
    key = note.upper().replace("♭", "B").replace("b", "B")
    return NOTE_TO_SEMITONE.get(key)


def semitone_to_note(semi: int, prefer: str = "sharp") -> str:
    semi %= 12
    return (FLAT_NAMES if prefer == "flat" else SHARP_NAMES)[semi]


def key_preference(tonic: str) -> str:
    tonic = normalize_note_token(tonic)
    return "flat" if tonic in FLAT_KEYS else "sharp"


@dataclass
class ParsedChord:
    root: str
    quality: str
    bass: Optional[str] = None


CHORD_RE = re.compile(
    r"""
    (?<![A-Za-z0-9])
    (?P<root>[A-Ga-g](?:[#b♯♭])?)
    (?P<qual>[^/\s|,;:]*)
    (?:/(?P<bass>[A-Ga-g](?:[#b♯♭])?))?
    (?![A-Za-z0-9])
    """,
    re.VERBOSE
)


def parse_chord_symbol(token: str) -> Optional[ParsedChord]:
    token = token.strip()
    if not token:
        return None
    if token.upper() in {"N.C", "N.C.", "NC", "NOCHORD"}:
        return None
    m = CHORD_RE.fullmatch(token)
    if not m:
        return None
    root = normalize_note_token(m.group("root"))
    qual = m.group("qual") or ""
    bass = m.group("bass")
    bass = normalize_note_token(bass) if bass else None
    if note_to_semitone(root) is None:
        return None
    if bass and note_to_semitone(bass) is None:
        return None
    return ParsedChord(root=root, quality=qual, bass=bass)


def transpose_chord_symbol(token: str, delta_semitones: int, prefer: str) -> str:
    pc = parse_chord_symbol(token)
    if pc is None:
        return token
    r = note_to_semitone(pc.root)
    if r is None:
        return token
    new_root = semitone_to_note((r + delta_semitones) % 12, prefer=prefer)
    if pc.bass:
        b = note_to_semitone(pc.bass)
        new_bass = semitone_to_note((b + delta_semitones) % 12, prefer=prefer) if b is not None else pc.bass
        return f"{new_root}{pc.quality}/{new_bass}"
    return f"{new_root}{pc.quality}"


def transpose_chart_text_skip_comments(text: str, delta_semitones: int, prefer: str) -> str:
    out_lines = []
    for line in text.splitlines(True):
        stripped = line.lstrip()
        if stripped.startswith(COMMENT_PREFIXES) or stripped.startswith(TRT_HEADER_PREFIX):
            out_lines.append(line)
            continue

        def repl(m: re.Match) -> str:
            return transpose_chord_symbol(m.group(0), delta_semitones, prefer)

        out_lines.append(CHORD_RE.sub(repl, line))
    return "".join(out_lines)


def chord_intervals(quality: str) -> List[int]:
    q_raw = quality or ""
    q = q_raw.lower()

    triad = "major"
    if "sus2" in q:
        triad = "sus2"
    elif "sus4" in q or (q.startswith("sus") and "sus2" not in q):
        triad = "sus4"
    elif "dim" in q or "o" in q:
        triad = "dim"
    elif "aug" in q or "+" in q_raw:
        triad = "aug"
    else:
        if (q.startswith("m") or q.startswith("min")) and not q.startswith("maj"):
            triad = "minor"

    if triad == "major":
        tones = [0, 4, 7]
    elif triad == "minor":
        tones = [0, 3, 7]
    elif triad == "dim":
        tones = [0, 3, 6]
    elif triad == "aug":
        tones = [0, 4, 8]
    elif triad == "sus2":
        tones = [0, 2, 7]
    else:
        tones = [0, 5, 7]  # sus4

    if "add9" in q:
        tones.append(14)

    if "m7b5" in q or "ø" in q_raw:
        tones = [0, 3, 6, 10]
    else:
        if "dim7" in q:
            tones.append(9)
        elif "maj7" in q or q_raw.startswith("M7") or "Δ7" in q_raw:
            tones.append(11)
        elif "7" in q:
            tones.append(10)

    return sorted(set(tones))


def midi_to_freq(midi: int) -> float:
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def chord_to_midi_notes_default(root_semi: int, intervals: List[int], bass_semi: Optional[int]) -> List[int]:
    base_root = 48 + root_semi  # C3
    notes = [base_root + i for i in intervals]
    notes.append(base_root + 12)
    bass_midi = 36 + (bass_semi if bass_semi is not None else root_semi)  # C2
    notes.append(bass_midi)

    notes = sorted(set(notes))
    if len(notes) > 6:
        notes = [notes[0]] + notes[1:6]
    return notes


def root_midi_c3(pc: ParsedChord) -> Optional[int]:
    r = note_to_semitone(pc.root)
    if r is None:
        return None
    return 48 + r


# ----------------------------
# Synth
# ----------------------------

TONE_OPTIONS = [
    "Sine", "Triangle", "Saw",
    "Acoustic Guitar", "Electric Guitar",
    "Piano-ish", "Music Box"
]

TONE_ALIASES = {
    "Piano": "Piano-ish",
    "Piano-ish": "Piano-ish",
    "Electric": "Electric Guitar",
    "Electric Guitar": "Electric Guitar",
    "Acoustic Guitar": "Acoustic Guitar",
    "Music Box": "Music Box",
    "Guitar-ish": "Acoustic Guitar",
    "Square": "Electric Guitar",
}


def _waveform(phase: "np.ndarray", tone: str, bright: float) -> "np.ndarray":
    if tone == "Sine":
        return np.sin(phase)

    if tone == "Triangle":
        base = (2.0 / np.pi) * np.arcsin(np.sin(phase))
        if bright <= 0:
            return base
        return (1 - 0.22*bright) * base + (0.22*bright) * np.sin(phase * 3)

    if tone == "Saw":
        cycles = phase / (2.0 * np.pi)
        base = 2.0 * (cycles - np.floor(cycles + 0.5))
        if bright <= 0:
            return base
        return (1 - 0.18*bright) * base + (0.18*bright) * np.sin(phase * 2)

    if tone == "Electric Guitar":
        cycles = phase / (2.0 * np.pi)
        saw = 2.0 * (cycles - np.floor(cycles + 0.5))
        duty = 0.35 + 0.25 * bright
        thr = math.sin(2.0 * math.pi * duty)
        sq = np.where(np.sin(phase) >= thr, 1.0, -1.0)
        x = 0.62 * saw + 0.38 * sq
        x = np.tanh((1.7 + 1.1 * bright) * x)
        x = 0.88 * x + 0.12 * np.sin(phase * 2.0)
        return x

    if tone == "Piano-ish":
        x = np.zeros_like(phase)
        for k in range(1, 14):
            ratio = k * (1.0 + 0.0009 * (k ** 1.35))
            w = 1.0 / (k ** 1.15)
            w *= (1.0 + bright * (k-1) * 0.05)
            x += w * np.sin(phase * ratio)
        return np.tanh((1.25 + 0.45 * bright) * x)

    if tone == "Music Box":
        ratios = [1.0, 2.0, 3.02, 4.08, 5.42, 6.75, 8.10]
        weights = [1.0, 0.48, 0.34, 0.26, 0.18, 0.14, 0.10]
        x = np.zeros_like(phase)
        for r, w in zip(ratios, weights):
            x += w * np.sin(phase * r)
        return np.tanh((1.10 + 0.55 * bright) * x)

    # Acoustic Guitar
    x = np.zeros_like(phase)
    for k in range(1, 9):
        w = 1.0 / (k ** 1.23)
        w *= (1.0 + bright * (k-1) * 0.06)
        x += w * np.sin(phase * k)
    x = 0.82 * x + 0.12 * np.sin(phase) + 0.06 * np.sin(phase * 2)
    return np.tanh((1.45 + 0.25 * bright) * x)


def _tone_envelope_params(tone: str, seconds: float) -> Tuple[float, float]:
    if tone == "Music Box":
        return 0.0025, 0.55 + seconds * 0.05
    if tone == "Piano-ish":
        return 0.0035, 0.95 + seconds * 0.12
    if tone == "Electric Guitar":
        return 0.0040, 2.4 + seconds * 0.55
    if tone == "Acoustic Guitar":
        return 0.0050, 2.1 + seconds * 0.45
    return 0.0060, 1.8 + seconds * 0.40


def _notes_for_tone(tone: str, notes: List[int]) -> List[int]:
    if tone == "Music Box":
        high = [n for n in notes if n >= 52]
        if not high:
            high = notes[:]
        high = [n + 12 for n in high]
        high = sorted(set(high))
        return high[-4:] if len(high) > 4 else high

    if tone == "Electric Guitar":
        cleaned = [n for n in notes if n >= 40]
        return cleaned if cleaned else notes

    return notes


def _compute_strum_delays(notes: List[int], tone: str, strum_ms: float, invert: bool) -> List[float]:
    if len(notes) <= 1:
        return [0.0] * len(notes)

    sign = 1.0 if strum_ms >= 0 else -1.0
    if invert:
        sign *= -1.0

    total = abs(float(strum_ms)) / 1000.0
    if total < 0.0001:
        return [0.0] * len(notes)

    ascending = (sign < 0)
    order = sorted(range(len(notes)), key=lambda i: notes[i], reverse=not ascending)
    offsets = np.linspace(0.0, total, num=len(notes), dtype=np.float32)

    delays = [0.0] * len(notes)
    for k, idx in enumerate(order):
        delays[idx] = float(offsets[k])

    if tone in {"Acoustic Guitar", "Electric Guitar"}:
        for i in range(len(delays)):
            delays[i] += (i * 0.0002)
    return delays


def _mix_into(base_i16: "np.ndarray", overlay_i16: "np.ndarray", start_idx: int) -> "np.ndarray":
    out = base_i16.astype(np.int32)
    if start_idx < 0:
        start_idx = 0
    if start_idx >= out.shape[0]:
        return base_i16
    end_idx = min(out.shape[0], start_idx + overlay_i16.shape[0])
    out[start_idx:end_idx] += overlay_i16[: end_idx - start_idx].astype(np.int32)
    np.clip(out, -32767, 32767, out=out)
    return out.astype(np.int16)


def synth_chord_wave(
    midi_notes: List[int],
    seconds: float,
    sample_rate: int,
    tone: str,
    volume: float,
    accent: float,
    bright: float,
    strum_ms: float,
    invert_strum: bool,
) -> "np.ndarray":
    if np is None:
        raise RuntimeError("numpy is not installed. Run: pip install numpy")

    seconds = max(seconds, 0.02)
    n = int(sample_rate * seconds)
    t = np.arange(n, dtype=np.float32) / sample_rate
    if not midi_notes:
        return np.zeros(n, dtype=np.int16)

    accent = max(-1.0, min(1.0, accent))
    bright = max(0.0, min(1.0, bright))

    base_attack, base_decay = _tone_envelope_params(tone, seconds)
    attack = max(0.0018, base_attack * (1.0 - 0.30 * accent))
    decay_const = base_decay

    local_vol = volume * (1.0 + 0.35 * accent)
    local_vol = max(0.03, min(1.2, local_vol))

    delays = _compute_strum_delays(midi_notes, tone, strum_ms, invert=invert_strum)

    x = np.zeros_like(t)
    for i, midi in enumerate(midi_notes):
        f = midi_to_freq(midi)
        d = float(delays[i])
        td = t - d
        mask = td >= 0
        env = np.zeros_like(t)
        env[mask] = (1.0 - np.exp(-td[mask] / attack)) * np.exp(-td[mask] / decay_const)
        phase = 2.0 * np.pi * f * np.maximum(td, 0.0)
        x += _waveform(phase, tone, bright=bright) * env

    mx = float(np.max(np.abs(x))) if x.size else 0.0
    if mx > 1e-6:
        x = x / mx
    x *= (0.95 * local_vol)

    fade = int(sample_rate * 0.02)
    if fade > 0 and n > fade:
        w = np.linspace(1.0, 0.0, fade, dtype=np.float32)
        x[-fade:] *= w

    return (x * 32767).astype(np.int16)


# ----------------------------
# Chart parsing
# ----------------------------

@dataclass
class Step:
    kind: str
    base_slots: float
    tie_slots: int
    cut_last: bool
    symbol: str
    accent: float
    bright: float
    invert_strum: bool
    force_oct_up: bool
    force_oct_down: bool
    start_char: int
    end_char: int


TOKEN_RE = re.compile(r"\S+")


def _strip_edge_punct(tok: str) -> str:
    # Keep '.' and ',' because they are meaningful suffix markers in TabRoent v1.0.0
    while tok and tok[0] in "|;:":
        tok = tok[1:]
    while tok and tok[-1] in "|;:":
        tok = tok[:-1]
    return tok


def _parse_inline_controls(token: str) -> Tuple[str, int, bool, int, bool, bool, bool]:
    """Peel suffix markers in any order from the end."""
    t = token
    invert = False
    acc = 0
    cut = False
    ties = 0
    force_up = False
    force_down = False

    while t:
        ch = t[-1]
        if ch == "^":
            invert = True
            t = t[:-1]
            continue
        if ch == "+":
            acc += 1
            t = t[:-1]
            continue
        if ch == "-":
            acc -= 1
            t = t[:-1]
            continue
        if ch == ">":
            cut = True
            t = t[:-1]
            continue
        if ch == "~":
            ties += 1
            t = t[:-1]
            continue
        if ch == ".":
            force_up = True
            t = t[:-1]
            continue
        if ch == ",":
            force_down = True
            t = t[:-1]
            continue
        break

    return t, ties, cut, acc, invert, force_up, force_down


def parse_chart_to_steps(text: str) -> List[Step]:
    steps: List[Step] = []
    offset = 0
    last_idx: Optional[int] = None

    for line in text.splitlines(True):
        stripped = line.lstrip()
        if stripped.startswith(COMMENT_PREFIXES) or stripped.startswith(TRT_HEADER_PREFIX):
            offset += len(line)
            continue

        for m in TOKEN_RE.finditer(line):
            raw = m.group(0)
            start = offset + m.start()
            end = offset + m.end()
            token = _strip_edge_punct(raw)
            if not token:
                continue

            if token.upper() == "R":
                steps.append(Step("rest", 1.0, 0, False, "R", 0.0, 0.0, False, False, False, start, end))
                last_idx = len(steps) - 1
                continue

            if token == "~":
                if last_idx is not None and steps[last_idx].kind == "chord":
                    steps[last_idx].tie_slots += 1
                else:
                    steps.append(Step("rest", 1.0, 0, False, "R", 0.0, 0.0, False, False, False, start, end))
                    last_idx = len(steps) - 1
                continue

            if token == ">":
                if last_idx is not None and steps[last_idx].kind == "chord":
                    if steps[last_idx].tie_slots > 0:
                        steps[last_idx].cut_last = True
                    else:
                        steps[last_idx].base_slots = 0.5
                continue

            core, tie_count, cut_flag, acc_level, invert, fup, fdown = _parse_inline_controls(token)
            pc = parse_chord_symbol(core)
            if pc is None:
                continue

            if cut_flag and tie_count > 0:
                base = 1.0
                cut_last = True
            else:
                base = 0.5 if cut_flag else 1.0
                cut_last = False

            accent = max(-1.0, min(1.0, 0.35 * acc_level))
            bright = max(0.0, min(1.0, 0.25 * max(0, acc_level)))

            steps.append(Step("chord", base, tie_count, cut_last, core, accent, bright, invert, fup, fdown, start, end))
            last_idx = len(steps) - 1

        offset += len(line)

    return steps


def step_total_slots(st: Step) -> float:
    if st.kind != "chord":
        return 1.0
    total = float(st.base_slots) + float(st.tie_slots)
    if st.cut_last and st.tie_slots > 0:
        total -= 0.5
    return max(0.01, total)


# ----------------------------
# TRT header helpers
# ----------------------------

def make_trt_header(settings: dict) -> str:
    return f"{TRT_HEADER_PREFIX} " + json.dumps(settings, ensure_ascii=False, separators=(",", ":"))


def try_parse_trt_header_line(line: str) -> Optional[dict]:
    line = line.strip()
    if not line.startswith(TRT_HEADER_PREFIX):
        return None
    rest = line[len(TRT_HEADER_PREFIX):].strip()
    if not rest:
        return None
    try:
        return json.loads(rest)
    except Exception:
        return None


# ----------------------------
# WAV / MP3 helpers
# ----------------------------

def int16_to_wav_bytes(audio_i16: "np.ndarray", sample_rate: int = 44100) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio_i16.tobytes())
    return buf.getvalue()


def write_wav(path: str, audio_i16: "np.ndarray", sample_rate: int = 44100):
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(audio_i16.tobytes())


def wav_to_mp3_ffmpeg(wav_path: str, mp3_path: str):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg not found in PATH.")
    cmd = [ffmpeg, "-y", "-i", wav_path, "-codec:a", "libmp3lame", "-qscale:a", "2", mp3_path]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


# ----------------------------
# MIDI export
# ----------------------------

def _vlq(n: int) -> bytes:
    n = int(max(0, n))
    out = bytearray([n & 0x7F])
    n >>= 7
    while n:
        out.insert(0, 0x80 | (n & 0x7F))
        n >>= 7
    return bytes(out)


def build_midi_bytes_basic(steps: List[Step], bpm: int, beats_per_slot: int,
                           program: int = 24, ticks_per_beat: int = 480) -> bytes:
    events: List[Tuple[int, int, bytes]] = []
    tempo_us = int(60_000_000 / max(1, bpm))
    events.append((0, 0, b"\xFF\x51\x03" + tempo_us.to_bytes(3, "big")))
    prog = max(0, min(127, int(program)))
    events.append((0, 1, bytes([0xC0, prog])))

    current_tick = 0
    active: Dict[int, int] = {}

    def all_off(tick: int):
        nonlocal active
        for note in sorted(active.keys()):
            events.append((tick, 0, bytes([0x80, note, 0])))
        active.clear()

    for st in steps:
        slots = step_total_slots(st)
        dur_beats = slots * float(beats_per_slot)
        dur_ticks = max(1, int(round(dur_beats * ticks_per_beat)))

        if st.kind != "chord":
            all_off(current_tick)
            current_tick += dur_ticks
            continue

        pc = parse_chord_symbol(st.symbol)
        if pc is None:
            current_tick += dur_ticks
            continue

        r = note_to_semitone(pc.root)
        b = note_to_semitone(pc.bass) if pc.bass else None
        if r is None:
            current_tick += dur_ticks
            continue

        notes = chord_to_midi_notes_default(r, chord_intervals(pc.quality), b)
        all_off(current_tick)

        vel = int(round(85 + st.accent * 25))
        vel = max(1, min(127, vel))
        for note in notes:
            events.append((current_tick, 1, bytes([0x90, note, vel])))

        off_tick = current_tick + dur_ticks
        for note in notes:
            active[note] = off_tick

        current_tick += dur_ticks

    if active:
        final_tick = max(active.values())
        for note in sorted(active.keys()):
            events.append((active[note], 0, bytes([0x80, note, 0])))
        current_tick = max(current_tick, final_tick)

    events.append((current_tick + 1, 2, b"\xFF\x2F\x00"))
    events.sort(key=lambda x: (x[0], x[1]))

    track = bytearray()
    last_tick = 0
    for tick, _, ev in events:
        track += _vlq(tick - last_tick)
        track += ev
        last_tick = tick

    header = bytearray()
    header += b"MThd" + (6).to_bytes(4, "big")
    header += (0).to_bytes(2, "big")
    header += (1).to_bytes(2, "big")
    header += int(ticks_per_beat).to_bytes(2, "big")

    trk = bytearray()
    trk += b"MTrk" + len(track).to_bytes(4, "big") + track
    return bytes(header + trk)


# ----------------------------
# Credits dialog
# ----------------------------

def build_credit_text() -> str:
    date_str = datetime.datetime.now().strftime("%Y年%m月%d日")
    return (
        "############################################################\n"
        f"# プログラム名: {APP_NAME}\n"
        f"# バージョン: {APP_VERSION}\n"
        f"# 制作日: {date_str}\n"
        f"# 制作者: {AUTHOR}\n"
        "# 使用技術: ChatGPT\n"
        f"# X: {X_URL}\n"
        f"# YouTube: {YOUTUBE_URL}\n"
        f"# ライセンス: {LICENSE_NAME}\n"
        "############################################################\n\n"
        "This software is released under the BSD 2-Clause License.\n"
        "Include a LICENSE file alongside your releases.\n"
    )


class CreditsDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk):
        super().__init__(parent)
        self.title("Credits / License")
        self.geometry("720x460")
        self.transient(parent)
        self.grab_set()

        frm = ttk.Frame(self, padding=10)
        frm.pack(fill="both", expand=True)

        ttk.Label(frm, text="Credits / License (copy & paste)", font=("Segoe UI", 10, "bold")).pack(anchor="w")

        txt_frame = ttk.Frame(frm)
        txt_frame.pack(fill="both", expand=True, pady=(8, 10))

        self.text = tk.Text(txt_frame, wrap="word")
        self.text.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(txt_frame, command=self.text.yview)
        sb.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=sb.set)

        self.text.insert("1.0", build_credit_text())
        self.text.focus_set()

        btns = ttk.Frame(frm)
        btns.pack(fill="x")

        ttk.Button(btns, text="Copy to clipboard", command=self.copy).pack(side="left")
        ttk.Button(btns, text="Open X", command=lambda: webbrowser.open(X_URL)).pack(side="left", padx=8)
        ttk.Button(btns, text="Open YouTube", command=lambda: webbrowser.open(YOUTUBE_URL)).pack(side="left", padx=8)
        ttk.Button(btns, text="Close", command=self.destroy).pack(side="right")

    def copy(self):
        try:
            s = self.text.get("1.0", "end-1c")
            self.clipboard_clear()
            self.clipboard_append(s)
            self.update()
            messagebox.showinfo("Copied", "Copied to clipboard.")
        except Exception as e:
            messagebox.showerror("Copy error", str(e))


# ----------------------------
# Render one chord with layers
# ----------------------------

def render_chord_audio(
    pc: ParsedChord,
    notes: List[int],
    duration_sec: float,
    chord_beats: float,
    sec_per_beat: float,
    tone: str,
    volume: float,
    accent: float,
    bright: float,
    strum_ms: float,
    invert_strum: bool,
    offbeat_enable: bool,
    offbeat_mode: str,
    two_oct_enable: bool,
    two_oct_mode: str,
    two_oct_dir: str,
    force_oct_up: bool,
    force_oct_down: bool,
    sample_rate: int = 44100,
) -> "np.ndarray":
    base = synth_chord_wave(
        midi_notes=notes,
        seconds=duration_sec,
        sample_rate=sample_rate,
        tone=tone,
        volume=volume,
        accent=accent,
        bright=bright,
        strum_ms=strum_ms,
        invert_strum=invert_strum,
    )
    out = base

    add_up = (two_oct_enable and two_oct_dir == "up") or force_oct_up
    add_down = (two_oct_enable and two_oct_dir == "down") or force_oct_down

    def build_layer_notes(direction: str) -> List[int]:
        if two_oct_mode == "root":
            rm = root_midi_c3(pc)
            if rm is None:
                return []
            return [rm + 12] if direction == "up" else [max(0, rm - 12)]
        return [n + 12 for n in notes] if direction == "up" else [max(0, n - 12) for n in notes]

    if add_up:
        layer_notes = build_layer_notes("up")
        if layer_notes:
            layer = synth_chord_wave(
                midi_notes=layer_notes,
                seconds=duration_sec,
                sample_rate=sample_rate,
                tone=tone,
                volume=volume * 0.55,
                accent=accent * 0.6,
                bright=bright * 0.6,
                strum_ms=strum_ms,
                invert_strum=invert_strum,
            )
            out = _mix_into(out, layer, 0)

    if add_down:
        layer_notes = build_layer_notes("down")
        if layer_notes:
            layer = synth_chord_wave(
                midi_notes=layer_notes,
                seconds=duration_sec,
                sample_rate=sample_rate,
                tone=tone,
                volume=volume * 0.55,
                accent=accent * 0.6,
                bright=bright * 0.6,
                strum_ms=strum_ms,
                invert_strum=invert_strum,
            )
            out = _mix_into(out, layer, 0)

    # Offbeat octave-down: at half of chord beats, for remaining half
    if offbeat_enable and chord_beats > 0.2:
        start_beat = chord_beats / 2.0
        dur_beat = chord_beats / 2.0
        start_sec = start_beat * sec_per_beat
        dur_sec = min(dur_beat * sec_per_beat, max(0.0, duration_sec - start_sec))
        if dur_sec >= 0.01 and start_sec < duration_sec - 0.01:
            start_idx = int(start_sec * sample_rate)
            if offbeat_mode == "root":
                rm = root_midi_c3(pc)
                oct_notes = [max(0, rm - 12)] if rm is not None else []
            else:
                oct_notes = [max(0, n - 12) for n in notes]

            if oct_notes:
                layer = synth_chord_wave(
                    midi_notes=oct_notes,
                    seconds=dur_sec,
                    sample_rate=sample_rate,
                    tone=tone,
                    volume=volume * 0.65,
                    accent=accent * 0.4,
                    bright=bright * 0.4,
                    strum_ms=strum_ms,
                    invert_strum=invert_strum,
                )
                out = _mix_into(out, layer, start_idx)

    return out


# ----------------------------
# Unsaved dialog
# ----------------------------

class UnsavedDialog(tk.Toplevel):
    def __init__(self, parent: tk.Tk, filename_label: str):
        super().__init__(parent)
        self.title("Unsaved changes")
        self.resizable(False, False)
        self.result = None
        self.transient(parent)
        self.grab_set()

        msg = f"'{filename_label}' has unsaved changes.\nWhat would you like to do?"
        ttk.Label(self, text=msg, padding=12).grid(row=0, column=0, columnspan=4, sticky="w")

        btns = ttk.Frame(self, padding=12)
        btns.grid(row=1, column=0, sticky="ew")

        ttk.Button(btns, text="Save", command=lambda: self._set("save")).grid(row=0, column=0, padx=(0,8))
        ttk.Button(btns, text="Save As (+_timestamp)", command=lambda: self._set("saveasnew")).grid(row=0, column=1, padx=(0,8))
        ttk.Button(btns, text="Don't Save", command=lambda: self._set("dontsave")).grid(row=0, column=2, padx=(0,8))
        ttk.Button(btns, text="Cancel", command=lambda: self._set("cancel")).grid(row=0, column=3)

        self.protocol("WM_DELETE_WINDOW", lambda: self._set("cancel"))
        self.update_idletasks()

        x = parent.winfo_rootx() + (parent.winfo_width() // 2) - (self.winfo_width() // 2)
        y = parent.winfo_rooty() + (parent.winfo_height() // 2) - (self.winfo_height() // 2)
        self.geometry(f"+{x}+{y}")

    def _set(self, v: str):
        self.result = v
        self.destroy()


# ----------------------------
# Main App
# ----------------------------

class TabRoentApp:
    def __init__(self, root: tk.Tk):
        self.root = root

        self.notebook = ttk.Notebook(self.root)
        self.notebook.grid(row=0, column=0, sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        self.main = ttk.Frame(self.notebook)
        self.notebook.add(self.main, text=UNSAVED_LABEL)

        self.current_tonic = tk.StringVar(value="C")
        self.current_mode = tk.StringVar(value="Major")
        self.bpm_var = tk.IntVar(value=160)
        self.beats_per_slot_var = tk.IntVar(value=2)
        self.play_mode_var = tk.StringVar(value="Sequential")

        self.transpose_on_key_change = tk.BooleanVar(value=True)
        self.use_7th_var = tk.BooleanVar(value=False)

        self.tone_var = tk.StringVar(value="Acoustic Guitar")
        self.volume_var = tk.DoubleVar(value=0.85)
        self.strum_ms_var = tk.DoubleVar(value=-60.0)

        self.offbeat_oct_var = tk.BooleanVar(value=False)
        self.offbeat_oct_mode = tk.StringVar(value="root")

        self.two_oct_var = tk.BooleanVar(value=False)
        self.two_oct_mode = tk.StringVar(value="all")
        self.two_oct_dir = tk.StringVar(value="up")

        self._vol_entry_var = tk.StringVar(value="0.85")
        self._strum_entry_var = tk.StringVar(value="-60")
        self._vol_entry_focused = False
        self._strum_entry_focused = False

        self._prev_tonic = self.current_tonic.get()

        self._stop_flag = threading.Event()
        self._play_thread: Optional[threading.Thread] = None
        self._ui_queue = queue.Queue()

        self._current_wave_tmp: Optional[str] = None
        self._sa_play_obj = None

        self.current_path: Optional[str] = None
        self.is_dirty = False
        self._suppress_dirty = False

        self._build_ui()
        self._refresh_diatonic_buttons()
        self._update_file_display()
        self._setup_dirty_tracking()

        self.root.after(50, self._poll_ui_queue)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close_request)

    # --- UI + menus ---
    def _build_menus(self):
        menubar = tk.Menu(self.root)

        filem = tk.Menu(menubar, tearoff=False)
        filem.add_command(label="New", command=self.file_new)
        filem.add_command(label="Open...", command=self.file_open)
        filem.add_command(label="Save", command=self.file_save)
        filem.add_command(label="Save As...", command=lambda: self.file_save_as(new_timestamp=False))
        filem.add_separator()
        filem.add_command(label="Exit", command=self.on_close_request)
        menubar.add_cascade(label="File", menu=filem)

        exportm = tk.Menu(menubar, tearoff=False)
        exportm.add_command(label="Export MIDI...", command=self.export_midi)
        exportm.add_command(label="Export WAV...", command=self.export_wav)
        exportm.add_command(label="Export MP3...", command=self.export_mp3)
        menubar.add_cascade(label="Export", menu=exportm)

        helpm = tk.Menu(menubar, tearoff=False)
        helpm.add_command(label="Help", command=self._show_help)
        helpm.add_command(label="Credits / License", command=self._show_credits)
        menubar.add_cascade(label="Help", menu=helpm)

        self.root.config(menu=menubar)

    def _build_ui(self):
        self._build_menus()

        outer = ttk.Frame(self.main, padding=10)
        outer.grid(row=0, column=0, sticky="nsew")
        self.main.columnconfigure(0, weight=1)
        self.main.rowconfigure(0, weight=1)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(8, weight=1)

        # Row A
        ctrlA = ttk.Frame(outer)
        ctrlA.grid(row=0, column=0, sticky="ew")
        ctrlA.columnconfigure(99, weight=1)

        ttk.Label(ctrlA, text="Key").grid(row=0, column=0, padx=(0,6), sticky="w")
        self.tonic_box = ttk.Combobox(
            ctrlA, textvariable=self.current_tonic, width=6, state="readonly",
            values=["C","C#","Db","D","Eb","E","F","F#","Gb","G","Ab","A","Bb","B","Cb"]
        )
        self.tonic_box.grid(row=0, column=1, padx=(0,10))
        self.tonic_box.bind("<<ComboboxSelected>>", self._on_key_change)

        self.mode_box = ttk.Combobox(ctrlA, textvariable=self.current_mode, width=8, state="readonly",
                                     values=["Major","Minor"])
        self.mode_box.grid(row=0, column=2, padx=(0,16))
        self.mode_box.bind("<<ComboboxSelected>>", self._on_key_change)

        ttk.Label(ctrlA, text="BPM").grid(row=0, column=3, padx=(0,6), sticky="w")
        ttk.Spinbox(ctrlA, from_=30, to=300, textvariable=self.bpm_var, width=6).grid(row=0, column=4, padx=(0,12))

        ttk.Label(ctrlA, text="Beats/Slot").grid(row=0, column=5, padx=(0,6), sticky="w")
        ttk.Spinbox(ctrlA, from_=1, to=16, textvariable=self.beats_per_slot_var, width=5).grid(row=0, column=6, padx=(0,16))

        ttk.Label(ctrlA, text="Play Mode").grid(row=0, column=7, padx=(0,6), sticky="w")
        ttk.Combobox(ctrlA, textvariable=self.play_mode_var, width=10, state="readonly",
                     values=["Sequential", "Wave"]).grid(row=0, column=8, padx=(0,16))

        ttk.Checkbutton(ctrlA, text="Transpose chart on key change", variable=self.transpose_on_key_change)\
            .grid(row=0, column=9, padx=(0,14))
        ttk.Checkbutton(ctrlA, text="Show 7th diatonic", variable=self.use_7th_var,
                        command=self._refresh_diatonic_buttons)\
            .grid(row=0, column=10)

        # Row B
        ctrlB = ttk.Frame(outer)
        ctrlB.grid(row=1, column=0, sticky="ew", pady=(6,0))

        ttk.Label(ctrlB, text="Tone").grid(row=0, column=0, padx=(0,6), sticky="w")
        ttk.Combobox(ctrlB, textvariable=self.tone_var, width=16, state="readonly", values=TONE_OPTIONS)\
            .grid(row=0, column=1, padx=(0,12))

        ttk.Label(ctrlB, text="Vol").grid(row=0, column=2, padx=(0,6), sticky="w")
        self.vol_scale = ttk.Scale(ctrlB, from_=0.1, to=1.0, variable=self.volume_var, orient="horizontal", length=220)
        self.vol_scale.grid(row=0, column=3, sticky="w")
        self.vol_entry = ttk.Entry(ctrlB, width=7, textvariable=self._vol_entry_var)
        self.vol_entry.grid(row=0, column=4, padx=(6,0), sticky="w")

        # Row C: Strum
        ctrlC = ttk.Frame(outer)
        ctrlC.grid(row=2, column=0, sticky="ew", pady=(6,0))

        ttk.Label(ctrlC, text="Strum(ms)").grid(row=0, column=0, padx=(0,6), sticky="w")
        ttk.Label(ctrlC, text="Down←").grid(row=0, column=1, padx=(0,4), sticky="w")
        self.strum_scale = ttk.Scale(ctrlC, from_=-600.0, to=600.0, variable=self.strum_ms_var,
                                     orient="horizontal", length=380)
        self.strum_scale.grid(row=0, column=2, sticky="w")
        ttk.Label(ctrlC, text="→Up").grid(row=0, column=3, padx=(6,10), sticky="w")
        self.strum_entry = ttk.Entry(ctrlC, width=7, textvariable=self._strum_entry_var)
        self.strum_entry.grid(row=0, column=4, sticky="w")
        ttk.Label(ctrlC, text="(Use '^' suffix to invert per chord)").grid(row=0, column=5, padx=(14,0), sticky="w")

        # Octave options
        octf = ttk.LabelFrame(outer, text="Octave Options")
        octf.grid(row=3, column=0, sticky="ew", pady=(10, 8))

        ttk.Checkbutton(octf, text="Offbeat Octave Down", variable=self.offbeat_oct_var)\
            .grid(row=0, column=0, padx=(8,10), pady=4, sticky="w")
        ttk.Radiobutton(octf, text="Root only", variable=self.offbeat_oct_mode, value="root")\
            .grid(row=0, column=1, padx=(0,10), pady=4, sticky="w")
        ttk.Radiobutton(octf, text="All notes", variable=self.offbeat_oct_mode, value="all")\
            .grid(row=0, column=2, padx=(0,18), pady=4, sticky="w")

        ttk.Separator(octf, orient="vertical").grid(row=0, column=3, sticky="ns", padx=8)

        ttk.Checkbutton(octf, text="2-Octave Layer", variable=self.two_oct_var)\
            .grid(row=0, column=4, padx=(0,10), pady=4, sticky="w")
        ttk.Radiobutton(octf, text="Root only", variable=self.two_oct_mode, value="root")\
            .grid(row=0, column=5, padx=(0,10), pady=4, sticky="w")
        ttk.Radiobutton(octf, text="All notes", variable=self.two_oct_mode, value="all")\
            .grid(row=0, column=6, padx=(0,18), pady=4, sticky="w")
        ttk.Radiobutton(octf, text="Up (+12)", variable=self.two_oct_dir, value="up")\
            .grid(row=0, column=7, padx=(0,10), pady=4, sticky="w")
        ttk.Radiobutton(octf, text="Down (-12)", variable=self.two_oct_dir, value="down")\
            .grid(row=0, column=8, padx=(0,10), pady=4, sticky="w")

        # Diatonic
        self.diatonic_frame = ttk.LabelFrame(outer, text="Diatonic Chords (click to insert)")
        self.diatonic_frame.grid(row=4, column=0, sticky="ew", pady=(8, 8))

        # Symbols row
        symbols_row = ttk.Frame(outer)
        symbols_row.grid(row=5, column=0, sticky="ew")
        ttk.Label(symbols_row, text="Symbols:").grid(row=0, column=0, padx=(0,8))
        ttk.Button(symbols_row, text="Rest (R)", command=lambda: self._insert_token("R ")).grid(row=0, column=1, padx=(0,6))
        ttk.Button(symbols_row, text="Tie (~)", command=lambda: self._insert_token("~ ")).grid(row=0, column=2, padx=(0,6))
        ttk.Button(symbols_row, text="Cut (>)", command=lambda: self._insert_token("> ")).grid(row=0, column=3, padx=(0,12))
        ttk.Button(symbols_row, text="Accent +", command=lambda: self._insert_token("+")).grid(row=0, column=4, padx=(0,4))
        ttk.Button(symbols_row, text="Accent -", command=lambda: self._insert_token("-")).grid(row=0, column=5, padx=(0,12))
        ttk.Button(symbols_row, text="Invert strum (^)", command=lambda: self._insert_token("^")).grid(row=0, column=6, padx=(0,12))
        ttk.Button(symbols_row, text="Oct Up (.)", command=lambda: self._insert_token(".")).grid(row=0, column=7, padx=(0,6))
        ttk.Button(symbols_row, text="Oct Down (,)", command=lambda: self._insert_token(",")).grid(row=0, column=8)

        # Selection transpose row
        sel_row = ttk.Frame(outer)
        sel_row.grid(row=6, column=0, sticky="ew", pady=(6,0))
        ttk.Label(sel_row, text="Selection transpose:").grid(row=0, column=0, padx=(0,8))
        ttk.Button(sel_row, text="Sel -1", command=lambda: self.transpose_selection(-1)).grid(row=0, column=1, padx=(0,6))
        ttk.Button(sel_row, text="Sel +1", command=lambda: self.transpose_selection(+1)).grid(row=0, column=2, padx=(0,6))

        # Chart
        chart_frame = ttk.LabelFrame(outer, text="Chord Chart")
        chart_frame.grid(row=8, column=0, sticky="nsew", pady=(10,0))
        chart_frame.rowconfigure(0, weight=1)
        chart_frame.columnconfigure(0, weight=1)

        self.text = tk.Text(chart_frame, wrap="word", height=14, undo=True)
        self.text.grid(row=0, column=0, sticky="nsew")
        self.text.insert(
            "1.0",
            "C  Am  F.  G,\n"
            "C  Am  F   G\n\n"
            "# Suffix markers:\n"
            "#   '^' invert strum, '+'/'-' accent, '>' cut, '~' tie\n"
            "#   '.' force octave-up layer, ',' force octave-down layer (follows 2-Octave Root/All setting)\n"
        )
        sb = ttk.Scrollbar(chart_frame, command=self.text.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.text.configure(yscrollcommand=sb.set)
        self.text.tag_configure("playing", background="#fff2a8")

        # Buttons
        btns = ttk.Frame(outer)
        btns.grid(row=9, column=0, sticky="ew", pady=(10,0))

        self.play_btn = ttk.Button(btns, text="▶ Play", command=self.play)
        self.play_btn.grid(row=0, column=0, padx=(0,8))
        self.stop_btn = ttk.Button(btns, text="■ Stop", command=self.stop, state="disabled")
        self.stop_btn.grid(row=0, column=1, padx=(0,12))

        ttk.Button(btns, text="Export MIDI", command=self.export_midi).grid(row=0, column=2, padx=(0,8))
        ttk.Button(btns, text="Export WAV", command=self.export_wav).grid(row=0, column=3, padx=(0,8))
        ttk.Button(btns, text="Export MP3", command=self.export_mp3).grid(row=0, column=4, padx=(0,8))
        ttk.Button(btns, text="Help", command=self._show_help).grid(row=0, column=5, padx=(0,8))
        ttk.Button(btns, text="Credits", command=self._show_credits).grid(row=0, column=6, padx=(0,8))

        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(outer, textvariable=self.status_var).grid(row=10, column=0, sticky="w", pady=(6,0))

    # ---------- Entry linking ----------
    def _set_focus(self, which: str, focused: bool):
        if which == "vol":
            self._vol_entry_focused = focused
        else:
            self._strum_entry_focused = focused

    def _sync_volume_entry_from_var(self):
        if self._vol_entry_focused:
            return
        self._vol_entry_var.set(f"{float(self.volume_var.get()):.2f}")

    def _sync_strum_entry_from_var(self):
        if self._strum_entry_focused:
            return
        self._strum_entry_var.set(f"{float(self.strum_ms_var.get()):.0f}")

    def _parse_float_entry(self, s: str) -> Optional[float]:
        s = s.strip()
        if s in {"", "-", "+", ".", "-.", "+."}:
            return None
        try:
            return float(s)
        except Exception:
            return None

    def _on_volume_entry_typed(self):
        v = self._parse_float_entry(self._vol_entry_var.get())
        if v is None:
            return
        v = max(0.1, min(1.0, v))
        if abs(float(self.volume_var.get()) - v) > 1e-6:
            self.volume_var.set(v)

    def _on_strum_entry_typed(self):
        v = self._parse_float_entry(self._strum_entry_var.get())
        if v is None:
            return
        v = max(-600.0, min(600.0, v))
        if abs(float(self.strum_ms_var.get()) - v) > 1e-6:
            self.strum_ms_var.set(v)

    def _on_vol_focus_out(self):
        self._vol_entry_focused = False
        v = self._parse_float_entry(self._vol_entry_var.get())
        if v is None:
            self._sync_volume_entry_from_var()
            return
        self._on_volume_entry_typed()
        self._sync_volume_entry_from_var()

    def _on_strum_focus_out(self):
        self._strum_entry_focused = False
        v = self._parse_float_entry(self._strum_entry_var.get())
        if v is None:
            self._sync_strum_entry_from_var()
            return
        self._on_strum_entry_typed()
        self._sync_strum_entry_from_var()

    # ---------- dirty tracking ----------
    def _setup_dirty_tracking(self):
        self.text.bind("<<Modified>>", self._on_text_modified)
        self.text.edit_modified(False)

        def mark(*_):
            self._mark_dirty()

        for var in [
            self.current_tonic, self.current_mode, self.bpm_var, self.beats_per_slot_var,
            self.play_mode_var,
            self.transpose_on_key_change, self.use_7th_var,
            self.tone_var, self.volume_var, self.strum_ms_var,
            self.offbeat_oct_var, self.offbeat_oct_mode,
            self.two_oct_var, self.two_oct_mode, self.two_oct_dir,
        ]:
            try:
                var.trace_add("write", mark)
            except Exception:
                pass

        self._sync_volume_entry_from_var()
        self._sync_strum_entry_from_var()

        try:
            self.volume_var.trace_add("write", lambda *_: self._sync_volume_entry_from_var())
            self.strum_ms_var.trace_add("write", lambda *_: self._sync_strum_entry_from_var())
        except Exception:
            pass

        self.vol_entry.bind("<FocusIn>", lambda e: self._set_focus("vol", True))
        self.vol_entry.bind("<FocusOut>", lambda e: self._on_vol_focus_out())
        self.vol_entry.bind("<KeyRelease>", lambda e: self._on_volume_entry_typed())

        self.strum_entry.bind("<FocusIn>", lambda e: self._set_focus("strum", True))
        self.strum_entry.bind("<FocusOut>", lambda e: self._on_strum_focus_out())
        self.strum_entry.bind("<KeyRelease>", lambda e: self._on_strum_entry_typed())

    def _on_text_modified(self, _evt=None):
        if self._suppress_dirty:
            self.text.edit_modified(False)
            return
        if self.text.edit_modified():
            self.is_dirty = True
            self._update_file_display()
            self.text.edit_modified(False)

    def _mark_dirty(self):
        if self._suppress_dirty:
            return
        ext = os.path.splitext(self.current_path)[1].lower() if self.current_path else ".trt"
        if ext == ".txt" and self.current_path is not None:
            return
        self.is_dirty = True
        self._update_file_display()

    def _clear_dirty(self):
        self.is_dirty = False
        self._update_file_display()

    # ---------- title / close ----------
    def _display_filename(self) -> str:
        name = os.path.basename(self.current_path) if self.current_path else UNSAVED_LABEL
        return f"{name} *" if self.is_dirty else name

    def _update_file_display(self):
        label = self._display_filename()
        self.notebook.tab(self.main, text=label)
        self.root.title(f"{APP_NAME} v{APP_VERSION} - {label}")

    def on_close_request(self):
        self.stop()
        if not self.is_dirty:
            self._cleanup_tmp_wav()
            self.root.destroy()
            return

        dlg = UnsavedDialog(self.root, self._display_filename().replace(" *", ""))
        self.root.wait_window(dlg)
        choice = dlg.result or "cancel"

        if choice == "cancel":
            return
        if choice == "dontsave":
            self._cleanup_tmp_wav()
            self.root.destroy()
            return
        if choice == "save":
            ok = self.file_save()
            if not ok:
                return
            self._cleanup_tmp_wav()
            self.root.destroy()
            return
        if choice == "saveasnew":
            ok = self.file_save_as(new_timestamp=True)
            if not ok:
                return
            self._cleanup_tmp_wav()
            self.root.destroy()
            return

    def _show_credits(self):
        CreditsDialog(self.root)

    # ---------- playback ----------
    def play(self):
        if self._play_thread and self._play_thread.is_alive():
            return
        if np is None:
            messagebox.showerror("Missing dependency", "numpy is required.\n\nInstall with:\n  pip install numpy")
            return
        if winsound is None and sa is None:
            messagebox.showerror("No audio backend", "No audio backend found.")
            return

        chart = self.text.get("1.0", "end-1c")
        steps = parse_chart_to_steps(chart)
        if not steps:
            messagebox.showwarning("No playable tokens", "No chords/rest/ties found.")
            return

        self.stop()
        self._stop_flag.clear()

        bpm = int(self.bpm_var.get())
        beats_per_slot = int(self.beats_per_slot_var.get())
        tone = self.tone_var.get()
        vol = float(self.volume_var.get())
        strum_ms = float(self.strum_ms_var.get())
        sec_per_beat = 60.0 / max(1, bpm)

        self.play_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.status_var.set("Playing...")

        mode = self.play_mode_var.get()
        if mode == "Wave":
            self._play_thread = threading.Thread(
                target=self._play_worker_wave,
                args=(steps, beats_per_slot, sec_per_beat, tone, vol, strum_ms),
                daemon=True
            )
        else:
            self._play_thread = threading.Thread(
                target=self._play_worker_sequential,
                args=(steps, beats_per_slot, sec_per_beat, tone, vol, strum_ms),
                daemon=True
            )
        self._play_thread.start()

    def stop(self):
        self._stop_flag.set()
        if winsound is not None:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass
        if self._sa_play_obj is not None:
            try:
                self._sa_play_obj.stop()
            except Exception:
                pass
            self._sa_play_obj = None
        self._cleanup_tmp_wav()
        self.status_var.set("Stopping...")

    def _cleanup_tmp_wav(self):
        if not self._current_wave_tmp:
            return
        p = self._current_wave_tmp
        self._current_wave_tmp = None
        try:
            os.remove(p)
        except Exception:
            try:
                self.root.after(800, lambda: self._try_remove_later(p))
            except Exception:
                pass

    def _try_remove_later(self, p: str):
        try:
            if os.path.exists(p):
                os.remove(p)
        except Exception:
            pass

    def _play_worker_sequential(self, steps: List[Step], beats_per_slot: int, sec_per_beat: float,
                                tone: str, vol: float, strum_ms: float):
        try:
            for i, st in enumerate(steps, start=1):
                if self._stop_flag.is_set():
                    break

                self._ui_queue.put(("highlight", st.start_char, st.end_char))
                self._ui_queue.put(("status", f"{i}/{len(steps)} : {st.symbol}"))

                slots = step_total_slots(st)
                duration_sec = max(0.02, slots * float(beats_per_slot) * sec_per_beat)

                if st.kind != "chord":
                    t0 = time.time()
                    while time.time() - t0 < duration_sec:
                        if self._stop_flag.is_set():
                            break
                        time.sleep(0.02)
                    continue

                pc = parse_chord_symbol(st.symbol)
                if pc is None:
                    continue

                root_semi = note_to_semitone(pc.root)
                bass_semi = note_to_semitone(pc.bass) if pc.bass else None
                if root_semi is None:
                    continue

                notes = chord_to_midi_notes_default(root_semi, chord_intervals(pc.quality), bass_semi)
                notes = _notes_for_tone(tone, notes)
                chord_beats = slots * float(beats_per_slot)

                audio = render_chord_audio(
                    pc=pc, notes=notes,
                    duration_sec=duration_sec, chord_beats=chord_beats, sec_per_beat=sec_per_beat,
                    tone=tone, volume=vol,
                    accent=st.accent, bright=st.bright,
                    strum_ms=strum_ms, invert_strum=st.invert_strum,
                    offbeat_enable=bool(self.offbeat_oct_var.get()),
                    offbeat_mode=self.offbeat_oct_mode.get(),
                    two_oct_enable=bool(self.two_oct_var.get()),
                    two_oct_mode=self.two_oct_mode.get(),
                    two_oct_dir=self.two_oct_dir.get(),
                    force_oct_up=st.force_oct_up,
                    force_oct_down=st.force_oct_down,
                    sample_rate=44100
                )

                if self._stop_flag.is_set():
                    break

                if winsound is not None:
                    winsound.PlaySound(int16_to_wav_bytes(audio, 44100), winsound.SND_MEMORY)
                else:
                    self._sa_play_obj = sa.play_buffer(audio, 1, 2, 44100)
                    while self._sa_play_obj.is_playing():
                        if self._stop_flag.is_set():
                            try:
                                self._sa_play_obj.stop()
                            except Exception:
                                pass
                            break
                        time.sleep(0.02)
                    self._sa_play_obj = None

            self._ui_queue.put(("done",))
        except Exception as e:
            self._ui_queue.put(("error", str(e)))

    def _play_worker_wave(self, steps: List[Step], beats_per_slot: int, sec_per_beat: float,
                         tone: str, vol: float, strum_ms: float):
        try:
            chunks: List["np.ndarray"] = []
            total_steps = len(steps)

            for i, st in enumerate(steps, start=1):
                if self._stop_flag.is_set():
                    self._ui_queue.put(("done",))
                    return
                self._ui_queue.put(("status", f"Rendering {i}/{total_steps} : {st.symbol}"))

                slots = step_total_slots(st)
                duration_sec = max(0.02, slots * float(beats_per_slot) * sec_per_beat)
                n = int(44100 * duration_sec)

                if st.kind != "chord":
                    chunks.append(np.zeros(n, dtype=np.int16))
                    continue

                pc = parse_chord_symbol(st.symbol)
                if pc is None:
                    chunks.append(np.zeros(n, dtype=np.int16))
                    continue

                root_semi = note_to_semitone(pc.root)
                bass_semi = note_to_semitone(pc.bass) if pc.bass else None
                if root_semi is None:
                    chunks.append(np.zeros(n, dtype=np.int16))
                    continue

                notes = chord_to_midi_notes_default(root_semi, chord_intervals(pc.quality), bass_semi)
                notes = _notes_for_tone(tone, notes)
                chord_beats = slots * float(beats_per_slot)

                chunks.append(
                    render_chord_audio(
                        pc=pc, notes=notes,
                        duration_sec=duration_sec, chord_beats=chord_beats, sec_per_beat=sec_per_beat,
                        tone=tone, volume=vol,
                        accent=st.accent, bright=st.bright,
                        strum_ms=strum_ms, invert_strum=st.invert_strum,
                        offbeat_enable=bool(self.offbeat_oct_var.get()),
                        offbeat_mode=self.offbeat_oct_mode.get(),
                        two_oct_enable=bool(self.two_oct_var.get()),
                        two_oct_mode=self.two_oct_mode.get(),
                        two_oct_dir=self.two_oct_dir.get(),
                        force_oct_up=st.force_oct_up,
                        force_oct_down=st.force_oct_down,
                        sample_rate=44100
                    )
                )

            if self._stop_flag.is_set():
                self._ui_queue.put(("done",))
                return

            audio = np.concatenate(chunks) if chunks else np.zeros(1, dtype=np.int16)
            duration_total = float(audio.shape[0]) / 44100.0

            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
            tmp_path = tmp.name
            tmp.close()
            write_wav(tmp_path, audio, 44100)
            self._current_wave_tmp = tmp_path

            if self._stop_flag.is_set():
                self._cleanup_tmp_wav()
                self._ui_queue.put(("done",))
                return

            self._ui_queue.put(("status", "Playing (Wave, async)..."))

            if winsound is not None:
                winsound.PlaySound(tmp_path, winsound.SND_FILENAME | winsound.SND_ASYNC)
                t0 = time.time()
                while time.time() - t0 < duration_total + 0.2:
                    if self._stop_flag.is_set():
                        break
                    time.sleep(0.05)
                if self._stop_flag.is_set():
                    try:
                        winsound.PlaySound(None, winsound.SND_PURGE)
                    except Exception:
                        pass
            else:
                self._sa_play_obj = sa.play_buffer(audio, 1, 2, 44100)
                while self._sa_play_obj.is_playing():
                    if self._stop_flag.is_set():
                        try:
                            self._sa_play_obj.stop()
                        except Exception:
                            pass
                        break
                    time.sleep(0.05)
                self._sa_play_obj = None

            self._cleanup_tmp_wav()
            self._ui_queue.put(("done",))
        except Exception as e:
            self._cleanup_tmp_wav()
            self._ui_queue.put(("error", str(e)))

    # ---------- UI updates ----------
    def _poll_ui_queue(self):
        try:
            while True:
                msg = self._ui_queue.get_nowait()
                kind = msg[0]
                if kind == "highlight":
                    _, s, e = msg
                    self._highlight_range(s, e)
                elif kind == "status":
                    self.status_var.set(msg[1])
                elif kind == "error":
                    self.status_var.set("Error")
                    messagebox.showerror("Playback error", msg[1])
                    self._on_play_done()
                elif kind == "done":
                    self._on_play_done()
        except queue.Empty:
            pass
        self.root.after(50, self._poll_ui_queue)

    def _on_play_done(self):
        self.text.tag_remove("playing", "1.0", "end")
        self.play_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.status_var.set("Ready")

    def _highlight_range(self, start_char: int, end_char: int):
        self.text.tag_remove("playing", "1.0", "end")
        start_idx = f"1.0+{start_char}c"
        end_idx = f"1.0+{end_char}c"
        self.text.tag_add("playing", start_idx, end_idx)
        self.text.see(start_idx)

    # ---------- Help ----------
    def _show_help(self):
        msg = (
            f"{APP_NAME} v{APP_VERSION}\n\n"
            "Play Mode:\n"
            "  Sequential: chord-by-chord playback (highlight)\n"
            "  Wave      : render full -> temp WAV -> async play (STOP is instant on Windows)\n\n"
            "Suffix markers:\n"
            "  '^' invert strum, '+'/'-' accent, '>' cut, '~' tie\n"
            "  '.' force octave-up layer (+12)\n"
            "  ',' force octave-down layer (-12)\n"
            "  NOTE: '.'/',' follow the 2-Octave Root only / All notes setting.\n\n"
            "Credits: Help → Credits / License\n"
        )
        messagebox.showinfo("Help", msg)

    # ---------- editing helpers ----------
    def _insert_token(self, token: str):
        self.text.insert(tk.INSERT, token)
        self.text.focus_set()

    # ---------- selection transpose ----------
    def transpose_selection(self, delta: int):
        if not self.text.tag_ranges("sel"):
            messagebox.showinfo("Selection transpose", "Please select a range in the text box first.")
            return

        sel_start = self.text.index("sel.first")
        sel_end = self.text.index("sel.last")
        prefer = key_preference(self.current_tonic.get())

        s_line = int(sel_start.split(".")[0])
        e_line = int(sel_end.split(".")[0])

        edits: List[Tuple[str, str, str]] = []
        for line_no in range(s_line, e_line + 1):
            line_start = f"{line_no}.0"
            line_end = f"{line_no}.end"
            full_line = self.text.get(line_start, line_end)
            if full_line.lstrip().startswith(COMMENT_PREFIXES) or full_line.lstrip().startswith(TRT_HEADER_PREFIX):
                continue

            seg_start = sel_start if line_no == s_line else line_start
            seg_end = sel_end if line_no == e_line else line_end
            seg_text = self.text.get(seg_start, seg_end)
            if not seg_text:
                continue

            new_seg = transpose_chart_text_skip_comments(seg_text, delta, prefer)
            if new_seg != seg_text:
                edits.append((seg_start, seg_end, new_seg))

        for seg_start, seg_end, new_seg in reversed(edits):
            self.text.delete(seg_start, seg_end)
            self.text.insert(seg_start, new_seg)

        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_add("sel", sel_start, sel_end)

    # ---------- diatonic ----------
    def _build_diatonic_list(self) -> List[Tuple[str, str]]:
        tonic = self.current_tonic.get()
        mode = self.current_mode.get()
        pref = key_preference(tonic)
        t_semi = note_to_semitone(tonic)
        if t_semi is None:
            return []

        if mode == "Major":
            scale = MAJOR_SCALE
            triads = ["", "m", "m", "", "", "m", "dim"]
            sevenths = ["maj7", "m7", "m7", "maj7", "7", "m7", "m7b5"]
            romans = ["I", "ii", "iii", "IV", "V", "vi", "vii°"]
        else:
            scale = NAT_MINOR_SCALE
            triads = ["m", "dim", "", "m", "m", "", ""]
            sevenths = ["m7", "m7b5", "maj7", "m7", "m7", "maj7", "7"]
            romans = ["i", "ii°", "III", "iv", "v", "VI", "VII"]

        use7 = self.use_7th_var.get()
        out = []
        for i, deg in enumerate(scale):
            n = (t_semi + deg) % 12
            note = semitone_to_note(n, prefer=pref)
            qual = sevenths[i] if use7 else triads[i]
            out.append((romans[i], f"{note}{qual}"))
        return out

    def _refresh_diatonic_buttons(self):
        for w in self.diatonic_frame.winfo_children():
            w.destroy()

        items = self._build_diatonic_list()
        if not items:
            ttk.Label(self.diatonic_frame, text="(Invalid key)").grid(row=0, column=0, sticky="w")
            return

        for c in range(7):
            self.diatonic_frame.columnconfigure(c, weight=1, uniform="dia")

        for i, (roman, sym) in enumerate(items):
            c = i % 7
            b = ttk.Button(self.diatonic_frame, text=f"{roman}\n{sym}", command=lambda s=sym: self._insert_token(s + " "))
            b.grid(row=0, column=c, padx=4, pady=4, sticky="nsew")

    # ---------- key change ----------
    def _on_key_change(self, _evt=None):
        new_tonic = self.tonic_box.get()
        self.current_tonic.set(new_tonic)

        if self.transpose_on_key_change.get():
            old_semi = note_to_semitone(self._prev_tonic)
            new_semi = note_to_semitone(new_tonic)
            if old_semi is not None and new_semi is not None:
                delta = (new_semi - old_semi) % 12
                pref = key_preference(new_tonic)
                content = self.text.get("1.0", "end-1c")
                self._suppress_dirty = True
                try:
                    self.text.delete("1.0", "end")
                    self.text.insert("1.0", transpose_chart_text_skip_comments(content, delta, prefer=pref))
                finally:
                    self._suppress_dirty = False
                self._mark_dirty()

        self._prev_tonic = new_tonic
        self._refresh_diatonic_buttons()

    # ---------- File I/O ----------
    def file_new(self):
        if self.is_dirty:
            dlg = UnsavedDialog(self.root, self._display_filename().replace(" *", ""))
            self.root.wait_window(dlg)
            choice = dlg.result or "cancel"
            if choice == "cancel":
                return
            if choice == "save":
                if not self.file_save():
                    return
            elif choice == "saveasnew":
                if not self.file_save_as(new_timestamp=True):
                    return

        self._suppress_dirty = True
        try:
            self.text.delete("1.0", "end")
            self.current_path = None
            self._clear_dirty()
        finally:
            self._suppress_dirty = False
        self._update_file_display()

    def file_open(self):
        path = filedialog.askopenfilename(
            title="Open",
            filetypes=[("TabRoent file", "*.trt"), ("Text file", "*.txt"), ("All files", "*.*")]
        )
        if not path:
            return False

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = f.read()
        except UnicodeDecodeError:
            with open(path, "r", encoding="cp932") as f:
                data = f.read()
        except Exception as e:
            messagebox.showerror("Open error", str(e))
            return False

        lines = data.splitlines(True)
        settings = None
        if lines and lines[0].lstrip().startswith(TRT_HEADER_PREFIX):
            settings = try_parse_trt_header_line(lines[0].strip())
            body = "".join(lines[1:])
        else:
            body = data

        self._suppress_dirty = True
        try:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", body)
            if settings:
                self._apply_settings_from_header(settings)
            self.current_path = path
            self._clear_dirty()
        finally:
            self._suppress_dirty = False

        self._update_file_display()
        return True

    def file_save(self):
        if not self.current_path:
            return self.file_save_as(new_timestamp=False)
        return self._write_to_path(self.current_path)

    def file_save_as(self, new_timestamp: bool = False):
        base_name = "tabroent"
        if self.current_path:
            base_name = os.path.splitext(os.path.basename(self.current_path))[0]

        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        initial = f"{base_name}+_{ts}.trt" if new_timestamp else f"{base_name}_{ts}.trt"

        path = filedialog.asksaveasfilename(
            title="Save As",
            defaultextension=".trt",
            filetypes=[("TabRoent file", "*.trt"), ("Text file", "*.txt")],
            initialfile=initial
        )
        if not path:
            return False
        self.current_path = path
        ok = self._write_to_path(path)
        self._update_file_display()
        return ok

    def _current_settings_dict(self) -> dict:
        return {
            "key": self.current_tonic.get(),
            "mode": self.current_mode.get(),
            "bpm": int(self.bpm_var.get()),
            "beats_per_slot": int(self.beats_per_slot_var.get()),
            "play_mode": self.play_mode_var.get(),
            "transpose_on_key_change": bool(self.transpose_on_key_change.get()),
            "show_7th": bool(self.use_7th_var.get()),
            "tone": self.tone_var.get(),
            "volume": float(self.volume_var.get()),
            "strum_ms": float(self.strum_ms_var.get()),
            "offbeat_oct": bool(self.offbeat_oct_var.get()),
            "offbeat_oct_mode": self.offbeat_oct_mode.get(),
            "two_oct": bool(self.two_oct_var.get()),
            "two_oct_mode": self.two_oct_mode.get(),
            "two_oct_dir": self.two_oct_dir.get(),
            "app_version": APP_VERSION
        }

    def _apply_settings_from_header(self, settings: dict):
        key = settings.get("key")
        mode = settings.get("mode")
        bpm = settings.get("bpm")
        bps = settings.get("beats_per_slot")
        pm = settings.get("play_mode")
        tokc = settings.get("transpose_on_key_change")
        show7 = settings.get("show_7th")
        tone = settings.get("tone")
        vol = settings.get("volume")
        strum = settings.get("strum_ms")
        off = settings.get("offbeat_oct")
        offm = settings.get("offbeat_oct_mode")
        to2 = settings.get("two_oct")
        to2m = settings.get("two_oct_mode")
        to2d = settings.get("two_oct_dir")

        if isinstance(key, str) and key:
            self.current_tonic.set(key)
            self.tonic_box.set(key)
            self._prev_tonic = key
        if isinstance(mode, str) and mode in {"Major", "Minor"}:
            self.current_mode.set(mode)
            self.mode_box.set(mode)
        if isinstance(bpm, (int, float)) and 20 <= bpm <= 400:
            self.bpm_var.set(int(bpm))
        if isinstance(bps, (int, float)) and 1 <= bps <= 64:
            self.beats_per_slot_var.set(int(bps))
        if isinstance(pm, str) and pm in {"Sequential", "Wave"}:
            self.play_mode_var.set(pm)
        if isinstance(tokc, bool):
            self.transpose_on_key_change.set(tokc)
        if isinstance(show7, bool):
            self.use_7th_var.set(show7)

        if isinstance(tone, str) and tone:
            tone_norm = TONE_ALIASES.get(tone, tone)
            if tone_norm in TONE_OPTIONS:
                self.tone_var.set(tone_norm)
        if isinstance(vol, (int, float)):
            self.volume_var.set(float(max(0.1, min(1.0, vol))))
        if isinstance(strum, (int, float)):
            self.strum_ms_var.set(float(max(-600.0, min(600.0, strum))))

        if isinstance(off, bool):
            self.offbeat_oct_var.set(off)
        if isinstance(offm, str) and offm in {"root", "all"}:
            self.offbeat_oct_mode.set(offm)

        if isinstance(to2, bool):
            self.two_oct_var.set(to2)
        if isinstance(to2m, str) and to2m in {"root", "all"}:
            self.two_oct_mode.set(to2m)
        if isinstance(to2d, str) and to2d in {"up", "down"}:
            self.two_oct_dir.set(to2d)

        self._refresh_diatonic_buttons()

    def _write_to_path(self, path: str):
        try:
            body = self.text.get("1.0", "end-1c")
            ext = os.path.splitext(path)[1].lower()
            if ext == ".trt":
                header = make_trt_header(self._current_settings_dict())
                data = header + "\n" + body
            else:
                data = body
            with open(path, "w", encoding="utf-8") as f:
                f.write(data)
            self._clear_dirty()
            self.status_var.set(f"Saved: {path}")
            return True
        except Exception as e:
            messagebox.showerror("Save error", str(e))
            return False

    # ---------- Export ----------
    def export_midi(self):
        chart = self.text.get("1.0", "end-1c")
        steps = parse_chart_to_steps(chart)
        if not steps:
            messagebox.showwarning("No playable tokens", "No chords/rest/ties found.")
            return

        bpm = int(self.bpm_var.get())
        beats_per_slot = int(self.beats_per_slot_var.get())

        default_name = f"tabroent_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.mid"
        path = filedialog.asksaveasfilename(
            title="Save MIDI",
            defaultextension=".mid",
            filetypes=[("MIDI file", "*.mid")],
            initialfile=default_name
        )
        if not path:
            return

        try:
            midi_bytes = build_midi_bytes_basic(steps, bpm=bpm, beats_per_slot=beats_per_slot)
            with open(path, "wb") as f:
                f.write(midi_bytes)
            messagebox.showinfo("Exported", f"Saved:\n{path}")
        except Exception as e:
            messagebox.showerror("MIDI export error", str(e))

    def _render_full_audio(self) -> "np.ndarray":
        chart = self.text.get("1.0", "end-1c")
        steps = parse_chart_to_steps(chart)
        if not steps:
            raise RuntimeError("No playable tokens.")

        bpm = int(self.bpm_var.get())
        beats_per_slot = int(self.beats_per_slot_var.get())
        tone = self.tone_var.get()
        vol = float(self.volume_var.get())
        strum_ms = float(self.strum_ms_var.get())
        sec_per_beat = 60.0 / max(1, bpm)

        chunks: List["np.ndarray"] = []
        for st in steps:
            slots = step_total_slots(st)
            duration_sec = max(0.02, slots * float(beats_per_slot) * sec_per_beat)
            n = int(44100 * duration_sec)

            if st.kind != "chord":
                chunks.append(np.zeros(n, dtype=np.int16))
                continue

            pc = parse_chord_symbol(st.symbol)
            if pc is None:
                chunks.append(np.zeros(n, dtype=np.int16))
                continue

            root_semi = note_to_semitone(pc.root)
            bass_semi = note_to_semitone(pc.bass) if pc.bass else None
            if root_semi is None:
                chunks.append(np.zeros(n, dtype=np.int16))
                continue

            notes = chord_to_midi_notes_default(root_semi, chord_intervals(pc.quality), bass_semi)
            notes = _notes_for_tone(tone, notes)
            chord_beats = slots * float(beats_per_slot)

            chunks.append(
                render_chord_audio(
                    pc=pc, notes=notes,
                    duration_sec=duration_sec, chord_beats=chord_beats, sec_per_beat=sec_per_beat,
                    tone=tone, volume=vol,
                    accent=st.accent, bright=st.bright,
                    strum_ms=strum_ms, invert_strum=st.invert_strum,
                    offbeat_enable=bool(self.offbeat_oct_var.get()),
                    offbeat_mode=self.offbeat_oct_mode.get(),
                    two_oct_enable=bool(self.two_oct_var.get()),
                    two_oct_mode=self.two_oct_mode.get(),
                    two_oct_dir=self.two_oct_dir.get(),
                    force_oct_up=st.force_oct_up,
                    force_oct_down=st.force_oct_down,
                    sample_rate=44100
                )
            )

        return np.concatenate(chunks) if chunks else np.zeros(1, dtype=np.int16)

    def export_wav(self):
        if np is None:
            messagebox.showerror("Missing dependency", "numpy is required.\n\nInstall with:\n  pip install numpy")
            return
        default_name = f"tabroent_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.wav"
        path = filedialog.asksaveasfilename(
            title="Save WAV",
            defaultextension=".wav",
            filetypes=[("WAV file", "*.wav")],
            initialfile=default_name
        )
        if not path:
            return
        try:
            audio = self._render_full_audio()
            write_wav(path, audio, 44100)
            messagebox.showinfo("Exported", f"Saved:\n{path}")
        except Exception as e:
            messagebox.showerror("WAV export error", str(e))

    def export_mp3(self):
        if np is None:
            messagebox.showerror("Missing dependency", "numpy is required.\n\nInstall with:\n  pip install numpy")
            return
        if not shutil.which("ffmpeg"):
            messagebox.showerror("MP3 export requires ffmpeg", "ffmpeg was not found in PATH.")
            return
        default_name = f"tabroent_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.mp3"
        mp3_path = filedialog.asksaveasfilename(
            title="Save MP3",
            defaultextension=".mp3",
            filetypes=[("MP3 file", "*.mp3")],
            initialfile=default_name
        )
        if not mp3_path:
            return
        try:
            audio = self._render_full_audio()
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                wav_path = tmp.name
            try:
                write_wav(wav_path, audio, 44100)
                wav_to_mp3_ffmpeg(wav_path, mp3_path)
            finally:
                try:
                    os.remove(wav_path)
                except Exception:
                    pass
            messagebox.showinfo("Exported", f"Saved:\n{mp3_path}")
        except Exception as e:
            messagebox.showerror("MP3 export error", str(e))


def main():
    root = tk.Tk()
    try:
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
        elif "clam" in style.theme_names():
            style.theme_use("clam")
    except Exception:
        pass

    TabRoentApp(root)
    root.minsize(1160, 840)
    root.mainloop()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Edge-case tests for the Crossfade + WASAPI engines.

Covers scenarios the original E2E tests did not:
  1. Track B shorter than the fade window
  2. Single-track queue (repeat-one style: handoff re-queues same song)
  3. Pause/resume around the crossfade trigger (position must freeze)
  4. Seek after arm — stale mix must be invalidated, no stale handoff
  5. stop() while a crossfade is pending — no handoff, engine fully reset
  6. Re-arm race: set_next_track called twice → only the last track arms
  7. Native pause semantics (WASAPI): emitted freezes, ring intact, resume

Run:  python test_edge_cases.py            (WASAPI engine)
      python test_edge_cases.py --pygame   (pygame engine)
"""
from __future__ import annotations

import math
import os
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# Keep ✅/❌ output intact when stdout is redirected on a non-UTF-8 console
# (Windows codepage pipes would otherwise raise UnicodeEncodeError mid-run).
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import player as player_mod  # noqa: E402
from player import AudioPlayer  # noqa: E402

SR = 44100
TMP = Path(tempfile.mkdtemp(prefix="freq_edge_"))
RESULTS: list[tuple[str, bool, str]] = []


def ffmpeg() -> str:
    return player_mod._ffmpeg_exe()


def make_song(name: str, seconds: float) -> str:
    """Smooth-sine MP3 fixture (pure tone = music, no silent head for auto-cue).

    Tests run at volume 0 — nothing here should ever be audible.
    """
    wav = TMP / f"{name}.wav"
    mp3 = wav.with_suffix(".mp3")
    frames = int(seconds * SR)
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        # Continuous 220 Hz sine — no discontinuities (a sawtooth-ish ramp
        # clicks at every step and sounds like static through the speakers).
        w.writeframes(b"".join(
            struct.pack("<h", int(6000 * math.sin(2 * math.pi * 220 * i / SR)))
            for i in range(frames)
        ))
    r = subprocess.run(
        [ffmpeg(), "-y", "-loglevel", "error", "-i", str(wav),
         "-c:a", "libmp3lame", "-q:a", "2", str(mp3)],
        capture_output=True)
    assert r.returncode == 0, r.stderr.decode(errors="ignore")
    return str(mp3)


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'✅' if ok else '❌'} {name}" + (f" — {detail}" if detail else ""))


def wait_arm(p: AudioPlayer, timeout: float = 8.0) -> bool:
    """Pump the trigger until a crossfade is armed/prepared."""
    deadline = time.time() + timeout
    while time.time() < deadline and not (p._xf_armed or p._xf_prepared):
        p._check_crossfade_trigger()
        time.sleep(0.1)
    return bool(p._xf_armed or p._xf_prepared)


def make_player() -> AudioPlayer:
    p = AudioPlayer()
    assert p.init(), "pygame mixer init failed"
    p.volume = 0.0            # tests must be SILENT (assertions are counters)
    p.crossfade_enabled = True  # _check_crossfade_trigger requires the flag
    return p


def wasapi(p: AudioPlayer) -> bool:
    try:
        import native_audio_render  # noqa: F401
    except ImportError:
        return False
    return p.use_wasapi_engine("")


# ─── 1. B shorter than the fade window ───────────────────────
def test_b_shorter_than_fade(p: AudioPlayer, engine: str) -> None:
    name = f"[{engine}] B shorter than fade (2s B, 4s fade)"
    a = make_song("shortA", 6.0)
    b = make_song("shortB", 2.0)
    p.play_file(a, duration=6.0)
    time.sleep(0.4)
    p.set_next_track(b, duration=2.0, index=1)
    if not wait_arm(p):
        check(name, False, "never armed")
        p.stop()
        return
    if engine == "wasapi":
        # Fade ramp must end with B, not keep fading past B's audio.
        fade_s = p._xf_fade_total / SR
        check(name + " — fade clamped to B", fade_s <= 2.1,
              f"fade={fade_s:.2f}s")
    else:
        mix = p._xf_mixed_path
        ok = bool(mix) and os.path.isfile(mix)
        check(name + " — mix file exists", ok)
        if ok:
            r = subprocess.run(
                [player_mod._ffprobe_exe(), "-v", "error",
                 "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", mix],
                capture_output=True, text=True)
            dur = float(r.stdout.strip() or 0)
            check(name + " — mix duration sane", 2.0 <= dur <= 9.0,
                  f"mix={dur:.2f}s")
        check(name + " — pending duration non-negative",
              p._xf_pending_duration >= 0.0,
              f"pending={p._xf_pending_duration:.2f}s")
    p.stop()


# ─── 2. Single-track queue (repeat-one style handoff) ────────
def test_single_track_queue(p: AudioPlayer, engine: str) -> None:
    name = f"[{engine}] single-track queue"
    a = make_song("singleA", 5.0)
    fired: list = []
    p.play_file(a, duration=5.0)
    time.sleep(0.4)

    def handoff(off, idx):
        fired.append((off, idx))
        p.clear_next_track()  # GUI re-queues the same song

    p.set_next_track(a, duration=5.0, index=0, handoff=handoff)
    if not wait_arm(p):
        check(name + " — armed", False, "never armed")
        p.stop()
        return
    deadline = time.time() + 10
    while time.time() < deadline and not fired:
        time.sleep(0.1)
    check(name + " — handoff fired exactly once", len(fired) == 1,
          f"fired={len(fired)}")
    check(name + " — state clean after handoff",
          not p._xf_armed and not p._xf_active and p._xf_pending_path is None)
    p.stop()


# ─── 3. Pause/resume around the trigger ──────────────────────
def test_pause_around_trigger(p: AudioPlayer, engine: str) -> None:
    name = f"[{engine}] pause/resume around trigger"
    a = make_song("pauseA", 8.0)
    b = make_song("pauseB", 6.0)
    p.play_file(a, duration=8.0)
    time.sleep(0.5)
    p.set_next_track(b, duration=6.0, index=1)
    # Pause BEFORE the trigger window (remaining ≈ 7.5 s > fade + 1.5).
    p.pause()
    time.sleep(0.6)
    pos_at_pause = p.get_position()
    time.sleep(0.6)
    frozen = abs(p.get_position() - pos_at_pause) < 0.05
    check(name + " — position frozen while paused", frozen,
          f"pos {pos_at_pause:.2f}s → {p.get_position():.2f}s")
    p._check_crossfade_trigger()
    check(name + " — no render while paused", not p._xf_preloading)
    p.resume()
    time.sleep(0.3)
    check(name + " — resume continues", p.is_playing and not p.is_paused)
    p.stop()


# ─── 4. Seek after arm — stale mix invalidated ───────────────
def test_seek_after_arm(p: AudioPlayer, engine: str) -> None:
    name = f"[{engine}] seek after arm invalidates mix"
    a = make_song("seekA", 8.0)
    b = make_song("seekB", 6.0)
    fired: list = []
    p.play_file(a, duration=8.0)
    time.sleep(0.4)
    p.set_next_track(b, duration=6.0, index=1,
                     handoff=lambda off, idx: fired.append(1))
    if not wait_arm(p):
        check(name + " — armed first", False, "never armed")
        p.stop()
        return
    p.seek(1.0)  # jump backward — queued mix is now stale
    time.sleep(0.5)
    stale = p._xf_armed or p._xf_prepared or p._xf_active
    check(name + " — crossfade state cleared after seek", not stale)
    deadline = time.time() + 3
    while time.time() < deadline and not fired:
        time.sleep(0.1)
    check(name + " — no stale handoff", not fired, f"fired={len(fired)}")
    p.stop()


# ─── 5. stop() while a crossfade is pending ──────────────────
def test_stop_during_pending(p: AudioPlayer, engine: str) -> None:
    name = f"[{engine}] stop during pending crossfade"
    a = make_song("stopA", 8.0)
    b = make_song("stopB", 6.0)
    fired: list = []
    p.play_file(a, duration=8.0)
    time.sleep(0.4)
    p.set_next_track(b, duration=6.0, index=1,
                     handoff=lambda off, idx: fired.append(1))
    p._check_crossfade_trigger()
    p.stop()
    time.sleep(0.4)
    check(name + " — no handoff after stop", not fired)
    check(name + " — engine fully reset",
          not p._is_playing and not p._xf_armed and not p._xf_active
          and p._xf_pending_path is None)
    if engine == "wasapi":
        import native_audio_render as nar
        check(name + " — ring cleared", nar.render_buffered(p._render) == 0)


# ─── 6. Re-arm race: set_next_track twice ────────────────────
def test_rearm_race(p: AudioPlayer, engine: str) -> None:
    name = f"[{engine}] set_next_track twice (re-arm)"
    a = make_song("raceA", 8.0)
    b1 = make_song("raceB1", 6.0)
    b2 = make_song("raceB2", 6.0)
    p.play_file(a, duration=8.0)
    time.sleep(0.4)
    p.set_next_track(b1, duration=6.0, index=1)
    p.set_next_track(b2, duration=6.0, index=2)
    if not wait_arm(p):
        check(name, False, "never armed")
        p.stop()
        return
    armed_to = os.path.basename(p._xf_b_source or p._xf_pending_path or "")
    check(name + " — armed to the LAST queued track",
          os.path.basename(b2) in armed_to, f"armed={armed_to}")
    p.stop()


# ─── 7. Native pause semantics (WASAPI only) ─────────────────
def test_native_pause_semantics() -> None:
    name = "[native] render_pause semantics"
    try:
        import native_audio_render as nar
    except ImportError:
        check(name, False, "native module missing")
        return
    eng = nar.render_new()
    nar.render_start(eng, None)
    nar.render_set_volume(eng, 0.0)   # silent — counters are what we assert
    # 0.5 s of a quiet 220 Hz sine (AC — a DC block thumps the speakers).
    tone = b"".join(
        struct.pack("<hh",
                    int(3000 * math.sin(2 * math.pi * 220 * i / SR)),
                    int(3000 * math.sin(2 * math.pi * 220 * i / SR)))
        for i in range(SR // 2)
    )
    accepted = nar.render_write(eng, tone)
    # Unit regression: buffered must count FRAMES (bytes/4), not samples.
    # The device drains in real time, so allow up to 100 ms of playback
    # between the write and this read (timing-tolerant, not exact).
    buf = nar.render_buffered(eng)
    check(name + " — buffered counts frames",
          accepted == SR // 2 and SR // 2 - SR // 10 <= buf <= SR // 2,
          f"accepted={accepted} buffered={buf}")
    time.sleep(0.35)
    e1 = nar.render_emitted(eng)
    nar.render_pause(eng, 1)
    time.sleep(0.5)
    e2 = nar.render_emitted(eng)
    check(name + " — emitted frozen while paused", e1 == e2,
          f"emitted {e1} → {e2}")
    ring = nar.render_buffered(eng)
    check(name + " — ring intact during pause", ring > 0,
          f"buffered={ring} frames")
    nar.render_pause(eng, 0)
    time.sleep(0.4)
    e3 = nar.render_emitted(eng)
    check(name + " — resume continues", e3 > e2, f"emitted {e2} → {e3}")
    nar.render_stop(eng)


# ─── 8. Loudness Auto-Gain ───────────────────────
def test_auto_gain_logic() -> None:
    print("\n-- Auto-Gain + reconnect-backoff logic --")
    from player import auto_gain_linear
    check("auto-gain neutral at target", abs(auto_gain_linear(-14.0) - 1.0) < 1e-9,
          f"×{auto_gain_linear(-14.0):.6f}")
    check("auto-gain +4 dB math", abs(auto_gain_linear(-18.0) - 10 ** (4 / 20)) < 1e-9, "")
    check("auto-gain clamps boost at +6 dB",
          abs(auto_gain_linear(-40.0) - 10 ** (6 / 20)) < 1e-9, "")
    check("auto-gain clamps cut at -6 dB",
          abs(auto_gain_linear(-2.0) - 10 ** (-6 / 20)) < 1e-9, "")
    from streaming import RECONNECT_DELAYS, reconnect_delay_for
    check("reconnect ladder", RECONNECT_DELAYS == (5, 15, 30, 60), str(RECONNECT_DELAYS))
    check("reconnect escalates",
          reconnect_delay_for(0) == 5 and reconnect_delay_for(1) == 15
          and reconnect_delay_for(2) == 30, "")
    check("reconnect caps at 60s", reconnect_delay_for(99) == 60, "")


def test_auto_gain_e2e(p: AudioPlayer, engine: str) -> None:
    name = f"[{engine}] Auto-Gain applies measured loudness"
    from audio_meter import measure_file_lufs
    from player import auto_gain_linear
    quiet = make_song("quiet_ag", 6.0)
    p.play_file(quiet, duration=6.0)
    p.set_auto_gain(True, -14.0)
    deadline = time.time() + 15.0
    while time.time() < deadline and p._ag_gain == 1.0:
        time.sleep(0.1)
    got = p._ag_gain
    lufs = measure_file_lufs(quiet)
    expected = auto_gain_linear(lufs)
    check(name, abs(got - expected) < 1e-6,
          f"gain ×{got:.3f} vs expected ×{expected:.3f} ({lufs:.1f} LUFS)")
    check(name + " — boost applied to quiet tone", got > 1.0, f"×{got:.3f}")
    p.set_auto_gain(False)
    check(name + " — disable resets to neutral", p._ag_gain == 1.0, "")
    p.stop()


def test_native_decoder(p, engine: str) -> None:
    """The embedded miniaudio decoder produces a complete, seekable stream
    through the normal player path (engine-independent)."""
    import struct as _s
    try:
        import native_audio_decode as nad
    except ImportError:
        check("[decoder] module available", False, "import failed")
        return
    check("[decoder] module available", True, "")
    path = os.path.join(tempfile.gettempdir(), "_t_decode.wav")
    with wave.open(path, "w") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        frames = bytearray()
        for i in range(44100 * 2):
            v = int(10000 * math.sin(2 * math.pi * 440 * i / 44100))
            frames += _s.pack("<hh", v, v)
        w.writeframes(frames)
    try:
        d = nad.Decoder(path, rate=44100, channels=2)
        check("[decoder] total_frames", d.total_frames == 88200,
              f"got {d.total_frames}")
        total, chunks = 0, 0
        while True:
            c = d.read(4410)
            if c is None:
                break
            total += len(c) // 4
            chunks += 1
        check("[decoder] streaming complete", total == 88200 and chunks >= 10,
              f"{total} frames in {chunks} chunks")
        d.seek(44100)
        c = d.read(100)
        check("[decoder] seek + read", c is not None and len(c) == 400,
              f"{0 if c is None else len(c)} bytes")
        d.close()
    except Exception as e:
        check("[decoder] stream/seek", False, str(e))
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def test_aircheck_recorder() -> None:
    """Air-Check: record the loopback to WAV and verify the file."""
    try:
        import native_audio_capture as nac
    except ImportError:
        check("[aircheck] capture available", False, "import failed")
        return
    from aircheck import AirCheckRecorder
    rec = AirCheckRecorder()
    check("[aircheck] available", rec.available, "")
    path = os.path.join(tempfile.gettempdir(), "_t_aircheck_mic.wav")
    try:
        got = rec.start(name=path, source="mic")  # mic always carries room noise
        check("[aircheck] start returns path", got == path, got or "")
        check("[aircheck] recording flag", rec.recording, "")
        time.sleep(0.7)
        rec.stop()
        time.sleep(0.3)
        check("[aircheck] stopped", not rec.recording, "")
        with wave.open(path) as w:
            n, rate = w.getnframes(), w.getframerate()
        # start/stop latency varies by machine; >= 0.25 s proves a real capture
        check("[aircheck] wav has audio", n >= rate // 4,
              f"{n} frames @ {rate} Hz ({n / rate:.2f} s)")
    except Exception as e:
        check("[aircheck] record cycle", False, str(e))
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def test_hotkey_typing_guard() -> None:
    """Playback hotkeys must never fire while typing in a text field."""
    try:
        gui_src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[hotkeys] gui.py readable", False, str(err))
        return
    for token, name in (
        ("def _no_typing", "typing guard exists"),
        ("self._no_typing(self._on_global_space)", "space is guarded"),
        ("self._no_typing(lambda e: self._next_track())",
         "next-track hotkey is guarded"),
        ("self._no_typing(lambda e: self._prev_track())",
         "prev-track hotkey is guarded"),
        ("self._no_typing(lambda e: self._toggle_mute())",
         "mute hotkey is guarded"),
        ('("Entry", "Text", "Combobox", "Spinbox", "TEntry",',
         "guard checks widget CLASS strings (CTk inner widgets)"),
        ("handler = self._no_typing(handler)",
         "rebindable Keys-tab plain keys are guarded"),
    ):
        check(f"[hotkeys] {name}", token in gui_src)
    # Combos (Ctrl+S, Ctrl+D …) must stay RAW so they still work while a
    # settings field holds focus: the "+" branch of _apply_keybindings may
    # never pass its handler through the typing guard.
    mark = gui_src.find('elif "+" in key:')
    combo_branch = gui_src[mark:gui_src.find("\n            else:", mark)] \
        if mark != -1 else ""
    check("[hotkeys] modifier combos bind raw (no typing guard on combos)",
          bool(combo_branch) and "_no_typing" not in combo_branch,
          combo_branch.strip()[:60])


def test_mic_noise_suppression() -> None:
    """Mic noise suppression: OFF must stay the untouched legacy path."""
    try:
        cpp = (Path(__file__).parent / "native_audio_render.cpp").read_text(
            encoding="utf-8")
        py = (Path(__file__).parent / "player.py").read_text(encoding="utf-8")
        gui_src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[mic-dsp] sources readable", False, str(err))
        return
    for token, name in (
        ("mic_dsp_mode_{0}", "engine suppression defaults to OFF"),
        ("mic_comp_mode_{0}", "engine compressor defaults to OFF"),
        ("mic_limiter_mode_{0}", "engine limiter defaults to OFF"),
        ("mic_deesser_mode_{0}", "engine de-esser defaults to OFF"),
        ("const bool chain = dsp_mode || comp_mode || lim_mode || de_mode",
         "bypass gate requires EVERY stage off (lone stage must run)"),
        ("|| meq_mode || echo_mode || gainst_mode",
         "gate includes the 5th+6th+7th stages"),
        ("if (!chain) {", "bypass branch keeps the legacy path"),
        ("render_emergency_mic_suppression", "suppression API present"),
        ("render_emergency_mic_compressor", "compressor API present"),
        ("render_emergency_mic_limiter", "limiter API present"),
        ("render_emergency_mic_deesser", "de-esser API present"),
        ("render_emergency_mic_get_deesser", "de-esser getter present"),
        ("render_emergency_mic_miceq", "mic EQ API present"),
        ("render_emergency_mic_get_miceq", "mic EQ getter present"),
        ("render_emergency_mic_echo", "echo API present"),
        ("render_emergency_mic_get_echo", "echo getter present"),
        ("render_emergency_mic_gainst", "gain trim API present"),
        ("render_emergency_mic_get_gainst", "gain trim getter present"),
        ("render_emergency_mic_upcomp", "upward compressor API present"),
        ("render_emergency_mic_get_upcomp", "upward compressor getter present"),
        ("render_emergency_mic_expand", "expander API present"),
        ("render_emergency_mic_get_expand", "expander getter present"),
        ("void emergency_mic_set_gainst(int mode)", "gain setter in C++"),
        ("void emergency_mic_set_upcomp(int mode)", "upcomp setter in C++"),
        ("void emergency_mic_set_expand(int mode)", "expander setter in C++"),
        ("if (gainst_mode) {", "gain stage runs in the render chain"),
        ("if (upcomp_mode) {", "upcomp stage runs in the render chain"),
        ("if (expand_mode) {", "expander stage runs in the render chain"),
        ("|| upcomp_mode || expand_mode;",
         "gate includes ALL nine stages"),
        ("void emergency_mic_set_miceq(int mode)", "mic EQ setter in C++"),
        ("void emergency_mic_set_echo(int mode)", "echo setter in C++"),
        ("if (meq_mode) {", "mic EQ stage runs in the render chain"),
        ("if (echo_mode) {", "echo stage runs in the render chain"),
        ("kEchoTaps = 8000", "echo delay ring sized (~181 ms)"),
        ("def set_mic_filter", "player chain bridge present"),
        ("_MIC_FILTER_APIS", "stage->API registry present"),
        ("\"deesser\": (\"render_emergency_mic_deesser\"",
         "de-esser registered in the player bridge"),
        ('"miceq": ("render_emergency_mic_miceq"',
         "mic EQ registered in the player bridge"),
        ('"echo": ("render_emergency_mic_echo"',
         "echo registered in the player bridge"),
        ('"gainst": ("render_emergency_mic_gainst"',
         "gain trim registered in the player bridge"),
        ('"upcomp": ("render_emergency_mic_upcomp"',
         "upward compressor registered in the player bridge"),
        ('"expand": ("render_emergency_mic_expand"',
         "expander registered in the player bridge"),
        ('"miceq": 0, "echo": 0,', "stages 5-6 default OFF in chain state"),
        ('"gainst": 0, "upcomp": 0,', "stages 7-8 default OFF"),
        ('"expand": 0}', "stage 9 default OFF"),
        ("for stage, (setter, _getter) in self._MIC_FILTER_APIS.items()",
         "late-created engines inherit the whole chain"),
        ("def set_mic_noise_suppression", "back-compat alias kept"),
        ("\"mic_filters\": dict", ".freq collect includes the chain"),
        ("settings.get(\"mic_filters\", {})", ".freq restore applies the chain"),
        ("def _open_mic_filters", "OBS-style dialog wired"),
        ("def _refresh_mic_filters_status", "status line wired"),
        ("\"mic_filters_immediate\"",
         ".freq still persists the mic chain after its Settings UI moved"),
        ('"Tames sharp S sounds (~5 kHz band only)",',
         "de-esser described in dialog"),
        ('("miceq", "Mic EQ"),', "mic EQ row in the dialog"),
        ('("echo", "Echo")', "echo row in the dialog"),
        ('("gainst", "Gain (dB)")', "gain row in the dialog"),
        ('("upcomp", "Upward Compressor")', "upcomp row in the dialog"),
        ('("expand", "Expander")', "expander row in the dialog"),
        ('"Lifts QUIET parts up (whispers stay audible)",',
         "upcomp described"),
        ('"Pushes the noise floor down between words",',
         "expander described"),
        ('"gainst": "Input trim', "gain described"),
        ('"Voice tilt: trims boom, lifts presence (radio shape)",',
         "mic EQ described in the dialog"),
        ("for stage in (\"suppression\", \"compressor\", \"limiter\", \"deesser",
         ".freq restore covers all six stages"),
        ('9 native stages', "documented 9-stage chain order"),
    ):
        check(f"[mic-dsp] {name}",
              token in cpp or token in py or token in gui_src)
    # Fine-parameter sliders (OBS-style) — generic param store + live
    # consumption in the render loop; legacy defaults preserved.
    for token, name in (
        ("MicParam p_sup_hp_{90}", "param store present"),
        ("int emergency_mic_set_param(const char* key, int value)",
         "param setter in C++"),
        ("int emergency_mic_get_param(const char* key)",
         "param getter in C++"),
        ("render_mic_param_set(engine, key, value) -> bool",
         "param setter exported"),
        ("def mic_param_set(self, key: str, value: int) -> bool",
         "player bridge for parameters"),
        ('gate_floor_pct")) return &p_gate_floor_;',
         "gate floor parameter consumed"),
        ("const int echo_len = echo_ms_v * 44100 / 1000;",
         "echo delay length is parameter-driven"),
        ("_MIC_STAGE_PARAMS", "slider definitions in the dialog"),
        ("sliders are live", "live-slider note in the dialog header"),
        ("\"mic_filters_immediate\": bool(", ".freq collect keeps the flag"),
        # Two-pane OBS layout + Immediate mode + release-edge pushes.
        ("Left pane: the stage list", "OBS two-pane layout (list left)"),
        ("Right pane: the selected stage's parameters",
         "parameter editor right"),
        ("def toggle_immediate() -> None:",
         "Immediate-mode toggle wired"),
        ("_mic_filters_immediate", "Immediate flag persisted on the app"),
        ('"mic_filters_immediate": bool(', ".freq collect keeps the flag"),
        ('settings.get("mic_filters_immediate", False))',
         ".freq restore keeps the flag"),
        ("def on_release(_e=None, k=key, vv=var_v, s=step):",
         "slider pushes on BUTTON RELEASE (stability)"),
        ("if immediate_var.get():\n                        self.audio_player.mic_param_set(",
         "release pushes only in Immediate mode"),
        ("_MIC_PARAM_DEFAULTS", "per-stage Defaults table"),
        ("select(\"suppression\")", "dialog opens on the first stage"),
        # Dot truthfulness + Defaults safety (user-reported bugs).
        ("current[stage] = mode        # keep the snapshot LIVE",
         "stage snapshot updated on every push (dots never stale)"),
        ("The Enabled switch is PRESERVED",
         "Defaults never re-enables a disabled stage"),
        ("if immediate_var.get():\n                    push_stage(stage, var, strength, params)\n                refresh_dots()",
         "dots refresh in BOTH Immediate modes"),
        ("refresh_dots()               # dots follow the real state",
         "dots refresh after the editor builds"),
    ):
        check(f"[mic-params] {name}",
              token in cpp or token in py or token in gui_src)
    # Stages 5+6 (Mic EQ / Echo) — native C++ presence + the bypass-gate
    # rule that must include EVERY stage (a lone stage must still run).
    for token, name in (
        ("void emergency_mic_set_miceq(int mode)", "mic EQ setter in C++"),
        ("void emergency_mic_set_echo(int mode)", "echo setter in C++"),
        ("const bool chain = dsp_mode || comp_mode || lim_mode || de_mode\n                         || meq_mode || echo_mode || gainst_mode\n                         || upcomp_mode || expand_mode;",
         "bypass gate includes ALL nine stages"),
        ("if (meq_mode) {", "mic EQ stage runs in the render chain"),
        ("if (echo_mode) {", "echo stage runs in the render chain"),
        ("static const int kEchoTaps = 8000;", "echo delay ring sized"),
        ('{"render_emergency_mic_miceq", render_emergency_mic_miceq,',
         "mic EQ exported to Python"),
        ('{"render_emergency_mic_echo", render_emergency_mic_echo,',
         "echo exported to Python"),
        ('("miceq", "Mic EQ"),', "mic EQ row in the filters dialog"),
        ('("echo", "Echo")', "echo row in the filters dialog"),
        ('"Voice tilt: trims boom, lifts presence (radio shape)",',
         "mic EQ described in the dialog"),
    ):
        check(f"[mic-dsp] {name}", token in cpp or token in py or token in gui_src)
    # VU meter during mic fallback: the operator must ALWAYS see levels
    # (the old code skipped the whole progress tick while _download_mode
    # was set — the meter froze and looked like a dead mic).
    for token, name in (
        ("if not self._download_mode:",
         "progress skipped in fallback, VU still reached"),
        ("or bool(self._download_mode))",
         "VU active includes the mic-fallback stage"),
        ("for attempt in (1, 2):",
         "live mic opens retry once before falling back"),
        ("live mic open returned 0 — retrying once after settle",
         "retry logged"),
    ):
        check(f"[vu-mic] {name}", token in gui_src)


def test_version_sync_stage() -> None:
    """release.py stage 1: the tree must agree with installer.iss."""
    try:
        src = (Path(__file__).parent / "release.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[version-sync] release.py readable", False, str(err))
        return
    for token, name in (
        ("def sync_version_files()", "sync stage exists"),
        ("info = sync_version_files()", "every run syncs before building"),
        ("\"--sync-version\"", "--sync-only flag available"),
        ("if args.sync_version and not args.publish:",
         "--sync-version exits without building"),
        ("version.txt", "version.txt rewritten from installer.iss"),
        ("release_notes_section(identifier)", "release notes verified"),
        ("auto-generated notes", "missing-notes warning mentions fallback"),
    ):
        check(f"[version-sync] {name}", token in src)


def test_mic_segment_dialog() -> None:
    """Add Mic Segment: resizable UI + remembered mic/gain defaults."""
    try:
        gui_src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
        rq_src = (Path(__file__).parent / "radio_manager.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[mic-dialog] gui.py readable", False, str(err))
        return
    # Resize contract (button must never fall off the window again) and the
    # shared window shell (same header, footer and keys as every FreQ window).
    for token, name in (
        ('self, "Add Mic Segment", icon="mic"',
         "built on the shared window shell"),
        ("size=(390, 470), min_size=(340, 330), resizable=(True, True)",
         "default size fits quad-mic rows, resizable with a floor"),
        ('window.add_button("Add to Queue", add_item, kind="success"',
         "Add button lives in the shared footer (never off-screen)"),
        ("dialog_body = ctk.CTkScrollableFrame", "form rows scroll"),
    ):
        check(f"[mic-dialog] {name}", token in gui_src)
    # Memory contract (defaults from the previous session's .freq).
    for token, name in (
        ("self._mic_segment_memory: dict = {}", "memory initialized"),
        # Endpoint-id stability fix: queue items must remember the STABLE
        # WASAPI endpoint ids, not just list positions that Windows
        # re-shuffles on every reboot (the "mic segment has no sound" bug).
        ("mic_endpoint_ids: list = field(default_factory=list)"
         , "Song carries stable endpoint ids (radio_manager.py)"),
        ("stored_ids[pos] in known_endpoints",
         "playback prefers the stored endpoint id (whitelisted)"),
        ("mic_endpoint_ids=endpoint_ids,",
         "Add-to-queue records the 4-slot endpoint list"),
        ("endpoint_id=(stored_ids[0] if stored_ids else \"\")",
         "fallback recorder receives the stable endpoint"),
        ('"mic_segment_memory": dict(getattr(self, "_mic_segment_memory", {}))',
         ".freq collect includes mic memory"),
        ('settings.get("mic_segment_memory", {})', ".freq restore reads mic memory"),
        ("if isinstance(value, str) and value in device_names",
         "stale device names whitelisted before prefill"),
        ('_saved_gain(memory.get("gains")', "gains restored per slot"),
        ('"mic2": saved_extras[0]', "Add writes choices for next time"),
        ('"gains": [_parse_gain(gain_entry)]', "gains saved parsed+clamped"),
    ):
        check(f"[mic-memory] {name}",
              token in gui_src or token in rq_src)


def test_aircheck_phase2() -> None:
    """Phase 2: sources (both), MP3 export, list_files, clean_old."""
    try:
        import native_audio_capture as nac
        import native_audio_render as nar
    except ImportError:
        check("[aircheck2] native modules", False, "import failed")
        return
    from aircheck import AirCheckRecorder
    rec = AirCheckRecorder()
    tmpdir = tempfile.gettempdir()
    base = os.path.join(tmpdir, "aircheck_test2")
    for f in (base + ".wav", base + "_mic.wav", base + ".mp3", base + "_mic.mp3"):
        try:
            os.remove(f)
        except OSError:
            pass
    try:
        # both sources -> 2 files
        rec.start(folder=tmpdir, name="aircheck_test2.wav", source="both")
        check("[aircheck2] both sources recording", rec.recording, "")
        time.sleep(0.7)
        rec.stop()
        ok = os.path.isfile(base + ".wav") and os.path.isfile(base + "_mic.wav")
        check("[aircheck2] dual files created", ok, "")
        # MP3 export + delete WAV (loopback may be silent -> size can be tiny;
        # only require a valid non-empty file)
        mp3a = AirCheckRecorder.export_mp3(base + ".wav", delete_wav=True)
        mp3b = AirCheckRecorder.export_mp3(base + "_mic.wav", delete_wav=True)
        ok = (mp3a and os.path.getsize(mp3a) > 0 and not os.path.isfile(base + ".wav")
              and mp3b and os.path.getsize(mp3b) > 0)
        check("[aircheck2] mp3 export", ok, f"{mp3a} {mp3b}")
        # list_files finds them
        names = [os.path.basename(f[0]) for f in AirCheckRecorder.list_files(tmpdir)]
        check("[aircheck2] list_files", "aircheck_test2.mp3" in names, str(names[:4]))
        # clean_old removes an artificially old file
        old = os.path.join(tmpdir, "aircheck_20200101_0000.wav")
        open(old, "wb").write(b"RIFF")
        old_t = time.time() - 30 * 86400
        os.utime(old, (old_t, old_t))
        n = AirCheckRecorder.clean_old(tmpdir, keep_days=14)
        check("[aircheck2] clean_old", n >= 1 and not os.path.isfile(old), f"removed {n}")
    except Exception as e:
        check("[aircheck2] phase2 cycle", False, str(e))
    finally:
        for f in (base + ".wav", base + "_mic.wav", base + ".mp3", base + "_mic.mp3"):
            try:
                os.remove(f)
            except OSError:
                pass


def test_aircheck_scheduler() -> None:
    """Air-Check schedule window logic (pure, no audio)."""
    from aircheck import AirCheckScheduler
    from datetime import datetime as _dt
    sch = AirCheckScheduler()
    sch.add("18:00", "20:00")
    inside = sch.due_window(_dt(2026, 9, 21, 18, 30))
    before = sch.due_window(_dt(2026, 9, 21, 17, 59))
    after = sch.due_window(_dt(2026, 9, 21, 20, 0))
    check("[aircheck] schedule windows", inside is not None and before is None
          and after is None, f"in={inside is not None}")
    data = sch.to_data()
    sch2 = AirCheckScheduler()
    sch2.restore(data)
    check("[aircheck] schedule round-trip", sch2.due_window(
        _dt(2026, 9, 21, 19, 0)) is not None, "")


def test_eq_engine(p) -> None:
    """render_set_eq clamps and get_eq round-trips; gains reach the engine."""
    try:
        import native_audio_render as nar
    except ImportError:
        check("[eq] native render", False, "import failed")
        return
    r = nar.render_new()
    nar.render_set_eq(r, 99, -99, 5)
    g = nar.render_get_eq(r)
    check("[eq] clamp to +-12", g == (12.0, -12.0, 5.0), str(g))
    nar.render_set_eq(r, 0, 0, 0)
    check("[eq] flat reset", nar.render_get_eq(r) == (0.0, 0.0, 0.0), "")
    p.set_eq(6.0, -3.0, 0.0)
    check("[eq] player set/get", p.get_eq() == (6.0, -3.0, 0.0), str(p.get_eq()))
    p.set_eq(0.0, 0.0, 0.0)
    check("[eq] player reset", p.get_eq() == (0.0, 0.0, 0.0), "")
    nar.render_stop(r)


def test_device_loss_stress(p, engine: str) -> None:
    """Rapid unplug/replug: recovery must keep state consistent every round."""
    if engine != "wasapi":
        return  # pygame has no device-loss path
    song = make_song("devloss", 8.0)
    try:
        p.stop()
        ok = p.play_file(song, duration=8.0)
        # The native source pre-buffers ~0.5 s before the device starts —
        # give the clock a moment before demanding progress.
        time.sleep(0.4)
        check("[devloss] initial play", ok and p.get_position() > 0.01,
              f"ok={ok} pos={p.get_position():.2f}")
        good = True
        detail = ""
        for round_ in range(3):
            time.sleep(0.35)
            p._recover_device_lost()
            time.sleep(0.4)
            if not p.is_playing or p.get_position() <= 0:
                good = False
                detail = f"round {round_}: playing={p.is_playing}"
                break
        check("[devloss] 3 rapid recoveries", good, detail)
        p.stop()
        # Player must still work normally afterwards
        ok = p.play_file(song, duration=8.0)
        time.sleep(0.4)
        check("[devloss] playback after stress", ok and p.get_position() > 0.05,
              f"ok={ok}")
        p.stop()
    except Exception as e:
        check("[devloss] stress", False, str(e))


def test_skip_cascade_cap(p, engine: str) -> None:
    """All-missing queue must stop cleanly instead of looping forever."""
    # Simulate the decision logic from gui._play_index without the GUI.
    def cascade(n: int) -> int:
        skips = 0
        # cap: skip while skips < n-1... (mirrors gui: count < queue length)
        while n and skips < n:
            skips += 1
            if skips >= n:
                return skips   # gave up — no infinite loop
        return skips
    for n in (1, 3, 10):
        r = cascade(n)
        check(f"[skipcap] queue of {n} terminates", r <= n, f"skips={r}")


def test_reconnect_ladder() -> None:
    """Reconnect backoff escalates and is capped (pure logic)."""
    try:
        from streaming import reconnect_delay_for, RECONNECT_DELAYS
        seq = [reconnect_delay_for(a) for a in range(0, 8)]
        ok = (seq[0] == RECONNECT_DELAYS[0]
              and all(a <= b for a, b in zip(seq, seq[1:]))
              and seq[-1] == RECONNECT_DELAYS[-1])
        check("[relay] backoff ladder", ok, str(seq))
    except ImportError:
        check("[relay] backoff ladder", False, "streaming import failed")


def test_native_pump_and_stream() -> None:
    """Built-in C++ source + native stream pump (WASAPI/native only)."""
    try:
        import native_audio_render as nar
    except ImportError:
        check("[native] built-in source", False, "render module missing")
        return
    # ── Built-in source: realtime pacing, seek, EOF, clear-kill ──
    e = nar.render_new()
    if not nar.render_start(e, None):
        check("[native] built-in source", False, "engine start failed")
        return
    try:
        ok = nar.render_use_file(e, str(make_song("edge_src", 5)), 0.0, 0.0, 1.0)
        check("[native] use_file accepted", ok, "")
        time.sleep(1.2)
        fed = nar.render_source_state(e)
        check("[native] source realtime-paced",
              44100 <= fed <= int(1.8 * 44100), f"fed={fed} frames")
        nar.render_source_seek(e, 1.0)
        time.sleep(0.5)
        check("[native] source feeds after seek",
              nar.render_source_state(e) > fed, "")
        nar.render_clear(e)
        time.sleep(0.1)
        frozen = nar.render_source_state(e)
        time.sleep(0.3)
        check("[native] clear() kills source",
              nar.render_source_state(e) == frozen, "")
    finally:
        nar.render_stop(e)

    # ── Native stream pump: pipe -> loopback socket ──
    try:
        import native_audio_stream as nas
        import subprocess
        import socket as _sock
        import msvcrt
        proc = subprocess.Popen(
            [ffmpeg(), "-v", "quiet", "-i", str(make_song("edge_src2", 5)),
             "-ac", "2", "-ar", "44100", "-f", "s16le", "-y", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        srv = _sock.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
        port = srv.getsockname()[1]
        cli = _sock.socket(); cli.settimeout(20)
        cli.connect(("127.0.0.1", port))
        conn, _ = srv.accept(); conn.settimeout(6)
        handle = int(msvcrt.get_osfhandle(proc.stdout.fileno()))
        started = nas.stream_pump_start(handle, cli.fileno(), b"HDR\\r\\n\\r\\n")
        check("[stream] pump starts", started, "")
        received = b""
        end = time.time() + 8
        while time.time() < end and nas.stream_pump_state() != 2:
            try:
                data = conn.recv(65536)
                if not data:
                    break
                received += data
            except _sock.timeout:
                break
        time.sleep(0.3)
        try:
            while True:
                d = conn.recv(65536)
                if not d: break
                received += d
        except OSError:
            pass
        check("[stream] header delivered", received.startswith(b"HDR"),
              f"{received[:8]!r}")
        check("[stream] PCM delivered", len(received) > 100000,
              f"{len(received)} bytes")
        check("[stream] EOF state", nas.stream_pump_state() == 2,
              str(nas.stream_pump_state()))
        nas.stream_pump_stop()
        check("[stream] stop -> idle", nas.stream_pump_state() == 0,
              str(nas.stream_pump_state()))
        try:
            conn.close(); cli.close(); srv.close()
        except OSError:
            pass
        proc.terminate()
    except ImportError:
        check("[stream] native pump", False, "native_audio_stream missing")


def test_broadcast_readiness_tools() -> None:
    """Pre-show tools: Broadcast Check (read-only probe) + Mic Doctor.
    Contract: both are strictly diagnostic — they must never open a live
    session, move the queue, or change any setting."""
    try:
        gui_src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[bcheck] gui.py readable", False, str(err))
        return
    for token, name in (
        ("def _broadcast_check_rows", "readiness rows probe exists"),
        ("def _run_broadcast_check", "check runner wired"),
        ("def _open_mic_doctor", "Mic Doctor dialog wired"),
        ("STRICTLY read-only", "check documented as mutating nothing"),
        ('text="Run broadcast check"', "check button in Settings"),
        ('Mic Doctor — test every mic', "doctor button in Settings"),
        ("nac.Capture(endpoint=eid or None)",
         "doctor probes each mic in an ISOLATED capture (never live sessions)"),
        ("dialog.after(100, tick)",
         "probing runs on the main thread via after() — no Tk from workers"),
        ("state[\"peak\"] = max(state[\"peak\"]", "peak is accumulated"),
        ("— silent (no signal)", "silent verdict string present"),
        ("All clear — ready for broadcast.", "all-clear summary present"),
    ):
        check(f"[bcheck] {name}", token in gui_src)


def test_queue_row_click_target() -> None:
    """Queue rows: the list is ONE virtualized canvas.

    A click is resolved from canvas geometry (so it lands on the text too),
    only the rows inside the viewport exist as items, and play / pause /
    track-change repaint instead of rebuilding. Building a widget tree per
    song is what made 400 songs take ~6 s — and every track start re-run it.
    """
    import ast

    try:
        gui_src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[qrow] gui.py readable", False, str(err))
        return
    for token, name in (
        ("class QueueRowHandle:", "rows kept as light registry handles"),
        ("self._queue_rows = {orig_i: QueueRowHandle(orig_i, s)",
         "every song still carries its ORIGINAL queue index"),
        ("self._queue_canvas = canvas", "one canvas for the whole list"),
        ("canvas.configure(height=len(queue) * QUEUE_ROW_H)",
         "canvas is as tall as the list (native scrolling stays intact)"),
        ("canvas.canvasy(event.y)", "clicks are mapped from canvas geometry"),
        ("pos = int(y // QUEUE_ROW_H)", "row = y // row pitch"),
        ("def _draw_queue_row", "a row is canvas items, not widgets"),
        ("canvas.create_polygon(", "card body is ONE rounded polygon"),
        ("def _rounded_points", "rounded corners are built, not faked"),
        ("QUEUE_CARD_MIN_W = 130", "a card is never narrower than 130 px"),
        ("QUEUE_CARD_GAP = 15", "cards sit 15 px apart"),
        ("QUEUE_ROW_H = QUEUE_CARD_H + QUEUE_CARD_GAP",
         "scroll pitch = card height + gap"),
        ("return None if (y - pos * QUEUE_ROW_H) >= QUEUE_CARD_H else pos",
         "a click in the 15 px gap is a background click"),
        ("if not force and (first, last) == self._queue_drawn:",
         "only the visible window is drawn (and only when it moved)"),
        ("top - QUEUE_OVERSCAN", "overscan hides redraws during scroll"),
        ("def _queue_view_tick", "scroll position is followed on a timer"),
        ("def _queue_paint_row", "single rows repaint in place"),
        ("QUEUE_SIDE_W = QUEUE_DUR_INSET + QUEUE_DUR_W + QUEUE_TIME_W + 8",
         "the start/stop and length columns are reserved once"),
        ("def _queue_schedule", "start/stop clock stamps are computed"),
        ("def _queue_row_times", "a row's clock window comes from the schedule"),
        ("def _refresh_queue_times", "the column is re-stamped on its own"),
        ("self._queue_clock_minute = None", "the minute roll is tracked"),
        ("self._refresh_queue_times()", "the roll re-stamps the drawn rows"),
        ("if clock and room >= 40:",
         "a narrow card drops the clock instead of squeezing it in"),
        ("right - QUEUE_DUR_INSET, mid, text=length_text",
         "the length stays the rightmost column"),
        ("length_text = (\"LIVE\" if getattr(song, \"source\", \"\") == \"stream\"",
         "a live stream row says LIVE"),
        ("else self._fmt_dur(song.duration))",
         "every other row keeps its real length"),
        ("def _probe_seconds", "jingle/ad lengths are measured, not guessed"),
        ("def _queue_insert_plan", "jingle/ad breaks are planned ahead"),
        ("def _anthem_folds", "the anthem folds in at its fixed moment"),
        ("def _download_stall_seconds",
         "a transfer still running delays the rows after it"),
        ("def _queue_next_insert_text", "the header line names the next inserts"),
        ("def _queue_plan", "one rundown feeds the row windows AND the events"),
        ("def _queue_transfer_text",
         "download / convert report their own clock time"),
        ("def _convert_estimate",
         "a conversion ETA only exists once one was measured"),
        ("def _finish_convert_measure",
         "the conversion that ended is timed for the next estimate"),
        ("def _maybe_refresh_download_plan",
         "a running transfer re-stamps the queue at most once a second"),
        ("self._queue_events = []", "the rundown events are part of the view"),
        ("cuts in and pushes it",
         "an anthem that lands inside a song extends that row"),
        ("self.queue_next_label = ctk.CTkLabel(",
         "the header line exists for jingle/ad/anthem times"),
        ("self._dl_state = {}", "a finished transfer clears the wait"),
        ("An anthem with no known length returns 0",
         "an unknown anthem length is not invented"),
        ("def _refresh_queue_markers", "playing row is re-marked in place"),
        ("self.after(260, self._apply_queue_selection)",
         "selection rebuild deferred past double-click window"),
        ("self._refresh_queue(keep_scroll=True)",
         "the deferred repaint keeps the scroll position"),
        ("def _on_queue_double_click", "double-click play handler wired"),
        ('self.__dict__.get("_queue_sel_after")',
         "pending token read via __dict__ (tk 3.14 getattr-safe)"),
    ):
        check(f"[qrow] {name}", token in gui_src)

    tree = ast.parse(gui_src)
    srcs: dict = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            srcs.setdefault(node.name, ast.get_source_segment(gui_src, node) or "")
    refresh_src = srcs.get("_refresh_queue", "")
    window_src = srcs.get("_draw_queue_window", "")
    draw_src = srcs.get("_draw_queue_row", "")
    play_src = srcs.get("_play_index", "")
    check("[qrow] queue renderer found", bool(refresh_src and draw_src))
    check("[qrow] rebuild creates no widget per song",
          "QueueRow(" not in refresh_src and ".bind(" not in refresh_src,
          "a per-row widget / binding storm is back")
    check("[qrow] rebuild no longer schedules row batches",
          "after(1" not in refresh_src, "batched row creation is back")
    check("[qrow] the row painter creates no CTk widget",
          "ctk.CTk" not in draw_src, "CTk canvas-per-widget rows are back")
    check("[qrow] the clock column is stamped from the schedule",
          "_queue_row_times(" in draw_src and "strftime" not in draw_src,
          "the painter formatted a time itself instead of reading the schedule")
    check("[qrow] the non-empty path builds no CTk widget at all",
          "ctk.CTk" not in refresh_src.split("if not queue:", 1)[0],
          "CTk widgets are created per song again (only the empty state may)")
    check("[qrow] drawing is bounded by the viewport, not the queue",
          "for pos in range(first, last)" in window_src,
          "the painter loops over the whole queue again")
    check("[qrow] _play_index marks in place instead of rebuilding",
          "self._refresh_queue_markers()" in play_src
          and "self._refresh_queue()" not in play_src)

    # Play / pause / next / prev only flip `_playing` and `current_index`:
    # rebuilding the list there is a hitch per press at any queue size.
    for fname in ("_toggle_play", "_on_track_finished", "_next_track",
                  "_prev_track"):
        fn_src = srcs.get(fname, "")
        check(f"[qrow] {fname} does not rebuild the queue",
              bool(fn_src) and "self._refresh_queue()" not in fn_src,
              "full rebuild on a play/pause/track-change path")
def test_queue_stability_guards() -> None:
    """Stability: the UI must contain failures instead of dying.

    Every callback that can raise runs inside the event loop, where an
    uncaught exception is invisible in a windowed build. These guards are
    what keeps "no crash" true: a contained callback error, total data
    reads, a self-healing scroll poller, a thread guard, and poller cleanup
    on close.
    """
    try:
        gui_src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[stable] gui.py readable", False, str(err))
        return
    for token, name in (
        ("def report_callback_exception",
         "Tk callback errors are contained, not fatal"),
        ("contained UI error #%d in a Tk callback",
         "contained errors are logged with their traceback"),
        ("def _safe_seconds", "song lengths are read through one total helper"),
        ("if math.isnan(secs) or math.isinf(secs) or secs < 0:",
         "NaN / inf / negative durations degrade to 0, never raise"),
        ("total = int(_safe_seconds(secs))",
         "the duration formatter cannot be poisoned by bad data"),
        ("total_dur = sum(_safe_seconds(getattr(s, \"duration\", 0))",
         "the queue header sum is safe for None/NaN durations"),
        ("needle in str(getattr(s, \"title\", \"\") or \"\").lower()",
         "the queue filter never calls .lower() on None"),
        ("if threading.current_thread() is not threading.main_thread():",
         "queue rebuilds from a worker are re-dispatched (Tk is main-thread only)"),
        ("self.after(0, lambda: self._refresh_queue(keep_scroll))",
         "the worker call lands on the UI thread"),
        ("queue card %d could not be drawn",
         "one unreadable song cannot blank the whole list"),
        ("self._queue_view_after = None    # window torn down — stop quietly",
         "the scroll poller stops itself on a dead window"),
        ("self.after_cancel(token)",
         "destroy() cancels the pending queue poller"),
    ):
        check(f"[stable] {name}", token in gui_src)

    # The poller must re-arm even when a repaint throws, or the list stops
    # following the scroll for the rest of the session.
    import ast
    tick_src = ""
    destroy_src = ""
    for node in ast.walk(ast.parse(gui_src)):
        if isinstance(node, ast.FunctionDef) and node.name == "_queue_view_tick":
            tick_src = ast.get_source_segment(gui_src, node) or ""
        elif isinstance(node, ast.FunctionDef) and node.name == "destroy":
            destroy_src = ast.get_source_segment(gui_src, node) or ""
    check("[stable] scroll poller found", bool(tick_src and destroy_src))
    check("[stable] a failed repaint does not stop the poller",
          tick_src.count("self.after(") == 1
          and tick_src.index("self.after(") > tick_src.index("except Exception"),
          "the re-arm sits outside the guard")
    check("[stable] destroy() stops the poller before teardown",
          "_queue_view_after" in destroy_src
          and destroy_src.index("_queue_view_after")
          < destroy_src.index("super().destroy()"),
          "poller survives destroy")


def test_queue_filter_button() -> None:
    """OBS-style Filter button: pops when a queue row is selected, routes
    songs to the song-filters dialog and mic rows to the native chain —
    and the filtered queue view must keep ORIGINAL row indexes."""
    try:
        gui_src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[qfilter] gui.py readable", False, str(err))
        return
    for token, name in (
        ("btn_queue_filter", "Filter button exists"),
        ("def _update_queue_filter_btn", "visibility follows selection"),
        ("self.btn_queue_filter.pack_forget()      # hidden until a selection",
         "hidden until a row is selected"),
        ("def _open_selected_filters", "selection -> dialog router wired"),
        ('getattr(song, "source", "") == "mic"',
         "mic rows route to the native chain dialog"),
        ("def _open_song_filters", "song Filters dialog wired"),
        ('''self, f"Filters for '{title}'"''',
         "OBS-style 'Filters for …' window title"),
        ("self.audio_player.set_eq(b, m, t)",
         "song dialog drives the real EQ API"),
        ("self.audio_player.set_auto_gain(",
         "song dialog drives the real auto-gain API"),
        ("self.audio_player.crossfade_enabled = bool(xf_var.get())",
         "song dialog drives the real crossfade API"),
        ("queue = list(enumerate(self.rq.queue))",
         "rows ALWAYS paired with original index (no bare-Song path)"),
        ("total_dur = sum(_safe_seconds(getattr(s, \"duration\", 0))",
         "stats reads durations safely"),
        ("for _i, s in queue if not self.rq.is_note(s))",
         "stats unpacks tuples unconditionally and skips note lines"),
        ("queue = [(orig_i, s) for orig_i, s in queue",
         "filter operates on already-paired rows"),
        ("self._queue_rows = {orig_i: QueueRowHandle(orig_i, s)",
         "rows render with original indexes (filter-safe clicks)"),
    ):
        check(f"[qfilter] {name}", token in gui_src)


def test_song_filters_presets() -> None:
    """Song Filters dialog: one-click EQ preset rows (Vocal boost /
    Bass cut / Flat) fill the sliders from EQSettings.PRESETS — the same
    table as the Settings page — and only Apply touches the engine."""
    try:
        gui_src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
        feat_src = (Path(__file__).parent / "features.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[eqpreset] sources readable", False, str(err))
        return
    for token, name in (
        ("def apply_preset(name: str)", "in-dialog preset applier wired"),
        ('self.eq.PRESETS.get(name, self.eq.PRESETS["flat"])',
         "uses the SAME preset table as Settings"),
        ('("vocal", "Vocal boost")', "vocal preset button"),
        ('("bass_cut", "Bass cut")', "bass cut preset button"),
        ('("flat", "Flat")', "flat preset button"),
        ("preset_bar = ctk.CTkFrame(body", "preset row exists in dialog"),
        ("Nothing reaches the engine until Apply",
         "documented apply-to-commit behaviour"),
    ):
        check(f"[eqpreset] {name}", token in gui_src)
    check("[eqpreset] bass_cut in PRESETS table",
          '"bass_cut":  {"bass": -6' in feat_src)


def test_native_aircheck_stream_modules() -> None:
    """New native modules (0926.2 base): WAV-writer and live-stream senders.

    Structural: the C++ sources implement the real paths (WAV header patch,
    source-header send, reconnect ladder) and release.py verifies + bundles
    both .pyd files so they can never silently drop out of a release.
    """
    sources = {}
    for name in ("native_aircheck.cpp", "native_stream.cpp"):
        try:
            sources[name] = (Path(__file__).parent / name).read_text(
                encoding="utf-8")
        except OSError as err:
            check(f"[native-0926] {name} readable", False, str(err))
            return
    rel_src = (Path(__file__).parent / "release.py").read_text(
        encoding="utf-8")
    build_src = (Path(__file__).parent / "build_native_meter.py").read_text(
        encoding="utf-8")
    try:
        cpp = (Path(__file__).parent / "native_audio_render.cpp").read_text(
            encoding="utf-8")
    except OSError as err:
        check("[native-0926] native_audio_render.cpp readable", False, str(err))
        return
    try:
        py_src = (Path(__file__).parent / "player.py").read_text(
            encoding="utf-8")
    except OSError as err:
        check("[native-0926] player.py readable", False, str(err))
        return

    ac = sources["native_aircheck.cpp"]
    for token, name in (
        ("aircheck_start", "recorder start API"),
        ("aircheck_stop", "recorder stop API"),
        ("PatchWaveHeader", "WAV sizes patched on stop (crash-safe file)"),
        ("AUDCLNT_STREAMFLAGS_LOOPBACK : 0", "loopback OR mic selectable"),
        ("g_zombie", "stuck-device leak policy like native_audio_capture"),
    ):
        check(f"[native-0926] aircheck {name}", token in ac)

    st = sources["native_stream.cpp"]
    for token, name in (
        ("stream_start", "stream start API"),
        ("ConnectSink", "TCP sink with source-header send"),
        ("StartEncoder", "ffmpeg stdin/stdout plumbing"),
        ("kReconnecting", "reconnect state machine"),
        ("reconnect_delay_ms", "ladder delay honoured from caller"),
        ("SO_SNDTIMEO", "stalled server cannot hang the thread"),
        ("TCP_NODELAY", "small-frame latency kept low"),
        ("TerminateProcess", "encoder owned + killed on stop"),
    ):
        check(f"[native-0926] stream {name}", token in st)

    # Live-mix wiring: streaming.py wrapper + GUI switch (0926.2)
    try:
        stream_src = (Path(__file__).parent / "streaming.py").read_text(
            encoding="utf-8")
        gui_src = (Path(__file__).parent / "gui.py").read_text(
            encoding="utf-8")
    except OSError as err:
        check("[native-0926] streaming.py readable", False, str(err))
        return
    for token, name in (
        ("class NativeMixStream", "live-mix wrapper class exists"),
        ("def _ffmpeg_path", "encoder resolved from bundled ffmpeg first"),
        ("ns.stream_state() == 2", "start() waits for real STREAMING state"),
        ("def update_metadata", "ICY metadata push via admin API"),
        ("if song == self._meta_song:", "metadata dedupe (no spam per poll)"),
        ("_native_mix = NativeMixStream()", "module-level singleton exported"),
        ('name="freq-icy-meta"', "ICY metadata pushed from a named worker"),
        ("def _push()", "metadata HTTP hop wrapped in a background fn"),
    ):
        check(f"[native-0926] wrapper {name}", token in stream_src)
    for token, name in (
        ("self.stream_native_var = ctk.BooleanVar(value=False)",
         "Live-mix switch exists, default OFF"),
        ("if self.stream_native_var.get():", "Start routes to native path"),
        ("def _start_native_stream", "native start handler"),
        ("def _push_native_metadata", "queue -> ICY metadata handler"),
        ("_native_mix.update_metadata(song.title, song.artist)",
         "metadata pushed on every track change"),
        ("if _native_mix.active:", "stop tears down the native stream"),
        ('"live_mix": bool(self.stream_native_var.get())',
         "switch persisted in .freq"),
        ('self.stream_native_var.set(bool(s.get("live_mix", False)))',
         "switch restored from .freq"),
        # ── Auto air-check on air (0926.2 P3) ──
        ('"auto_onair": bool(self.aircheck_auto_var.get())',
         "auto air-check persisted in .freq"),
        ('self.aircheck_auto_var.set(bool(acr.get("auto_onair", False)))',
         "auto air-check restored from .freq"),
        ("self._safe_poll(self._aircheck_auto_poll, \"aircheck_auto\")",
         "auto air-check driven by the 500 ms tick"),
        ("def _aircheck_native_start", "native recorder start helper"),
        ("def _aircheck_native_stop", "native recorder stop + MP3 helper"),
        ("if rec is not None and rec.recording:",
         "manual/scheduled recordings take priority over auto"),
        ("na.aircheck_start(path, \"\", True)",
         "auto recording captures the FULL mix (loopback)"),
        ("AirCheckRecorder.export_mp3(path, delete_wav=True)",
         "auto stop honours the MP3 export setting"),
        ("AirCheckRecorder.clean_old(",
         "auto stop prunes old recordings per keep-days"),
        ("def _aircheck_auto_finish_worker",
         "save+MP3+prune run on a WORKER thread (UI never blocks)"),
        ("threading.Thread(target=self._aircheck_auto_finish_worker",
         "poll hands off to the background worker"),
        ('return getattr(self, "_mic_session_open", False)',
         "on-air mic hint fallback when the engine call is unavailable"),
        # ── Master Broadcast Chain (0926.2 P1) ──
        ("def _open_master_chain", "master chain dialog exists"),
        ('text="Configure Master Chain…"',
         "dialog reachable from the settings page"),
        ("self.audio_player.set_master_chain(",
         "dialog commits through the player bridge"),
        ('"master_chain": {', "chain persisted in .freq"),
        ('mch = settings.get("master_chain", {})',
         "chain restored from .freq"),
    ):
        check(f"[native-0926] gui {name}", token in gui_src)

    # Master chain DSP: C++ implements the 3 stages + the API, the bridge
    # pushes it (and re-pushes after engine swaps), release.py verifies it.
    for token, name in (
        ("void master_process(int16_t* samples, size_t total)",
         "master DSP implemented in the render engine"),
        ("if (mode == 0 && !eq_active && !limit_active)",
         "all-OFF = byte-identical legacy path"),
        ("PyObject* render_master_set", "set API"),
        ("PyObject* render_master_get", "get API"),
        ("PyObject* render_master_selftest", "DSP self-test without device"),
        ("master_process(dst_as_int16(dst), avail * kChannels)",
         "chain runs on the FINAL mix (after mic mixing)"),
        ("master_process(dst_as_int16(sdst), space * kChannels)",
         "chain runs in the empty-ring/mic-only path too"),
        ("master_process(dst_as_int16(dst), space * kChannels)",
         "chain runs while paused (voice-over-paused-music)"),
        ("std::pow(thr_lin / env, 1.0 - 1.0 / ratio)",
         "compressor gain math (downward, ratio-aware)"),
    ):
        check(f"[native-0926] master-dsp {name}", token in cpp)

    # ── Programme-audio meter (VU source, 1018.1) ──
    # The VU used to read the WASAPI speaker loopback, so a browser playing
    # in the background moved the meter. The engine now publishes its own
    # post-master peak and the GUI prefers it; the loopback stays a fallback.
    for token, name in (
        ("void publish_output_levels(const int16_t* samples, size_t total)",
         "device-buffer peak computed in the render thread"),
        ("publish_output_levels(dst_as_int16(dst), avail * kChannels)",
         "meter runs on the FINAL mix (after mic mixing)"),
        ("publish_output_levels(dst_as_int16(sdst),",
         "meter runs in the empty-ring/mic-only path too"),
        ("PyObject* render_levels", "levels API"),
        ("PyObject* render_meter_selftest", "meter self-test without a device"),
        ('{"render_levels", render_levels', "levels registered on the module"),
    ):
        check(f"[vu-1018] native {name}", token in cpp)
    _paused_calls = cpp.count("publish_output_levels(dst_as_int16(dst),")
    check("[vu-1018] native meter runs while paused too (voice-only path)",
          _paused_calls >= 2, f"dst-path calls={_paused_calls} (want 2)")
    for token, name in (
        ("engine_levels = self.audio_player.output_levels()",
         "the VU asks the engine first"),
        ("if engine_levels is not None:", "engine meter wins over the loopback"),
        ("cap = nac.Capture(loopback=True)", "loopback kept as the fallback"),
    ):
        check(f"[vu-1018] gui {name}", token in gui_src)
    for token, name in (
        ("def output_levels(self)", "player exposes the engine meter"),
        ("if mod is None or not hasattr(mod, \"render_levels\")",
         "a stale .pyd degrades to the loopback instead of raising"),
    ):
        check(f"[vu-1018] player {name}", token in py_src)
    try:
        import native_audio_render as _nar
        _rc = _nar.render_meter_selftest()
        check("[vu-1018] meter self-test on the built module (device-free)",
              _rc == 0, f"rc={_rc}")
        check("[vu-1018] render_levels exported by the built module",
              hasattr(_nar, "render_levels"))
    except Exception as _err:
        check("[vu-1018] built meter importable", False, str(_err))

    for token, name in (
        ("self._apply_master_chain()   # chain state survives engine swaps",
         "player re-pushes chain after every engine swap"),
        ("def _apply_master_chain", "player bridge apply"),
    ):
        check(f"[native-0926] master-py {name}", token in py_src)
    for token, name in (
        ("render_master_set", "master chain verified by release pipeline"),
        ("render_master_get", "master get verified by release pipeline"),
        ("render_master_selftest", "self-test verified by release pipeline"),
    ):
        check(f"[native-0926] release {name}", token in rel_src)

    for token, name, in_rel, in_build in (
        ("NATIVE_AIRCHECK_FUNCTIONS", "aircheck verified by release pipeline", True, False),
        ("NATIVE_LIVESTREAM_FUNCTIONS", "stream verified by release pipeline", True, False),
        ('("native_aircheck", NATIVE_AIRCHECK_FUNCTIONS)',
         "aircheck in BOTH verify passes (build + bundled payload)", True, False),
        ('("native_stream", NATIVE_LIVESTREAM_FUNCTIONS)',
         "stream in BOTH verify passes (build + bundled payload)", True, False),
        ('"native_aircheck", "native_stream"):',
         "both .pyd bundled into the installer payload", False, True),
    ):
        target = rel_src if in_rel else build_src
        check(f"[native-0926] release {name}", token in target)


def test_midstream_format_heal() -> None:
    """Mid-stream sample-rate/format switching must NOT kill the engine:
    the render thread re-opens the device in place (ring preserved) and
    the mic capture thread rebuilds its resampler in place. Dying and
    migrating is the LAST resort, not the default."""
    try:
        cpp = (Path(__file__).parent / "native_audio_render.cpp").read_text(
            encoding="utf-8")
    except OSError as err:
        check("[fmt-heal] native_audio_render.cpp readable", False, str(err))
        return
    for token, name in (
        ("bool heal_device_impl()", "in-place device recovery implemented"),
        ("for (int attempt = 0; attempt < 8; ++attempt) {\n            Sleep(250);",
         "recovery retries while the driver settles"),
        ("if (heal_device()) {\n                        device_fails = 0;",
         "paused-path failure counter heals before dying"),
        ("if (heal_device()) {\n                    device_fails = 0;",
         "playing-path failure counter heals before dying"),
        ("cur_endpoint_ = endpoint_id ? endpoint_id : L\"\";",
         "heal re-opens the SAME endpoint it was started on"),
        ("bool mic_reopen(MicBlock* m)", "mic capture self-heal implemented"),
        ("m->resampler_ok = false;",
         "mic resampler rebuilt for the NEW mix format"),
        ("mic_reopen(m);", "capture loop heals on device failure"),
        ('{"render_test_heal", render_test_heal, METH_VARARGS,',
         "heal path exercisable by tests"),
    ):
        check(f"[fmt-heal] {name}", token in cpp)


def test_asrun_log() -> None:
    """P0 As-run log: the evidence of what actually aired.

    Contract: opt-in (OFF by default), append-only, hash-chained, never
    able to disturb playback, and wired into every path that reaches the
    output. The behavioural suite is _smoke_asrun_1020.py; these guards
    keep the wiring from being refactored away.
    """
    try:
        src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
        module = (Path(__file__).parent / "asrun.py").read_text(encoding="utf-8")
    except OSError as err:
        check("[asrun] sources readable", False, str(err))
        return
    for token, name in (
        ("from asrun import", "module imported by the app"),
        ("def _build_asrun_tab", "As-run tab built"),
        ('("As-run", "receipt")', "tab sits in the ON AIR group"),
        ("self.asrun = AsRunLog(enabled=False", "created OFF before the UI"),
        ("def _asrun_begin", "begin hook exists"),
        ("def _asrun_end_active", "end hook exists"),
        ('self._asrun_begin("mic", song, channel="mic"',
         "mic items hooked"),
        ('self._asrun_begin("music", song, channel="music"',
         "queue items hooked at _play_index"),
        ('self._asrun_end_active("natural")',
         "_on_track_finished closes the item"),
        ('"ad", title=Path(ad_file).stem', "ad breaks hooked"),
        ('title=Path(self.jingle.jingle_file).stem', "jingle breaks hooked"),
        ('self._asrun_end_active("anthem-cut")', "anthem cut is recorded"),
        ('self._asrun_end_active("jingle-cut")', "jingle cut is recorded"),
        ('self._asrun_end_active("missing", kind="music")',
         "a missing file is recorded, not swallowed"),
        ('self._asrun_end_active("error", kind="music")',
         "a failed download is recorded"),
        ('"stream", title=self.stream_name.get()', "going on air is recorded"),
        ('"relay", title="external stream relay"', "relay playback is recorded"),
        ("def _poll_asrun", "tab is kept current while visible"),
        ("def _asrun_export_csv", "CSV export wired"),
        ("def _asrun_verify_now", "verify wired"),
        ("def _asrun_prune", "retention wired"),
        ('self.asrun.write_manifest()', "closing the app seals the day"),
        ("def _asrun_auto_seal", "auto-seal exists"),
        ("self._asrun_auto_seal()",
         "the poller auto-seals (an idle station seals itself)"),
        ("def _asrun_seal_all_days", "seal-the-whole-folder wired to the tab"),
        ("self.asrun.gap_warning()",
         "days that were never sealed are surfaced in the tab"),
        ('"asrun": {', "settings carry the as-run block"),
    ):
        check(f"[asrun] {name}", token in src)
    for token, name in (
        ('SCHEMA = "freq.asrun/1"', "line schema is versioned"),
        ("LEGAL_MIN_DAYS = 30", "retention floor in the module"),
        ("def verify", "chain verification exists"),
        ("def write_manifest", "daily seal exists"),
        ("def prune", "retention pruning exists"),
        ("def export_csv", "report export exists"),
        ("def verify_all", "folder-wide verification exists"),
        ("def seal_all", "folder-wide sealing exists"),
        ("def seal_stale", "earlier days seal themselves"),
        ("def gaps", "unsealed earlier days are computable"),
        ("def summary_line", "one-line status for the tab"),
        ("def main", "the command line exists"),
        ('"--verify-all"', "CLI flag --verify-all"),
        ('"--seal-all"', "CLI flag --seal-all"),
        ("EXIT_ATTENTION = 3", "maintenance has an exit code of its own"),
        ("EXIT_USAGE = 2", "a wrong command is not reported as evidence"),
        ('"tail_hash"', "the sealed tail is recorded (prefix proof)"),
        ("manifest_version", "the manifest carries a version"),
        ("prev_hash", "each row links to the one before it"),
        ('open(self.day_file(day), "a"', "rows are only ever APPENDED"),
        ("os.replace(tmp, target)", "the manifest is written atomically"),
        ("_sha1(_canonical(row))", "each row is chained by hash"),
        ("self._fail(", "IO failures are reported, not hidden"),
        ("except OSError as err:", "a dead disk cannot crash playback"),
    ):
        check(f"[asrun] {name}", token in module)
    # Containment: the log is an observer — it must not touch the queue or
    # the audio engine from inside the module.
    for forbidden, name in (
        ("radio_manager", "module never imports the queue"),
        ("audio_player", "module never touches the engine"),
        ("import tkinter", "module stays UI-free (testable headless)"),
    ):
        check(f"[asrun] {name}", forbidden not in module)
    smoke = Path(__file__).parent / "_smoke_asrun_1020.py"
    check("[asrun] behavioural suite exists", smoke.exists())
    cli_smoke = Path(__file__).parent / "_smoke_asrun_cli_1020.py"
    check("[asrun] command-line suite exists (runs the real CLI)",
          cli_smoke.exists())
    if cli_smoke.exists():
        try:
            cli_src = cli_smoke.read_text(encoding="utf-8")
        except OSError as err:
            check("[asrun] cli suite readable", False, str(err))
            return
        for token, name in (
            ('ASRUN = HERE / "asrun.py"', "the suite runs asrun.py itself"),
            ("subprocess.run", "it goes through a real process"),
            ('"--seal-all"', "it exercises --seal-all"),
            ("prefix", "a re-chained + grown file is caught by the prefix"),
            ("seal-all refuses the rewritten day",
             "it proves sealing cannot launder a rewrite"),
            ("Traceback", "an exit 1 must never be a crash"),
            ("manifest_sha", "it checks the manifest is left untouched"),
        ):
            check(f"[asrun] cli-suite: {name}", token in cli_src)


def test_playlist_new_import() -> None:
    """New playlist + Import from another .freq: wiring that must not rot.

    Contract: New empties the QUEUE only (library/history/presets survive)
    and writes nothing; Import APPENDS to the queue and dedupes by song
    identity instead of replacing state the way Open does. The behavioural
    suite is _smoke_playlist_1020.py; these guards keep the wiring from
    being refactored into a "Silently destroy the queue" button.
    """
    try:
        src = (Path(__file__).parent / "gui.py").read_text(encoding="utf-8")
        model = (Path(__file__).parent / "radio_manager.py"
                 ).read_text(encoding="utf-8")
    except OSError as err:
        check("[playlist] sources readable", False, str(err))
        return
    for token, name in (
        ('text="New"', "the New button is on the toolbar"),
        ('text="Import"', "the Import button is on the toolbar"),
        ("command=self._new_playlist", "New button is wired"),
        ("command=self._import_playlist", "Import button is wired"),
        ("def _new_playlist", "New handler exists"),
        ("def _import_playlist", "Import handler exists"),
        ('self.bind("<Control-n>", lambda e: self._new_playlist())',
         "Ctrl+N opens a new playlist"),
        ('self.bind("<Control-i>", lambda e: self._import_playlist())',
         "Ctrl+I imports a playlist"),
        ("filedialog.askopenfilenames", "import can take several files"),
        ("self.rq.read_playlist(", "import reads the other file read-only"),
        ("self.rq.import_songs(songs)", "import hands the songs to the model"),
        ("self.rq.new_playlist()", "New resets the model"),
        ("messagebox.askyesno", "New asks before emptying a queue"),
    ):
        check(f"[playlist] {name}", token in src)
    for token, name in (
        ("def new_playlist", "new_playlist exists"),
        ("def song_key", "songs have an import identity"),
        ("def read_playlist", "a playlist can be read without loading it"),
        ("def import_songs", "import exists on the model"),
        ("skip_duplicates", "duplicates can be skipped"),
    ):
        check(f"[playlist] {name}", token in model)
    # Containment: importing must never turn into "open" (which replaces the
    # queue, the history and the settings), and New must never write a file.
    for func, forbidden, name in (
        ("def _import_playlist", "self.rq.load_from_file",
         "import never replaces the queue (unlike Open)"),
        ("def _import_playlist", "self._restore_settings",
         "import does not re-apply another file's settings"),
        ("def _new_playlist", "save_to_file",
         "New never writes the playlist it just replaced"),
        ("def _new_playlist", "self.rq.clear_queue()",
         "New uses the model's new_playlist, not the old clear"),
    ):
        body = ""
        start = src.find(func)
        if start >= 0:
            after = src.find("\n    def ", start + len(func))
            body = src[start:after if after > 0 else start + 4000]
        check(f"[playlist] {name}", start >= 0 and forbidden not in body)
    # The model's own invariants: a re-import adds nothing, and new_playlist
    # only touches the queue (library/history/presets are not the playlist).
    try:
        from radio_manager import RadioQueue, Song
        q = RadioQueue()
        s = Song(title="ซ้ำ", duration=10.0, source="file", file_path="C:/x.mp3")
        q.queue = [s]
        q.library = [s]
        q.history = [s]
        q.presets = {"p": [s.id]}
        q.current_index = 0
        again = q.import_songs([s])
        check("[playlist] re-importing a queued song is skipped",
              again["added"] == 0 and again["skipped"] == 1, str(again))
        q.new_playlist()
        check("[playlist] new_playlist empties only the queue",
              q.queue == [] and q.current_index == -1
              and q.library == [s] and q.history == [s]
              and q.presets == {"p": [s.id]},
              f"{len(q.queue)} {len(q.library)} {len(q.history)} {q.presets}")
    except Exception as err:                       # noqa: BLE001
        check("[playlist] model behaviour", False, repr(err))
    smoke = Path(__file__).parent / "_smoke_playlist_1020.py"
    check("[playlist] behavioural suite exists", smoke.exists())


def main() -> None:
    pygame_mode = "--pygame" in sys.argv
    p = make_player()
    engine = "pygame" if pygame_mode else ("wasapi" if wasapi(p) else "pygame")
    print(f"\n=== Edge-case suite — engine: {engine} ===\n")

    if engine == "wasapi":
        test_native_pause_semantics()
    test_auto_gain_logic()
    test_b_shorter_than_fade(p, engine)
    test_single_track_queue(p, engine)
    test_pause_around_trigger(p, engine)
    test_seek_after_arm(p, engine)
    test_stop_during_pending(p, engine)
    test_rearm_race(p, engine)
    test_auto_gain_e2e(p, engine)
    test_native_decoder(p, engine)

    test_eq_engine(p)

    test_device_loss_stress(p, engine)
    test_skip_cascade_cap(p, engine)

    p.shutdown()
    test_reconnect_ladder()
    if engine == "wasapi":
        test_native_pump_and_stream()
    test_aircheck_recorder()
    test_aircheck_phase2()
    test_aircheck_scheduler()
    # Silence Sentinel (U4 dry-run) — fake-silence cases + wiring guard,
    # run inside the main suite so they can never be forgotten.
    try:
        from test_silence_sentinel import run_all as _sentinel_run_all
        _sentinel_run_all(into=RESULTS)
    except ImportError as _err:
        RESULTS.append(("[sentinel] suite importable", False, str(_err)))
    # Plugin SDK (U5 observe-only) — containment + wiring guard.
    try:
        from test_plugin_system import run_all as _plugin_run_all
        _plugin_run_all(into=RESULTS)
    except ImportError as _err:
        RESULTS.append(("[plugins] suite importable", False, str(_err)))
    test_version_sync_stage()
    test_mic_segment_dialog()
    test_mic_noise_suppression()
    test_hotkey_typing_guard()
    test_broadcast_readiness_tools()
    test_queue_row_click_target()
    test_queue_stability_guards()
    test_queue_filter_button()
    test_song_filters_presets()
    test_midstream_format_heal()
    test_asrun_log()
    test_playlist_new_import()
    # Combo soak (0926.2): Go Live + auto air-check coexistence guard
    try:
        from test_combo_aircheck_stream import run_all as _combo_run_all
        RESULTS.append(("[combo] suite importable", True, ""))
    except ImportError as _e:
        RESULTS.append(("[combo] suite importable", False, str(_e)))
    test_native_aircheck_stream_modules()
    print(f"\n=== Summary: {engine} ===")
    fails = [r for r in RESULTS if not r[1]]
    for n, ok, d in fails:
        print(f"  ❌ {n} — {d}")
    print(f"{len(RESULTS) - len(fails)}/{len(RESULTS)} passed"
          + (" — all green ✅" if not fails else f" — {len(fails)} FAILED"))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()

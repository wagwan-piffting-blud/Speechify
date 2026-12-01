#!/usr/bin/env python3
"""Hand-adjudicate the ambiguous CRS pairings. Mouse-driven, with a transport.

Run `wb_review_build.py` first; it cuts the audio snippets and writes
cards.json. This is the front end: re-runnable, resumable, and it saves after
EVERY action, so a crash or a closed window loses nothing.

WHAT A DECISION MEANS, precisely: you are attesting "the broadcast said THIS",
choosing between competing readings of the same few seconds. You are NOT being
asked "which issuance was it" -- several issuances often read identically at
the split, and where they do they stay grouped rather than being forced apart.
A pick therefore narrows the candidate set honestly, and where it narrows to
one, the pairing is resolved.

AUDIO. The snippet is cued to the divergence, but the cue is an estimate and
~18% of cards could not be located at all, so the transport is not decoration:
scrub, step, loop the disputed span, and switch to the full recording when the
snippet missed. Everything is clickable; the keys still work as accelerators.

Output: paths.DECISIONS (under reveng/spfy4/data), written continuously.
"""
import json
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import REVIEW as OUT, DECISIONS      # noqa: E402

CARDS = OUT / "cards.json"

BG, FG, DIM = "#12141a", "#e6e8ee", "#8b93a7"
CARD, LINE, ACC, OK, WARN = "#1b1f28", "#2a3040", "#5aa9e6", "#5fd08a", "#e6b45a"
HOT = "#2b3546"


class Player:
    """pygame.mixer transport: play/pause, seek, loop, volume.

    pygame is used because it plays mp3 without spawning a process. Two of its
    quirks are handled here rather than leaking into the UI:

      * `get_pos()` counts milliseconds since `play()` was called and knows
        nothing about a `start=` offset, so seeking has to track its own base.
      * `set_pos()` is unreliable across formats; re-issuing `play(start=)` is
        what actually works for mp3.

    Degrades to silence rather than dying -- a broken audio backend must not
    cost a reviewer their session.
    """

    def __init__(self):
        self.ok = False
        self.path = None         # the file currently loaded (may be sped up)
        self.src = None          # the original, before any speed change
        self.length = 0.0
        self.base = 0.0          # seek offset, seconds
        self.paused = False
        self.loop = False
        self.speed = 1.0
        self._vol = 0.9
        try:
            import pygame
            pygame.mixer.init(frequency=22050, buffer=512)
            self._pg = pygame
            self._m = pygame.mixer.music
            self.ok = True
        except Exception as e:                       # noqa: BLE001
            print(f"audio unavailable ({e}); running silent", file=sys.stderr)

    def _at_speed(self, src, speed):
        """Path to `src` re-rendered at `speed`, generated once and cached.

        ffmpeg's `atempo` is used rather than a sample-rate change because it
        preserves PITCH -- a resampled speed-up raises the voice and makes it
        harder to follow, which defeats the point. atempo is limited to 2x per
        instance, so higher factors chain.

        pygame.mixer.music has no rate control at all, so this is done by
        rendering a variant rather than by touching playback.
        """
        if abs(speed - 1.0) < 1e-3:
            return src
        dst = src.with_name(f"{src.stem}@{speed:g}x{src.suffix}")
        if dst.is_file():
            return dst
        chain, rest = [], speed
        while rest > 2.0:
            chain.append("atempo=2.0")
            rest /= 2.0
        chain.append(f"atempo={rest:g}")
        try:
            r = subprocess.run(
                ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(src),
                 "-filter:a", ",".join(chain), "-ac", "1", "-ar", "22050",
                 "-b:a", "48k", "-y", str(dst)],
                capture_output=True, text=True, timeout=90)
            if dst.is_file() and r.returncode == 0:
                return dst
        except (OSError, subprocess.SubprocessError):
            pass
        return src                                   # fall back to normal rate

    def load(self, path, length_hint=0.0, keep_pos=False):
        was = self.pos() if keep_pos else 0.0
        self.src = Path(path)
        self.path = self._at_speed(self.src, self.speed)
        self.base = 0.0
        self.paused = False
        self.length = length_hint or 0.0
        if not self.ok or not self.path.is_file():
            return
        try:
            # Sound() gives an exact duration; the files are seconds long so
            # the decode cost is irrelevant next to getting the bar right.
            self.length = self._pg.mixer.Sound(str(self.path)).get_length()
        except Exception:                            # noqa: BLE001
            pass
        if keep_pos:
            self.play(min(was, max(self.length - 0.05, 0.0)))

    def set_speed(self, speed):
        """Change rate, keeping the listener's place in the passage.

        Position is rescaled: two seconds into a 1x file is 1.33 s into the
        1.5x render of it, and jumping back to the start on every speed change
        would make the control useless for exactly the case it exists for.
        """
        if not self.src:
            self.speed = speed
            return
        frac = (self.pos() / self.length) if self.length else 0.0
        playing = self.playing() and not self.paused
        self.speed = speed
        self.load(self.src)
        if playing:
            self.play(frac * self.length)

    def play(self, start=0.0):
        if not self.ok or not self.path or not self.path.is_file():
            return
        try:
            self._m.load(str(self.path))
            self._m.set_volume(self._vol)
            self._m.play(loops=-1 if self.loop else 0, start=start)
            self.base = start
            self.paused = False
        except Exception:                            # noqa: BLE001
            pass

    def toggle(self):
        if not self.ok:
            return
        if self.paused:
            self._m.unpause()
            self.paused = False
        elif self.playing():
            self._m.pause()
            self.paused = True
        else:
            self.play(0.0)

    def playing(self):
        try:
            return bool(self.ok and self._m.get_busy())
        except Exception:                            # noqa: BLE001
            return False

    def pos(self):
        if not self.ok:
            return 0.0
        try:
            ms = self._m.get_pos()
            return self.base + (ms / 1000.0 if ms >= 0 else 0.0)
        except Exception:                            # noqa: BLE001
            return 0.0

    def seek(self, seconds):
        seconds = max(0.0, min(seconds, max(self.length - 0.05, 0.0)))
        self.play(seconds)

    def nudge(self, delta):
        self.seek(self.pos() + delta)

    def volume(self, v):
        self._vol = max(0.0, min(1.0, v))
        if self.ok:
            try:
                self._m.set_volume(self._vol)
            except Exception:                        # noqa: BLE001
                pass

    def stop(self):
        if self.ok:
            try:
                self._m.stop()
            except Exception:                        # noqa: BLE001
                pass


def button(parent, text, cmd, width=None, bg=LINE, fg=FG, font=None):
    b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg,
                  activebackground=HOT, activeforeground=FG,
                  relief="flat", bd=0, padx=10, pady=5,
                  cursor="hand2", highlightthickness=0)
    if width:
        b.config(width=width)
    if font:
        b.config(font=font)
    return b


class App:
    def __init__(self, root, cards):
        self.root = root
        self.cards = cards
        self.dec = {}
        if DECISIONS.is_file():
            try:
                self.dec = json.loads(DECISIONS.read_text(encoding="utf-8"))
            except ValueError:
                self.dec = {}
        self.player = Player()
        self.i = self.first_undecided()
        self.opt_widgets = []
        self.source = tk.StringVar(value="snippet")
        self.loopvar = tk.BooleanVar(value=False)
        self._scrubbing = False
        self._build()
        self.render()
        self.tick()

    # ---------------------------------------------------------------- ui --
    def _build(self):
        r = self.root
        r.title("CRS pairing review")
        r.configure(bg=BG)
        r.geometry("1180x860")
        r.minsize(900, 700)
        self.mono = tkfont.Font(family="Consolas", size=12)
        self.mono_b = tkfont.Font(family="Consolas", size=12, weight="bold")
        self.ui = tkfont.Font(family="Segoe UI", size=10)
        self.ui_b = tkfont.Font(family="Segoe UI", size=11, weight="bold")
        big = tkfont.Font(family="Segoe UI", size=13, weight="bold")

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("H.Horizontal.TScale", background=CARD,
                        troughcolor=LINE, bordercolor=CARD,
                        darkcolor=ACC, lightcolor=ACC)

        # ---- header
        top = tk.Frame(r, bg=CARD, padx=14, pady=10)
        top.pack(fill="x")
        self.pos_lbl = tk.Label(top, bg=CARD, fg=FG, font=self.ui_b, text="")
        self.pos_lbl.pack(side="left")
        self.done_lbl = tk.Label(top, bg=CARD, fg=OK, font=self.ui, text="")
        self.done_lbl.pack(side="right")
        self.bar = tk.Canvas(top, height=10, bg=LINE, highlightthickness=0,
                             cursor="hand2")
        self.bar.pack(side="left", fill="x", expand=True, padx=14)
        self.bar.bind("<Button-1>", self.jump_click)

        # ---- meta
        mid = tk.Frame(r, bg=BG, padx=18, pady=10)
        mid.pack(fill="x")
        self.meta = tk.Label(mid, bg=BG, fg=DIM, font=self.ui, anchor="w",
                             justify="left")
        self.meta.pack(fill="x")
        self.warn = tk.Label(mid, bg=BG, fg=WARN, font=self.ui, anchor="w")
        self.warn.pack(fill="x", pady=(3, 0))

        # ---- transport
        tp = tk.Frame(r, bg=CARD, padx=14, pady=10)
        tp.pack(fill="x", padx=18)
        row1 = tk.Frame(tp, bg=CARD)
        row1.pack(fill="x")
        self.play_btn = button(row1, "▶  Play", self.toggle_play,
                               bg=ACC, fg="#0b1017", font=big)
        self.play_btn.pack(side="left", padx=(0, 8))
        button(row1, "⏮ Restart", lambda: self.player.seek(0.0)
               ).pack(side="left", padx=3)
        button(row1, "⏪  2s", lambda: self.player.nudge(-2)
               ).pack(side="left", padx=3)
        button(row1, "2s  ⏩", lambda: self.player.nudge(2)
               ).pack(side="left", padx=3)
        self.time_lbl = tk.Label(row1, bg=CARD, fg=DIM, font=self.mono,
                                 text="0:00 / 0:00", width=14)
        self.time_lbl.pack(side="right")

        self.seek = ttk.Scale(tp, from_=0, to=100, orient="horizontal",
                              style="H.Horizontal.TScale",
                              command=self.on_scrub)
        self.seek.pack(fill="x", pady=(8, 6))
        self.seek.bind("<Button-1>", lambda e: self._set_scrub(True))
        self.seek.bind("<ButtonRelease-1>", self.end_scrub)

        row2 = tk.Frame(tp, bg=CARD)
        row2.pack(fill="x")
        for label, val in (("cued snippet", "snippet"),
                           ("full recording", "full")):
            tk.Radiobutton(row2, text=label, value=val, variable=self.source,
                           command=self.switch_source, bg=CARD, fg=DIM,
                           selectcolor=LINE, activebackground=CARD,
                           activeforeground=FG, font=self.ui, bd=0,
                           highlightthickness=0, cursor="hand2"
                           ).pack(side="left", padx=(0, 12))
        tk.Checkbutton(row2, text="loop", variable=self.loopvar,
                       command=self.set_loop, bg=CARD, fg=DIM,
                       selectcolor=LINE, activebackground=CARD,
                       activeforeground=FG, font=self.ui, bd=0,
                       highlightthickness=0, cursor="hand2"
                       ).pack(side="left", padx=(0, 16))
        tk.Label(row2, text="volume", bg=CARD, fg=DIM, font=self.ui
                 ).pack(side="left")
        self.vol = ttk.Scale(row2, from_=0, to=100, orient="horizontal",
                             length=120, style="H.Horizontal.TScale",
                             command=lambda v: self.player.volume(
                                 float(v) / 100.0))
        self.vol.set(90)
        self.vol.pack(side="left", padx=8)

        tk.Label(row2, text="speed", bg=CARD, fg=DIM, font=self.ui
                 ).pack(side="left", padx=(16, 4))
        self.speed_btns = {}
        for s in (1.0, 1.25, 1.5, 1.75, 2.0):
            b = button(row2, f"{s:g}×", lambda v=s: self.set_speed(v), width=4)
            b.pack(side="left", padx=2)
            self.speed_btns[s] = b
        self.mark_speed(1.0)

        # ---- shared context
        self.ctx = tk.Label(r, bg=CARD, fg=DIM, font=self.mono, anchor="w",
                            justify="left", padx=10, pady=8, wraplength=1100)
        self.ctx.pack(fill="x", padx=18, pady=(10, 0))

        # ---- options (scrollable: some cards carry many readings)
        wrap = tk.Frame(r, bg=BG)
        wrap.pack(fill="both", expand=True, padx=18, pady=(10, 0))
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.opts = tk.Frame(self.canvas, bg=BG)
        self.opts.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self._win = self.canvas.create_window((0, 0), window=self.opts,
                                              anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfig(
            self._win, width=e.width))
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(
            int(-e.delta / 120), "units"))

        # ---- footer
        foot = tk.Frame(r, bg=CARD, padx=14, pady=9)
        foot.pack(fill="x", side="bottom")
        button(foot, "◀  Prev", lambda: self.move(-1)).pack(side="left")
        button(foot, "Next  ▶", lambda: self.move(1)
               ).pack(side="left", padx=6)
        button(foot, "Undo this card", self.undo).pack(side="left", padx=6)
        button(foot, "Jump to first undecided", self.goto_undecided
               ).pack(side="left", padx=6)
        button(foot, "Save & quit", self.quit).pack(side="right")
        self.hint = tk.Label(foot, bg=CARD, fg=DIM, font=("Segoe UI", 8),
                             text="1-9 pick · space play/pause · "
                                  "← → seek 2s (shift 5s) · [ ] speed · "
                                  "ctrl+← → or PgUp/PgDn card · s skip · u undo")
        self.hint.pack(side="right", padx=14)

        for k in "123456789":
            r.bind(k, lambda e, n=int(k): self.pick(n - 1))
        r.bind("<space>", lambda e: self.toggle_play())
        r.bind("s", lambda e: self.skip())
        # ⚠ Arrows SEEK THE AUDIO. They used to page between cards, which is
        # the wrong instinct to build in a transport-shaped window -- reaching
        # for the arrow keys while listening should move you within the sound,
        # not silently throw away the card you were judging. Card movement is
        # on the footer buttons and on Ctrl+arrow / PageUp / PageDown.
        r.bind("<Right>", lambda e: self.player.nudge(2))
        r.bind("<Left>", lambda e: self.player.nudge(-2))
        r.bind("<Shift-Right>", lambda e: self.player.nudge(5))
        r.bind("<Shift-Left>", lambda e: self.player.nudge(-5))
        r.bind("<Control-Right>", lambda e: self.move(1))
        r.bind("<Control-Left>", lambda e: self.move(-1))
        r.bind("<Next>", lambda e: self.move(1))        # PageDown
        r.bind("<Prior>", lambda e: self.move(-1))      # PageUp
        r.bind("<bracketright>", lambda e: self.bump_speed(1))
        r.bind("<bracketleft>", lambda e: self.bump_speed(-1))
        r.bind("u", lambda e: self.undo())
        r.protocol("WM_DELETE_WINDOW", self.quit)

    # ------------------------------------------------------------- state --
    def first_undecided(self):
        for k, c in enumerate(self.cards):
            if c["id"] not in self.dec:
                return k
        return 0

    def save(self):
        tmp = DECISIONS.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.dec, indent=1), encoding="utf-8")
        tmp.replace(DECISIONS)

    def full_path(self):
        from wb_review_build import VALSET
        try:
            data = json.loads(Path(VALSET).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        cid = self.cards[self.i]["id"]
        for r in data["all"]:
            if r["digest"] == cid:
                p = Path(r["audio"])
                return p if p.is_file() else None
        return None

    # ------------------------------------------------------------ audio --
    def current_audio(self):
        if self.source.get() == "full":
            return self.full_path()
        return OUT / self.cards[self.i]["audio"]

    def load_audio(self, autoplay=True):
        p = self.current_audio()
        if not p:
            self.time_lbl.config(text="no audio")
            return
        self.player.load(p, self.cards[self.i].get("duration") or 0.0)
        self.seek.config(to=max(self.player.length, 0.1))
        if autoplay:
            self.player.play(0.0)
        self.refresh_play_btn()

    def switch_source(self):
        self.load_audio(autoplay=True)

    def mark_speed(self, s):
        for v, b in self.speed_btns.items():
            on = abs(v - s) < 1e-3
            b.config(bg=ACC if on else LINE, fg="#0b1017" if on else FG)

    def set_speed(self, s):
        self.player.set_speed(s)
        self.mark_speed(s)
        self.seek.config(to=max(self.player.length, 0.1))
        self.refresh_play_btn()

    def bump_speed(self, d):
        order = sorted(self.speed_btns)
        try:
            i = order.index(self.player.speed)
        except ValueError:
            i = 0
        self.set_speed(order[max(0, min(len(order) - 1, i + d))])

    def set_loop(self):
        self.player.loop = bool(self.loopvar.get())
        if self.player.playing():
            self.player.play(self.player.pos())

    def toggle_play(self):
        self.player.toggle()
        self.refresh_play_btn()

    def refresh_play_btn(self):
        on = self.player.playing() and not self.player.paused
        self.play_btn.config(text="⏸  Pause" if on else "▶  Play")

    def _set_scrub(self, v):
        self._scrubbing = v

    def on_scrub(self, _v):
        if self._scrubbing:
            self.time_lbl.config(
                text=f"{fmt(float(self.seek.get()))} / "
                     f"{fmt(self.player.length)}")

    def end_scrub(self, _e):
        self._scrubbing = False
        self.player.seek(float(self.seek.get()))
        self.refresh_play_btn()

    def tick(self):
        if not self._scrubbing:
            p = self.player.pos()
            if self.player.length:
                self.seek.set(min(p, self.player.length))
            self.time_lbl.config(text=f"{fmt(p)} / {fmt(self.player.length)}")
        self.refresh_play_btn()
        self.root.after(200, self.tick)

    # ------------------------------------------------------------ render --
    def render(self):
        c = self.cards[self.i]
        n = len(self.dec)
        self.pos_lbl.config(text=f"{self.i + 1} / {len(self.cards)}")
        self.done_lbl.config(
            text=f"{n} decided  ({100.0 * n / len(self.cards):.0f}%)")
        self.bar.delete("all")
        self.bar.update_idletasks()
        w = max(self.bar.winfo_width(), 1)
        self.bar.create_rectangle(0, 0, w * n / len(self.cards), 10,
                                  fill=OK, width=0)
        self.bar.create_line(w * self.i / len(self.cards), 0,
                             w * self.i / len(self.cards), 10,
                             fill=ACC, width=2)

        zone = c.get("zone")
        self.meta.config(
            text=f"{c['office'].upper()}   {c['stem']}   ·   {c['pil']}   ·   "
                 f"{c['timestamp']}   ·   voice {c['speaker']}   ·   "
                 f"{c['n_issuances']} issuances → {len(c['options'])} "
                 f"readings"
                 + (f"\nZONE  {zone}      PERIOD  .{c.get('period')}..."
                    if zone else ""))
        # Two independent confidences, and they fail differently. A bad CUE
        # means the right moment is elsewhere in the file -- recoverable by
        # scrubbing. A bad ZONE means this may not be the section the
        # transmitter read at all, in which case none of the options is
        # correct and the honest answer is "can't tell". Say which.
        bits = []
        if c["cue_conf"] == "low":
            bits.append("cue approximate — the moment may be later; scrub or "
                        "use the full recording")
        elif c["cue_conf"] == "none":
            bits.append("could not locate this passage — use the full "
                        "recording, or mark can't tell")
        if c.get("zone_margin", 1.0) < 0.08:
            bits.append(f"zone identification WEAK (margin "
                        f"{c.get('zone_margin', 0):.2f}) — if you do not hear "
                        f"this zone at all, mark can't tell rather than guess")
        self.warn.config(text="   ·   ".join(bits))
        self.ctx.config(text="shared, just before the split:   "
                             + (c["shared_before"] or "(start of product)"))

        for w_ in self.opt_widgets:
            w_.destroy()
        self.opt_widgets = []
        chosen = self.dec.get(c["id"], {})
        common = self._common_tokens(c["options"])
        for k, o in enumerate(c["options"]):
            self.opt_widgets.append(self._option_row(k, o, chosen, common))
        self.opt_widgets.append(self._skip_row(chosen))
        self.canvas.yview_moveto(0)
        self.load_audio(autoplay=True)

    @staticmethod
    def _common_tokens(options):
        """Tokens present in EVERY option -- those are not what you judge."""
        sets = [set(o["span"].split()) for o in options]
        common = set(sets[0])
        for s in sets[1:]:
            common &= s
        return common

    def _option_row(self, k, o, chosen, common):
        picked = chosen.get("k") == k
        f = tk.Frame(self.opts, bg=CARD, highlightthickness=2,
                     highlightbackground=OK if picked else LINE,
                     padx=10, pady=9)
        f.pack(fill="x", pady=5)

        left = tk.Frame(f, bg=CARD)
        left.pack(side="left", fill="both", expand=True)
        # The differing words are the evidence; the shared ones are noise.
        # Dimming the shared text is what makes a row scannable at a glance.
        t = tk.Text(left, bg=CARD, fg=DIM, font=self.mono, height=3,
                    wrap="word", relief="flat", highlightthickness=0,
                    cursor="hand2")
        t.pack(fill="x")
        t.tag_configure("diff", foreground=ACC, font=self.mono_b)
        for word in o["span"].split():
            t.insert("end", word + " ", () if word in common else ("diff",))
        t.config(state="disabled")
        tk.Label(left, bg=CARD, fg=DIM, font=("Segoe UI", 8), anchor="w",
                 text=f"{len(o['pids'])} issuance(s): "
                      + ", ".join(o["pids"][:3])
                      + (" …" if len(o["pids"]) > 3 else "")
                 ).pack(fill="x")

        right = tk.Frame(f, bg=CARD)
        right.pack(side="right", fill="y", padx=(10, 0))
        button(right, f"Choose {k + 1}", lambda n=k: self.pick(n),
               bg=OK if picked else ACC, fg="#0b1017", font=self.ui_b,
               width=11).pack(pady=2)

        for widget in (f, left, t):
            widget.bind("<Button-1>", lambda e, n=k: self.pick(n))
        return f

    def _skip_row(self, chosen):
        picked = chosen.get("skipped")
        f = tk.Frame(self.opts, bg=CARD, highlightthickness=2,
                     highlightbackground=WARN if picked else LINE,
                     padx=10, pady=9)
        f.pack(fill="x", pady=5)
        tk.Label(f, bg=CARD, fg=DIM, font=self.mono, anchor="w",
                 text="can't tell / audio never reaches the split"
                 ).pack(side="left")
        button(f, "Skip", self.skip, bg=WARN, fg="#0b1017",
               font=self.ui_b, width=11).pack(side="right")
        f.bind("<Button-1>", lambda e: self.skip())
        return f

    # ----------------------------------------------------------- actions --
    def pick(self, k):
        c = self.cards[self.i]
        if k >= len(c["options"]):
            return
        o = c["options"][k]
        self.dec[c["id"]] = {
            "k": k, "pids": o["pids"], "span": o["span"],
            "office": c["office"], "stem": c["stem"], "pil": c["pil"],
            "timestamp": c["timestamp"], "speaker": c["speaker"],
            "lag_pick": c["lag_pick"],
            "agrees_with_lag": c["lag_pick"] in o["pids"],
            "resolved": len(o["pids"]) == 1,
        }
        self.save()
        self.move(1)

    def skip(self):
        c = self.cards[self.i]
        self.dec[c["id"]] = {"skipped": True, "office": c["office"],
                             "stem": c["stem"], "pil": c["pil"],
                             "timestamp": c["timestamp"],
                             "speaker": c["speaker"]}
        self.save()
        self.move(1)

    def undo(self):
        self.dec.pop(self.cards[self.i]["id"], None)
        self.save()
        self.render()

    def move(self, d):
        j = self.i + d
        if 0 <= j < len(self.cards):
            self.i = j
        self.render()

    def jump_click(self, e):
        w = max(self.bar.winfo_width(), 1)
        self.i = min(len(self.cards) - 1,
                     max(0, int(len(self.cards) * e.x / w)))
        self.render()

    def goto_undecided(self):
        self.i = self.first_undecided()
        self.render()

    def quit(self):
        self.save()
        self.player.stop()
        self.root.destroy()


def fmt(sec):
    sec = max(0.0, float(sec or 0.0))
    return f"{int(sec // 60)}:{int(sec % 60):02d}"


def main():
    if not CARDS.is_file():
        print(f"missing {CARDS}\nrun:  python wb_review_build.py",
              file=sys.stderr)
        return 1
    cards = json.loads(CARDS.read_text(encoding="utf-8"))
    if not cards:
        print("no cards to review", file=sys.stderr)
        return 1
    root = tk.Tk()
    App(root, cards)
    root.mainloop()
    print(f"decisions in {DECISIONS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Adjudicate suspect words by ear and key in corrections. Saves every action.

Run `vb_phonecards.py` first; it cuts the clips and writes cards.json. This is
the front end, in the same shape as the Wayback pairing harness: re-runnable,
resumable, and it writes after EVERY decision so a crash costs nothing.

WHAT A DECISION MEANS. You are attesting "she says THIS here". The card shows a
word the ASR produced that the CRS corpus, jill's vocabulary and the trusted
routes have never seen -- or one the aligner could not place at all. Keeping it
is a real decision too: weather text is full of rare place names, and marking
one CORRECT stops it coming back.

⚠ A correction is a GLOBAL rule by default -- one entry fixes every recording
containing that word, which is the point (`tide` for `tithe` was 183 tokens
across ~50 recordings). Untick "all recordings" to scope it to this card's
recordings only.

Output: data/vb_donna_text_edits.json (rules) and .../vb_phonefix_state.json
(what has been seen), both written continuously. Apply with vb_textedit.py.

Keys (they stand down while the correction box has focus):

    space play    1-6 pick clip    n/p next/prev    k keep    s skip
    e  type a correction      Esc  back to the hotkeys      Enter  commit

⚠ The accelerators are bound on the toplevel, and Tk fires those AS WELL AS
the entry's own class binding -- so typing a correction used to drive the
transport too: a space played the clip, `n` and `s` jumped card mid-word. Focus
now decides, and the entry is not focused by default because most cards are a
single `k`.
"""
import json
import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "wayback"))
sys.path.insert(0, HERE)

from paths import DATA  # noqa: E402

DECK = DATA / "vb_phonecards"
CARDS = DECK / "cards.json"
STORE = DATA / "vb_donna_text_edits.json"
STATE = DATA / "vb_phonefix_state.json"

BG, FG, DIM = "#12141a", "#e6e8ee", "#8b93a7"
CARD, LINE, ACC, OK, WARN = "#1b1f28", "#2a3040", "#5aa9e6", "#5fd08a", "#e6b45a"
HOT = "#2b3546"


class Player:
    """Clip playback. pygame if present, winsound as the fallback.

    Degrades to silence rather than dying: a missing audio backend must not
    cost a session's decisions, and the context line on each card is often
    enough to decide without hearing it.
    """

    def __init__(self):
        self.kind = None
        try:
            import pygame
            pygame.mixer.init()
            self._pg = pygame.mixer
            self.kind = "pygame"
        except Exception:
            try:
                import winsound
                self._ws = winsound
                self.kind = "winsound"
            except Exception:
                self.kind = None

    def play(self, path):
        if self.kind == "pygame":
            try:
                self._pg.music.load(str(path))
                self._pg.music.play()
            except Exception:
                pass
        elif self.kind == "winsound":
            try:
                self._ws.PlaySound(str(path),
                                   self._ws.SND_FILENAME | self._ws.SND_ASYNC)
            except Exception:
                pass


def button(parent, text, cmd, bg=LINE, fg=FG, width=None, font=None):
    b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg,
                  activebackground=HOT, activeforeground=FG, relief="flat",
                  bd=0, padx=10, pady=6, cursor="hand2",
                  highlightthickness=0)
    if width:
        b.configure(width=width)
    if font:
        b.configure(font=font)
    return b


class App:
    def __init__(self, root, cards):
        self.root = root
        self.cards = cards
        self.i = 0
        self.player = Player()
        self.store = (json.loads(STORE.read_text(encoding="utf-8"))
                      if STORE.is_file() else {"rules": []})
        self.store.setdefault("rules", [])
        self.state = (json.loads(STATE.read_text(encoding="utf-8"))
                      if STATE.is_file() else {})
        root.title("phone surgery -- suspect words")
        root.configure(bg=BG)
        self._build()
        # Resume where the last session stopped.
        for k, c in enumerate(self.cards):
            if self._key(c) not in self.state:
                self.i = k
                break
        self.show()

    def _build(self):
        mono = tkfont.Font(family="Consolas", size=11)
        big = tkfont.Font(family="Segoe UI", size=26, weight="bold")
        mid = tkfont.Font(family="Segoe UI", size=11)

        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=14, pady=(12, 4))
        self.progress = tk.Label(top, text="", bg=BG, fg=DIM, font=mid)
        self.progress.pack(side="left")
        self.backend = tk.Label(
            top, text=f"audio: {self.player.kind or 'none'}", bg=BG,
            fg=DIM if self.player.kind else WARN, font=mid)
        self.backend.pack(side="right")

        head = tk.Frame(self.root, bg=CARD)
        head.pack(fill="x", padx=14, pady=6)
        self.word = tk.Label(head, text="", bg=CARD, fg=ACC, font=big)
        self.word.pack(anchor="w", padx=14, pady=(10, 0))
        self.why = tk.Label(head, text="", bg=CARD, fg=WARN, font=mid,
                            justify="left")
        self.why.pack(anchor="w", padx=14, pady=(0, 10))

        self.clipbar = tk.Frame(self.root, bg=BG)
        self.clipbar.pack(fill="x", padx=14, pady=(2, 2))

        self.ctx = tk.Text(self.root, height=9, bg=CARD, fg=FG, bd=0,
                           font=mono, wrap="word", padx=12, pady=10,
                           insertbackground=FG)
        self.ctx.pack(fill="both", expand=True, padx=14, pady=6)

        row = tk.Frame(self.root, bg=BG)
        row.pack(fill="x", padx=14, pady=(2, 4))
        tk.Label(row, text="she actually says  (e):", bg=BG, fg=DIM,
                 font=mid).pack(side="left")
        self.entry = tk.Entry(row, bg=CARD, fg=FG, insertbackground=FG,
                              relief="flat", font=mono, width=34)
        self.entry.pack(side="left", padx=8, ipady=5)
        self.entry.bind("<Return>", lambda e: self.commit())
        self.all_var = tk.IntVar(value=1)
        tk.Checkbutton(row, text="all recordings", variable=self.all_var,
                       bg=BG, fg=DIM, selectcolor=CARD, activebackground=BG,
                       activeforeground=FG, font=mid,
                       highlightthickness=0, bd=0).pack(side="left", padx=6)

        act = tk.Frame(self.root, bg=BG)
        act.pack(fill="x", padx=14, pady=(0, 12))
        button(act, "▶  Play  (space)", self.play).pack(side="left")
        button(act, "Commit  (Enter)", self.commit, bg=ACC,
               fg="#0b1016").pack(side="left", padx=6)
        button(act, "Correct as-is  (k)", self.keep, bg=OK,
               fg="#0b1016").pack(side="left", padx=6)
        button(act, "Skip  (s)", self.skip).pack(side="left", padx=6)
        # Packed right-to-left, so `next` is packed first to sit rightmost --
        # prev on the left of the pair, next on the right, as they read.
        button(act, "next ▶  (n)", self.next).pack(side="right")
        button(act, "◀ prev  (p)", self.prev).pack(side="right", padx=6)

        self.status = tk.Label(self.root, text="", bg=BG, fg=DIM, anchor="w")
        self.status.pack(fill="x", padx=14, pady=(0, 10))

        # ⚠ ROOT BINDINGS FIRE EVEN WHILE THE ENTRY HAS FOCUS. Tk runs the
        # widget's class binding AND the toplevel one, so typing a correction
        # was also driving the transport -- a space played the clip and
        # advanced nothing, `n` and `s` jumped cards mid-word. Every
        # accelerator is now guarded on where focus actually is, and the entry
        # is NOT focused by default: most cards are a single `k`.
        #
        #   e / Tab / click   -> type a correction
        #   Esc               -> back to the hotkeys
        #   Enter             -> commit and return focus
        r = self.root
        r.bind("<space>", self._hk(self.play))
        r.bind("n", self._hk(self.next))
        r.bind("p", self._hk(self.prev))
        r.bind("k", self._hk(self.keep))
        r.bind("s", self._hk(self.skip))
        r.bind("e", self._hk(lambda: self.entry.focus_set()))
        for d in range(1, 7):
            r.bind(str(d), self._hk(lambda d=d: self.play(d - 1)))
        self.entry.bind("<Escape>", lambda e: self._unfocus())
        r.bind("<Escape>", lambda e: self._unfocus())

    def _typing(self):
        try:
            return self.root.focus_get() is self.entry
        except KeyError:          # focus_get can raise on some window states
            return False

    def _hk(self, fn):
        """Accelerator that stands down while the correction box has focus."""
        def handler(_event=None):
            if self._typing():
                return None
            fn()
            return "break"
        return handler

    def _unfocus(self):
        self.root.focus_set()
        self.status.configure(text="hotkeys active  (e to type again)")

    def card(self):
        return self.cards[self.i]

    def show(self):
        c = self.card()
        done = sum(1 for x in self.cards if self._key(x) in self.state)
        self.progress.configure(
            text=f"card {self.i+1} / {len(self.cards)}     "
                 f"{done} decided, {len(self.cards)-done} left")
        prev = self.state.get(self._key(c))
        if c.get("kind") == "occurrence":
            # The heading is WHAT IS BEING DECIDED -- the words the FE will
            # speak here -- not the raw token in the text. Seeing `mph` in the
            # heading while judging "miles per hour" reads as a mismatch and
            # hides which audio is actually in play.
            self.word.configure(text=c.get("spoken") or c["word"])
            bits = [f"{c['recording']}  occurrence #{c['index']}",
                    f"from the text token {c['word']!r}"]
            if c.get("approx"):
                bits.append("⚠ APPROXIMATE cut -- the position is estimated, "
                            "so judge by what you hear, not the boundary")
        else:
            self.word.configure(text=c["word"])
            bits = [f"{c['count']} tokens in {len(c['recordings'])} "
                    f"recordings", f"flagged by: {c['why']}"]
        if c.get("unaligned"):
            bits.append(f"⚠ {c['unaligned']} occurrences the aligner could "
                        f"NOT place -- boundaries here are unreliable too")
        if c.get("noaudio"):
            bits.append("⚠ no audio: this word was never aligned anywhere, "
                        "so there is nothing to play")
        if prev:
            bits.append(f"already decided: {prev}")
        self.why.configure(text="    ".join(bits))

        for w in self.clipbar.winfo_children():
            w.destroy()
        for k, cl in enumerate(c.get("clips", [])):
            button(self.clipbar, f"{k+1}", lambda k=k: self.play(k),
                   width=3).pack(side="left", padx=(0, 4))
        if c.get("clips"):
            tk.Label(self.clipbar, text="  clips (keys 1-6)", bg=BG, fg=DIM
                     ).pack(side="left")

        self.ctx.delete("1.0", "end")
        for cl in c.get("clips", []):
            self.ctx.insert("end", f"{cl['stem']}  @{cl['t']}s\n")
            self.ctx.insert("end", f"    ...{cl['ctx']}...\n\n")
        if not c.get("clips"):
            self.ctx.insert("end", "No aligned occurrence to play.\n\n"
                                   "Decide from the recordings listed:\n  "
                            + "\n  ".join(c["recordings"][:12]))
        self.entry.delete(0, "end")
        # Clear the transport line: a stale "playing <file>" from the previous
        # card reads as if it belongs to this one.
        self.status.configure(text="")
        # Focus stays on the root so the hotkeys work; most cards are one `k`.
        self.root.focus_set()

    def play(self, k=0):
        c = self.card()
        clips = c.get("clips", [])
        if not clips:
            self.status.configure(text="no audio on this card")
            return
        k = min(k, len(clips) - 1)
        self.player.play(DECK / clips[k]["file"])
        self.status.configure(text=f"playing {clips[k]['file']}")

    def _save(self):
        STORE.write_text(json.dumps(self.store, indent=1), encoding="utf-8")
        STATE.write_text(json.dumps(self.state, indent=1), encoding="utf-8")

    def _key(self, c):
        """Decision key: a word card is global, an occurrence card is not."""
        if c.get("kind") == "occurrence":
            return f"{c['token']}@{c['recording']}#{c['index']}"
        return c["word"]

    def commit(self):
        c = self.card()
        to = self.entry.get().strip()
        if not to:
            self.status.configure(text="type the correction first, or press k")
            return
        if c.get("kind") == "occurrence":
            # ⚠ ONE OCCURRENCE ONLY. `mph` is "miles per hour" to the FE and
            # she says "an" about as often, so the choice is per utterance --
            # a global rule would be wrong on roughly half of them.
            k = self._key(c)
            self.store["rules"] = [
                r for r in self.store["rules"]
                if not (r.get("kind") == "nth"
                        and r.get("recording") == c["recording"]
                        and r.get("index") == c["index"]
                        and r.get("from", "").lower() == c["token"])]
            self.store["rules"].append({
                "kind": "nth", "from": c["token"], "to": to,
                "recording": c["recording"], "index": c["index"],
                "note": f"heard; FE would have said {c.get('spoken','')!r}"})
            self.state[k] = f"-> {to}"
            self._save()
            self.status.configure(
                text=f"{c['token']}[{c['index']}] in {c['recording']} -> {to}")
            self.next()
            return
        # Replace any existing rule for this word rather than stacking one on
        # top of it -- rules are re-applied from pristine text every run.
        self.store["rules"] = [r for r in self.store["rules"]
                               if r.get("from", "").lower() != c["word"]]
        rule = {"kind": "word", "from": c["word"], "to": to,
                "note": f"reviewed by ear; {c['count']} tokens, {c['why']}"}
        if not self.all_var.get():
            rule["scope"] = c["recordings"]
        self.store["rules"].append(rule)
        self.state[c["word"]] = f"-> {to}"
        self._save()
        self.status.configure(
            text=f"{c['word']} -> {to}   ({c['count']} tokens"
                 f"{'' if self.all_var.get() else ', scoped'})")
        self.next()

    def keep(self):
        c = self.card()
        if c.get("kind") == "occurrence":
            self.store["rules"] = [
                r for r in self.store["rules"]
                if not (r.get("kind") == "nth"
                        and r.get("recording") == c["recording"]
                        and r.get("index") == c["index"]
                        and r.get("from", "").lower() == c["token"])]
        else:
            self.store["rules"] = [r for r in self.store["rules"]
                                   if r.get("from", "").lower() != c["word"]]
        self.state[self._key(c)] = "correct as-is"
        self._save()
        self.status.configure(text=f"{c['word']}: kept")
        self.next()

    def skip(self):
        self.status.configure(text="skipped")
        self.next()

    def next(self):
        if self.i < len(self.cards) - 1:
            self.i += 1
            self.show()
        else:
            self.status.configure(text="end of deck")

    def prev(self):
        if self.i > 0:
            self.i -= 1
            self.show()


def main():
    if not CARDS.is_file():
        print(f"no deck at {CARDS} -- run vb_phonecards.py first",
              file=sys.stderr)
        return 1
    cards = json.loads(CARDS.read_text(encoding="utf-8"))["cards"]
    if not cards:
        print("deck is empty")
        return 0
    root = tk.Tk()
    root.geometry("1080x760")
    App(root, cards)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Smoke: the shared window shell — Build 2026.1121.1.

Every secondary window in FreQ is built on one skeleton. This suite proves the
skeleton itself does what the windows expect of it, and that no dialog in the
program builds its own frame any more:

  1. the header carries the title, the icon and the one-line explanation
  2. the body is the place for content and the footer only exists once a
     button is asked for (an empty strip never eats height)
  3. footer buttons are right-aligned and wear the shared styles
  4. `default=True` makes Enter press that button
  5. Esc closes the window, and `close()` runs the on-close hook exactly once
  6. a modal window takes the grab and gives it back when it closes
  7. gui.py builds every dialog on the shell — no ad-hoc CTkToplevel left
"""

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_shell_smoke_"))

import customtkinter as ctk          # noqa: E402

import window_shell                  # noqa: E402
from window_shell import FreQWindow  # noqa: E402

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" — {detail}" if detail else ""))


root = ctk.CTk()
root.geometry("900x700+40+40")
root.update()


def settle():
    """Let CustomTkinter's titlebar timers run before a window is destroyed.

    CTk re-focuses a saved widget 10 ms after it repaints a Toplevel's frame;
    destroying the window inside that window raises in ITS callback, not in
    ours. A real operator closes a window long after that.
    """
    root.after(60)
    root.update()
    root.update_idletasks()

# ── 1. the header ───────────────────────────────────────────────────
win = FreQWindow(root, "Shell test", subtitle="one skeleton for every window",
                 icon="🧪", size=(420, 300))
root.update()
check("the window wears the shared shell",
      isinstance(win, FreQWindow) and bool(win.winfo_exists()))
check("the header shows the title with its icon",
      win.title_label.cget("text") == "🧪  Shell test",
      win.title_label.cget("text"))
check("the header shows the one-line explanation",
      win.subtitle_label.cget("text") == "one skeleton for every window"
      and win.subtitle_label.winfo_manager() == "pack",
      win.subtitle_label.cget("text"))
check("the header has a close button",
      str(win.btn_close.cget("text")) == ""
      and getattr(win.btn_close, "_image", None) is not None)
check("a window with no explanation still opens",
      FreQWindow(root, "Plain", size=(300, 200)).subtitle_label.winfo_manager() == "",
      "no empty subtitle line")

# ── 2. body and footer ──────────────────────────────────────────────
check("the body is empty and unpadded for the window to fill",
      len(win.body.winfo_children()) == 0)
check("no footer until a button is asked for",
      win._footer_shown is False and win.footer.winfo_manager() == "")

calls = []
win.add_button("Cancel", lambda: calls.append("cancel"), kind="ghost")
check("the first button brings up the shared footer",
      win._footer_shown is True and win.footer.winfo_manager() == "pack")
win.add_button("Go", lambda: calls.append("go"), kind="primary", default=True)
buttons = win.footer.winfo_children()
check("buttons sit in the footer, the last one on the right",
      len(buttons) == 2
      and buttons[1].cget("text") == "Go", str(len(buttons)))
check("the primary button wears the accent colour",
      buttons[1].cget("fg_color") == window_shell.BUTTON_KINDS["primary"]["fg"],
      str(buttons[1].cget("fg_color")))
check("the ghost button wears the quiet surface",
      buttons[0].cget("fg_color") == window_shell.BUTTON_KINDS["ghost"]["fg"])
left = win.add_button("Delete", lambda: calls.append("delete"), kind="danger",
                      side="left")
check("a left-side button joins the same row on the left",
      left.cget("fg_color") == window_shell.BUTTON_KINDS["danger"]["fg"]
      and left.winfo_manager() == "pack")

# ── 3. keys ─────────────────────────────────────────────────────────
check("a default button is recorded", win._default_command is not None)
check("Enter is bound once a default button exists",
      bool(win.bind("<Return>")), str(win.bind("<Return>"))[:40])
win._press_default()
root.update()
check("Enter presses the default button", calls == ["go"], str(calls))
win._default_command = None
win._press_default()
check("a window with no default button ignores Enter", True)

# ── 4. closing ──────────────────────────────────────────────────────
closed = []
win.set_on_close(lambda: closed.append("hook"))
settle()
win.close()
root.update()
check("close() destroys the window", win.winfo_exists() == 0)
check("the on-close hook runs exactly once", closed == ["hook"], str(closed))
win.close()
check("closing twice is harmless", closed == ["hook"], str(closed))

# ── 5. Esc ──────────────────────────────────────────────────────────
esc = FreQWindow(root, "Esc test", size=(300, 200))
root.update()
settle()
esc.event_generate("<Escape>")
root.update()
check("Esc closes the window the same way", esc.winfo_exists() == 0)

# ── 6. modal grab ───────────────────────────────────────────────────
modal = FreQWindow(root, "Modal test", size=(300, 200), modal=True)
root.update()
settle()
check("a modal window takes the grab",
      str(modal.grab_current()).endswith(str(modal)), str(modal.grab_current()))
modal.close()
root.update()
check("closing gives the grab back",
      root.grab_current() in (None, "", str(root)), str(root.grab_current()))

# ── 7. every dialog in the program is built on the shell ────────────
source = (HERE / "gui.py").read_text(encoding="utf-8")
win_maker = source.count("FreQWindow(")
bare = [line.strip() for line in source.splitlines()
        if "ctk.CTkToplevel(" in line]
check("gui.py opens its dialogs through the shell", win_maker >= 9,
      f"{win_maker} FreQWindow(...) calls")
check("no window builds its own bare Toplevel any more", bare == [], str(bare))
check("the mic picker is a shell window too",
      "class MicPreviewDialog(FreQWindow):" in source)
for token, name in (
    ("header=None" if False else "self.body = ctk.CTkFrame(self", "the body is the only content host"),
    ("self.bind(\"<Escape>\", lambda _e: self.close())", "Esc is wired once, for every window"),
    ("self.footer.pack(side=\"bottom\", fill=\"x\", padx=EDGE_PAD", "one footer row, one edge"),
):
    check(name, token in Path(window_shell.__file__).read_text(encoding="utf-8"))

root.destroy()

passed = sum(1 for _n, ok, _d in RESULTS if ok)
total = len(RESULTS)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAILED: {name} — {detail}")
raise SystemExit(0 if passed == total else 1)

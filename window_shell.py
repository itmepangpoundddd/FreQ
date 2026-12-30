#!/usr/bin/env python3
"""One window skeleton for every window FreQ opens besides the main one.

The main window wears the Windows frame. The smaller windows FreQ opens (note
line, rename, filters, mic tools, scheduler, update, editor, studio display)
used to be built inline, each with its own padding, its own title label, its
own button row and its own idea of where a window should open — so every
dialog looked like it came from a different program.

`FreQWindow` is that one skeleton:

  * the same header: icon, title, a one-line explanation, a close button,
  * the same body (`self.body`) for whatever the window is for,
  * the same footer row of buttons (`add_button`), right-aligned,
  * the same size rules, centered on the window it belongs to,
  * the same keys: `Esc` closes, `Enter` presses the default button,
  * read-only use: it never touches the broadcast.

A window fills `.body` and adds its buttons to the footer. Nothing else.
"""

from __future__ import annotations

from typing import Callable, Optional

import customtkinter as ctk

from theme import COLORS, FONT_SIZES, RADII

HEADER_HEIGHT = 52         # title + subtitle + the air around them
EDGE_PAD = 16              # the same left/right edge in header, body and footer

# One style per meaning, so two "Save" buttons never look different.
BUTTON_KINDS = {
    "primary":  {"fg": COLORS["accent"], "hover": COLORS["accent_hover"],
                 "text": "#ffffff"},
    "success":  {"fg": COLORS["green"], "hover": COLORS["green_hover"],
                 "text": "#000000"},
    "danger":   {"fg": COLORS["red"], "hover": COLORS["red_hover"],
                 "text": "#ffffff"},
    "ghost":    {"fg": COLORS["bg_hover"], "hover": COLORS["border"],
                 "text": COLORS["text"]},
    "quiet":    {"fg": "transparent", "hover": COLORS["bg_hover"],
                 "text": COLORS["text2"]},
}


class FreQWindow(ctk.CTkToplevel):
    """The frame every secondary window in FreQ shares."""

    def __init__(self, master, title: str, *, subtitle: str = "",
                 icon: str = "", size: Optional[tuple] = None,
                 min_size: Optional[tuple] = None,
                 resizable: tuple = (False, False),
                 modal: bool = True,
                 on_close: Optional[Callable] = None) -> None:
        super().__init__(master)
        self._master = master
        self._on_close = on_close
        self._closed = False
        self._default_command = None

        self.configure(fg_color=COLORS["bg"])
        try:
            self.title(title)
        except Exception:
            pass
        if size:
            try:
                self.geometry(f"{int(size[0])}x{int(size[1])}")
            except Exception:
                pass
        if min_size:
            try:
                self.minsize(int(min_size[0]), int(min_size[1]))
            except Exception:
                pass
        try:
            self.resizable(bool(resizable[0]), bool(resizable[1]))
        except Exception:
            pass

        self.header = self._build_header(title, subtitle, icon)
        # The body is what a window fills; the footer only exists once the
        # window asks for a button, so an empty strip never eats height.
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.footer = ctk.CTkFrame(self, fg_color="transparent", height=1)
        self.body.pack(fill="both", expand=True)
        self._footer_shown = False

        self.bind("<Escape>", lambda _e: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)
        if modal:
            try:
                self.transient(master)
                self.grab_set()
            except Exception:
                pass
        self.center_on_parent()

    # ── Chrome ──────────────────────────────────────────────────────
    def _build_header(self, title: str, subtitle: str, icon: str):
        """Title, one-line explanation and the close button, always the same.

        This strip replaces the label each dialog used to draw for itself, so
        a title sits in the same place in every window. `icon` is an SVG
        icon name (see icons.py); an unknown value is still shown as text.
        """
        header = ctk.CTkFrame(self, fg_color=COLORS["bg_card"], corner_radius=0,
                              height=HEADER_HEIGHT)
        header.pack(fill="x")
        header.pack_propagate(False)

        left = ctk.CTkFrame(header, fg_color="transparent")
        left.pack(side="left", fill="y", padx=(EDGE_PAD, 0), pady=6)
        img = None
        if icon:
            try:
                from icons import get_tk_image
                img = get_tk_image(icon, 16, COLORS["text"])
            except Exception:
                img = None
        if img is not None:
            ctk.CTkLabel(left, text="", image=img).pack(side="left", padx=(0, 6))
            text = str(title)
        else:
            text = f"{icon}  {title}".strip() if icon else str(title)
        title_holder = ctk.CTkFrame(left, fg_color="transparent")
        title_holder.pack(side="left")
        self.title_label = ctk.CTkLabel(
            title_holder, text=text, anchor="w",
            font=ctk.CTkFont(size=FONT_SIZES["lg"], weight="bold"),
            text_color=COLORS["text"])
        self.title_label.pack(anchor="w")
        self.subtitle_label = ctk.CTkLabel(
            title_holder, text=str(subtitle or ""), anchor="w",
            font=ctk.CTkFont(size=FONT_SIZES["xs"]),
            text_color=COLORS["text3"])
        if subtitle:
            self.subtitle_label.pack(anchor="w")

        close_img = None
        try:
            from icons import get_tk_image
            close_img = get_tk_image("close", 14, COLORS["text2"])
        except Exception:
            close_img = None
        self.btn_close = ctk.CTkButton(
            header, text="" if close_img is not None else "✕", image=close_img,
            width=30, height=26,
            corner_radius=RADII["md"], fg_color="transparent",
            hover_color=COLORS["red_hover"], text_color=COLORS["text2"],
            font=ctk.CTkFont(size=FONT_SIZES["md"]), command=self.close)
        self.btn_close.pack(side="right", padx=(0, 10))

        # A hairline keeps the header apart from the content at a glance.
        ctk.CTkFrame(self, fg_color=COLORS["border"], height=1).pack(fill="x")
        return header

    def add_button(self, text: str, command: Callable, *, kind: str = "ghost",
                   width: int = 96, height: int = 30, side: str = "right",
                   default: bool = False, icon: str = ""):
        """Add one footer button — the same row in every window.

        ``kind`` picks the meaning (primary / success / danger / ghost /
        quiet), so the same action always wears the same colour. ``default``
        makes ``Enter`` press this button.
        """
        style = BUTTON_KINDS.get(str(kind), BUTTON_KINDS["ghost"])
        if not self._footer_shown:
            self.footer.pack(side="bottom", fill="x", padx=EDGE_PAD,
                             pady=(2, 12), before=self.body)
            self._footer_shown = True
        img = None
        if icon:
            try:
                from icons import get_tk_image
                img = get_tk_image(icon, 14, style["text"])
            except Exception:
                img = None
        button = ctk.CTkButton(
            self.footer, text=text, command=command, width=width,
            height=height, corner_radius=RADII["md"], fg_color=style["fg"],
            hover_color=style["hover"], text_color=style["text"],
            image=img, compound="left" if img is not None else "center")
        button.pack(side=side, padx=(0, 8) if side == "left" else (8, 0))
        if default:
            self._default_command = command
            self.bind("<Return>", self._press_default)
        return button

    def _press_default(self, _event=None) -> None:
        """Enter presses the window's default button, if it has one."""
        command = self._default_command
        if command is not None:
            command()

    def set_on_close(self, callback: Optional[Callable]) -> None:
        """Run this when the window closes — the X, Esc or close() alike.

        A window whose edits must be kept (the master chain, for one) puts
        its "apply" here, so every way out saves the same thing.
        """
        self._on_close = callback

    def center_on_parent(self) -> None:
        """Open in the middle of the window this one belongs to."""
        try:
            self.update_idletasks()
            width = self.winfo_width()
            height = self.winfo_height()
            if width <= 1:
                width = self.winfo_reqwidth()
            if height <= 1:
                height = self.winfo_reqheight()
            parent = self._master
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            if pw <= 1 or ph <= 1:
                return
            x = px + max(0, (pw - width) // 2)
            y = py + max(0, (ph - height) // 2)
            self.geometry(f"+{int(x)}+{int(y)}")
        except Exception:
            pass

    # ── Lifecycle ───────────────────────────────────────────────────
    def close(self) -> None:
        """Close once, whatever asked for it (button, Esc, the window X)."""
        if self._closed:
            return
        self._closed = True
        try:
            self.grab_release()
        except Exception:
            pass
        callback, self._on_close = self._on_close, None
        try:
            self.destroy()
        except Exception:
            pass
        if callback is not None:
            try:
                callback()
            except Exception:
                pass

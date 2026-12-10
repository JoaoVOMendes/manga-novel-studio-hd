"""Shared ttk dark styling and bounded log helpers."""

from tkinter import ttk
import customtkinter as ctk

from manga_studio.config import FONT_FAMILY, THEME


def apply_dark_ttk_style(root) -> None:
    """Configure crisp dark clam styling for ttk.Treeview and ttk.Scrollbar widgets."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass

    style.configure(
        "Studio.Treeview",
        background=THEME["input_bg"],
        foreground=THEME["text_main"],
        fieldbackground=THEME["input_bg"],
        borderwidth=0,
        relief="flat",
        rowheight=30,
        font=(FONT_FAMILY, 10),
    )
    style.map(
        "Studio.Treeview",
        background=[("selected", THEME["primary"])],
        foreground=[("selected", "#ffffff")],
    )

    style.configure(
        "Studio.Treeview.Heading",
        background=THEME["surface_alt"],
        foreground=THEME["text_main"],
        borderwidth=0,
        relief="flat",
        padding=(8, 6),
        font=(FONT_FAMILY, 10, "bold"),
    )
    style.map(
        "Studio.Treeview.Heading",
        background=[("active", THEME["surface_hover"])],
    )

    style.configure(
        "Studio.Vertical.TScrollbar",
        background=THEME["surface_alt"],
        troughcolor=THEME["input_bg"],
        bordercolor=THEME["input_bg"],
        arrowcolor=THEME["text_muted"],
        relief="flat",
        width=10,
    )
    style.map(
        "Studio.Vertical.TScrollbar",
        background=[("active", THEME["surface_hover"])],
    )


def make_section_header(parent, title: str, subtitle: str = "") -> ctk.CTkFrame:
    """Create a flat editorial header strip for a workspace view."""
    frame = ctk.CTkFrame(parent, fg_color="transparent")
    frame.pack(fill="x", padx=16, pady=(16, 8))
    ctk.CTkLabel(
        frame,
        text=title,
        font=(FONT_FAMILY, 18, "bold"),
        text_color=THEME["text_main"],
    ).pack(anchor="w")
    if subtitle:
        ctk.CTkLabel(
            frame,
            text=subtitle,
            font=(FONT_FAMILY, 11),
            text_color=THEME["text_muted"],
        ).pack(anchor="w", pady=(2, 0))
    return frame


def append_bounded_log(textbox: ctk.CTkTextbox, message: str, max_lines: int = 450) -> None:
    """Append message to a CTkTextbox and trim excess oldest lines for smooth UI performance."""
    textbox.insert("end", message)
    try:
        line_count = int(textbox.index("end-1c").split(".")[0])
        if line_count > max_lines:
            excess = line_count - max_lines
            textbox.delete("1.0", f"{excess + 1}.0")
    except Exception:
        pass
    textbox.see("end")

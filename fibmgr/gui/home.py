"""Home page — module selection tiles."""

from __future__ import annotations

import customtkinter as ctk


class HomePage(ctk.CTkFrame):
    def __init__(self, app: "FibMgrApp") -> None:  # type: ignore[name-defined]
        super().__init__(app, fg_color="transparent")
        self.app = app
        self._build()

    def _build(self) -> None:
        # ── Header bar ───────────────────────────────────────────────
        header = ctk.CTkFrame(self, height=72, corner_radius=0)
        header.pack(fill="x")
        header.pack_propagate(False)

        ctk.CTkLabel(
            header,
            text="FibMgr",
            font=ctk.CTkFont(size=26, weight="bold"),
        ).pack(side="left", padx=24, pady=14)

        if self.app.client:
            status_text = f"✓  {self.app._host}"
            status_color = "#3c9b3c"
        else:
            status_text = "⚠  Not connected  (check ~/.env)"
            status_color = "#d94040"

        ctk.CTkLabel(
            header,
            text=status_text,
            text_color=status_color,
            font=ctk.CTkFont(size=13),
        ).pack(side="right", padx=24)

        # ── Sub-title ────────────────────────────────────────────────
        ctk.CTkLabel(
            self,
            text="HC3 HomeCenter Manager — choose a module",
            font=ctk.CTkFont(size=14),
            text_color="gray60",
        ).pack(pady=(22, 4))

        # ── Module grid ──────────────────────────────────────────────
        grid = ctk.CTkFrame(self, fg_color="transparent")
        grid.pack(padx=50, pady=20, expand=True)

        MODULES = [
            (
                "📦  Backup & Restore",
                "Back up and restore QuickApps, Scenes,\n"
                "Variables, Custom Events and Profiles.",
                True,
                self.app.show_backup,
            ),
            (
                "�  Resource Browser",
                "Inspect QuickApps, Scenes, Variables\nand Profiles on the HC3.",
                True,
                self.app.show_browser,
            ),
            (
                "🚨  Alarm / Access",
                "Alarm partitions and access-control zones.\n(coming soon)",
                False,
                None,
            ),
            (
                "🌡  Climate",
                "Climate zones and thermostat management.\n(coming soon)",
                False,
                None,
            ),
        ]

        for idx, (title, desc, enabled, cmd) in enumerate(MODULES):
            row, col = divmod(idx, 2)
            tile = _ModuleTile(grid, title, desc, enabled=enabled, command=cmd)
            tile.grid(row=row, column=col, padx=16, pady=16, sticky="nsew")

        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)


class _ModuleTile(ctk.CTkFrame):
    """A clickable (or greyed-out) module card."""

    def __init__(
        self,
        parent,
        title: str,
        description: str,
        enabled: bool,
        command,
    ) -> None:
        super().__init__(parent, width=340, height=160, corner_radius=14)
        self.pack_propagate(False)

        btn = ctk.CTkButton(
            self,
            text=title,
            font=ctk.CTkFont(size=15, weight="bold"),
            anchor="w",
            height=44,
            state="normal" if enabled else "disabled",
            command=command,
            corner_radius=8,
        )
        btn.pack(fill="x", padx=12, pady=(14, 6))

        ctk.CTkLabel(
            self,
            text=description,
            font=ctk.CTkFont(size=12),
            justify="left",
            anchor="w",
            wraplength=300,
            text_color="gray55" if not enabled else "gray75",
        ).pack(fill="x", padx=16, pady=(0, 12))

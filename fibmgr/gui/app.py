"""Main application window for fibmgr GUI."""

from __future__ import annotations

import customtkinter as ctk

from ..config import get_config
from ..client import HC3Client

ctk.set_appearance_mode("System")   # follows macOS / Windows dark-mode setting
ctk.set_default_color_theme("blue")


def run_gui() -> None:
    """Entry point: create and run the main window."""
    app = FibMgrApp()
    app.mainloop()


class FibMgrApp(ctk.CTk):
    """Root window.  Manages a single visible page frame at a time."""

    def __init__(self) -> None:
        super().__init__()
        self.title("FibMgr — HC3 Manager")
        self.geometry("960x680")
        self.minsize(820, 560)

        self.client: HC3Client | None = None
        self._config_error: str = ""

        try:
            config = get_config()
            self.client = HC3Client.from_config(config)
            self._host: str = config["host"]
        except SystemExit as exc:
            self._config_error = str(exc)
            self._host = ""

        self._current_frame: ctk.CTkFrame | None = None
        self.show_home()

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    def show_home(self) -> None:
        from .home import HomePage
        self._switch_frame(HomePage(self))

    def show_backup(self) -> None:
        from .backup_ui import BackupPage
        self._switch_frame(BackupPage(self))

    def show_browser(self) -> None:
        from .browser_ui import ResourceBrowserPage
        self._switch_frame(ResourceBrowserPage(self))

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _switch_frame(self, frame: ctk.CTkFrame) -> None:
        if self._current_frame is not None:
            self._current_frame.destroy()
        self._current_frame = frame
        frame.pack(fill="both", expand=True)

"""Backup & Restore page."""

from __future__ import annotations

import json
import queue
import sys
import threading
from pathlib import Path

import click
import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ..backup.backup import (
    RESOURCE_DEFS, RESOURCE_TYPES, TS_PATTERN,
    find_files_for_id, backup_type, backup_all,
)
from ..backup.restore import restore_all

# ── Resource-type display data ────────────────────────────────────────────────

_TYPE_KEYS = ["all"] + RESOURCE_TYPES
_TYPE_LABELS = {
    "all": "All",
    "quickapps": "QuickApps",
    "scenes": "Scenes",
    "variables": "Variables",
    "customevents": "Custom Events",
    "profiles": "Profiles",
}
_TYPE_DISPLAY = [_TYPE_LABELS[k] for k in _TYPE_KEYS]

# HC3 live browser columns per type: (col_id, heading, width, stretch)
_HC3_COLUMNS: dict[str, list[tuple]] = {
    "quickapps":    [("id","ID",56,False), ("name","Name",200,True), ("type","QA Type",140,True)],
    "scenes":       [("id","ID",56,False), ("name","Name",260,True), ("enabled","Enabled",70,False)],
    "variables":    [("name","Name",200,True), ("value","Value",220,True), ("readOnly","Read-only",72,False)],
    "customevents": [("name","Name",200,True), ("userDescription","Description",360,True)],
    "profiles":     [("id","ID",56,False), ("name","Name",380,True)],
}

# Backup-files browser columns
_FILE_COLUMNS_ALL = [
    ("typelabel", "Type",     110, False),
    ("id",        "ID / Name",160, True),
    ("name",      "Name",     180, True),
    ("versions",  "Ver.",      44, False),
    ("latest",    "Latest backup", 168, False),
]
_FILE_COLUMNS_TYPE = [
    ("id",       "ID / Name",  160, True),
    ("name",     "Name",       200, True),
    ("versions", "Ver.",        44, False),
    ("latest",   "Latest backup", 180, False),
]


# ── Treeview theming ──────────────────────────────────────────────────────────

def _apply_tree_style(style_name: str) -> None:
    mode = ctk.get_appearance_mode()
    s = ttk.Style()
    s.theme_use("clam")
    if mode == "Dark":
        bg, fg, headbg, selbg = "#2b2b2b", "#dce4ee", "#1f1f1f", "#1f538d"
    else:
        bg, fg, headbg, selbg = "#f0f0f0", "#111111", "#dedede", "#3b8ed0"
    s.configure(style_name,
        background=bg, foreground=fg, fieldbackground=bg,
        rowheight=24, borderwidth=0, font=("", 12))
    s.configure(f"{style_name}.Heading",
        background=headbg, foreground=fg, relief="flat", padding=(4, 4))
    s.map(style_name,
        background=[("selected", selbg)], foreground=[("selected", "#ffffff")])




# ── Background helpers ────────────────────────────────────────────────────────

class _Redirect:
    def __init__(self, callback) -> None:
        self._cb = callback

    def write(self, text: str) -> None:
        if text:
            self._cb(text)

    def flush(self) -> None:
        pass


class _GUIConfirm:
    """Thread-safe replacement for click.confirm()."""

    def __init__(self, parent_widget) -> None:
        self._parent = parent_widget
        self._q: queue.Queue[bool] = queue.Queue()

    def __call__(self, prompt: str, default: bool = False, **kwargs) -> bool:
        self._parent.after(0, self._show, prompt)
        return self._q.get()

    def _show(self, prompt: str) -> None:
        result = messagebox.askyesno("Confirm", prompt, parent=self._parent)
        self._q.put(result)


def _scan_backup_dir(input_dir: Path, type_key: str) -> list[dict]:
    """Return one row per backed-up resource by scanning backup files on disk."""
    types = RESOURCE_TYPES if type_key == "all" else [type_key]
    rows: list[dict] = []
    for tkey in types:
        defn = RESOURCE_DEFS[tkey]
        ext = defn["ext"]
        type_dir = input_dir / tkey
        if not type_dir.exists():
            continue
        # Collect unique IDs in this subdir
        ids: set[str] = set()
        for f in type_dir.iterdir():
            if f.suffix != ext:
                continue
            prefix, _, ts = f.stem.rpartition("_")
            if TS_PATTERN.match(ts) and prefix:
                ids.add(prefix)
        for rid in sorted(ids, key=lambda x: (x.isdigit() and int(x), x)):
            files = find_files_for_id(type_dir, rid, ext)
            if not files:
                continue
            latest_raw = files[-1].stem.rsplit("_", 1)[1]           # YYYY-MM-DDTHH-MM-SS
            latest_fmt = latest_raw[:10] + " " + latest_raw[11:].replace("-", ":")
            # Try to read the resource name from the latest backup file
            name = ""
            try:
                data = json.loads(files[-1].read_text(encoding="utf-8"))
                name = str(data.get("name", ""))
            except Exception:
                pass
            rows.append({
                "_type": tkey,
                "typelabel": _TYPE_LABELS.get(tkey, tkey),
                "id": rid,
                "name": name,
                "versions": str(len(files)),
                "latest": latest_fmt,
            })
    return rows


# ── Main page ─────────────────────────────────────────────────────────────────

class BackupPage(ctk.CTkFrame):
    def __init__(self, app) -> None:
        super().__init__(app, fg_color="transparent")
        self.app = app
        self._busy = False
        self._hc3_loading = False
        self._build()

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # ── Header ──────────────────────────────────────────────────
        bar = ctk.CTkFrame(self, height=60, corner_radius=0)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        ctk.CTkButton(bar, text="← Back", width=90, command=self.app.show_home).pack(
            side="left", padx=16, pady=10)
        ctk.CTkLabel(bar, text="Backup & Restore",
                     font=ctk.CTkFont(size=18, weight="bold")).pack(side="left", padx=8)

        # ── Tabs ────────────────────────────────────────────────────
        self._tabs = ctk.CTkTabview(self, command=self._on_tab_change)
        self._tabs.pack(fill="both", expand=False, padx=16, pady=(8, 0))
        self._tabs.add("  Backup  ")
        self._tabs.add("  Restore  ")

        self._build_backup_tab(self._tabs.tab("  Backup  "))
        self._build_restore_tab(self._tabs.tab("  Restore  "))

        # ── Shared log ──────────────────────────────────────────────
        log_frame = ctk.CTkFrame(self)
        log_frame.pack(fill="both", expand=True, padx=16, pady=(4, 14))
        ctk.CTkLabel(log_frame, text="Output",
                     font=ctk.CTkFont(size=12, weight="bold"), anchor="w").pack(
            fill="x", padx=10, pady=(6, 2))
        self._log = ctk.CTkTextbox(
            log_frame, font=ctk.CTkFont(family="Courier", size=12), state="disabled")
        self._log.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    # ── Backup tab ───────────────────────────────────────────────────────────

    def _build_backup_tab(self, tab: ctk.CTkFrame) -> None:
        # Filter row
        filt = ctk.CTkFrame(tab, fg_color="transparent")
        filt.pack(fill="x", pady=(8, 4))
        ctk.CTkLabel(filt, text="Resource type:").pack(side="left", padx=(0, 6))
        self._bk_type_var = ctk.StringVar(value="All")
        self._bk_type_menu = ctk.CTkOptionMenu(
            filt, values=_TYPE_DISPLAY, variable=self._bk_type_var, width=160)
        self._bk_type_menu.pack(side="left", padx=(0, 18))
        ctk.CTkLabel(filt, text="ID / Name filter:").pack(side="left", padx=(0, 6))
        self._bk_id_entry = ctk.CTkEntry(filt, width=180, placeholder_text="leave blank for all")
        self._bk_id_entry.pack(side="left", padx=(0, 8))
        self._bk_id_entry.bind("<KeyRelease>", lambda _e: self._bk_apply_filter())
        ctk.CTkButton(filt, text="✕ Clear", width=68, command=self._bk_clear_id).pack(side="left")
        self._bk_type_var.trace_add("write", lambda *_: self.after(50, self._bk_refresh))

        # HC3 browser
        browser = ctk.CTkFrame(tab, corner_radius=8)
        browser.pack(fill="x", pady=(4, 6))
        bh = ctk.CTkFrame(browser, fg_color="transparent", height=30)
        bh.pack(fill="x", padx=10, pady=(6, 2))
        bh.pack_propagate(False)
        self._bk_browser_lbl = ctk.CTkLabel(
            bh, text="Resources on HC3",
            font=ctk.CTkFont(size=12, weight="bold"), anchor="w")
        self._bk_browser_lbl.pack(side="left")
        self._bk_refresh_btn = ctk.CTkButton(
            bh, text="↻ Refresh", width=82, height=24, command=self._bk_refresh)
        self._bk_refresh_btn.pack(side="right")
        self._bk_status = ctk.CTkLabel(bh, text="", font=ctk.CTkFont(size=11), text_color="gray55")
        self._bk_status.pack(side="right", padx=(0, 10))

        self._bk_tree = self._make_tree(browser, height=6)
        self._bk_tree.bind("<<TreeviewSelect>>", self._bk_on_select)
        self._bk_rows: list[dict] = []
        self._bk_set_columns("quickapps")

        # Options + Run button
        opts = ctk.CTkFrame(tab, fg_color="transparent")
        opts.pack(fill="x", pady=(2, 6))

        dr = ctk.CTkFrame(opts, fg_color="transparent")
        dr.pack(fill="x", pady=2)
        ctk.CTkLabel(dr, text="Output dir:", width=82, anchor="w").pack(side="left")
        self._backup_dir = ctk.CTkEntry(dr, placeholder_text="./backups")
        self._backup_dir.insert(0, "./backups")
        self._backup_dir.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(dr, text="Browse", width=72,
                      command=lambda: self._browse_dir(self._backup_dir)).pack(side="left")

        row2 = ctk.CTkFrame(opts, fg_color="transparent")
        row2.pack(fill="x", pady=2)
        self._full_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(row2, text="Full backup (ignore incremental check)",
                        variable=self._full_var).pack(side="left", padx=(0, 20))
        ctk.CTkLabel(row2, text="Keep N versions:", anchor="w").pack(side="left")
        self._keep_entry = ctk.CTkEntry(row2, width=52)
        self._keep_entry.insert(0, "5")
        self._keep_entry.pack(side="left", padx=(6, 0))

        self._backup_btn = ctk.CTkButton(
            opts, text="Run Backup", height=36, command=self._run_backup)
        self._backup_btn.pack(fill="x", pady=(6, 0))

    # ── Restore tab ──────────────────────────────────────────────────────────

    def _build_restore_tab(self, tab: ctk.CTkFrame) -> None:
        # Filter row
        filt = ctk.CTkFrame(tab, fg_color="transparent")
        filt.pack(fill="x", pady=(8, 4))
        ctk.CTkLabel(filt, text="Resource type:").pack(side="left", padx=(0, 6))
        self._rs_type_var = ctk.StringVar(value="All")
        self._rs_type_menu = ctk.CTkOptionMenu(
            filt, values=_TYPE_DISPLAY, variable=self._rs_type_var, width=160)
        self._rs_type_menu.pack(side="left", padx=(0, 18))
        ctk.CTkLabel(filt, text="ID / Name filter:").pack(side="left", padx=(0, 6))
        self._rs_id_entry = ctk.CTkEntry(filt, width=180, placeholder_text="leave blank for all")
        self._rs_id_entry.pack(side="left", padx=(0, 8))
        self._rs_id_entry.bind("<KeyRelease>", lambda _e: self._rs_apply_filter())
        ctk.CTkButton(filt, text="✕ Clear", width=68, command=self._rs_clear_id).pack(side="left")
        self._rs_type_var.trace_add("write", lambda *_: self.after(50, self._rs_refresh))

        # Backup-files browser
        browser = ctk.CTkFrame(tab, corner_radius=8)
        browser.pack(fill="x", pady=(4, 6))
        bh = ctk.CTkFrame(browser, fg_color="transparent", height=30)
        bh.pack(fill="x", padx=10, pady=(6, 2))
        bh.pack_propagate(False)
        self._rs_browser_lbl = ctk.CTkLabel(
            bh, text="Backup files",
            font=ctk.CTkFont(size=12, weight="bold"), anchor="w")
        self._rs_browser_lbl.pack(side="left")
        self._rs_refresh_btn = ctk.CTkButton(
            bh, text="↻ Scan", width=82, height=24, command=self._rs_refresh)
        self._rs_refresh_btn.pack(side="right")
        self._rs_status = ctk.CTkLabel(bh, text="", font=ctk.CTkFont(size=11), text_color="gray55")
        self._rs_status.pack(side="right", padx=(0, 10))

        self._rs_tree = self._make_tree(browser, height=6)
        self._rs_tree.bind("<<TreeviewSelect>>", self._rs_on_select)
        self._rs_rows: list[dict] = []
        self._rs_set_columns("all")

        # Options + Run button
        opts = ctk.CTkFrame(tab, fg_color="transparent")
        opts.pack(fill="x", pady=(2, 6))

        dr = ctk.CTkFrame(opts, fg_color="transparent")
        dr.pack(fill="x", pady=2)
        ctk.CTkLabel(dr, text="Input dir:", width=82, anchor="w").pack(side="left")
        self._restore_dir = ctk.CTkEntry(dr, placeholder_text="./backups")
        self._restore_dir.insert(0, "./backups")
        self._restore_dir.pack(side="left", fill="x", expand=True, padx=(0, 6))
        ctk.CTkButton(dr, text="Browse", width=72,
                      command=lambda: self._browse_dir(self._restore_dir)).pack(side="left")

        row2 = ctk.CTkFrame(opts, fg_color="transparent")
        row2.pack(fill="x", pady=2)
        self._force_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            row2,
            text="Force overwrite existing  (no prompt)",
            variable=self._force_var,
            command=self._rs_update_hint,
        ).pack(side="left", padx=(0, 20))
        self._create_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(
            row2,
            text="Auto-create missing  (no prompt, HC3 assigns new ID)",
            variable=self._create_var,
            command=self._rs_update_hint,
        ).pack(side="left")

        self._rs_hint = ctk.CTkLabel(
            opts, text="",
            font=ctk.CTkFont(size=11), text_color="gray55", anchor="w"
        )
        self._rs_hint.pack(fill="x", pady=(2, 0))
        self._rs_update_hint()  # set initial text

        self._restore_btn = ctk.CTkButton(
            opts, text="Run Restore", height=36,
            fg_color="#3a7d44", hover_color="#2d6235",
            command=self._run_restore)
        self._restore_btn.pack(fill="x", pady=(6, 0))

    # ── Tree factory ─────────────────────────────────────────────────────────

    def _make_tree(self, parent, height: int) -> ttk.Treeview:
        mode = ctk.get_appearance_mode()
        tree_bg = "#2b2b2b" if mode == "Dark" else "#f0f0f0"
        frame = tk.Frame(parent, background=tree_bg)
        frame.pack(fill="x", padx=10, pady=(0, 8))
        _apply_tree_style("Fibmgr.Treeview")
        tree = ttk.Treeview(frame, style="Fibmgr.Treeview", height=height,
                            selectmode="browse", show="headings")
        vsb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        tree.pack(fill="x", expand=True)
        return tree

    # ── Tab switch ───────────────────────────────────────────────────────────

    def _on_tab_change(self) -> None:
        tab = self._tabs.get()
        if "Restore" in tab:
            self.after(80, self._rs_refresh)

    # ── Backup-tab browser ───────────────────────────────────────────────────

    def _bk_set_columns(self, type_key: str) -> None:
        cols = _HC3_COLUMNS.get(type_key, [("id","ID",80,False),("name","Name",300,True)])
        self._bk_tree.configure(columns=[c[0] for c in cols])
        for cid, heading, width, stretch in cols:
            self._bk_tree.heading(cid, text=heading)
            self._bk_tree.column(cid, width=width, minwidth=40, stretch=stretch)

    def _bk_refresh(self) -> None:
        type_key = self._bk_type_key()
        if type_key == "all":
            self._bk_rows = []
            self._bk_set_columns("quickapps")
            _clear_tree(self._bk_tree)
            self._bk_status.configure(text="Select a specific type to browse")
            return
        if not self.app.client:
            self._bk_status.configure(text="Not connected")
            return
        if self._hc3_loading:
            return
        self._hc3_loading = True
        self._bk_status.configure(text="Loading…")
        self._bk_refresh_btn.configure(state="disabled")
        self._bk_set_columns(type_key)

        def _worker():
            try:
                defn = RESOURCE_DEFS[type_key]
                raw = self.app.client.get(defn["list_endpoint"])
                list_key = defn.get("list_key")
                items: list[dict] = raw if list_key is None else raw.get(list_key, [])
                err = None
            except Exception as exc:
                items, err = [], str(exc)
            self.after(0, lambda: self._bk_loaded(type_key, items, err))

        threading.Thread(target=_worker, daemon=True).start()

    def _bk_loaded(self, type_key: str, items: list[dict], err: str | None) -> None:
        self._hc3_loading = False
        self._bk_refresh_btn.configure(state="normal")
        if err:
            self._bk_status.configure(text=f"Error: {err}")
            return
        self._bk_rows = items
        self._bk_apply_filter()

    def _bk_apply_filter(self) -> None:
        q = self._bk_id_entry.get().strip().lower()
        type_key = self._bk_type_key()
        if type_key == "all":
            return
        cols = _HC3_COLUMNS.get(type_key, [("id","ID",80,False),("name","Name",300,True)])
        id_field = RESOURCE_DEFS[type_key]["id_field"]
        filtered = [
            r for r in self._bk_rows
            if not q
            or q in str(r.get(id_field, "")).lower()
            or q in str(r.get("name", "")).lower()
        ]
        _populate_tree(self._bk_tree, filtered, cols, id_field)
        count, total = len(filtered), len(self._bk_rows)
        label = _TYPE_LABELS.get(type_key, type_key)
        suffix = "  (filtered)" if q and count < total else ""
        self._bk_status.configure(text=f"{count} {label}{suffix}")

    def _bk_on_select(self, _event=None) -> None:
        sel = self._bk_tree.selection()
        if not sel:
            return
        iid = sel[0]
        self._bk_id_entry.delete(0, "end")
        self._bk_id_entry.insert(0, iid)
        self._bk_browser_lbl.configure(text=f"Resources on HC3  —  selected: {iid}")

    def _bk_clear_id(self) -> None:
        self._bk_id_entry.delete(0, "end")
        self._bk_browser_lbl.configure(text="Resources on HC3")
        self._bk_apply_filter()

    def _bk_type_key(self) -> str:
        return _TYPE_KEYS[_TYPE_DISPLAY.index(self._bk_type_var.get())]

    # ── Restore-tab browser ──────────────────────────────────────────────────

    def _rs_set_columns(self, type_key: str) -> None:
        cols = _FILE_COLUMNS_ALL if type_key == "all" else _FILE_COLUMNS_TYPE
        self._rs_tree.configure(columns=[c[0] for c in cols])
        for cid, heading, width, stretch in cols:
            self._rs_tree.heading(cid, text=heading)
            self._rs_tree.column(cid, width=width, minwidth=40, stretch=stretch)

    def _rs_update_hint(self) -> None:
        force = self._force_var.get()
        create = self._create_var.get()
        if force and create:
            msg = "Fully silent — will overwrite existing AND create missing, no prompts."
        elif force:
            msg = "Will silently overwrite existing resources.  Will still prompt before creating missing."
        elif create:
            msg = "Will still prompt before overwriting existing.  Will silently create missing resources."
        else:
            msg = "Will prompt before overwriting existing and before creating missing."
        self._rs_hint.configure(text=msg)

    def _rs_refresh(self) -> None:
        type_key = self._rs_type_key()
        input_dir = Path(self._restore_dir.get() or "./backups")
        self._rs_status.configure(text="Scanning…")
        self._rs_refresh_btn.configure(state="disabled")
        self._rs_set_columns(type_key)

        def _worker():
            rows = _scan_backup_dir(input_dir, type_key)
            self.after(0, lambda: self._rs_loaded(rows))

        threading.Thread(target=_worker, daemon=True).start()

    def _rs_loaded(self, rows: list[dict]) -> None:
        self._rs_refresh_btn.configure(state="normal")
        self._rs_rows = rows
        self._rs_apply_filter()

    def _rs_apply_filter(self) -> None:
        q = self._rs_id_entry.get().strip().lower()
        type_key = self._rs_type_key()
        filtered = [
            r for r in self._rs_rows
            if not q
            or q in r.get("id", "").lower()
            or q in r.get("name", "").lower()
        ]
        cols = _FILE_COLUMNS_ALL if type_key == "all" else _FILE_COLUMNS_TYPE
        _populate_tree(self._rs_tree, filtered, cols, "id")
        count, total = len(filtered), len(self._rs_rows)
        suffix = "  (filtered)" if q and count < total else ""
        label = _TYPE_LABELS.get(type_key, type_key) if type_key != "all" else "resources"
        self._rs_status.configure(text=f"{count} {label}{suffix}")

    def _rs_on_select(self, _event=None) -> None:
        sel = self._rs_tree.selection()
        if not sel:
            return
        iid = sel[0]
        # iid is "{type}:{id}" so we can set both the type and ID filters
        parts = iid.split(":", 1)
        if len(parts) == 2:
            tkey, rid = parts
            # Switch type menu if it differs from current
            label = _TYPE_LABELS.get(tkey, tkey)
            if label in _TYPE_DISPLAY:
                self._rs_type_var.set(label)
            self._rs_id_entry.delete(0, "end")
            self._rs_id_entry.insert(0, rid)
            self._rs_browser_lbl.configure(text=f"Backup files  —  selected: {rid} ({label})")
        else:
            self._rs_id_entry.delete(0, "end")
            self._rs_id_entry.insert(0, iid)

    def _rs_clear_id(self) -> None:
        self._rs_id_entry.delete(0, "end")
        self._rs_browser_lbl.configure(text="Backup files")
        self._rs_apply_filter()

    def _rs_type_key(self) -> str:
        return _TYPE_KEYS[_TYPE_DISPLAY.index(self._rs_type_var.get())]

    # ── Shared helpers ───────────────────────────────────────────────────────

    def _browse_dir(self, entry: ctk.CTkEntry) -> None:
        d = filedialog.askdirectory(parent=self)
        if d:
            entry.delete(0, "end")
            entry.insert(0, d)

    def _log_write(self, text: str) -> None:
        def _append():
            self._log.configure(state="normal")
            self._log.insert("end", text)
            self._log.configure(state="disabled")
            self._log.see("end")
        self._log.after(0, _append)

    def _log_clear(self) -> None:
        self._log.configure(state="normal")
        self._log.delete("1.0", "end")
        self._log.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for w in (self._backup_btn, self._restore_btn,
                  self._bk_type_menu, self._rs_type_menu,
                  self._bk_id_entry, self._rs_id_entry,
                  self._bk_refresh_btn, self._rs_refresh_btn,
                  self._backup_dir, self._restore_dir):
            w.configure(state=state)

    def _run_in_thread(self, fn, after_refresh) -> None:
        self._log_clear()
        self._set_busy(True)
        gui_confirm = _GUIConfirm(self)
        orig_confirm = click.confirm

        def task():
            old_out, old_err = sys.stdout, sys.stderr
            sys.stdout = _Redirect(self._log_write)
            sys.stderr = sys.stdout
            click.confirm = gui_confirm  # type: ignore[assignment]
            try:
                fn()
            except Exception as exc:
                self._log_write(f"\n⚠  Error: {exc}\n")
            finally:
                sys.stdout = old_out
                sys.stderr = old_err
                click.confirm = orig_confirm  # type: ignore[assignment]
                self._log_write("\n— done —\n")
                self.after(0, lambda: self._set_busy(False))
                self.after(300, after_refresh)

        threading.Thread(target=task, daemon=True).start()

    # ── Actions ──────────────────────────────────────────────────────────────

    def _run_backup(self) -> None:
        if self._busy:
            return
        if not self.app.client:
            messagebox.showerror("No connection", "HC3 client not configured.\nCheck ~/.env.")
            return
        type_key = self._bk_type_key()
        rid = self._bk_id_entry.get().strip() or None
        if rid and type_key == "all":
            messagebox.showwarning("Invalid selection",
                "An ID filter requires a specific resource type, not 'All'.")
            return
        output_dir = Path(self._backup_dir.get() or "./backups")
        full = self._full_var.get()
        try:
            keep_n = int(self._keep_entry.get())
        except ValueError:
            keep_n = 5
        client = self.app.client
        types = [type_key] if type_key != "all" else None
        self._log_write(f"Backing up → {output_dir}\n")

        def fn():
            if rid:
                backup_type(client, type_key, output_dir, keep_n, full=full, only_id=rid)
            else:
                backup_all(client, output_dir, keep_n, full=full, types=types)

        self._run_in_thread(fn, self._bk_refresh)

    def _run_restore(self) -> None:
        if self._busy:
            return
        if not self.app.client:
            messagebox.showerror("No connection", "HC3 client not configured.\nCheck ~/.env.")
            return
        type_key = self._rs_type_key()
        rid = self._rs_id_entry.get().strip() or None
        if rid and type_key == "all":
            messagebox.showwarning("Invalid selection",
                "An ID filter requires a specific resource type, not 'All'.")
            return
        input_dir = Path(self._restore_dir.get() or "./backups")
        force = self._force_var.get()
        create_missing = self._create_var.get()
        types = [type_key] if type_key != "all" else None
        client = self.app.client
        self._log_write(f"Restoring ← {input_dir}\n")

        def fn():
            restore_all(client, input_dir, force=force, create_missing=create_missing,
                        types=types, resource_id=rid)

        self._run_in_thread(fn, self._rs_refresh)


# ── Tree utilities ────────────────────────────────────────────────────────────

def _clear_tree(tree: ttk.Treeview) -> None:
    for iid in tree.get_children():
        tree.delete(iid)


def _populate_tree(
    tree: ttk.Treeview,
    rows: list[dict],
    cols: list[tuple],
    id_field: str,
    iid_prefix: str = "",
) -> None:
    _clear_tree(tree)
    col_ids = [c[0] for c in cols]
    for row in rows:
        values = []
        for cid in col_ids:
            v = row.get(cid, "")
            if isinstance(v, bool):
                v = "yes" if v else "no"
            elif isinstance(v, list):
                v = f"({len(v)} items)"
            elif isinstance(v, dict):
                v = "…"
            values.append("" if v is None else str(v))
        # For "all" restore rows, make a composite key so different types don't collide
        raw_id = str(row.get(id_field, id(row)))
        tkey = row.get("_type", "")
        iid = f"{tkey}:{raw_id}" if tkey else raw_id
        try:
            tree.insert("", "end", iid=iid, values=values)
        except tk.TclError:
            tree.insert("", "end", values=values)

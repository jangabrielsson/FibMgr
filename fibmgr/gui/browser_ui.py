"""Resource Browser page — browse and inspect HC3 resources."""

from __future__ import annotations

import threading
from typing import Any

import customtkinter as ctk
import tkinter as tk
from tkinter import ttk

from ..backup.backup import RESOURCE_DEFS, RESOURCE_TYPES

# ── type display data ─────────────────────────────────────────────────────────

_TYPE_KEYS: list[str] = RESOURCE_TYPES
_TYPE_LABELS: dict[str, str] = {
    "quickapps":    "QuickApps",
    "scenes":       "Scenes",
    "variables":    "Variables",
    "customevents": "Custom Events",
    "profiles":     "Profiles",
}

# List-panel treeview columns per type: (col_id, heading, width, stretch)
_LIST_COLS: dict[str, list[tuple[str, str, int, bool]]] = {
    "quickapps":    [("id","ID",54,False), ("name","Name",180,True), ("shorttype","Type",130,True), ("enabled","On",42,False)],
    "scenes":       [("id","ID",54,False), ("name","Name",230,True), ("enabled","On",42,False), ("mode","Mode",90,False)],
    "variables":    [("name","Name",180,True), ("value","Value",200,True), ("readOnly","R/O",44,False)],
    "customevents": [("name","Name",200,True), ("userDescription","Description",300,True)],
    "profiles":     [("id","ID",54,False), ("name","Name",300,True)],
}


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


# ── Code viewer window ────────────────────────────────────────────────────────

class _CodeViewerWindow(ctk.CTkToplevel):
    """Modal window showing code files in a monospace textbox.

    ``files`` is a list of ``(tab_label, code_string)`` tuples.
    Single file → no tab bar; multiple files → one tab per file.
    """

    def __init__(self, parent: ctk.CTk, title: str, files: list[tuple[str, str]]) -> None:
        super().__init__(parent)
        self.title(title)
        self.geometry("860x600")
        self.minsize(620, 420)
        self.resizable(True, True)

        if len(files) == 1:
            name, content = files[0]
            ctk.CTkLabel(
                self, text=name,
                font=ctk.CTkFont(size=13, weight="bold"), anchor="w",
            ).pack(fill="x", padx=16, pady=(14, 4))
            box = ctk.CTkTextbox(self, font=ctk.CTkFont(family="Courier", size=12), wrap="none")
            box.pack(fill="both", expand=True, padx=12, pady=(0, 4))
            box.insert("end", content or "(empty)")
            box.configure(state="disabled")
        else:
            tabs = ctk.CTkTabview(self)
            tabs.pack(fill="both", expand=True, padx=8, pady=(8, 4))
            for name, content in files:
                tab = tabs.add(name)
                box = ctk.CTkTextbox(tab, font=ctk.CTkFont(family="Courier", size=12), wrap="none")
                box.pack(fill="both", expand=True)
                box.insert("end", content or "(empty)")
                box.configure(state="disabled")

        ctk.CTkButton(self, text="Close", width=100, command=self.destroy).pack(pady=(4, 10))
        self.grab_set()


# ── Main page ─────────────────────────────────────────────────────────────────

class ResourceBrowserPage(ctk.CTkFrame):
    def __init__(self, app: Any) -> None:
        super().__init__(app, fg_color="transparent")
        self.app = app
        self._alive = True
        self._items: list[dict] = []
        self._selected_data: dict | None = None
        self._detail_data: dict | None = None
        self._loading = False
        self._rooms: dict[int, str] = {}
        self._build()

    def destroy(self) -> None:
        self._alive = False
        super().destroy()

    # ── Layout ───────────────────────────────────────────────────────────────

    def _build(self) -> None:
        # Header bar
        bar = ctk.CTkFrame(self, height=60, corner_radius=0)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        ctk.CTkButton(bar, text="← Back", width=90, command=self.app.show_home).pack(
            side="left", padx=16, pady=10)
        ctk.CTkLabel(bar, text="Resource Browser",
                     font=ctk.CTkFont(size=18, weight="bold")).pack(side="left", padx=8)

        # Type + filter bar
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=(10, 6))

        ctk.CTkLabel(top, text="Type:").pack(side="left", padx=(0, 6))
        self._type_var = ctk.StringVar(value=_TYPE_LABELS["quickapps"])
        ctk.CTkOptionMenu(
            top,
            values=[_TYPE_LABELS[k] for k in _TYPE_KEYS],
            variable=self._type_var,
            width=154,
            command=lambda _: self._on_type_change(),
        ).pack(side="left", padx=(0, 16))

        ctk.CTkLabel(top, text="Filter:").pack(side="left", padx=(0, 6))
        self._filter_var = ctk.StringVar()
        ctk.CTkEntry(top, textvariable=self._filter_var, width=180,
                     placeholder_text="ID or name…").pack(side="left", padx=(0, 4))
        self._filter_var.trace_add("write", lambda *_: self._apply_filter())
        ctk.CTkButton(top, text="✕", width=32, command=lambda: self._filter_var.set("")).pack(
            side="left", padx=(0, 16))

        self._refresh_btn = ctk.CTkButton(top, text="↻ Refresh", width=90,
                                          command=self._load_list)
        self._refresh_btn.pack(side="left")

        self._status_lbl = ctk.CTkLabel(top, text="", font=ctk.CTkFont(size=11),
                                        text_color="gray55")
        self._status_lbl.pack(side="left", padx=12)

        # Main split: list (left) | detail (right)
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        main.columnconfigure(0, weight=5, minsize=260)
        main.columnconfigure(1, weight=8, minsize=340)
        main.rowconfigure(0, weight=1)

        # ── Left: resource list ──────────────────────────────────────
        list_card = ctk.CTkFrame(main, corner_radius=8)
        list_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        list_card.rowconfigure(0, weight=1)
        list_card.columnconfigure(0, weight=1)

        _apply_tree_style("Browser.Treeview")
        mode = ctk.get_appearance_mode()
        tree_bg = "#2b2b2b" if mode == "Dark" else "#f0f0f0"
        inner = tk.Frame(list_card, background=tree_bg)
        inner.pack(fill="both", expand=True, padx=4, pady=4)

        self._tree = ttk.Treeview(inner, style="Browser.Treeview",
                                  selectmode="browse", show="headings")
        vsb = ttk.Scrollbar(inner, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self._tree.pack(fill="both", expand=True)
        self._tree.bind("<<TreeviewSelect>>", self._on_select)

        # ── Right: detail panel ──────────────────────────────────────
        detail_card = ctk.CTkFrame(main, corner_radius=8)
        detail_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))

        # Title row + code button
        title_row = ctk.CTkFrame(detail_card, fg_color="transparent", height=46)
        title_row.pack(fill="x", padx=12, pady=(10, 0))
        title_row.pack_propagate(False)

        self._detail_title = ctk.CTkLabel(
            title_row, text="Select a resource…",
            font=ctk.CTkFont(size=14, weight="bold"), anchor="w",
        )
        self._detail_title.pack(side="left", fill="x", expand=True)

        self._code_btn = ctk.CTkButton(
            title_row, text="{ } View Code", width=116, state="disabled",
            command=self._open_code_viewer,
        )
        self._code_btn.pack(side="right")

        ctk.CTkFrame(detail_card, height=1, fg_color="gray40").pack(
            fill="x", padx=8, pady=(4, 0))

        self._detail_scroll = ctk.CTkScrollableFrame(detail_card, fg_color="transparent")
        self._detail_scroll.pack(fill="both", expand=True, padx=8, pady=(4, 10))

        # Kick off first load
        self._on_type_change()

    # ── Type / list loading ───────────────────────────────────────────────────

    def _type_key(self) -> str:
        label = self._type_var.get()
        for k, v in _TYPE_LABELS.items():
            if v == label:
                return k
        return "quickapps"

    def _on_type_change(self) -> None:
        type_key = self._type_key()
        self._set_tree_columns(type_key)
        self._clear_detail()
        self._load_list()

    def _set_tree_columns(self, type_key: str) -> None:
        cols = _LIST_COLS[type_key]
        col_ids = [c[0] for c in cols]
        # Tk validates displaycolumns against the *current* columns when configure(columns=...)
        # is called, so we must blank displaycolumns first to avoid "Invalid column index".
        self._tree.delete(*self._tree.get_children())
        self._tree["displaycolumns"] = ()
        self._tree.configure(columns=col_ids)
        self._tree["displaycolumns"] = col_ids
        for cid, heading, width, stretch in cols:
            self._tree.heading(cid, text=heading, anchor="w")
            self._tree.column(cid, width=width, stretch=stretch, anchor="w")

    def _load_list(self) -> None:
        if not self.app.client:
            self._status_lbl.configure(text="Not connected")
            return
        if self._loading:
            return
        self._loading = True
        self._status_lbl.configure(text="Loading…")
        self._refresh_btn.configure(state="disabled")
        type_key = self._type_key()

        # Preload rooms for QuickApp display
        if type_key == "quickapps" and not self._rooms:
            threading.Thread(target=self._fetch_rooms, daemon=True).start()

        threading.Thread(target=self._fetch_list, args=(type_key,), daemon=True).start()

    def _fetch_rooms(self) -> None:
        try:
            rooms = self.app.client.get("/rooms")
            if self._alive:
                self.after(0, self._on_rooms_loaded, rooms)
        except Exception:
            pass

    def _on_rooms_loaded(self, rooms: list[dict]) -> None:
        self._rooms = {r["id"]: r.get("name", str(r["id"])) for r in rooms}
        # Re-render detail if a QA is currently shown
        if self._selected_data and self._detail_data and self._type_key() == "quickapps":
            self._render_detail("quickapps", self._detail_data)

    def _fetch_list(self, type_key: str) -> None:
        defn = RESOURCE_DEFS[type_key]
        try:
            raw = self.app.client.get(defn["list_endpoint"])
            items: list[dict] = raw[defn["list_key"]] if defn.get("list_key") else raw
        except Exception as exc:
            if self._alive:
                self.after(0, self._on_list_loaded, type_key, [], str(exc))
            return
        if self._alive:
            self.after(0, self._on_list_loaded, type_key, items, None)

    def _on_list_loaded(self, type_key: str, items: list[dict], err: str | None) -> None:
        self._loading = False
        self._refresh_btn.configure(state="normal")
        if err:
            self._status_lbl.configure(text=f"Error: {err[:70]}")
            return
        self._items = items
        self._status_lbl.configure(text=f"{len(items)} resource(s)")
        self._apply_filter()

    def _apply_filter(self) -> None:
        q = self._filter_var.get().strip().lower()
        type_key = self._type_key()
        defn = RESOURCE_DEFS[type_key]
        id_field = defn["id_field"]
        cols = _LIST_COLS[type_key]
        col_ids = [c[0] for c in cols]

        for row in self._tree.get_children():
            self._tree.delete(row)

        for item in self._items:
            id_val  = str(item.get(id_field, "")).lower()
            name_val = str(item.get("name", "")).lower()
            if q and q not in id_val and q not in name_val:
                continue

            # Build display row (virtual columns resolved here)
            values: list[str] = []
            for cid in col_ids:
                if cid == "shorttype":
                    raw = item.get("type", "")
                    values.append(raw.split(".")[-1] if "." in raw else raw)
                else:
                    v = item.get(cid, "")
                    if isinstance(v, bool):
                        v = "yes" if v else "no"
                    values.append("" if v is None else str(v))

            iid = str(item.get(id_field, id(item)))
            try:
                self._tree.insert("", "end", iid=iid, values=values)
            except tk.TclError:
                self._tree.insert("", "end", values=values)

    # ── Selection / detail panel ──────────────────────────────────────────────

    def _on_select(self, _event=None) -> None:
        sel = self._tree.selection()
        if not sel:
            return
        iid = sel[0]
        type_key = self._type_key()
        defn = RESOURCE_DEFS[type_key]
        id_field = defn["id_field"]

        item = next((it for it in self._items if str(it.get(id_field, "")) == iid), None)
        if item is None:
            return

        self._selected_data = item
        self._detail_data = None
        self._code_btn.configure(state="disabled", text="{ } View Code")

        # Types that need a separate detail fetch
        detail_ep = {
            "scenes":   "/scenes/{id}",
            "profiles": "/profiles/{id}",
        }.get(type_key)

        if detail_ep:
            self._render_detail(type_key, item, loading=True)
            rid = str(item.get(id_field))
            threading.Thread(
                target=self._fetch_detail,
                args=(type_key, rid, detail_ep),
                daemon=True,
            ).start()
        else:
            # list item already has all the data we need
            self._detail_data = item
            self._render_detail(type_key, item)
            if type_key == "quickapps":
                self._code_btn.configure(state="normal")

    def _fetch_detail(self, type_key: str, rid: str, endpoint_template: str) -> None:
        try:
            data = self.app.client.get(endpoint_template.format(id=rid))
        except Exception as exc:
            if self._alive:
                self.after(0, self._on_detail_loaded, type_key, None, str(exc))
            return
        if self._alive:
            self.after(0, self._on_detail_loaded, type_key, data, None)

    def _on_detail_loaded(self, type_key: str, data: dict | None, err: str | None) -> None:
        if err:
            self._status_lbl.configure(text=f"Detail error: {err[:70]}")
            return
        self._detail_data = data
        self._render_detail(type_key, data)  # type: ignore[arg-type]
        if type_key in ("quickapps", "scenes"):
            self._code_btn.configure(state="normal")

    def _clear_detail(self) -> None:
        for w in self._detail_scroll.winfo_children():
            w.destroy()
        self._detail_title.configure(text="Select a resource…")
        self._code_btn.configure(state="disabled", text="{ } View Code")
        self._detail_data = None
        self._selected_data = None

    def _render_detail(self, type_key: str, data: dict, loading: bool = False) -> None:
        for w in self._detail_scroll.winfo_children():
            w.destroy()

        rid = data.get("id", "")
        name = data.get("name", str(rid))
        self._detail_title.configure(
            text=f"{name}  (ID {rid})" if rid else str(name))

        if loading:
            ctk.CTkLabel(self._detail_scroll, text="Loading…",
                         text_color="gray55", anchor="w").pack(fill="x", pady=8)
            return

        fields = self._fields_for(type_key, data)
        for label, value in fields:
            if value == "" or value is None:
                continue
            row = ctk.CTkFrame(self._detail_scroll, fg_color="transparent")
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(
                row, text=f"{label}:",
                font=ctk.CTkFont(size=12, weight="bold"),
                width=124, anchor="nw",
            ).pack(side="left")
            ctk.CTkLabel(
                row, text=str(value),
                font=ctk.CTkFont(size=12),
                anchor="nw", justify="left", wraplength=380,
            ).pack(side="left", fill="x", expand=True)

    def _fields_for(self, type_key: str, data: dict) -> list[tuple[str, str]]:
        if type_key == "quickapps":
            ptype = data.get("type", "")
            room_id = data.get("roomID")
            room = self._rooms.get(room_id, str(room_id)) if room_id else ""
            ifaces = [i for i in data.get("interfaces", []) if i not in ("quickApp",)]
            return [
                ("ID",         str(data.get("id", ""))),
                ("Name",       data.get("name", "")),
                ("Type",       ptype.split(".")[-1] if "." in ptype else ptype),
                ("Full type",  ptype),
                ("Room",       room),
                ("Enabled",    "yes" if data.get("enabled") else "no"),
                ("Interfaces", ", ".join(ifaces) or "—"),
            ]
        if type_key == "scenes":
            lua = data.get("content") or ""
            if not isinstance(lua, str):
                lua = ""
            n_lines = lua.count("\n") + 1 if lua else 0
            return [
                ("ID",           str(data.get("id", ""))),
                ("Name",         data.get("name", "")),
                ("Enabled",      "yes" if data.get("enabled") else "no"),
                ("Mode",         data.get("mode", "")),
                ("Max running",  str(data.get("maxRunningInstances", ""))),
                ("Icon ID",      str(data.get("iconID", ""))),
                ("Code",         f"{n_lines} lines" if n_lines else "—"),
            ]
        if type_key == "variables":
            return [
                ("Name",      data.get("name", "")),
                ("Value",     str(data.get("value", ""))),
                ("Read-only", "yes" if data.get("readOnly") else "no"),
            ]
        if type_key == "customevents":
            return [
                ("Name",        data.get("name", "")),
                ("Description", data.get("userDescription", "")),
            ]
        if type_key == "profiles":
            actions = data.get("deviceActions", [])
            return [
                ("ID",             str(data.get("id", ""))),
                ("Name",           data.get("name", "")),
                ("Icon ID",        str(data.get("iconID", ""))),
                ("Device actions", str(len(actions)) if actions else "0"),
            ]
        # Fallback: key-value dump (excluding nested objects)
        return [(k, str(v)) for k, v in data.items()
                if not isinstance(v, (dict, list))]

    # ── Code viewer ──────────────────────────────────────────────────────────

    def _open_code_viewer(self) -> None:
        type_key = self._type_key()
        if type_key == "scenes":
            self._show_scene_code()
        elif type_key == "quickapps":
            self._fetch_qa_code()

    def _show_scene_code(self) -> None:
        data = self._detail_data
        if not data:
            return
        name = data.get("name", str(data.get("id", "scene")))
        lua = data.get("content") or ""
        if not isinstance(lua, str):
            import json as _json
            lua = _json.dumps(lua, indent=2, ensure_ascii=False)
        _CodeViewerWindow(self, f"Scene: {name}", [(f"{name}.lua", lua)])

    def _fetch_qa_code(self) -> None:
        if not self._selected_data:
            return
        rid = str(self._selected_data.get("id", ""))
        name = self._selected_data.get("name", rid)
        self._code_btn.configure(text="Loading…", state="disabled")
        threading.Thread(
            target=self._fetch_qa_export,
            args=(rid, name),
            daemon=True,
        ).start()

    def _fetch_qa_export(self, rid: str, name: str) -> None:
        try:
            data = self.app.client.get(f"/quickApp/export/{rid}")
        except Exception as exc:
            if self._alive:
                self.after(0, self._on_qa_export_loaded, name, None, str(exc))
            return
        if self._alive:
            self.after(0, self._on_qa_export_loaded, name, data, None)

    def _on_qa_export_loaded(self, name: str, data: dict | None, err: str | None) -> None:
        self._code_btn.configure(text="{ } View Code", state="normal")
        if err:
            self._status_lbl.configure(text=f"Export error: {err[:70]}")
            return
        if not data:
            return
        files_raw = data.get("files", [])
        if not files_raw:
            _CodeViewerWindow(self, f"QA: {name}", [("(no files)", "")])
            return
        files = [
            (f.get("name", f"file_{i}") + (".lua" if f.get("type") == "lua" else ""),
             f.get("content", ""))
            for i, f in enumerate(files_raw)
        ]
        _CodeViewerWindow(self, f"QA: {name}", files)

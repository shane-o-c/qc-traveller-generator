"""
QC Traveller Generator — a small desktop app for turning Tekla "Traveller
Report" .xsr exports into formatted QC Traveller PDFs.

Drag a bundle of .xsr reports onto the window (or Browse to them). Each report
carries its contract in the header ("Contract No: H732"); the app routes the
generated PDF to that contract's output folder, which you set per contract in
Settings. Contracts and folders are remembered between runs.

Run:  python qc_traveller_app.py

Mirrors the Timesheet Tracker app: tkinter/ttk UI, optional sv_ttk theme,
JSON config under %APPDATA%, PyInstaller/installer-friendly single file.
"""

from __future__ import annotations

import json
import os
import sys
import re
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path

import tkinter as tk
from tkinter import ttk, messagebox, filedialog

try:
    import sv_ttk               # modern Windows-11-style ttk theme (optional)
except ImportError:
    sv_ttk = None

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES   # native file drag-and-drop
    _DND = True
except ImportError:
    TkinterDnD = None
    DND_FILES = None
    _DND = False

import qc_traveller             # the generation engine (same folder)


# ---------- Constants & paths -----------------------------------------------

APP_NAME = "QCTravellerGenerator"
WINDOW_WIDTH = 560
WINDOW_HEIGHT = 640

ROW_BG = "#fafafa"
ROW_FG = "#000000"
ACCENT = "#5b7fa6"     # Duggan blue-grey, used for the drop-zone border


def _app_data_base() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home()))
    elif sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    else:
        return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))


def app_data_dir() -> Path:
    d = _app_data_base() / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


CONTRACTS_FILE = app_data_dir() / "contracts.json"
CONFIG_FILE = app_data_dir() / "config.json"


# ---------- Persistence ------------------------------------------------------

def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        path.rename(path.with_suffix(path.suffix + ".broken"))
        return default


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


# ---------- Data model -------------------------------------------------------

@dataclass
class Contract:
    id: str                    # "H732"
    name: str = ""             # "Microsoft DUB41"
    output_folder: str = ""    # where this contract's travellers are written

    def label(self) -> str:
        return f"{self.id} {self.name}".strip()


def load_contracts() -> list[Contract]:
    raw = load_json(CONTRACTS_FILE, None)
    if raw is None:
        save_json(CONTRACTS_FILE, [])
        return []
    return [Contract(id=c["id"], name=c.get("name", ""),
                     output_folder=c.get("output_folder", "")) for c in raw]


def save_contracts(contracts: list[Contract]) -> None:
    save_json(CONTRACTS_FILE, [asdict(c) for c in contracts])


def _shorten_path(p: str, keep: int = 48) -> str:
    if len(p) <= keep:
        return p
    return "…" + p[-(keep - 1):]


def safe_filename(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', "_", name).strip()


# ---------- Version / self-update (via git) ----------------------------------

# The app is deployed as a git checkout (see install.bat), so the running
# version is just the checked-out commit, and updating is `git pull`.
APP_DIR = Path(__file__).resolve().parent


def _run_git(args, timeout=120):
    """Run git in the app's own folder, without flashing a console window."""
    kw = {}
    if sys.platform == "win32":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run(["git", "-C", str(APP_DIR)] + args,
                          capture_output=True, text=True, timeout=timeout, **kw)


def app_version() -> str:
    """Human-readable version: commit date + short SHA of this checkout.

    Returns a clear 'not a git install' marker if the app was copied rather
    than cloned — which is itself a useful signal that a machine is on a
    stale, un-updatable build.
    """
    try:
        sha = _run_git(["rev-parse", "--short", "HEAD"])
        if sha.returncode != 0:
            return "unknown (not a GitHub install)"
        date = _run_git(["log", "-1", "--format=%cs"])
        d = date.stdout.strip() if date.returncode == 0 else ""
        return f"{d} ({sha.stdout.strip()})" if d else sha.stdout.strip()
    except Exception:
        return "unknown"


# ---------- Main app ---------------------------------------------------------

BaseTk = TkinterDnD.Tk if _DND else tk.Tk


class TravellerApp(BaseTk):
    def __init__(self):
        super().__init__()
        self.title("QC Traveller Generator")
        self.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")
        self.resizable(False, False)
        self._apply_theme()
        self._set_icon()

        self.contracts: list[Contract] = load_contracts()
        self.config_data: dict = load_json(CONFIG_FILE, {})
        self._last_output_folder: str = ""
        self._result_paths: dict = {}   # tree row iid -> generated PDF path

        self._build_ui()

    # --- theme / icon (mirrors Timesheet Tracker) ---

    def _apply_theme(self):
        if sv_ttk is not None:
            try:
                sv_ttk.set_theme("light")
            except Exception:
                pass
        style = ttk.Style(self)
        self.row_bg = style.lookup("TFrame", "background") or ROW_BG
        self.row_fg = style.lookup("TLabel", "foreground") or ROW_FG
        # result-row status colours
        style.configure("Treeview", rowheight=22)

    def _set_icon(self):
        base = Path(sys.argv[0]).resolve().parent
        try:
            ico = base / "app_icon.ico"
            if ico.exists() and sys.platform == "win32":
                self.iconbitmap(default=str(ico))
                return
            png = base / "app_icon.png"
            if png.exists():
                self._icon_img = tk.PhotoImage(file=str(png))
                self.iconphoto(True, self._icon_img)
        except Exception:
            pass

    # --- UI ---

    def _build_ui(self):
        pad = {"padx": 12, "pady": 6}

        # Header: hint on the left, Settings on the right
        header = ttk.Frame(self)
        header.pack(fill="x", **pad)
        n = len([c for c in self.contracts if c.output_folder])
        hint = (f"{len(self.contracts)} contract(s) configured"
                if self.contracts else "No contracts yet — open Settings to add one")
        self.hint_var = tk.StringVar(value=hint)
        ttk.Label(header, textvariable=self.hint_var,
                  font=("Segoe UI", 10), foreground="#666").pack(side="left")
        ttk.Button(header, text="⚙ Settings",
                   command=self.on_settings).pack(side="right")
        ttk.Button(header, text="⭮ Update",
                   command=self.on_update).pack(side="right", padx=(0, 6))

        ttk.Label(self, text="QC Traveller Generator",
                  font=("Segoe UI", 16, "bold")).pack(padx=12, pady=(2, 0))
        ttk.Label(self,
                  text="Drop Tekla traveller .xsr reports below — each is routed "
                       "to its contract's output folder.",
                  font=("Segoe UI", 9), foreground="#666").pack(padx=12, pady=(0, 4))

        # Drop zone
        self.drop = tk.Canvas(self, height=130, highlightthickness=0,
                              bg=self.row_bg, cursor="hand2")
        self.drop.pack(fill="x", padx=12, pady=(4, 2))
        self.drop.bind("<Configure>", lambda _e: self._draw_drop_zone())
        self.drop.bind("<Button-1>", lambda _e: self.on_browse())
        self._drop_hot = False
        if _DND:
            self.drop.drop_target_register(DND_FILES)
            self.drop.dnd_bind("<<Drop>>", self._on_drop)
            self.drop.dnd_bind("<<DropEnter>>", lambda _e: self._set_hot(True))
            self.drop.dnd_bind("<<DropLeave>>", lambda _e: self._set_hot(False))

        # Buttons under the drop zone
        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=12, pady=(0, 4))
        ttk.Button(btns, text="Browse…", command=self.on_browse).pack(side="left")
        ttk.Button(btns, text="Clear list", command=self._clear_results).pack(side="left", padx=6)
        ttk.Button(btns, text="Open output folder",
                   command=self.on_open_output).pack(side="right")

        # Results table
        res_frm = ttk.LabelFrame(self, text="Results")
        res_frm.pack(fill="both", expand=True, padx=12, pady=6)
        cols = ("file", "contract", "load", "status")
        self.tree = ttk.Treeview(res_frm, columns=cols, show="headings")
        for key, txt, w, anchor in (
            ("file", "File", 170, "w"),
            ("contract", "Contract", 68, "w"),
            ("load", "Load", 48, "w"),
            ("status", "Status", 170, "w"),
        ):
            self.tree.heading(key, text=txt)
            self.tree.column(key, width=w, anchor=anchor,
                             stretch=(key in ("file", "status")))
        self.tree.tag_configure("ok", foreground="#1a7f37")
        self.tree.tag_configure("skip", foreground="#9a6700")
        self.tree.tag_configure("error", foreground="#b3261e")
        vsb = ttk.Scrollbar(res_frm, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True, padx=4, pady=4)
        self.tree.bind("<Double-1>", self._on_result_double_click)

        self.summary_var = tk.StringVar(value="")
        ttk.Label(self, textvariable=self.summary_var,
                  font=("Segoe UI", 9), foreground="#666").pack(padx=12, pady=(0, 2))

        self.version_var = tk.StringVar(value=f"Version {app_version()}")
        ttk.Label(self, textvariable=self.version_var,
                  font=("Segoe UI", 8), foreground="#999").pack(pady=(0, 6))

        self._draw_drop_zone()

    def _draw_drop_zone(self):
        c = self.drop
        c.delete("all")
        w = c.winfo_width() or WINDOW_WIDTH - 24
        h = c.winfo_height() or 130
        m = 6
        border = ACCENT if self._drop_hot else "#c0c4cc"
        c.create_rectangle(m, m, w - m, h - m, outline=border, width=2,
                           dash=(6, 4))
        icon = "⬇" if not self._drop_hot else "⤓"
        c.create_text(w / 2, h / 2 - 14, text=icon,
                      font=("Segoe UI", 24), fill=border)
        if not _DND:
            main = "Click to browse for .xsr reports"
        elif self._drop_hot:
            main = "Release to generate"
        else:
            main = "Drag & drop .xsr reports here"
        c.create_text(w / 2, h / 2 + 16, text=main,
                      font=("Segoe UI", 11, "bold"), fill="#444")
        if _DND:
            c.create_text(w / 2, h / 2 + 38, text="or click to browse",
                          font=("Segoe UI", 9), fill="#888")

    def _set_hot(self, hot: bool):
        self._drop_hot = hot
        self._draw_drop_zone()

    # --- actions ---

    def _on_drop(self, event):
        self._set_hot(False)
        paths = self.tk.splitlist(event.data)
        self._process(paths)

    def on_browse(self):
        paths = filedialog.askopenfilenames(
            title="Select traveller .xsr reports",
            filetypes=[("Tekla reports", "*.xsr"), ("All files", "*.*")])
        if paths:
            self._process(paths)

    def _find_contract(self, contract_id: str):
        cid = (contract_id or "").strip().upper()
        for c in self.contracts:
            if c.id.strip().upper() == cid:
                return c
        return None

    def _process(self, paths):
        files = [Path(p) for p in paths if str(p).lower().endswith(".xsr")]
        non_xsr = [Path(p) for p in paths if not str(p).lower().endswith(".xsr")]
        for p in non_xsr:
            self._add_result(p.name, "", "", "Skipped — not an .xsr file", "skip")
        for p in files:
            self._generate_one(p)
            self.update_idletasks()

    def _generate_one(self, path: Path):
        try:
            meta = qc_traveller.read_meta(str(path))
        except Exception as e:
            self._add_result(path.name, "", "", f"Error reading file: {e}", "error")
            return
        contract_id = meta.get("contract", "")
        load = meta.get("load", "")
        if not contract_id:
            self._add_result(path.name, "", load,
                             "Skipped — no contract in file header", "skip")
            return
        contract = self._find_contract(contract_id)
        if contract is None:
            self._add_result(path.name, contract_id, load,
                             f"Skipped — contract {contract_id} not set up", "skip")
            return
        if not contract.output_folder:
            self._add_result(path.name, contract_id, load,
                             "Skipped — no output folder set (Settings)", "skip")
            return
        out_dir = Path(contract.output_folder)
        if not out_dir.is_dir():
            self._add_result(path.name, contract_id, load,
                             f"Error — output folder not found: {_shorten_path(str(out_dir))}",
                             "error")
            return
        fname = safe_filename(f"{contract_id} Load {load} QC Traveller.pdf")
        out_path = out_dir / fname
        try:
            result = qc_traveller.generate_traveller(str(path), str(out_path))
        except Exception as e:
            self._add_result(path.name, contract_id, load, f"Error — {e}", "error")
            return
        self._last_output_folder = str(out_dir)
        msg = f"Generated  ({result['pieces']} pcs, {result['weight_t']:.3f} t)"
        if result["missing_names"]:
            msg += f"  ⚠ {len(result['missing_names'])} unnamed"
        self._add_result(path.name, contract_id, load, msg, "ok",
                         out_path=str(out_path))

    def _add_result(self, file, contract, load, status, tag, out_path=""):
        iid = self.tree.insert("", "end",
                               values=(file, contract, load, status), tags=(tag,))
        self._result_paths[iid] = out_path
        self._update_summary()

    def _update_summary(self):
        rows = self.tree.get_children()
        gen = sum(1 for i in rows if "ok" in self.tree.item(i, "tags"))
        skip = sum(1 for i in rows if "skip" in self.tree.item(i, "tags"))
        err = sum(1 for i in rows if "error" in self.tree.item(i, "tags"))
        parts = [f"{gen} generated"]
        if skip:
            parts.append(f"{skip} skipped")
        if err:
            parts.append(f"{err} error(s)")
        self.summary_var.set(",  ".join(parts))

    def _clear_results(self):
        self.tree.delete(*self.tree.get_children())
        self._result_paths.clear()
        self.summary_var.set("")

    def _on_result_double_click(self, _event):
        sel = self.tree.selection()
        if not sel:
            return
        p = self._result_paths.get(sel[0], "")
        if p and os.path.exists(p):
            try:
                os.startfile(p)      # type: ignore[attr-defined]
            except Exception:
                pass

    def on_open_output(self):
        folder = self._last_output_folder
        sel = self.tree.selection()
        if sel:
            p = self._result_paths.get(sel[0], "")
            if p:
                folder = str(Path(p).parent)
        if folder and os.path.isdir(folder):
            try:
                os.startfile(folder)  # type: ignore[attr-defined]
            except Exception:
                pass
        else:
            messagebox.showinfo("Open output folder",
                                "No output folder yet — generate a traveller first.")

    def on_update(self):
        """Pull the latest version from GitHub into this checkout."""
        try:
            head = _run_git(["rev-parse", "--short", "HEAD"])
            if head.returncode != 0:
                messagebox.showinfo(
                    "Update",
                    "This copy isn't linked to GitHub, so it can't update itself.\n\n"
                    "Re-run install.bat once to switch to the GitHub-linked "
                    "version; after that the Update button will work here.")
                return
            r = _run_git(["pull", "--ff-only"])
            out = (r.stdout + "\n" + r.stderr).strip()
            if r.returncode != 0:
                messagebox.showerror(
                    "Update failed",
                    "Couldn't update from GitHub:\n\n" + (out or "git pull failed") +
                    "\n\n(You may need to sign in to GitHub, or re-run install.bat.)")
                return
            if "up to date" in out.lower():
                messagebox.showinfo("Update", "You're already on the latest version.")
            else:
                messagebox.showinfo(
                    "Updated",
                    "Updated to the latest version:\n\n" + out +
                    "\n\nClose and reopen the app to use it.")
            self.version_var.set(f"Version {app_version()}")
        except FileNotFoundError:
            messagebox.showerror(
                "Update", "Git isn't installed on this PC, so I can't update "
                          "from GitHub. Re-run install.bat to set it up.")
        except Exception as e:
            messagebox.showerror("Update", f"Couldn't update: {e}")

    def on_settings(self):
        dlg = SettingsDialog(self)
        self.wait_window(dlg)   # refresh the hint after the dialog closes
        n = len(self.contracts)
        self.hint_var.set(f"{n} contract(s) configured" if n
                          else "No contracts yet — open Settings to add one")


# ---------- Settings ---------------------------------------------------------

class SettingsDialog(tk.Toplevel):
    """Manage contracts and their per-contract output folders."""

    def __init__(self, parent: TravellerApp):
        super().__init__(parent)
        self.parent_app = parent
        self.title("Settings — Contracts")
        self.geometry("620x420")
        self.resizable(True, False)
        self.attributes("-topmost", True)

        ttk.Label(self, text="Contracts", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", padx=12, pady=(12, 2))
        ttk.Label(self,
                  text="Each contract's travellers are written to its output folder. "
                       "The contract is matched to the report's 'Contract No:' header.",
                  font=("Segoe UI", 9), foreground="#666").pack(anchor="w", padx=12)

        cols = ("id", "name", "folder")
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=9)
        self.tree.heading("id", text="ID")
        self.tree.heading("name", text="Name")
        self.tree.heading("folder", text="Output folder")
        self.tree.column("id", width=70, anchor="w")
        self.tree.column("name", width=160, anchor="w")
        self.tree.column("folder", width=340, anchor="w")
        self.tree.pack(fill="both", expand=True, padx=12, pady=6)
        self.tree.bind("<Double-1>", lambda _e: self.on_edit())
        self._refresh_list()

        btns = ttk.Frame(self)
        btns.pack(fill="x", padx=12, pady=(0, 10))
        ttk.Button(btns, text="Add…", command=self.on_add).pack(side="left", padx=2)
        ttk.Button(btns, text="Edit…", command=self.on_edit).pack(side="left", padx=2)
        ttk.Button(btns, text="Remove", command=self.on_remove).pack(side="left", padx=2)
        ttk.Button(btns, text="Done", command=self.destroy).pack(side="right")

        self.grab_set()

    def _refresh_list(self):
        self.tree.delete(*self.tree.get_children())
        for c in self.parent_app.contracts:
            self.tree.insert("", "end", iid=c.id,
                             values=(c.id, c.name, _shorten_path(c.output_folder) or "— not set —"))

    def on_add(self):
        d = ContractEditDialog(self, "Add contract")
        if d.result_id:
            if any(c.id.upper() == d.result_id.upper()
                   for c in self.parent_app.contracts):
                messagebox.showerror("Duplicate", f"Contract {d.result_id} already exists.")
                return
            self.parent_app.contracts.append(
                Contract(id=d.result_id, name=d.result_name,
                         output_folder=d.result_folder))
            save_contracts(self.parent_app.contracts)
            self._refresh_list()

    def on_edit(self):
        sel = self.tree.selection()
        if not sel:
            return
        cid = sel[0]
        c = next((x for x in self.parent_app.contracts if x.id == cid), None)
        if not c:
            return
        d = ContractEditDialog(self, "Edit contract", initial_id=c.id,
                               initial_name=c.name, initial_folder=c.output_folder)
        if d.result_id:
            # renaming onto another contract's ID would collide
            if any(x is not c and x.id.upper() == d.result_id.upper()
                   for x in self.parent_app.contracts):
                messagebox.showerror("Duplicate",
                                     f"Contract {d.result_id} already exists.")
                return
            c.id = d.result_id
            c.name = d.result_name
            c.output_folder = d.result_folder
            save_contracts(self.parent_app.contracts)
            self._refresh_list()

    def on_remove(self):
        sel = self.tree.selection()
        if not sel:
            return
        cid = sel[0]
        if not messagebox.askyesno("Remove contract", f"Remove contract {cid}?"):
            return
        self.parent_app.contracts = [
            c for c in self.parent_app.contracts if c.id != cid]
        save_contracts(self.parent_app.contracts)
        self._refresh_list()


class ContractEditDialog(tk.Toplevel):
    def __init__(self, parent, title, initial_id="", initial_name="",
                 initial_folder=""):
        super().__init__(parent)
        self.title(title)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.result_id = ""
        self.result_name = ""
        self.result_folder = ""

        frm = ttk.Frame(self)
        frm.pack(padx=12, pady=12, fill="x")
        ttk.Label(frm, text="ID (e.g. H732):").grid(row=0, column=0, sticky="w", pady=4)
        self.id_var = tk.StringVar(value=initial_id)
        ttk.Entry(frm, textvariable=self.id_var, width=24).grid(
            row=0, column=1, columnspan=2, sticky="w", pady=4)

        ttk.Label(frm, text="Name:").grid(row=1, column=0, sticky="w", pady=4)
        self.name_var = tk.StringVar(value=initial_name)
        ttk.Entry(frm, textvariable=self.name_var, width=36).grid(
            row=1, column=1, columnspan=2, sticky="w", pady=4)

        ttk.Label(frm, text="Output folder:").grid(row=2, column=0, sticky="w", pady=4)
        self.folder_var = tk.StringVar(value=initial_folder)
        ttk.Entry(frm, textvariable=self.folder_var, width=36).grid(
            row=2, column=1, sticky="we", pady=4)
        ttk.Button(frm, text="Browse…", command=self._browse).grid(
            row=2, column=2, padx=(6, 0), pady=4)
        frm.columnconfigure(1, weight=1)

        btn = ttk.Frame(self)
        btn.pack(pady=(0, 10))
        ttk.Button(btn, text="OK", command=self._ok).pack(side="left", padx=4)
        ttk.Button(btn, text="Cancel", command=self.destroy).pack(side="left", padx=4)
        self.bind("<Return>", lambda _e: self._ok())
        self.grab_set()
        self.wait_window(self)

    def _browse(self):
        folder = filedialog.askdirectory(
            title="Choose output folder for this contract's travellers",
            initialdir=self.folder_var.get() or None)
        if folder:
            self.folder_var.set(folder)

    def _ok(self):
        cid = self.id_var.get().strip()
        if not cid:
            messagebox.showerror("Missing ID", "Contract ID is required.")
            return
        self.result_id = cid
        self.result_name = self.name_var.get().strip()
        self.result_folder = self.folder_var.get().strip()
        self.destroy()


def main():
    app = TravellerApp()
    app.mainloop()


if __name__ == "__main__":
    main()

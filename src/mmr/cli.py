"""mmr - command line: dpkg-like handling of .mmr packages.

  mmr install app.mmr [--user | --system] [--dir PATH] [--no-shortcut] [--password P]
  mmr remove ID [--user | --system]
  mmr list
  mmr info app.mmr
  mmr pack project.mrsc -o app.mmr [--password P]
  mmr gui [file.mmr]            open the setup wizard
  --machine prints "PROGRESS <n> <text>" / "ERROR <text>" lines (used by the wizard with pkexec)
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys

from . import __version__, mmrlib
from .mmrlib import MmrError, NeedPassword


def _open(path, password):
    try:
        return mmrlib.Package(path, password)
    except NeedPassword:
        if sys.stdin.isatty():
            return mmrlib.Package(path, getpass.getpass("Package password: "))
        raise


def load_project(path: str):
    """A .mrsc project file -> (Meta, [(src, rel)], license). Relative file lists are resolved from the project's folder."""
    base = os.path.dirname(os.path.abspath(path))
    d = json.load(open(path))
    meta = mmrlib.Meta.from_dict({**d, "name": d.get("name") or d.get("app_name", "")})
    files = []
    root = d.get("root")                      # new projects: files are relative to a root folder
    for f in d.get("files", []):
        src = f if os.path.isabs(f) else os.path.join(base, f)
        if root:
            rootabs = root if os.path.isabs(root) else os.path.join(base, root)
            rel = os.path.relpath(src, rootabs)
        else:                                  # old projects: keep the layout relative to the first file's folder
            rel = os.path.relpath(src, os.path.dirname(os.path.abspath(d["files"][0] if os.path.isabs(d["files"][0]) else os.path.join(base, d["files"][0]))))
        files.append((src, rel))
    lic = d.get("license")
    return meta, files, (lic if lic and os.path.isabs(lic) else (os.path.join(base, lic) if lic else None))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mmr", description="Install and manage .mmr packages")
    ap.add_argument("--version", action="version", version=f"mmr {__version__}")
    ap.add_argument("--machine", action="store_true", help="machine readable progress")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("install"); i.add_argument("file"); i.add_argument("--dir"); i.add_argument("--password"); i.add_argument("--password-stdin", action="store_true")
    i.add_argument("--no-shortcut", action="store_true")
    g = i.add_mutually_exclusive_group(); g.add_argument("--user", action="store_true"); g.add_argument("--system", action="store_true")
    r = sub.add_parser("remove"); r.add_argument("id")
    g = r.add_mutually_exclusive_group(); g.add_argument("--user", action="store_true"); g.add_argument("--system", action="store_true")
    sub.add_parser("list")
    n = sub.add_parser("info"); n.add_argument("file"); n.add_argument("--password")
    k = sub.add_parser("pack"); k.add_argument("project"); k.add_argument("-o", "--out", required=True); k.add_argument("--password")
    u = sub.add_parser("gui"); u.add_argument("file", nargs="?")
    a = ap.parse_args(argv)

    if getattr(a, "password_stdin", False):
        a.password = sys.stdin.readline().rstrip("\n")

    def prog(pct, msg):
        print(f"PROGRESS {pct} {msg}" if a.machine else f"[{pct:3d}%] {msg}", flush=True)

    try:
        if a.cmd == "install":
            system = True if a.system else (False if a.user else None)
            info = mmrlib.install(_open(a.file, a.password), system, a.dir, not a.no_shortcut, prog)
            print(f"Installed {info['name']} {info['version']} in {info['install_dir']}")
        elif a.cmd == "remove":
            system = True if a.system else (False if a.user else None)
            info = mmrlib.remove(a.id, system, prog)
            print(f"Removed {info['name']}")
        elif a.cmd == "list":
            for e in mmrlib.installed():
                print(f"{e['id']:<24} {e['version']:<12} {'system' if e['system'] else 'user  '}  {e['install_dir']}")
        elif a.cmd == "info":
            p = _open(a.file, a.password)
            m = p.meta
            print(f"{m.name} {m.version}\nid: {m.id}\nauthor: {m.author}\nfiles: {len(p.files)}  size: {p.total_size} bytes\n"
                  f"format: {'v1 (legacy)' if p.legacy else 'v2'}\ndepends: {' '.join(m.depends) or '-'}\n\n{m.description}")
        elif a.cmd == "pack":
            meta, files, lic = load_project(a.project)
            mmrlib.pack(meta, files, a.out, lic, a.password, prog)
            print(a.out)
        elif a.cmd == "gui":
            from .installer_gui import main as gui_main
            return gui_main([a.file] if a.file else [])
    except NeedPassword:
        print("ERROR This package is password protected (use --password).", file=sys.stderr)
        return 2
    except MmrError as e:
        print(f"ERROR {e}" if a.machine else f"mmr: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

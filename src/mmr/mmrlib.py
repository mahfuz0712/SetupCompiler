"""Core library: .mmr packages (pack, read, verify), install, remove, list.

Package formats
  v2 (written by this tool): b"MMR2\n" + zip             (plain)
                             b"MMR2E" + salt16 + nonce16 + tag16 + AES-256-GCM(zip)   (password protected)
     zip = metadata.json, manifest.json (sha256 + size + mode of every payload file), LICENSE.txt (optional), payload/...
  v1 (read only, for old packages): salt16 + nonce16 + tag16 + AES-GCM(zip) with the old built-in password;
     zip = metadata.json, LICENSE.txt, FILES/...

Security notes
  * Every extracted file is checked against the manifest SHA-256; a modified package is refused.
  * Paths are validated: no absolute paths, no "..", no symlinks, nothing outside the staging directory.
  * The built-in v1 password is NOT a secret; v2 encrypts only when the packager chooses a password.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

MAGIC_PLAIN = b"MMR2\n"
MAGIC_ENC = b"MMR2E"
LEGACY_PASSWORD = "amarlanguage"
PBKDF2_ROUNDS = 300_000
MAX_PACKAGE_BYTES = 8 * 1024 ** 3

PROTECTED_DIRS = {"/", "/usr", "/usr/bin", "/usr/local", "/usr/local/bin", "/usr/lib", "/usr/share", "/bin", "/sbin", "/lib",
                  "/lib64", "/etc", "/boot", "/var", "/home", "/root", "/proc", "/sys", "/dev", "/run", "/tmp", "/opt", "/srv", "/mnt", "/media"}

Progress = Callable[[int, str], None]


class MmrError(Exception):
    """A problem the user can understand (bad package, no permission, unsafe path ...)."""


class NeedPassword(MmrError):
    pass


def _noop(_p: int, _m: str) -> None:
    pass


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    if not s:
        raise MmrError("The app name must contain letters or digits.")
    return s[:64]


# ----------------------------------------------------------------------------- metadata
@dataclass
class Meta:
    name: str
    version: str = ""
    author: str = ""
    description: str = ""
    default_path: str = ""      # preferred install directory (absolute); empty = /opt/<id>
    exec: str = ""              # executable, relative to the app directory
    icon: str = ""              # icon file, relative to the app directory
    categories: str = "Utility;"
    terminal: bool = False
    depends: tuple = ()         # Debian package names installed with apt when root
    id: str = ""

    @staticmethod
    def from_dict(d: dict) -> "Meta":
        name = str(d.get("name") or d.get("app_name") or "").strip()
        if not name:
            raise MmrError("The package has no app name.")
        cats = str(d.get("categories") or "Utility;")
        if not cats.endswith(";"):
            cats += ";"
        deps = tuple(x for x in (d.get("depends") or []) if re.fullmatch(r"[a-z0-9][a-z0-9+.\-:]*", str(x)))
        return Meta(name=name, version=str(d.get("version", "")), author=str(d.get("author", "")),
                    description=str(d.get("description", "")), default_path=str(d.get("default_path", "")).strip(),
                    exec=str(d.get("exec", "")).strip(), icon=str(d.get("icon", "")).strip(), categories=cats,
                    terminal=bool(d.get("terminal", False)), depends=deps, id=slugify(d.get("id") or name))

    def to_dict(self) -> dict:
        return {"name": self.name, "id": self.id or slugify(self.name), "version": self.version, "author": self.author,
                "description": self.description, "default_path": self.default_path, "exec": self.exec, "icon": self.icon,
                "categories": self.categories, "terminal": self.terminal, "depends": list(self.depends)}


# ----------------------------------------------------------------------------- crypto (lazy import: only needed for password packages / v1)
def _aes():
    for mod in ("Crypto", "Cryptodome"):          # Debian ships pycryptodome under either name
        try:
            m = __import__(mod + ".Cipher", fromlist=["AES"]), __import__(mod + ".Protocol.KDF", fromlist=["PBKDF2"])
            return m[0].AES, m[1].PBKDF2
        except ImportError:
            continue
    raise MmrError("python3-pycryptodome (or python3-pycryptodomex) is needed for encrypted packages.")


def _encrypt(data: bytes, password: str) -> bytes:
    AES, PBKDF2 = _aes()
    salt = os.urandom(16)
    key = PBKDF2(password, salt, dkLen=32, count=PBKDF2_ROUNDS)
    c = AES.new(key, AES.MODE_GCM)
    ct, tag = c.encrypt_and_digest(data)
    return MAGIC_ENC + salt + c.nonce + tag + ct


def _decrypt(blob: bytes, password: str, legacy: bool) -> bytes:
    AES, PBKDF2 = _aes()
    salt, nonce, tag, ct = blob[:16], blob[16:32], blob[32:48], blob[48:]
    key = PBKDF2(password, salt, dkLen=32, count=1_000 if legacy else PBKDF2_ROUNDS)
    try:
        return AES.new(key, AES.MODE_GCM, nonce=nonce).decrypt_and_verify(ct, tag)
    except ValueError as e:
        raise MmrError("Wrong password, or the package is damaged.") from e


# ----------------------------------------------------------------------------- reading
class Package:
    """An opened .mmr: metadata, license, manifest; files are extracted/verified on demand."""

    def __init__(self, path: str, password: Optional[str] = None):
        p = Path(path)
        if not p.is_file():
            raise MmrError(f"Package not found: {path}")
        if p.stat().st_size > MAX_PACKAGE_BYTES:
            raise MmrError("The package is too large.")
        blob = p.read_bytes()
        self.legacy = False
        if blob.startswith(MAGIC_PLAIN):
            zbytes = blob[len(MAGIC_PLAIN):]
        elif blob.startswith(MAGIC_ENC):
            if password is None:
                raise NeedPassword("This package is password protected.")
            zbytes = _decrypt(blob[len(MAGIC_ENC):], password, legacy=False)
        else:
            self.legacy = True
            if len(blob) < 64:
                raise MmrError("This is not an .mmr package.")
            zbytes = _decrypt(blob, LEGACY_PASSWORD, legacy=True)
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(zbytes))
            self.meta = Meta.from_dict(json.loads(self._zip.read("metadata.json")))
        except (zipfile.BadZipFile, KeyError, json.JSONDecodeError) as e:
            raise MmrError("This is not a valid .mmr package.") from e
        self.root = "FILES/" if self.legacy else "payload/"
        try:
            self.license = self._zip.read("LICENSE.txt").decode("utf-8", "replace")
        except KeyError:
            self.license = ""
        self.manifest = {}
        if not self.legacy:
            try:
                self.manifest = json.loads(self._zip.read("manifest.json"))
            except (KeyError, json.JSONDecodeError) as e:
                raise MmrError("The package has no manifest, so it cannot be verified.") from e
        self.files = [i for i in self._zip.infolist() if i.filename.startswith(self.root) and not i.is_dir()]
        self.total_size = sum(i.file_size for i in self.files)
        if not self.files:
            raise MmrError("The package contains no files.")

    def extract(self, dest: Path, progress: Progress = _noop, lo: int = 0, hi: int = 100) -> list:
        """Extract the payload into dest, verifying every file. Returns the relative paths."""
        done, out = 0, []
        dest = dest.resolve()
        for info in self.files:
            rel = info.filename[len(self.root):]
            parts = Path(rel).parts
            if not rel or rel.startswith("/") or ".." in parts or "\x00" in rel:
                raise MmrError(f"Unsafe path in package: {rel!r}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise MmrError(f"Symbolic links are not allowed in packages: {rel}")
            target = (dest / rel).resolve()
            if dest not in target.parents:
                raise MmrError(f"Unsafe path in package: {rel!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with self._zip.open(info) as src, open(target, "wb") as dst:
                while chunk := src.read(1 << 20):
                    h.update(chunk)
                    dst.write(chunk)
                    done += len(chunk)
                    progress(lo + int((hi - lo) * done / max(1, self.total_size)), f"Copying {rel}")
            if not self.legacy:
                want = self.manifest.get(rel)
                if not want or want.get("sha256") != h.hexdigest():
                    raise MmrError(f"Integrity check failed for {rel}: the package was modified or is damaged.")
            mode = (info.external_attr >> 16) & 0o777
            os.chmod(target, (mode | 0o600) if mode else 0o644)
            out.append(rel)
        return out


# ----------------------------------------------------------------------------- packing
def pack(meta: Meta, files: list, out_path: str, license_file: Optional[str] = None, password: Optional[str] = None,
         progress: Progress = _noop) -> str:
    """files: list of (source_path, relative_path_inside_app). Writes out_path atomically."""
    if not files:
        raise MmrError("No files selected.")
    meta.id = meta.id or slugify(meta.name)
    seen, manifest = set(), {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for n, (src, rel) in enumerate(files, 1):
            rel = rel.replace(os.sep, "/").lstrip("/")
            if ".." in Path(rel).parts or not rel:
                raise MmrError(f"Bad relative path: {rel!r}")
            if rel in seen:
                raise MmrError(f"Two files would be installed to the same place: {rel}")
            seen.add(rel)
            if os.path.islink(src) or not os.path.isfile(src):
                raise MmrError(f"Not a regular file (symlinks are not supported): {src}")
            h, size = hashlib.sha256(), 0
            with open(src, "rb") as f:
                while chunk := f.read(1 << 20):
                    h.update(chunk)
                    size += len(chunk)
            mode = os.stat(src).st_mode & 0o777
            manifest[rel] = {"sha256": h.hexdigest(), "size": size, "mode": mode}
            zi = zipfile.ZipInfo("payload/" + rel, time.localtime(os.stat(src).st_mtime)[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (stat.S_IFREG | mode) << 16
            with open(src, "rb") as f, z.open(zi, "w") as dst:
                shutil.copyfileobj(f, dst, 1 << 20)
            progress(int(90 * n / len(files)), f"Adding {rel}")
        if meta.exec and meta.exec not in manifest:
            raise MmrError(f"The executable '{meta.exec}' is not among the files.")
        if meta.icon and meta.icon not in manifest:
            raise MmrError(f"The icon '{meta.icon}' is not among the files.")
        z.writestr("metadata.json", json.dumps(meta.to_dict(), indent=2))
        z.writestr("manifest.json", json.dumps(manifest, indent=1, sort_keys=True))
        if license_file:
            z.writestr("LICENSE.txt", Path(license_file).read_text("utf-8", "replace"))
    data = buf.getvalue()
    blob = _encrypt(data, password) if password else MAGIC_PLAIN + data
    tmp = out_path + ".part"
    Path(tmp).write_bytes(blob)
    os.replace(tmp, out_path)
    progress(100, "Package written")
    return out_path


# ----------------------------------------------------------------------------- install database
def is_root() -> bool:
    return os.geteuid() == 0


def scope_paths(system: bool) -> dict:
    if system:
        return {"db": Path(os.environ.get("MMR_DB", "/var/lib/mmr")), "apps": Path("/usr/share/applications"),
                "bin": Path("/usr/local/bin"), "opt": Path("/opt")}
    home = Path(os.environ.get("MMR_HOME", Path.home()))
    return {"db": home / ".local/share/mmr", "apps": home / ".local/share/applications",
            "bin": home / ".local/bin", "opt": home / ".local/opt"}


def _check_install_dir(d: Path) -> Path:
    d = Path(os.path.abspath(d))
    if str(d) in PROTECTED_DIRS or len(d.parts) < 3 and not str(d).startswith(str(Path.home())):
        raise MmrError(f"Refusing to install into the system directory {d}. Choose a subfolder, for example {d / 'myapp'}.")
    return d


def installed(system: Optional[bool] = None) -> list:
    out = []
    for sysflag in ([system] if system is not None else [True, False]):
        db = scope_paths(sysflag)["db"]
        if not db.is_dir():
            continue
        for e in sorted(db.iterdir()):
            try:
                info = json.loads((e / "info.json").read_text())
                info["system"] = sysflag
                out.append(info)
            except (OSError, json.JSONDecodeError):
                continue
    return out


def _desktop_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$") + '"'


def check_depends(meta: Meta) -> list:
    missing = []
    for d in meta.depends:
        r = subprocess.run(["dpkg-query", "-W", "-f=${Status}", d], capture_output=True, text=True)
        if "install ok installed" not in r.stdout:
            missing.append(d)
    return missing


def install(pkg: Package, system: Optional[bool] = None, install_dir: Optional[str] = None, shortcut: bool = True,
            progress: Progress = _noop) -> dict:
    system = is_root() if system is None else system
    if system and not is_root():
        raise MmrError("Installing for all users needs administrator rights.")
    sp = scope_paths(system)
    m = pkg.meta
    if install_dir:
        target = Path(install_dir)
    elif m.default_path.startswith("/") and m.default_path.rstrip("/") not in ("/usr/bin", "/usr/local/bin", "/bin", "/usr/sbin"):
        target = Path(m.default_path)
    else:
        target = sp["opt"] / m.id
    target = _check_install_dir(target)

    db_entry = sp["db"] / m.id
    previous = None
    if (db_entry / "info.json").is_file():
        previous = json.loads((db_entry / "info.json").read_text())
    if target.exists() and any(target.iterdir()) and not (previous and Path(previous["install_dir"]) == target):
        raise MmrError(f"{target} already exists and was not installed by MMR. Choose another folder.")

    free = shutil.disk_usage(target.parent if target.parent.exists() else Path("/")).free
    if free < pkg.total_size * 1.2 + 50 * 1024 * 1024:
        raise MmrError("Not enough free disk space.")

    progress(1, "Checking dependencies")
    missing = check_depends(m)
    if missing:
        if system and shutil.which("apt-get"):
            progress(3, "Installing dependencies: " + " ".join(missing))
            r = subprocess.run(["apt-get", "install", "-y", "--no-install-recommends", *missing], capture_output=True, text=True,
                               env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"})
            if r.returncode != 0:
                raise MmrError("Could not install the required packages (" + " ".join(missing) + "):\n" + r.stderr[-600:])
        else:
            raise MmrError("Required packages are missing: " + " ".join(missing) + ". Install them with: sudo apt install " + " ".join(missing))

    target.parent.mkdir(parents=True, exist_ok=True)
    stage = target.parent / f".mmr-stage-{m.id}-{os.getpid()}"
    shutil.rmtree(stage, ignore_errors=True)
    backup = None
    created = []
    try:
        rels = pkg.extract(stage, progress, 5, 85)
        if previous and target.exists():
            progress(86, "Replacing the previous version")
            backup = target.parent / f".mmr-old-{m.id}-{os.getpid()}"
            os.replace(target, backup)
        elif target.exists():
            target.rmdir()
        os.replace(stage, target)
        created.append(str(target))

        progress(90, "Creating shortcuts")
        if m.exec:
            exe = (target / m.exec)
            if not exe.is_file():
                raise MmrError(f"The executable {m.exec} is missing from the package.")
            exe.chmod(exe.stat().st_mode | 0o111)
            sp["bin"].mkdir(parents=True, exist_ok=True)
            link = sp["bin"] / m.id
            if link.is_symlink() or not link.exists():
                if link.is_symlink():
                    link.unlink()
                link.symlink_to(exe)
                created.append(str(link))
            if shortcut:
                sp["apps"].mkdir(parents=True, exist_ok=True)
                icon = str(target / m.icon) if m.icon else "application-x-executable"
                desktop = sp["apps"] / f"mmr-{m.id}.desktop"
                desktop.write_text(
                    "[Desktop Entry]\nType=Application\n"
                    f"Name={m.name}\nComment={m.description.splitlines()[0] if m.description else m.name}\n"
                    f"Exec={_desktop_quote(str(exe))} %U\nIcon={icon}\nTerminal={'true' if m.terminal else 'false'}\n"
                    f"Categories={m.categories}\nX-MMR-Package={m.id}\n")
                created.append(str(desktop))
        db_entry.mkdir(parents=True, exist_ok=True)
        info = {"id": m.id, "name": m.name, "version": m.version, "author": m.author, "description": m.description,
                "install_dir": str(target), "files": created, "installed_at": int(time.time()), "size": pkg.total_size,
                "file_count": len(rels), "depends": list(m.depends)}
        (db_entry / "info.json").write_text(json.dumps(info, indent=2))
        (db_entry / "metadata.json").write_text(json.dumps(m.to_dict(), indent=2))
        (db_entry / "files.list").write_text("\n".join(f"{target}/{r}" for r in rels) + "\n")
        if backup:
            shutil.rmtree(backup, ignore_errors=True)
        _refresh_desktop_db(sp["apps"])
        progress(100, "Done")
        return info
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        if backup and not target.exists():
            os.replace(backup, target)          # roll back to the previous version
        elif not previous:
            for c in created:
                p = Path(c)
                if p.is_symlink() or p.is_file():
                    p.unlink(missing_ok=True)
                elif p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
        raise


def remove(app_id: str, system: Optional[bool] = None, progress: Progress = _noop) -> dict:
    for sysflag in ([system] if system is not None else [is_root(), not is_root()]):
        entry = scope_paths(sysflag)["db"] / app_id
        if (entry / "info.json").is_file():
            break
    else:
        raise MmrError(f"'{app_id}' is not installed.")
    if sysflag and not is_root():
        raise MmrError("Removing a system-wide app needs administrator rights.")
    info = json.loads((entry / "info.json").read_text())
    progress(10, f"Removing {info['name']}")
    inst = Path(info["install_dir"])
    for f in info.get("files", []):
        p = Path(f)
        if p == inst:
            continue
        if p.is_symlink() or p.is_file():
            p.unlink(missing_ok=True)
    if inst.is_dir():
        if str(inst) in PROTECTED_DIRS:
            raise MmrError(f"Refusing to delete {inst}.")
        shutil.rmtree(inst)
    shutil.rmtree(entry, ignore_errors=True)
    _refresh_desktop_db(scope_paths(sysflag)["apps"])
    progress(100, "Removed")
    return info


def _refresh_desktop_db(apps_dir: Path) -> None:
    if shutil.which("update-desktop-database") and apps_dir.is_dir():
        subprocess.run(["update-desktop-database", str(apps_dir)], capture_output=True)


def collect_folder(folder: str) -> list:
    """(source, relative) pairs for a folder, skipping symlinks."""
    base = Path(folder)
    out = []
    for root, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for n in sorted(names):
            p = os.path.join(root, n)
            if not os.path.islink(p):
                out.append((p, str(Path(p).relative_to(base))))
    return out

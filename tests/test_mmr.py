import json
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from mmr import mmrlib  # noqa: E402
from mmr.mmrlib import Meta, MmrError, Package  # noqa: E402

try:
    import Crypto  # noqa: F401
    HAVE_CRYPTO = True
except ImportError:
    HAVE_CRYPTO = False


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        os.environ["MMR_HOME"] = str(self.t / "home")
        (self.t / "home").mkdir()
        self.src = self.t / "src"
        (self.src / "bin").mkdir(parents=True)
        (self.src / "bin/run").write_text("#!/bin/sh\necho hi\n")
        os.chmod(self.src / "bin/run", 0o755)
        (self.src / "icon.png").write_bytes(b"\x89PNG fake")
        (self.src / "data.txt").write_text("data")
        self.meta = Meta.from_dict({"name": "Demo App", "version": "1.2", "exec": "bin/run", "icon": "icon.png"})
        self.mmr = str(self.t / "demo.mmr")
        mmrlib.pack(self.meta, mmrlib.collect_folder(str(self.src)), self.mmr)

    def tearDown(self):
        self.tmp.cleanup()


class PackInstall(Base):
    def test_roundtrip_user_install_and_remove(self):
        pkg = Package(self.mmr)
        self.assertEqual(pkg.meta.id, "demo-app")
        target = self.t / "apps/demo"
        info = mmrlib.install(pkg, system=False, install_dir=str(target))
        self.assertTrue((target / "bin/run").is_file())
        self.assertTrue(os.access(target / "bin/run", os.X_OK))
        home = self.t / "home"
        self.assertTrue((home / ".local/share/applications/mmr-demo-app.desktop").is_file())
        self.assertTrue((home / ".local/bin/demo-app").is_symlink())
        self.assertEqual([e["id"] for e in mmrlib.installed(False)], ["demo-app"])
        mmrlib.remove("demo-app", system=False)
        self.assertFalse(target.exists())
        self.assertFalse((home / ".local/bin/demo-app").exists())
        self.assertEqual(mmrlib.installed(False), [])

    def test_upgrade_replaces_files(self):
        target = self.t / "apps/demo"
        mmrlib.install(Package(self.mmr), system=False, install_dir=str(target))
        (self.src / "data.txt").write_text("new data")
        self.meta.version = "1.3"
        mmrlib.pack(self.meta, mmrlib.collect_folder(str(self.src)), self.mmr)
        mmrlib.install(Package(self.mmr), system=False, install_dir=str(target))
        self.assertEqual((target / "data.txt").read_text(), "new data")
        self.assertEqual(mmrlib.installed(False)[0]["version"], "1.3")

    def test_refuses_foreign_directory(self):
        target = self.t / "apps/demo"
        target.mkdir(parents=True)
        (target / "mine.txt").write_text("keep")
        with self.assertRaises(MmrError):
            mmrlib.install(Package(self.mmr), system=False, install_dir=str(target))
        self.assertEqual((target / "mine.txt").read_text(), "keep")

    def test_refuses_protected_directory(self):
        for d in ("/", "/usr", "/etc", "/usr/local/bin"):
            with self.assertRaises(MmrError):
                mmrlib.install(Package(self.mmr), system=False, install_dir=d)

    def test_tampered_payload_is_refused_and_nothing_is_left(self):
        raw = Path(self.mmr).read_bytes()[len(mmrlib.MAGIC_PLAIN):]
        src, dst = self.t / "a.zip", self.t / "b.zip"
        src.write_bytes(raw)
        with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
            for i in zin.infolist():
                data = zin.read(i.filename)
                if i.filename == "payload/data.txt":
                    data = b"evil"
                zout.writestr(i, data)
        bad = self.t / "bad.mmr"
        bad.write_bytes(mmrlib.MAGIC_PLAIN + dst.read_bytes())
        target = self.t / "apps/bad"
        with self.assertRaises(MmrError):
            mmrlib.install(Package(str(bad)), system=False, install_dir=str(target))
        self.assertFalse(target.exists())
        self.assertEqual(mmrlib.installed(False), [])

    def test_zip_slip_and_symlink_are_refused(self):
        evil = self.t / "evil.mmr"
        buf = self.t / "evil.zip"
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("metadata.json", json.dumps({"name": "evil"}))
            z.writestr("manifest.json", "{}")
            z.writestr("payload/../../escape.txt", "x")
        evil.write_bytes(mmrlib.MAGIC_PLAIN + buf.read_bytes())
        with self.assertRaises(MmrError):
            mmrlib.install(Package(str(evil)), system=False, install_dir=str(self.t / "apps/evil"))
        self.assertFalse((self.t / "escape.txt").exists())
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("metadata.json", json.dumps({"name": "evil"}))
            z.writestr("manifest.json", "{}")
            zi = zipfile.ZipInfo("payload/link")
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(zi, "/etc/passwd")
        evil.write_bytes(mmrlib.MAGIC_PLAIN + buf.read_bytes())
        with self.assertRaises(MmrError):
            mmrlib.install(Package(str(evil)), system=False, install_dir=str(self.t / "apps/evil2"))

    def test_pack_rejects_missing_exec_and_duplicate(self):
        m = Meta.from_dict({"name": "x", "exec": "nope"})
        with self.assertRaises(MmrError):
            mmrlib.pack(m, [(str(self.src / "data.txt"), "data.txt")], str(self.t / "x.mmr"))
        with self.assertRaises(MmrError):
            mmrlib.pack(Meta.from_dict({"name": "x"}), [(str(self.src / "data.txt"), "a"), (str(self.src / "icon.png"), "a")], str(self.t / "y.mmr"))

    def test_not_a_package(self):
        junk = self.t / "junk.mmr"
        junk.write_bytes(b"hello world " * 10)
        with self.assertRaises(MmrError):
            Package(str(junk))


@unittest.skipUnless(HAVE_CRYPTO, "pycryptodome not installed")
class Crypto_(Base):
    def test_password_package(self):
        out = str(self.t / "secret.mmr")
        mmrlib.pack(self.meta, mmrlib.collect_folder(str(self.src)), out, password="pw")
        with self.assertRaises(mmrlib.NeedPassword):
            Package(out)
        with self.assertRaises(MmrError):
            Package(out, "wrong")
        self.assertEqual(Package(out, "pw").meta.name, "Demo App")

    def test_legacy_v1_package_still_installs(self):
        from Crypto.Cipher import AES
        from Crypto.Protocol.KDF import PBKDF2
        zp = self.t / "v1.zip"
        with zipfile.ZipFile(zp, "w") as z:
            z.writestr("metadata.json", json.dumps({"app_name": "Old", "version": "1", "default_path": ""}))
            z.writestr("FILES/hello.txt", "old")
        salt = os.urandom(16)
        c = AES.new(PBKDF2("amarlanguage", salt, dkLen=32, count=1000), AES.MODE_GCM)
        ct, tag = c.encrypt_and_digest(zp.read_bytes())
        # old tool used PBKDF2 default (1000 rounds, HMAC-SHA1)
        (self.t / "old.mmr").write_bytes(salt + c.nonce + tag + ct)
        pkg = Package(str(self.t / "old.mmr"))
        self.assertTrue(pkg.legacy)
        mmrlib.install(pkg, system=False, install_dir=str(self.t / "apps/old"))
        self.assertEqual((self.t / "apps/old/hello.txt").read_text(), "old")


if __name__ == "__main__":
    unittest.main()

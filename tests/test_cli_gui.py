import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

try:
    from PyQt5.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:
    HAVE_QT = False


def run(args, env):
    return subprocess.run([sys.executable, "-m", "mmr.cli", *args], capture_output=True, text=True, env=env, cwd=str(SRC))


class Cli(unittest.TestCase):
    def test_project_pack_install_list_remove(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            app = t / "app"
            (app / "bin").mkdir(parents=True)
            (app / "bin/hello").write_text("#!/bin/sh\necho hello\n")
            os.chmod(app / "bin/hello", 0o755)
            (t / "home").mkdir()
            proj = t / "p.mrsc"
            proj.write_text(json.dumps({"name": "Hello", "version": "2.0", "exec": "bin/hello", "root": str(app),
                                        "files": [str(app / "bin/hello")]}))
            env = {**os.environ, "MMR_HOME": str(t / "home"), "PYTHONPATH": str(SRC)}
            r = run(["pack", str(proj), "-o", str(t / "hello.mmr")], env); self.assertEqual(r.returncode, 0, r.stderr)
            r = run(["info", str(t / "hello.mmr")], env); self.assertIn("Hello 2.0", r.stdout)
            r = run(["--machine", "install", str(t / "hello.mmr"), "--user", "--dir", str(t / "apps/hello")], env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("PROGRESS 100", r.stdout)
            self.assertEqual(subprocess.run([str(t / "home/.local/bin/hello")], capture_output=True, text=True).stdout.strip(), "hello")
            self.assertIn("hello", run(["list"], env).stdout)
            r = run(["remove", "hello", "--user"], env); self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((t / "apps/hello").exists())
            r = run(["--machine", "install", str(t / "missing.mmr"), "--user"], env)
            self.assertEqual(r.returncode, 1)
            self.assertIn("ERROR", r.stderr)


@unittest.skipUnless(HAVE_QT, "PyQt5 not installed")
class Gui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        cls.app = QApplication.instance() or QApplication([])
        from mmr import theme
        theme.apply(cls.app)

    def test_windows_construct(self):
        from mmr.compiler_gui import Compiler
        from mmr.installer_gui import Home, SetupWizard
        from mmr import mmrlib
        Compiler().show()
        Home(lambda: None).show()
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "a.txt"
            f.write_text("x")
            out = str(Path(t) / "a.mmr")
            lic = Path(t) / "LICENSE"
            lic.write_text("Be nice.")
            mmrlib.pack(mmrlib.Meta.from_dict({"name": "A", "version": "1"}), [(str(f), "a.txt")], out, str(lic))
            w = SetupWizard(out, mmrlib.Package(out), None)
            w.show()
            self.assertEqual(len(w.pageIds()), 6)      # welcome, license, location, options, installing, finished


if __name__ == "__main__":
    unittest.main()

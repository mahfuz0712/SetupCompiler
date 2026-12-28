"""Setup wizard for .mmr packages (Windows-style: Welcome > License > Location > Options > Installing > Finished)
plus an "Installed apps" tab with Uninstall. Work runs in a separate `mmr --machine` process (through pkexec for
all-users installs), so the window never freezes and a crash cannot leave the UI hanging."""
from __future__ import annotations

import os
import shutil
import sys

from PyQt5.QtCore import QProcess, Qt
from PyQt5.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                             QLineEdit, QMessageBox, QProgressBar, QPushButton, QRadioButton, QTableWidget,
                             QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout, QWidget, QWizard, QWizardPage)

from . import __version__, mmrlib, theme
from .mmrlib import MmrError, NeedPassword


def mmr_command() -> list:
    exe = shutil.which("mmr")
    return [exe] if exe else [sys.executable, "-m", "mmr.cli"]


class Job:
    """Runs `mmr --machine ...` (optionally elevated) and reports progress. Parses PROGRESS / ERROR lines."""

    def __init__(self, parent, args, elevated, on_progress, on_done, stdin_text=None):
        self.p = QProcess(parent)
        self.err = []
        self.buf = ""
        cmd = (["pkexec"] if elevated and os.geteuid() != 0 else []) + mmr_command() + ["--machine"] + args
        self.p.setProgram(cmd[0])
        self.p.setArguments(cmd[1:])
        self.p.readyReadStandardOutput.connect(lambda: self._out(on_progress))
        self.p.readyReadStandardError.connect(lambda: self.err.append(bytes(self.p.readAllStandardError()).decode("utf-8", "replace")))
        self.p.finished.connect(lambda code, _st: on_done(code, self._message(code)))
        self.p.errorOccurred.connect(lambda e: on_done(-1, "Could not start the installer helper.") if e == QProcess.FailedToStart else None)
        self.p.start()
        if stdin_text is not None:
            self.p.write((stdin_text + "\n").encode())
            self.p.closeWriteChannel()

    def _out(self, cb):
        self.buf += bytes(self.p.readAllStandardOutput()).decode("utf-8", "replace")
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            if line.startswith("PROGRESS "):
                _, pct, *msg = line.split(" ", 2)
                try:
                    cb(int(pct), msg[0] if msg else "")
                except ValueError:
                    pass

    def _message(self, code):
        if code == 0:
            return ""
        text = "".join(self.err).strip()
        if code in (126, 127) and not text:
            return "Authorization was cancelled or denied."
        return text.removeprefix("ERROR ").strip() or f"The installer stopped with code {code}."

    def cancel(self):
        self.p.terminate()


class Welcome(QWizardPage):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.setTitle("Setup")
        lay = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.desc = QLabel()
        self.desc.setObjectName("dim")
        self.desc.setWordWrap(True)
        lay.addWidget(self.desc)
        lay.addStretch()

    def initializePage(self):
        m = self.w.pkg.meta
        self.setSubTitle(f"Welcome to the {m.name} setup wizard")
        self.info.setText(f"<b>{m.name}</b> {m.version}<br>{('by ' + m.author) if m.author else ''}")
        deps = f"<br><br>Needs these packages: {' '.join(m.depends)}" if m.depends else ""
        self.desc.setText(m.description.replace("\n", "<br>") + deps + f"<br><br>{len(self.w.pkg.files)} files, "
                          f"{self.w.pkg.total_size / 1048576:.1f} MB")


class License(QWizardPage):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.setTitle("License Agreement")
        self.setSubTitle("Please read the license before installing.")
        lay = QVBoxLayout(self)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        lay.addWidget(self.text)
        self.accept = QCheckBox("I accept the terms of the license agreement")
        self.accept.stateChanged.connect(self.completeChanged)
        lay.addWidget(self.accept)

    def initializePage(self):
        self.text.setPlainText(self.w.pkg.license)

    def isComplete(self):
        return self.accept.isChecked()


class Location(QWizardPage):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.setTitle("Install Location")
        self.setSubTitle("Choose who can use the app and where it is installed.")
        lay = QVBoxLayout(self)
        self.all_users = QRadioButton("For all users (asks for the administrator password)")
        self.me = QRadioButton("Only for me")
        (self.all_users if os.geteuid() == 0 else self.me).setChecked(True)
        lay.addWidget(self.all_users)
        lay.addWidget(self.me)
        row = QHBoxLayout()
        self.path = QLineEdit()
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.browse)
        row.addWidget(self.path)
        row.addWidget(browse)
        lay.addWidget(QLabel("Folder:"))
        lay.addLayout(row)
        self.warn = QLabel()
        self.warn.setWordWrap(True)
        lay.addWidget(self.warn)
        lay.addStretch()
        for r in (self.all_users, self.me):
            r.toggled.connect(self.update_default)
        self.path.textChanged.connect(self.completeChanged)

    def update_default(self):
        self.path.setText(str(self.default_dir()))

    def default_dir(self):
        sp = mmrlib.scope_paths(self.all_users.isChecked())
        m = self.w.pkg.meta
        if self.all_users.isChecked() and m.default_path.startswith("/") and m.default_path.rstrip("/") not in ("/usr/bin", "/usr/local/bin"):
            return m.default_path
        return sp["opt"] / m.id

    def initializePage(self):
        self.update_default()

    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Select Install Directory", self.path.text() or "/")
        if d:
            self.path.setText(os.path.join(d, self.w.pkg.meta.id) if os.listdir(d) else d)

    def isComplete(self):
        p = self.path.text().strip()
        ok = p.startswith("/") and p.rstrip("/") not in mmrlib.PROTECTED_DIRS
        self.warn.setText("" if ok else "Choose a subfolder, not a system folder.")
        return ok


class Options(QWizardPage):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.setTitle("Options")
        self.setSubTitle("Review the settings and start the installation.")
        lay = QVBoxLayout(self)
        self.shortcut = QCheckBox("Add to the application menu")
        self.shortcut.setChecked(True)
        lay.addWidget(self.shortcut)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        lay.addStretch()

    def initializePage(self):
        loc = self.w.loc
        self.shortcut.setEnabled(bool(self.w.pkg.meta.exec))
        self.summary.setText(f"<br>Install <b>{self.w.pkg.meta.name}</b> to:<br>{loc.path.text()}<br>"
                             f"for {'all users' if loc.all_users.isChecked() else 'you only'}.<br><br>Click Install to begin.")


class Installing(QWizardPage):
    def __init__(self, w):
        super().__init__()
        self.w = w
        self.done = False
        self.ok = False
        self.setTitle("Installing")
        self.setSubTitle("Please wait while the app is installed.")
        lay = QVBoxLayout(self)
        self.status = QLabel("Starting...")
        self.bar = QProgressBar()
        lay.addWidget(self.status)
        lay.addWidget(self.bar)
        lay.addStretch()
        self.setCommitPage(True)

    def initializePage(self):
        self.done = False
        loc = self.w.loc
        args = ["install", self.w.path, "--dir", loc.path.text().strip(), "--system" if loc.all_users.isChecked() else "--user"]
        if not self.w.opt.shortcut.isChecked():
            args.append("--no-shortcut")
        if self.w.password is not None:
            args.append("--password-stdin")
        self.job = Job(self, args, loc.all_users.isChecked(), self.progress, self.finished_job, self.w.password)
        self.w.button(QWizard.CancelButton).setEnabled(True)

    def progress(self, pct, msg):
        self.bar.setValue(pct)
        self.status.setText(msg)

    def finished_job(self, code, message):
        self.done, self.ok = True, code == 0
        self.w.result = message
        self.bar.setValue(100 if self.ok else self.bar.value())
        self.completeChanged.emit()
        self.w.next()

    def isComplete(self):
        return self.done

    def cleanupPage(self):
        pass


class Finished(QWizardPage):
    def __init__(self, w):
        super().__init__()
        self.w = w
        lay = QVBoxLayout(self)
        self.msg = QLabel()
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        self.run = QCheckBox("Launch the app now")
        lay.addWidget(self.run)
        lay.addStretch()
        self.setFinalPage(True)

    def initializePage(self):
        if self.w.inst.ok:
            self.setTitle("Setup finished")
            self.msg.setText(f"<b>{self.w.pkg.meta.name}</b> was installed.")
            self.run.setVisible(bool(self.w.pkg.meta.exec))
        else:
            self.setTitle("Setup failed")
            self.msg.setText("The app was not installed.<br><br>" + self.w.result.replace("\n", "<br>"))
            self.run.setVisible(False)
        self.w.setButtonLayout([QWizard.Stretch, QWizard.FinishButton])


class SetupWizard(QWizard):
    def __init__(self, path, pkg, password):
        super().__init__()
        self.path, self.pkg, self.password, self.result = path, pkg, password, ""
        self.setWindowTitle(f"{pkg.meta.name} Setup")
        self.setWizardStyle(QWizard.ClassicStyle)
        self.setOption(QWizard.NoBackButtonOnStartPage)
        self.setMinimumSize(640, 480)
        self.addPage(Welcome(self))
        if pkg.license:
            self.addPage(License(self))
        self.loc, self.opt, self.inst, self.fin = Location(self), Options(self), Installing(self), Finished(self)
        for p in (self.loc, self.opt, self.inst, self.fin):
            self.addPage(p)
        self.setButtonText(QWizard.CommitButton, "Install")
        self.finished.connect(self._launch)

    def _launch(self):
        if self.inst.ok and self.fin.run.isChecked() and self.pkg.meta.exec:
            exe = os.path.join(self.loc.path.text().strip(), self.pkg.meta.exec)
            QProcess.startDetached(exe, [])

    def reject(self):
        if getattr(self.inst, "job", None) and not self.inst.done:
            if QMessageBox.question(self, "Cancel", "Stop the installation? Files copied so far are removed.") != QMessageBox.Yes:
                return
            self.inst.job.cancel()
        super().reject()


class Manager(QWidget):
    """Installed apps (like Add/Remove Programs)."""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Version", "For", "Location"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().hide()
        lay.addWidget(self.table)
        row = QHBoxLayout()
        self.rm = QPushButton("Uninstall")
        self.rm.clicked.connect(self.uninstall)
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.reload)
        row.addStretch()
        row.addWidget(refresh)
        row.addWidget(self.rm)
        lay.addLayout(row)
        self.items = []
        self.reload()

    def reload(self):
        self.items = mmrlib.installed()
        self.table.setRowCount(len(self.items))
        for r, e in enumerate(self.items):
            for c, v in enumerate((e["name"], e["version"], "All users" if e["system"] else "Me", e["install_dir"])):
                self.table.setItem(r, c, QTableWidgetItem(v))
        self.rm.setEnabled(bool(self.items))

    def uninstall(self):
        r = self.table.currentRow()
        if r < 0:
            return
        e = self.items[r]
        if QMessageBox.question(self, "Uninstall", f"Remove {e['name']} and its files?") != QMessageBox.Yes:
            return
        self.rm.setEnabled(False)
        self.job = Job(self, ["remove", e["id"], "--system" if e["system"] else "--user"], e["system"], lambda p, m: None, self.done)

    def done(self, code, msg):
        if code != 0:
            QMessageBox.warning(self, "Uninstall", msg)
        self.reload()


class Home(QWidget):
    def __init__(self, open_cb):
        super().__init__()
        self.setWindowTitle("MMR Setup")
        self.resize(760, 520)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        first = QWidget()
        fl = QVBoxLayout(first)
        fl.addWidget(QLabel("Install an app from an .mmr package."))
        b = QPushButton("Open .mmr package...")
        b.clicked.connect(open_cb)
        fl.addWidget(b)
        fl.addStretch()
        tabs.addTab(first, "Install")
        self.mgr = Manager()
        tabs.addTab(self.mgr, "Installed apps")
        lay.addWidget(tabs)
        v = QLabel(f"mmr {__version__}")
        v.setObjectName("dim")
        lay.addWidget(v)


def open_package(parent, path):
    password = None
    while True:
        try:
            return mmrlib.Package(path, password), password
        except NeedPassword:
            password, ok = QInputDialog.getText(parent, "Password", "This package is password protected.\nPassword:", QLineEdit.Password)
            if not ok:
                return None, None
        except MmrError as e:
            QMessageBox.critical(parent, "Cannot open package", str(e))
            return None, None


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    app = QApplication.instance() or QApplication(["mmr-setup"])
    theme.apply(app)
    state = {}

    def run_wizard(path):
        pkg, pw = open_package(None, path)
        if pkg:
            w = SetupWizard(path, pkg, pw)
            w.exec_()
            if "home" in state:
                state["home"].mgr.reload()

    def choose():
        f, _ = QFileDialog.getOpenFileName(None, "Open MMR package", "", "MMR packages (*.mmr)")
        if f:
            run_wizard(f)

    if argv and os.path.isfile(argv[0]):
        run_wizard(argv[0])
        return 0
    state["home"] = Home(choose)
    state["home"].show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())

"""MMR Setup Compiler: choose the app folder, set name/version/exec/icon, compile to .mmr (in a worker thread)."""
from __future__ import annotations

import json
import os
import sys

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QMessageBox, QProgressBar, QPushButton, QTextEdit, QVBoxLayout, QWidget, QComboBox)

from . import __version__, mmrlib, theme
from .cli import load_project
from .mmrlib import MmrError


class PackThread(QThread):
    progress = pyqtSignal(int, str)
    done = pyqtSignal(str)          # error text, "" on success

    def __init__(self, meta, files, out, lic, pw):
        super().__init__()
        self.args = (meta, files, out, lic, pw)

    def run(self):
        meta, files, out, lic, pw = self.args
        try:
            mmrlib.pack(meta, files, out, lic, pw, lambda p, m: self.progress.emit(p, m))
            self.done.emit("")
        except (MmrError, OSError) as e:
            self.done.emit(str(e))


class Compiler(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MMR Setup Compiler")
        self.resize(720, 760)
        self.root = ""
        self.files = []                    # (absolute source, relative path)
        self.license_file = None

        self.name = QLineEdit()
        self.version = QLineEdit("1.0.0")
        self.author = QLineEdit()
        self.desc = QTextEdit()
        self.desc.setFixedHeight(70)
        self.exec_box = QComboBox()
        self.icon_box = QComboBox()
        self.cats = QLineEdit("Utility;")
        self.depends = QLineEdit()
        self.depends.setPlaceholderText("Debian packages, space separated (e.g. libqt5widgets5)")
        self.path = QLineEdit()
        self.path.setPlaceholderText("Optional, absolute. Default: /opt/<app name>")
        self.terminal = QCheckBox("Run in a terminal")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("Optional: protect the package with a password")

        form = QFormLayout()
        for label, w in (("App name", self.name), ("Version", self.version), ("Author", self.author), ("Description", self.desc),
                         ("Program to start", self.exec_box), ("Icon", self.icon_box), ("Menu category", self.cats),
                         ("Needs packages", self.depends), ("Install folder", self.path), ("", self.terminal), ("Password", self.password)):
            form.addRow(label, w)

        self.list = QListWidget()
        self.root_label = QLabel("No folder selected")
        self.root_label.setObjectName("dim")

        b_folder = QPushButton("Choose app folder...")
        b_files = QPushButton("Add files...")
        b_remove = QPushButton("Remove selected")
        b_license = QPushButton("License file...")
        b_save = QPushButton("Save project")
        b_load = QPushButton("Open project")
        self.build = QPushButton("Compile to .mmr")
        self.build.setDefault(True)
        self.bar = QProgressBar()
        self.status = QLabel("")
        self.status.setObjectName("dim")

        b_folder.clicked.connect(self.choose_folder)
        b_files.clicked.connect(self.add_files)
        b_remove.clicked.connect(self.remove_selected)
        b_license.clicked.connect(self.choose_license)
        b_save.clicked.connect(self.save_project)
        b_load.clicked.connect(self.open_project)
        self.build.clicked.connect(self.compile)

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.root_label)
        lay.addWidget(self.list, 1)
        r1 = QHBoxLayout()
        for b in (b_folder, b_files, b_remove):
            r1.addWidget(b)
        lay.addLayout(r1)
        r2 = QHBoxLayout()
        for b in (b_license, b_save, b_load):
            r2.addWidget(b)
        lay.addLayout(r2)
        lay.addWidget(self.build)
        lay.addWidget(self.bar)
        lay.addWidget(self.status)

    # ---- file list
    def _refresh_list(self):
        self.list.clear()
        for _, rel in self.files:
            self.list.addItem(rel)
        cur_e, cur_i = self.exec_box.currentText(), self.icon_box.currentText()
        rels = [r for _, r in self.files]
        self.exec_box.clear()
        self.exec_box.addItem("")
        self.exec_box.addItems(rels)
        self.icon_box.clear()
        self.icon_box.addItem("")
        self.icon_box.addItems([r for r in rels if r.lower().endswith((".png", ".svg", ".ico", ".xpm"))])
        self.exec_box.setCurrentText(cur_e)
        self.icon_box.setCurrentText(cur_i)

    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select the app folder")
        if d:
            self.root = d
            self.files = mmrlib.collect_folder(d)
            self.root_label.setText(f"Folder: {d}  ({len(self.files)} files)")
            if not self.name.text():
                self.name.setText(os.path.basename(d))
            self._refresh_list()

    def add_files(self):
        fs, _ = QFileDialog.getOpenFileNames(self, "Select files")
        have = {s for s, _ in self.files}
        for f in fs:
            if f not in have and not os.path.islink(f):
                self.files.append((f, os.path.basename(f)))
        self._refresh_list()

    def remove_selected(self):
        rels = {i.text() for i in self.list.selectedItems()}
        self.files = [(s, r) for s, r in self.files if r not in rels]
        self._refresh_list()

    def choose_license(self):
        f, _ = QFileDialog.getOpenFileName(self, "Select the license text file")
        if f:
            self.license_file = f
            QMessageBox.information(self, "License", f"License file: {f}")

    # ---- project files
    def _meta(self):
        return mmrlib.Meta.from_dict({"name": self.name.text(), "version": self.version.text().strip(), "author": self.author.text().strip(),
                                      "description": self.desc.toPlainText().strip(), "default_path": self.path.text().strip(),
                                      "exec": self.exec_box.currentText(), "icon": self.icon_box.currentText(),
                                      "categories": self.cats.text().strip() or "Utility;", "terminal": self.terminal.isChecked(),
                                      "depends": self.depends.text().split()})

    def save_project(self):
        f, _ = QFileDialog.getSaveFileName(self, "Save project", f"{self.name.text() or 'project'}.mrsc", "MRSC project (*.mrsc)")
        if not f:
            return
        try:
            d = self._meta().to_dict()
        except MmrError as e:
            QMessageBox.warning(self, "Project", str(e))
            return
        d.update({"root": self.root, "files": [s for s, _ in self.files], "license": self.license_file})
        with open(f, "w") as fh:
            json.dump(d, fh, indent=2)
        self.status.setText(f"Saved {f}")

    def open_project(self):
        f, _ = QFileDialog.getOpenFileName(self, "Open project", "", "MRSC project (*.mrsc)")
        if not f:
            return
        try:
            meta, files, lic = load_project(f)
        except (OSError, ValueError, KeyError, MmrError) as e:
            QMessageBox.warning(self, "Project", f"Cannot open the project: {e}")
            return
        self.name.setText(meta.name)
        self.version.setText(meta.version)
        self.author.setText(meta.author)
        self.desc.setPlainText(meta.description)
        self.path.setText(meta.default_path)
        self.cats.setText(meta.categories)
        self.depends.setText(" ".join(meta.depends))
        self.terminal.setChecked(meta.terminal)
        self.files, self.license_file = [(s, r) for s, r in files if os.path.isfile(s)], lic
        self.root_label.setText(f"{len(self.files)} files from the project")
        self._refresh_list()
        self.exec_box.setCurrentText(meta.exec)
        self.icon_box.setCurrentText(meta.icon)
        missing = len(files) - len(self.files)
        self.status.setText(f"Opened {f}" + (f" ({missing} files are missing)" if missing else ""))

    # ---- compile
    def compile(self):
        try:
            meta = self._meta()
        except MmrError as e:
            QMessageBox.warning(self, "Compile", str(e))
            return
        if not self.files:
            QMessageBox.warning(self, "Compile", "Choose the app folder or add files first.")
            return
        out, _ = QFileDialog.getSaveFileName(self, "Save package", f"{meta.id}-{meta.version}.mmr", "MMR packages (*.mmr)")
        if not out:
            return
        self.build.setEnabled(False)
        self.t = PackThread(meta, self.files, out, self.license_file, self.password.text() or None)
        self.t.progress.connect(lambda p, m: (self.bar.setValue(p), self.status.setText(m)))
        self.t.done.connect(lambda err: self._finished(err, out))
        self.t.start()

    def _finished(self, err, out):
        self.build.setEnabled(True)
        if err:
            QMessageBox.critical(self, "Compile failed", err)
        else:
            self.bar.setValue(100)
            QMessageBox.information(self, "Done", f"Package created:\n{out}")


def main(argv=None) -> int:
    app = QApplication.instance() or QApplication(["mmr-compiler"])
    theme.apply(app)
    w = Compiler()
    w.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())

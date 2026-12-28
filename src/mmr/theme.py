"""MUX look for the Qt (PyQt5) windows: black, neon accent, flat. The accent follows mux.conf [appearance] accent=."""
import os
import re
from pathlib import Path


def accent() -> str:
    conf = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "mux/mux.conf"
    try:
        m = re.search(r"^\[appearance\][^\[]*?^accent=(#[0-9a-fA-F]{6})", conf.read_text(), re.M | re.S)
        if m:
            return m.group(1)
    except OSError:
        pass
    return "#00d9f5"


def stylesheet() -> str:
    a = accent()
    return f"""
* {{ font-family: "Roboto", "DejaVu Sans", sans-serif; font-size: 14px; color: {a}; }}
QWidget, QDialog, QWizard, QWizardPage, QMainWindow {{ background: #000000; }}
QLabel {{ background: transparent; }}
QLabel#dim {{ color: #8a9a9d; }}
QPushButton {{ background: #04080a; border: 1px solid {a}; padding: 7px 18px; min-width: 70px; }}
QPushButton:hover {{ background: #07242b; }}
QPushButton:pressed {{ background: #0b3a45; }}
QPushButton:disabled {{ color: #3d5256; border-color: #1c2d31; }}
QLineEdit, QTextEdit, QPlainTextEdit, QListWidget, QTableWidget, QComboBox {{
    background: #03090b; border: 1px solid #0e5360; selection-background-color: #0b3a45; selection-color: {a}; padding: 4px; }}
QLineEdit:focus, QTextEdit:focus {{ border-color: {a}; }}
QListWidget::item:selected, QTableWidget::item:selected {{ background: #0b3a45; }}
QHeaderView::section {{ background: #04080a; border: 1px solid #0e5360; padding: 4px; }}
QProgressBar {{ border: 1px solid {a}; background: #000; text-align: center; height: 18px; }}
QProgressBar::chunk {{ background: {a}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {a}; background: #000; }}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background: {a}; }}
QTabWidget::pane {{ border: 1px solid #0e5360; }}
QTabBar::tab {{ background: #04080a; border: 1px solid #0e5360; padding: 7px 16px; }}
QTabBar::tab:selected {{ border-color: {a}; background: #07242b; }}
QScrollBar:vertical {{ background: #000; width: 10px; }}
QScrollBar::handle:vertical {{ background: #0e5360; min-height: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QMessageBox, QInputDialog, QFileDialog {{ background: #000; }}
"""


def apply(app) -> None:
    app.setStyle("Fusion")
    app.setStyleSheet(stylesheet())

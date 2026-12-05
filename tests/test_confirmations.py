"""Tests for confirmation dialogs and default-No safety."""

from __future__ import annotations

import ast
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from deckinstall.ui_cards import ask_yes_no


def test_no_qmessagebox_question_without_default_button() -> None:
    """Every QMessageBox.question() in src/ must explicitly pass defaultButton (or use ask_yes_no)."""
    src_root = Path(__file__).resolve().parents[1] / "src"
    offenders: list[str] = []

    for py_file in sorted(src_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "question"
                and isinstance(func.value, ast.Name)
                and func.value.id == "QMessageBox"
            ):
                has_kw = any(kw.arg == "defaultButton" for kw in node.keywords)
                if len(node.args) < 5 and not has_kw:
                    rel = py_file.relative_to(src_root.parent)
                    offenders.append(f"{rel}:{node.lineno}")

    assert not offenders, f"QMessageBox.question without defaultButton: {offenders}"


def test_ask_yes_no_enter_returns_false() -> None:
    """Pressing Enter on ask_yes_no must choose No and return False."""
    app = QApplication.instance() or QApplication([])
    assert app is not None

    seen_default: list[QMessageBox.StandardButton] = []

    def _press_enter() -> None:
        widget = QApplication.activeModalWidget()
        if isinstance(widget, QMessageBox):
            default_btn = widget.defaultButton()
            if default_btn is not None:
                seen_default.append(widget.standardButton(default_btn))
            QTest.keyClick(widget, Qt.Key.Key_Return)
        else:
            QTimer.singleShot(20, _press_enter)

    QTimer.singleShot(30, _press_enter)
    result = ask_yes_no(None, "Proceed with destructive action?")
    assert result is False
    assert seen_default == [QMessageBox.StandardButton.No]

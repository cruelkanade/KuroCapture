"""User-directed export through Qt's explicitly owned save dialog."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox

from ..i18n import tr
from ..identity import APP_NAME
from ..services.output import default_directory, suggest_name
from ..services.storage import available_directory
from ..preferences import Preferences
from .theme import style_widget


def _exec_dialog(dialog, parent):
    """Track the active output dialog even when the editor window is unmapped."""
    parent._destination_dialog = dialog
    try:
        if dialog.parentWidget() is None:
            dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
            dialog.adjustSize()
            dialog.move(parent.screen().availableGeometry().center() - dialog.rect().center())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog.exec()
    finally:
        parent._destination_dialog = None


def dismiss_destination(parent):
    if dialog := getattr(parent, "_destination_dialog", None):
        dialog.reject()


def choose_destination(parent):
    owner = parent.window() if parent.window().isVisible() else None
    dialog = QFileDialog(owner, tr("保存截图"))
    style_widget(dialog)
    dialog.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
    dialog.setOption(QFileDialog.Option.DontConfirmOverwrite)
    dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
    dialog.setNameFilters([tr("PNG（无损） (*.png)"), tr("JPEG（有损） (*.jpg *.jpeg)")])
    preferences = getattr(parent, "preferences", Preferences())
    root = getattr(parent, "save_folder", None) or default_directory(preferences)
    if preferences.save_directory:
        try:
            available_directory(root)
        except OSError as error:
            warning = QMessageBox(QMessageBox.Icon.Warning, tr("截图目录不可用"), tr("{v0}\n选择其他目录？", v0=error),
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, owner)
            warning.setDefaultButton(QMessageBox.StandardButton.No)
            warning.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
            style_widget(warning)
            answer = _exec_dialog(warning, parent)
            warning.deleteLater()
            if answer != QMessageBox.StandardButton.Yes:
                dialog.deleteLater()
                return None
            root = Path.home()
    if root.is_dir():
        dialog.setDirectory(str(root))
    elif root.parent.is_dir():
        dialog.setDirectory(str(root.parent))
    suffix = preferences.save_format
    dialog.setDefaultSuffix(suffix)
    dialog.selectNameFilter(dialog.nameFilters()[int(suffix == "jpg")])
    name = APP_NAME if preferences.name_rule == "short" else suggest_name()
    dialog.selectFile(f"{name}.{suffix}")

    def change_filter(value):
        jpg = value.startswith("JPEG")
        name = Path(dialog.selectedFiles()[0]).stem if dialog.selectedFiles() else suggest_name()
        dialog.setDefaultSuffix("jpg" if jpg else "png")
        dialog.selectFile(name + (".jpg" if jpg else ".png"))

    dialog.filterSelected.connect(change_filter)
    result = _exec_dialog(dialog, parent)
    files = dialog.selectedFiles() if result == QDialog.DialogCode.Accepted else []
    dialog.deleteLater()
    return Path(files[0]) if files else None

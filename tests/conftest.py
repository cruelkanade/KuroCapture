import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qt_app():
    app = QApplication.instance()
    if app is None:
        app = QApplication(["kurocapture-tests", "-platform", "offscreen"])
    elif not isinstance(app, QApplication):
        pytest.fail("Qt widget tests require QApplication. Use qt_app to create the shared instance.",
                    pytrace=False)
    app.setQuitOnLastWindowClosed(False)
    return app

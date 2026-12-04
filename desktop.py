"""Qt desktop shell for the local editor."""
from argparse import ArgumentParser
import os
from pathlib import Path
from subprocess import Popen
import sys
from threading import Thread

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView

from app import make_server
from release_manifest import APP_VERSION


def open_profile(path):
    command = [sys.executable]
    if not getattr(sys, 'frozen', False):
        command.append(str(Path(__file__).resolve()))
    command.extend(['--data', str(path)])
    Popen(command, env={**os.environ, 'PYINSTALLER_RESET_ENVIRONMENT': '1'})

class LocalPage(QWebEnginePage):
    def __init__(self, profile, view, origin):
        super().__init__(profile, view)
        self.origin = origin

    def acceptNavigationRequest(self, url, kind, main_frame):
        if main_frame and not url.toString().startswith(self.origin):
            if kind == QWebEnginePage.NavigationType.NavigationTypeLinkClicked and url.scheme() in {'http', 'https'}:
                QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, kind, main_frame)

    def createWindow(self, kind):
        page = QWebEnginePage(self.profile(), self)

        def open_in_browser(url):
            if url.scheme() in {'http', 'https'}:
                QDesktopServices.openUrl(url)
                page.deleteLater()

        page.urlChanged.connect(open_in_browser)
        return page

def run(argv=None):
    default = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'SEOHubStudio'
    parser = ArgumentParser(description='SEO Hub Studio')
    parser.add_argument('--data', type=Path, default=default)
    options = parser.parse_args(argv)
    app = QApplication([])
    app.setApplicationName('SEO Hub Studio')
    app.setApplicationVersion(APP_VERSION)
    try:
        server = make_server(options.data, open_profile=open_profile)
    except (OSError, RuntimeError) as exc:
        QMessageBox.critical(None, 'SEO Hub Studio', str(exc))
        return 1
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    origin = f'http://127.0.0.1:{server.server_port}/'
    view = QWebEngineView()
    view.setWindowTitle('SEO Hub Studio')
    profile = QWebEngineProfile(app)
    page = LocalPage(profile, view, origin)
    view.setPage(page)

    def download(request):
        filename, _ = QFileDialog.getSaveFileName(view, 'Сохранить файл', request.suggestedFileName())
        if not filename:
            request.cancel()
            return
        path = Path(filename)
        request.setDownloadDirectory(str(path.parent))
        request.setDownloadFileName(path.name)
        request.accept()

    profile.downloadRequested.connect(download)
    view.load(QUrl(origin))
    view.resize(1450, 840)
    view.show()
    try:
        return app.exec()
    finally:
        view.deleteLater()
        server.shutdown()
        server.server_close()

if __name__ == '__main__':
    raise SystemExit(run())

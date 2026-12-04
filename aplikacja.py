#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Skryba — okno programu na pulpicie.

Uruchamia wewnętrzny serwer programu (tylko na tym komputerze, adres 127.0.0.1, wolny port) i pokazuje go
we własnym oknie, bez przeglądarki i bez terminala. Pliki wynikowe (PDF, tekst) otwierają się w programach
systemowych. Zamknięcie okna kończy cały program — w tle nic nie zostaje.

    python3 aplikacja.py                 otwiera okno programu (drugie uruchomienie pokazuje już otwarte okno)
    python3 aplikacja.py --zainstaluj    dodaje Skrybę do menu programów (z ikoną)
    python3 aplikacja.py --odinstaluj    usuwa Skrybę z menu programów (projekty i narzędzia zostają)
"""
from __future__ import annotations

import argparse
import importlib.abc
import importlib.util
import os
import shutil
import signal
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import unquote, urlparse

TU = Path(__file__).resolve().parent
APLIKACJE = Path.home() / ".local" / "share" / "applications"
IKONY = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
SKROT = APLIKACJE / "skryba.desktop"
IKONA = IKONY / "skryba.svg"
GNIAZDO = f"skryba-{os.getuid()}"                  # nazwa kanału, po którym drugie uruchomienie znajduje pierwsze


class PyQt6ZlaNazwa(importlib.abc.MetaPathFinder):
    """Pakiet python3-pyqt6 6.12 z KDE neon (grudzień 2026) ma moduły nazwane „QtCore.cpython-312-abi3-….so”,
    których Python nie rozpoznaje („No module named 'PyQt6.QtCore'”). Ten szukacz wskazuje je wprost. Działa
    tylko wtedy, gdy zwykły import zawiedzie, więc po naprawie pakietu niczego nie zmienia."""

    def find_spec(self, name, path, target=None):
        if name.startswith("PyQt6.") and path:
            for kat in path:
                pliki = sorted(Path(kat).glob(name.rsplit(".", 1)[1] + ".cpython-*-abi3-*.so"))
                if pliki:
                    return importlib.util.spec_from_file_location(name, pliki[0])
        return None


sys.meta_path.append(PyQt6ZlaNazwa())


def odswiez_menu() -> None:
    for polecenie in (["update-desktop-database", str(APLIKACJE)], ["kbuildsycoca6"], ["kbuildsycoca5"]):
        if shutil.which(polecenie[0]):
            subprocess.run(polecenie, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if polecenie[0].startswith("kbuildsycoca"):
                break


def zainstaluj() -> str:
    """Skrót w menu programów (~/.local/share/applications) i ikona w motywie ikon użytkownika."""
    APLIKACJE.mkdir(parents=True, exist_ok=True)
    IKONY.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TU / "ikona.svg", IKONA)
    SKROT.write_text("[Desktop Entry]\nType=Application\nName=Skryba\nGenericName=Skan na tekst\n"
                     "Comment=Zamienia skany książek i dokumentów na prawdziwy tekst\n"
                     f"Exec={sys.executable} {TU / 'aplikacja.py'}\nIcon=skryba\nTerminal=false\n"
                     "Categories=Office;Scanning;OCR;\nStartupWMClass=skryba\nKeywords=OCR;skan;PDF;książka;\n"
                     "Actions=odinstaluj;\n\n[Desktop Action odinstaluj]\nName=Odinstaluj Skrybę\n"
                     f"Exec={sys.executable} {TU / 'aplikacja.py'} --odinstaluj\n", encoding="utf-8")
    odswiez_menu()
    return f"Skryba jest w menu programów ({SKROT})."


def odinstaluj() -> str:
    """Usuwa skrót i ikonę. Projekty i pobrane narzędzia zostają (mogą zawierać pracę użytkownika)."""
    for p in (SKROT, IKONA):
        p.unlink(missing_ok=True)
    odswiez_menu()
    sys.path.insert(0, str(TU))
    import skryba
    return ("Skryba została usunięta z menu programów.\n\n"
            f"Projekty zostały w: {skryba.KORZEN / 'praca'}\n"
            f"Pobrane narzędzia (ok. 10 GB) zostały w: {skryba.KORZEN / 'narzedzia'}\n"
            f"Kod programu: {TU}\n\n"
            "Jeśli nie są już potrzebne, można te foldery usunąć zwykłym menedżerem plików.\n"
            "Ponowna instalacja: python3 aplikacja.py --zainstaluj")


def komunikat(tekst: str, pytanie: bool = False) -> bool:
    """Komunikat w oknie, gdy program uruchomiono z menu; w terminalu — zwykły tekst."""
    if sys.stdin is not None and sys.stdin.isatty():
        print(tekst)
        return input("Kontynuować? [t/N] ").strip().lower() in ("t", "tak") if pytanie else True
    from PyQt6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication(sys.argv)
    if pytanie:
        return QMessageBox.question(None, "Skryba", tekst) == QMessageBox.StandardButton.Yes
    QMessageBox.information(None, "Skryba", tekst)
    return True


def zakoncz_zadanie(gui) -> None:
    """Przerywa trwający krok (SIGINT pozwala mu zamknąć serwer modelu) i czeka na jego koniec."""
    proc = gui.ZADANIE.proc
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGINT)
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zainstaluj", action="store_true", help="dodaj Skrybę do menu programów i zakończ")
    ap.add_argument("--odinstaluj", action="store_true", help="usuń Skrybę z menu programów i zakończ")
    args = ap.parse_args()
    if args.zainstaluj:
        print(zainstaluj())
        return
    if args.odinstaluj:
        if komunikat("Usunąć Skrybę z menu programów? Projekty i pobrane narzędzia zostaną na dysku.", pytanie=True):
            komunikat(odinstaluj())
        return

    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QDesktopServices, QIcon
    from PyQt6.QtNetwork import QLocalServer, QLocalSocket
    from PyQt6.QtWebEngineCore import QWebEnginePage
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    from PyQt6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox

    app = QApplication(sys.argv)
    app.setApplicationName("Skryba")
    app.setDesktopFileName("skryba")
    app.setWindowIcon(QIcon(str(TU / "ikona.svg")))

    # Jedno okno programu: jeżeli Skryba już działa, drugie uruchomienie tylko ją pokazuje. Pierwsza musi
    # odpowiedzieć — kanał po programie, który się zawiesił albo zakończył awaryjnie, jest usuwany.
    gniazdo = QLocalSocket()
    gniazdo.connectToServer(GNIAZDO)
    if gniazdo.waitForConnected(500):
        gniazdo.write(b"pokaz\n")
        gniazdo.flush()
        if gniazdo.waitForReadyRead(1500) and gniazdo.readAll().data().startswith(b"ok"):
            return
    gniazdo.abort()
    QLocalServer.removeServer(GNIAZDO)
    kanal = QLocalServer()
    kanal.listen(GNIAZDO)

    sys.path.insert(0, str(TU))
    import gui                                                    # serwer programu (strony, zadania w tle)
    from http.server import ThreadingHTTPServer
    gui.PRACA.mkdir(parents=True, exist_ok=True)
    serwer = ThreadingHTTPServer(("127.0.0.1", 0), gui.Obsluga)    # wolny port — nie koliduje z niczym
    threading.Thread(target=serwer.serve_forever, daemon=True).start()
    adres = f"http://127.0.0.1:{serwer.server_address[1]}/"

    def otworz_na_zewnatrz(url: QUrl) -> None:
        """Plik wynikowy otwiera się w programie systemowym (PDF w przeglądarce PDF itd.), reszta w przeglądarce."""
        sciezka = urlparse(url.toString()).path
        if sciezka.startswith("/plik/"):
            czesci = [unquote(c) for c in sciezka[len("/plik/"):].split("/")]
            plik = (gui.PRACA / Path(*czesci)).resolve()
            if plik.is_file() and gui.PRACA.resolve() in plik.parents:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(plik)))
                return
        QDesktopServices.openUrl(url)

    class Strona(QWebEnginePage):
        def createWindow(self, typ):                              # link „w nowej karcie” → program systemowy
            tymczasowa = QWebEnginePage(self)
            tymczasowa.urlChanged.connect(lambda u: (otworz_na_zewnatrz(u), tymczasowa.deleteLater()))
            return tymczasowa

        def chooseFiles(self, tryb, stare, typy):               # wybór pliku: zwykłe okno dialogowe systemu (KDE)
            pliki, _ = QFileDialog.getOpenFileNames(self.parent(), "Wybierz plik PDF ze skanem", str(Path.home()),
                                                    "Pliki PDF (*.pdf *.PDF);;Wszystkie pliki (*)")
            return pliki if tryb == QWebEnginePage.FileSelectionMode.FileSelectOpenMultiple else pliki[:1]

        def acceptNavigationRequest(self, url, typ, glowna):     # strony spoza programu nie otwierają się w oknie
            if url.scheme() == "file":                            # upuszczony plik nie może zastąpić okna programu
                return False
            if url.host() not in ("127.0.0.1", "localhost") and url.scheme() in ("http", "https"):
                QDesktopServices.openUrl(url)
                return False
            return super().acceptNavigationRequest(url, typ, glowna)

    class Okno(QMainWindow):
        def closeEvent(self, ev):
            if gui.ZADANIE.aktywne:
                odp = QMessageBox.question(self, "Skryba", "Trwa praca nad projektem „%s”. Zamknięcie programu ją "
                                           "przerwie (można ją później wznowić). Zamknąć?" % gui.ZADANIE.projekt)
                if odp != QMessageBox.StandardButton.Yes:
                    ev.ignore()
                    return
            ev.accept()

    okno = Okno()
    okno.setWindowTitle("Skryba")
    widok = QWebEngineView()
    strona = Strona(widok)
    widok.setPage(strona)
    widok.setUrl(QUrl(adres))
    okno.setCentralWidget(widok)
    okno.resize(1280, 900)

    def pokaz_okno():                                             # wywołanie z drugiego uruchomienia
        polaczenie = kanal.nextPendingConnection()
        polaczenie.waitForReadyRead(500)
        polaczenie.write(b"ok\n")
        polaczenie.flush()
        polaczenie.waitForBytesWritten(500)
        polaczenie.disconnectFromServer()
        okno.showNormal()
        okno.raise_()
        okno.activateWindow()

    kanal.newConnection.connect(pokaz_okno)
    okno.show()
    if os.environ.get("SKRYBA_TEST_ZAMKNIJ"):                    # tylko do testów: samo zamknięcie okna po N s
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(int(float(os.environ["SKRYBA_TEST_ZAMKNIJ"]) * 1000), okno.close)
    kod = app.exec()

    # Koniec programu: przerwany krok kończy się porządnie, serwer i kanał znikają, a proces kończy się od razu
    # (bez czekania na sprzątanie silnika przeglądarki, które potrafi trwać i trzymać program w tle).
    zakoncz_zadanie(gui)
    kanal.close()
    serwer.shutdown()
    serwer.server_close()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(kod)


if __name__ == "__main__":
    main()

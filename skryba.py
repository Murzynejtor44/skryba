#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Skryba — zamiana skanu książki (PDF) na zweryfikowany tekst z podziałem na akapity.

Trzy niezależne, lokalne silniki czytają każdą stronę. Program porównuje ich wyniki,
sam rozstrzyga miejsca oczywiste, a pozostałe pokazuje człowiekowi obok wycinka skanu.

  skryba.py wszystko  KSIAZKA.pdf PRACA [--strony 10-20]   przygotuj + trzy silniki + porownaj
  skryba.py korekta   PRACA                                ręczna weryfikacja miejsc spornych
  skryba.py zloz      PRACA                                gotowy tekst książki
  skryba.py sklad     PRACA [--format A5]                  PDF do druku i układ składek
  skryba.py stan      PRACA                                co już zrobione

Pojedyncze kroki (każdy można przerwać i wznowić):
  przygotuj KSIAZKA.pdf PRACA | tesseract PRACA | qwen PRACA | mineru PRACA | porownaj PRACA

Opis i instalacja: README.md obok tego pliku.
"""
from __future__ import annotations

import argparse
import base64
import csv
import difflib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
import webbrowser
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

# ----------------------------------------------------------------------------- ustawienia
def katalog_danych() -> Path:
    """Folder z narzędziami (narzedzia/, ok. 10 GB) i projektami (praca/). Kolejno: zmienna SKRYBA_DANE,
    folder nadrzędny programu (jeśli są w nim narzedzia/), a domyślnie ~/.local/share/skryba."""
    if os.environ.get("SKRYBA_DANE"):
        return Path(os.environ["SKRYBA_DANE"]).expanduser().resolve()
    obok = Path(__file__).resolve().parent.parent
    if (obok / "narzedzia").is_dir():
        return obok
    return Path.home() / ".local" / "share" / "skryba"


KORZEN = katalog_danych()
NARZ = KORZEN / "narzedzia"
LLAMA_SERVER = NARZ / "llama.cpp" / "llama-b12110" / "llama-server"
MODEL_QWEN = NARZ / "modele" / "qwen3.5-9b" / "Qwen3.5-9B-Q4_K_M.gguf"
MMPROJ_QWEN = NARZ / "modele" / "qwen3.5-9b" / "mmproj-BF16.gguf"
TESSDATA = NARZ / "tessdata_best"
MINERU_KIT = NARZ / "venv-mineru" / "bin" / "mineru-kit"
MINERU_PY = NARZ / "venv-mineru" / "bin" / "python"           # mineru-kit uruchamiany przez ten python (patrz cmd_mineru)
MINERU_HOME = NARZ / "mineru-home"
TYPST = NARZ / "typst" / "typst-x86_64-unknown-linux-musl" / "typst"
PORT_LLAMA = 8112
PASY = 3                 # na ile poziomych pasów ciąć stronę dla modelu Qwen
WARSTWY_GPU = "99"       # ile warstw modelu trzymać na karcie (mniej, jeśli brakuje pamięci karty)
NAZWY = {"T": "Tesseract", "Q": "Qwen", "M": "MinerU"}

PROMPT_QWEN = (
    "To jest skan fragmentu strony polskiej książki. "
    "Przepisz cały widoczny tekst dokładnie, znak po znaku.\n"
    "Zasady:\n"
    "1. Niczego nie poprawiaj, nie uwspółcześniaj i nie dopisuj. Zachowaj oryginalną pisownię "
    "i interpunkcję, nawet jeśli wygląda na błędną lub przestarzałą.\n"
    "2. Zachowaj podział na wiersze dokładnie jak na skanie: każdy wiersz druku w osobnej linii. "
    "Nie łącz wyrazów przeniesionych do następnego wiersza.\n"
    "3. Nowy akapit (wiersz zaczynający się wcięciem) poprzedź pustą linią.\n"
    "4. Nie dodawaj komentarzy, tytułów ani formatowania Markdown. Zwróć wyłącznie tekst ze skanu."
)

PROMPT_DOKUMENT = (
    "To jest skan fragmentu dokumentu. Przepisz cały widoczny tekst dokładnie, znak po znaku, w języku oryginału.\n"
    "Zasady:\n"
    "1. Niczego nie poprawiaj, nie tłumacz i nie dopisuj.\n"
    "2. Zachowaj kolejność od góry do dołu i podział na wiersze jak na skanie. Tabele przepisuj wiersz po wierszu, "
    "komórki oddzielaj odstępem.\n"
    "3. Pomiń pieczątki, odręczne podpisy, logo i inne elementy graficzne — nie opisuj ich.\n"
    "4. Nie dodawaj komentarzy ani formatowania Markdown. Zwróć wyłącznie tekst ze skanu."
)

MIEKKI = "‧"        # znacznik przeniesienia wyrazu, którego status (łącznik czy nie) jest nieznany
NIECZYT = "\ufffd"  # „�”: silnik widzi w tym miejscu plamę zamiast litery (w odczycie: •, ●, ■ …); nie trafia do tekstu
RE_PLAMA = re.compile("[•●■▪◆○◦∙▫□◾◼⬤]")
LACZNIKI = "-‐‑"
RE_W = re.compile(r"\w")
INDEKSY = "⁰¹²³⁴⁵⁶⁷⁸⁹"       # cyfry w indeksie górnym: odsyłacze przypisów numerowanych; zawsze osobne tokeny
Z_INDEKSU = str.maketrans(INDEKSY, "0123456789")
NA_INDEKS = str.maketrans("0123456789", INDEKSY)
RE_TOK = re.compile(r"\.\.\.|[" + INDEKSY + r"]+|[^\W" + INDEKSY + r"]+(?:[" + LACZNIKI + MIEKKI + r"][^\W" + INDEKSY + r"]+)*|[^\w\s]")
OGONKI = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")
SMIECI = set("|_~©®¬\\")
ZNAKI_PRZYPISU = "*†‡"                   # znaki odsyłaczy do przypisów dolnych
SPECJALNE = set("*†‡§№")                 # znaki, które nie mogą zniknąć po cichu, gdy widzi je choć jeden silnik
# początek przypisu w odczycie Tesseracta: „*”, „*)”, „1)”, „¹)”, także ze śmieciem po cyfrze („1!)”)
RE_ETYKIETA = re.compile(r"[*†‡]{1,4}\)?|[0-9" + INDEKSY + r"]{1,2}[!?']?\)")


def indeks(t: str) -> bool:
    """Czy token to cyfra (cyfry) w indeksie górnym, czyli odsyłacz przypisu numerowanego."""
    return bool(t) and all(ch in INDEKSY for ch in t)


def odsylacz(t: str) -> bool:
    """Czy token może być znakiem odsyłacza do przypisu: gwiazdka, krzyżyk albo cyfra w indeksie górnym."""
    return t in tuple(ZNAKI_PRZYPISU) or indeks(t)
CECHY = ("prz", "kur", "pog", "wers")    # cechy tokenu widoczne tylko na skanie: przypis, kursywa, pogrubienie,
                                         # wiersz wcięty głębiej niż akapit (hasło, cytat, wiersz poezji)
SKROTY ={"itp", "itd", "np", "r", "p", "tzw", "ok", "m", "in", "tj", "wg", "str", "t", "nr", "No", "ul", "św",
          "dr", "prof", "inż", "mgr", "godz", "min", "tys", "mln", "zł", "gr", "al", "pl", "tzn", "jw", "cd", "ww", "im"}
POWODY = {
    "ogonki": "różnica w polskich znakach, oba warianty są poprawnymi słowami",
    "tylko-Tesseract": "słowa widzi tylko Tesseract",
    "Q+M-przeciw-T": "Qwen i MinerU zgodnie czytają inaczej niż Tesseract",
    "cudzysłów": "silniki różnią się co do cudzysłowu",
    "nie-słowo": "Tesseract i MinerU czytają wyraz spoza słownika, Qwen podaje słowo ze słownika",
    "trzy-odczyty": "każdy silnik czyta inaczej",
    "dwa-odczyty": "dwa silniki czytają inaczej (trzeciego brak)",
    "koniec-akapitu": "przecinek na końcu akapitu — prawdopodobnie źle odczytana kropka",
    "kropka-mała-litera": "kropka przed małą literą — prawdopodobnie źle odczytany przecinek",
    "znak-specjalny": "znak specjalny (np. gwiazdka odsyłacza do przypisu) — silniki nie są zgodne, czy tu jest",
    "nieczytelne": "jeden z silników widzi tu plamę zamiast litery — sprawdź na skanie i w razie potrzeby wpisz właściwy tekst (E)",
}
ETYKIETY_REGULY = {"T": "tak czytają silniki", "R": "reguła interpunkcyjna"}


class Praca:
    """Katalog roboczy jednej książki."""

    def __init__(self, sciezka: str):
        self.kat = Path(sciezka).resolve()
        self.strony = self.kat / "strony"
        self.scalone = self.kat / "scalone"
        self.wynik = self.kat / "wynik"
        self.decyzje = self.kat / "decyzje.json"

    def silnik(self, nazwa: str) -> Path:
        return self.kat / "silniki" / nazwa

    def ustawienia(self) -> dict:
        p = self.kat / "ustawienia.json"
        u = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"dpi": 150, "skala": 3}
        u.setdefault("tryb", "ksiazka")
        return u

    def lista_stron(self) -> list[str]:
        return sorted((p.stem for p in self.strony.glob("p*.png")), key=lambda s: int(s[1:]))


def postep(i: int, n: int, t0: float, etykieta: str) -> None:
    sr = (time.time() - t0) / max(1, i)
    zost = int(sr * (n - i))
    print(f"  {etykieta}: {i}/{n}, śr. {sr:.1f} s/stronę, zostało ok. {zost // 3600} h {zost % 3600 // 60:02d} min", flush=True)


# ----------------------------------------------------------------------------- 1. przygotowanie stron
def liczba_stron(pdf: str) -> int:
    out = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True, check=True).stdout
    return int(re.search(r"^Pages:\s+(\d+)", out, re.M).group(1))


def wykryj_dpi(pdf: str) -> int:
    """Rozdzielczość obrazów stron według pdfimages (mediana z pierwszych stron). W plikach warstwowych
    (rozmyte tło + ostra maska liter) liczy się najostrzejsza warstwa strony."""
    out = subprocess.run(["pdfimages", "-list", "-l", "8", pdf], capture_output=True, text=True).stdout
    strony: dict[str, int] = {}
    for w in out.splitlines()[2:]:
        k = w.split()
        if len(k) >= 14 and k[2] in ("image", "mask", "smask", "stencil") and k[12].isdigit() and int(k[3]) >= 300:
            strony[k[0]] = max(strony.get(k[0], 0), int(k[12]))
    wart = sorted(strony.values())
    return min(600, wart[len(wart) // 2]) if wart else 300


def zakres(spec: str | None, n: int) -> list[int]:
    if not spec:
        return list(range(1, n + 1))
    out: list[int] = []
    for cz in spec.split(","):
        if "-" in cz:
            a, b = cz.split("-")
            out += range(int(a), int(b) + 1)
        else:
            out.append(int(cz))
    return [p for p in out if 1 <= p <= n]


def wyrownaj_tlo(gray):
    """Usuwa nierówne szare tło skanu: dzieli obraz przez rozmytą estymację tła i rozciąga kontrast."""
    import numpy as np
    from PIL import Image, ImageFilter
    bg = gray.filter(ImageFilter.MaxFilter(21)).filter(ImageFilter.GaussianBlur(12))
    a = np.asarray(gray, dtype=np.float32)
    b = np.maximum(np.asarray(bg, dtype=np.float32), 1.0)
    n = np.clip(a / b * 255.0, 0, 255)
    lo = np.percentile(n, 1.0)
    if (n < 128).mean() < 0.005:             # strona pusta lub prawie pusta: nie robić „druku” z faktury papieru
        lo = min(lo, 96.0)
    n = np.clip((n - lo) / max(1.0, 245.0 - lo) * 255.0, 0, 255)
    return Image.fromarray(n.astype(np.uint8))


def sciezka_wzgledna(plik: str | Path, kat: Path) -> str:
    """Plik leżący w katalogu danych zapisujemy względem projektu — cały folder da się wtedy przenieść."""
    plik = Path(plik).resolve()
    return os.path.relpath(plik, Path(kat).resolve()) if KORZEN.resolve() in plik.parents else str(plik)


def sciezka_pliku(zapisana: str, kat: Path) -> str:
    """Ścieżka bezwzględna pliku zapisanego w ustawieniach projektu (względnie albo bezwzględnie)."""
    return str((Path(kat) / zapisana).resolve()) if zapisana else zapisana


def cmd_przygotuj(args) -> None:
    from PIL import Image
    pr = Praca(args.praca)
    pr.strony.mkdir(parents=True, exist_ok=True)
    pdf = str(Path(args.pdf).resolve())
    tryb = getattr(args, "tryb", None) or "ksiazka"
    numery = zakres(args.strony, liczba_stron(pdf))
    dpi = args.dpi or wykryj_dpi(pdf)
    if args.skala:
        skala = args.skala
    elif tryb == "dokument":                 # dokumenty: zachowujemy rozdzielczość, powiększamy tylko słabe skany
        skala = 2 if dpi <= 170 else 1
    else:
        skala = 3 if dpi <= 170 else 2 if dpi <= 250 else 1
    (pr.kat / "ustawienia.json").write_text(
        json.dumps({"pdf": sciezka_wzgledna(pdf, pr.kat), "dpi": dpi, "skala": skala, "tryb": tryb}, indent=1), encoding="utf-8")
    kolor = pr.kat / "kolor"
    if tryb == "dokument":
        kolor.mkdir(exist_ok=True)
    print(f"Przygotowanie ({tryb}): {len(numery)} stron, {dpi} dpi w pliku, powiększenie {skala}×")
    t0, zrobione = time.time(), 0
    with tempfile.TemporaryDirectory() as tmp:
        for p in numery:
            cel = pr.strony / f"p{p:03d}.png"
            if cel.exists() and not args.od_nowa:
                continue
            subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-r", str(dpi)]
                           + ([] if tryb == "dokument" else ["-gray"]) + ["-png", "-singlefile", pdf, f"{tmp}/s"], check=True)
            obraz = Image.open(f"{tmp}/s.png")
            if tryb == "dokument":           # kolorowa kopia strony: z niej powstaje warstwa grafiki
                rgb = obraz.convert("RGB")
                if skala > 1:
                    rgb = rgb.resize((rgb.width * skala, rgb.height * skala), Image.LANCZOS)
                rgb.save(kolor / cel.name)
            f = wyrownaj_tlo(obraz.convert("L"))
            if skala > 1:
                f = f.resize((f.width * skala, f.height * skala), Image.LANCZOS)
            f.save(cel, dpi=(dpi * skala,) * 2)
            zrobione += 1
            if zrobione % 25 == 0:
                print(f"  {zrobione} stron…", flush=True)
    print(f"Gotowe: {len(pr.lista_stron())} stron w {pr.strony} ({time.time() - t0:.0f} s)")


# ----------------------------------------------------------------------------- 2. silniki
def cmd_tesseract(args) -> None:
    pr = Praca(args.praca)
    out = pr.silnik("tesseract")
    out.mkdir(parents=True, exist_ok=True)
    u = pr.ustawienia()
    dpi = u["dpi"] * u["skala"]
    dok = u["tryb"] == "dokument"
    jezyk = getattr(args, "jezyk", None) or ("pol+eng" if dok else "pol")
    psm = getattr(args, "psm", None) or (3 if dok else 6)       # dokument: automatyczny podział strony na bloki
    wlasne = all((TESSDATA / f"{j}.traineddata").exists() for j in jezyk.split("+"))
    strony = [s for s in pr.lista_stron() if args.od_nowa or not (out / f"{s}.hocr").exists()]
    print(f"Tesseract: {len(strony)} stron do rozpoznania (język {jezyk})")

    def jedna(s: str) -> None:
        cmd = ["tesseract", str(pr.strony / f"{s}.png"), str(out / s)]
        if wlasne:
            cmd += ["--tessdata-dir", str(TESSDATA)]
        cmd += ["-l", jezyk, "--dpi", str(dpi), "--psm", str(psm), "-c", "tessedit_create_tsv=1",
                "-c", "tessedit_create_txt=1", "-c", "tessedit_create_hocr=1"]
        subprocess.run(cmd, check=True, capture_output=True)

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, (os.cpu_count() or 2) // 2)) as pula:
        list(pula.map(jedna, strony))
    print(f"Tesseract: gotowe ({time.time() - t0:.0f} s)")


def llama_zdrowy() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT_LLAMA}/health", timeout=3) as r:
            return b"ok" in r.read()
    except Exception:
        return False


def uruchom_llama(dziennik: Path):
    """Startuje serwer llama.cpp z modelem Qwen. Zwraca proces albo None, gdy serwer już działał."""
    if llama_zdrowy():
        print("Serwer llama.cpp już działa — używam istniejącego.")
        return None
    for p in (LLAMA_SERVER, MODEL_QWEN, MMPROJ_QWEN):
        if not p.exists():
            sys.exit(f"Brak pliku: {p}\nUruchom najpierw instalacja.sh (patrz README.md).")
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = str(LLAMA_SERVER.parent) + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    log = open(dziennik, "ab")
    proc = subprocess.Popen(
        [str(LLAMA_SERVER), "-m", str(MODEL_QWEN), "--mmproj", str(MMPROJ_QWEN), "--host", "127.0.0.1",
         "--port", str(PORT_LLAMA), "-ngl", WARSTWY_GPU, "-c", "12288", "-np", "1", "--temp", "0", "--reasoning", "off"],
        env=env, stdout=log, stderr=subprocess.STDOUT)
    for _ in range(300):
        if proc.poll() is not None:
            sys.exit(f"Serwer llama.cpp zakończył się błędem — zobacz {dziennik}")
        if llama_zdrowy():
            return proc
        time.sleep(1)
    proc.terminate()
    sys.exit("Serwer llama.cpp nie wystartował w 5 minut.")


def tnij_na_pasy(img, n: int) -> list:
    """Tnie stronę na n poziomych pasów w pustych odstępach między wierszami."""
    import numpy as np
    if n <= 1:
        return [img]
    tusz = (np.asarray(img.convert("L"), dtype=np.float32) < 140).sum(axis=1)
    h = len(tusz)
    okno = int(h * 0.06)
    granice = [0]
    for k in range(1, n):
        cel = int(h * k / n)
        najlepsze, odl = cel, None
        y, koniec = max(1, cel - okno), min(h - 1, cel + okno)
        while y < koniec:
            if tusz[y] <= 1:
                start = y
                while y < koniec and tusz[y] <= 1:
                    y += 1
                srodek = (start + y) // 2
                if odl is None or abs(srodek - cel) < odl:
                    najlepsze, odl = srodek, abs(srodek - cel)
            else:
                y += 1
        granice.append(najlepsze)
    granice.append(h)
    return [img.crop((0, granice[i], img.width, granice[i + 1])) for i in range(n)]


def zapytaj_llama(img, prompt: str, max_tokens: int = 3000) -> tuple[str, dict]:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    body = {"temperature": 0, "max_tokens": max_tokens, "messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()}},
        {"type": "text", "text": prompt}]}]}
    req = urllib.request.Request(f"http://127.0.0.1:{PORT_LLAMA}/v1/chat/completions",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=3600) as r:
        d = json.load(r)
    w = d["choices"][0]
    return w["message"].get("content") or "", {"koniec": w.get("finish_reason"), "tokeny": d.get("usage", {}).get("completion_tokens")}


def cmd_qwen(args) -> None:
    from PIL import Image
    pr = Praca(args.praca)
    out = pr.silnik("qwen")
    out.mkdir(parents=True, exist_ok=True)
    strony = [s for s in pr.lista_stron() if args.od_nowa or not (out / f"{s}.txt").exists()]
    print(f"Qwen: {len(strony)} stron do przepisania")
    if not strony:
        return
    proc = uruchom_llama(pr.kat / "dziennik_llama.log")
    prompt = PROMPT_DOKUMENT if pr.ustawienia()["tryb"] == "dokument" else PROMPT_QWEN
    t0 = time.time()
    try:
        for i, s in enumerate(strony, 1):
            img = Image.open(pr.strony / f"{s}.png").convert("L")
            czesci, info = [], []
            for pas in tnij_na_pasy(img, PASY):
                tekst, meta = zapytaj_llama(pas, prompt)
                czesci.append(tekst.strip("\n"))
                info.append(meta)
            (out / f"{s}.txt").write_text("\n".join(czesci) + "\n", encoding="utf-8")
            (out / f"{s}.json").write_text(json.dumps(info), encoding="utf-8")
            if any(m["koniec"] != "stop" for m in info):
                print(f"  UWAGA {s}: model nie zakończył normalnie (możliwe zapętlenie) — sprawdź tę stronę")
            if i % 5 == 0 or i == len(strony):
                postep(i, len(strony), t0, "Qwen")
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
    print(f"Qwen: gotowe ({(time.time() - t0) / 60:.1f} min)")


def cmd_mineru(args) -> None:
    pr = Praca(args.praca)
    out = pr.silnik("mineru")
    out.mkdir(parents=True, exist_ok=True)
    if not MINERU_KIT.exists():
        sys.exit(f"Brak {MINERU_KIT}\nUruchom najpierw instalacja.sh (patrz README.md).")
    if llama_zdrowy():
        sys.exit("Działa jeszcze serwer llama.cpp (zajmuje pamięć karty). Zatrzymaj go przed uruchomieniem MinerU.")
    strony = [s for s in pr.lista_stron() if args.od_nowa or not (out / f"{s}.md").exists()]
    print(f"MinerU: {len(strony)} stron do rozpoznania")
    # Po przeniesieniu folderu danych skrypt mineru-kit ma w pierwszym wierszu starą ścieżkę Pythona, a config.yaml
    # starą ścieżkę modeli. Dlatego skrypt uruchamia python środowiska, a ścieżka modeli jest tu poprawiana.
    konfig = MINERU_HOME / "config.yaml"
    if konfig.exists():
        tekst = konfig.read_text(encoding="utf-8")
        nowy = re.sub(r"(?m)^(\s*base_dir:).*$", lambda m: f"{m.group(1)} {MINERU_HOME / 'models'}", tekst)
        if nowy != tekst:
            konfig.write_text(nowy, encoding="utf-8")
    env = dict(os.environ, MINERU_HOME=str(MINERU_HOME), MINERU_MODEL_SOURCE="local")
    t0 = time.time()
    for k in range(0, len(strony), 16):
        partia = strony[k:k + 16]
        with tempfile.TemporaryDirectory(dir=pr.kat) as tmp:
            wej, wyj = Path(tmp) / "wej", Path(tmp) / "wyj"
            wej.mkdir()
            for s in partia:
                shutil.copy(pr.strony / f"{s}.png", wej / f"{s}.png")
            r = subprocess.run([str(MINERU_PY), str(MINERU_KIT), "parse", str(wej), "-o", str(wyj), "--tier", "standard", "--ocr-mode", "ocr"],
                               env=env, capture_output=True, text=True)
            if r.returncode != 0:
                (pr.kat / "dziennik_mineru.log").write_text(r.stdout + r.stderr, encoding="utf-8")
                sys.exit(f"MinerU zakończył się błędem — zobacz {pr.kat / 'dziennik_mineru.log'}")
            for s in partia:
                znalezione = list(wyj.rglob(f"{s}.md"))
                if znalezione:
                    shutil.copy(znalezione[0], out / f"{s}.md")
                else:
                    print(f"  UWAGA {s}: MinerU nie zwrócił wyniku")
        postep(min(k + 16, len(strony)), len(strony), t0, "MinerU")
    print(f"MinerU: gotowe ({(time.time() - t0) / 60:.1f} min)")


# ----------------------------------------------------------------------------- 3. tokeny
def kanon(t: str) -> str:
    """Ujednolica znaki, które różne silniki zapisują różnie (cudzysłowy, myślniki, wielokropek)."""
    t = unicodedata.normalize("NFC", t).replace("­", "").replace("﻿", "")
    t = re.sub(r"[„”“‟″«»]|,,|''", '"', t)
    t = re.sub(r"[‘’‚′`´]", "'", t)
    t = re.sub(r"[—–―−‒]", "—", t)
    t = t.replace("…", "...")
    return re.sub(r"\.[  ]\.[  ]\.", "...", t)


def klucz(forma: str) -> str:
    """Postać do porównań: bez łączników, żeby przeniesienia wyrazów nie liczyły się jako różnice."""
    if RE_W.search(forma):
        return re.sub("[" + LACZNIKI + MIEKKI + "]", "", forma)
    return "—" if forma in tuple(LACZNIKI) else forma


def scal_przeniesienia(toks: list[dict], wg_wierszy: bool) -> list[dict]:
    """Łączy „wy-” + „raz” w jeden token. Status łącznika rozstrzyga się później (głosowanie, słownik)."""
    znaki = LACZNIKI + ("—·" if wg_wierszy else "")
    out, i = [], 0
    while i < len(toks):
        a = toks[i]
        if i + 2 < len(toks) and RE_W.search(a["t"]):
            z, b = toks[i + 1], toks[i + 2]
            pasuje = (z["t"] in znaki and len(z["t"]) == 1 and not z["sp"] and b["sp"] and not b["par"]
                      and re.match(r"[^\W\d_]", b["t"]) is not None)
            if pasuje and wg_wierszy:
                pasuje = z.get("ln") == a.get("ln") and b.get("ln") != a.get("ln")
            if pasuje:
                spoiwo = MIEKKI if b["t"][0].islower() else ("-" if z["t"] in LACZNIKI else None)
                if spoiwo:
                    nowy = dict(a)
                    nowy["t"] = a["t"] + spoiwo + b["t"]
                    if "ln" in b:                      # gdzie na stronie leży druga część wyrazu
                        nowy.update(ln2=b["ln"], box2=b.get("box"), podzial=len(klucz(a["t"])))
                    out.append(nowy)
                    i += 3
                    continue
        out.append(a)
        i += 1
    return out


# Model zamiast tekstu potrafi napisać, że na obrazie nic nie ma (pusta strona) — takie wiersze nie są tekstem ze skanu.
RE_KOMENTARZ = re.compile(
    r"^\W*(nie widzę|nie ma|brak|obraz(ek)? (przedstawia|jest|zawiera|nie zawiera)|na (tym |podanym |załączonym )?obrazie|"
    r"jest to jedynie|ten obraz|there is no|no (visible |readable )?text|i (do not|don't|cannot|can't) see|the image)\b"
    r".*\b(tekst\w*|obraz\w*|image|text|skan\w*|stron\w*|page)\b", re.I)


def tokeny_z_tekstu(tekst: str, dokument: bool = False) -> list[dict]:
    """Tokeny z wyniku silnika, który zwraca zwykły tekst lub Markdown (Qwen, MinerU)."""
    tekst = re.sub(r"!\[[^\]\n]*\]\([^)\n]*\)", " ", tekst)                       # obrazek wstawiony przez MinerU
    tekst = "\n".join(w for w in tekst.split("\n") if not RE_KOMENTARZ.search(w))  # „nie widzę tekstu na obrazie”
    tekst = kanon(tekst)
    # MinerU oznacza blok przypisów dolnych: <span … data-block-type="page_footnote">…</span>
    tekst = re.sub(r"<span[^>\n]*page[-_]footnote[^>\n]*>(.*?)</span>", lambda m: "  " + m.group(1) + "  ",
                   tekst, flags=re.S)
    tekst = re.sub(r"<sup>\s*(\d{1,2})\s*(\)?)\s*</sup>", lambda m: m.group(1).translate(NA_INDEKS) + m.group(2), tekst)
    tekst = re.sub(r"</?[a-zA-Z][^>\n]{0,300}>", " ", tekst)
    tekst = re.sub(r"\$?\s*\^\s*\{?\s*(\*+|[†‡])\s*\}?\s*\$?", r"\1", tekst)        # zapis „$^{*}$” to zwykła gwiazdka
    tekst = re.sub(r"\$\s*\^\s*\{?\s*(\d{1,2})\s*(\)?)\s*\}?\s*\$",                    # „$^{1}$” to cyfra w indeksie górnym
                   lambda m: m.group(1).translate(NA_INDEKS) + m.group(2), tekst)
    tekst = tekst.replace("\\*", "")                                          # „\*” w Markdownie = dosłowna gwiazdka
    tekst = re.sub(r"\*\*(?=\S)([^\n]+?)(?<=\S)\*\*", r"\1", tekst)                 # Markdown: **pogrubienie**
    tekst = re.sub(r"(?<![\w*])\*(?=[^\s*])([^*\n]*?[^\s*])\*(?![\w*])", r"\1", tekst)   # Markdown: *kursywa*
    tekst = tekst.replace("", "*").replace("__", "").replace("\\", "")
    wiersze = tekst.split("\n")
    for _ in range(1 if dokument else 3):
        while wiersze and not wiersze[-1].strip():
            wiersze.pop()
        if not (wiersze and re.fullmatch(r"\W*\d{1,4}\W*", wiersze[-1].strip())):
            break
        wiersze.pop()
    while wiersze and not wiersze[0].strip():
        wiersze.pop(0)
    if wiersze and re.fullmatch(r"\W*\d{1,4}\W*", wiersze[0].strip()):
        wiersze.pop(0)
    toks: list[dict] = []
    nowy_akapit = True
    w_przypisie = False
    for w in wiersze:
        if not w.strip():
            nowy_akapit = True
            continue
        nag = re.match(r"\s{0,3}#{1,6}\s", w) is not None
        w = re.sub(r"^\s{0,3}#{1,6}\s*", "", w)
        if not dokument:                               # w książce samotny łącznik to myślnik, a „•” to plama
            w = RE_PLAMA.sub(NIECZYT, w)
            w = re.sub(r"(?<!\S)-(?!\S)", "—", w)
            w = re.sub(r"^\s*-(?=\s*\w)", "— ", w)
        pierwszy = True
        for m in RE_TOK.finditer(w):
            if m.group() in "":            # początek i koniec bloku przypisów (MinerU)
                w_przypisie = m.group() == ""
                continue
            sp = pierwszy or w[m.start() - 1].isspace()
            toks.append({"t": m.group(), "sp": sp, "par": nowy_akapit and pierwszy, "nag": nag})
            if w_przypisie and not dokument:
                toks[-1]["prz"] = True
            pierwszy = False
        if not pierwszy:
            nowy_akapit = False
    return scal_przeniesienia(toks, False)


def wciecia(geo: list[tuple], h: float) -> list[tuple[float, float]]:
    """Wcięcie lewe i luka prawa każdego wiersza względem marginesów (odporne na lekki skos skanu)."""
    zera = [(0.0, 0.0)] * len(geo)
    pts = [(y, l) for l, r, y, n in geo if n >= 2]
    if len(pts) < 4:
        return zera
    prog = max(3, int(0.2 * len(pts)))
    najl = None
    for k in range(-15, 16):
        b = k * 0.002
        res = sorted(l - b * y for y, l in pts)
        for x in res:                      # najbardziej lewe liczne skupisko początków wierszy = margines
            ile = sum(1 for z in res if abs(z - x) < 0.25 * h)
            if ile >= prog:
                if najl is None or ile > najl[0]:
                    najl = (ile, b, x)
                break
    if najl is None:
        return zera
    _, b, a = najl
    prawe = sorted(r - b * y for l, r, y, n in geo if n >= 3) or [max(r for l, r, y, n in geo)]
    ar = prawe[int(0.85 * (len(prawe) - 1))]
    return [(l - b * y - a, ar - (r - b * y)) for l, r, y, n in geo]


def wiersze_hocr(hocr: Path) -> list[tuple[list[int], float | None]]:
    """Ramki wierszy i stopień pisma z pliku hOCR Tesseracta. Stopień None = Tesseract nie zmierzył wiersza
    (podaje wtedy średnią z bloku, rozpoznawalną po ułamku)."""
    out: list[tuple[list[int], float | None]] = []
    if not hocr.exists():
        return out
    wzor = r"<span class='ocr_(?:line|header|caption|textfloat)'[^>]*title=\"([^\"]*)\""
    for m in re.finditer(wzor, hocr.read_text(encoding="utf-8", errors="replace")):
        b = re.search(r"bbox (\d+) (\d+) (\d+) (\d+)", m.group(1))
        r = re.search(r"x_size ([\d.]+)", m.group(1))
        if b:
            out.append(([int(v) for v in b.groups()], float(r.group(1)) if r and "." not in r.group(1) else None))
    return out


def strefa_przypisow(linie: list, srodki: list[float], rozm: list, skok: float) -> tuple[int | None, list[bool]]:
    """Numer wiersza, od którego na dole strony zaczynają się przypisy (albo None), oraz — dla każdego wiersza —
    czy ma choć jedną cechę początku przypisu (przydaje się, gdy przypis wskazuje dopiero MinerU).

    Przypisy poznaje się po drobniejszym piśmie, a ich początek po znaku przypisu („*”) lub po większym odstępie
    od tekstu głównego. Wystarcza też wiersz zaczynający się gwiazdką, jeśli gwiazdka jest i wyżej, w tekście."""
    n = len(linie)
    znane = sorted(r for r in rozm if r)
    glowny = znane[int(0.75 * (len(znane) - 1))] if znane else None     # stopień pisma tekstu głównego

    def etykieta(k: int) -> bool:
        return RE_ETYKIETA.match(linie[k][0][0]) is not None and any(RE_W.search(s) for s, _ in linie[k][1:] or linie[k])

    def luka(k: int) -> bool:
        return k > 0 and srodki[k] - srodki[k - 1] > 1.35 * skok

    def drobny(k: int) -> bool:
        return bool(rozm[k]) and glowny is not None and rozm[k] < 0.88 * glowny

    wskazowki = [k > 0 and (etykieta(k) or luka(k) or drobny(k)) for k in range(n)]
    if n < 2:
        return None, wskazowki
    p = n
    while p > 1 and (drobny(p - 1) or (not rozm[p - 1] and p < n and srodki[p] - srodki[p - 1] < 0.9 * skok)):
        p -= 1
    while p < n and not (etykieta(p) or luka(p)):                       # strefa zaczyna się znakiem albo odstępem
        p += 1
    if p < n and any(drobny(k) for k in range(p, n)):
        return p, wskazowki
    for k in range(max(1, n - 12), n):
        if not etykieta(k):
            continue
        znak = linie[k][0][0][:1]
        if luka(k) and not any(rozm[k:]):                               # pismo niezmierzone: znak przypisu i odstęp
            return k, wskazowki
        if (znak in ZNAKI_PRZYPISU and linie[k][0][0].strip(ZNAKI_PRZYPISU) in ("", ")")    # gwiazdka stoi osobno, a taka sama jest wyżej
                and any(znak in s for ln in linie[:k] for s, _ in ln)):
            return k, wskazowki
    return None, wskazowki


def tokeny_tesseract(tsv: Path, dokument: bool = False, akapitowe: float | None = None, info: dict | None = None) -> list[dict]:
    """Tokeny z pliku TSV Tesseracta: z położeniem na stronie, wierszami, akapitami (wg wcięć), nagłówkami
    i — w trybie książki — z oznaczeniem strefy przypisów na dole strony.

    akapitowe — typowe wcięcie akapitu w tej książce, w wysokościach wiersza (gdy nie podano, szacowane ze strony);
    info — słownik, do którego trafia wcięcie akapitu oszacowane na tej stronie."""
    linie: list[list[tuple[str, list[int]]]] = []
    biezacy = None
    with open(tsv, encoding="utf-8", newline="") as fh:
        wiersze_tsv = [r for r in csv.reader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)
                       if len(r) >= 12 and r[0] == "5" and "\t".join(r[11:]).strip()]
    pewnosci = sorted(float(r[10]) for r in wiersze_tsv if r[10].replace(".", "", 1).lstrip("-").isdigit())
    if pewnosci and pewnosci[len(pewnosci) // 2] < 50:
        # Strona pusta albo prawie pusta: Tesseract „czyta” fakturę papieru. Zostają tylko słowa odczytane pewnie,
        # i to z wierszy, w których jest choć jeden pewny wyraz o co najmniej trzech literach (szum to pojedyncze znaki).
        pewne = [r for r in wiersze_tsv if float(r[10]) >= 60]
        dobre_wiersze = {(r[2], r[3], r[4]) for r in pewne if sum(ch.isalnum() for ch in r[11]) >= 3 and float(r[10]) >= 80}
        wiersze_tsv = [r for r in pewne if (r[2], r[3], r[4]) in dobre_wiersze]
    for r in wiersze_tsv:
        tekst = "\t".join(r[11:]).strip()
        # „*” bywa u Tesseracta źle odczytanym cudzysłowem zamykającym (często jako „'*”); czy to gwiazdka,
        # czy cudzysłów, rozstrzyga się później na podstawie pozostałych silników — patrz popraw_gwiazdki()
        tekst = re.sub(r"['’‘`]+(?=\*)", "", tekst)
        tekst = re.sub(r"(?<=[^\s*])\*+", "*", tekst)
        if all(ch in SMIECI for ch in tekst):
            continue
        kl = (r[2], r[3], r[4])
        if kl != biezacy:
            linie.append([])
            biezacy = kl
        l, t, w, h = (int(x) for x in r[6:10])
        linie[-1].append((tekst, [l, t, l + w, t + h]))

    if linie and not dokument:                         # samotna „gwiazdka” poza kolumną tekstu albo wielkości plamki
        ramki = [b for ln in linie for _, b in ln]         # to brud ze skanu, nie znak przypisu
        wys_slowa = sorted(b[3] - b[1] for b in ramki)[len(ramki) // 2]
        lewy = sorted(b[0] for b in ramki)[len(ramki) // 20]
        prawy = sorted(b[2] for b in ramki)[-1 - len(ramki) // 20]

        def brud(s: str, b: list[int]) -> bool:
            return (re.fullmatch(r"\*+", s) is not None
                    and (b[2] < lewy - 0.3 * wys_slowa or b[0] > prawy + 0.3 * wys_slowa
                         or max(b[2] - b[0], b[3] - b[1]) < 0.2 * wys_slowa))
        linie = [ln for ln in ([(s, b) for s, b in ln if not brud(s, b)] for ln in linie) if ln]

        def pylek(s: str, b: list[int], odstep: int) -> bool:
            """Kropka, przecinek czy dwukropek z kurzu na skraju wiersza, daleko od reszty wiersza. Liczony do
            wcięcia przesuwałby wiersz — np. wyśrodkowany numer rozdziału „IV.” wyglądałby jak zwykły akapit."""
            return (not any(ch.isalnum() for ch in s) and max(b[2] - b[0], b[3] - b[1]) < 0.35 * wys_slowa
                    and odstep > wys_slowa)
        for i, ln in enumerate(linie):
            if len(ln) >= 2 and pylek(*ln[0], ln[1][1][0] - ln[0][1][2]):
                ln = ln[1:]
            if len(ln) >= 2 and pylek(*ln[-1], ln[-1][1][0] - ln[-2][1][2]):
                ln = ln[:-1]
            linie[i] = ln

    def numer_strony(linia) -> bool:
        sl = [s for s, _ in linia]
        return (len(sl) <= 4 and any(re.fullmatch(r"\W*\d{1,4}\W*", s) for s in sl)
                and not any(len(re.sub(r"[\W\d_]", "", s)) >= 3 for s in sl))

    def bez_tresci(linia) -> bool:                     # plamki z marginesu: najwyżej jedna litera lub cyfra
        return sum(len(re.sub(r"[\W_]", "", s)) for s, _ in linia) <= 1

    for koniec in (() if dokument else (-1, 0)):      # w dokumencie nic nie znika: numery stron zostają
        for _ in range(3 if koniec == -1 else 1):      # na dole bywają dwa wiersze: numer strony i sygnatura arkusza
            while linie and bez_tresci(linie[koniec]):
                linie.pop(koniec)
            if not (linie and numer_strony(linie[koniec])):
                break
            linie.pop(koniec)
        while linie and bez_tresci(linie[koniec]):
            linie.pop(koniec)
    if not linie:
        return []
    geo = [(min(b[0] for _, b in ln), max(b[2] for _, b in ln), sum((b[1] + b[3]) / 2 for _, b in ln) / len(ln), len(ln),
            min(b[1] for _, b in ln), max(b[3] for _, b in ln)) for ln in linie]
    wys = sorted(g[5] - g[4] for g in geo)[len(geo) // 2]
    wc = wciecia([g[:4] for g in geo], wys)
    srodki = [g[2] for g in geo]
    odst = sorted(srodki[i + 1] - srodki[i] for i in range(len(srodki) - 1))
    skok = odst[len(odst) // 2] if odst else wys
    sam_tytul = len(linie) <= 3 and sum(len(ln) for ln in linie) <= 10      # strona tytułowa części/rozdziału
    strefa, wskazowki = None, [False] * len(linie)
    if not dokument:
        hocr = wiersze_hocr(tsv.with_suffix(".hocr"))
        rozm = []
        for g in geo:                                  # stopień pisma każdego wiersza (z najlepiej pasującego wiersza hOCR)
            najl, pole = None, 0
            for bx, r in hocr:
                dx, dy = min(g[1], bx[2]) - max(g[0], bx[0]), min(g[5], bx[3]) - max(g[4], bx[1])
                if dx > 0 and dy > 0 and dx * dy > pole:
                    najl, pole = r, dx * dy
            rozm.append(najl)
        strefa, wskazowki = strefa_przypisow(linie, srodki, rozm, skok)
    # typowe wcięcie akapitu: wiersze wcięte, po których następny wraca do marginesu
    pierwsze = sorted(wc[n][0] / wys for n in range(len(linie) - 1)
                      if 0.5 * wys < wc[n][0] < 6 * wys and wc[n + 1][0] <= 0.5 * wys and len(linie[n]) >= 4)
    ze_strony = pierwsze[len(pierwsze) // 2] if len(pierwsze) >= 2 else None
    if info is not None:
        info["akapitowe"] = ze_strony
    glebiej = ((akapitowe if akapitowe is not None else ze_strony or 1.2) + 1.0) * wys
    # Początek akapitu poznaje się po wcięciu — liczonym względem bloku, w którym stoi wiersz. W bloku wciętym w całości
    # (cytowany list, pamiętnik) kolejne wiersze stoją równo z poprzednim i nie zaczynają akapitu.
    wg_wciecia, baza = [], 0.0
    for n in range(len(linie)):
        w = wc[n][0]
        if w < baza - 0.35 * wys or (baza and n and abs(w - baza) <= 0.35 * wys and wc[n - 1][1] >= 0.6 * wys):
            baza = 0.0                                 # blok wcięty się skończył (płytszy wiersz albo po niepełnym wierszu)
        kwestia = w > 0.5 * wys and linie[n][0][0][:1] in "—–"     # wcięta kwestia dialogu zawsze zaczyna akapit
        if w - baza <= 0.5 * wys and not kwestia:
            wg_wciecia.append(False)
            continue
        wg_wciecia.append(True)
        # wiersz pełny (dosunięty do prawego marginesu), a następny stoi tak samo wcięty i albo sam kończy blok
        # (jest krótki), albo po nim blok trwa dalej — to początek bloku wciętego. Akapit dialogu, po którym
        # następny wiersz wraca do marginesu, blokiem nie jest.
        if (n + 1 < len(linie) and abs(wc[n + 1][0] - w) <= 0.35 * wys and wc[n][1] < 0.6 * wys
                and srodki[n + 1] - srodki[n] <= 1.6 * skok
                and (n + 2 >= len(linie) or abs(wc[n + 2][0] - w) <= 0.35 * wys or wc[n + 1][1] >= 1.5 * wys)):
            baza = w
    if info is not None:
        info["wciecia"] = [(round(a / wys, 2), round(b / wys, 2), k) for (a, b), k in zip(wc, wg_wciecia)]
    toks: list[dict] = []
    poprz_nag = poprz_wers = False
    for n, linia in enumerate(linie):
        wciecie, luka = wc[n]
        prz = strefa is not None and n >= strefa
        na_srodku = abs(wciecie - luka) <= max(1.5 * wys, 0.3 * max(wciecie, luka))
        srodkowy = wciecie > 3 * wys and luka > 3 * wys and len(linia) <= 8 and na_srodku
        caly = " ".join(s for s, _ in linia)
        litery = [ch for ch in caly if ch.isalpha()]
        # nagłówek to wiersz na środku złożony wersalikami, bardzo krótki albo zaczynający się od „Rozdział”, „Część”;
        # wiersz na środku wyglądający jak zdanie to cytat lub poezja. Sam numer rzymski to numer rozdziału.
        tytulowy = (len(linia) <= 3 or (bool(litery) and sum(ch.isupper() for ch in litery) >= 0.8 * len(litery))
                    or re.match(r"\W*(rozdział|część|księga|tom)\b", caly, re.I) is not None)
        rzymski = re.fullmatch(r"\W*[IVXL]{1,7}\W*", caly) is not None and wciecie > 2 * wys and luka > 2 * wys
        nag = not dokument and not prz and (sam_tytul or (srodkowy and tytulowy) or rzymski)
        # wiersz wcięty dużo głębiej niż akapit i niedochodzący do prawego marginesu: hasło, cytat, wiersz poezji
        wers = not dokument and not prz and not nag and ((wciecie > glebiej and luka > 2 * wys) or srodkowy)
        par = not dokument and (nag or poprz_nag or wers or poprz_wers or wg_wciecia[n]
                                or (n > 0 and srodki[n] - srodki[n - 1] > 1.6 * skok)
                                or n == strefa or (prz and RE_ETYKIETA.match(linia[0][0]) is not None))
        twardy = (wers or poprz_wers) and not prz           # tu o nowym wierszu decyduje układ strony, nie głosowanie
        poprz_nag, poprz_wers = nag, wers
        pierwszy = True
        for tekst, box in linia:
            tk = kanon(tekst)
            if not dokument:
                tk = RE_PLAMA.sub(NIECZYT, tk)
            if tk == "-" and not dokument:
                tk = "—"
            sub = True
            for m in RE_TOK.finditer(tk):
                toks.append({"t": m.group(), "sp": sub, "par": par and pierwszy, "nag": nag, "box": box, "ln": n})
                if prz:
                    toks[-1]["prz"] = True
                elif pierwszy and wskazowki[n]:
                    toks[-1]["wsk"] = True             # wiersz mógłby zaczynać przypis (znak, odstęp albo drobne pismo)
                if wers:
                    toks[-1]["wers"] = True
                if twardy and pierwszy:
                    toks[-1]["twardy"] = True
                sub = pierwszy = False
    zebrane: list[dict] = []
    for t in toks:                                     # „. . .” to jeden wielokropek
        if (t["t"] == "." and len(zebrane) >= 2 and zebrane[-1]["t"] == "." and zebrane[-2]["t"] == "."
                and zebrane[-2]["ln"] == t["ln"]):
            zebrane.pop()
            zebrane[-1] = dict(zebrane[-1], t="...")
        else:
            zebrane.append(t)
    return scal_przeniesienia(zebrane, True)


# ----------------------------------------------------------------------------- 3a. kursywa i pogrubienie (pomiar na obrazie)
SCINANIA = [k * 0.04 for k in range(-5, 14)]        # badane pochylenia pisma (tangens kąta): od −0,20 do 0,52
# Progi dobrane na stronach o znanym kroju (pismo proste: pochylenie do 0,04; kursywa: 0,12–0,24; pogrubienie:
# kreska 1,5–1,8 raza grubsza) i na 30 stronach skanu 150 dpi (żadnego fałszywego trafienia).
KURSYWA_PEWNA = (0.10, 0.04)                        # pochylenie względem strony i zysk wobec pisma prostego
KURSYWA_MOCNA = (0.12, 0.06)                        # to samo dla wyrazu wyróżnionego w pojedynkę
KURSYWA_SLABA = 0.07                                # tyle wystarcza wyrazom sąsiadującym z kursywą
POGRUBIENIE = (1.33, 1.45, 1.18)                    # grubość kreski względem strony: pewna / w pojedynkę / sąsiednia


def pomiar_slowa(maska) -> tuple[float, float, float] | None:
    """Pochylenie pisma w wycinku (tangens kąta: pismo proste ok. 0, kursywa ok. 0,15–0,25), zysk tego pochylenia
    wobec pisma prostego (miara wiarygodności) i grubość kreski w pikselach.

    Pochylenie: obraz ścina się w poziomie o kolejne kąty i wybiera ten, przy którym kreski liter stają pionowo
    (najbardziej „szpiczasty” rzut na oś poziomą). Grubość: średnia długość poziomych odcinków tuszu."""
    import numpy as np
    ys, xs = np.nonzero(maska)
    if len(xs) < 60:
        return None
    yc = ys - ys.mean()
    oceny = []
    for s in SCINANIA:
        kol = np.rint(xs + s * yc).astype(np.int64)
        h = np.bincount(kol - kol.min()).astype(np.float64)
        oceny.append(float((h * h).sum()))
    k = max(range(len(oceny)), key=oceny.__getitem__)
    s = SCINANIA[k]
    if 0 < k < len(oceny) - 1:                       # dokładniejsze maksimum: parabola przez trzy sąsiednie punkty
        l, m, r = oceny[k - 1], oceny[k], oceny[k + 1]
        if l + r - 2 * m < 0:
            s += 0.04 * 0.5 * (l - r) / (l + r - 2 * m)
    zysk = (oceny[k] - oceny[5]) / oceny[k]          # oceny[5] to pismo proste (pochylenie 0)
    d = np.diff(np.pad(maska, ((0, 0), (1, 1))).astype(np.int8), axis=1)
    odcinki = np.nonzero(d == -1)[1] - np.nonzero(d == 1)[1]
    return s, zysk, float(odcinki[odcinki <= 3 * np.median(odcinki)].mean())


def oznacz_styl(T: list[dict], obraz: Path) -> None:
    """Mierzy na obrazie strony pochylenie i grubość pisma każdego wyrazu i dopisuje tokenom cechy „kur” (kursywa)
    oraz „pog” (pogrubienie). Liczy się odchylenie od reszty strony, więc lekki skos skanu nie przeszkadza.
    Wyróżnienie zaczyna się i kończy na wyrazie zmierzonym pewnie; krótkie wyrazy przejmują styl sąsiadów."""
    import numpy as np
    from PIL import Image
    if not T or not obraz.exists():
        return
    szary = Image.open(obraz).convert("L")
    litery: Counter = Counter()                        # ile liter i cyfr stoi w każdej ramce wyrazu
    for t in T:
        n = sum(ch.isalnum() for ch in t["t"])
        if t.get("box2"):                              # wyraz przeniesiony: dwie ramki, w dwóch wierszach
            litery[tuple(t["box"])] += min(n, t["podzial"])
            litery[tuple(t["box2"])] += max(0, n - t["podzial"])
        else:
            litery[tuple(t["box"])] += n
    wysokosci = sorted(r[3] - r[1] for r in litery)
    f = max(1, min(4, round(48 / max(8, wysokosci[len(wysokosci) // 2]))))    # drobne pismo: pomiar na powiększeniu
    if f > 1:
        szary = szary.resize((szary.width * f, szary.height * f), Image.LANCZOS)
    tusz = np.asarray(szary) < 140
    pomiary = {}
    for (x0, y0, x1, y1), n in litery.items():
        if n:
            pomiary[(x0, y0, x1, y1)] = pomiar_slowa(tusz[max(0, y0 * f - 2):y1 * f + 2, max(0, x0 * f - 2):x1 * f + 2])
    dlugie = [r for r, n in litery.items() if n >= 4 and pomiary.get(r)]
    if len(dlugie) < 5:
        return
    s0 = float(np.median([pomiary[r][0] for r in dlugie]))
    g0 = float(np.median([pomiary[r][2] for r in dlugie]))

    def ramka(t: dict) -> tuple:                       # ta część wyrazu, która ma więcej liter
        if t.get("box2") and litery[tuple(t["box2"])] > litery[tuple(t["box"])]:
            return tuple(t["box2"])
        return tuple(t["box"])

    def stan_kursywy(t: dict) -> int | None:           # 3 = pewna także w pojedynkę, 2 = pewna, 1 = możliwa, 0 = nie
        p, n = pomiary.get(ramka(t)), litery[ramka(t)]
        if not p:
            return None
        s, zysk = p[0] - s0, p[1]
        if n >= 4 and s >= KURSYWA_MOCNA[0] and zysk >= KURSYWA_MOCNA[1]:
            return 3
        if n >= 4 and s >= KURSYWA_PEWNA[0] and zysk >= KURSYWA_PEWNA[1]:
            return 2
        return 1 if s >= KURSYWA_SLABA else 0

    def stan_pogrubienia(t: dict) -> int | None:
        p, n = pomiary.get(ramka(t)), litery[ramka(t)]
        if not p:
            return None
        g = p[2] / g0
        if n >= 3 and g >= POGRUBIENIE[1]:
            return 3
        if n >= 3 and g >= POGRUBIENIE[0]:
            return 2
        return 1 if g >= POGRUBIENIE[2] else 0

    for cecha, ocena in (("kur", stan_kursywy), ("pog", stan_pogrubienia)):
        stan = [ocena(t) for t in T]                   # None = sama interpunkcja: nie przerywa ciągu
        i = 0
        while i < len(T):
            if stan[i] == 0:
                i += 1
                continue
            j = i
            while j < len(T) and stan[j] != 0 and bool(T[j].get("prz")) == bool(T[i].get("prz")):
                j += 1
            pewne = [k for k in range(i, j) if stan[k] and stan[k] >= 2]
            ile = len({ramka(T[k]) for k in pewne})
            if ile >= 2 or any(stan[k] == 3 for k in pewne):
                a, b = pewne[0], pewne[-1]
                while a > i and stan[a - 1]:           # przyległe krótkie wyrazy i znaki przyklejone do wyrazów
                    a -= 1
                while b + 1 < j and stan[b + 1]:
                    b += 1
                for k in range(a, b + 1):
                    T[k][cecha] = True
            i = max(j, i + 1)


# ----------------------------------------------------------------------------- 4. słownik i zasady rozstrzygania
class Slownik:
    """Sprawdzanie słów w słownikach aspell (słowo jest poprawne, jeśli zna je którykolwiek z języków).
    Bez aspella wszystko uchodzi za poprawne — wtedy jest więcej miejsc do ręcznego sprawdzenia."""

    def __init__(self, jezyki=("pl",)):
        self.jezyki = tuple(jezyki)
        self.pamiec: dict[str, bool] = {}
        self.dziala = shutil.which("aspell") is not None

    def przygotuj(self, slowa) -> None:
        nowe = sorted({c for s in slowa for c in re.split("[" + LACZNIKI + MIEKKI + "]", s)
                       if c and c not in self.pamiec and not c.isdigit() and len(c) > 1})
        if not nowe:
            return
        dobre: set[str] = set()
        udane = 0
        if self.dziala:
            for j in self.jezyki:
                try:
                    r = subprocess.run(["aspell", "-l", j, "--encoding=utf-8", "list"], input="\n".join(nowe),
                                       capture_output=True, text=True, timeout=120)
                except Exception:
                    continue
                if r.returncode == 0:
                    udane += 1
                    dobre |= set(nowe) - set(r.stdout.split())
        if not udane:
            self.dziala = False
            dobre = set(nowe)
        for s in nowe:
            self.pamiec[s] = s in dobre

    def ok(self, slowo: str) -> bool:
        czesci = [c for c in re.split("[" + LACZNIKI + MIEKKI + "]", slowo) if c and not c.isdigit() and len(c) > 1]
        self.przygotuj(czesci)
        return all(self.pamiec.get(c, True) for c in czesci)


def tylko_znaki(k: tuple) -> bool:
    return all(not RE_W.search(x) for x in k)


def slowa(k: tuple) -> list[str]:
    return [x for x in k if RE_W.search(x)]


def poprawne(k: tuple, sl: Slownik) -> bool:
    return all(sl.ok(x) for x in slowa(k))


def rozni_diakr(a: tuple, b: tuple) -> bool:
    return (len(a) == len(b) and a != b
            and all(x.translate(OGONKI).lower() == y.translate(OGONKI).lower() for x, y in zip(a, b)))


def odleglosc(x: str, y: str) -> int:
    """Odległość edycyjna dwóch napisów."""
    poprz = list(range(len(y) + 1))
    for i, cx in enumerate(x, 1):
        biez = [i]
        for j, cy in enumerate(y, 1):
            biez.append(min(poprz[j] + 1, biez[j - 1] + 1, poprz[j - 1] + (cx != cy)))
        poprz = biez
    return poprz[-1]


def regula_przecinka(warianty: list[tuple], poprz: str, nast: str, nast_akapit: bool) -> str | None:
    """Spór przecinek/kropka. Kropka przed małą literą nie zdarza się poza skrótami, więc wygrywa przecinek;
    przed nowym akapitem wygrywa kropka."""
    niepuste = [k for k in warianty if k]
    if (len(niepuste) < 2 or any(len(k) != 1 or k[0] not in ",." for k in niepuste)
            or len({k[0] for k in niepuste}) != 2):
        return None
    if nast_akapit:
        return "."
    if nast and nast[0].islower() and len(poprz) > 1 and not poprz.isdigit() and poprz not in SKROTY:
        return ","
    licz = Counter(k[0] for k in niepuste).most_common()
    return None if licz[0][1] == licz[1][1] else licz[0][0]


def decyzja(a, b, c, poprz: str, nast: str, sl: Slownik, nast_akapit: bool = False) -> tuple[str, bool, str]:
    """Rozstrzyga jedno miejsce sporne (patrz glosowanie) i pilnuje znaków specjalnych: gwiazdka odsyłacza, „§” itp.
    nie mogą zniknąć po cichu. Jeśli zwycięski odczyt gubi taki znak, miejsce trafia do ręcznego sprawdzenia."""
    kto, flaga, powod = glosowanie(a, b, c, poprz, nast, sl, nast_akapit)
    znaki = {n: Counter(x for x in k if x in SPECJALNE or indeks(x)) for n, k in (("T", a), ("Q", b), ("M", c)) if k is not None}
    for n in "TQM":
        if n in znaki and n != kto and znaki[n] - znaki[kto] and not znaki[kto] - znaki[n]:
            # znak widzą dwa główne silniki albo jeden z nich: podpowiedzią jest odczyt ze znakiem;
            # znak widzi tylko MinerU: podpowiedź zostaje, ale człowiek ma to zobaczyć
            return (kto if n == "M" else n), True, (powod if flaga else "znak-specjalny")
    return kto, flaga, powod


def glosowanie(a, b, c, poprz: str, nast: str, sl: Slownik, nast_akapit: bool = False) -> tuple[str, bool, str]:
    """Rozstrzyga jedno miejsce sporne.

    a, b, c — odczyty Tesseracta, Qwen i MinerU jako krotki kluczy (None = silnik nie ma tej strony).
    Zwraca (który silnik wygrywa, czy pokazać człowiekowi, powód).
    Tesseract i Qwen są głównymi świadkami (mylą się w zupełnie różny sposób), MinerU rozstrzyga remisy.
    """
    obecne = {n: k for n, k in (("T", a), ("Q", b), ("M", c)) if k is not None}
    if len(obecne) == 1:
        return next(iter(obecne)), False, "jeden-silnik"
    znak = regula_przecinka(list(obecne.values()), poprz, nast, nast_akapit)
    if znak:
        for n in "TQM":
            if obecne.get(n) == (znak,):
                return n, False, "przecinek-kropka"
    if a is None or b is None:                       # brak jednego z głównych silników
        (n1, k1), (n2, k2) = list(obecne.items())[:2]
        if k1 == k2:
            return n1, False, "zgodne"
        if rozni_diakr(k1, k2) and poprawne(k1, sl) != poprawne(k2, sl):
            return (n1 if poprawne(k1, sl) else n2), False, "ogonki-słownik"
        return ("Q" if "Q" in obecne else n1), True, "dwa-odczyty"
    if a == b:
        return ("T" if a else "Q"), False, "zgodne"
    if c is not None and c == b:                     # Qwen + MinerU przeciw Tesseractowi
        if not a or tylko_znaki(a) or not poprawne(a, sl):
            return "Q", False, "Q+M"
        if rozni_diakr(a, b):
            return "T", True, "ogonki"
        if not slowa(b):
            if all(len(x) <= 2 for x in slowa(a)):
                return "Q", False, "śmieci"
            return "Q", True, "tylko-Tesseract"
        return "Q", True, "Q+M-przeciw-T"
    if c is not None and c == a:                     # Tesseract + MinerU przeciw Qwen
        if rozni_diakr(a, b):
            pa, pb = poprawne(a, sl), poprawne(b, sl)
            if pa != pb:
                return ("T" if pa else "Q"), False, "ogonki-słownik"
            return "T", True, "ogonki"
        if tylko_znaki(a) and tylko_znaki(b):
            if a.count('"') != b.count('"'):
                return "Q", True, "cudzysłów"
            return "T", False, "T+M"
        if poprawne(a, sl):
            return "T", False, "T+M"
        if slowa(b) and poprawne(b, sl):
            return "T", True, "nie-słowo"
        return "T", False, "T+M"
    # trzy różne odczyty albo brak MinerU
    if c is not None and not rozni_diakr(a, b):
        if rozni_diakr(b, c) and poprawne(b, sl):    # MinerU czyta jak Qwen, tylko gubi polskie znaki
            if not a or tylko_znaki(a) or not poprawne(a, sl):
                return "Q", False, "Q+M"
            return "Q", True, "Q+M-przeciw-T"
        if rozni_diakr(a, c) and poprawne(a, sl):    # MinerU czyta jak Tesseract, tylko gubi polskie znaki
            return "T", False, "T+M"
    if rozni_diakr(a, b):
        pa, pb = poprawne(a, sl), poprawne(b, sl)
        if pa != pb:
            return ("T" if pa else "Q"), False, "ogonki-słownik"
    domyslny = "Q" if (poprawne(b, sl) or not poprawne(a, sl)) else "T"
    if c is not None and a and b:                    # podpowiedź: ten z głównych odczytów, który jest bliższy MinerU
        da, db = odleglosc(" ".join(a), " ".join(c)), odleglosc(" ".join(b), " ".join(c))
        if da < db and poprawne(a, sl):
            domyslny = "T"
        elif db < da and poprawne(b, sl):
            domyslny = "Q"
    if c is not None and a and b and not c and not poprawne(a, sl) and not poprawne(b, sl):
        domyslny = "M"                               # dwa różne nie-słowa, MinerU nie widzi tu nic: pieczątka albo plama
    return domyslny, True, ("trzy-odczyty" if c is not None else "dwa-odczyty")


def ustal_forme(formy: list[str], sl: Slownik) -> str:
    """Z zapisów tego samego wyrazu różniących się łącznikami wybiera jeden (głosowanie, potem słownik)."""
    baza = klucz(formy[0])
    if not RE_W.search(baza) or not any(ch in f for f in formy for ch in LACZNIKI + MIEKKI):
        return formy[0]

    def pozycje(f: str) -> dict[int, str]:
        poz, n = {}, 0
        for ch in f:
            if ch in LACZNIKI:
                poz[n] = "-"
            elif ch == MIEKKI:
                poz[n] = "?"
            else:
                n += 1
        return poz

    mapy = [pozycje(f) for f in formy]
    kandydaci = sorted({p for m in mapy for p in m})
    wybrane = []
    for nr, p in enumerate(kandydaci):
        tak = sum(1 for m in mapy if m.get(p) == "-")
        nie = sum(1 for m in mapy if p not in m)
        lewy = kandydaci[nr - 1] if nr else 0
        prawy = kandydaci[nr + 1] if nr + 1 < len(kandydaci) else len(baza)
        if any(m.get(p) == "?" for m in mapy):             # któryś silnik widział tu koniec wiersza
            if not sl.ok(baza[lewy:prawy]) and tak >= nie:
                wybrane.append(p)
        elif tak > nie or (tak == nie and not sl.ok(baza[lewy:prawy])):
            wybrane.append(p)
    out, n = [], 0
    for ch in baza:
        if n in wybrane:
            out.append("-")
        out.append(ch)
        n += 1
    return "".join(out)


# ----------------------------------------------------------------------------- 5. porównanie silników
def wyrownaj(kt: list[str], kx: list[str]):
    """Dopasowuje dwa ciągi kluczy. Zwraca mapy granic (L, R), mapę tokenów zgodnych i bloki różnic."""
    ops = difflib.SequenceMatcher(None, kt, kx, autojunk=False).get_opcodes()
    lewa = [10 ** 9] * (len(kt) + 1)
    prawa = [-1] * (len(kt) + 1)
    rowne: dict[int, int] = {}
    for tag, i1, i2, j1, j2 in ops:
        for pos, j in ((i1, j1), (i2, j2)):
            lewa[pos] = min(lewa[pos], j)
            prawa[pos] = max(prawa[pos], j)
        if tag == "equal":
            for d in range(i2 - i1):
                rowne[i1 + d] = j1 + d
                lewa[i1 + d] = min(lewa[i1 + d], j1 + d)
                prawa[i1 + d] = max(prawa[i1 + d], j1 + d)
    return lewa, prawa, rowne, [(i1, i2) for tag, i1, i2, j1, j2 in ops if tag != "equal"]


def popraw_gwiazdki(T: list[dict], inne: list[list[dict]]) -> list[dict]:
    """Tesseract czyta cudzysłów zamykający często jako „*” przyklejoną do wyrazu. Gwiazdka Tesseracta zostaje
    gwiazdką, jeśli w tym miejscu gwiazdkę widzi też inny silnik albo jeśli stoi osobno (tak drukuje się odsyłacze
    do przypisów); staje się cudzysłowem, gdy inny silnik widzi tam cudzysłów albo gdy jest przyklejona do wyrazu
    i nikt jej nie potwierdza."""
    gdzie = [i for i, t in enumerate(T) if t["t"] == "*"]
    if not gdzie:
        return T
    kt = [klucz(t["t"]) for t in T]
    werdykt: dict[int, set] = {i: set() for i in gdzie}
    for X in inne:
        kx = [klucz(t["t"]) for t in X]
        lewa, prawa, rowne, bloki = wyrownaj(kt, kx)
        for i in gdzie:
            if i in rowne:
                werdykt[i].add("gwiazdka")
                continue
            blok = next(((a, b) for a, b in bloki if a <= i < b), None)
            if blok is None:
                continue
            a, b = blok
            obce = kx[lewa[a]:prawa[b]]
            if obce.count("*") >= kt[a:b].count("*"):
                werdykt[i].add("gwiazdka")
            elif obce.count('"') > kt[a:b].count('"'):
                werdykt[i].add("cudzysłów")
    T = list(T)
    for i in gdzie:
        z_nawiasem = i + 1 < len(T) and T[i + 1]["t"] == ")" and not T[i + 1]["sp"]      # „*)” to zapis odsyłacza
        if werdykt[i] == {"cudzysłów"} or (not werdykt[i] and not T[i]["sp"] and not z_nawiasem):
            T[i] = dict(T[i], t='"')
    return T


def strefa_wg_mineru(T: list[dict], M: list[dict]) -> list[dict]:
    """MinerU sam oznacza blok przypisów na stronie. Gdy Tesseract nie wykrył strefy przypisów, a blok MinerU jest
    końcówką strony i zaczyna się w wierszu, który ma choć jedną cechę początku przypisu — przyjmujemy go."""
    rowne = wyrownaj([klucz(t["t"]) for t in T], [klucz(t["t"]) for t in M])[2]
    w_bloku = [x for x in sorted(rowne) if M[rowne[x]].get("prz")]
    if len(w_bloku) < 2:
        return T
    start = w_bloku[0]
    while start > 0 and T[start - 1]["ln"] == T[start]["ln"]:
        start -= 1
    poza = [x for x in rowne if x >= start and not M[rowne[x]].get("prz")]
    if start == 0 or not T[start].get("wsk") or len(poza) > 0.1 * len(w_bloku):
        return T
    T = T[:start] + [dict(t, prz=True, nag=False) for t in T[start:]]
    T[start]["par"] = True
    return T


def scal_strone(strona: str, T: list[dict], Q, M, sl: Slownik, dokument: bool = False) -> tuple[list[dict], Counter]:
    """Łączy odczyty trzech silników w ciąg segmentów: pewnych tokenów i miejsc spornych (flag).

    Każdy segment pamięta, które tokeny Tesseracta zastępuje (ta, tb) — tryb dokumentu potrzebuje tego,
    żeby postawić tekst w tym samym miejscu strony. Tokeny wynikowe dziedziczą po Tesseracie cechy widoczne
    tylko na obrazie: strefę przypisów („prz”), kursywę („kur”) i pogrubienie („pog”)."""
    T = popraw_gwiazdki(T, [X for X in (Q, M) if X is not None])
    if not dokument and M is not None and not any(t.get("prz") for t in T) and any(t.get("prz") for t in M):
        T = strefa_wg_mineru(T, M)
    kt = [klucz(t["t"]) for t in T]
    inne = {}
    for n, X in (("Q", Q), ("M", M)):
        if X is not None:
            kx = [klucz(t["t"]) for t in X]
            inne[n] = (X, kx) + wyrownaj(kt, kx)
    sl.przygotuj(kt + [k for v in inne.values() for k in v[1]])
    regiony: list[list[int]] = []
    for a, b in sorted({blok for v in inne.values() for blok in v[5]}):
        if regiony and a <= regiony[-1][1]:
            regiony[-1][1] = max(regiony[-1][1], b)
        else:
            regiony.append([a, b])
    staty: Counter = Counter()
    segmenty: list[dict] = []
    nr_flagi = 0
    znane = {k for v in inne.values() for k in v[1]}               # wszystko, co na tej stronie widzą Qwen lub MinerU

    def cechy(wzor: dict) -> dict:
        return {c: True for c in CECHY if wzor.get(c)}

    def poczatek_strefy(i: int) -> bool:                           # pierwszy token przypisów na dole strony
        return i < len(T) and bool(T[i].get("prz")) and not (i > 0 and T[i - 1].get("prz"))

    def akapit(i: int) -> bool:
        if T[i].get("prz") or T[i].get("twardy"):                  # w przypisach i przy wierszach wciętych
            return T[i]["par"]                                     # decyduje układ wierszy na skanie
        glosy = [T[i]["par"]]
        if i > 0:
            glosy += [v[0][v[4][i]]["par"] for v in inne.values() if i in v[4]]
        return T[i]["par"] if len(glosy) == 2 else sum(glosy) * 2 > len(glosy)

    def odstep(i: int) -> bool:
        glosy = [T[i]["sp"]] + [v[0][v[4][i]]["sp"] for v in inne.values() if i in v[4]]
        return sum(glosy) >= 2 if len(glosy) == 3 else T[i]["sp"]

    def wariant(n: str, a: int, b: int) -> list[dict] | None:
        if n == "T":
            return T[a:b]
        if n not in inne:
            return None
        X, _, lewa, prawa, _, _ = inne[n]
        return X[lewa[a]:prawa[b]]

    def wyjscie(toks: list[dict], a: int, b: int, formy_extra: list[str] | None = None) -> list[dict]:
        """Tokeny wynikowe dla miejsca [a, b) w osi Tesseracta: forma, odstęp, akapit, nagłówek i cechy z obrazu."""
        out = []
        for d, t in enumerate(toks):
            forma = ustal_forme([t["t"]] + (formy_extra or []), sl) if len(toks) == 1 else ustal_forme([t["t"]], sl)
            nowy = {"t": forma, "sp": t["sp"], "par": bool(not T and t["par"]),
                    "nag": T[a]["nag"] if b > a else bool(not T and t["nag"])}
            if b > a:
                nowy.update(cechy(T[min(a + d, b - 1)]))
            else:                                                  # wstawka między dwoma tokenami Tesseracta
                lewy = T[a - 1] if a > 0 else {}
                prawy = T[a] if a < len(T) else {}
                for c in ("kur", "pog"):
                    if lewy.get(c) and prawy.get(c):
                        nowy[c] = True
                if lewy.get("prz") or (prawy.get("prz") and (odsylacz(toks[0]["t"]) or toks[0]["t"].isdigit())):
                    nowy["prz"] = True                             # np. znak przypisu, którego Tesseract nie odczytał
            out.append(nowy)
        if out and b > a:
            out[0]["par"] = akapit(a)
            for d in range(1, b - a):
                if T[a + d]["par"]:
                    out[min(d, len(out) - 1)]["par"] = True
        elif out and out[0].get("prz") and poczatek_strefy(a):
            out[0]["par"] = True
        return out

    def box(a: int, b: int) -> list[int]:
        bx = [t["box"] for t in (T[a:b] or T[max(0, a - 1):a + 1])]
        return [min(x[0] for x in bx), min(x[1] for x in bx), max(x[2] for x in bx), max(x[3] for x in bx)] if bx else [0, 0, 1, 1]

    def dopisz(toks: list[dict], a: int, b: int, kto: str) -> None:
        if kto == "T" and len(toks) == b - a:                  # tokeny Tesseracta zostają każdy na swoim miejscu
            for d, t in enumerate(toks):
                segmenty.append({"tok": t, "ta": a + d, "tb": a + d + 1})
        elif not toks:
            if b > a:
                segmenty.append({"pusty": True, "ta": a, "tb": b})     # odczyt Tesseracta odrzucony
        else:
            for d, t in enumerate(toks):
                segmenty.append({"tok": t, "ta": a if d == 0 else b, "tb": b})

    def rozstrzygnij(a: int, b: int, war: dict) -> None:
        nonlocal nr_flagi
        if not dokument and war.get("T") and len(war["T"]) == b - a:
            # sporne miejsce sięga w strefę przypisów, którą widzi tylko Tesseract (np. plama tuż nad przypisem):
            # o tym, co nad strefą, rozstrzyga głosowanie, a etykietę przypisu bierze się z Tesseracta
            k = next((i for i, t in enumerate(war["T"]) if t.get("prz")), None)
            if k and not any(t.get("prz") for n, v in war.items() if n != "T" and v for t in v):
                rozstrzygnij(a, a + k, {**war, "T": war["T"][:k]})
                dopisz(wyjscie(war["T"][k:], a + k, b), a + k, b, "T")
                return
        klucze = {n: (tuple(klucz(t["t"]) for t in v) if v is not None else None) for n, v in war.items()}
        kto, flaga, powod = decyzja(klucze["T"], klucze.get("Q"), klucze.get("M"),
                                    kt[a - 1] if a > 0 else "", kt[b] if b < len(kt) else "", sl,
                                    b < len(T) and akapit(b) and not poczatek_strefy(b))
        plamy = {n for n, k in klucze.items() if k and NIECZYT in k}
        if plamy:                                                  # któryś silnik widzi plamę zamiast litery
            czyste = [n for n in "TQM" if klucze.get(n) and n not in plamy]
            if not czyste:                                         # same plamy (ozdobnik, brud): nic do tekstu
                staty["plama"] += 1
                if b > a:
                    segmenty.append({"pusty": True, "ta": a, "tb": b})
                return
            if flaga or kto in plamy:
                flaga, powod = True, "nieczytelne"
                if kto in plamy and slowa(klucze[czyste[0]]) and poprawne(klucze[czyste[0]], sl):
                    kto = czyste[0]
                elif kto not in plamy and len(plamy) >= 2 and not (slowa(klucze[kto]) and poprawne(klucze[kto], sl)):
                    kto = min(plamy)                               # dwa silniki widzą plamę, trzeci — nie-słowa: nic
        staty[powod] += 1
        zgodne = [v[0]["t"] for n, v in war.items() if v is not None and len(v) == 1 and n != kto
                  and klucze[n] == klucze[kto]]
        if not flaga:
            dopisz(wyjscie(war[kto], a, b, zgodne), a, b, kto)
            return
        nr_flagi += 1
        segmenty.append({"flaga": f"{strona}-{nr_flagi}", "powod": powod, "wybor": kto, "box": box(a, b), "ta": a, "tb": b,
                         "warianty": {n: wyjscie(v, a, b) for n, v in war.items() if v is not None}})

    def po_tokenie(a: int, b: int, war: dict) -> None:
        """Miejsce, w którym silniki się różnią: przy równej liczbie tokenów głosowanie token po tokenie."""
        if len({len(v) for v in war.values() if v is not None}) == 1 and b - a >= 1:
            for d in range(b - a):
                rozstrzygnij(a + d, a + d + 1, {n: (v[d:d + 1] if v is not None else None) for n, v in war.items()})
        else:
            rozstrzygnij(a, b, war)

    def zgodny(x: int, koniec: int) -> None:
        """Token, co do którego wszyscy są zgodni (następny uzgodniony token ma numer mniejszy niż koniec)."""
        nonlocal nr_flagi
        formy = [T[x]["t"]] + [v[0][v[4][x]]["t"] for v in inne.values() if x in v[4]]
        tok = {"t": ustal_forme(formy, sl), "sp": odstep(x), "par": akapit(x), "nag": T[x]["nag"], **cechy(T[x])}
        podejrzenie = None
        if 0 < x and x + 1 < koniec and not dokument and not poczatek_strefy(x + 1):
            if kt[x] == "," and akapit(x + 1) and kt[x + 1][:1].isupper():
                podejrzenie = ("koniec-akapitu", ".")
            elif (kt[x] == "." and kt[x + 1][:1].islower() and not akapit(x + 1) and len(kt[x - 1]) > 1
                  and not kt[x - 1].isdigit() and kt[x - 1] not in SKROTY):
                podejrzenie = ("kropka-mała-litera", ",")
        if podejrzenie:
            nr_flagi += 1
            staty[podejrzenie[0]] += 1
            segmenty.append({"flaga": f"{strona}-{nr_flagi}", "powod": podejrzenie[0], "wybor": "R", "box": T[x]["box"],
                             "ta": x, "tb": x + 1, "etykiety": ETYKIETY_REGULY,
                             "warianty": {"T": [tok], "R": [dict(tok, t=podejrzenie[1])]}})
        else:
            segmenty.append({"tok": tok, "ta": x, "tb": x + 1})

    i = 0
    koncowy = [] if regiony and regiony[-1] == [len(T), len(T)] else [[len(T), len(T)]]
    for a, b in regiony + koncowy:
        for x in range(i, a):
            zgodny(x, a)
        if a == b == len(T) and not any(v[3][a] > v[2][a] for v in inne.values()):
            break
        war = {n: wariant(n, a, b) for n in "TQM"}
        dlugosci = {len(v) for v in war.values() if v is not None}
        puste = [n for n in "QM" if war[n] is not None and not war[n]]
        if dokument and max(dlugosci) > 6:                         # duży rozjazd = inna kolejność czytania bloków
            staty["układ"] += 1
            poprz_ok = True
            for d in range(a, b):                                  # zostaje Tesseract, ale bez śmieci (np. wykropkowań
                k = kt[d]                                          # odczytanych jako cyfry), których nie zna żaden inny silnik
                if RE_W.search(k):
                    poprz_ok = k in znane or (len(k) >= 4 and not any(ch.isdigit() for ch in k) and sl.ok(k))
                if poprz_ok:
                    dopisz(wyjscie(T[d:d + 1], d, d + 1), d, d + 1, "T")
                else:
                    segmenty.append({"pusty": True, "ta": d, "tb": d + 1})
        elif not dokument and len(inne) == 2 and len(puste) == 1 and b - a >= 4:
            # Jeden silnik nie ma tu nic (opuścił wiersz albo przypis): zostają dwa odczyty, porównywane słowo po słowie.
            pusty = puste[0]
            drugi = "M" if pusty == "Q" else "Q"
            X, _, lewa, prawa, _, bloki = inne[drugi]
            staty["pominięte przez " + NAZWY[pusty]] += 1
            x = a
            for p, q in [blok for blok in bloki if a <= blok[0] and blok[1] <= b]:
                for y in range(x, p):
                    zgodny(y, p)
                po_tokenie(p, q, {"T": T[p:q], drugi: X[lewa[p]:prawa[q]], pusty: None})
                x = q
            for y in range(x, b):
                zgodny(y, b)
        elif a == b and war["Q"] and war["M"] and not dokument:
            # Tekst, którego Tesseract nie widzi wcale: Qwen i MinerU porównane między sobą, kawałek po kawałku.
            # Zostaje to, co widzą oba; dopisek jednego modelu (np. zmyślona stopka na stronie tytułowej) odpada.
            kq, km = [klucz(x["t"]) for x in war["Q"]], [klucz(x["t"]) for x in war["M"]]
            for _, i1, i2, j1, j2 in difflib.SequenceMatcher(None, kq, km, autojunk=False).get_opcodes():
                rozstrzygnij(a, a, {"T": [], "Q": war["Q"][i1:i2], "M": war["M"][j1:j2]})
        else:
            po_tokenie(a, b, war)
        i = b
    if not dokument:
        segmenty = potwierdz_odsylacze(segmenty, T, inne, staty)
        widoczne = [sg["tok"] for sg in segmenty if "tok" in sg and sg["tok"]["t"] != NIECZYT]
        widoczne += [t for sg in segmenty if "flaga" in sg for t in sg["warianty"].get(sg["wybor"]) or []]
        if not T and 0 < len(widoczne) <= 10:
            # Tesseract strony nie odczytał (duże, rzadkie pismo), a reszta widzi kilka wyrazów: strona tytułowa
            # części albo rozdziału — tekst idzie jako nagłówek, od nowego akapitu
            for sg in segmenty:
                for t in ([sg["tok"]] if "tok" in sg else [t for v in sg.get("warianty", {}).values() for t in v]):
                    t["nag"] = True
            if widoczne:
                widoczne[0]["par"] = True
    return segmenty, staty


def potwierdz_odsylacze(segmenty: list[dict], T: list[dict], inne: dict, staty: Counter) -> list[dict]:
    """Przypisy numerowane: cyfrę w indeksie górnym czyta zwykle tylko Qwen, a Tesseract widzi w tym miejscu „?”, „!”
    albo „*”. Jeżeli na dole tej samej strony jest przypis o tym numerze, odsyłacz uznajemy za pewny — bez pytania
    człowieka. Tak samo spór o sam zapis znaku na początku przypisu („1)”, „¹)”, „*)”) niczego nie zmienia w treści."""
    zs = next((i for i, t in enumerate(T) if t.get("prz")), None)
    if zs is None:
        return segmenty
    zrodla = [T[zs:]]
    for X, _, lewa, _, _, _ in inne.values():
        k = zs
        while k > 0 and lewa[k] > len(X):
            k -= 1
        zrodla.append(X[lewa[k] if lewa[k] <= len(X) else 0:])
    numery: set[str] = set()
    for X in zrodla:
        for i, t in enumerate(X):
            if (i == 0 or t["par"]) and (indeks(t["t"]) or (t["t"].isdigit() and len(t["t"]) <= 2)):
                dalej = [x["t"] for x in X[i + 1:i + 3]]
                if dalej[:1] == [")"] or (len(dalej) == 2 and dalej[0] in ("!", "?", "'") and dalej[1] == ")"):
                    numery.add(t["t"].translate(Z_INDEKSU))

    def znak_etykiety(t: str) -> bool:                   # znak przypisu, cyfra albo śmieć interpunkcyjny — żadnych liter
        return len(t) <= 2 and not any(ch.isalpha() for ch in t)

    out: list[dict] = []
    for seg in segmenty:
        wybor = None
        if "flaga" in seg:
            war = seg["warianty"]
            w_strefie = any(x.get("prz") for v in war.values() for x in v)
            if not w_strefie and numery:
                wybor = next((n for n in "QMT" if n in war and any(
                    indeks(x["t"]) and x["t"].translate(Z_INDEKSU) in numery for x in war[n])), None)
            elif (w_strefie and any(v and v[0]["par"] for v in war.values())
                  and all(znak_etykiety(x["t"]) for v in war.values() for x in v)
                  and any(odsylacz(x["t"]) or x["t"].isdigit() for v in war.values() for x in v)):
                def czysty(n: str, cyfry: bool) -> bool:         # wariant złożony z samego znaku przypisu
                    return n in war and bool(war[n]) and all(
                        (x["t"].translate(Z_INDEKSU).isdigit() if cyfry else x["t"] in ZNAKI_PRZYPISU) for x in war[n])
                wybor = next((n for cyfry in (True, False) for n in "QMT" if czysty(n, cyfry)), seg["wybor"])
        if wybor is None:
            out.append(seg)
            continue
        staty[seg["powod"]] -= 1
        staty["odsyłacz-potwierdzony"] += 1
        toks = seg["warianty"][wybor]
        if not toks and seg["tb"] > seg["ta"]:
            out.append({"pusty": True, "ta": seg["ta"], "tb": seg["tb"]})
        for d, t in enumerate(toks):
            out.append({"tok": t, "ta": seg["ta"] if d == 0 else seg["tb"], "tb": seg["tb"]})
    return out


def przenies_decyzje(stare: list[dict], nowe: list[dict], decyzje: dict) -> tuple[dict, list[dict]]:
    """Po ponownym porównaniu (np. nowszą wersją programu) miejsca sporne mogą wypaść inaczej i dostać inne numery.
    Przenosi wcześniejsze decyzje człowieka na nowe miejsca sporne według położenia na stronie i odczytów silników.
    Zwraca (decyzje pod nowymi numerami, decyzje, dla których nie ma już miejsca spornego)."""
    def norm(s: str) -> str:
        return " ".join(s.split())

    def teksty(seg: dict) -> dict:
        return {n: norm(sklej(v)) for n, v in seg["warianty"].items()}

    def pokrycie(p: list, q: list) -> float:
        dx, dy = min(p[2], q[2]) - max(p[0], q[0]), min(p[3], q[3]) - max(p[1], q[1])
        if dx <= 0 or dy <= 0:
            return 0.0
        return dx * dy / max(1, min((p[2] - p[0]) * (p[3] - p[1]), (q[2] - q[0]) * (q[3] - q[1])))

    wolne = [s for s in nowe if "flaga" in s]
    out: dict = {}
    zgubione: list[dict] = []
    for seg in stare:
        d = decyzje.get(seg.get("flaga"))
        if not d:
            continue
        st = teksty(seg)
        wybrany = norm(d.get("tekst", "")) if d.get("wybor") == "wlasne" else st.get(d.get("wybor"), st.get(seg["wybor"], ""))
        najl, ocena = None, 0.0
        for kand in wolne:
            pk = pokrycie(seg["box"], kand["box"])
            if pk < 0.5:
                continue
            nt = teksty(kand)
            wspolne = [n for n in st if n in nt and n in "TQM"]
            to_samo_miejsce = bool(wspolne) and all(nt[n] == st[n] for n in wspolne)
            if (to_samo_miejsce or wybrany in nt.values()) and pk > ocena:
                najl, ocena = kand, pk
        if najl is None:
            zgubione.append({"miejsce": seg["flaga"], "powod": seg["powod"], "decyzja": wybrany, "odczyty": st, "box": seg["box"]})
            continue
        wolne.remove(najl)
        nt = teksty(najl)
        litera = d["wybor"] if nt.get(d.get("wybor")) == wybrany else next((n for n, x in nt.items() if x == wybrany), None)
        out[najl["flaga"]] = {"wybor": litera, "tekst": ""} if litera else {"wybor": "wlasne", "tekst": wybrany}
    return out, zgubione


def cmd_porownaj(args) -> None:
    pr = Praca(args.praca)
    pr.scalone.mkdir(parents=True, exist_ok=True)
    stare_decyzje = wczytaj_decyzje(pr)
    nowe_decyzje: dict = {}
    nieprzeniesione: list[dict] = []
    dok = pr.ustawienia()["tryb"] == "dokument"
    sl = Slownik(("pl", "en") if dok else ("pl",))
    if not sl.dziala:
        print("UWAGA: brak programu aspell — zasady słownikowe wyłączone, będzie więcej miejsc do sprawdzenia.")
    suma: Counter = Counter()
    braki: Counter = Counter()
    flagi = 0
    przypisy, uwagi_przypisow, wyroznienia = [], [], Counter()
    strony = pr.lista_stron()
    akapitowe = None
    if not dok:                                        # typowe wcięcie akapitu w całej książce (mediana ze stron)
        wciecia_stron = []
        for s in strony:
            tsv, info = pr.silnik("tesseract") / f"{s}.tsv", {}
            if tsv.exists():
                tokeny_tesseract(tsv, dok, info=info)
                if info.get("akapitowe"):
                    wciecia_stron.append(info["akapitowe"])
        akapitowe = sorted(wciecia_stron)[len(wciecia_stron) // 2] if wciecia_stron else None
    for s in strony:
        tsv = pr.silnik("tesseract") / f"{s}.tsv"
        if not tsv.exists():
            braki["Tesseract"] += 1
            continue
        T = tokeny_tesseract(tsv, dok, akapitowe)
        if not dok:
            oznacz_styl(T, pr.strony / f"{s}.png")
        odczyty = {}
        for n, kat, rozsz in (("Q", "qwen", ".txt"), ("M", "mineru", ".md")):
            p = pr.silnik(kat) / f"{s}{rozsz}"
            odczyty[n] = tokeny_z_tekstu(p.read_text(encoding="utf-8", errors="replace"), dok) if p.exists() else None
            if odczyty[n] is None:
                braki[NAZWY[n]] += 1
                continue
            ile = len(odczyty[n]) / max(1, len(T))
            if T and (ile > (2.5 if dok else 1.6) or (ile < 0.5 and not dok)):
                print(f"  UWAGA {s}: {NAZWY[n]} zwrócił {len(odczyty[n])} tokenów, Tesseract {len(T)} — pomijam ten odczyt "
                      "(model się zapętlił albo urwał); strona ma tylko dwa odczyty")
                odczyty[n] = None
                braki[NAZWY[n]] += 1
            elif T and not 0.7 < ile < 1.3:
                print(f"  UWAGA {s}: {NAZWY[n]} zwrócił {len(odczyty[n])} tokenów, Tesseract {len(T)} — strona do obejrzenia w całości")
        obecne = [x for x in odczyty.values() if x is not None]
        z_tekstem = [n for n, x in odczyty.items() if x]
        if not dok and obecne and ((len(T) <= 4 and not z_tekstem) or (not T and len(z_tekstem) == 1)):
            # Pusta strona: u Tesseracta najwyżej resztki szumu, a pozostałe silniki nie widzą nic — albo Tesseract nie
            # widzi nic, a tekst podaje tylko jeden model (na pustej stronie model potrafi coś zmyślić).
            if z_tekstem:
                print(f"  UWAGA {s}: Tesseract nie widzi tu tekstu, a {NAZWY[z_tekstem[0]]} podaje {len(odczyty[z_tekstem[0]])} "
                      "słów i znaków — przyjmuję, że strona jest pusta")
            T, odczyty = [], {n: (None if x is None else []) for n, x in odczyty.items()}
            suma["pusta strona"] += 1
        segmenty, staty = scal_strone(s, T, odczyty["Q"], odczyty["M"], sl, dok)
        suma += staty
        flagi += sum(1 for x in segmenty if "flaga" in x)
        plik_scalony = pr.scalone / f"{s}.json"
        if stare_decyzje and plik_scalony.exists():   # decyzje z wcześniejszej korekty idą za swoimi miejscami
            przeniesione, zgubione = przenies_decyzje(
                json.loads(plik_scalony.read_text(encoding="utf-8"))["segmenty"], segmenty, stare_decyzje)
            nowe_decyzje.update(przeniesione)
            nieprzeniesione += zgubione
        plik_scalony.write_text(json.dumps({"strona": s, "segmenty": segmenty}, ensure_ascii=False), encoding="utf-8")
        if not dok:
            toks = tokeny_strony(segmenty, {})
            glowne, wolne, dalszy, _, uw = rozdziel_przypisy(toks, s)
            ile_p = sum(1 for t in glowne if "przypis" in t) + len(wolne)
            if ile_p or dalszy:
                przypisy.append(f"{s[1:].lstrip('0')} ({ile_p})" if ile_p else f"{s[1:].lstrip('0')} (ciąg dalszy?)")
            uwagi_przypisow += uw
            for c in ("kur", "pog"):
                wyroznienia[c] += sum(1 for t in toks if t.get(c) and RE_W.search(t["t"]))
    if stare_decyzje:
        porownane = {s for s in strony if (pr.silnik("tesseract") / f"{s}.tsv").exists()}
        nowe_decyzje.update({k: v for k, v in stare_decyzje.items() if k.rsplit("-", 1)[0] not in porownane})
        if nowe_decyzje != stare_decyzje:
            shutil.copy(pr.decyzje, pr.kat / time.strftime("decyzje.kopia-%Y%m%d-%H%M%S.json"))
            pr.decyzje.write_text(json.dumps(nowe_decyzje, ensure_ascii=False, indent=0), encoding="utf-8")
        (pr.kat / "decyzje_nieprzeniesione.json").write_text(
            json.dumps(nieprzeniesione, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Decyzje z wcześniejszej korekty: {len(stare_decyzje)}, przeniesione na nowe miejsca sporne: {len(nowe_decyzje)}, "
              f"bez odpowiednika: {len(nieprzeniesione)} (program rozstrzyga te miejsca teraz sam; lista w decyzje_nieprzeniesione.json)")
    print(f"Porównano {len(strony) - braki['Tesseract']} stron. Miejsc spornych do ręcznego sprawdzenia: {flagi} "
          f"(śr. {flagi / max(1, len(strony)):.1f} na stronę).")
    for n, ile in braki.items():
        print(f"  stron bez wyniku silnika {n}: {ile}")
    rozstrzygniete = {k: v for k, v in suma.items() if k not in POWODY}
    print("  rozstrzygnięte automatycznie:", ", ".join(f"{k}: {v}" for k, v in sorted(rozstrzygniete.items(), key=lambda kv: -kv[1])))
    print("  do sprawdzenia:", ", ".join(f"{k}: {v}" for k, v in sorted(suma.items(), key=lambda kv: -kv[1]) if k in POWODY))
    if not dok:
        print(f"  przypisy dolne na stronach (liczba): {', '.join(przypisy) if przypisy else 'brak'}")
        for u in uwagi_przypisow:
            print(f"  UWAGA {u}")
        print(f"  wyrazów kursywą: {wyroznienia['kur']}, pogrubionych: {wyroznienia['pog']} "
              "(pogrubienie trafia do tekstu tylko z opcją --pogrubienie tak)")
    print(f"Następny krok:  {Path(sys.argv[0]).name} korekta {args.praca}")


# ----------------------------------------------------------------------------- 6. składanie tekstu
def wczytaj_decyzje(pr: Praca) -> dict:
    return json.loads(pr.decyzje.read_text(encoding="utf-8")) if pr.decyzje.exists() else {}


def tokeny_strony(segmenty: list[dict], decyzje: dict) -> list[dict]:
    return [t for t in tokeny_strony_surowe(segmenty, decyzje) if t["t"] != NIECZYT]


def tokeny_strony_surowe(segmenty: list[dict], decyzje: dict) -> list[dict]:
    out: list[dict] = []
    for seg in segmenty:
        if "pusty" in seg:
            continue
        if "tok" in seg:
            out.append(seg["tok"])
            continue
        d = decyzje.get(seg["flaga"])
        domyslne = seg["warianty"][seg["wybor"]]
        if d and d.get("wybor") == "wlasne":
            wlasne = [{"t": t["t"], "sp": t["sp"], "par": False, "nag": False} for t in tokeny_z_tekstu(d.get("tekst", ""))]
            wzor = (domyslne or next((v for v in seg["warianty"].values() if v), [None]))[0]
            if wlasne and wzor:
                if domyslne:
                    wlasne[0]["par"], wlasne[0]["sp"] = wzor["par"], wzor["sp"]
                for t in wlasne:
                    t["nag"] = wzor["nag"]
                    t.update({c: True for c in CECHY if wzor.get(c)})
            out += wlasne
        elif d and d.get("wybor") in seg["warianty"]:
            out += seg["warianty"][d["wybor"]]
        else:
            out += domyslne
    return out


def sklej(tokeny: list[dict], md: bool = False) -> str:
    """Tekst z tokenów, z polskimi cudzysłowami „ ”. Z md=True powstaje Markdown: *kursywa*, **pogrubienie**,
    odsyłacze do przypisów [^numer], a dosłowne gwiazdki i inne znaki Markdownu są poprzedzone ukośnikiem."""
    n = len(tokeny)
    styl = [""] * n
    if md:
        styl = [None if ("przypis" in t or not RE_W.search(t["t"]))
                else ("*" if t.get("kur") else "") + ("**" if t.get("pog") else "") for t in tokeny]
        lewy = ""
        for i in range(n):                              # interpunkcja wewnątrz wyróżnienia ma styl sąsiadów
            if styl[i] is not None:
                lewy = styl[i]
            elif "przypis" in tokeny[i]:
                lewy = ""
            else:
                prawy = next((styl[k] for k in range(i + 1, n) if styl[k] is not None or "przypis" in tokeny[k]), "")
                styl[i] = lewy if lewy == prawy else ""
        styl = [s or "" for s in styl]
    out: list[str] = []
    for i, tok in enumerate(tokeny):
        t = tok["t"]
        if "przypis" in tok:
            t = f"[^{tok.get('id', '?')}]" if md else t
        elif t == '"':
            nast = tokeny[i + 1] if i + 1 < n else None
            poprz = tokeny[i - 1]["t"] if i else ""
            otw = (nast is not None and not nast["sp"] and RE_W.search(nast["t"]) is not None
                   and (tok["sp"] or i == 0 or poprz in ("(", "—", '"')))
            t = "„" if otw else "”"
        elif md:
            t = re.sub(r"([\\*_\[\]`])", r"\\\1", t)
        poprz_styl = styl[i - 1] if i else ""
        if styl[i] != poprz_styl:
            out.append(poprz_styl)                      # zamknięcie wyróżnienia tuż za ostatnim wyrazem
        if out and tok["sp"] and i:
            out.append(" ")
        if styl[i] != poprz_styl:
            out.append(styl[i])
        out.append(t)
    if n and styl[-1]:
        out.append(styl[-1])
    return "".join(out)


def akapity(tokeny: list[dict]) -> list[list[dict]]:
    out: list[list[dict]] = []
    for i, t in enumerate(tokeny):
        if not out or t["par"] or (i > 0 and t["nag"] != tokeny[i - 1]["nag"]):
            out.append([])
        out[-1].append(t)
    return out


def poczatek_przypisu(strefa: list[dict], i: int) -> tuple[str, int, bool] | None:
    """Jeśli od tokenu i zaczyna się przypis, zwraca (znak przypisu, numer pierwszego tokenu treści, czy był nawias).
    Znak to gwiazdki/krzyżyki albo numer: cyfra w indeksie górnym lub zwykła cyfra z nawiasem albo kropką."""
    t = strefa[i]["t"]
    if not (i == 0 or strefa[i]["par"]):
        return None
    j = i + 1
    if t in ZNAKI_PRZYPISU:
        while j < len(strefa) and strefa[j]["t"] in ZNAKI_PRZYPISU and not strefa[j]["sp"]:
            j += 1
        znak = "".join(x["t"] for x in strefa[i:j])
    elif indeks(t) or (t.isdigit() and len(t) <= 2):
        znak = t.translate(NA_INDEKS)
        if (j + 1 < len(strefa) and strefa[j]["t"] in ("!", "?", "'") and not strefa[j]["sp"]
                and strefa[j + 1]["t"] == ")"):
            j += 1                                              # śmieć między cyfrą a nawiasem, np. „1!)”
        if not indeks(t) and not (j < len(strefa) and strefa[j]["t"] in (")", ".") and not strefa[j]["sp"]):
            return None                                         # zwykła liczba na początku wiersza to nie znak przypisu
    else:
        return None
    nawias = j < len(strefa) and strefa[j]["t"] == ")" and not strefa[j]["sp"]
    if nawias or (j < len(strefa) and strefa[j]["t"] == "." and not strefa[j]["sp"] and not indeks(t) and t.isdigit()):
        j += 1
    return znak, j, nawias


def rozdziel_przypisy(toks: list[dict], strona: str) -> tuple[list[dict], list[dict], list[dict], dict | None, list[str]]:
    """Dzieli tokeny strony na tekst główny i przypisy dolne.

    Zwraca: (1) tekst główny, w którym znak odsyłacza (gwiazdka albo cyfra w indeksie górnym) jest zastąpiony jednym
    tokenem niosącym treść przypisu (klucz „przypis”); (2) przypisy, dla których nie znalazł się odsyłacz;
    (3) drobny tekst z dołu strony bez znaku przypisu — zwykle ciąg dalszy przypisu z poprzedniej strony;
    (4) ostatni przypis strony; (5) uwagi dla człowieka."""
    strefa = [t for t in toks if t.get("prz")]
    glowne = [t for t in toks if not t.get("prz")]
    uwagi: list[str] = []
    przypisy: list[dict] = []
    dalszy: list[dict] = []
    i = 0
    while i < len(strefa):
        pocz = poczatek_przypisu(strefa, i)
        if pocz:
            przypisy.append({"t": pocz[0], "sp": False, "par": False, "nag": False, "przypis": [], "nawias": pocz[2]})
            i = pocz[1]
            continue
        cel = przypisy[-1]["przypis"] if przypisy else dalszy
        cel.append(strefa[i] if cel else dict(strefa[i], par=False))
        i += 1
    rozdzielniki: set[int] = set()                                     # akapit z samych gwiazdek to rozdzielnik „* * *”
    start = 0
    for k in range(1, len(glowne) + 1):
        if k == len(glowne) or glowne[k]["par"]:
            if all(x["t"] in ZNAKI_PRZYPISU for x in glowne[start:k]):
                rozdzielniki.update(range(start, k))
            start = k
    odsylacze: list[tuple[int, int, str]] = []
    i = 0
    while i < len(glowne):
        t = glowne[i]["t"]
        if t in ZNAKI_PRZYPISU and i not in rozdzielniki:
            j = i + 1
            while j < len(glowne) and glowne[j]["t"] in ZNAKI_PRZYPISU and not glowne[j]["sp"] and not glowne[j]["par"]:
                j += 1
            odsylacze.append((i, j, "".join(x["t"] for x in glowne[i:j])))
            i = j
        elif indeks(t):
            odsylacze.append((i, i + 1, t))
            i += 1
        else:
            i += 1
    if dalszy and len(odsylacze) > len(przypisy):                      # przypis, którego znaku na dole nie odczytano
        przypisy.insert(0, {"t": odsylacze[0][2], "sp": False, "par": False, "nag": False, "przypis": dalszy})
        dalszy = []
    para: dict[int, dict] = {}
    if len(odsylacze) == len(przypisy):
        para = dict(enumerate(przypisy))
    else:                                                              # liczby się nie zgadzają: łączenie po znaku
        wolne_o = list(range(len(odsylacze)))
        for p in przypisy:
            k = next((k for k in wolne_o if odsylacze[k][2] == p["t"]), None)
            if k is not None:
                para[k] = p
                wolne_o.remove(k)
    out: list[dict] = []
    i = 0
    for k, (a, b, znak) in enumerate(odsylacze):
        out += glowne[i:a]
        if k in para:
            out.append(dict(para[k], par=glowne[a]["par"]))
            if b < len(glowne) and glowne[b]["t"] == ")" and not glowne[b]["sp"] and (
                    para[k].get("nawias") or sum(x["t"] == "(" for x in glowne[max(0, a - 40):a])
                    <= sum(x["t"] == ")" for x in glowne[max(0, a - 40):a])):
                b += 1                                  # odsyłacz zapisany jako „*)” albo „¹)”: nawias nie należy do zdania
        else:
            out += glowne[a:b]
            uwagi.append(f"{strona}: znak „{znak}” w tekście, ale na dole strony nie ma do niego przypisu")
        i = b
    out += glowne[i:]
    uzyte = {id(p) for p in para.values()}
    wolne = [p for p in przypisy if id(p) not in uzyte]
    for p in wolne:
        uwagi.append(f"{strona}: przypis „{p['t']}” bez odsyłacza w tekście — dołączony za ostatnim wyrazem strony")
    return out, wolne, dalszy, (przypisy[-1] if przypisy else None), uwagi


# Napisy, które nie są tekstem książki: pieczątki bibliotek na skanach. Listę projektu ustawia „zloz --pomijaj”.
POMIJAJ = ["Biblioteka Narodowa", "BN", "Biblioteka Jagiellońska", "Biblioteka Uniwersytecka", "Biblioteka Publiczna",
           "Biblioteka Śląska", "Egzemplarz obowiązkowy"]
MIASTA = {"warszawa", "kraków", "wrocław", "poznań", "łódź", "lublin", "gdańsk", "toruń", "katowice", "szczecin"}


def oczysc_strone(glowne: list[dict], strona: str, pomijaj: list[str], uwagi: list[str]) -> list[dict]:
    """Usuwa ze strony to, co nie jest tekstem książki: akapity złożone z samych napisów pieczątek (i stojącą przy nich
    nazwę miasta), kody kreskowe i numery inwentarzowe oraz numer strony, który został na końcu strony."""
    frazy = sorted({" ".join(re.sub(r"[\W_]+", " ", f).lower().split()) for f in pomijaj if f.strip()}, key=len, reverse=True)
    wzor = re.compile(r"\b(?:" + "|".join(re.escape(f).replace(r"\ ", r"\s+") for f in frazy) + r")\b") if frazy else None
    grupy = akapity(glowne)
    out: list[dict] = []
    przy_pieczatce = False
    for nr, a in enumerate(grupy):
        tekst = sklej(a)
        goly = " ".join(re.sub(r"[\W_]+", " ", tekst).lower().split())
        if any("przypis" in t for t in a) or not goly:
            out += a
            przy_pieczatce = False
            continue
        if wzor is not None and len(goly.split()) <= 8 and wzor.search(goly) and not wzor.sub(" ", goly).strip():
            uwagi.append(f"{strona}: pominięto napis pieczątki „{tekst}”")
            przy_pieczatce = True
        elif re.fullmatch(r"\d{8,}", goly.replace(" ", "")):
            uwagi.append(f"{strona}: pominięto numer (kod kreskowy, numer inwentarzowy) „{tekst}”")
            przy_pieczatce = True
        elif przy_pieczatce and all(w in MIASTA or w.isdigit() for w in goly.split()):
            uwagi.append(f"{strona}: pominięto dopisek przy pieczątce „{tekst}”")
        elif nr == len(grupy) - 1 and nr > 0 and a[0]["par"] and re.fullmatch(r"\d{1,4}", tekst.strip()):
            uwagi.append(f"{strona}: pominięto numer na końcu strony „{tekst}” (numer strony albo sygnatura arkusza)")
        else:
            out += a
            przy_pieczatce = False
    return out


def suma_pliku(plik: Path) -> str:
    import hashlib
    return hashlib.sha256(plik.read_bytes()).hexdigest()


RE_KOLOR = re.compile(r"#[0-9a-fA-F]{6}")


def kolor_arg(w: str) -> str:
    if w == "oryginalny" or RE_KOLOR.fullmatch(w):
        return w
    raise argparse.ArgumentTypeError("kolor podaj jako #rrggbb, np. #ffffff")


def cmd_zloz(args) -> None:
    pr = Praca(args.praca)
    if pr.ustawienia()["tryb"] == "dokument":                      # dokument: strona odtworzona w układzie oryginału
        u = pr.ustawienia()
        for opcja, klucz in (("tlo", "tlo"), ("kolor_tekstu", "kolor_tekstu")):   # kolory zostają zapamiętane w projekcie
            w = getattr(args, opcja, None)
            if w is not None:
                u[klucz] = None if w == "oryginalny" else w
        (pr.kat / "ustawienia.json").write_text(json.dumps(u, ensure_ascii=False, indent=1), encoding="utf-8")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import rekonstrukcja
        rekonstrukcja.zloz_dokument(sys.modules[__name__], pr, getattr(args, "font", None) or "Liberation Sans")
        return
    plik_md, plik_sumy = pr.wynik / "ksiazka.md", pr.wynik / "ksiazka.md.suma"
    if plik_md.exists() and plik_sumy.exists() and suma_pliku(plik_md) != plik_sumy.read_text().strip():
        if not args.od_nowa:                                       # ręczne poprawki w ksiazka.md są nietykalne
            print(f"{plik_md} był poprawiany ręcznie — zostawiam go bez zmian.\n"
                  "Żeby złożyć tekst od nowa (np. po dalszej korekcie miejsc spornych), dodaj --od-nowa; "
                  "ręcznie poprawiona wersja trafi wtedy do pliku z kopią.")
            return
        kopia = pr.wynik / time.strftime("ksiazka.reczne-poprawki-%Y%m%d-%H%M%S.md")
        shutil.copy(plik_md, kopia)
        print(f"Ręcznie poprawiony tekst zapisany jako {kopia.name}")
    kursywa = getattr(args, "kursywa", "tak") != "nie"
    pogrubienie = getattr(args, "pogrubienie", "nie") == "tak"
    u = pr.ustawienia()
    if getattr(args, "pomijaj", None) is not None:     # lista napisów pieczątek zostaje zapamiętana w projekcie
        u["pomijaj"] = [f.strip() for f in args.pomijaj.split(";") if f.strip()]
        (pr.kat / "ustawienia.json").write_text(json.dumps(u, ensure_ascii=False, indent=1), encoding="utf-8")
    pomijaj = u.get("pomijaj", POMIJAJ)
    uwagi_czyszczenia: list[str] = []
    decyzje = wczytaj_decyzje(pr)
    sl = Slownik()
    (pr.wynik / "strony").mkdir(parents=True, exist_ok=True)
    wszystkie: list[dict] = []
    uwagi: list[str] = []
    nieznane: dict[str, list[str]] = {}
    wyroznione: list[str] = []
    flag, rozstrzygniete, ile_przypisow = 0, 0, 0
    oczekujace: list[dict] = []           # przypisy bez odsyłacza: staną za ostatnim wyrazem swojej strony
    ostatni: tuple[int, dict] | None = None     # (numer strony, ostatni przypis) — dla przypisu ciągnącego się dalej
    pliki = sorted(pr.scalone.glob("p*.json"), key=lambda p: int(p.stem[1:]))
    for plik in pliki:
        dane = json.loads(plik.read_text(encoding="utf-8"))
        s = dane["strona"]
        for seg in dane["segmenty"]:
            if "flaga" in seg:
                flag += 1
                rozstrzygniete += seg["flaga"] in decyzje
        toks = [dict(t) for t in tokeny_strony(dane["segmenty"], decyzje)]
        for t in toks:
            if not kursywa:
                t.pop("kur", None)
            if not pogrubienie:
                t.pop("pog", None)
        for c, nazwa in (("kur", "kursywa"), ("pog", "pogrubienie")):         # lista wyróżnień do przejrzenia
            k = 0
            while k < len(toks):
                if toks[k].get(c):
                    j = k
                    while j < len(toks) and toks[j].get(c):
                        j += 1
                    wyroznione.append(f"{s} {nazwa}: {sklej(toks[k:j])}")
                    k = j
                else:
                    k += 1
        glowne, wolne, dalszy, ost, uw = rozdziel_przypisy(toks, s)
        uwagi += uw
        glowne = oczysc_strone(glowne, s, pomijaj, uwagi_czyszczenia)
        nr_strony = int(s[1:])
        ciag_dalszy = bool(dalszy) and ostatni is not None and ostatni[0] == nr_strony - 1
        if dalszy:
            if ciag_dalszy:
                ostatni[1]["przypis"] += dalszy
                uwagi.append(f"{s}: drobny tekst na dole strony bez znaku przypisu — dołączony jako ciąg dalszy "
                             "przypisu z poprzedniej strony")
            elif len(dalszy) <= 8 and any(ch.isdigit() for t in dalszy for ch in t["t"]):
                uwagi.append(f"{s}: pominięto drobny dopisek na dole strony (sygnatura arkusza?): „{sklej(dalszy)}”")
            else:
                wolne.insert(0, {"t": "*", "sp": False, "par": False, "nag": False, "przypis": dalszy})
                uwagi.append(f"{s}: drobny tekst na dole strony bez znaku przypisu — potraktowany jako przypis "
                             "bez odsyłacza, dołączony za ostatnim wyrazem strony")
        przypisy_strony = [t for t in glowne if "przypis" in t] + wolne
        for nr, t in enumerate(przypisy_strony, 1):
            t["id"] = f"{s}-{nr}"
        ile_przypisow += len(przypisy_strony)
        if ost is not None:
            ostatni = (nr_strony, ost)
        elif ciag_dalszy and not przypisy_strony:      # przypis może ciągnąć się przez kilka stron
            ostatni = (nr_strony, ostatni[1])
        else:
            ostatni = None
        (pr.wynik / "strony" / f"{s}.txt").write_text(
            "\n\n".join([sklej(a) for a in akapity(glowne)] + [f"{t['t']} {sklej(t['przypis'])}" for t in przypisy_strony]) + "\n",
            encoding="utf-8")
        sl.przygotuj(t["t"] for t in toks)
        for t in toks:
            if RE_W.search(t["t"]) and not sl.ok(t["t"]):
                nieznane.setdefault(t["t"], []).append(s)
        # wyraz przeniesiony między stronami
        if (wszystkie and glowne and not glowne[0]["par"] and len(wszystkie) >= 2 and wszystkie[-1]["t"] in tuple(LACZNIKI)
                and not wszystkie[-1]["sp"] and RE_W.search(wszystkie[-2]["t"]) and glowne[0]["t"][0].islower()):
            wszystkie.pop()
            wszystkie[-1] = dict(wszystkie[-1], t=ustal_forme([wszystkie[-1]["t"] + MIEKKI + glowne[0]["t"]], sl))
            glowne = glowne[1:]
        wszystkie += oczekujace + glowne
        oczekujace = wolne
    wszystkie += oczekujace
    md, txt = [], []
    ostatni_akapit = None                               # miejsce ostatniego zwykłego akapitu na listach md i txt
    for a in akapity(wszystkie):
        if all(t["t"] in ZNAKI_PRZYPISU and "przypis" not in t for t in a):      # rozdzielnik „* * *”
            md.append(" ".join(t["t"] for t in a))
            txt.append(md[-1])
            continue
        if not any(RE_W.search(t["t"]) or "przypis" in t for t in a):            # sama interpunkcja: do poprzedniego akapitu
            if ostatni_akapit is not None:
                md[ostatni_akapit] += sklej(a, md=True)
                txt[ostatni_akapit] += sklej(a)
            continue
        if a[0]["nag"] and len(a) <= 5 and a[0]["t"] == "CZEŚĆ":                 # częsta pomyłka silników w tytule części
            a = [dict(a[0], t="CZĘŚĆ")] + a[1:]
        tekst = sklej(a, md=True)
        if a[0]["nag"]:
            tekst = "## " + tekst
        elif a[0].get("wers"):                          # wiersz wcięty (hasło, cytat, poezja): w Markdownie cytat
            tekst = "> " + tekst
        else:                                           # początek akapitu nie może wyglądać jak składnia Markdownu
            tekst = re.sub(r"^(\d+)([.)] )", r"\1\\\2", re.sub(r"^([#>+-])", r"\\\1", tekst))
        md.append(tekst)
        txt.append(("    " if a[0].get("wers") else "") + sklej(a))
        ostatni_akapit = len(md) - 1
        for t in a:
            if "przypis" in t:
                md.append(f"[^{t['id']}]: " + sklej(t["przypis"], md=True))
                txt.append(f"{t['t']} " + sklej(t["przypis"]))
    znaki = [t["t"] for t in wszystkie if "przypis" in t]
    if sum(indeks(z) for z in znaki) * 2 > len(znaki):          # w oryginale przypisy są numerowane cyframi
        md.insert(0, "<!-- przypisy: cyfry -->")
    plik_md.write_text("\n\n".join(md) + "\n", encoding="utf-8")
    plik_sumy.write_text(suma_pliku(plik_md), encoding="utf-8")
    (pr.wynik / "ksiazka.txt").write_text("\n\n".join(txt) + "\n", encoding="utf-8")
    raport = [f"Stron: {len(pliki)}, akapitów: {len(akapity(wszystkie))}, słów: {sum(1 for t in wszystkie if RE_W.search(t['t']))}, "
              f"przypisów dolnych: {ile_przypisow}",
              f"Miejsca sporne: {flag}, rozstrzygnięte ręcznie: {rozstrzygniete}, pozostawione z wyborem domyślnym: {flag - rozstrzygniete}"]
    raport += ["", "== Przypisy — rzeczy do sprawdzenia =="] + (uwagi or ["(nic: każdy przypis ma swój odsyłacz w tekście)"])
    raport += ["", "== Pominięte napisy spoza tekstu książki (pieczątki, numery) — sprawdź, czy słusznie =="]
    raport += uwagi_czyszczenia or ["(nic)"]
    raport += ["", "== Wyróżnienia wykryte na skanie (sprawdź, czy to rzeczywiście kursywa / pogrubienie) =="]
    raport += wyroznione or ["(brak)"]
    raport += ["", "== Wyrazy spoza słownika (nazwy własne, formy dawne albo błędy wspólne wszystkim silnikom) =="]
    raport += [f"{w}  ×{len(st)}  ({', '.join(sorted(set(st))[:6])})" for w, st in sorted(nieznane.items(), key=lambda kv: kv[0].lower())]
    (pr.wynik / "uwagi.txt").write_text("\n".join(raport) + "\n", encoding="utf-8")
    print(raport[0])
    print(raport[1])
    for u in uwagi:
        print(f"UWAGA {u}")
    print(f"Wyróżnień (kursywa{', pogrubienie' if pogrubienie else ''}): {len(wyroznione)}")
    print(f"Tekst: {plik_md}\nLista rzeczy do przejrzenia przy korekcie: {pr.wynik / 'uwagi.txt'} "
          f"({len(nieznane)} wyrazów spoza słownika)")


# ----------------------------------------------------------------------------- 7. ręczna korekta w przeglądarce
STRONA_HTML = r"""<!doctype html>
<html lang="pl"><head><meta charset="utf-8"><title>Skryba — korekta</title>
<style>
 body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f3f0e8;color:#222}
 header{background:#2d2a26;color:#f3f0e8;padding:10px 20px;display:flex;gap:24px;align-items:center;flex-wrap:wrap}
 header b{font-size:18px} main{max-width:1150px;margin:0 auto;padding:16px 20px}
 #wycinek{width:100%;border:1px solid #b9b3a5;background:#fff;border-radius:6px}
 #kontekst{font:20px/1.6 Georgia,serif;background:#fff;padding:12px 16px;border-radius:6px;border:1px solid #ddd6c6}
 mark{background:#ffe08a;padding:0 3px;border-radius:3px}
 .wariant{display:flex;gap:14px;align-items:baseline;width:100%;text-align:left;font:22px/1.4 Georgia,serif;margin:8px 0;
   padding:10px 14px;border:2px solid #b9b3a5;border-radius:8px;background:#fff;cursor:pointer}
 .wariant small{font:13px system-ui,sans-serif;color:#666;margin-left:auto;white-space:nowrap}
 .wariant.domyslny{border-style:dashed} .wariant.wybrany{border-color:#1a6b3c;background:#e3f3e8}
 kbd{font:13px ui-monospace,monospace;background:#eee;border:1px solid #bbb;border-radius:4px;padding:1px 6px}
 #wlasne{font:20px Georgia,serif;padding:8px 10px;width:60%} .pomoc{color:#555;font-size:14px} #powod{color:#7a4b00}
 button.nav{font-size:15px;padding:6px 12px}
</style></head><body>
<header><a href="/" style="color:#f3f0e8">← projekty</a><b>Korekta miejsc spornych</b><span id="licznik"></span>
 <label><input type="checkbox" id="tylko" checked> pomijaj już rozstrzygnięte</label>
 <span><button class="nav" id="wstecz">← poprzednie</button> <button class="nav" id="dalej">następne →</button></span></header>
<main>
 <p><span id="gdzie"></span> · <span id="powod"></span></p>
 <img id="wycinek" alt="wycinek skanu">
 <p id="kontekst"></p>
 <div id="warianty"></div>
 <button class="wariant" id="nic"><kbd>0</kbd><span>nic tu nie ma</span><small>pieczątka, plama, numer strony, brud</small></button>
 <p><input id="wlasne" placeholder="własna poprawka — wpisz i naciśnij Enter"></p>
 <p class="pomoc"><kbd>1</kbd> <kbd>2</kbd> <kbd>3</kbd> wybór wariantu · <kbd>0</kbd> nic tu nie ma · <kbd>Spacja</kbd> zatwierdź podpowiedź ·
  <kbd>E</kbd> własna poprawka · <kbd>←</kbd> <kbd>→</kbd> poprzednie / następne. Każdy wybór zapisuje się od razu.<br>
  Pieczątek, numerów stron i plam nie przepisuj — to nie jest tekst książki. Wybierz wtedy „nic tu nie ma”.</p>
</main>
<script>
const NAZWY={T:"Tesseract",Q:"Qwen",M:"MinerU"};
let flagi=[],decyzje={},i=0,grupy=[];
const $=id=>document.getElementById(id);
const esc=s=>s.replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
function wolna(od,krok){for(let k=od;k>=0&&k<flagi.length;k+=krok){if(!$("tylko").checked||!decyzje[flagi[k].id])return k;}return -1;}
function rysuj(){
  const zrobione=flagi.filter(f=>decyzje[f.id]).length;
  $("licznik").textContent=`rozstrzygnięte ${zrobione} z ${flagi.length}`;
  if(!flagi.length||i<0){$("gdzie").textContent=flagi.length?"Wszystkie miejsca rozstrzygnięte. Możesz zamknąć tę stronę i uruchomić krok „zloz”.":"Brak miejsc spornych.";
    $("warianty").innerHTML="";$("kontekst").innerHTML="";$("wycinek").removeAttribute("src");$("powod").textContent="";return;}
  const f=flagi[i],d=decyzje[f.id];
  $("gdzie").textContent=`Strona ${f.strona.slice(1).replace(/^0+/,"")} pliku · miejsce ${i+1} z ${flagi.length}`;
  $("powod").textContent=f.powod_opis+(f.naglowek?" · uwaga: to miejsce trafi do tekstu jako NAGŁÓWEK":"");
  $("wycinek").src="wycinek?id="+encodeURIComponent(f.id);
  const m=new Map();
  for(const s of Object.keys(f.warianty)){const t=f.warianty[s];if(!m.has(t))m.set(t,[]);m.get(t).push(s);}
  grupy=[...m.entries()].map(([tekst,sil])=>({tekst,sil}));
  const teraz=d?(d.wybor==="wlasne"?d.tekst:f.warianty[d.wybor]):f.warianty[f.wybor];
  const pokaz=t=>esc((t||"").replace(/\ufffd/g,"▒"));
  $("kontekst").innerHTML="… "+pokaz(f.przed)+" <mark>"+(teraz?pokaz(teraz):"∅")+"</mark> "+pokaz(f.po)+" …";
  $("warianty").innerHTML=grupy.map((g,k)=>{
    const wyb=d&&d.wybor!=="wlasne"&&g.sil.includes(d.wybor),dom=!d&&g.sil.includes(f.wybor);
    return `<button class="wariant${wyb?" wybrany":""}${dom?" domyslny":""}" data-k="${k}"><kbd>${k+1}</kbd><span>${!g.tekst?"∅ (nic w tym miejscu)":/^[\ufffd\s]+$/.test(g.tekst)?"▒ plama — nic do tekstu":esc(g.tekst)}</span><small>${g.sil.map(s=>(f.etykiety&&f.etykiety[s])||NAZWY[s]).join(" + ")}${dom?" · podpowiedź":""}</small></button>`;}).join("");
  $("wlasne").value=d&&d.wybor==="wlasne"?d.tekst:"";
  $("nic").className="wariant"+(d&&d.wybor==="wlasne"&&!d.tekst?" wybrany":"");
  for(const b of document.querySelectorAll("#warianty .wariant"))b.onclick=()=>wybierz(grupy[+b.dataset.k].sil[0]);
}
async function zapisz(id,wybor,tekst){
  decyzje[id]={wybor,tekst};
  await fetch("api/decyzja",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({id,wybor,tekst})});
}
async function wybierz(sil){const f=flagi[i];await zapisz(f.id,sil,"");idz(1);}
async function wlasna(){const f=flagi[i];await zapisz(f.id,"wlasne",$("wlasne").value);$("wlasne").blur();idz(1);}
function idz(krok){let k=wolna(i+krok,krok);if(k<0)k=wolna(krok>0?0:flagi.length-1,krok);i=k;rysuj();}
$("dalej").onclick=()=>{i=Math.min(flagi.length-1,i+1);rysuj();};
$("wstecz").onclick=()=>{i=Math.max(0,i-1);rysuj();};
$("tylko").onchange=rysuj;
$("nic").onclick=async()=>{const f=flagi[i];await zapisz(f.id,"wlasne","");idz(1);};
$("wlasne").addEventListener("keydown",e=>{if(e.key==="Enter")wlasna();if(e.key==="Escape")$("wlasne").blur();e.stopPropagation();});
document.addEventListener("keydown",e=>{
  if(i<0||!flagi.length)return;
  if(e.key>="1"&&e.key<="3"&&grupy[+e.key-1])wybierz(grupy[+e.key-1].sil[0]);
  else if(e.key==="0")$("nic").click();
  else if(e.key===" "){e.preventDefault();wybierz(flagi[i].wybor);}
  else if(e.key==="e"||e.key==="E"){e.preventDefault();$("wlasne").focus();}
  else if(e.key==="ArrowRight")$("dalej").click();
  else if(e.key==="ArrowLeft")$("wstecz").click();
});
fetch("api/flagi").then(r=>r.json()).then(d=>{flagi=d.flagi;decyzje=d.decyzje;i=wolna(0,1);if(i<0&&flagi.length)i=0;rysuj();});
</script></body></html>
"""


def wczytaj_flagi(pr: Praca) -> list[dict]:
    flagi = []
    for plik in sorted(pr.scalone.glob("p*.json"), key=lambda p: int(p.stem[1:])):
        dane = json.loads(plik.read_text(encoding="utf-8"))
        seg = dane["segmenty"]
        for n, s in enumerate(seg):
            if "flaga" not in s:
                continue
            przed = tokeny_strony(seg[max(0, n - 14):n], {})
            po = tokeny_strony(seg[n + 1:n + 15], {})
            flagi.append({"id": s["flaga"], "strona": dane["strona"], "powod": s["powod"],
                          "powod_opis": POWODY.get(s["powod"], s["powod"]), "wybor": s["wybor"], "box": s["box"],
                          "etykiety": s.get("etykiety", {}),
                          "naglowek": any(t.get("nag") for v in s["warianty"].values() for t in v),
                          "warianty": {k: sklej(v) for k, v in s["warianty"].items()},
                          "przed": sklej(przed), "po": sklej(po)})
    return flagi


def wycinek(pr: Praca, f: dict) -> bytes:
    """Pas skanu z zaznaczonym miejscem spornym (z wierszem powyżej i poniżej dla kontekstu)."""
    from PIL import Image, ImageDraw
    img = Image.open(pr.strony / f"{f['strona']}.png").convert("RGB")
    x0, y0, x1, y1 = f["box"]
    h = max(30, y1 - y0)
    gora, dol = max(0, y0 - int(1.4 * h)), min(img.height, y1 + int(1.4 * h))
    pas = img.crop((0, gora, img.width, dol))
    ImageDraw.Draw(pas).rectangle((max(0, x0 - 8), y0 - gora - 5, min(img.width - 1, x1 + 8), y1 - gora + 5),
                                  outline=(214, 40, 40), width=4)
    buf = io.BytesIO()
    pas.save(buf, "PNG")
    return buf.getvalue()


def obsluz_korekte(pr: Praca, metoda: str, sciezka: str, zapytanie: str, cialo: bytes) -> tuple[int, str, bytes]:
    """Obsługa strony korekty dla jednego katalogu roboczego. Zwraca (kod, typ treści, dane)."""
    flagi = wczytaj_flagi(pr)
    wg_id = {f["id"]: f for f in flagi}
    decyzje = wczytaj_decyzje(pr)
    if metoda == "GET" and sciezka in ("", "/"):
        return 200, "text/html; charset=utf-8", STRONA_HTML.encode()
    if metoda == "GET" and sciezka == "/api/flagi":
        return 200, "application/json", json.dumps({"flagi": flagi, "decyzje": decyzje}, ensure_ascii=False).encode()
    if metoda == "GET" and sciezka == "/wycinek":
        fid = parse_qs(zapytanie).get("id", [""])[0]
        if fid in wg_id:
            return 200, "image/png", wycinek(pr, wg_id[fid])
    if metoda == "POST" and sciezka == "/api/decyzja":
        d = json.loads(cialo or b"{}")
        if d.get("id") not in wg_id or d.get("wybor") not in list(wg_id[d["id"]]["warianty"]) + ["wlasne"]:
            return 400, "text/plain", b"zle dane"
        decyzje[d["id"]] = {"wybor": d["wybor"], "tekst": d.get("tekst", "")}
        tmp = pr.decyzje.with_suffix(".tmp")
        tmp.write_text(json.dumps(decyzje, ensure_ascii=False, indent=0), encoding="utf-8")
        tmp.replace(pr.decyzje)
        return 200, "application/json", b"{}"
    return 404, "text/plain", b"nie ma"


def cmd_korekta(args) -> None:
    pr = Praca(args.praca)

    class Obsluga(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _odp(self, metoda: str) -> None:
            u = urlparse(self.path)
            cialo = self.rfile.read(int(self.headers.get("Content-Length", "0"))) if metoda == "POST" else b""
            kod, typ, dane = obsluz_korekte(pr, metoda, u.path, u.query, cialo)
            self.send_response(kod)
            self.send_header("Content-Type", typ)
            self.send_header("Content-Length", str(len(dane)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(dane)

        def do_GET(self):
            self._odp("GET")

        def do_POST(self):
            self._odp("POST")

    serwer = ThreadingHTTPServer(("127.0.0.1", args.port), Obsluga)
    adres = f"http://127.0.0.1:{args.port}/"
    flagi = wczytaj_flagi(pr)
    print(f"Miejsc spornych: {len(flagi)}, już rozstrzygniętych: {sum(1 for f in flagi if f['id'] in wczytaj_decyzje(pr))}")
    print(f"Otwórz w przeglądarce: {adres}   (Ctrl+C kończy; decyzje zapisują się na bieżąco w {pr.decyzje.name})")
    if not args.bez_przegladarki:
        webbrowser.open(adres)
    try:
        serwer.serve_forever()
    except KeyboardInterrupt:
        print("\nKoniec korekty. Następny krok:  zloz")


# ----------------------------------------------------------------------------- 8. skład do druku
FORMATY = {"A4": (210, 297), "A5": (148, 210), "A6": (105, 148), "B5": (176, 250), "B6": (125, 176)}

SZABLON_TYPST = """#let dane = json("ksiazka.json")
#set document(title: dane.tytul, author: dane.autor)
#set page(
  width: {w}mm, height: {h}mm,
  margin: (inside: {wewn}mm, outside: {zewn}mm, top: {gora}mm, bottom: {dol}mm),
  header: counter(footnote).update(0),   // znaki przypisów liczone od nowa na każdej stronie
  footer: context align(center, text(size: 0.85em, counter(page).display("1"))),
)
#set text(font: "{font}", size: {pt}pt, lang: "pl", hyphenate: true)
#set par(justify: true, leading: 0.64em, spacing: 0.64em, first-line-indent: 1.3em)
// przypisy dolne pod krótką linią na dole strony; znaki: gwiazdki albo cyfry
#set footnote.entry(separator: line(length: 22%, stroke: 0.5pt), gap: 0.45em, indent: 1.3em)
{przypisy}
#show heading: it => {{
  v(1.8em, weak: true)
  align(center, text(size: 1.12em, weight: "regular", tracking: 0.06em, upper(it.body)))
  v(1.2em, weak: true)
}}
// akapit to ciąg fragmentów: zwykłych, kursywą (k), pogrubionych (b) i przypisów (p)
#let zloz(fragmenty) = {{
  for f in fragmenty {{
    if "p" in f {{ footnote(zloz(f.p)) }} else {{
      let t = f.t
      if f.at("k", default: false) {{ t = emph(t) }}
      if f.at("b", default: false) {{ t = strong(t) }}
      t
    }}
  }}
}}
#if dane.tytul != "" {{
  set page(footer: none)
  v(22%)
  align(center, text(size: 1.2em, dane.autor))
  v(1.5em)
  align(center, text(size: 2em, tracking: 0.04em, upper(dane.tytul)))
  if dane.podtytul != "" {{
    v(1.2em)
    align(center, text(size: 0.95em, style: "italic", dane.podtytul))
  }}
  pagebreak()
  pagebreak()
  counter(page).update(1)
}}
#for a in dane.akapity {{
  if a.r == "n" {{ heading(level: 1, zloz(a.t)) }}
  else if a.r == "s" {{ align(center, block(above: 1.3em, below: 1.3em, text(spacing: 220%, zloz(a.t)))) }}
  else if a.r == "w" {{
    block(inset: (left: 2.6em), above: if a.g {{ 1em }} else {{ 0.64em }}, below: if a.d {{ 1em }} else {{ 0.64em }},
      par(justify: false, first-line-indent: 0pt, hanging-indent: 1.3em, zloz(a.t)))
  }}
  else {{ if a.at("w", default: false) {{ h(1.3em) }}; zloz(a.t); parbreak() }}
}}
"""


PRZYPISY_TYPST = {
    "gwiazdki": """#set footnote(numbering: (..n) => "*" * n.pos().first())
#show footnote: set super(typographic: false, baseline: -0.12em, size: 1em)
#show footnote.entry: set super(typographic: false, baseline: -0.12em, size: 1em)""",
    "cyfry": """#set footnote(numbering: "1")""",
}


def fragmenty_md(tekst: str, przypisy: dict[str, str], w_przypisie: bool = False) -> list[dict]:
    """Zamienia akapit zapisany w Markdownie na fragmenty dla Typst: zwykłe {"t"}, kursywą {"k"}, pogrubione {"b"}
    i przypisy {"p": [fragmenty]}. Rozumie *kursywę*, **pogrubienie**, [^odsyłacz] i ukośnik przed znakiem dosłownym."""
    out: list[dict] = []
    buf: list[str] = []
    kur = pog = False

    def zrzut() -> None:
        if buf:
            out.append({"t": "".join(buf), **({"k": True} if kur else {}), **({"b": True} if pog else {})})
            buf.clear()

    i, n = 0, len(tekst)
    while i < n:
        ch = tekst[i]
        if ch == "\\" and i + 1 < n and not tekst[i + 1].isalnum() and not tekst[i + 1].isspace():
            buf.append(tekst[i + 1])
            i += 2
            continue
        if ch == "[" and tekst.startswith("[^", i) and not w_przypisie:
            k = tekst.find("]", i)
            if k > 0 and tekst[i + 2:k] in przypisy:
                zrzut()
                tresc = fragmenty_md(przypisy[tekst[i + 2:k]], przypisy, True)
                if tresc:
                    out.append({"p": tresc})
                i = k + 1
                continue
        if ch == "*":
            k = i
            while k < n and tekst[k] == "*":
                k += 1
            samotna = k - i == 1 and (i == 0 or tekst[i - 1].isspace()) and (k == n or tekst[k].isspace())
            if not samotna:                              # *…* kursywa, **…** pogrubienie, ***…*** jedno i drugie
                zrzut()
                if k - i != 2:
                    kur = not kur
                if k - i >= 2:
                    pog = not pog
                i = k
                continue
        buf.append(ch)
        i += 1
    zrzut()
    return out


def wczytaj_md(tekst: str) -> tuple[list[dict], int, list[str]]:
    """Tekst książki w Markdownie → akapity dla szablonu składu, liczba przypisów i uwagi o niespójnościach."""
    przypisy: dict[str, str] = {}
    bloki: list[str] = []
    tekst = re.sub(r"<!--.*?-->", "", tekst, flags=re.S)                 # komentarze (np. ustawienie znaków przypisów)
    for blok in re.split(r"\n\s*\n", tekst):
        blok = " ".join(blok.split())
        m = re.match(r"\[\^([^\]\s]+)\]:\s*(.*)", blok)
        if m:
            przypisy[m.group(1)] = m.group(2)
        elif blok:
            bloki.append(blok)

    def typografia(t: str) -> str:
        t = re.sub(r"(?<!\w)([aiouwzAIOUWZ]) (?=\S)", "\\1\u00a0", t)      # bez „sierotek” na końcu wiersza
        return t.replace("...", "…")

    przypisy = {k: typografia(v) for k, v in przypisy.items()}
    uzyte = {i for blok in bloki for i in re.findall(r"\[\^([^\]\s]+)\]", blok)}
    uwagi = [f"odsyłacz [^{i}] nie ma treści przypisu" for i in sorted(uzyte - set(przypisy))]
    uwagi += [f"przypis [^{i}] nie ma odsyłacza w tekście — nie trafi do składu" for i in sorted(set(przypisy) - uzyte)]
    akap: list[dict] = []
    for blok in bloki:
        if re.fullmatch(r"(?:\\?[*†‡]\s*){1,7}|(?:[-_]\s*){3,}", blok):       # rozdzielnik części tekstu
            znaki = blok.replace("\\", "") if blok[:1] in "\\*†‡" else "* * *"
            akap.append({"r": "s", "t": [{"t": znaki}]})
            continue
        rodzaj = "n" if blok.startswith("#") else "w" if blok.startswith(">") else "a"
        akap.append({"r": rodzaj, "t": fragmenty_md(typografia(blok.lstrip("#> ").strip() if rodzaj != "a" else blok), przypisy)})
    for i, a in enumerate(akap):                        # odstęp przed grupą wierszy wciętych i po niej
        if a["r"] == "w":
            a["g"] = i == 0 or akap[i - 1]["r"] != "w"
            a["d"] = i + 1 == len(akap) or akap[i + 1]["r"] != "w"
        elif a["r"] == "a" and i and akap[i - 1]["r"] in "ws":
            a["w"] = True                               # akapit po wierszach wciętych lub rozdzielniku też zaczyna się wcięciem
    return akap, sum(1 for a in akap for f in a["t"] if "p" in f), uwagi


def impozycja(src: Path, dst: Path, arkuszy: int) -> int:
    """Układa strony po dwie na arkuszu w składki do zszycia. Zwraca liczbę arkuszy."""
    import pikepdf
    zrodlo = pikepdf.open(src)
    n = len(zrodlo.pages)
    box = zrodlo.pages[0].mediabox
    w, h = float(box[2]) - float(box[0]), float(box[3]) - float(box[1])
    a4w, a4h = 841.89, 595.28
    sw, sh = (a4w, a4h) if (2 * w <= a4w + 1 and h <= a4h + 1) else (2 * w, h)
    x0, y0 = (sw - 2 * w) / 2, (sh - h) / 2
    out = pikepdf.new()
    out.pages.extend(zrodlo.pages)
    strony = list(range(n)) + [None] * ((-n) % 4)
    na_skladke = 4 * arkuszy if arkuszy > 0 else len(strony)
    boki = []
    for start in range(0, len(strony), na_skladke):
        blok = strony[start:start + na_skladke]
        m = len(blok)
        for k in range(m // 4):
            boki.append((blok[m - 1 - 2 * k], blok[2 * k]))           # przód arkusza
            boki.append((blok[2 * k + 1], blok[m - 2 - 2 * k]))       # tył arkusza
    for lewa, prawa in boki:
        arkusz = out.add_blank_page(page_size=(sw, sh))
        for idx, x in ((lewa, x0), (prawa, x0 + w)):
            if idx is not None:
                arkusz.add_overlay(out.pages[idx], pikepdf.Rectangle(x, y0, x + w, y0 + h))
    for _ in range(n):
        del out.pages[0]
    out.save(dst)
    return len(boki) // 2


def cmd_sklad(args) -> None:
    pr = Praca(args.praca)
    md = pr.wynik / "ksiazka.md"
    if not md.exists():
        sys.exit(f"Brak {md} — uruchom najpierw krok „zloz”.")
    if not TYPST.exists():
        sys.exit(f"Brak programu Typst ({TYPST}) — uruchom instalacja.sh.")
    fmt = args.format.upper()
    if fmt in FORMATY:
        w, h = FORMATY[fmt]
    else:
        try:
            w, h = (float(x) for x in fmt.lower().split("x"))
        except ValueError:
            sys.exit("Format: A4, A5, A6, B5, B6 albo wymiary w milimetrach, np. 120x190.")
    skala = w / 148
    tekst_md = md.read_text(encoding="utf-8")
    akap, ile_przypisow, uwagi = wczytaj_md(tekst_md)
    for u in uwagi:
        print(f"UWAGA: {u}")
    znaki = getattr(args, "przypisy", "auto")
    if znaki == "auto":                                  # jak w oryginale: zloz zapisuje to w pierwszym wierszu pliku
        znaki = "cyfry" if re.search(r"<!--\s*przypisy:\s*cyfry\s*-->", tekst_md) else "gwiazdki"
    kat = pr.wynik / "sklad"
    kat.mkdir(parents=True, exist_ok=True)
    (kat / "ksiazka.json").write_text(json.dumps(
        {"tytul": args.tytul, "autor": args.autor, "podtytul": args.podtytul, "akapity": akap}, ensure_ascii=False), encoding="utf-8")
    (kat / "ksiazka.typ").write_text(SZABLON_TYPST.format(
        w=w, h=h, wewn=round(18 * skala, 1), zewn=round(14 * skala, 1), gora=round(16 * skala, 1), dol=round(21 * skala, 1),
        font=args.font, pt=args.rozmiar, przypisy=PRZYPISY_TYPST[znaki]), encoding="utf-8")
    nazwa = re.sub(r"[^A-Za-z0-9]", "", fmt) or "format"
    pdf = pr.wynik / f"ksiazka_{nazwa}.pdf"
    r = subprocess.run([str(TYPST), "compile", str(kat / "ksiazka.typ"), str(pdf)], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("Typst zgłosił błąd:\n" + r.stderr)
    if r.stderr.strip():
        print(r.stderr.strip())
    stron = int(re.search(r"^Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True).stdout, re.M).group(1))
    print(f"Skład: {pdf} — {stron} stron formatu {fmt}, krój {args.font} {args.rozmiar} pt, "
          f"przypisów dolnych: {ile_przypisow}" + (f" (znaki: {znaki})" if ile_przypisow else ""))
    if args.skladka >= 0:
        skl = pr.wynik / f"ksiazka_{nazwa}_skladki.pdf"
        arkuszy = impozycja(pdf, skl, args.skladka)
        print(f"Składki: {skl} — {arkuszy} arkuszy do druku dwustronnego (po {args.skladka or 'wszystkie'} arkusze w składce)")


# ----------------------------------------------------------------------------- 9. pozostałe polecenia
def cmd_stan(args) -> None:
    pr = Praca(args.praca)
    strony = pr.lista_stron()
    print(f"Katalog: {pr.kat}\nStron przygotowanych: {len(strony)}")
    for nazwa, kat, rozsz in (("Tesseract", "tesseract", ".tsv"), ("Qwen", "qwen", ".txt"), ("MinerU", "mineru", ".md")):
        print(f"  {nazwa}: {sum(1 for s in strony if (pr.silnik(kat) / (s + rozsz)).exists())}/{len(strony)}")
    scalone = list(pr.scalone.glob("p*.json"))
    flagi = sum(1 for p in scalone for s in json.loads(p.read_text(encoding='utf-8'))["segmenty"] if "flaga" in s)
    print(f"  porównane: {len(scalone)}/{len(strony)}, miejsc spornych: {flagi}, rozstrzygniętych ręcznie: {len(wczytaj_decyzje(pr))}")
    print(f"  tekst wynikowy: {'jest' if (pr.wynik / 'ksiazka.md').exists() else 'jeszcze nie złożony'}")


def cmd_pdf(args) -> None:
    """Tryb dokumentu: składa PDF ponownie z wynik/dokument/dokument.json (po zmianach w edytorze)."""
    pr = Praca(args.praca)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import rekonstrukcja
    rekonstrukcja.zbuduj_pdf(sys.modules[__name__], pr)


def cmd_wszystko(args) -> None:
    cmd_przygotuj(args)
    cmd_tesseract(args)
    cmd_qwen(args)
    cmd_mineru(args)
    cmd_porownaj(args)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="polecenie", required=True)

    def dodaj(nazwa, funkcja, pdf=False):
        p = sub.add_parser(nazwa)
        if pdf:
            p.add_argument("pdf")
        p.add_argument("praca", help="katalog roboczy książki")
        p.add_argument("--od-nowa", action="store_true", help="powtórz także to, co już zrobione")
        p.set_defaults(funkcja=funkcja)
        return p

    for nazwa, funkcja in (("przygotuj", cmd_przygotuj), ("wszystko", cmd_wszystko)):
        p = dodaj(nazwa, funkcja, pdf=True)
        p.add_argument("--strony", help="np. 10-20,35 (domyślnie wszystkie)")
        p.add_argument("--dpi", type=int, help="rozdzielczość skanu w pliku (domyślnie wykrywana)")
        p.add_argument("--skala", type=int, help="powiększenie obrazu (domyślnie dobierane do dpi)")
        p.add_argument("--tryb", choices=("ksiazka", "dokument"), default="ksiazka",
                       help="ksiazka = sam tekst i nowy skład; dokument = strona odtworzona w układzie oryginału")
    for p in (dodaj("tesseract", cmd_tesseract), sub.choices["wszystko"]):
        p.add_argument("--jezyk", help="języki Tesseracta, np. pol albo pol+eng (domyślnie wg trybu)")
        p.add_argument("--psm", type=int, help="tryb układu strony Tesseracta (domyślnie 6 dla książki, 3 dla dokumentu)")
    dodaj("qwen", cmd_qwen)
    dodaj("mineru", cmd_mineru)
    dodaj("porownaj", cmd_porownaj)
    p = dodaj("zloz", cmd_zloz)
    p.add_argument("--font", help="krój pisma w trybie dokumentu (domyślnie Liberation Sans)")
    p.add_argument("--tlo", type=kolor_arg, help="dokument: kolor tła strony, np. #ffffff (zapamiętywany w projekcie)")
    p.add_argument("--kolor-tekstu", dest="kolor_tekstu", type=kolor_arg,
                   help="dokument: jeden kolor całego tekstu, np. #1a1a1a, albo „oryginalny” (kolory ze skanu)")
    p.add_argument("--kursywa", choices=("tak", "nie"), default="tak", help="książka: zachować kursywę wykrytą na skanie")
    p.add_argument("--pogrubienie", choices=("tak", "nie"), default="nie",
                   help="książka: zachować pogrubienie wykryte na skanie (zawodne przy nierówno odbitym druku)")
    p.add_argument("--pomijaj", help="książka: napisy pieczątek do pominięcia, oddzielone średnikami "
                                     "(np. \"Biblioteka Narodowa; BN\"); zapamiętywane w projekcie")
    p = dodaj("sklad", cmd_sklad)
    p.add_argument("--format", default="A5", help="A4, A5, A6, B5, B6 albo wymiary w mm, np. 120x190")
    p.add_argument("--font", default="Libertinus Serif", help="krój pisma (lista: typst fonts)")
    p.add_argument("--rozmiar", type=float, default=10.5, help="stopień pisma w punktach")
    p.add_argument("--tytul", default="", help="tytuł na stronę tytułową (pusty = bez strony tytułowej)")
    p.add_argument("--autor", default="")
    p.add_argument("--podtytul", default="", help="np. nazwisko tłumacza")
    p.add_argument("--skladka", type=int, default=4, help="arkuszy w składce; 0 = jedna składka; -1 = bez układu składek")
    p.add_argument("--przypisy", choices=("auto", "gwiazdki", "cyfry"), default="auto",
                   help="znaki przypisów dolnych: auto = jak w oryginale")
    dodaj("stan", cmd_stan)
    dodaj("pdf", cmd_pdf)
    p = dodaj("korekta", cmd_korekta)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--bez-przegladarki", action="store_true")
    args = ap.parse_args()
    args.funkcja(args)


if __name__ == "__main__":
    main()

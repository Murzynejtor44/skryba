#!/usr/bin/env python3
"""Sprawdza plik składek (…_skladki.pdf) względem książki (…_A5.pdf), niezależnie od kodu impozycji.

Dla każdej połówki każdego arkusza wyciąga tekst i szuka, której stronie książki odpowiada. Potem
„składa” arkusze tak jak w ręku (druk dwustronny, odwracanie wzdłuż krótszej krawędzi, po N arkuszy
w składce, składki jedna za drugą) i sprawdza, czy czyta się strony 1, 2, 3, … bez braków i powtórzeń.

    python3 sprawdz_skladki.py ksiazka_A5.pdf ksiazka_A5_skladki.pdf [arkuszy_w_skladce=4]
"""
import re
import subprocess
import sys


def tekst(pdf, strona, x=None, w=None, h=None):
    cmd = ["pdftotext", "-q", "-r", "72", "-f", str(strona), "-l", str(strona)]
    if x is not None:
        cmd += ["-x", str(int(x)), "-y", "0", "-W", str(int(w)), "-H", str(int(h))]
    out = subprocess.run(cmd + [pdf, "-"], capture_output=True, text=True).stdout
    return re.sub(r"\s+", "", out)


def stron(pdf):
    info = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True).stdout
    n = int(re.search(r"Pages:\s+(\d+)", info).group(1))
    w, h = (float(v) for v in re.search(r"Page size:\s+([\d.]+) x ([\d.]+)", info).groups())
    return n, w, h


def main():
    ksiazka, skladki = sys.argv[1], sys.argv[2]
    na_skladke = int(sys.argv[3]) if len(sys.argv) > 3 else 4
    n, pw, ph = stron(ksiazka)
    m, sw, sh = stron(skladki)
    zrodlo = {tekst(ksiazka, i): i for i in range(1, n + 1)}
    if len(zrodlo) != n:
        print("UWAGA: niektóre strony książki mają identyczny tekst (np. puste) — dopasowanie może być niejednoznaczne")
    x0 = (sw - 2 * pw) / 2
    boki = []                                              # (lewa, prawa) — numer strony książki albo 0 = pusta
    for s in range(1, m + 1):
        para = []
        for x in (x0, x0 + pw):
            t = tekst(skladki, s, x + 1, pw - 2, sh)
            para.append(zrodlo.get(t, 0) if t else 0)
            if t and t not in zrodlo:
                print(f"BŁĄD: arkusz-strona {s}: połówka nie pasuje do żadnej strony książki")
        boki.append(tuple(para))
    # Składanie: arkusze w składce leżą jeden na drugim (pierwszy na zewnątrz), składka zgięta w pół.
    kolejnosc = []
    for start in range(0, len(boki), 2 * na_skladke):
        arkusze = [(boki[i], boki[i + 1]) for i in range(start, min(start + 2 * na_skladke, len(boki)), 2)]
        przod = []                                         # pierwsza połowa składki: prawe strony przodu, lewe tyłu
        tyl = []
        for (pl, pp), (tl, tp) in arkusze:
            przod += [pp, tl]                              # prawa połówka przodu, za nią lewa połówka tyłu
            tyl = [tp, pl] + tyl                           # druga połowa składki czytana od środka
        kolejnosc += przod + tyl
    tresc = [p for p in kolejnosc if p]
    puste = [i + 1 for i, p in enumerate(kolejnosc) if not p]
    ok = tresc == list(range(1, n + 1))
    print(f"Książka: {n} stron; składki: {m} stron = {m // 2} arkuszy A4 ({sw:.0f}×{sh:.0f} pt), po {na_skladke} w składce")
    print(f"Po złożeniu kolejność stron 1…{n} bez braków i powtórzeń: {'TAK' if ok else 'NIE'}")
    print(f"Puste strony (dopełnienie do wielokrotności 4) na pozycjach: {puste}")
    if not ok:
        brak = sorted(set(range(1, n + 1)) - set(tresc))
        print("  brakuje:", brak[:20], " pierwsze odstępstwo:",
              next((i for i, (a, b) in enumerate(zip(tresc, range(1, n + 1))) if a != b), None))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

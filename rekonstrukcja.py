#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tryb dokumentu: odtwarza stronę skanu w oryginalnym układzie.

Tekst rozpoznany przez silniki trafia na swoje miejsca jako prawdziwy, edytowalny tekst.
Wszystko, co nie jest tekstem (logo, pieczątki, podpisy, linie tabel, skreślenia), zostaje
na stronie jako grafika wycięta ze skanu.

Wywoływane przez `skryba.py zloz`, gdy katalog roboczy jest w trybie dokumentu.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

SZABLON = """#let dane = json("dokument.json")
#set text(font: "{font}", lang: "pl", hyphenate: false, top-edge: "baseline", bottom-edge: "baseline")
#set par(leading: 0pt, spacing: 0pt)
#for s in dane.strony {{
  page(width: s.w * 1pt, height: s.h * 1pt, margin: 0pt, fill: rgb(dane.at("tlo", default: "#ffffff")),
    background: image(s.grafika, width: 100%, height: 100%),
    for l in s.linie {{
      place(top + left, dx: l.x * 1pt, dy: l.y * 1pt,
        scale(x: l.k * 100%, origin: left + bottom,
          text(size: l.r * 1pt, spacing: 100% + l.ds * 1pt,
            fill: if dane.at("kolor_tekstu", default: none) != none {{ rgb(dane.kolor_tekstu) }} else {{ rgb(l.kolor) }},
            l.czesci.map(c => {{
              let t = c.at(0)
              if c.len() > 2 and c.at(2) {{ t = emph(t) }}
              if c.at(1) {{ strong(t) }} else {{ t }}
            }}).join())))
    }})
}}
"""


def wczytaj_hocr(plik: Path) -> list[dict]:
    """Wiersze z pliku hOCR Tesseracta: ramka, wysokość pisma i linia bazowa."""
    wiersze = []
    if not plik.exists():
        return wiersze
    wzor = r"<span class='ocr_(?:line|header|caption|textfloat)'[^>]*title=\"([^\"]*)\""
    for m in re.finditer(wzor, plik.read_text(encoding="utf-8", errors="replace")):
        tytul = m.group(1)
        b = re.search(r"bbox (\d+) (\d+) (\d+) (\d+)", tytul)
        if not b:
            continue
        r = re.search(r"x_size ([\d.]+)", tytul)
        bl = re.search(r"baseline (-?[\d.]+) (-?[\d.]+)", tytul)
        wiersze.append({"box": [int(v) for v in b.groups()], "rozmiar": float(r.group(1)) if r else None,
                        "nachylenie": float(bl.group(1)) if bl else 0.0, "baza": float(bl.group(2)) if bl else 0.0})
    return wiersze


def dopasuj(hocr: list[dict], box: list[int]) -> dict | None:
    """Wiersz hOCR, który najbardziej pokrywa się z ramką."""
    najl, pole = None, 0
    for h in hocr:
        szer = min(box[2], h["box"][2]) - max(box[0], h["box"][0])
        wys = min(box[3], h["box"][3]) - max(box[1], h["box"][1])
        if szer > 0 and wys > 0 and szer * wys > pole:
            najl, pole = h, szer * wys
    return najl


def plik_fontu(rodzina: str, gruby: bool, pochyly: bool = False) -> str:
    r = subprocess.run(["fc-match", "-f", "%{file}", rodzina + (":bold" if gruby else "") + (":italic" if pochyly else "")],
                       capture_output=True, text=True)
    return r.stdout.strip()


def wybiel(rgb):
    """Sprowadza kolor papieru do bieli (jeden współczynnik na kanał, żeby nie zniekształcić grafiki)."""
    import numpy as np
    papier = np.percentile(rgb.reshape(-1, 3)[::17], 90, axis=0)
    out = np.clip(rgb.astype(np.float32) * (255.0 / np.maximum(papier, 120.0)), 0, 255)
    out[out.min(axis=2) > 225] = 255
    return out.astype(np.uint8)


def maska_linii(ciemne, dl: int):
    """Piksele należące do długich poziomych kresek (podkreślenia, linie tabel, skreślenia)."""
    import numpy as np
    h, w = ciemne.shape
    if w <= dl:
        return np.zeros_like(ciemne)
    c = np.cumsum(np.pad(ciemne, ((0, 0), (1, 0))).astype(np.int32), axis=1)
    pelne = np.zeros((h, w), dtype=np.int32)
    pelne[:, :w - dl + 1] = (c[:, dl:] - c[:, :-dl]) == dl          # okno [x, x+dl) całe ciemne
    cs = np.cumsum(np.pad(pelne, ((0, 0), (1, 0))), axis=1)
    x = np.arange(w)
    return (cs[:, x + 1] - cs[:, np.maximum(x - dl + 1, 0)]) > 0


def ksztalty_graficzne(ciemne, ramki: list, wys: float) -> list[tuple[list[int], float]]:
    """Duże kształty na stronie, które nie są tekstem: logo, zdjęcia, pieczątki, podpisy.

    Z tuszu usuwa się rozpoznane wyrazy i długie proste kreski (linie tabel, ramki), a z reszty składa spójne
    obszary. Zwraca ramki obszarów co najmniej 2,5 wiersza wysokich i szerokich oraz ich gęstość (udział tuszu)."""
    import numpy as np
    m = ciemne.copy()
    for b in ramki:
        m[max(0, b[1] - 2):b[3] + 2, max(0, b[0] - 2):b[2] + 2] = False
    dl = max(int(6 * wys), 60)                                      # krótsze łuki (owal pieczątki) zostają
    m &= ~maska_linii(m, dl)
    m &= ~maska_linii(np.ascontiguousarray(m.T), dl).T
    k = 3                                                             # siatka 3×3 px: szybciej, a kreski się nie rwą
    H, W = m.shape[0] // k, m.shape[1] // k
    g = m[:H * k, :W * k].reshape(H, k, W, k).any(axis=(1, 3))
    lab = np.zeros(g.shape, dtype=bool)
    out = []
    for y0, x0 in zip(*np.nonzero(g)):
        if lab[y0, x0]:
            continue
        lab[y0, x0] = True
        stos, ile = [(y0, x0)], 0
        y1 = y2 = y0
        x1 = x2 = x0
        while stos:
            y, x = stos.pop()
            ile += 1
            y1, y2, x1, x2 = min(y1, y), max(y2, y), min(x1, x), max(x2, x)
            for yy in (y - 1, y, y + 1):
                for xx in (x - 1, x, x + 1):
                    if 0 <= yy < H and 0 <= xx < W and g[yy, xx] and not lab[yy, xx]:
                        lab[yy, xx] = True
                        stos.append((yy, xx))
        if (x2 - x1 + 1) * k >= 2.5 * wys and (y2 - y1 + 1) * k >= 2.5 * wys:
            out.append(([x1 * k, y1 * k, (x2 + 1) * k, (y2 + 1) * k], ile / ((x2 - x1 + 1) * (y2 - y1 + 1))))
    return out


def w_grafice(box: list[int], ksztalty: list, mm: float) -> bool:
    """Czy wiersz tekstu leży w kształcie graficznym: w zdjęciu albo logo (kształt gęsty) lub w pieczątce
    (sam obrys, najwyżej 6 × 7 cm). Tekst w dużej, ozdobnej ramce zostaje tekstem. mm — pikseli na milimetr."""
    sx, sy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    for kb, gestosc in ksztalty:
        if kb[0] <= sx <= kb[2] and kb[1] <= sy <= kb[3] and (gestosc > 0.2 or (kb[3] - kb[1] <= 60 * mm and kb[2] - kb[0] <= 70 * mm)):
            return True
    return False


def przezroczysta(rgb):
    """Warstwa grafiki bez tła: papier staje się przezroczysty, a tusz zachowuje dokładnie swój wygląd na bieli
    (jak „kolor do przezroczystości”: biel zdjęta z każdego piksela). Kolor tła strony ustawia się wtedy dowolnie."""
    import numpy as np
    d = 255.0 - rgb.astype(np.float32)
    a = d.max(axis=2)
    kolor = np.where(a[..., None] > 0, 255.0 - d * 255.0 / np.maximum(a, 1.0)[..., None], 255.0)
    return np.dstack([np.clip(kolor, 0, 255), a]).astype(np.uint8)


def grubosc_kreski(maska) -> float:
    """Mediana długości poziomych ciągów tuszu w ramce wyrazu — miara grubości pisma."""
    import numpy as np
    if maska.size == 0 or not maska.any():
        return 0.0
    brzeg = np.zeros((maska.shape[0], 1), dtype=np.int8)
    d = np.diff(np.concatenate([brzeg, maska.astype(np.int8), brzeg], axis=1), axis=1)
    dl = np.argwhere(d == -1)[:, 1] - np.argwhere(d == 1)[:, 1]
    dl = dl[dl >= 2]
    return float(np.median(dl)) if dl.size else 0.0


def zloz_dokument(st, pr, font: str = "Liberation Sans") -> None:
    """Buduje wynik/dokument.pdf: strony w układzie oryginału, z prawdziwym tekstem i warstwą grafiki.

    st — moduł skryba (tokeny, decyzje, ścieżki narzędzi)."""
    import numpy as np
    from PIL import Image, ImageFont
    u = pr.ustawienia()
    na_pt = 72.0 / (u["dpi"] * u["skala"])
    decyzje = st.wczytaj_decyzje(pr)
    kat = pr.wynik / "dokument"
    (kat / "grafika").mkdir(parents=True, exist_ok=True)
    kroje = {(g, k): ImageFont.truetype(plik_fontu(font, g, k), 100) for g in (False, True) for k in (False, True)}

    def szer(tekst: str, gruby: bool, pochyly: bool = False) -> float:   # szerokość w jednostkach stopnia pisma
        return kroje[(gruby, pochyly)].getlength(tekst) / 100.0

    strony, tekst_calosc = [], []
    for plik in sorted(pr.scalone.glob("p*.json"), key=lambda p: int(p.stem[1:])):
        s = plik.stem
        seg = json.loads(plik.read_text(encoding="utf-8"))["segmenty"]
        T = st.tokeny_tesseract(pr.silnik("tesseract") / f"{s}.tsv", True)
        st.oznacz_styl(T, pr.strony / f"{s}.png")                        # kursywa: pochylenie pisma zmierzone na skanie
        hocr = wczytaj_hocr(pr.silnik("tesseract") / f"{s}.hocr")
        czysty = wybiel(np.asarray(Image.open(pr.kat / "kolor" / f"{s}.png").convert("RGB")))
        ciemne = czysty.mean(axis=2) < 150

        wys_wyr = float(np.median([t["box"][3] - t["box"][1] for t in T])) if T else 20.0
        ksztalty = ksztalty_graficzne(ciemne, [t["box"] for t in T], wys_wyr)

        # 1. tokeny wynikowe -> wiersze strony (każdy token pamięta swoją ramkę na skanie)
        wiersze: dict[int, list[dict]] = {}
        przyjete: set[int] = set()
        ln = T[0]["ln"] if T else 0
        for sg in seg:
            ta, tb = sg["ta"], sg["tb"]
            if "pusty" in sg:
                continue
            toks = st.tokeny_strony([sg], decyzje)
            if tb > ta:
                ln = T[ta]["ln"]
            if not toks:
                continue
            if tb > ta:
                przyjete.update(range(ta, tb))
            if len(toks) == 1 and tb - ta == 1 and "podzial" in T[ta]:     # wyraz przeniesiony do następnego wiersza
                forma, idx, n = toks[0]["t"], len(toks[0]["t"]), 0
                for k, ch in enumerate(forma):
                    if ch in st.LACZNIKI:
                        continue
                    if n == T[ta]["podzial"]:
                        idx = k
                        break
                    n += 1
                lewa, prawa = forma[:idx].rstrip(st.LACZNIKI), forma[idx:].lstrip(st.LACZNIKI)
                wiersze.setdefault(ln, []).append({"t": lewa + "-", "sp": toks[0]["sp"], "ti": ta, "bx": T[ta]["box"]})
                if prawa:
                    ln = T[ta]["ln2"]
                    wiersze.setdefault(ln, []).append({"t": prawa, "sp": True, "ti": ta, "bx": T[ta].get("box2")})
                continue
            wspolna = None
            if tb > ta:                                                  # ramka całego zastępowanego miejsca (w tym samym wierszu)
                bxs = [T[i]["box"] for i in range(ta, tb) if T[i]["ln"] == ln]
                wspolna = [min(x[0] for x in bxs), min(x[1] for x in bxs), max(x[2] for x in bxs), max(x[3] for x in bxs)]
            for d, t in enumerate(toks):
                jeden = len(toks) == tb - ta                             # tokeny odpowiadają sobie jeden do jednego
                wiersze.setdefault(ln, []).append({
                    "t": t["t"], "sp": t["sp"], "ti": (ta + d if jeden else ta) if tb > ta else None,
                    "bx": (T[ta + d]["box"] if jeden else wspolna if d == 0 else None) if tb > ta else None})

        # 2. podział wierszy na fragmenty w dużych przerwach (komórki tabel, kolumny) i ich geometria
        opisy = []
        for nr in sorted(wiersze):
            toks = wiersze[nr]
            bxs = [t["bx"] for t in toks if t["bx"]]
            if not bxs:
                continue
            calosc = [min(x[0] for x in bxs), min(x[1] for x in bxs), max(x[2] for x in bxs), max(x[3] for x in bxs)]
            h = dopasuj(hocr, calosc)
            rozmiar = float(h["rozmiar"] if h and h["rozmiar"] else 0.8 * (calosc[3] - calosc[1]))
            if ((h and abs(h["nachylenie"]) > 0.03) or rozmiar < 9          # pieczątka pod kątem albo szum: zostaje grafiką
                    or w_grafice(calosc, ksztalty, u["dpi"] * u["skala"] / 25.4)):            # napis w pieczątce, logo albo na zdjęciu — też
                przyjete -= {t["ti"] for t in toks if t["ti"] is not None}
                continue
            fragmenty, prawy = [[]], None
            for t in toks:
                if t["bx"] and prawy is not None and fragmenty[-1] and t["bx"][0] - prawy > 1.8 * rozmiar:
                    fragmenty.append([])
                fragmenty[-1].append(t)
                if t["bx"]:
                    prawy = t["bx"][2]
            for f in fragmenty:
                fb = [t["bx"] for t in f if t["bx"]]
                if not fb:
                    continue
                box = [min(x[0] for x in fb), min(x[1] for x in fb), max(x[2] for x in fb), max(x[3] for x in fb)]
                baza = (h["box"][3] + h["baza"] + h["nachylenie"] * (box[0] - h["box"][0])) if h else box[3] - 0.2 * (box[3] - box[1])
                opisy.append({"nr": nr, "box": box, "rozmiar": rozmiar, "baza": float(baza), "toks": f})

        # 3. grubość kreski i kolor wyrazów
        cechy: dict[int, tuple] = {}
        for o in opisy:
            for t in o["toks"]:
                i = t["ti"]
                if i is None or i in cechy or not t["bx"]:
                    continue
                x0, y0, x1, y1 = t["bx"]
                m = ciemne[y0:y1, x0:x1]
                if not m.any():
                    continue
                kol = np.median(czysty[y0:y1, x0:x1][m], axis=0)
                cechy[i] = (grubosc_kreski(m) / o["rozmiar"], tuple(int(v) for v in kol), x1 - x0)
        dlugie = sorted(c[0] for c in cechy.values() if c[0] > 0 and c[2] > 60)
        wzorzec = dlugie[len(dlugie) // 2] if dlugie else 0.0

        # 4. tekst fragmentów: kawałki o jednej grubości pisma, szerokość naturalna, kolor
        for o in opisy:
            toks = o["toks"]
            # krótkie wyrazy i liczby nie dają wiarygodnego pomiaru grubości — przejmują ją od sąsiadów
            grube = [(wzorzec > 0 and cechy[t["ti"]][0] > 1.3 * wzorzec)
                     if (t["ti"] in cechy and cechy[t["ti"]][2] >= o["rozmiar"] and sum(ch.isalpha() for ch in t["t"]) >= 2)
                     else None for t in toks]
            pierwszy = next((g for g in grube if g is not None), False)
            for k in range(len(grube)):
                if grube[k] is None:
                    grube[k] = grube[k - 1] if k else pierwszy
            litery = sum(len(t["t"]) for t, g in zip(toks, grube) if g is not None)
            udzial = sum(len(t["t"]) for t, g in zip(toks, grube) if g) / litery if litery else 0.0
            if udzial >= 0.5:                                            # wygładzenie: pojedyncze pomyłki nie rwą wiersza
                grube = [True] * len(toks)
            elif udzial <= 0.25:
                grube = [False] * len(toks)
            # pojedyncze pogrubione wyrazy w zwykłym wierszu (np. „Art. 4.”): pomiar względem całej strony
            # (cyfry mają z natury grubsze kreski, więc same liczby nie dostają pogrubienia z pomiaru pojedynczego wyrazu)
            grube = [g or bool(t["ti"] is not None and T[t["ti"]].get("pog") and sum(ch.isalpha() for ch in t["t"]) >= 2)
                     for g, t in zip(grube, toks)]
            czesci: list[list] = []
            poprz = False
            for k, t in enumerate(toks):
                forma = t["t"]
                if forma == '"':
                    nast = toks[k + 1] if k + 1 < len(toks) else None
                    forma = "„" if (nast is not None and not nast["sp"] and (t["sp"] or k == 0)) else "”"
                g = poprz if grube[k] is None else grube[k]
                poprz = g
                kur = bool(t["ti"] is not None and T[t["ti"]].get("kur"))
                kawalek = (" " if k > 0 and t["sp"] else "") + forma
                if czesci and czesci[-1][1] == g and czesci[-1][2] == kur:
                    czesci[-1][0] += kawalek
                else:
                    czesci.append([kawalek, g, kur])
            o["czesci"] = czesci
            o["tekst"] = "".join(c[0] for c in czesci)
            o["em"] = sum(szer(c[0], c[1], c[2]) for c in czesci)
            kolory = [cechy[t["ti"]][1] for t in toks if t["ti"] in cechy]
            if kolory:
                r, g, b_ = (sorted(k[j] for k in kolory)[len(kolory) // 2] for j in range(3))
                o["kolor"] = "#000000" if (max(r, g, b_) - min(r, g, b_) < 45 and max(r, g, b_) < 110) else f"#{r:02x}{g:02x}{b_:02x}"
            else:
                o["kolor"] = "#000000"

        # 5. stopień pisma: wspólny dla wierszy o podobnej wysokości, dopasowany do szerokości oryginału
        kolejnosc = sorted(opisy, key=lambda o: o["rozmiar"])
        grupy: list[list[dict]] = []
        for o in kolejnosc:
            if grupy and o["rozmiar"] <= 1.12 * grupy[-1][0]["rozmiar"]:
                grupy[-1].append(o)
            else:
                grupy.append([o])
        for grupa in grupy:
            med = sorted(o["rozmiar"] for o in grupa)[len(grupa) // 2]
            wsp = sorted(min(1.3, max(0.75, (o["box"][2] - o["box"][0]) / (o["em"] * o["rozmiar"])))
                         for o in grupa if o["em"] > 0 and len(o["tekst"]) >= 12)
            mnoznik = wsp[int(0.35 * (len(wsp) - 1))] if wsp else 1.0
            for o in grupa:
                o["px"] = med * mnoznik
        linie = []
        for o in opisy:
            cel, nat = o["box"][2] - o["box"][0], o["em"] * o["px"]
            odstepy = o["tekst"].count(" ")
            roznica = cel - nat
            if odstepy and -0.05 * o["px"] * odstepy <= roznica <= 1.0 * o["px"] * odstepy:
                ds, k = roznica / odstepy, 1.0                       # wiersz wyjustowany: rozciągamy odstępy
            else:
                ds, k = 0.0, (min(1.15, max(0.8, cel / nat)) if nat > 0 else 1.0)
            linie.append({"x": round(o["box"][0] * na_pt, 2), "y": round(o["baza"] * na_pt, 2), "r": round(o["px"] * na_pt, 2),
                          "ds": round(ds * na_pt, 3), "k": round(k, 3), "kolor": o["kolor"], "czesci": o["czesci"]})
            tekst_calosc.append(o["tekst"])
        tekst_calosc.append("")

        # 6. warstwa grafiki: skan bez pikseli rozpoznanego tekstu (długie kreski zostają)
        srodek = sorted(o["rozmiar"] for o in opisy)[len(opisy) // 2] if opisy else 40
        zostaw = maska_linii(ciemne, int(max(60, 4 * srodek)))
        grafika = czysty.copy()
        for i in przyjete:
            for bx in (T[i]["box"], T[i].get("box2")):
                if bx:
                    x0, y0, x1, y1 = max(0, bx[0] - 2), max(0, bx[1] - 2), bx[2] + 2, bx[3] + 2
                    blok = grafika[y0:y1, x0:x1]
                    blok[~zostaw[y0:y1, x0:x1]] = 255
        warstwa = przezroczysta(grafika)
        for kb, _ in ksztalty:                         # zdjęcie (prawie cały prostokąt zadrukowany) zostaje nieprzezroczyste
            x0, y0, x1, y1 = kb
            pelne = warstwa[..., 3] > 8
            if pelne[y0:y1, x0:x1].mean() > 0.9:
                zmiana = True                          # rozszerz do brzegów zdjęcia (jasne partie nie liczyły się jako tusz)
                while zmiana:
                    zmiana = False
                    if y0 > 0 and pelne[y0 - 1, x0:x1].mean() > 0.9:
                        y0, zmiana = y0 - 1, True
                    if y1 < pelne.shape[0] and pelne[y1, x0:x1].mean() > 0.9:
                        y1, zmiana = y1 + 1, True
                    if x0 > 0 and pelne[y0:y1, x0 - 1].mean() > 0.9:
                        x0, zmiana = x0 - 1, True
                    if x1 < pelne.shape[1] and pelne[y0:y1, x1].mean() > 0.9:
                        x1, zmiana = x1 + 1, True
                warstwa[y0:y1, x0:x1, 3] = 255
                warstwa[y0:y1, x0:x1, :3] = grafika[y0:y1, x0:x1]
        Image.fromarray(warstwa).save(kat / "grafika" / f"{s}.png", optimize=True)
        strony.append({"strona": s, "w": round(czysty.shape[1] * na_pt, 2), "h": round(czysty.shape[0] * na_pt, 2),
                       "grafika": f"grafika/{s}.png", "linie": linie})
        print(f"  {s}: {len(linie)} wierszy tekstu, {len(T) - len(przyjete)} elementów zostało grafiką")

    (kat / "dokument.json").write_text(json.dumps({"font": font, "tlo": u.get("tlo", "#ffffff"),
                                                  "kolor_tekstu": u.get("kolor_tekstu"), "strony": strony},
                                                  ensure_ascii=False), encoding="utf-8")
    (kat / "dokument.typ").write_text(SZABLON.format(font=font), encoding="utf-8")
    (pr.wynik / "dokument.txt").write_text("\n".join(tekst_calosc) + "\n", encoding="utf-8")
    zbuduj_pdf(st, pr)


def zbuduj_pdf(st, pr) -> None:
    """Składa PDF z pliku dokument.json (także po ręcznych zmianach w edytorze)."""
    kat = pr.wynik / "dokument"
    pdf = pr.wynik / "dokument.pdf"
    r = subprocess.run([str(st.TYPST), "compile", str(kat / "dokument.typ"), str(pdf)], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("Typst zgłosił błąd:\n" + r.stderr)
    print(f"Dokument: {pdf}\nTekst: {pr.wynik / 'dokument.txt'}")

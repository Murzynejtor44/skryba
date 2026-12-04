#!/usr/bin/env python3
"""Sprawdza wykrywanie kursywy i pogrubienia na sztucznych stronach, w których wyróżnione wyrazy są znane.

Składa w Typst po jednej stronie w trzech krojach (zwykły tekst przeplatany wyrazami kursywą i pogrubionymi),
rozmywa ją jak słaby skan 150 dpi, czyta Tesseractem i porównuje to, co wykrył skryba, z prawdą.

Użycie: python3 testy/test_kursywa.py
"""
import importlib.util
import random
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageFilter

spec = importlib.util.spec_from_file_location("skryba", Path(__file__).resolve().parent.parent / "skryba.py")
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)

ZWYKLE = ("dom okno stół krzesło ulica miasto rzeka drzewo ogród ptak kamień droga chmura deszcz wiatr słońce księżyc "
          "gwiazda morze góra las pole łąka most wieża zamek brama ściana dach komin piec lampa książka zeszyt pióro "
          "obraz zegar lustro dywan szafa łóżko i w z na do od po że się nie to jest był mały duży stary nowy").split()
KURSYWA = "zielony niebieski czerwony żółty fioletowy pomarańczowy srebrny złocisty purpurowy błękitny turkusowy".split()
GRUBE = "żelazo miedź srebro złoto cyna ołów nikiel chrom kobalt platyna tytan wolfram mangan".split()


def main() -> None:
    random.seed(7)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for nr, font in enumerate(("Libertinus Serif", "Liberation Serif", "DejaVu Serif"), 1):
            czesci = []
            for _ in range(26):
                czesci.append(" ".join(random.choice(ZWYKLE) for _ in range(random.randint(6, 14))))
                los = random.random()
                if los < 0.55:
                    czesci.append("#emph[" + " ".join(random.choice(KURSYWA) for _ in range(random.choice([1, 1, 2, 3, 5]))) + "]")
                elif los < 0.85:
                    czesci.append("#strong[" + " ".join(random.choice(GRUBE) for _ in range(random.choice([1, 1, 2, 3]))) + "]")
            (tmp / "s.typ").write_text(
                '#set page(width: 105mm, height: 172mm, margin: (x: 12mm, y: 14mm))\n'
                f'#set text(font: "{font}", size: 9.6pt, lang: "pl")\n#set par(justify: true, leading: 0.6em)\n'
                + ", ".join(czesci) + ".\n", encoding="utf-8")
            subprocess.run([str(st.TYPST), "compile", "--ppi", "150", "--pages", "1", str(tmp / "s.typ"), str(tmp / "s-{p}.png")],
                           check=True, capture_output=True)
            obraz = Image.open(tmp / "s-1.png").convert("L").filter(ImageFilter.GaussianBlur(0.7))
            obraz = obraz.resize((obraz.width * 3, obraz.height * 3), Image.LANCZOS)
            obraz.save(tmp / "p001.png", dpi=(450, 450))
            cmd = ["tesseract", str(tmp / "p001.png"), str(tmp / "p001"), "-l", "pol", "--dpi", "450", "--psm", "6",
                   "-c", "tessedit_create_tsv=1", "-c", "tessedit_create_hocr=1"]
            if (st.TESSDATA / "pol.traineddata").exists():
                cmd[3:3] = ["--tessdata-dir", str(st.TESSDATA)]
            subprocess.run(cmd, check=True, capture_output=True)
            T = st.tokeny_tesseract(tmp / "p001.tsv")
            st.oznacz_styl(T, tmp / "p001.png")
            for cecha, nazwa, zbior in (("kur", "kursywa", set(KURSYWA)), ("pog", "pogrubienie", set(GRUBE))):
                slowa = [t for t in T if sum(ch.isalpha() for ch in t["t"]) >= 3]
                prawda = [st.klucz(t["t"]).lower() in zbior for t in slowa]
                wykryte = [bool(t.get(cecha)) for t in slowa]
                trafione = sum(p and w for p, w in zip(prawda, wykryte))
                falszywe = sum(w and not p for p, w in zip(prawda, wykryte))
                print(f"{font:17s} {nazwa:12s}: wyrazów {sum(prawda):3d}, trafione {trafione:3d}, "
                      f"zgubione {sum(prawda) - trafione:2d}, fałszywe {falszywe:2d}")


if __name__ == "__main__":
    main()

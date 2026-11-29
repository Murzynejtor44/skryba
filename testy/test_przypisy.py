#!/usr/bin/env python3
"""Sprawdza na ręcznie ułożonych przykładach obsługę przypisów, kursywy i zapisu Markdown w skryba.

Użycie: python3 testy/test_przypisy.py   (wypisuje „wszystko w porządku” albo pierwszy błąd)
"""
import importlib.util
from pathlib import Path

NARZEDZIE = Path(__file__).resolve().parent.parent / "skryba.py"
spec = importlib.util.spec_from_file_location("skryba", NARZEDZIE)
st = importlib.util.module_from_spec(spec)
spec.loader.exec_module(st)


def toki(tekst: str, **cechy) -> list[dict]:
    """Tokeny z tekstu; „|” zaczyna nowy akapit."""
    out = []
    for nr, ak in enumerate(tekst.split("|")):
        for i, m in enumerate(st.RE_TOK.finditer(ak)):
            out.append({"t": m.group(), "sp": i == 0 or ak[m.start() - 1].isspace(), "par": i == 0 and nr > 0, "nag": False, **cechy})
    return out


def test_jeden_przypis():
    strona = toki("Gmach w nowomowie * — odcinał się.") + toki("* Nowomowa była językiem.", prz=True)
    strona[-6]["par"] = True
    glowne, wolne, dalszy, ost, uwagi = st.rozdziel_przypisy(strona, "p011")
    assert not wolne and not dalszy and not uwagi, (wolne, dalszy, uwagi)
    znak = [t for t in glowne if "przypis" in t]
    assert len(znak) == 1 and st.sklej(znak[0]["przypis"]) == "Nowomowa była językiem."
    znak[0]["id"] = "p011-1"
    assert st.sklej(glowne, md=True) == "Gmach w nowomowie[^p011-1] — odcinał się.", st.sklej(glowne, md=True)
    assert st.sklej(glowne) == "Gmach w nowomowie* — odcinał się."


def test_dwa_przypisy_z_nawiasem():
    strona = toki("Pierwszy wyraz*) i drugi wyraz**) w zdaniu (z nawiasem).")
    strefa = toki("*) Objaśnienie pierwsze.|**) Objaśnienie drugie.", prz=True)
    strefa[0]["par"] = True
    glowne, wolne, dalszy, ost, uwagi = st.rozdziel_przypisy(strona + strefa, "p096")
    przypisy = [t for t in glowne if "przypis" in t]
    assert [st.sklej(p["przypis"]) for p in przypisy] == ["Objaśnienie pierwsze.", "Objaśnienie drugie."], przypisy
    for nr, p in enumerate(przypisy, 1):
        p["id"] = f"p096-{nr}"
    assert st.sklej(glowne, md=True) == "Pierwszy wyraz[^p096-1] i drugi wyraz[^p096-2] w zdaniu (z nawiasem).", st.sklej(glowne, md=True)
    assert ost is not None and not uwagi


def test_przypis_bez_odsylacza_i_gwiazdka_bez_przypisu():
    glowne, wolne, dalszy, ost, uwagi = st.rozdziel_przypisy(toki("Tekst bez znaku.") + toki("* Zgubiony odsyłacz.", prz=True), "p020")
    assert len(wolne) == 1 and len(uwagi) == 1 and "bez odsyłacza" in uwagi[0]
    glowne, wolne, dalszy, ost, uwagi = st.rozdziel_przypisy(toki("Tekst ze znakiem * w środku."), "p021")
    assert not wolne and len(uwagi) == 1 and "nie ma do niego przypisu" in uwagi[0]
    assert st.sklej(glowne, md=True) == "Tekst ze znakiem \\* w środku."


def test_ciag_dalszy_i_rozdzielnik():
    glowne, wolne, dalszy, ost, uwagi = st.rozdziel_przypisy(toki("Zwykły tekst.") + toki("dalsza część przypisu z poprzedniej strony.", prz=True), "p030")
    assert st.sklej(dalszy) == "dalsza część przypisu z poprzedniej strony." and not wolne
    glowne, wolne, dalszy, ost, uwagi = st.rozdziel_przypisy(toki("Koniec części.|* * *|Początek następnej."), "p031")
    assert not uwagi and not any("przypis" in t for t in glowne)


def test_kursywa_w_markdownie():
    t = toki("Zwykły ") + toki("wyraz kursywą, dalej", kur=True) + toki(" i znów zwykły.")
    t[1]["sp"] = True
    t[-4]["sp"] = True
    assert st.sklej(t, md=True) == "Zwykły *wyraz kursywą, dalej* i znów zwykły.", st.sklej(t, md=True)
    t = toki("gruby", pog=True) + toki(" oraz ") + toki("oba", kur=True, pog=True)
    t[1]["sp"] = t[2]["sp"] = True
    assert st.sklej(t, md=True) == "**gruby** oraz ***oba***", st.sklej(t, md=True)


def test_markdown_do_skladu():
    md = ("## Tytuł\n\nAkapit z *kursywą*, **pogrubieniem** i przypisem[^a]. Gwiazdka \\* dosłowna.\n\n"
          "[^a]: Treść z *kursywą*.\n\n> WIERSZ WCIĘTY\n\n* * *\n\nOstatni akapit w domu.\n")
    akap, ile, uwagi = st.wczytaj_md(md)
    assert [a["r"] for a in akap] == ["n", "a", "w", "s", "a"] and ile == 1 and not uwagi, (akap, uwagi)
    fr = akap[1]["t"]
    assert fr[1] == {"t": "kursywą", "k": True} and fr[3] == {"t": "pogrubieniem", "b": True}
    assert fr[5] == {"p": [{"t": "Treść z "}, {"t": "kursywą", "k": True}, {"t": "."}]}, fr[5]
    assert fr[6]["t"].endswith("Gwiazdka * dosłowna.")
    assert akap[4]["t"][0]["t"] == "Ostatni akapit w domu." and akap[4].get("w")
    akap, ile, uwagi = st.wczytaj_md("Tekst[^x] i tyle.\n\n[^y]: Sierota.\n")
    assert len(uwagi) == 2


def test_gwiazdka_czy_cudzyslow():
    T = toki('słowo * dalej "cytat* koniec')
    Q = toki('słowo * dalej "cytat" koniec')
    T2 = st.popraw_gwiazdki(T, [Q])
    assert [t["t"] for t in T2] == ["słowo", "*", "dalej", '"', "cytat", '"', "koniec"], [t["t"] for t in T2]
    T3 = st.popraw_gwiazdki(toki("wyraz* dalej"), [toki("wyraz dalej")])        # przyklejona, nikt nie potwierdza
    assert T3[1]["t"] == '"'
    T4 = st.popraw_gwiazdki(toki("wyraz*) dalej"), [toki("wyraz dalej")])       # zapis odsyłacza „*)” zostaje
    assert T4[1]["t"] == "*"


def test_znak_specjalny():
    sl = st.Slownik()
    kto, flaga, powod = st.decyzja(("*",), (), (), "słowo", "dalej", sl)
    assert (kto, flaga, powod) == ("T", True, "znak-specjalny"), (kto, flaga, powod)
    kto, flaga, powod = st.decyzja((), ("*",), (), "słowo", "dalej", sl)
    assert (kto, flaga) == ("Q", True)
    kto, flaga, powod = st.decyzja(("*",), ("*",), (), "słowo", "dalej", sl)
    assert (kto, flaga) == ("T", False)
    kto, flaga, powod = st.decyzja(("§",), ("§",), ("8",), "", "1", sl)
    assert (kto, flaga) == ("T", False)


if __name__ == "__main__":
    for nazwa, f in sorted(globals().items()):
        if nazwa.startswith("test_"):
            f()
            print("ok:", nazwa)
    print("wszystko w porządku")

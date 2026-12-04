#!/usr/bin/env python3
"""Test regresji: czy zmiana w programie zmienia tekst gotowej książki.

Robi tymczasową kopię projektu (strony i odczyty silników jako dowiązania, decyzje i ustawienia jako kopie),
uruchamia od nowa kroki „porownaj” i „zloz” i pokazuje akapity, które wyszły inaczej niż w wynik/ksiazka.md
projektu. Projekt nie jest zmieniany. Każdą różnicę sprawdź na skanie (strony/pNNN.png): to albo poprawka,
albo nowy błąd. Ręczne poprawki w ksiazka.md projektu też wyjdą jako różnice.

    python3 testy/regresja.py ../praca/NAZWA
"""
import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROGRAM = Path(__file__).resolve().parent.parent / "skryba.py"


def akapity(md: str) -> list[str]:
    return [re.sub(r"\s+", " ", a).strip() for a in md.split("\n\n") if a.strip()]


def skrot(a: str) -> str:
    return a if len(a) <= 70 else a[:40] + "…" + a[-25:]


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    projekt = Path(sys.argv[1]).resolve()
    if json.loads((projekt / "ustawienia.json").read_text(encoding="utf-8")).get("tryb") == "dokument":
        sys.exit("Ten test jest dla książek (porównuje wynik/ksiazka.md).")
    stary = (projekt / "wynik" / "ksiazka.md").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="regresja_") as tmp:
        kopia = Path(tmp)
        for nazwa in ("strony", "silniki"):
            (kopia / nazwa).symlink_to((projekt / nazwa).resolve())
        shutil.copytree(projekt / "scalone", kopia / "scalone")      # potrzebne do przeniesienia decyzji
        for nazwa in ("decyzje.json", "ustawienia.json"):
            if (projekt / nazwa).exists():
                shutil.copy(projekt / nazwa, kopia / nazwa)
        for krok in (["porownaj", str(kopia), "--od-nowa"], ["zloz", str(kopia)]):
            r = subprocess.run([sys.executable, str(PROGRAM), *krok], capture_output=True, text=True)
            if r.returncode:
                sys.exit(r.stdout + r.stderr)
        nowy = (kopia / "wynik" / "ksiazka.md").read_text(encoding="utf-8")
    a, b = akapity(stary), akapity(nowy)
    roznic = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            roznic += 1
            print("było:", " | ".join(skrot(x) for x in a[i1:i2][:3]))
            print("jest:", " | ".join(skrot(x) for x in b[j1:j2][:3]), "\n")
    print(f"Akapitów: było {len(a)}, jest {len(b)}. Różnic: {roznic}.")


if __name__ == "__main__":
    main()

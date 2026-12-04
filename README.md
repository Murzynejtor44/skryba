# Skryba

Skryba zamienia zeskanowany PDF (którego nie da się edytować) na PDF z prawdziwym tekstem. Ma dwa tryby:

- **książka**: składa tekst od nowa w równy, czysty PDF do druku,
- **dokument**: zachowuje wygląd strony, a grafiki, pieczątki i podpisy zostawia jako obrazki.

> Claude AI slop, vibecoded 100% for fun (czyt. zrobione w całości przez Claude).

**Czym różni się od zwykłego OCR (np. w Wordzie):** każdą stronę czytają trzy programy, a Skryba porównuje
wyniki i pyta Cię tylko tam, gdzie się nie zgadzają. Dzięki temu błędów jest prawie zero. Działa bez
internetu, ale wolno (ok. minuty na stronę).

**Jak działa:** Tesseract (zwykły OCR) i dwa modele AI na karcie graficznej (Qwen i MinerU) czytają stronę,
program porównuje odczyty słowo po słowie, a sporne miejsca poprawiasz klawiszem 1, 2 albo 3.

**Wymagania:** Linux (Ubuntu, KDE neon, Debian), karta graficzna z ok. 8 GB pamięci (Vulkan),
ok. 10 GB miejsca na dysku, teksty po polsku.

## Instalacja

```bash
git clone https://github.com/Murzynejtor44/skryba.git
```

```bash
sudo apt install tesseract-ocr tesseract-ocr-pol poppler-utils aspell aspell-pl aspell-en python3-pil python3-numpy python3-pikepdf python3-pyqt6.qtwebengine python3-venv fonts-liberation curl
```

```bash
bash skryba/instalacja.sh
```

Skrypt pobiera ok. 10 GB (llama.cpp z Vulkanem, model Qwen3.5-9B, modele Tesseracta, MinerU, Typst) i dodaje
Skrybę do menu programów. Narzędzia (`narzedzia/`) i projekty (`praca/`) trafiają do `~/.local/share/skryba`,
albo do folderu nadrzędnego programu, jeśli jest w nim `narzedzia/`, albo tam, gdzie wskazuje zmienna `SKRYBA_DANE`.

**Odinstalowanie:** prawy przycisk na Skrybie w menu → „Odinstaluj Skrybę” (albo `python3 skryba/aplikacja.py --odinstaluj`).
Znika skrót i ikona. Projekty i narzędzia zostają na dysku, a program podaje, gdzie są.

## Używanie

Skryba otwiera się z menu programów we własnym oknie. Zamknięcie okna kończy program, nic nie zostaje w tle.

1. **+ Nowy projekt** (albo przeciągnięcie PDF do okna): nazwa, plik, tryb, ewentualnie zakres stron.
2. **Uruchom / wznów**: trzy silniki czytają strony. 259 stron to ok. 4,5 godziny. Można przerwać i wznowić.
3. **Korekta**: wycinek skanu i warianty odczytu. Klawisze: `1` `2` `3` wybór, `0` „nic tu nie ma” (pieczątka,
   numer strony, plama), `Spacja` podpowiedź, `E` własna poprawka, `←` `→` nawigacja.
4. **Wynik**
   - książka: `ksiazka_A5.pdf` do czytania i `ksiazka_A5_skladki.pdf` do druku i zszycia (druk dwustronny,
     odwracanie wzdłuż krótszej krawędzi; najpierw sprawdź na dwóch arkuszach),
   - dokument: `dokument.pdf`; w edytorze można poprawić, przesunąć albo usunąć wiersz i zmienić kolory.

„Pliki projektu” w oknie pokazują wszystko, co program wytworzył.

Przed składem książki można ręcznie poprawić `wynik/ksiazka.md`: pusta linia to nowy akapit, `## Tytuł` to nagłówek,
`*kursywa*`, `> wiersz` to wiersz wcięty, `słowo[^p011-1]` to odsyłacz, a `[^p011-1]: treść` to przypis.

Bez okna, w przeglądarce: `python3 skryba/gui.py`, adres `http://127.0.0.1:8760/`.

## Z terminala

```bash
python3 skryba/skryba.py wszystko PLIK.pdf praca/nazwa --tryb ksiazka
```

```bash
python3 skryba/skryba.py korekta praca/nazwa
```

```bash
python3 skryba/skryba.py zloz praca/nazwa
```

```bash
python3 skryba/skryba.py sklad praca/nazwa --format A5 --tytul "Tytuł" --autor "Autor"
```

Wszystkie kroki i opcje: `python3 skryba/skryba.py --help`. Każdy krok pomija gotowe strony, a `--od-nowa` powtarza.

## Ograniczenia

- Książka: proza w jednym łamie, prosty skład (jeden krój, akapity, nagłówki, przypisy pod linią).
- Błędy wspólne wszystkim trzem silnikom przechodzą niezauważone. Przeczytaj tekst i `wynik/uwagi.txt`.
- Dokument: jeden krój na cały dokument; tekst nachodzący na grafikę może zostać częściowo wymazany.

## Gdy coś nie działa

- **Qwen nie startuje:** zobacz `dziennik_llama.log` w projekcie. Przy braku pamięci karty zmniejsz `WARSTWY_GPU`
  na górze `skryba.py`.
- **„Działa jeszcze serwer llama.cpp”:** `pkill -f llama-server`.
- **Przypis bez odsyłacza:** w `wynik/ksiazka.md` przenieś `[^pNNN-1]` za właściwe słowo i złóż ponownie.

## Testy i licencja

Testy są w `testy/`, a opis każdego jest na początku pliku. Szybki test bez danych: `python3 skryba/testy/test_przypisy.py`.

Licencja GNU GPL 3 lub nowsza (`LICENSE`): zmienione wersje też muszą być otwarte. Repozytorium zawiera tylko kod.
Modele i programy pobierane przez `instalacja.sh` mają własne licencje (m.in. MinerU: AGPL-3.0).

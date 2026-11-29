# Skryba

**Skryba robi ze zeskanowanej książki albo pisma prawdziwy tekst**, który można zaznaczyć, skopiować,
poprawić i wydrukować od nowa. Na wejściu jest PDF, w którym strony są tylko zdjęciami (tak wyglądają
skany z biblioteki, z archive.org albo z ksero). Na wyjściu dostajesz albo nowo złożoną książkę gotową
do druku, albo pismo odtworzone tak, jak wyglądało, ale z tekstem, który da się edytować.

> Claude AI slop, vibecoded 100% for fun.

## Czym to się różni od „PDF do Worda” i zwykłego OCR

- **Mniej błędów i wiadomo, gdzie ich szukać.** Zwykłe rozpoznawanie tekstu (OCR) w Wordzie, Adobe czy
  Google czyta stronę raz, jednym programem, i pomyłki zostawia po cichu. Skryba czyta każdą stronę trzy
  razy, trzema różnymi programami, i porównuje odczyty słowo po słowie. To, co się zgadza, przyjmuje.
  Tam, gdzie odczyty się różnią, pokazuje Ci wycinek skanu i warianty do wyboru (zwykle 1–2 miejsca na
  stronę). W testach na starym druku klasyczny OCR robił 13 błędów na stronę, najlepszy pojedynczy model
  AI 3, a Skryba po porównaniu prawie zero (szczegóły niżej, w „Wynikach testów”).
- **Książka zostaje książką.** Word i podobne programy przy zamianie PDF-a próbują odtworzyć wygląd
  strony (ramki, pola tekstowe, połamane wiersze) i układ często się rozsypuje. Skryba w trybie **książka** wyjmuje sam tekst (akapity, przypisy dolne, kursywa) i składa go od nowa,
  np. w formacie A5, także jako składki do zszycia. Pieczątki biblioteki, numery stron i plamy nie trafiają
  do tekstu.
- **Pismo zostaje pismem.** W trybie **dokument** tekst stoi tam, gdzie na skanie, a logo, pieczątki,
  podpisy i linie tabel zostają jako obrazki wycięte ze skanu.
- **Wszystko na Twoim komputerze.** Bez chmury i bez konta, skany nigdzie nie wychodzą. Internet jest
  potrzebny tylko raz, przy instalacji.
- **Za to wolniej i potrzebna jest mocna karta graficzna:** około minuty na stronę, więc książka na
  260 stron to ok. 4,5 godziny pracy komputera (można przerywać i wznawiać).

## Jak to działa w skrócie

1. Program wycina strony z PDF-a.
2. Każdą stronę czytają trzy programy: **Tesseract** (klasyczny OCR: nie zmyśla słów, ale myli znaki),
   **Qwen3.5-9B** (model AI, który „patrzy” na obraz strony: najdokładniejszy, ale potrafi po cichu podmienić
   słowo na inne) i **MinerU** (model AI do dokumentów, dobrze rozpoznaje m.in. przypisy). Oba modele AI
   działają lokalnie, na karcie graficznej.
3. Odczyty są porównywane słowo po słowie. Spory rozstrzyga głosowanie, słownik i reguły interpunkcji.
   Czego nie da się rozstrzygnąć pewnie, trafia do Ciebie do korekty (wybór klawiszem 1, 2 albo 3).
4. Na koniec powstaje PDF: nowy skład książki albo odtworzone strony pisma, plus sam tekst.

## Wymagania

- Linux: Ubuntu, KDE neon albo Debian (na innych dystrybucjach pakiety trzeba dobrać samemu).
- Karta graficzna z ok. 8 GB pamięci i działającym Vulkanem (AMD, Intel albo NVIDIA).
- Ok. 14 GB miejsca na dysku na narzędzia i modele (instalator pobiera ok. 10 GB, jednorazowo).
- Teksty drukowane po polsku (pisma także z angielskim). Pismo odręczne, np. podpisy, zostaje obrazkiem.
- Python 3 z PyQt6, żeby mieć okno programu. Bez PyQt6 Skryba działa w przeglądarce.

Instalacja jest opisana niżej, w części „Instalacja”.

## Uruchomienie

Skryba jest w menu programów (ikona z kartką i piórem) — uruchamia się ją jak każdy inny program.
Otwiera się własne okno, bez przeglądarki i bez terminala. Pliki wynikowe (PDF, tekst) klikane w oknie
otwierają się w programach systemowych. Zamknięcie okna kończy program — w tle nic nie zostaje
(trwające rozpoznawanie jest najpierw porządnie przerywane, po potwierdzeniu; można je później wznowić).
Ponowne kliknięcie Skryby w menu, gdy już jest otwarta, pokazuje otwarte okno.

**Instalacja w menu** (robi to też `instalacja.sh`):

```bash
python3 skryba/aplikacja.py --zainstaluj
```

**Odinstalowanie:** prawy przycisk na Skrybie w menu programów → „Odinstaluj Skrybę”, albo:

```bash
python3 skryba/aplikacja.py --odinstaluj
```

Usuwa skrót i ikonę. Projekty (`praca/`) i pobrane narzędzia (`narzedzia/`, ok. 14 GB) zostają na dysku —
program podaje, gdzie są; jeśli nie są potrzebne, usuwa się je zwykłym menedżerem plików.

Bez okna, w przeglądarce (np. na komputerze bez PyQt6): `python3 skryba/gui.py` otwiera
`http://127.0.0.1:8760/`. Serwer słucha tylko na tym komputerze.

### Praca w oknie programu

1. **Nowy projekt** — przycisk „+ Nowy projekt" (albo przeciągnięcie pliku PDF do okna): nazwa, plik PDF,
   tryb (książka albo dokument), opcjonalnie zakres stron. „Usuń projekt" przenosi projekt do kosza
   systemu (można go przywrócić); „Pokaż folder" otwiera jego folder.
2. **Rozpoznawanie tekstu** — przycisk „Uruchom / wznów". Trzy silniki czytają każdą stronę, a program
   porównuje ich odczyty. Przebieg widać na dole strony. Można przerwać i wznowić.
3. **Korekta miejsc spornych** — program pokazuje wycinek skanu i warianty odczytu. Klawisze: `1` `2` `3`
   wybór wariantu, `0` „nic tu nie ma", `Spacja` zatwierdzenie podpowiedzi, `E` własna poprawka,
   `←` `→` nawigacja. Decyzje zapisują się od razu. Pieczątek, numerów stron i plam nie przepisuje się —
   wybiera się „nic tu nie ma" (wpisana pieczątka trafiłaby do tekstu książki). Gdy sporne miejsce
   ma trafić do tekstu jako nagłówek, korekta to pokazuje.
4. **Wynik**
   - Książka: wybierasz format strony, krój i stopień pisma, opcjonalnie stronę tytułową i liczbę arkuszy
     w składce. Powstaje `ksiazka_A5.pdf` (do czytania) i `ksiazka_A5_skladki.pdf` (do druku i zszycia).
     Przypisy dolne trafiają na dół strony pod linię. Pola wyboru decydują, czy zachować kursywę
     (domyślnie tak) i pogrubienie (domyślnie nie) oraz czy złożyć tekst od nowa, gdy `ksiazka.md` był
     poprawiany ręcznie. Pole „Napisy z pieczątek do pominięcia" zawiera napisy usuwane z tekstu
     (domyślnie pieczątki bibliotek, np. „Biblioteka Narodowa"); dopisz tam napisy pieczątek ze swojego skanu.
   - Dokument: „Złóż dokument (PDF)" tworzy `dokument.pdf` (do wyboru krój, kolor tła i jeden kolor tekstu
     albo kolory jak na skanie). W edytorze dokumentu można kliknąć dowolny
     wiersz i poprawić tekst, przesunąć wiersz (Alt + przeciągnięcie) albo go usunąć (wyczyszczenie tekstu),
     po czym złożyć PDF ponownie.

**Pliki projektu** — w oknie projektu jest przeglądarka wszystkiego, co program wytworzył: wyniki (PDF z podglądem
stron, tekst, uwagi), tekst każdej strony, strony skanu, odczyty każdego silnika i warstwa grafiki dokumentu.
„Otwórz w programie" otwiera plik w programie systemowym.

Projekty leżą w folderze `praca/` w katalogu danych (patrz „Instalacja"). Są tam dwa gotowe przykłady:
`przyklad_ksiazka` i `przyklad_pismo`.

## Jak to działa

1. Każdą stronę czytają trzy niezależne silniki:
   - **Tesseract** — klasyczny OCR. Nie zmyśla słów, myli pojedyncze znaki (głównie przecinek z kropką).
     Podaje też położenie każdego wyrazu na stronie.
   - **Qwen3.5-9B** — ogólny model AI uruchamiany przez llama.cpp na karcie graficznej. Najdokładniejszy,
     ale potrafi po cichu podmienić słowo na inne poprawne.
   - **MinerU** — model AI do dokumentów. Gubi polskie znaki, za to dobrze rozstrzyga remisy.
2. Program porównuje trzy odczyty słowo po słowie. Tam, gdzie się zgadzają, tekst jest przyjęty.
   Różnice rozstrzyga głosowaniem, słownikiem (aspell) i regułami interpunkcji.
3. Miejsca, których nie umie rozstrzygnąć pewnie, pokazuje do ręcznej korekty.
4. Książka: z tekstu powstaje nowy skład w programie Typst.
   Dokument: tekst jest stawiany w miejscach wskazanych przez Tesseracta, w dopasowanym stopniu pisma,
   z zachowaniem pogrubień i koloru; pod spodem leży skan z wymazanym tekstem.

### Przypisy dolne, znaki specjalne, kursywa

- **Przypisy dolne.** Objaśnienie na dole strony program poznaje po drobniejszym piśmie oraz po znaku
  przypisu (`*`, `**`, `*)`, `†`, `1)`, `¹)`) albo większym odstępie od tekstu. Niezależnie wskazuje je
  MinerU, który sam oznacza blok przypisów. Treść przypisu jest wyjmowana z tekstu głównego i wiązana
  z odsyłaczem w tekście: gwiazdką albo cyfrą w indeksie górnym. W nowym składzie przypis stoi na dole tej
  strony, na której wypadł odsyłacz, pod krótką linią; znaki liczą się od nowa na każdej stronie.
  Przypis ciągnący się na następną stronę jest sklejany.
- **Przypisy numerowane.** Cyfrę w indeksie górnym czyta zwykle tylko Qwen (Tesseract widzi w tym miejscu
  `?`, `!` albo `*`). Jeśli na dole tej samej strony jest przypis o tym numerze, odsyłacz jest przyjmowany
  bez pytania. Skład używa takich znaków jak oryginał (gwiazdki albo cyfry); można to zmienić opcją
  `--przypisy` albo polem „Znaki przypisów".
- **Kontrola przypisów.** Krok `porownaj` wypisuje strony z przypisami. Jeżeli przypis nie ma odsyłacza
  w tekście (albo odwrotnie), program nic nie gubi: przypis staje za ostatnim wyrazem swojej strony,
  a miejsce jest wymienione w `wynik/uwagi.txt`. Odsyłacz przenosi się potem ręcznie w `ksiazka.md`.
- **Gwiazdka a cudzysłów.** Tesseract często czyta cudzysłów zamykający jako gwiazdkę przyklejoną do wyrazu.
  Gwiazdka zostaje gwiazdką, gdy widzi ją drugi silnik albo gdy stoi osobno. Znaki `*`, `†`, `‡`, `§`, `№`
  widziane tylko przez jeden silnik nie znikają po cichu — trafiają do ręcznej korekty.
- **Kursywa i pogrubienie.** Program mierzy na obrazie pochylenie liter i grubość kreski każdego wyrazu
  i porównuje z resztą strony. Kursywa jest przenoszona domyślnie; wyróżnienie musi zaczynać się wyrazem
  zmierzonym pewnie, więc pojedyncze krótkie wyrazy kursywą mogą umknąć. Pogrubienie w trybie książki jest
  opcją, bo nierówno odbity druk wygląda miejscami jak pogrubiony. Lista wykrytych wyróżnień jest
  w `wynik/uwagi.txt`.
- **Wiersze wcięte.** Hasła, cytaty i poezja wcięte głębiej niż akapit zostają osobnymi wierszami z wcięciem.

### Zasady rozstrzygania

- Tesseract i Qwen są głównymi świadkami, bo mylą się w zupełnie inny sposób. Gdy są zgodni, tekst jest przyjęty.
- Gdy się różnią, rozstrzyga MinerU. Dwa silniki „wzrokowe" (Tesseract + MinerU) przegłosowują Qwen,
  jeśli ich odczyt jest poprawnym słowem.
- Różnica tylko w polskich znakach: wygrywa wariant, który jest w słowniku, jeśli drugi nie jest.
- Spór przecinek/kropka: przed małą literą wygrywa przecinek, przed nowym akapitem kropka.
- Do ręcznego sprawdzenia trafiają miejsca, w których każdy silnik czyta inaczej, oba warianty są poprawnymi
  słowami, silniki zgodnie czytają wyraz spoza słownika albo interpunkcja przeczy układowi tekstu.
- Program nie uwspółcześnia pisowni. Błąd drukarski z oryginału pokaże jako miejsce sporne.
- W trybie dokumentu to, czego nie potwierdza żaden drugi silnik (np. odręczny podpis odczytany jako
  przypadkowe litery), nie staje się tekstem, tylko zostaje grafiką.

## To samo z terminala

Każdy krok okna programu jest zwykłym poleceniem. `praca/nazwa` to katalog roboczy projektu.

```bash
python3 skryba/skryba.py wszystko KSIAZKA.pdf praca/nazwa --tryb ksiazka
```

```bash
python3 skryba/skryba.py korekta praca/nazwa
```

```bash
python3 skryba/skryba.py zloz praca/nazwa
```

W trybie dokumentu `zloz` przyjmuje też `--font`, `--tlo "#ffffff"` i `--kolor-tekstu "#1a1a1a"`
(albo `oryginalny` — kolory ze skanu). Kolory zostają zapamiętane w projekcie.

```bash
python3 skryba/skryba.py sklad praca/nazwa --format A5 --tytul "Tytuł" --autor "Autor" --podtytul "przełożył …"
```

Dla dokumentu: `--tryb dokument` w pierwszym poleceniu; `zloz` od razu tworzy `wynik/dokument.pdf`,
a `pdf` składa go ponownie po zmianach w edytorze. `stan` pokazuje, co już zrobione.

| Krok | Polecenie | Czas na stronę (ten komputer) |
|---|---|---|
| Wycięcie stron | `przygotuj PLIK.pdf PRACA` | ok. 1,5 s |
| Tesseract | `tesseract PRACA` | ok. 1–3 s |
| Qwen (karta graficzna) | `qwen PRACA` | książka ok. 45 s, dokument A4 ok. 25–65 s |
| MinerU (karta graficzna) | `mineru PRACA` | ok. 10 s |
| Porównanie | `porownaj PRACA` | poniżej 1 s |

Każdy krok pomija strony już zrobione; `--od-nowa` wymusza powtórzenie. Qwen i MinerU nie mogą działać
jednocześnie, bo oba potrzebują pamięci karty. Książka o 259 stronach to około 4,5 godziny pracy komputera.

Opcje składu książki:

| Opcja | Znaczenie | Domyślnie |
|---|---|---|
| `--format` | A4, A5, A6, B5, B6 albo wymiary w mm, np. `120x190` | A5 |
| `--font` | Libertinus Serif, P052, C059, Noto Serif, Liberation Serif | Libertinus Serif |
| `--rozmiar` | stopień pisma w punktach | 10.5 |
| `--skladka` | arkuszy w składce; `0` = jedna składka; `-1` = bez układu składek | 4 |
| `--tytul`, `--autor`, `--podtytul` | strona tytułowa (bez `--tytul` nie powstaje) | brak |

Druk składek: plik `…_skladki.pdf` drukuj dwustronnie z odwracaniem wzdłuż krótszej krawędzi.
Drukarka bez automatycznego dupleksu: najpierw strony nieparzyste pliku, potem odwrócony stos i strony
parzyste. Sposób odwracania zależy od drukarki, więc najpierw sprawdź go na dwóch arkuszach.

Opcje kroku `zloz` w trybie książki: `--kursywa tak|nie` (domyślnie tak), `--pogrubienie tak|nie`
(domyślnie nie), `--od-nowa`. Opcja kroku `sklad`: `--przypisy auto|gwiazdki|cyfry` (auto = jak w oryginale).

Zanim uruchomisz wielogodzinne rozpoznawanie, możesz zobaczyć, na których stronach są przypisy — wystarczą
kroki `przygotuj` i `tesseract` (kilka minut na całą książkę), a potem:

```bash
python3 pilotaz/skrypty/przypisy_podglad.py praca/nazwa
```

Przed składem można ręcznie poprawić `wynik/ksiazka.md` w dowolnym edytorze tekstu — skład bierze tekst
z tego pliku. Ręcznie poprawionego pliku krok `zloz` już nie nadpisze, chyba że dostanie `--od-nowa`
(poprawiona wersja zostaje wtedy w kopii obok). Zapis w tym pliku:

| Zapis | Znaczenie |
|---|---|
| pusta linia | nowy akapit |
| `## Tytuł` | nagłówek na środku |
| `*kursywa*`, `**pogrubienie**` | wyróżnienia |
| `słowo[^p011-1]` | odsyłacz do przypisu; można go przenieść za inne słowo |
| `[^p011-1]: treść` | treść przypisu (osobny akapit, w dowolnym miejscu pliku) |
| `> WIERSZ` | wiersz wcięty: hasło, cytat, poezja |
| `* * *` | rozdzielnik części tekstu |
| `\*` | dosłowna gwiazdka |

## Co powstaje w katalogu roboczym

| Ścieżka | Zawartość |
|---|---|
| `strony/`, `kolor/` | strony przygotowane do rozpoznawania; w trybie dokumentu także kolorowe kopie |
| `silniki/tesseract`, `silniki/qwen`, `silniki/mineru` | surowe odczyty każdego silnika |
| `scalone/pNNN.json` | wynik porównania: pewne słowa i miejsca sporne |
| `decyzje.json` | Twoje decyzje z korekty |
| `wynik/ksiazka.md`, `wynik/ksiazka_*.pdf` | książka: tekst, skład i składki |
| `wynik/uwagi.txt` | książka: przypisy do sprawdzenia, wykryte wyróżnienia, wyrazy spoza słownika |
| `wynik/dokument.pdf`, `wynik/dokument.txt` | dokument: odtworzone strony i sam tekst |
| `wynik/dokument/` | dokument: opis wierszy (`dokument.json`) i warstwa grafiki każdej strony |

## Wyniki testów

Tryb książki, sześć stron z ręcznie zweryfikowanym wzorcem (2178 słów), błędy na stronę:

| Silnik | Błędy na stronę |
|---|---|
| **skryba, bez ręcznej korekty** | **0,0** (1,5 miejsca spornego na stronę) |
| Qwen3.5-9B | 3,2 |
| MinerU, poziom standard | 8,5 |
| PaddleOCR-VL 1.6 | 11,7 |
| Tesseract (model best) | 13,0 |
| PP-OCRv6 (klasyczny Paddle) | 24,0 |
| MinerU, poziom basic | 47,2 |

Wynik „0,0" dotyczy stron, na których zasady były strojone, więc jest zawyżony. Na trzech innych stronach
wszystkie sprawdzone ze skanem rozstrzygnięcia automatyczne były trafne. Błędy wspólne wszystkim trzem
silnikom przechodzą niezauważone — po złożeniu tekstu warto go przeczytać i przejrzeć `wynik/uwagi.txt`.

Przypisy, kursywa i dłuższe próby (listopad 2026):

| Próba | Wynik |
|---|---|
| „Rok 1984", strony 9–38 pliku (`praca/rok1984_30stron`) | 58 miejsc spornych (1,9 na stronę); przypis ze strony 11 w składzie na dole strony pod linią; hasła wersalikami jako wiersze wcięte |
| „Rok 1984", cała książka, sam Tesseract (`praca/rok1984_cala`) | 6 przypisów z gwiazdką (strony pliku 11, 74, 83, 114, 136, 257), każdy z dopasowanym odsyłaczem; drobny druk wydawcy na stronie 6 zgłoszony jako tekst bez znaku przypisu; jedno fałszywe „wyróżnienie kursywą" na 259 stron |
| Sienkiewicz, „W pustyni i w puszczy", wyd. 1912, 27 stron z archive.org (`praca/w_pustyni_probka`) | 9 przypisów numerowanych na 8 stronach — wszystkie wykryte i związane z odsyłaczem; 43 miejsca sporne (1,6 na stronę); jedna plamka odczytana jako gwiazdka trafiła do korekty |
| Kursywa i pogrubienie na sztucznych stronach w trzech krojach (`test_kursywa.py`) | kursywa: 93% wyrazów trafionych, 0 fałszywych; pogrubienie: 100%, 0 fałszywych |
| Ustawa z 1919 r., 2 strony z Wikimedia Commons (`praca/ustawa_1919`, tryb dokumentu) | układ zachowany wiersz w wiersz, podpisy kursywą, część „Art." pogrubiona; 5 miejsc spornych |
| Strona gazety z 1921 r. z Wikimedia Commons (`praca/kurjer_1921`, tryb dokumentu) | łamy, ramka nekrologu i winieta na miejscu; 69 miejsc spornych; ozdobne i bardzo drobne kroje czytane z błędami |
| Testowe pismo urzędowe z logo, zdjęciem, okrągłą pieczątką i podpisem (`pilotaz/skrypty/pismo_z_grafika.py`) | logo, zdjęcie, pieczątka (z napisami w otoku i w środku) i podpis zostają grafiką, reszta jest tekstem; 0 miejsc spornych |
| „Rok 1984", cała książka po korekcie, porównanie z ręcznie poprawionym wynikiem | pieczątki biblioteki, numery stron i sygnatury arkuszy, plamki i zmyślona stopka wydawcy już nie trafiają do tekstu; wiersz pamiętnika i kwestie dialogu mają poprawne akapity; pyłek obok wyśrodkowanego numeru rozdziału nie psuje już nagłówka (2 rozdziały odzyskane, 4 akapity rozdzielone zgodnie ze skanem); 377 z 383 decyzji przeniesionych, pozostałe 6 miejsc program rozstrzyga tak samo |
| Składki „Roku 1984" (`pilotaz/skrypty/sprawdz_skladki.py`: tekst każdej połówki arkusza dopasowany do stron książki, arkusze „złożone” jak w ręku) | strony 1–267 po kolei, bez braków i powtórzeń; jedna pusta strona na końcu |

Dokładności tekstu w próbach z tej tabeli nie mierzyłem na wzorcu — sprawdzone są przypisy, układ i liczba
miejsc spornych.

Tryb dokumentu sprawdzony wcześniej na dwóch próbkach: jednostronicowym piśmie z logo, tabelą i pieczątką oraz
trzystronicowej umowie z odręcznymi podpisami. Układ, tabela, podpisy i wykropkowane linie zostają na miejscu.
Dokładności tekstu w tym trybie nie mierzyłem na wzorcu.

Skrypty i dane testów są w folderze `pilotaz/` obok programu. Nie ma go w repozytorium, bo zawiera skany książek.

## Ograniczenia

- Tryb książki jest do prozy w jednym łamie. Skład jest prosty: jeden krój, akapity z wcięciem, nagłówki
  na środku, przypisy pod linią.
- Przypisy: jeżeli żaden silnik nie odczyta odsyłacza w tekście (zdarza się przy bardzo drobnych cyfrach
  w indeksie górnym), treść przypisu i tak zostaje zachowana, a odsyłacz trzeba ustawić ręcznie —
  program wymienia takie miejsca. Przypisy końcowe (zebrane na końcu rozdziału lub książki) są zwykłym tekstem.
- Strony tytułowe i redakcyjne (drobny druk wydawcy) program może wziąć za przypis bez odsyłacza —
  najprościej zacząć zakres stron od pierwszej strony tekstu.
- Puste strony skanu nie wnoszą tekstu: szum papieru jest odsiewany, a to, co na pustej stronie dopisze sam
  model („nie widzę tekstu" albo zmyślona stopka wydawcy), jest odrzucane. Pojedyncze plamki odczytane jako
  znaki trafiają do korekty.
- Kursywa wykrywana jest po pochyleniu liter: kroje, w których kursywa prawie nie jest pochylona, umkną.
- Tryb dokumentu używa jednego kroju pisma na cały dokument (do wyboru), z kursywą i pogrubieniem tam,
  gdzie widać je na skanie (pismo odręczne odczytane jako tekst też wychodzi kursywą). Logo, zdjęcia,
  pieczątki i podpisy zostają grafiką razem z napisami, które w nich są. Napis w dużej ozdobnej ramce
  (np. nekrolog w gazecie) zostaje tekstem. Warstwa grafiki nie ma tła (papier jest przezroczysty, zdjęcia
  pełne), więc kolor tła strony można zmienić. Kolor tła i tekstu ustawia się w formularzu projektu albo
  w edytorze dokumentu (tam bez utraty poprawek). Tekst, który został częścią obrazka (np. pod pieczątką),
  zachowuje kolor ze skanu.
- Tekst nachodzący na grafikę (np. podpis na wydruku) może zostać częściowo wymazany z warstwy grafiki.
- Edytor dokumentu zmienia tekst i położenie wierszy. Nie dodaje nowych wierszy ani nie zmienia kroju.

## Instalacja

Pobierz program (folder `skryba`) i zainstaluj pakiety systemowe (Ubuntu, KDE neon, Debian):

```bash
git clone https://github.com/Murzynejtor44/skryba.git
```

```bash
sudo apt install tesseract-ocr tesseract-ocr-pol poppler-utils aspell aspell-pl aspell-en python3-pil python3-numpy python3-pikepdf python3-pyqt6.qtwebengine python3-venv fonts-liberation curl
```

```bash
bash skryba/instalacja.sh
```

Skrypt pobiera ok. 10 GB: llama.cpp z obsługą Vulkan, model Qwen3.5-9B, lepsze modele Tesseracta (polski
i angielski), MinerU z modelami i Typst, a na końcu dodaje Skrybę do menu programów. Potrzebna jest karta
graficzna z ok. 8 GB pamięci i działającym Vulkanem (AMD, Intel lub NVIDIA).

**Katalog danych.** Narzędzia (`narzedzia/`, ok. 14 GB) i projekty (`praca/`) leżą poza kodem programu:
w folderze wskazanym zmienną `SKRYBA_DANE`, a gdy jej nie ma — w folderze nadrzędnym programu (jeżeli jest
w nim `narzedzia/`, tak jak na tym komputerze), a domyślnie w `~/.local/share/skryba`.

## Co jest w repozytorium

Tylko kod, ikona, instrukcja i testy. `.gitignore` wyklucza narzędzia, projekty, skany i obrazy. Do repozytorium nie trafiają skany ani teksty
książek (prawa autorskie) ani prywatne dokumenty. Modele i programy pobierane przez `instalacja.sh` mają
własne licencje (m.in. MinerU — AGPL-3.0); repozytorium ich nie zawiera.

Test bez danych książki: `python3 skryba/testy/test_przypisy.py`.

**Licencja:** GNU GPL w wersji 3 lub nowszej (plik `LICENSE`). Każdy może program używać, zmieniać
i rozpowszechniać, ale zmienione wersje też muszą być udostępniane na tej samej licencji, z kodem źródłowym.

## Pliki programu

| Plik | Rola |
|---|---|
| `aplikacja.py` | okno programu na pulpicie, skrót w menu (`--zainstaluj`, `--odinstaluj`) |
| `gui.py` | strony programu (lokalny serwer), także do uruchomienia w przeglądarce |
| `ikona.svg` | ikona programu |
| `testy/test_przypisy.py` | testy przypisów, zapisu Markdown i kursywy na ułożonych przykładach |
| `skryba.py` | wszystkie kroki: silniki, porównanie, korekta, tekst książki, skład |
| `rekonstrukcja.py` | odtwarzanie strony w trybie dokumentu |
| `instalacja.sh` | pobranie narzędzi na innym komputerze |
| `../pilotaz/skrypty/ocen_potok.py` | test na sześciu stronach z ręcznie sprawdzonym wzorcem (pliki `../pilotaz/` są poza repozytorium) |
| `../pilotaz/skrypty/test_kursywa.py` | test wykrywania kursywy i pogrubienia |
| `../pilotaz/skrypty/pismo_z_grafika.py` | testowe pismo z logo, zdjęciem, pieczątką i podpisem (tryb dokumentu) |
| `../pilotaz/skrypty/przypisy_podglad.py` | podgląd stron z przypisami po samym Tesseracie |

## Gdy coś nie działa

- **Qwen: serwer nie startuje** — zobacz `PRACA/dziennik_llama.log`. Przy braku pamięci karty zmniejsz
  `WARSTWY_GPU` na górze `skryba.py` (np. do `"24"`).
- **MinerU: „Działa jeszcze serwer llama.cpp"** — poprzedni przebieg Qwen nie zamknął serwera.
  Zatrzymaj go: `pkill -f llama-server`.
- **Brak programu aspell** — porównanie zadziała, ale miejsc do ręcznego sprawdzenia będzie dużo więcej.
- **Strona oznaczona „do obejrzenia w całości"** — któryś silnik zwrócił wyraźnie inną liczbę słów niż
  Tesseract. Usuń jego plik dla tej strony z `silniki/…` i uruchom ten krok jeszcze raz.
- **„Pomijam ten odczyt"** — model zapętlił się albo urwał stronę. Program sam odrzuca taki odczyt i strona
  ma dwa odczyty zamiast trzech (więcej miejsc spornych). Można też powtórzyć krok jak wyżej.
- **Przypis bez odsyłacza** — otwórz `wynik/ksiazka.md`, znajdź `[^pNNN-1]` wstawione na końcu strony
  i przenieś je za właściwe słowo; potem uruchom sam skład.

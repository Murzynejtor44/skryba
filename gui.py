#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Skryba — okno programu (lokalna aplikacja otwierana w przeglądarce).

Zwykle uruchamia się go przez okno programu (aplikacja.py). Bez okna, w przeglądarce:
    python3 gui.py            uruchamia serwer i otwiera http://127.0.0.1:8760/

Projekty (katalogi robocze) leżą w folderze praca/ w katalogu danych programu (patrz README).
Program działa tylko na tym komputerze: serwer słucha wyłącznie na adresie 127.0.0.1.
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

TU = Path(__file__).resolve().parent
NARZEDZIE = TU / "skryba.py"
_spec = importlib.util.spec_from_file_location("skryba", NARZEDZIE)
st = importlib.util.module_from_spec(_spec)
sys.modules["skryba"] = st
_spec.loader.exec_module(st)
PRACA = st.KORZEN / "praca"
TYPY = {".pdf": "application/pdf", ".png": "image/png", ".json": "application/json",
        ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8", ".typ": "text/plain; charset=utf-8"}


# ----------------------------------------------------------------------------- zadania w tle
class Zadanie:
    """Jedno zadanie naraz (silniki korzystają z tej samej karty graficznej)."""

    def __init__(self):
        self.proc = None
        self.aktywne = False
        self.projekt = self.krok = ""
        self.kod = None
        self.start = 0.0
        self.log: collections.deque[str] = collections.deque(maxlen=400)

    def uruchom(self, projekt: str, kroki: list[list[str]]) -> bool:
        if self.aktywne:
            return False
        self.aktywne, self.projekt, self.kod, self.start = True, projekt, None, time.time()
        self.log.clear()
        threading.Thread(target=self._przebieg, args=(kroki,), daemon=True).start()
        return True

    def _przebieg(self, kroki: list[list[str]]) -> None:
        try:
            for argv in kroki:
                self.krok = argv[0]
                self.log.append(f"▶ {argv[0]}")
                self.proc = subprocess.Popen([sys.executable, "-u", str(NARZEDZIE)] + argv, stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT, text=True, cwd=str(st.KORZEN))
                for linia in self.proc.stdout:
                    self.log.append(linia.rstrip())
                self.kod = self.proc.wait()
                if self.kod != 0:
                    self.log.append(f"✖ krok „{argv[0]}” zakończył się błędem (kod {self.kod})")
                    break
            else:
                self.log.append("✔ gotowe")
        finally:
            self.proc, self.aktywne = None, False

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.send_signal(signal.SIGINT)        # pozwala krokowi zamknąć po sobie serwer modelu

    def stan(self) -> dict:
        return {"dziala": self.aktywne, "projekt": self.projekt, "krok": self.krok, "kod": self.kod,
                "sekundy": int(time.time() - self.start) if self.start else 0, "log": list(self.log)[-60:]}


ZADANIE = Zadanie()


# ----------------------------------------------------------------------------- projekty
def poprawna(nazwa: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9_.-]{1,60}", nazwa) is not None and nazwa not in (".", "..")


def nazwa_z_tekstu(tekst: str) -> str:
    bez = unicodedata.normalize("NFKD", tekst.replace("ł", "l").replace("Ł", "L")).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", bez).strip("_.")[:60]


def nazwy_projektow() -> list[str]:
    if not PRACA.exists():
        return []
    return sorted(p.name for p in PRACA.iterdir() if p.is_dir() and poprawna(p.name) and not p.name.startswith("."))


def plik_projektu(nazwa: str, wzgledna: str) -> Path | None:
    """Plik projektu pod ścieżką względną; None, gdy ścieżka wychodzi poza folder projektów."""
    if not poprawna(nazwa) or wzgledna.startswith("/") or ".." in Path(wzgledna).parts:
        return None
    p = PRACA / nazwa / wzgledna
    try:
        p.resolve().relative_to(PRACA.resolve())
    except ValueError:
        return None
    return p


def lista_plikow(nazwa: str) -> list[dict]:
    """Pliki projektu w grupach: wyniki, plik źródłowy, strony skanu, odczyty silników, porównanie."""
    kat = PRACA / nazwa
    grupy = [("Wyniki", "wynik", "*", True), ("Tekst poszczególnych stron", "wynik/strony", "*", False),
             ("Strony skanu", "strony", "*.png", False), ("Warstwa grafiki dokumentu", "wynik/dokument/grafika", "*.png", False),
             ("Odczyty: Tesseract", "silniki/tesseract", "*.txt", False), ("Odczyty: Qwen", "silniki/qwen", "*.txt", False),
             ("Odczyty: MinerU", "silniki/mineru", "*.md", False)]
    out = []
    zrodlo = sorted(kat.glob("*.pdf"))
    if zrodlo:
        out.append({"grupa": "Plik źródłowy", "otwarta": False, "pliki": [str(p.relative_to(kat)) for p in zrodlo]})
    for tytul, folder, wzor, otwarta in grupy:
        d = kat / folder
        if not d.is_dir():
            continue
        pliki = sorted(p for p in d.glob(wzor) if p.is_file() and p.suffix != ".suma")
        if pliki:
            out.append({"grupa": tytul, "otwarta": otwarta, "pliki": [str(p.relative_to(kat)) for p in pliki]})
    return out


def zalezne(nazwa: str) -> list[str]:
    """Projekty, które korzystają z plików tego projektu przez dowiązania (np. kopia z innymi decyzjami)."""
    cel = (PRACA / nazwa).resolve()
    out = []
    for inny in nazwy_projektow():
        if inny == nazwa:
            continue
        for p in (PRACA / inny).iterdir():
            if p.is_symlink() and (p.resolve() == cel or cel in p.resolve().parents):
                out.append(inny)
                break
    return out


def usun_projekt(nazwa: str) -> str | None:
    """Przenosi projekt do kosza systemu (można go przywrócić). Zwraca opis błędu albo None."""
    if not poprawna(nazwa) or not (PRACA / nazwa).is_dir():
        return "Nie ma takiego projektu."
    if ZADANIE.aktywne and ZADANIE.projekt == nazwa:
        return "Nad tym projektem trwa teraz praca — najpierw ją zatrzymaj."
    if zalezne(nazwa):
        return "Z plików tego projektu korzysta projekt: " + ", ".join(zalezne(nazwa)) + ". Najpierw usuń tamten."
    r = subprocess.run(["gio", "trash", str(PRACA / nazwa)], capture_output=True, text=True) if shutil.which("gio") else None
    if r is None or r.returncode != 0:                 # bez kosza systemowego: własny kosz w folderze projektów
        kosz = PRACA / ".kosz"
        kosz.mkdir(exist_ok=True)
        (PRACA / nazwa).rename(kosz / f"{nazwa}-{time.strftime('%Y%m%d-%H%M%S')}")
    return None


def podglad_pdf(p: Path, strona: int) -> tuple[bytes, int]:
    """Obraz jednej strony PDF (do podglądu w oknie programu) i liczba stron pliku."""
    info = subprocess.run(["pdfinfo", str(p)], capture_output=True, text=True).stdout
    m = re.search(r"^Pages:\s+(\d+)", info, re.M)
    stron = int(m.group(1)) if m else 1
    strona = max(1, min(strona, stron))
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-f", str(strona), "-l", str(strona), "-r", "80", "-png", "-singlefile", str(p),
                        str(Path(tmp) / "s")], capture_output=True, check=True)
        return (Path(tmp) / "s.png").read_bytes(), stron


def wczytaj_projekt(nazwa: str) -> dict:
    pr = st.Praca(str(PRACA / nazwa))
    u = pr.ustawienia()
    info = {"pdf": u.get("pdf"), "tryb": u.get("tryb", "ksiazka"), "strony": ""}
    p = pr.kat / "projekt.json"
    if p.exists():
        info.update(json.loads(p.read_text(encoding="utf-8")))
    if info.get("pdf"):
        info["pdf"] = st.sciezka_pliku(info["pdf"], pr.kat)
    return info


def stan_projektu(nazwa: str) -> dict:
    pr = st.Praca(str(PRACA / nazwa))
    info = wczytaj_projekt(nazwa)
    strony = pr.lista_stron() if pr.strony.exists() else []

    def ile(kat: str, rozsz: str) -> int:
        return sum(1 for s in strony if (pr.silnik(kat) / (s + rozsz)).exists())

    scalone = list(pr.scalone.glob("p*.json")) if pr.scalone.exists() else []
    pliki = (sorted(str(p.relative_to(pr.kat)) for p in pr.wynik.glob("*") if p.is_file() and p.suffix != ".suma")
             if pr.wynik.exists() else [])
    return {"nazwa": nazwa, "tryb": info["tryb"], "zakres": info.get("strony", ""), "strony": len(strony),
            "tesseract": ile("tesseract", ".hocr"), "qwen": ile("qwen", ".txt"), "mineru": ile("mineru", ".md"),
            "porownane": len(scalone), "flagi": sum(p.read_text(encoding="utf-8").count('"flaga"') for p in scalone),
            "decyzje": len(st.wczytaj_decyzje(pr)), "pliki": pliki,
            "pomijaj": "; ".join(pr.ustawienia().get("pomijaj", st.POMIJAJ)),
            "tlo": pr.ustawienia().get("tlo", "#ffffff"), "kolor_tekstu": pr.ustawienia().get("kolor_tekstu")}


def kroki_akcji(nazwa: str, akcja: str, o: dict) -> list[list[str]]:
    praca = str(PRACA / nazwa)
    info = wczytaj_projekt(nazwa)
    if akcja == "rozpoznaj":
        if not info.get("pdf"):
            raise ValueError("projekt nie ma pliku źródłowego")
        return [["wszystko", info["pdf"], praca, "--tryb", info["tryb"]] + (["--strony", info["strony"]] if info.get("strony") else [])]
    if akcja == "sklad":
        return [["zloz", praca, "--kursywa", "nie" if o.get("kursywa") is False else "tak",
                 "--pogrubienie", "tak" if o.get("pogrubienie") else "nie", "--pomijaj", str(o.get("pomijaj") or "")]
                + (["--od-nowa"] if o.get("od_nowa") else []),
                ["sklad", praca, "--format", str(o.get("format") or "A5"), "--font", str(o.get("font") or "Libertinus Serif"),
                 "--rozmiar", str(o.get("rozmiar") or 10.5), "--tytul", str(o.get("tytul") or ""), "--autor", str(o.get("autor") or ""),
                 "--podtytul", str(o.get("podtytul") or ""), "--skladka", str(o.get("skladka") if o.get("skladka") not in (None, "") else 4),
                 "--przypisy", o.get("przypisy") if o.get("przypisy") in ("gwiazdki", "cyfry") else "auto"]]
    if akcja == "dokument":
        tlo = o.get("tlo") if st.RE_KOLOR.fullmatch(str(o.get("tlo") or "")) else "#ffffff"
        kt = o.get("kolor_tekstu") if st.RE_KOLOR.fullmatch(str(o.get("kolor_tekstu") or "")) else "oryginalny"
        return [["zloz", praca, "--font", str(o.get("font") or "Liberation Sans"), "--tlo", tlo, "--kolor-tekstu", kt]]
    raise ValueError("nieznana akcja")


# ----------------------------------------------------------------------------- strony HTML
STRONA = r"""<!doctype html>
<html lang="pl"><head><meta charset="utf-8"><title>Skryba</title>
<style>
 :root{--tlo:#f3f0e8;--ciemny:#2d2a26;--akcent:#1a6b3c;--ramka:#d6cfbf}
 *{box-sizing:border-box} label.wybor{display:inline-block;margin-right:18px;font-weight:400} body{font:15px/1.5 system-ui,sans-serif;margin:0;background:var(--tlo);color:#222}
 header{background:var(--ciemny);color:#f3f0e8;padding:10px 20px;font-size:18px;font-weight:600}
 .uklad{display:grid;grid-template-columns:300px 1fr;gap:18px;padding:18px;max-width:1300px;margin:0 auto}
 .karta{background:#fff;border:1px solid var(--ramka);border-radius:10px;padding:14px 16px;margin-bottom:14px}
 h2{font-size:16px;margin:0 0 8px} h3{font-size:15px;margin:0 0 6px}
 button{font:inherit;padding:7px 14px;border-radius:7px;border:1px solid #999;background:#f7f7f7;cursor:pointer}
 button.gl{background:var(--akcent);color:#fff;border-color:var(--akcent)} button:disabled{opacity:.5;cursor:default}
 input,select{font:inherit;padding:5px 7px;border:1px solid #aaa;border-radius:6px;max-width:100%}
 .proj{padding:8px 10px;border-radius:7px;cursor:pointer;border:1px solid transparent}
 .proj.wyb{background:#e3f3e8;border-color:var(--akcent)} .szary,.proj small{color:#666}
 label{display:block;margin:6px 0 2px;font-size:13px;color:#444} .rzad{display:flex;gap:12px;flex-wrap:wrap;align-items:end}
 pre{background:#1e1e1e;color:#ddd;padding:10px;border-radius:8px;max-height:260px;overflow:auto;font-size:12.5px;white-space:pre-wrap;margin:8px 0}
 a{color:var(--akcent)} ul{margin:4px 0;padding-left:20px}
 .naglowek{display:flex;align-items:center;gap:8px;justify-content:space-between} .maly{padding:4px 10px;font-size:13.5px}
 #upusc{border:2px dashed var(--ramka);border-radius:8px;padding:8px;text-align:center;color:#666;font-size:13px;margin-top:8px}
 .pliki{display:grid;grid-template-columns:250px 1fr;gap:14px} #pl_lista{max-height:560px;overflow:auto;font-size:13.5px}
 #pl_lista summary{cursor:pointer;font-weight:600;margin:4px 0} .plik{padding:2px 8px;border-radius:5px;cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .plik:hover{background:#f0ede4} .plik.wyb{background:#e3f3e8} .pl_pasek{display:flex;gap:14px;flex-wrap:wrap;align-items:center;margin-bottom:8px;font-size:13.5px}
 .pl_obraz{max-width:100%;max-height:720px;border:1px solid #ddd;display:block;background:#fff}
 pre.pl_tekst{background:#fbfaf6;color:#222;max-height:640px;border:1px solid #e3ddcf;font-size:13px}
 @media(max-width:1000px){.pliki{grid-template-columns:1fr}}
 @media(max-width:800px){.uklad{grid-template-columns:1fr}}
</style></head><body>
<header>Skryba</header>
<div class="uklad">
 <div>
  <div class="karta" id="nowy" style="display:none"><div class="naglowek"><h2>Nowy projekt</h2><button class="maly" id="n_zamknij">✕</button></div>
   <label for="n_nazwa">Nazwa</label><input id="n_nazwa" placeholder="np. rok1984">
   <label for="n_plik">Plik PDF ze skanem</label><input type="file" id="n_plik" accept="application/pdf">
   <label for="n_tryb">Tryb</label>
   <select id="n_tryb"><option value="ksiazka">Książka — sam tekst i nowy skład</option>
    <option value="dokument">Dokument — układ strony jak w oryginale</option></select>
   <label for="n_strony">Strony (puste = wszystkie)</label><input id="n_strony" placeholder="np. 10-20">
   <div id="upusc">albo przeciągnij plik PDF w dowolne miejsce okna<br><b id="n_wybrany"></b></div>
   <p><button class="gl" id="n_utworz">Utwórz projekt</button> <span id="n_info" class="szary"></span></p>
  </div>
  <div class="karta"><div class="naglowek"><h2>Projekty</h2><button class="maly gl" id="b_nowy">+ Nowy projekt</button></div><div id="lista"></div></div>
 </div>
 <div id="szczegoly"><div class="karta szary">Wybierz projekt z listy albo utwórz nowy.</div></div>
</div>
<script>
const $=id=>document.getElementById(id);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
let dane={projekty:[],zadanie:{}},wybrany=null,narysowany=null;
async function api(sciezka,cialo){
  const r=await fetch(sciezka,cialo===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(cialo)});
  return r.json();
}
async function odswiez(){try{dane=await api("/api/projekty");}catch(e){return;}rysujListe();rysujStan();}
let ostatniaLista="";
function rysujListe(){
  const html=dane.projekty.length?dane.projekty.map(p=>`<div class="proj${p.nazwa===wybrany?" wyb":""}" data-n="${esc(p.nazwa)}"><b>${esc(p.nazwa)}</b><br><small>${p.tryb==="dokument"?"dokument":"książka"} · ${p.strony} str.</small></div>`).join(""):'<span class="szary">Brak projektów.</span>';
  if(html===ostatniaLista)return;                       // bez zmian: nie przerysowujemy, żeby nie gubić kliknięć
  ostatniaLista=html;$("lista").innerHTML=html;
  for(const e of document.querySelectorAll(".proj"))e.onclick=()=>{wybrany=e.dataset.n;rysujListe();rysujStan();};
}
const FORM_KS=`<div class="rzad">
  <div><label>Format strony</label><select id="f_format"><option>A5</option><option>A6</option><option>B6</option><option>B5</option><option>A4</option></select></div>
  <div><label>Krój pisma</label><select id="f_font"><option>Libertinus Serif</option><option>P052</option><option>C059</option><option>Noto Serif</option><option>Liberation Serif</option></select></div>
  <div><label>Stopień (pt)</label><input id="f_rozmiar" type="number" step="0.5" value="10.5" style="width:80px"></div>
  <div><label>Arkuszy w składce</label><input id="f_skladka" type="number" min="-1" value="4" style="width:80px"></div>
  <div><label>Znaki przypisów</label><select id="f_przypisy"><option value="auto">jak w oryginale</option><option value="gwiazdki">gwiazdki</option><option value="cyfry">cyfry</option></select></div></div>
 <div class="rzad"><div><label>Tytuł (pusty = bez strony tytułowej)</label><input id="f_tytul" size="26"></div>
  <div><label>Autor</label><input id="f_autor" size="20"></div><div><label>Podtytuł, np. tłumacz</label><input id="f_podtytul" size="26"></div></div>
 <p><label class="wybor"><input type="checkbox" id="f_kursywa" checked> zachowaj kursywę wykrytą na skanie</label>
  <label class="wybor"><input type="checkbox" id="f_pogrubienie"> zachowaj pogrubienie (zawodne przy nierówno odbitym druku)</label></p>
 <div class="rzad"><div style="flex:1"><label>Napisy z pieczątek do pominięcia (oddzielone średnikami)</label><input id="f_pomijaj" style="width:100%"></div></div>
 <p><label class="wybor"><input type="checkbox" id="f_od_nowa"> złóż tekst od nowa, nawet jeśli plik ksiazka.md był poprawiany ręcznie (poprawiona wersja zostanie w kopii)</label></p>
 <p><button class="gl" id="b_wynik">Złóż książkę (PDF)</button> <span class="szary">Miejsca sporne bez Twojej decyzji dostają wariant podpowiadany.
  Przypisy dolne trafiają na dół strony pod linię; co warto sprawdzić, wymienia plik uwagi.txt.</span></p>`;
const FORM_DOK=`<div class="rzad"><div><label>Krój pisma</label><select id="f_font"><option>Liberation Sans</option><option>Liberation Serif</option><option>Noto Serif</option><option>P052</option></select></div>
  <div><label>Kolor tła</label><input type="color" id="f_tlo" value="#ffffff"></div>
  <div><label>Kolor tekstu</label><label class="wybor"><input type="checkbox" id="f_jeden"> jeden kolor</label><input type="color" id="f_kolor" value="#000000"></div></div>
 <p><button class="gl" id="b_wynik">Złóż dokument (PDF)</button> <span class="szary">Ponowne złożenie nadpisuje zmiany zrobione w edytorze.</span></p>
 <p><a id="l_edytor">Otwórz edytor dokumentu →</a></p>`;
function rysujSzkielet(p){
  const ks=p.tryb!=="dokument",n=encodeURIComponent(p.nazwa);
  $("szczegoly").innerHTML=`
  <div class="karta"><div class="naglowek"><h2>${esc(p.nazwa)} <span class="szary" style="font-weight:400">— ${ks?"tryb książki":"tryb dokumentu"}</span></h2>
   <span><button class="maly" id="b_folder">Pokaż folder</button> <button class="maly" id="b_usun">Usuń projekt</button></span></div><div id="s_zrodlo" class="szary"></div></div>
  <div class="karta"><h3>1. Rozpoznawanie tekstu</h3><div id="s_silniki"></div>
   <p><button class="gl" id="b_rozp">Uruchom / wznów</button> <span class="szary">Trzy silniki czytają każdą stronę. Można przerwać i wznowić.</span></p></div>
  <div class="karta"><h3>2. Korekta miejsc spornych</h3><div id="s_korekta"></div><p><a href="/korekta/${n}/">Otwórz korektę →</a></p></div>
  <div class="karta"><h3>3. ${ks?"Skład książki":"Odtworzenie dokumentu"}</h3>${ks?FORM_KS:FORM_DOK}</div>
  <div class="karta"><h3>Pliki projektu</h3><div class="pliki"><div id="pl_lista"></div><div id="pl_podglad" class="szary">Kliknij plik, żeby go tu zobaczyć.</div></div></div>
  <div class="karta"><h3>Przebieg</h3><div id="s_zadanie" class="szary"></div><pre id="s_log"></pre><button id="b_stop">Zatrzymaj</button></div>`;
  $("b_rozp").onclick=()=>akcja("rozpoznaj",{});
  $("b_folder").onclick=()=>api("/api/folder",{projekt:p.nazwa,sciezka:""});
  $("b_usun").onclick=async()=>{
    if(!confirm(`Przenieść projekt „${p.nazwa}” do kosza? Można go potem przywrócić z kosza.`))return;
    const o=await api("/api/usun",{projekt:p.nazwa});
    if(!o.ok){alert(o.blad||"Nie udało się usunąć.");return;}
    wybrany=narysowany=null;pliki.sig="";$("szczegoly").innerHTML='<div class="karta szary">Projekt przeniesiony do kosza.</div>';odswiez();};
  pliki={sig:"",grupy:[],wyb:null,strona:1,stron:1,nr:0};
  $("b_stop").onclick=()=>api("/api/stop",{}).then(odswiez);
  if(ks)$("b_wynik").onclick=()=>akcja("sklad",{format:$("f_format").value,font:$("f_font").value,rozmiar:$("f_rozmiar").value,
     skladka:$("f_skladka").value,tytul:$("f_tytul").value,autor:$("f_autor").value,podtytul:$("f_podtytul").value,
     kursywa:$("f_kursywa").checked,pogrubienie:$("f_pogrubienie").checked,od_nowa:$("f_od_nowa").checked,przypisy:$("f_przypisy").value,
     pomijaj:$("f_pomijaj").value});
  if(ks)$("f_pomijaj").value=p.pomijaj||"";
  else{$("b_wynik").onclick=()=>akcja("dokument",{font:$("f_font").value,tlo:$("f_tlo").value,
     kolor_tekstu:$("f_jeden").checked?$("f_kolor").value:"oryginalny"});
    $("f_tlo").value=p.tlo||"#ffffff";$("f_jeden").checked=!!p.kolor_tekstu;if(p.kolor_tekstu)$("f_kolor").value=p.kolor_tekstu;$("l_edytor").href="/edytor/"+n+"/";}
}
async function akcja(nazwa,opcje){
  const o=await api("/api/uruchom",{projekt:wybrany,akcja:nazwa,opcje});
  if(!o.ok)alert(o.blad||"Nie udało się uruchomić.");
  odswiez();
}
function rysujStan(){
  const p=dane.projekty.find(x=>x.nazwa===wybrany);
  if(!p)return;
  if(narysowany!==wybrany){rysujSzkielet(p);narysowany=wybrany;}
  const z=dane.zadanie,n=encodeURIComponent(p.nazwa);
  $("s_zrodlo").textContent=p.strony?`Przygotowanych stron: ${p.strony}${p.zakres?" (zakres "+p.zakres+")":""}`:"Strony nie są jeszcze przygotowane — uruchom rozpoznawanie.";
  $("s_silniki").textContent=`Tesseract ${p.tesseract}/${p.strony} · Qwen ${p.qwen}/${p.strony} · MinerU ${p.mineru}/${p.strony} · porównane ${p.porownane}/${p.strony}`;
  $("s_korekta").textContent=p.porownane?`Miejsc spornych: ${p.flagi}, rozstrzygniętych: ${p.decyzje}`:"Dostępna po rozpoznaniu tekstu.";
  const sygn=[p.nazwa,p.pliki.join("|"),p.strony,p.tesseract,p.qwen,p.mineru].join("/");
  if(pliki.sig!==sygn){pliki.sig=sygn;wczytajPliki();}
  $("s_zadanie").textContent=z.dziala?`Trwa: ${z.krok} (projekt ${z.projekt}), ${Math.floor(z.sekundy/60)} min ${z.sekundy%60} s`:(z.projekt?`Ostatnie zadanie (${z.projekt}): ${z.kod===0?"zakończone":"przerwane lub błąd"}`:"Nic nie jest uruchomione.");
  const log=$("s_log"),naDole=log.scrollTop+log.clientHeight>=log.scrollHeight-20;
  log.textContent=(z.log||[]).join("\n");
  if(naDole)log.scrollTop=log.scrollHeight;
  $("b_rozp").disabled=$("b_wynik").disabled=!!z.dziala;$("b_stop").disabled=!z.dziala;
}
let pliki={sig:"",grupy:[],wyb:null,strona:1,stron:1,nr:0},upuszczony=null;
const sciezkaUrl=f=>f.split("/").map(encodeURIComponent).join("/");
async function wczytajPliki(){
  const nazwa=wybrany,d=await api("/api/pliki/"+encodeURIComponent(nazwa));
  if(nazwa!==wybrany||!$("pl_lista"))return;
  const otwarte=new Set([...document.querySelectorAll("#pl_lista details[open]")].map(e=>e.dataset.g)),pierwszy=!$("pl_lista").children.length;
  pliki.grupy=d.grupy||[];
  $("pl_lista").innerHTML=pliki.grupy.map(g=>`<details data-g="${esc(g.grupa)}"${(pierwszy?g.otwarta:otwarte.has(g.grupa))?" open":""}><summary>${esc(g.grupa)} <span class="szary">(${g.pliki.length})</span></summary>${g.pliki.map(f=>`<div class="plik${f===pliki.wyb?" wyb":""}" data-f="${esc(f)}" title="${esc(f)}">${esc(f.split("/").pop())}</div>`).join("")}</details>`).join("")||'<span class="szary">Jeszcze nic — uruchom rozpoznawanie.</span>';
  for(const e of document.querySelectorAll("#pl_lista .plik"))e.onclick=()=>pokaz(e.dataset.f,1);
}
async function pokaz(f,s){
  const nr=++pliki.nr,n=encodeURIComponent(wybrany),url="/plik/"+n+"/"+sciezkaUrl(f),ext=f.split(".").pop().toLowerCase();
  pliki.wyb=f;for(const e of document.querySelectorAll("#pl_lista .plik"))e.classList.toggle("wyb",e.dataset.f===f);
  let tresc,nawig="";
  const grupa=pliki.grupy.find(g=>g.pliki.includes(f)),i=grupa?grupa.pliki.indexOf(f):-1;
  if(ext==="pdf"){
    const r=await fetch("/podglad/"+n+"/"+sciezkaUrl(f)+"?s="+s),b=await r.blob();
    pliki.stron=+(r.headers.get("X-Stron")||1);pliki.strona=Math.min(Math.max(1,s),pliki.stron);
    tresc=`<img class="pl_obraz" src="${URL.createObjectURL(b)}">`;
    nawig=`<button class="maly" id="pl_w">◀</button> strona ${pliki.strona} z ${pliki.stron} <button class="maly" id="pl_d">▶</button>`;
  }else{
    if(["png","jpg","jpeg"].includes(ext))tresc=`<img class="pl_obraz" src="${url}">`;
    else{const t=await (await fetch(url)).text();tresc=`<pre class="pl_tekst">${esc(t.length>400000?t.slice(0,400000)+"\n… (reszta w pliku)":t)}</pre>`;}
    if(grupa&&grupa.pliki.length>1)nawig=`<button class="maly" id="pl_w">◀</button> plik ${i+1} z ${grupa.pliki.length} <button class="maly" id="pl_d">▶</button>`;
  }
  if(nr!==pliki.nr)return;                              // w międzyczasie kliknięto inny plik
  $("pl_podglad").className="";
  $("pl_podglad").innerHTML=`<div class="pl_pasek"><b>${esc(f)}</b>${nawig?"<span>"+nawig+"</span>":""}<a target="_blank" href="${url}">Otwórz w programie</a><a href="#" id="pl_folder">Pokaż w folderze</a></div>${tresc}`;
  $("pl_folder").onclick=e=>{e.preventDefault();api("/api/folder",{projekt:wybrany,sciezka:f});};
  if(nawig){
    const krok=d=>ext==="pdf"?pokaz(f,pliki.strona+d):(grupa.pliki[i+d]&&pokaz(grupa.pliki[i+d],1));
    $("pl_w").onclick=()=>krok(-1);$("pl_d").onclick=()=>krok(1);
  }
}
function pokazNowy(){$("nowy").style.display="";$("n_nazwa").focus();}
$("b_nowy").onclick=pokazNowy;
$("n_zamknij").onclick=()=>{$("nowy").style.display="none";};
$("n_plik").onchange=()=>{const f=$("n_plik").files[0];upuszczony=null;$("n_wybrany").textContent="";
  if(f&&!$("n_nazwa").value)$("n_nazwa").value=f.name.replace(/\.pdf$/i,"");};
addEventListener("dragover",e=>{if([...e.dataTransfer.types].includes("Files"))e.preventDefault();});
addEventListener("drop",e=>{
  const f=e.dataTransfer.files[0];if(!f)return;e.preventDefault();
  if(!/\.pdf$/i.test(f.name)){alert("To nie jest plik PDF.");return;}
  upuszczony=f;$("n_plik").value="";pokazNowy();$("n_wybrany").textContent="Plik: "+f.name;
  if(!$("n_nazwa").value)$("n_nazwa").value=f.name.replace(/\.pdf$/i,"");
});
$("n_utworz").onclick=async()=>{
  const plik=upuszczony||$("n_plik").files[0],nazwa=$("n_nazwa").value.trim();
  if(!plik||!nazwa){$("n_info").textContent="Podaj nazwę i wybierz plik.";return;}
  $("n_info").textContent="Wczytuję plik…";
  const q=new URLSearchParams({nazwa,tryb:$("n_tryb").value,strony:$("n_strony").value.trim()});
  const r=await fetch("/api/nowy?"+q,{method:"POST",body:plik});
  const o=await r.json();
  $("n_info").textContent=o.ok?"Utworzono.":(o.blad||"Błąd.");
  if(o.ok){wybrany=o.nazwa;$("n_nazwa").value="";$("n_plik").value="";upuszczony=null;$("n_wybrany").textContent="";$("nowy").style.display="none";}
  odswiez();
};
odswiez().then(()=>{if(!dane.projekty.length)pokazNowy();});setInterval(odswiez,2000);
</script></body></html>
"""

EDYTOR = r"""<!doctype html>
<html lang="pl"><head><meta charset="utf-8"><title>Skryba — edytor dokumentu</title>
<style>
 body{margin:0;background:#8a8580;font:15px system-ui,sans-serif}
 header{position:sticky;top:0;z-index:5;background:#2d2a26;color:#f3f0e8;padding:8px 16px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
 header a{color:#f3f0e8} button{font:inherit;padding:6px 12px;border-radius:7px;border:1px solid #999;cursor:pointer}
 .strona{position:relative;margin:18px auto;background:#fff;box-shadow:0 2px 10px #0006;background-size:100% 100%;overflow:hidden}
 .l{position:absolute;white-space:pre;line-height:1;font-family:"Liberation Sans",Arial,Helvetica,sans-serif;transform-origin:left top;outline:none;cursor:text}
 .l:hover{background:#ffe08a55} .l:focus{background:#ffe08aaa;box-shadow:0 0 0 1px #c90} .l b{font-weight:700}
</style></head><body>
<header><a href="/">← projekty</a><b>Edytor dokumentu</b>
 <label>Tło <input type="color" id="k_tlo" value="#ffffff"></label>
 <label><input type="checkbox" id="k_jeden"> jeden kolor tekstu <input type="color" id="k_tekst" value="#000000"></label>
 <button id="zapisz">Zapisz i złóż PDF</button><a id="pdf" target="_blank" style="display:none">Otwórz PDF</a><span id="info"></span>
 <span style="margin-left:auto;font-size:13px">Kliknij tekst, żeby go poprawić · Alt + przeciągnięcie przesuwa wiersz · wyczyszczony wiersz znika</span></header>
<div id="strony"></div>
<script>
const P=decodeURIComponent(location.pathname.split("/")[2]);
const baza="/plik/"+encodeURIComponent(P)+"/wynik/dokument/";
const SZER=920;let dok=null;
const esc=s=>String(s).replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
function ustaw(e,l,z){
  e.style.left=(l.x*z)+"px";e.style.top=((l.y-0.8465*l.r)*z)+"px";e.style.fontSize=(l.r*z)+"px";e.style.color=dok.kolor_tekstu||l.kolor;
  e.style.wordSpacing=(l.ds*z)+"px";e.style.transform=`scaleX(${l.k})`;
}
function rysuj(){
  const k=document.getElementById("strony");k.innerHTML="";
  dok.strony.forEach((s,si)=>{
    const z=SZER/s.w,d=document.createElement("div");
    d.className="strona";d.style.width=SZER+"px";d.style.height=(s.h*z)+"px";d.style.backgroundColor=dok.tlo||"#ffffff";
    d.style.backgroundImage=`url("${baza+s.grafika}?t=${Date.now()}")`;
    s.linie.forEach((l,li)=>{
      const e=document.createElement("div");
      e.className="l";e.contentEditable="true";e.spellcheck=false;e.dataset.s=si;e.dataset.l=li;
      ustaw(e,l,z);
      e.innerHTML=l.czesci.map(c=>{let h=esc(c[0]);if(c[2])h=`<i>${h}</i>`;return c[1]?`<b>${h}</b>`:h;}).join("");
      e.addEventListener("input",()=>{l.zmieniony=true;});
      e.addEventListener("mousedown",ev=>{
        if(!ev.altKey)return;
        ev.preventDefault();
        const x0=ev.clientX,y0=ev.clientY,lx=l.x,ly=l.y;
        const ruch=m=>{l.x=lx+(m.clientX-x0)/z;l.y=ly+(m.clientY-y0)/z;ustaw(e,l,z);};
        const koniec=()=>{removeEventListener("mousemove",ruch);removeEventListener("mouseup",koniec);};
        addEventListener("mousemove",ruch);addEventListener("mouseup",koniec);
      });
      d.appendChild(e);
    });
    k.appendChild(d);
  });
}
function zbierz(){
  document.querySelectorAll(".l").forEach(e=>{
    const l=dok.strony[+e.dataset.s].linie[+e.dataset.l];
    if(!l.zmieniony)return;
    const cz=[];
    e.childNodes.forEach(n=>{
      const t=n.textContent;if(!t)return;
      const el=n.nodeType===1;
      const g=el&&(n.tagName==="B"||n.tagName==="STRONG"||!!n.querySelector("b,strong"));
      const ku=el&&(n.tagName==="I"||n.tagName==="EM"||!!n.querySelector("i,em"));
      const o=cz[cz.length-1];
      if(o&&o[1]===g&&o[2]===ku)o[0]+=t;else cz.push([t,g,ku]);
    });
    l.czesci=cz;l.ds=0;l.k=1;delete l.zmieniony;
  });
  dok.strony.forEach(s=>{s.linie=s.linie.filter(l=>l.czesci.map(c=>c[0]).join("").trim()!=="");});
}
document.getElementById("zapisz").onclick=async()=>{
  zbierz();document.getElementById("info").textContent="Zapisuję i składam PDF…";
  const r=await fetch("/api/dokument/"+encodeURIComponent(P),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(dok)});
  const o=await r.json();
  document.getElementById("info").textContent=o.ok?"Zapisano.":"Błąd: "+o.blad;
  if(o.ok){const a=document.getElementById("pdf");a.href="/plik/"+encodeURIComponent(P)+"/wynik/dokument.pdf?t="+Date.now();a.style.display="";}
  rysuj();
};
const $k=id=>document.getElementById(id);
function kolory(){dok.tlo=$k("k_tlo").value;dok.kolor_tekstu=$k("k_jeden").checked?$k("k_tekst").value:null;rysuj();}
["k_tlo","k_jeden","k_tekst"].forEach(id=>$k(id).addEventListener("input",kolory));
fetch(baza+"dokument.json?t="+Date.now()).then(r=>r.json()).then(d=>{dok=d;
  $k("k_tlo").value=d.tlo||"#ffffff";$k("k_jeden").checked=!!d.kolor_tekstu;if(d.kolor_tekstu)$k("k_tekst").value=d.kolor_tekstu;rysuj();})
  .catch(()=>{document.getElementById("info").textContent="Najpierw złóż dokument w oknie projektu.";});
</script></body></html>
"""


# ----------------------------------------------------------------------------- serwer
class Obsluga(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _wyslij(self, kod: int, typ: str, dane: bytes, naglowki: dict | None = None) -> None:
        self.send_response(kod)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(dane)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (naglowki or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(dane)

    def _json(self, obj, kod: int = 200) -> None:
        self._wyslij(kod, "application/json", json.dumps(obj, ensure_ascii=False).encode())

    def _cialo(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length", "0")))

    def do_GET(self):
        self._obsluz("GET")

    def do_POST(self):
        self._obsluz("POST")

    def _obsluz(self, metoda: str) -> None:
        u = urlparse(self.path)
        cz = [unquote(x) for x in u.path.split("/")]
        try:
            if u.path == "/":
                return self._wyslij(200, "text/html; charset=utf-8", STRONA.encode())
            if u.path == "/api/projekty":
                return self._json({"projekty": [stan_projektu(n) for n in nazwy_projektow()], "zadanie": ZADANIE.stan()})
            if metoda == "POST" and u.path == "/api/nowy":
                q = parse_qs(u.query)
                nazwa = nazwa_z_tekstu(q.get("nazwa", [""])[0])
                tryb = q.get("tryb", ["ksiazka"])[0]
                zakres = q.get("strony", [""])[0].strip()
                if not poprawna(nazwa) or tryb not in ("ksiazka", "dokument") or not re.fullmatch(r"[0-9,\- ]*", zakres):
                    return self._json({"ok": False, "blad": "Nieprawidłowa nazwa, tryb albo zakres stron."})
                if (PRACA / nazwa).exists():
                    return self._json({"ok": False, "blad": "Projekt o tej nazwie już istnieje."})
                dane = self._cialo()
                if not dane.startswith(b"%PDF"):
                    return self._json({"ok": False, "blad": "To nie jest plik PDF."})
                (PRACA / nazwa).mkdir(parents=True)
                (PRACA / nazwa / "zrodlo.pdf").write_bytes(dane)
                (PRACA / nazwa / "projekt.json").write_text(json.dumps(
                    {"pdf": "zrodlo.pdf", "tryb": tryb, "strony": zakres.replace(" ", "")}), encoding="utf-8")
                return self._json({"ok": True, "nazwa": nazwa})
            if metoda == "POST" and u.path == "/api/uruchom":
                d = json.loads(self._cialo() or b"{}")
                if not poprawna(str(d.get("projekt", ""))) or not (PRACA / d["projekt"]).is_dir():
                    return self._json({"ok": False, "blad": "Nie ma takiego projektu."})
                kroki = kroki_akcji(d["projekt"], d.get("akcja", ""), d.get("opcje") or {})
                if not ZADANIE.uruchom(d["projekt"], kroki):
                    return self._json({"ok": False, "blad": "Inne zadanie jeszcze trwa."})
                return self._json({"ok": True})
            if metoda == "POST" and u.path == "/api/usun":
                d = json.loads(self._cialo() or b"{}")
                blad = usun_projekt(str(d.get("projekt", "")))
                return self._json({"ok": blad is None, "blad": blad})
            if metoda == "POST" and u.path == "/api/folder":
                d = json.loads(self._cialo() or b"{}")
                p = plik_projektu(str(d.get("projekt", "")), str(d.get("sciezka", "")) or ".")
                if p is None or not p.exists():
                    return self._json({"ok": False, "blad": "Nie ma takiego pliku."})
                subprocess.Popen(["xdg-open", str(p if p.is_dir() else p.parent)], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
                return self._json({"ok": True})
            if len(cz) == 4 and cz[1:3] == ["api", "pliki"] and poprawna(cz[3]) and (PRACA / cz[3]).is_dir():
                return self._json({"grupy": lista_plikow(cz[3])})
            if len(cz) >= 4 and cz[1] == "podglad":
                p = plik_projektu(cz[2], "/".join(cz[3:]))
                if p is not None and p.is_file() and p.suffix.lower() == ".pdf":
                    obraz, stron = podglad_pdf(p, int((parse_qs(u.query).get("s") or ["1"])[0] or 1))
                    return self._wyslij(200, "image/png", obraz, {"X-Stron": str(stron)})
            if metoda == "POST" and u.path == "/api/stop":
                ZADANIE.stop()
                return self._json({"ok": True})
            if len(cz) >= 3 and cz[1] in ("korekta", "edytor") and poprawna(cz[2]):
                if len(cz) == 3:
                    return self._wyslij(301, "text/plain", b"", {"Location": u.path + "/"})
                if cz[1] == "edytor":
                    return self._wyslij(200, "text/html; charset=utf-8", EDYTOR.encode())
                kod, typ, dane = st.obsluz_korekte(st.Praca(str(PRACA / cz[2])), metoda, "/" + "/".join(cz[3:]), u.query,
                                                   self._cialo() if metoda == "POST" else b"")
                return self._wyslij(kod, typ, dane)
            if metoda == "POST" and len(cz) == 4 and cz[1:3] == ["api", "dokument"] and poprawna(cz[3]):
                dok = json.loads(self._cialo())
                kat = PRACA / cz[3] / "wynik" / "dokument"
                if not kat.is_dir() or not isinstance(dok.get("strony"), list):
                    return self._json({"ok": False, "blad": "Najpierw złóż dokument."})
                if not st.RE_KOLOR.fullmatch(str(dok.get("tlo") or "")):
                    dok["tlo"] = "#ffffff"
                if dok.get("kolor_tekstu") is not None and not st.RE_KOLOR.fullmatch(str(dok["kolor_tekstu"])):
                    dok["kolor_tekstu"] = None
                pr_u = st.Praca(str(PRACA / cz[3]))                 # kolory zapamiętane też przy następnym złożeniu
                u = pr_u.ustawienia()
                u["tlo"], u["kolor_tekstu"] = dok["tlo"], dok.get("kolor_tekstu")
                (pr_u.kat / "ustawienia.json").write_text(json.dumps(u, ensure_ascii=False, indent=1), encoding="utf-8")
                (kat / "dokument.json").write_text(json.dumps(dok, ensure_ascii=False), encoding="utf-8")
                r = subprocess.run([sys.executable, str(NARZEDZIE), "pdf", str(PRACA / cz[3])], capture_output=True, text=True)
                return self._json({"ok": r.returncode == 0, "blad": (r.stdout + r.stderr)[-400:]})
            if len(cz) >= 4 and cz[1] == "plik":
                p = plik_projektu(cz[2], "/".join(cz[3:]))
                if p is not None and p.is_file():
                    return self._wyslij(200, TYPY.get(p.suffix.lower(), "application/octet-stream"), p.read_bytes())
            self._wyslij(404, "text/plain; charset=utf-8", "Nie ma takiej strony.".encode())
        except Exception as e:                                   # błąd nie może zatrzymać całego programu
            self._json({"ok": False, "blad": str(e)}, 500)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8760)
    ap.add_argument("--bez-przegladarki", action="store_true")
    args = ap.parse_args()
    PRACA.mkdir(exist_ok=True)
    serwer = ThreadingHTTPServer(("127.0.0.1", args.port), Obsluga)
    adres = f"http://127.0.0.1:{args.port}/"
    print(f"Skryba działa pod adresem {adres}  (Ctrl+C kończy)")
    if not args.bez_przegladarki:
        webbrowser.open(adres)
    try:
        serwer.serve_forever()
    except KeyboardInterrupt:
        ZADANIE.stop()
        print("\nKoniec.")


if __name__ == "__main__":
    main()

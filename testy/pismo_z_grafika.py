"""Syntetyczne pismo urzędowe do testu trybu dokumentu: logo z napisem, zdjęcie, okrągła pieczątka, podpis.
Użycie: python3 pismo_z_grafika.py ZDJECIE.jpg WYJSCIE.pdf [--nachodzi]
--nachodzi: pieczątki nachodzą na tekst (okrągła na akapit, prostokątna na podpis)."""
import sys, math, random
from PIL import Image, ImageDraw, ImageFont, ImageFilter
D = "/usr/share/fonts/truetype/dejavu/"
f = lambda n, s: ImageFont.truetype(D + n, s)
W, H = 1654, 2339                                   # A4, 200 dpi
im = Image.new("RGB", (W, H), (246, 243, 236))
d = ImageDraw.Draw(im)
# logo: herb-tarcza z literami + nazwa urzędu
d.polygon([(150, 120), (300, 120), (300, 230), (225, 300), (150, 230)], fill=(30, 70, 140))
d.text((225, 200), "GT", font=f("DejaVuSerif-Bold.ttf", 70), fill="white", anchor="mm")
d.text((340, 150), "URZĄD GMINY TESTOWEJ", font=f("DejaVuSans-Bold.ttf", 44), fill=(30, 70, 140))
d.text((340, 210), "ul. Przykładowa 12, 00-000 Testowo", font=f("DejaVuSans.ttf", 28), fill=(60, 60, 60))
d.line([(150, 330), (1500, 330)], fill=(30, 70, 140), width=4)
d.text((1500, 380), "Testowo, 14 listopada 2026 r.", font=f("DejaVuSans.ttf", 30), fill=(20, 20, 20), anchor="ra")
d.text((827, 480), "ZAWIADOMIENIE", font=f("DejaVuSans-Bold.ttf", 46), fill=(20, 20, 20), anchor="mm")
tekst = ["Uprzejmie informujemy, że w dniu 2 grudnia 2026 r. w sali narad urzędu",
         "odbędzie się spotkanie mieszkańców w sprawie nowego parku nad rzeką.",
         "Poniżej zamieszczamy zdjęcie terenu, na którym planowana jest inwestycja.",
         "Prosimy o zgłaszanie uwag do dnia 30 listopada 2026 r. w sekretariacie."]
y = 560
for w in tekst:
    d.text((150, y), w, font=f("DejaVuSans.ttf", 32), fill=(20, 20, 20)); y += 52
zdj = Image.open(sys.argv[1]).convert("RGB"); zdj = zdj.resize((900, int(900 * zdj.height / zdj.width)))
im.paste(zdj, (377, y + 30)); y += 30 + zdj.height
d.text((827, y + 30), "Fot. 1. Teren planowanego parku (widok od strony rzeki).", font=f("DejaVuSans-Oblique.ttf", 26),
       fill=(60, 60, 60), anchor="mm")
y += 110
for w in ["Szczegółowe informacje można uzyskać pod numerem telefonu 12 345 67 89.", "Z poważaniem"]:
    d.text((150, y), w, font=f("DejaVuSans.ttf", 32), fill=(20, 20, 20)); y += 52
# okrągła pieczątka z napisem w środku i na obwodzie
NACHODZI = "--nachodzi" in sys.argv
cx, cy, r = (1150, y - 60, 140) if NACHODZI else (1250, y + 150, 140)
kol = (150, 40, 60)
d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=kol, width=6)
d.ellipse([cx - r + 30, cy - r + 30, cx + r - 30, cy + r - 30], outline=kol, width=3)
napis = "URZĄD GMINY TESTOWEJ * TESTOWO * "
fz = f("DejaVuSans-Bold.ttf", 24)
for k, ch in enumerate(napis):
    a = -math.pi / 2 + 2 * math.pi * k / len(napis)
    lit = Image.new("RGBA", (40, 40), (0, 0, 0, 0)); ImageDraw.Draw(lit).text((20, 20), ch, font=fz, fill=kol, anchor="mm")
    lit = lit.rotate(-math.degrees(a) - 90, resample=Image.BICUBIC)
    im.paste(lit, (int(cx + (r - 16) * math.cos(a)) - 20, int(cy + (r - 16) * math.sin(a)) - 20), lit)
d.text((cx, cy - 15), "WÓJT", font=f("DejaVuSans-Bold.ttf", 30), fill=kol, anchor="mm")
d.text((cx, cy + 25), "14.11.2026", font=f("DejaVuSans.ttf", 24), fill=kol, anchor="mm")
# podpis odręczny (krzywa)
random.seed(3)
pts = [(250 + 8 * t, y + 120 + 25 * math.sin(t / 3.0) + random.uniform(-4, 4)) for t in range(60)]
d.line(pts, fill=(20, 30, 90), width=4)
d.text((250, y + 190), "Jan Testowy, Wójt Gminy", font=f("DejaVuSans.ttf", 28), fill=(20, 20, 20))
if NACHODZI:                                         # prostokątna pieczątka nagłówkowa przez nazwisko pod podpisem
    nak = Image.new("RGBA", (520, 120), (0, 0, 0, 0)); dn = ImageDraw.Draw(nak)
    dn.rectangle([2, 2, 517, 117], outline=(40, 60, 160, 210), width=4)
    dn.text((260, 40), "ZA ZGODNOŚĆ Z ORYGINAŁEM", font=f("DejaVuSans-Bold.ttf", 28), fill=(40, 60, 160, 210), anchor="mm")
    dn.text((260, 85), "Sekretarz Gminy", font=f("DejaVuSans.ttf", 26), fill=(40, 60, 160, 210), anchor="mm")
    nak = nak.rotate(4, expand=True, resample=Image.BICUBIC)
    im.paste(nak, (200, y + 150), nak)
im = im.filter(ImageFilter.GaussianBlur(0.6))
im.save(sys.argv[2], resolution=200)

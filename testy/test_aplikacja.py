"""Test okna Skryby bez ekranu: jedno okno naraz, drugie uruchomienie pokazuje pierwsze,
po zamknięciu nic nie zostaje w tle, a po awaryjnym zabiciu program da się otworzyć ponownie."""
import os, subprocess, sys, time
from pathlib import Path
APP = [sys.executable, str(Path(__file__).resolve().parent.parent / "aplikacja.py")]
env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
def procesy():
    out = subprocess.run(["pgrep", "-f", "/[a]plikacja\\.py|[Q]tWebEngineProcess"], capture_output=True, text=True).stdout.split()
    return [p for p in out if int(p) != os.getpid()]
def porty(pid):
    return [l.split()[3] for l in subprocess.run(["ss", "-ltnp"], capture_output=True, text=True).stdout.splitlines() if f"pid={pid}," in l]
assert not procesy(), "przed testem coś już działa: " + str(procesy())
# 1. pierwsze okno, zamyka się samo po 10 s
a = subprocess.Popen(APP, env=dict(env, SKRYBA_TEST_ZAMKNIJ="10"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(4)
print("1. pierwsze okno działa:", a.poll() is None, "port:", porty(a.pid))
# 2. drugie uruchomienie: powinno tylko pokazać pierwsze i od razu się zakończyć
t = time.time(); b = subprocess.run(APP, env=env, capture_output=True, text=True, timeout=30)
print(f"2. drugie uruchomienie zakończone po {time.time() - t:.1f} s, kod {b.returncode}")
# 3. pierwsze zamyka się → po chwili nie ma żadnego procesu
a.wait(timeout=30); time.sleep(1.5)
print("3. po zamknięciu okna, kod", a.returncode, "procesy w tle:", procesy() or "brak")
# 4. awaryjne zabicie i ponowne otwarcie
c = subprocess.Popen(APP, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(4)
c.kill(); c.wait(); time.sleep(1)
for p in procesy():
    subprocess.run(["kill", "-9", p])
d = subprocess.Popen(APP, env=dict(env, SKRYBA_TEST_ZAMKNIJ="4"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(2.5)
print("4. po awaryjnym zabiciu otwiera się na nowo:", d.poll() is None)
d.wait(timeout=30); time.sleep(1.5)
print("   i znów zamyka bez śladu:", procesy() or "brak")

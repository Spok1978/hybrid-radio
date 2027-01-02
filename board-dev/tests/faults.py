"""Нарочно внесённые ошибки: каждая обязана быть поймана, рабочая плата - остаться прежней.

    python -X utf8 board-dev/tests/faults.py <пустая временная папка>

Запускать можно из любого места; файлы комплекта не меняются, всё делается во
временной папке (она удаляется и создаётся заново). Случаи, где нужен KiCad 10
(его python.exe и kicad-cli.exe) и KiCadRoutingTools, без них пропускаются и
печатаются как «пропуск». Номера А1...С - опыты независимой проверки 2027-01-02.
"""
import hashlib, json, os, shutil, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
# tests -> board-dev -> корень проекта платы (hardware рядом с board-dev)
ROOT = Path(__file__).resolve().parents[2]; W = ROOT; PY = sys.executable
KPY = os.environ.get("LOCALAPPDATA", "") + r"\Programs\KiCad\10.0\bin\python.exe"
KICAD = Path(KPY).is_file()
MARK = Path(sys.argv[1]) / "faults-temp"     # по этой метке папка узнаётся как своя
T = Path(sys.argv[1]); SK = str(W / "board-dev")
if T.exists() and any(T.iterdir()) and not MARK.exists(): sys.exit(f"папка не пуста и не от прошлого прогона: {T}")
if T.exists(): shutil.rmtree(T)
T.mkdir(parents=True); MARK.write_text("")
env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
def sh(*c):
    r = subprocess.run([str(x) for x in c], capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    return r.returncode, r.stdout + r.stderr
def proj(name):
    d = T / name / "proj"; shutil.copytree(W / "hardware", d / "hardware", ignore=shutil.ignore_patterns("__pycache__", "route", "render"))
    return d / "hardware"
def edit(p, a, b):
    t = p.read_bytes().decode(); assert t.count(a) >= 1, (p, a); p.write_bytes(t.replace(a, b, 1).encode())
def rb(hw, *a): return sh(PY, "-B", hw / "skidl" / "run_board.py", *a, "--skill", SK)
MAIN = '    require_candidate()\n'
def router(name, code, want, steps="krt"):
    """Подменённый трассировщик: после снятия меди делает code."""
    hw = proj(name); pcb = hw / "kicad/presets/presets.kicad_pcb"; h = sha(pcb)
    edit(hw / "skidl/route_krt.py", MAIN, MAIN + "    strip_copper(PCB)\n" + code)
    c, o = rb(hw, "presets", "--steps", steps, "--work", T / name / "run")
    return c == 1 and want in o and sha(pcb) == h, o
def neck(name, length, want):
    """+5V платы питания сужена до 0,6 мм на одном отрезке: до 3 мм можно, длиннее - красная."""
    hw = proj(name); pcb = hw / "kicad/power/power.kicad_pcb"; s = pcb.read_text("utf-8"); import math, re
    for m in re.finditer(r'\(segment\s+\(start ([\d.]+) ([\d.]+)\)\s+\(end ([\d.]+) ([\d.]+)\)\s+\(width ([\d.]+)\)[^"]*"[^"]*"\)\s+\(net "/\+5V"\)', s):
        l = math.hypot(float(m[1]) - float(m[3]), float(m[2]) - float(m[4]))
        if length[0] < l < length[1]:
            pcb.write_text(s[:m.start(5)] + "0.6" + s[m.end(5):], "utf-8", newline="\n"); break
    else: return False, "нет подходящего отрезка +5V"
    c, o = sh(KPY, "-B", hw / "skidl/board_report.py", "power")
    return c == want and ("СУЖЕНИЕ ДЛИННЕЕ" in o) == bool(want) and "0.6 вместо 1.5" in o, o
def stubs():
    """Отводы земли krt_fans после route_fix.py целы, настоящий висящий конец снят."""
    hw = proj("отводы"); (hw / "CANDIDATE").write_text(""); pcb = hw / "kicad/signal/signal.kicad_pcb"; s = pcb.read_text("utf-8")
    i = s.index("\t(segment"); pcb.write_text(s[:i] + '\t(segment\n\t\t(start 150 117)\n\t\t(end 153 117)\n\t\t(width 0.3)\n\t\t(layer "F.Cu")\n\t\t(net "/GND")\n\t\t(uuid "11111111-2222-4333-8444-555555555555")\n\t)\n' + s[i:], "utf-8", newline="\n")
    import re; z = pcb.read_text("utf-8"); pcb.write_text(re.sub(r"\n\t\(zone\n.*?\n\t\)(?=\n)", "", z, flags=re.S), "utf-8", newline="\n")
    c, o = sh(KPY, "-B", hw / "skidl/route_fix.py", "signal"); new = pcb.read_text("utf-8")
    return c == 0 and "отрезков удалено: 1\n" in o and "11111111-2222" not in new, o
def ap(name, break_it, want_ok=False, extra=(), want=""):
    hw = proj(name); d = hw / "kicad/presets"; pcb = d / "presets.kicad_pcb"; run = T / name / "run"
    if name.startswith("переносCRLF"): pcb.write_bytes(pcb.read_bytes().replace(b"\n", b"\r\n"))
    c, o = rb(hw, "presets", "--steps", "gnd", "--work", run)
    if c: return False, "прогон не прошёл: " + o
    (d / "bom.csv").write_text("прежняя"); st = run / "state.json"; s = json.loads(st.read_text("utf-8")); s["рабочие файлы"]["bom.csv"] = sha(d / "bom.csv"); st.write_text(json.dumps(s), "utf-8")
    was = (sha(pcb), sha(d / "bom.csv")); break_it(hw, run); h = (sha(pcb), sha(d / "bom.csv")); c, o = rb(hw, "presets", "--apply", run, *extra)
    now = (sha(pcb), sha(d / "bom.csv")); left = list(d.glob("*.new"))
    if want_ok:
        keep = next(run.glob("before-*")); s = json.loads(st.read_text("utf-8"))["проверенные файлы"]; new = pcb.read_bytes()
        return c == 0 and now == (s["presets.kicad_pcb"], s["bom.csv"]) and (sha(keep / "presets.kicad_pcb"), sha(keep / "bom.csv")) == was and b"(segment" in new and b"\r" not in new and not left, o
    return c in (1, 2) and now == h and not left and want in o, o
def state(f):
    def g(hw, run):
        p = run / "state.json"; s = json.loads(p.read_text("utf-8")); r = f(s); p.write_text(json.dumps(s if r is None else r), "utf-8")
    return g
def code(line, new):            # сбой внутри переноса: правка run_board.py и в проекте, и в копии прогона
    def g(hw, run):
        for h in (hw, run / "hardware"): edit(h / "skidl/run_board.py", line, new)
        state(lambda s: s["скрипты"].update({"skidl/run_board.py": sha(hw / "skidl/run_board.py")}))(hw, run)
    return g
REPL = "            os.replace(new[d], d)\n"
def bad_copy(hw, run):           # плата с обрывом, но суммы и коды «хорошие»: ловит только повторная проверка
    p = run / "hardware/kicad/presets/presets.kicad_pcb"; x = p.read_bytes().decode(); i = x.index("\n\t(segment"); j = x.index("\n\t)", i) + 3
    p.write_bytes((x[:i] + x[j:]).encode()); state(lambda s: s["проверенные файлы"].update({"presets.kicad_pcb": sha(p)}))(hw, run)
def app(p, b): p.write_bytes(p.read_bytes() + b)
def guard(script):
    def f():
        hw = proj("guard_" + script); pcb = hw / "kicad/signal/signal.kicad_pcb"; h = sha(pcb)
        c, o = sh(KPY, "-B", hw / "skidl" / script, "signal"); return c != 0 and "рабочая плата" in o and sha(pcb) == h, o
    return f
def rules(tag, change, want):
    def f():
        hw = proj("r_" + tag); pro = hw / "kicad/signal/signal.kicad_pro"
        if tag == "krt": edit(hw / "skidl/boards.py", '"krt_track": 0.3', '"krt_track": 0.6')
        elif tag == "broken": pro.write_text("{")
        else: d = json.loads(pro.read_text("utf-8")); change(d); pro.write_text(json.dumps(d), "utf-8")
        c, o = rb(hw, "signal", "--check", "--work", T / f"r_{tag}/run"); return c == 1 and want in o and "Traceback" not in o, o
    return f
DEF = lambda d: next(c for c in d["net_settings"]["classes"] if c["name"] == "Default")
def parity(tag, file, a, b, want):
    def f():
        hw = proj("p_" + tag); q = hw / file; x = q.read_bytes().decode()
        if callable(a): x = a(x)
        else: assert a in x; x = x.replace(a, b)
        q.write_bytes(x.encode()); c, o = sh(PY, "-B", hw / "skidl/pinout_parity.py", "presets"); return (c == 0 if want is None else c == 1 and want in o), o
    return f
FP = "kicad/hybrid-radio.pretty/SW_Tact_12x12_K2-1103DP.kicad_mod"; MAN = "skidl/gates/pin_manifest.csv"
def swap_pads(x):                # нумерация rev 1: одинаковые номера через 5 мм
    return x.replace('(pad "1" thru_hole oval (at -2.5 -6.25)', '(pad "9"').replace('(pad "2" thru_hole oval (at 2.5 6.25)', '(pad "1" thru_hole oval (at 2.5 6.25)').replace('(pad "9"', '(pad "2" thru_hole oval (at -2.5 -6.25)')
def call(tag, args, want_code, want=""):
    def f():
        hw = proj("c_" + tag); w = T / ("c_" + tag) / "run"
        if tag == "file": w.write_text("x")
        if tag == "inside": w = hw / "skidl/run"
        c, o = rb(hw, "presets", "--work", w, *args); return c == want_code and want in o and "Traceback" not in o, o
    return f
def java():                      # Freerouting упал, но файл .ses есть
    hw = proj("java"); (hw / "CANDIDATE").write_text(""); s = hw / "skidl/route_board.py"
    edit(s, 'r = subprocess.run([str(JAVA), "-jar"', 'r = subprocess.run([sys.executable, "-c", "import sys; open(sys.argv[1], chr(119)).write(chr(40)); sys.exit(7)", str(ses)] if True else [str(JAVA), "-jar"')
    c, o = sh(KPY, "-B", s, "presets", "40"); return c != 0 and "Freerouting: код 7" in o, o
def snap(tag, change, want="изменил"):
    return lambda: router("s_" + tag, f"    b=pcbnew.LoadBoard(str(PCB)); {change}; b.Save(str(PCB)); sys.exit(0)\n", want)
def one_measure(src, want):
    def f():
        hw = proj("m" + str(abs(hash(src)))); m = hw / "skidl/gates/pin_manifest.csv"; L = m.read_text("utf-8").split("\n"); i = next(i for i, l in enumerate(L) if l.startswith("SW1;1;"))
        L[i] = ";".join(L[i].split(";")[:6] + [src]); m.write_bytes("\n".join(L).encode()); c, o = sh(PY, "-B", hw / "skidl/pinout_parity.py", "presets"); return c == 1 and want in o, o
    return f
def strip_crlf():
    d = T / "crlf"; d.mkdir(); p = d / "x.kicad_pcb"; p.write_bytes(b'(kicad_pcb\r\n\t(net 1)\r\n\t(segment\r\n\t\t(a 1)\r\n\t)\r\n)\r\n')
    c, o = sh(KPY, "-B", "-c", f"import sys; sys.argv=['x','presets']; sys.path.insert(0, r'{W / 'hardware/skidl'}'); import route_board as r; from pathlib import Path; r.strip_copper(Path(r'{p}'))")
    b = p.read_bytes(); return c == 0 and b"\r" not in b and b"segment" not in b and b"(net 1)" in b, o + repr(b)
# --- отчёты DRC: настоящий отчёт presets из прогона проверки
# Отчёты DRC - свежие, с плат комплекта: до 2027-01-02 брались из папки board-dev-stage3
base = T / "drc-runs"
def _drc(b):
    (base / f"check-{b}").mkdir(parents=True, exist_ok=True)
    c, o = sh(KPY.replace("python.exe", "kicad-cli.exe"), "pcb", "drc", "--schematic-parity", "--severity-all", "--refill-zones", "--format", "json",
              "-o", base / f"check-{b}" / "drc.json", W / f"hardware/kicad/{b}/{b}.kicad_pcb")
    if c: sys.exit(f"DRC {b}: код {c}: {o[-300:]}")
if KICAD:
    with ThreadPoolExecutor(3) as ex: list(ex.map(_drc, ("signal", "power", "presets")))
G = W / "hardware/skidl/assert_drc.py"
# Разрешённое списком замечание: на signal rev 6 оно было в отчёте, на rev 7 его нет - подставляется
J10 = {"description": "Thermal relief connection to zone incomplete (layer B.Cu; zone min spoke count 2; actual 1)", "severity": "error",
       "type": "starved_thermal", "items": [{"description": "Zone [/GND] on B.Cu, priority 0"}, {"description": "PTH pad 2 [/GND] of J10"}]}
def drc(name, change, want, board="presets", pcbs=None):
    def f():
        rep = json.loads((base / f"check-{board}" / "drc.json").read_text("utf-8"))
        if board == "signal" and not rep["violations"]: rep["violations"] = [J10]
        rep2 = change(rep); p = T / f"drc_{name}.json"; p.write_text(json.dumps(rep2), "utf-8")
        pcb = T / f"pcb_{name}" / f"{board}.kicad_pcb"; pcb.parent.mkdir(); shutil.copyfile(W / f"hardware/kicad/{board}/{board}.kicad_pcb", pcb)
        os.utime(pcb, (datetime(2027, 1, 2).timestamp(),) * 2)      # при копировании время файла новое, а плата та же
        c, o = sh(PY, "-B", G, board if name != "nosuch" else "nosuch", p, pcb)
        return ((c == 0) if want is None else (c == 1 and want in o)), o
    return f
def sweep(mode, ok):
    def f():
        d = T / ("sweep" + mode); d.mkdir(); (d / "in.kicad_pcb").write_text("(kicad_pcb)"); (d / "in.kicad_pro").write_text("{}")
        s = d / "route.py"; s.write_text(f'''import sys,json
TAIL=" (start 1 1) (end 2 2)"; mode={mode!r}; out=[a for a in sys.argv[2:] if a.endswith(".kicad_pcb")][0]
if mode!="nofile": open(out,"w").write({{"nocopper":"(kicad_pcb)","cut":"(kicad_pcb (segment"+TAIL}}.get(mode,"(kicad_pcb (segment"+TAIL+"))"))
if mode=="trace": print("Traceback (most recent call last):")
if mode=="json": print("JSON_SUMMARY_MIN: {{broken}}"); sys.exit(0)
print("Run complete"); print("JSON_SUMMARY_MIN: "+json.dumps({{"failed":False if mode=="false" else 0,"pad_pairs_open":{{"count":2 if mode=="open" else 0}}}}))
sys.exit(7 if mode=="code" else 0)''')
        (d / "krt.log").write_text(f"CMD: {Path(PY).as_posix()} {s.as_posix()} {(d/'in.kicad_pcb').as_posix()} {(d/'o.kicad_pcb').as_posix()}\n", "utf-8")
        c, o = sh(PY, "-B", W / "board-dev/scripts/route_sweep.py", d / "krt.log", "--out", d / "o", "--krt-python", PY); return (c == 0) == ok and (ok or "НЕТ" in o), o
    return f
V = {"type": "starved_thermal", "description": "x", "severity": "error", "items": [{"description": "PTH pad 2 [/GND] of J100"}]}
def corner(joint):
    """Прямой угол из двух дорожек; joint - рядом, в 0,14 мм, конец третьей той же цепи."""
    def f():
        code = f"""import sys; sys.argv=['x','signal']; sys.path.insert(0, r'{W / 'hardware/skidl'}')
import pcbnew, route_board as r
b = pcbnew.BOARD(); n = pcbnew.NETINFO_ITEM(b, '/A'); b.Add(n); mm = pcbnew.FromMM
def t(*q):
    k = pcbnew.PCB_TRACK(b); k.SetStart(pcbnew.VECTOR2I(mm(q[0]), mm(q[1]))); k.SetEnd(pcbnew.VECTOR2I(mm(q[2]), mm(q[3])))
    k.SetWidth(mm(0.3)); k.SetLayer(pcbnew.F_Cu); k.SetNet(n); b.Add(k)
t(0, 0, 10, 0); t(10, 0, 10, 10)
if {joint}: t(10.1, -0.1, 15, -5)
print('срезано', r.chamfer(b, list(b.GetTracks())))"""
        c, o = sh(KPY, "-X", "utf8", "-B", "-c", code); return c == 0 and f"срезано {0 if joint else 1}" in o, o
    return f
def local_bad():
    c, o = sh(PY, "-B", W / "hardware/skidl/run_board.py", "signal", "--check", "--local", "/A"); return c == 2 and "--local" in o, o

S = [
 ("трассировщик упал с кодом 7", lambda: router("код7", "    sys.exit(7)\n", "шаг krt не выполнен")),
 ("исключение Python при коде 0", lambda: router("исключение", "    import traceback\n    try: 1/0\n    except Exception: traceback.print_exc()\n    sys.exit(0)\n", "шаг krt не выполнен")),
 ("трассировщик молча ничего не развёл", lambda: router("пусто", "    sys.exit(0)\n", "красные проверки", "krt,gnd")),
 ("трассировщик сдвинул деталь", lambda: router("сдвиг", "    b=pcbnew.LoadBoard(str(PCB)); f=next(iter(b.GetFootprints())); f.Move(pcbnew.VECTOR2I(100000,0)); b.Save(str(PCB)); sys.exit(0)\n", "изменились детали")),
 ("трассировщик сдвинул контур", lambda: router("контур", "    b=pcbnew.LoadBoard(str(PCB)); d=next(x for x in b.GetDrawings() if x.GetLayer()==pcbnew.Edge_Cuts); d.Move(pcbnew.VECTOR2I(100000,0)); b.Save(str(PCB)); sys.exit(0)\n", "изменилось: контур")),
 ("перенос: проверенный файл правили", lambda: ap("п1", lambda hw, run: app(run / "hardware/kicad/presets/presets.kicad_pcb", b"\n"))),
 ("перенос: итог подменён при красном drc", lambda: ap("п4", state(lambda s: s["проверки"].update(drc=1)), want="проверка drc: код 1")),
 ("перенос: нет проверок", lambda: ap("п5", state(lambda s: s.pop("проверки") and None), want="не было")),
 ("перенос: код проверки false", lambda: ap("п6", state(lambda s: s["проверки"].update(drc=False)))),
 ("перенос: нет шагов", lambda: ap("п7", state(lambda s: s.update(шаги=[])), want="шагов")),
 ("перенос: state.json - список", lambda: ap("п8", state(lambda s: []))),
 ("перенос: плата с обрывом, суммы подогнаны", lambda: ap("п9", bad_copy, want="повторная проверка drc")),
 ("перенос: ведомость правили в копии", lambda: ap("п10", lambda hw, run: app(run / "hardware/kicad/presets/bom.csv", b"x"), want="bom.csv")),
 ("перенос: ведомость правил владелец", lambda: ap("п11", lambda hw, run: app(hw / "kicad/presets/bom.csv", b"x"), want="рабочие файлы")),
 ("перенос: ведомости нет в копии", lambda: ap("п12", lambda hw, run: (run / "hardware/kicad/presets/bom.csv").unlink(), want="bom.csv")),
 ("перенос: список разрешений изменён", lambda: ap("п13", lambda hw, run: app(hw / "skidl/gates/drc_allowed_presets.json", b"\n"), want="правила")),
 ("перенос: вместе с --check", lambda: ap("п14", lambda hw, run: None, extra=("--check",), want="отдельная")),
 ("перенос: сбой на первой замене", lambda: ap("п15", code(REPL, "            raise OSError('сбой')\n"), want="сбой")),
 ("перенос: сбой на второй замене", lambda: ap("п16", code(REPL, "            if n == 'bom.csv': raise OSError('сбой')\n" + REPL), want="сбой")),
 ("перенос: кандидат изменён при копировании", lambda: ap("п17", code("            shutil.copyfile(s, new[d])\n", "            s.write_bytes(s.read_bytes() + b' ')\n            shutil.copyfile(s, new[d])\n"), want="не совпал")),
 ("кнопка: нет строк SW1", parity("nosw1", MAN, lambda x: "\n".join(l for l in x.split("\n") if not l.startswith("SW1;")), "", "SW1: в манифесте")),
 ("кнопка: номера площадок через 5 мм", parity("pads", FP, swap_pads, "", "у детали 12.5 мм")),
 ("кнопка: «повторного нет»", one_measure("замер оператора 2026-12-30, повторного нет", "один замер")),
 ("НОРМА: две независимые прозвонки", parity("two", MAN, "повторный замер оператора 2026-12-14", "две независимые прозвонки 2026-12-14", None)),
 ("источник: отозванный после «;»", parity("tail", MAN, "повторный замер оператора 2026-12-14", "повторный замер;замер оператора 2026-11-20: площадки", "отозван")),
 ("правила: назначения классов удалены", rules("map", lambda d: d["net_settings"].update(netclass_patterns=[]), "назначения классов")),
 ("правила: лишний класс", rules("extra", lambda d: d["net_settings"]["classes"].append({**DEF(d), "name": "X"}), "лишний класс")),
 ("правила: ширина трассировщика", rules("krt", None, "krt_track")), ("правила: нет числа", rules("null", lambda d: DEF(d).update(via_drill=None), "via_drill")),
 ("правила: .kicad_pro повреждён", rules("broken", None, "не читаются")),
 ("вызов: пустые шаги", call("empty", ["--steps", ",,"], 2)), ("вызов: шаг дважды", call("dup", ["--steps", "gnd,gnd"], 2)),
 ("вызов: --check с шагами", call("chk", ["--check", "--steps", "gnd"], 2)), ("вызов: папка прогона - файл", call("file", ["--check"], 2)),
 ("вызов: папка прогона внутри проекта", call("inside", ["--check"], 2)),
 ("Freerouting: код 7 и файл .ses", java),
 ("трассировщик изменил отверстие", snap("drill", "p=next(iter(b.FindFootprintByReference('J21').Pads())); p.SetDrillSize(pcbnew.VECTOR2I(900000,900000))", "изменились детали")),
 ("трассировщик отзеркалил надпись", snap("mirror", "d=next(x for x in b.GetDrawings() if x.GetClass()=='PCB_TEXT'); d.SetMirrored(not d.IsMirrored())", "изменилось: надписи")),
 ("трассировщик удалил плату", lambda: router("s_del", "    PCB.unlink(); sys.exit(0)\n", "удалил файл")),
 ("отчёт DRC: J10 на слое F.Cu", drc("layer", lambda r: {**r, "violations": [{**v, "description": v["description"].replace("B.Cu", "F.Cu")} for v in r["violations"]]}, "J10", "signal")),
 ("отчёт DRC: разрешённое - в обрывах", drc("open", lambda r: {**r, "unconnected_items": r["violations"]}, "unconnected_items", "signal")),
 ("перебор: обрывок платы", sweep("cut", False)), ("перебор: исключение в журнале", sweep("trace", False)), ("перебор: false вместо числа", sweep("false", False)), ("перебор: сводка повреждена", sweep("json", False)),
 ("перенос: рабочую плату меняли", lambda: ap("п2", lambda hw, run: app(hw / "kicad/presets/presets.kicad_pcb", b"\n"))),
 ("НОРМА: перенос хорошей платы", lambda: ap("п3", lambda hw, run: None, True)),
 ("НОРМА: рабочая плата с CRLF", lambda: ap("переносCRLF", lambda hw, run: None, True)),
 *[(f"{s} в рабочей папке", guard(s)) for s in ("route_krt.py", "route_board.py", "route_fix.py", "add_gnd_zone.py")],
 ("правила платы не те, что в коде", rules("width", lambda d: DEF(d).update(track_width=0.6), "правила не совпадают")),
 ("кнопка: отозванный замер", one_measure("замер оператора 2026-11-20: площадки", "отозван")),
 ("кнопка: один замер", one_measure("замер оператора 2026-12-30", "один замер")),
 ("строка без источника", one_measure("", "источник не назван")),
 ("снятие меди: файл с CRLF", strip_crlf),
 ("сужение питания длиннее 3 мм", lambda: neck("neck", (3.5, 99), 1)), ("НОРМА: сужение питания короче 3 мм", lambda: neck("neckok", (0.5, 2.9), 0)),
 ("отводы земли целы, висящий конец снят", stubs),
 ("НОРМА: отчёт DRC presets", drc("ok", lambda r: r, None)), ("НОРМА: отчёт DRC signal", drc("ok2", lambda r: r, None, "signal")),
 ("НОРМА: плата лучше списка исключений", drc("better", lambda r: {**r, "violations": []}, None, "signal")),
 ("описка в исключении", drc("typo", lambda r: {**r, "violations": [{**v, "items": [{**i, "description": i["description"].replace("J10", "J11")} for i in v["items"]]} for v in r["violations"]]}, "J11", "signal")),
 ("отчёт DRC пустой {}", drc("empty", lambda r: {}, "не полный отчёт")), ("отчёт DRC - список", drc("list", lambda r: [], "не объект")),
 ("отчёт DRC чужой платы", drc("foreign", lambda r: {**r, "source": "power.kicad_pcb"}, "другой платы")),
 ("отчёт DRC старше платы", drc("stale", lambda r: {**r, "date": "2026-12-01T00:00:00"}, "устарел")),
 ("отчёт DRC без предупреждений", drc("sev", lambda r: {**r, "included_severities": ["error"]}, "severity-all")),
 ("отчёт DRC без раздела", drc("sect", lambda r: {k: v for k, v in r.items() if k != "unconnected_items"}, "нет раздела")),
 ("плата не заведена в списках", drc("nosuch", lambda r: r, "плата не заведена")),
 ("отключена другая проверка", drc("ign", lambda r: {**r, "ignored_checks": r["ignored_checks"][:4] + [{"key": "clearance"}]}, "отключённые проверки не те")),
 ("J100 вместо разрешённого J10", drc("j100", lambda r: {**r, "violations": r["violations"] + [V]}, "J100", "signal")),
 ("второе такое же замечание у J10", drc("twice", lambda r: {**r, "violations": r["violations"] * 2}, "сработало 2 раз", "signal")),
 ("перебор: код 7", sweep("code", False)), ("перебор: нет файла", sweep("nofile", False)), ("перебор: плата без дорожек", sweep("nocopper", False)),
 ("трассировщик местно: неверный вызов", local_bad), ("route_ угол со стыком не режется", corner(True)), ("route_ обычный угол режется", corner(False)),
 ("перебор: открытые пары", sweep("open", False)), ("НОРМА: перебор удачный", sweep("good", True)),
]
NEED = ("сужение питания", "НОРМА: сужение", "отводы земли", "трассировщик ", "исключение Python", "перенос:", "НОРМА: перенос", "НОРМА: рабочая", "route_", "add_gnd", "правила платы", "снятие меди", "правила:", "вызов:", "Freerouting")
def one(x):
    if not KICAD and x[0].startswith(NEED): return x[0], None, ""
    try: ok, o = x[1]()
    except Exception as e: ok, o = False, repr(e)
    return x[0], ok, o
bad = skipped = 0
with ThreadPoolExecutor(6) as ex:
    for n, ok, o in ex.map(one, S):
        print(("пропуск " if ok is None else "верно   " if ok else "НЕВЕРНО ") + n); bad += ok is False; skipped += ok is None
        if ok is False: print("      " + "\n      ".join(o.strip().splitlines()[-8:]))
print(f"итого {len(S)}, неверно {bad}, пропущено {skipped}"); sys.exit(bool(bad))

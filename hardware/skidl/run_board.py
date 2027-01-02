"""Трассировка и проверка платы в копии проекта, перенос - отдельной командой.

    PY hardware/skidl/run_board.py signal                 # трассировка + проверки в копии
    PY hardware/skidl/run_board.py signal --check         # только проверки нынешней платы
    PY hardware/skidl/run_board.py signal --apply <папка> # перенести проверенную плату

PY - любой Python 3.11+ (например .venv проекта). Ключи:
    --router krt|freerouting   трассировщик, по умолчанию krt
    --steps a,b,c              свой порядок шагов (имена - STEPS ниже)
    --moves <файл.json>        перестановка деталей: {"fixed": {"R8": [x, y, поворот]}}
                               поверх ключа "fixed" в boards.py (пишет auto_place.py)
    --local <цепи>             вести заново только эти цепи (через запятую), дорожки
                               остальных - с рабочей платы как есть: удачная разводка
                               не меняется там, где ничего не трогали
    --work <папка>             куда положить копию и отчёты (новая папка);
                               по умолчанию %TEMP%/board-run/<плата>-<время>
    --skill <папка>            скилл board-dev (layout_review.py, copper_angles.py)

Что делает (аудит 2027-01-02, F02-F05):
1. Запоминает SHA-256 рабочих файлов платы, копирует hardware/skidl и
   hardware/kicad в папку прогона. Рабочая плата не меняется.
2. Сверяет правила boards.py / make_boards.py с .kicad_pro.
3. Выполняет шаги по одному. Ненулевой код, исключение Python или таймаут -
   остановка, следующие шаги не запускаются. Вывод шага - в logs/<шаг>.log.
4. Сверяет копию с платой до трассировки: детали, их места, площадки и цепи,
   контур, запретные зоны, надписи должны остаться теми же - меняется только
   медь разводки. С --moves сначала заново ставит детали (place_parts.py) и
   проверяет, что сдвинулись только названные в файле.
5. Делает свежий DRC и прогоняет assert_drc, pinout_parity, layout_review,
   copper_angles, board_report. Итог с SHA-256 проверенных файлов - state.json.
6. --apply итоговой фразе state.json не верит: сверяет шаги и коды всех пяти
   проверок поимённо, суммы файлов, скрипты и правила - и проверяет переносимую
   плату заново. Плату, ведомость деталей и перестановку меняет вместе: при
   сбое возвращает прежние. Прежние файлы остаются в папке прогона
   (before-<время>/).
Выход 0 - всё прошло, 1 - остановка или красная проверка, 2 - неверный вызов.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARDWARE = HERE.parent
sys.path.insert(0, str(HERE))
import candidate  # noqa: E402

KICAD_BIN = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/KiCad/10.0/bin"
KPY, KCLI = KICAD_BIN / "python.exe", KICAD_BIN / "kicad-cli.exe"
KRTPY = Path(r"C:\Users\telen\tools\KiCadRoutingTools\.venv\Scripts\python.exe")    # в нём shapely
SKILL = Path.home() / ".claude" / "skills" / "board-dev"

STEPS = {                       # имя -> (скрипт, дополнительные аргументы)
    "krt": ("route_krt.py", []),
    "freerouting": ("route_board.py", ["40"]),
    "fix": ("route_fix.py", []),
    "tees": ("route_board.py", ["--tees"]),
    "chamfer": ("route_board.py", ["--chamfer"]),
    "gnd": ("add_gnd_zone.py", []),
    "silk": ("silk_min_width.py", []),
}
CHECKS = ("drc", "pinout_parity", "layout_review", "copper_angles", "board_report")
PASSED = "все проверки прошли"
STEP_TIMEOUT, CHECK_TIMEOUT, READ_TIMEOUT = 2400, 600, 120
NOISE = re.compile(r"^(Adding duplicate image handler|swig/python detected a memory leak)")


def sha(path):
    """SHA-256 файла; нет файла - None."""
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def tool_sums(hardware):
    """Суммы скриптов, правил и своих посадочных мест: чем проверяли плату."""
    roots = (hardware / "skidl", hardware / "kicad" / "hybrid-radio.pretty")
    return {p.relative_to(hardware).as_posix(): sha(p) for root in roots for p in sorted(root.rglob("*"))
            if p.is_file() and p.suffix in (".py", ".json", ".csv", ".txt", ".kicad_mod", ".net")
            and "__pycache__" not in p.parts and "moves" not in p.parts}


def clean(text):
    return "\n".join(l for l in text.splitlines() if not NOISE.match(l))


def call(cmd, env, timeout):
    """-> (код, вывод). По таймауту останавливает свой процесс вместе с потомками:
    subprocess.run убивает только сам процесс, трассировщик под ним продолжал бы работать."""
    p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         encoding="utf-8", errors="replace", env=env)
    try:
        out, err = p.communicate(timeout=timeout)
        return p.returncode, (out or "") + (err or "")
    except subprocess.TimeoutExpired:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        p.communicate()
        raise


def run(cmd, log, timeout):
    """-> (код, текст). Исключение Python в выводе - ошибка при любом коде."""
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        code, out = call(cmd, env, timeout)
        out = clean(out)
    except subprocess.TimeoutExpired:
        code, out = 124, f"ТАЙМАУТ {timeout} с (не ждёт ли открытое окно KiCad нажатия кнопки?)"
    except OSError as e:
        code, out = 127, f"не запускается: {e}"
    if code == 0 and "Traceback (most recent call last)" in out:
        code = 1
        out += "\nкод 0 при исключении Python - считается ошибкой"
    log.write_text(out + f"\nкод: {code}\n", encoding="utf-8")
    return code, out


def files_of(hardware, board):
    d = hardware / "kicad" / board
    return {n: d / n for n in (f"{board}.kicad_pcb", f"{board}.kicad_pro", f"{board}.kicad_sch")}


def written_files(hardware, board):
    """Что меняет перенос: плата, её ведомость деталей, перестановка."""
    d = hardware / "kicad" / board
    return {f"{board}.kicad_pcb": d / f"{board}.kicad_pcb", "bom.csv": d / "bom.csv",
            f"moves/{board}.json": hardware / "skidl" / "moves" / f"{board}.json"}


def work_sums(board):
    return {n: sha(p) for n, p in {**files_of(HARDWARE, board), **written_files(HARDWARE, board)}.items()}


def rules_match(hardware, board):
    """.kicad_pro и числа трассировщика против правил кода (F06). -> список расхождений."""
    code = ("import json,sys; sys.path.insert(0, sys.argv[1]); from boards import BOARDS; "
            "from make_boards import rules_of, PATTERNS; b = BOARDS[sys.argv[2]]; "
            "print(json.dumps({**rules_of(sys.argv[2]), 'patterns': PATTERNS, "
            "'krt': b.get('rules', {}), 'krt_via': b.get('krt_via')}))")
    try:
        r = subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", code, str(hardware / "skidl"), board],
                           capture_output=True, text=True, encoding="utf-8", timeout=READ_TIMEOUT)
        if r.returncode:
            return [f"правила платы не читаются: {r.stderr.strip()[-300:]}"]
        want = json.loads(r.stdout)
        pro = json.loads(files_of(hardware, board)[f"{board}.kicad_pro"].read_text(encoding="utf-8"))
        ns = pro["net_settings"]
        got = {c["name"]: c for c in ns["classes"]}
        design = pro["board"]["design_settings"]["rules"]
        patterns = sorted((p["netclass"], p["pattern"]) for p in ns["netclass_patterns"])
    except (subprocess.TimeoutExpired, OSError, ValueError, KeyError, TypeError) as e:
        return [f".kicad_pro или правила не читаются: {e!r}"]

    def differ(have, value):
        return isinstance(have, bool) or not isinstance(have, (int, float)) or abs(have - value) > 1e-6

    bad = [f"лишний класс цепей {n} в .kicad_pro" for n in sorted(got.keys() - want["classes"].keys())]
    for name, width in want["classes"].items():
        c = got.get(name)
        if c is None:
            bad.append(f"класса {name} нет в .kicad_pro")
            continue
        for key, value in (("track_width", width), ("clearance", want["clearance"]),
                           ("via_diameter", want["via"][0]), ("via_drill", want["via"][1])):
            if differ(c.get(key), value):
                bad.append(f"класс {name}: {key} в .kicad_pro {c.get(key)}, в правилах кода {value}")
    for key, value in want["design"].items():
        if differ(design.get(key), value):
            bad.append(f"{key}: в .kicad_pro {design.get(key)}, в правилах кода {value}")
    # Какой цепи какой класс: без этих строк все цепи разводятся шириной Default
    if patterns != sorted(map(tuple, want["patterns"])):
        bad.append(f"назначения классов цепям в .kicad_pro: {patterns}, в правилах кода {want['patterns']}")
    if ns.get("netclass_assignments"):
        bad.append(f"в .kicad_pro цепям назначены классы вручную: {ns['netclass_assignments']}")
    # Чем на самом деле трассирует route_krt.py (rules в boards.py; нет ключа - 0,6/0,4/1,0)
    k = want["krt"]
    for key, have, value in (("krt_track", k.get("krt_track", 0.6), want["classes"]["Default"]),
                             ("krt_clear", k.get("krt_clear", 0.4), want["clearance"])):
        if differ(have, value):
            bad.append(f"{key} {have} не равен правилу платы {value}")
    if k.get("krt_edge", 1.0) < want["design"]["min_copper_edge_clearance"] - 1e-6:
        bad.append("krt_edge меньше min_copper_edge_clearance")
    if want["krt_via"] and list(want["krt_via"]) != list(want["via"]):
        bad.append(f"krt_via {want['krt_via']} не равен переходу классов {want['via']}")
    return bad


# Выполняется питоном KiCad: всё, что трассировка менять не вправе
SNAPSHOT = r'''
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1])
def xy(v): return [v.x, v.y]
out = {"детали": {}, "запретные зоны": [], "контур и графика": [], "надписи": []}
for f in b.GetFootprints():
    out["детали"][f.GetReference()] = [f.GetFPIDAsString(), f.GetValue(), xy(f.GetPosition()),
        f.GetOrientationDegrees(), f.GetLayer(), f.IsLocked(),
        sorted([p.GetNumber(), p.GetNetname(), *xy(p.GetPosition()), *xy(p.GetSize()), *xy(p.GetDrillSize()),
                p.GetShape(), p.GetAttribute()] for p in f.Pads())]
for z in b.Zones():
    if z.GetIsRuleArea():
        o = z.Outline()
        out["запретные зоны"].append([z.GetZoneName(), sorted(z.GetLayerSet().Seq()),
            [xy(o.CVertex(i)) for i in range(o.TotalVertices())],
            z.GetDoNotAllowTracks(), z.GetDoNotAllowVias(), z.GetDoNotAllowPads(), z.GetDoNotAllowZoneFills(),
            z.GetDoNotAllowFootprints()])
for d in b.GetDrawings():
    if d.GetClass() == "PCB_TEXT":
        out["надписи"].append([d.GetText(), d.GetLayer(), *xy(d.GetPosition()), d.IsMirrored(),
            d.GetTextAngleDegrees(), *xy(d.GetTextSize())])
    else:
        # Не GetLength(): на прямоугольнике KiCad 10.0.6 открывает окно с ошибкой
        # (eda_shape.cpp:468) и ждёт нажатия кнопки - прогон висит (2027-01-02)
        r = d.GetBoundingBox()
        ends = [*xy(d.GetStart()), *xy(d.GetEnd()), d.GetShape(), d.GetWidth()] if d.GetClass() == "PCB_SHAPE" else []
        out["контур и графика"].append([d.GetClass(), d.GetLayer(), r.GetX(), r.GetY(), r.GetWidth(), r.GetHeight(), *ends])
for k in ("запретные зоны", "контур и графика", "надписи"):
    out[k].sort(key=str)
t = list(b.GetTracks())
via = [x for x in t if x.GetClass() == "PCB_VIA"]
gnd = sum(x.GetNetname() == "/GND" for x in via)
out["медь"] = {"отрезков": len(t) - len(via), "переходов сигнальных": len(via) - gnd, "переходов GND": gnd,
    "дорожек, мм": round(sum(x.GetLength() for x in t if x.GetClass() != "PCB_VIA") / 1e6, 1)}
open(sys.argv[2], "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False))
'''


def snapshot(pcb, work, name):
    out = work / f"{name}.json"
    code, text = run([KPY, "-X", "utf8", "-c", SNAPSHOT, pcb, out], work / "logs" / f"{name}.log", READ_TIMEOUT)
    if code or not out.is_file():
        raise RuntimeError(f"плата {pcb} не читается: {text[-300:]}")
    return json.loads(out.read_text(encoding="utf-8"))


def changed_parts(before, after, moved=()):
    """Что стало другим; moved - детали, которым разрешено сменить место."""
    bad = []
    for key in ("запретные зоны", "контур и графика", "надписи"):
        if before[key] != after[key]:
            bad.append(f"изменилось: {key} (было {len(before[key])}, стало {len(after[key])})")
    a, b = before["детали"], after["детали"]
    diff = sorted(r for r in a.keys() | b.keys() if a.get(r) != b.get(r) and not (
        r in moved and r in a and r in b and a[r][:2] == b[r][:2] and pins(a[r]) == pins(b[r])))
    if diff:
        bad.append(f"изменились детали: {', '.join(diff[:10])}" + (f" и ещё {len(diff) - 10}" if len(diff) > 10 else ""))
    return bad


def pins(part):
    """Площадки без координат: номер, цепь, вид - при перестановке не меняются."""
    return sorted([p[0], p[1], *p[6:]] for p in part[6])


def checks(hw, board, work, skill):
    """Свежий DRC и все проверки над одной сохранённой платой. -> {имя: [код, итог]}"""
    sk, pcb, logs = hw / "skidl", files_of(hw, board)[f"{board}.kicad_pcb"], work / "logs"
    drc = work / "drc.json"
    drc.unlink(missing_ok=True)

    def one(name, cmd):
        code, text = run(cmd, logs / f"check_{name}.log", CHECK_TIMEOUT)
        return name, code, text

    def drc_gate():
        _name, code, text = one("drc_report", [KCLI, "pcb", "drc", "--schematic-parity", "--severity-all", "--refill-zones",
                                       "--format", "json", "-o", drc, pcb])
        if code or not drc.is_file():
            return "drc", code or 1, f"kicad-cli не сделал отчёт: {text[-300:]}"
        return one("drc", [sys.executable, "-B", sk / "assert_drc.py", board, drc])

    jobs = [drc_gate,
            lambda: one("pinout_parity", [sys.executable, "-B", sk / "pinout_parity.py", board]),
            lambda: one("layout_review", [KPY, "-B", skill / "scripts" / "layout_review.py", pcb, "--stage", "all"]),
            lambda: one("copper_angles", [KRTPY, "-B", "-X", "utf8", skill / "scripts" / "copper_angles.py", pcb]),
            lambda: one("board_report", [KPY, "-B", sk / "board_report.py", board])]
    result = {}
    with ThreadPoolExecutor(3) as pool:
        for name, code, text in pool.map(lambda j: j(), jobs):
            result[name] = [code, text]
    return result


def save_state(work, state):
    (work / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def process(a):
    board, skill = a.board, Path(a.skill)
    master = files_of(HARDWARE, board)
    for p in (*master.values(), KPY, KCLI, KRTPY, skill / "scripts" / "layout_review.py",
              skill / "scripts" / "copper_angles.py"):
        if not p.is_file():
            print(f"нет файла: {p}")
            return 1
    work = Path(a.work) if a.work else Path(tempfile.gettempdir()) / "board-run" / f"{board}-{time.strftime('%Y%m%d-%H%M%S')}"
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        print(f"папка прогона не пуста или это файл: {work}")
        return 2
    if work.resolve().is_relative_to(HARDWARE):
        print(f"папка прогона внутри проекта, копия копировала бы сама себя: {work}")
        return 2
    moves = None
    if a.moves:
        try:
            moves = json.loads(Path(a.moves).read_text(encoding="utf-8"))
            assert moves["fixed"] and all(len(v) == 3 for v in moves["fixed"].values())
        except (OSError, ValueError, KeyError, TypeError, AssertionError, AttributeError) as e:
            print(f"файл перестановки не читается: {a.moves}: {e!r}")
            return 2
    hw = work / "hardware"
    (work / "logs").mkdir(parents=True, exist_ok=True)
    state = {"плата": board, "режим": "проверка" if a.check else "трассировка", "начато": time.strftime("%Y-%m-%d %H:%M:%S"),
             "рабочая папка": str(HARDWARE), "рабочие файлы": work_sums(board),
             "перестановка": bool(moves), "шаги": [], "проверки": {}, "итог": "не закончено"}
    save_state(work, state)
    skip = shutil.ignore_patterns("__pycache__", "route", "render", "plot", "*.lck", "*.log")
    shutil.copytree(HARDWARE / "skidl", hw / "skidl", ignore=skip)
    shutil.copytree(HARDWARE / "kicad", hw / "kicad", ignore=skip)
    (hw / candidate.MARK).write_text(f"копия платы {board} для прогона, можно удалить\n", encoding="utf-8")
    pcb = files_of(hw, board)[f"{board}.kicad_pcb"]
    print(f"копия: {work}")

    def stop(why):
        state["итог"] = f"остановлено: {why}"
        save_state(work, state)
        print(f"СТОП: {why}\nРабочая плата не изменена. Журналы: {work / 'logs'}")
        return 1

    state["скрипты"] = tool_sums(hw)
    bad = rules_match(hw, board)
    if bad:
        return stop("правила не совпадают:\n  - " + "\n  - ".join(bad))
    try:
        before = snapshot(pcb, work, "before")
    except RuntimeError as e:
        return stop(str(e))

    def step(name, script, extra):
        t0 = time.time()
        code, text = run([KPY, "-B", hw / "skidl" / script, board, *extra], work / "logs" / f"step_{name}.log", STEP_TIMEOUT)
        if code == 0 and not pcb.is_file():
            code, text = 1, "шаг удалил файл платы"
        state["шаги"].append({"шаг": name, "код": code, "секунд": round(time.time() - t0, 1), "sha256 платы": sha(pcb)})
        save_state(work, state)
        print(f"шаг {name}: код {code}, {time.time() - t0:.0f} с")
        return f"шаг {name} не выполнен:\n{text[-600:]}" if code else ""

    if a.local:                 # прежняя медь - до перестановки, place_parts.py её снимает
        shutil.copyfile(pcb, hw / "LOCAL.kicad_pcb")
        (hw / "LOCAL.json").write_text(json.dumps(
            {"цепи": a.local.split(","), "детали": sorted((moves or {}).get("fixed", {}))}, ensure_ascii=False), encoding="utf-8")
        state["местная переразводка"] = a.local.split(",")
    if moves:
        mine = written_files(hw, board)[f"moves/{board}.json"]
        mine.parent.mkdir(exist_ok=True)
        mine.write_text(json.dumps(moves, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        why = step("place", "place_parts.py", [])
        if why:
            return stop(why)
        try:
            placed = snapshot(pcb, work, "placed")
        except RuntimeError as e:
            return stop(str(e))
        bad = [x for x in changed_parts(before, placed, moves["fixed"]) if not x.startswith("изменилось: надписи")]
        if bad:
            return stop("перестановка изменила лишнее:\n  - " + "\n  - ".join(bad))
        before = {**placed, "медь": before["медь"]}

    from boards import plated
    if a.check:
        steps = []
    elif a.steps:
        steps = a.steps.split(",")
    elif plated(board):
        steps = [a.router, *(["fix", "tees"] if a.router == "krt" else []), "gnd", "silk"]
    else:
        steps = [a.router, "gnd"]
    for name in steps:
        why = step(name, *STEPS[name])
        if why:
            return stop(why)
    # KiCad под Windows пишет CRLF, в git плата с LF: один вид - до сверки,
    # проверок и контрольной суммы, после них файл не меняется (F16)
    raw = pcb.read_bytes()
    if b"\r\n" in raw and not a.check:
        pcb.write_bytes(raw.replace(b"\r\n", b"\n"))

    try:
        after = snapshot(pcb, work, "after")
    except RuntimeError as e:
        return stop(str(e))
    state["медь"] = {"было": before["медь"], "стало": after["медь"]}
    bad = changed_parts(before, after)
    if bad:
        return stop("трассировка изменила лишнее:\n  - " + "\n  - ".join(bad))
    checked = sha(pcb)
    res = checks(hw, board, work, skill)
    if sha(pcb) != checked:
        return stop("плата изменилась во время проверок")
    state["проверки"] = {n: c for n, (c, _t) in res.items()}
    state["sha256 проверенной платы"] = checked
    state["проверенные файлы"] = {n: sha(p) for n, p in written_files(hw, board).items()}
    print(f"медь: {after['медь']}")
    for n, (c, text) in res.items():
        print(f"проверка {n}: {'прошла' if c == 0 else f'КРАСНАЯ, код {c}'}")
        if c:
            print("    " + "\n    ".join(text.splitlines()[-12:]))
    red = [n for n, (c, _t) in res.items() if c]
    if red:
        return stop(f"красные проверки: {', '.join(red)}")
    state["итог"] = PASSED
    save_state(work, state)
    print("Все проверки прошли." + ("" if a.check else f" Рабочая плата ещё прежняя. Перенести: run_board.py {board} --apply \"{work}\""))
    return 0


def refusals(state, board, work):
    """Почему прогон нельзя переносить. Итоговая фраза - не доказательство:
    каждое условие проверяется само (проверка 2027-01-02, п. 1)."""
    bad = []
    if state.get("плата") != board or state.get("режим") != "трассировка":
        bad.append("это прогон другой платы или только проверка")
    if state.get("рабочая папка") != str(HARDWARE):
        bad.append(f"прогон сделан для другой папки: {state.get('рабочая папка')}")
    if state.get("итог") != PASSED:
        bad.append(f"прогон не принят: {state.get('итог')}")
    steps = state.get("шаги")
    if not isinstance(steps, list) or not steps or any(
            not isinstance(s, dict) or type(s.get("код")) is not int or s["код"] for s in steps):
        bad.append("нет выполненных шагов или шаг с ошибкой")
    res = state.get("проверки")
    res = res if isinstance(res, dict) else {}
    for n in CHECKS:
        if type(res.get(n)) is not int or res[n]:
            bad.append(f"проверка {n}: {'не было' if n not in res else f'код {res[n]}'}")
    mine, was = written_files(work / "hardware", board), state.get("проверенные файлы")
    if not isinstance(was, dict) or not was.get(f"{board}.kicad_pcb") or not was.get("bom.csv"):
        bad.append("в прогоне нет сумм проверенных файлов")
    else:
        bad += [f"проверенный файл изменён после проверки или удалён: {n}" for n, p in mine.items() if sha(p) != was.get(n)]
    if work_sums(board) != state.get("рабочие файлы"):
        bad.append("рабочие файлы изменились с начала прогона")
    if not (tool_sums(HARDWARE) == tool_sums(work / "hardware") == state.get("скрипты")):
        bad.append("скрипты, правила или посадочные места изменились с начала прогона - прогнать заново")
    if (HARDWARE / "kicad" / board / f"~{board}.kicad_pcb.lck").exists():
        bad.append("плата открыта в KiCad - закрыть")
    return bad


def apply(a):
    board, work = a.board, Path(a.apply).resolve()
    try:
        state = json.loads((work / "state.json").read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise ValueError("state.json - не объект")
    except (OSError, ValueError) as e:
        print(f"НЕ ПЕРЕНЕСЕНО: {work}: нет итога прогона ({e})")
        return 1

    def refuse(bad):
        print("НЕ ПЕРЕНЕСЕНО, рабочая плата прежняя:\n  - " + "\n  - ".join(bad))
        return 1

    bad = refusals(state, board, work)
    if bad:
        return refuse(bad)
    red = [f"повторная проверка {n}: код {c}" for n, (c, _t) in checks(work / "hardware", board, work, Path(a.skill)).items() if c]
    if red:
        return refuse(red)

    good = state["проверенные файлы"]
    pairs = [(n, p, written_files(HARDWARE, board)[n]) for n, p in written_files(work / "hardware", board).items() if good.get(n)]
    keep = work / f"before-{time.strftime('%Y%m%d-%H%M%S')}"
    keep.mkdir()                    # занятая папка - ошибка: чужую запасную копию не затирать
    new = {d: d.with_name(d.name + ".new") for _n, _s, d in pairs}
    done = []
    try:
        for n, s, d in pairs:       # сначала все новые файлы рядом, потом замены подряд
            d.parent.mkdir(exist_ok=True)
            if d.is_file():
                shutil.copy2(d, keep / d.name)
                if sha(keep / d.name) != state["рабочие файлы"][n]:
                    raise OSError(f"запасная копия не совпала с рабочим файлом: {n}")
            shutil.copyfile(s, new[d])
            if sha(new[d]) != good[n]:
                raise OSError(f"подготовленный файл не совпал с проверенным: {n}")
        bad = refusals(state, board, work)      # рабочий файл могли сохранить за время проверок
        if bad:
            raise OSError("; ".join(bad))
        for n, _s, d in pairs:
            done.append((n, d))
            os.replace(new[d], d)
        if any(sha(d) != good[n] for n, d in done):
            raise OSError("перенесённый файл не совпал с проверенным")
    except OSError as e:
        for n, d in done:           # вернуть прежние: плата и ведомость - только вместе
            if sha(d) == state["рабочие файлы"][n]:
                continue
            if (keep / d.name).is_file():
                shutil.copy2(keep / d.name, d)
            else:
                d.unlink(missing_ok=True)
        for p in new.values():
            p.unlink(missing_ok=True)
        left = [n for n, d in done if sha(d) != state["рабочие файлы"][n]]
        if left:
            print(f"ОШИБКА переноса: {e}\nНе возвращены: {', '.join(left)}. Прежние файлы: {keep}")
            return 1
        return refuse([str(e)])
    state["перенесено"] = time.strftime("%Y-%m-%d %H:%M:%S")
    save_state(work, state)
    print(f"Перенесено: {', '.join(n for n, _s, _d in pairs)}\nПрежние файлы: {keep}")
    return 0


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("board")
    ap.add_argument("--router", choices=("krt", "freerouting"), default="krt")
    ap.add_argument("--steps")
    ap.add_argument("--moves", metavar="ФАЙЛ")
    ap.add_argument("--local", metavar="ЦЕПИ")
    ap.add_argument("--work")
    ap.add_argument("--skill", default=str(SKILL))
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--apply", metavar="ПАПКА")
    a = ap.parse_args(argv)
    from boards import BOARDS
    if a.board not in BOARDS:
        print(f"неизвестная плата {a.board!r}; есть: {', '.join(BOARDS)}")
        return 2
    if a.apply and (a.check or a.steps is not None or a.moves or a.work):
        print("--apply - отдельная команда: без --check, --steps, --moves и --work")
        return 2
    if a.check and (a.steps is not None or a.moves):
        print("--check ничего не меняет: без --steps и --moves")
        return 2
    if a.local is not None and (a.apply or a.check or a.router != "krt" or not all(a.local.split(","))):
        print("--local: цепи через запятую, только при трассировке KiCadRoutingTools")
        return 2
    steps = a.steps.split(",") if a.steps is not None else []
    unknown = [s for s in steps if s not in STEPS]
    if unknown or len(set(steps)) != len(steps):
        print(f"шаги пустые, неизвестные или повторяются: {a.steps!r}; есть: {', '.join(STEPS)}")
        return 2
    if candidate.is_candidate():
        print("это уже копия для прогона - запускать из рабочей папки проекта")
        return 2
    return apply(a) if a.apply else process(a)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

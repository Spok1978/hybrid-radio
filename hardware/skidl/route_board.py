"""Автотрассировка платы Freerouting'ом: односторонняя - только B.Cu,
двусторонняя - оба слоя, дорожки F.Cu только к выводам, которые паяются сверху.

Запускать питоном KiCad:
    "%LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe" hardware/skidl/route_board.py power

Плата односторонняя (решение 2026-10-08): медь только снизу. Верхний слой
F.Cu в задании для Freerouting выключен. Что не развелось — остаётся
связью (ratsnest): это места под проволочные перемычки, их видно в KiCad
и в отчёте DRC как «unconnected».

Freerouting 2.5.0 (Java) — C:/Users/telen/tools/freerouting/freerouting-2.5.0.jar
(github.com/freerouting/freerouting, релиз v2.5.0 от 2026-10-05).
"""

import re
import subprocess
import sys
from pathlib import Path

import pcbnew

BOARD = sys.argv[1] if len(sys.argv) > 1 else "power"
PASSES = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 30
KICAD = Path(__file__).resolve().parents[1] / "kicad"
PCB = KICAD / BOARD / f"{BOARD}.kicad_pcb"
WORK = KICAD / BOARD / "route"
# Java-версия Freerouting 2.5.0 + переносимая Java 25 (Temurin 25.0.4.1).
# Нативная freerouting-cli.exe того же релиза падает с UnsupportedFeatureError
# (сериализация ComponentOutline в сборке GraalVM) и зависает — не использовать.
JAVA = Path(r"C:\Users\telen\tools\jdk-25.0.4.1+1-jre\bin\java.exe")
FREEROUTING = Path(r"C:\Users\telen\tools\freerouting\freerouting-2.5.0.jar")

sys.path.insert(0, str(Path(__file__).parent))
from boards import BOARDS, layers_of, plated, top_solderable  # noqa: E402
from candidate import require_candidate  # noqa: E402

LAYERS = layers_of(BOARD)
PLATED = plated(BOARD)      # фабричная плата: выводы и переходы соединяют слои сами

# Настройки автотрассировки в формате Specctra, как их пишет сам Freerouting.
# Односторонняя плата: F.Cu выключен, переходы запрещены. Двусторонняя:
# оба слоя, переходы разрешены, верх — горизонтально, низ — вертикально
# (руководство разводки §7.2: соседние слои ортогонально).
if LAYERS == 1:
    AUTOROUTE = """
    (autoroute_settings
      (fanout off) (autoroute on) (postroute on) (vias off)
      (via_costs 1000) (plane_via_costs 1000) (start_ripup_costs 100) (start_pass_no 1)
      (layer_rule F.Cu (active off) (preferred_direction horizontal)
        (preferred_direction_trace_costs 1.0) (against_preferred_direction_trace_costs 2.0))
      (layer_rule B.Cu (active on) (preferred_direction vertical)
        (preferred_direction_trace_costs 1.0) (against_preferred_direction_trace_costs 1.0))
    )"""
else:
    # Цена перехода 250 (было 50): каждый переход на самодельной плате -
    # отверстие и проволочка. Подбор на сигнальной плате с дорожками GND
    # (dense_gnd_only): rev 2 (2026-11-14) - 80: 36 переходов и 2 связи не
    # разведены, 150: 29 и всё разведено, 200: 41, 350: 23 и 2 не разведены;
    # rev 3 с разъёмами XH (2026-11-25) - 100: 40, 150: 36 и 2 не разведены,
    # 200: 32, 250: 28 и всё разведено, 300: 24, но 7 кусков земли отрезаны.
    # Результат при одном и том же задании повторяется.
    AUTOROUTE = """
    (autoroute_settings
      (fanout off) (autoroute on) (postroute on) (vias on)
      (via_costs 250) (plane_via_costs 5) (start_ripup_costs 100) (start_pass_no 1)
      (layer_rule F.Cu (active on) (preferred_direction horizontal)
        (preferred_direction_trace_costs 1.0) (against_preferred_direction_trace_costs 2.0))
      (layer_rule B.Cu (active on) (preferred_direction vertical)
        (preferred_direction_trace_costs 1.0) (against_preferred_direction_trace_costs 2.0))
    )"""

# Отступ меди от края: в правилах KiCad 1,0 мм, а Freerouting держит от
# контура только общий зазор 0,4 мм (DRC 2026-10-08: 8 дорожек GND у края).
# Контур в задании для Freerouting сжимается на разницу.
EDGE_INSET_UM = 750      # 600 давало 0,87–0,96 мм (DRC сигнальной, 2026-10-08)


def inset_boundary(text):
    m = re.search(r"\(boundary\s*\(path pcb 0([\s\d\-.]+)\)", text)
    if not m:
        sys.exit("не нашёл (boundary (path pcb 0 ...)) в DSN")
    nums = [float(v) for v in m.group(1).split()]
    xs, ys = nums[0::2], nums[1::2]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    new = []
    for x, y in zip(xs, ys):
        new += [x + (EDGE_INSET_UM if x < cx else -EDGE_INSET_UM),
                y + (EDGE_INSET_UM if y < cy else -EDGE_INSET_UM)]
    path = " ".join(f"{v:g}" for v in new)
    return text[:m.start(1)] + " " + path + text[m.end(1):]


def drop_block(text, head):
    """Вырезать из текста S-выражение, начинающееся с head (по балансу скобок)."""
    a = text.find(head + "\n")
    if a < 0:
        a = text.find(head + " ")
    if a < 0:
        sys.exit(f"не нашёл {head!r} в DSN")
    depth, i = 0, a
    while True:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
        if depth == 0:
            return text[:a] + text[i:]


def block_end(text, a):
    """Индекс за закрывающей скобкой S-выражения, начинающегося в text[a]."""
    depth, i = 0, a
    while True:
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        i += 1
        if depth == 0:
            return i


def bottom_only_pads(text):
    """Двусторонняя плата без металлизации: выводы деталей, которые нельзя
    паять сверху (boards.top_solderable), в задании для Freerouting получают
    площадку только на B.Cu, а на F.Cu на их месте - запрет меди (keepout)
    размером с площадку плюс зазор класса. Дорожка верхнего слоя к такому
    выводу не подойдёт и через него не пройдёт. Решение оператора 2026-11-14.
    Возвращает (текст, число изменённых выводов)."""
    lib_a = text.index("(library")
    lib_b = block_end(text, lib_a)
    lib = text[lib_a:lib_b]
    need, out, i, n = set(), [], 0, 0
    for m in re.finditer(r'\(image ("[^"]+"|\S+)', lib):
        a, b = m.start(), block_end(lib, m.start())
        name = m.group(1).strip('"').split("::")[0]
        if ":" not in name or top_solderable(name):
            continue            # крепёжные отверстия (без библиотеки) и удобные для пайки
        block, keep = lib[a:b], []
        for pin in re.finditer(r'\(pin (\S+) (\S+) (-?[\d.]+) (-?[\d.]+)\)', block):
            stack = pin.group(1)
            if "[A]" not in stack:
                continue        # SMD-площадка (тюнер): медь только сверху
            dims = [float(v) for v in re.search(r'Pad_([\d.]+)(?:x([\d.]+))?', stack).groups() if v]
            keep.append(f'      (keepout "" (circle F.Cu {max(dims) + 2 * CLEAR_UM:g} {pin.group(3)} {pin.group(4)}))\n')
            need.add(stack)
            n += 1
        if not keep:
            continue
        block = re.sub(r'\(pin (\S+\[A\]\S+) ', lambda p: f'(pin {p.group(1)}_B ', block)
        close = block.rstrip()[:-1].rstrip() + "\n"
        out.append(lib[i:a] + close + "".join(keep) + "    )")
        i = b
    lib = "".join(out) + lib[i:]
    extra = []
    for stack in sorted(need):
        a = lib.index(f"(padstack {stack}\n")
        block = lib[a:block_end(lib, a)].replace(f"(padstack {stack}\n", f"(padstack {stack}_B\n", 1)
        while True:             # убрать фигуры слоя F.Cu
            k = re.search(r'\(shape \(\w+ F\.Cu', block)
            if not k:
                break
            e = block_end(block, k.start())
            block = block[:block.rfind("\n", 0, k.start())] + block[e:]
        extra.append("    " + block + "\n")
    k = lib.index('    (padstack "Via')
    lib = lib[:k] + "".join(extra) + lib[k:]
    return text[:lib_a] + lib + text[lib_b:], n


CLEAR_UM = 400      # зазор классов цепей (make_boards.py, CLEARANCE), мкм
DENSE_PINS = 20     # с какого числа выводов деталь считается "плотной" (dense_gnd_only): J3, U5


def dense_gnd_only(text):
    """Двусторонняя плата без металлизации: землю соединяет заливка, но вывод
    GND плотного разъёма или модуля без пайки сверху (вилка J3, гнёзда U4/U5,
    XH на 9, реле) заливка B.Cu обходит, если он зажат соседними выводами и
    дорожками, а с заливкой F.Cu такой вывод не соединён. DRC этого не видит
    (check_two_sided.py, 2026-11-14: отрезаны J3-5/10/13/19/29, U5-21, J7-1).
    Поэтому в задании цепь GND остаётся только для выводов таких деталей
    (не меньше DENSE_PINS выводов, сверху не паяются) и разводится дорожкой
    0,6 мм вместо 1,5 мм класса: ток несёт заливка, дорожка гарантирует
    соединение. Со всей цепью GND в задании выходило 30 переходов и 2
    неразведённые связи. Возвращает (текст, число оставленных выводов)."""
    pins_of = {}
    for m in re.finditer(r'\(image ("[^"]+"|\S+)', text):
        block = text[m.start():block_end(text, m.start())]
        pins_of[m.group(1).strip('"')] = len(re.findall(r'\(pin ', block))
    dense = set()
    for m in re.finditer(r'\(component ("[^"]+"|\S+)', text):
        name = m.group(1).strip('"')
        block = text[m.start():block_end(text, m.start())]
        if ":" in name and not top_solderable(name.split("::")[0]) and pins_of.get(name, 0) >= DENSE_PINS:
            dense.update(re.findall(r'\(place (\S+) ', block))
    # Детали, выводы GND которых заливка тоже оставляла отрезанными (их
    # перечисляет boards.py, ключ "gnd_tracks"; находит check_two_sided.py).
    dense.update(BOARDS[BOARD].get("gnd_tracks", []))
    a = text.index("(net /GND")
    b = block_end(text, a)
    pins = re.findall(r'[\w]+-\w+', re.search(r'\(pins([^)]*)\)', text[a:b]).group(1))
    keep = [x for x in pins if x.rsplit("-", 1)[0] in dense]
    if len(keep) < 2:
        return drop_block(drop_block(text, "(net /GND"), "(class GND"), 0
    text = text[:a] + "(net /GND (pins " + " ".join(keep) + "))" + text[b:]
    a = text.index("(class GND")
    b = block_end(text, a)
    cls = text[a:b]
    if "(width 1500)" not in cls:
        sys.exit("в классе GND задания нет (width 1500) - изменились правила make_boards.py?")
    return text[:a] + cls.replace("(width 1500)", "(width 600)") + text[b:], len(keep)


def strip_copper(pcb):
    """Удалить из .kicad_pcb верхнеуровневые (segment/arc/via/zone ...)."""
    # Запретная зона (rule area) - тоже (zone ...), но с (keepout ...): это
    # ограничение, а не медь, снимать нельзя (проверка 2027-01-02, п. 6)
    return strip_top(pcb, lambda head: re.match(r"\((segment|arc|via|zone)[\s(]", head)
                     and not (head.startswith("(zone") and "(keepout" in head))


def strip_top(pcb, match):
    """Удалить из .kicad_pcb верхнеуровневые элементы, для текста которых
    match(...) истинно. Текстом, не через pcbnew."""
    # Байтами: read_text/write_text на Windows сами меняют переводы строк, прежняя
    # проверка на CRLF никогда не срабатывала (аудит 2027-01-02, F16). KiCad под
    # Windows пишет CRLF, в git плата с LF - приводим к LF.
    text = pcb.read_bytes().decode("utf-8").replace("\r\n", "\n")
    out, i, depth, start, n = [], 0, 0, None, 0
    keep_from = 0
    in_str = False
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                i += 1
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "(":
            depth += 1
            if depth == 2:
                start = i
        elif c == ")":
            if depth == 2 and match(text[start:i + 1]):
                ls = text.rfind("\n", 0, start) + 1       # вместе с отступом и переводом строки
                le = i + 1
                if le < len(text) and text[le] == "\n":
                    le += 1
                out.append(text[keep_from:ls])
                keep_from = le
                n += 1
            depth -= 1
        i += 1
    out.append(text[keep_from:])
    pcb.write_bytes("".join(out).encode("utf-8"))
    return n


def main():
    WORK.mkdir(exist_ok=True)
    dsn, ses = WORK / f"{BOARD}.dsn", WORK / f"{BOARD}.ses"

    # Каждый запуск — с чистого листа: прежние дорожки, переходы и полигоны
    # (их заливает add_gnd_zone.py после трассировки) убрать из файла.
    # Текстом, а не через board.Remove: в этой сборке после Remove следующий
    # вызов Zones()/Tracks() падает (access violation / SwigPyObject, 2026-10-08).
    strip_copper(PCB)
    board = pcbnew.LoadBoard(str(PCB))
    if not pcbnew.ExportSpecctraDSN(board, str(dsn)):
        sys.exit("ExportSpecctraDSN: ошибка")

    text = dsn.read_text(encoding="utf-8")
    # Настройки — ВНУТРИ секции (structure ...), в её конце: после описаний
    # слоёв (layer_rule ссылается на них) и перед закрывающей скобкой.
    # Вне structure Freerouting их молча пропускает (51 отрезок лёг на
    # «выключенный» F.Cu), в начале structure — падает «layer not found»
    # (оба случая проверены 2026-10-08).
    text, n = re.subn(r"\n(\s*)\)\n(\s*)\(placement",
                      lambda m: AUTOROUTE + "\n" + m.group(1) + ")\n" + m.group(2) + "(placement",
                      text, count=1)
    if n != 1:
        sys.exit("не нашёл конец (structure перед (placement в DSN")
    text = inset_boundary(text)
    if LAYERS == 1 or PLATED:
        # Односторонняя плата: землю соединяет заливка (add_gnd_zone.py), а не
        # дорожки. Freerouting, разводя GND дорожками, занимал место у силовых
        # цепей - 12V_FUSED оставалась шириной 1,25 мм на 9 мм (2026-11-13).
        # Цепь GND из задания убирается: её площадки остаются препятствиями.
        # Что заливка соединила все площадки GND, проверяет DRC (unconnected).
        # Металлизированная двусторонняя (boards.plated) - так же: вывод GND
        # соединён с заливкой обоих слоёв, ограничений «только снизу» нет.
        for head in ("(net /GND", "(class GND"):
            text = drop_block(text, head)
    else:
        text, k = dense_gnd_only(text)
        text, n = bottom_only_pads(text)
        print(f"выводов только с пайкой снизу (без меди F.Cu в задании): {n}; "
              f"выводов GND, разводимых дорожками: {k}")
    dsn.write_text(text, encoding="utf-8")

    if ses.exists():
        ses.unlink()
    # Веерный вывод (fanout) выключен явно: Freerouting 2.5.0 строку (fanout off)
    # из DSN не учитывает, а площадки "только снизу" считает SMD и ставит у
    # каждой переход (+58 переходов на сигнальной плате, 2026-11-14). Имя
    # настройки - app/freerouting/settings/FanoutSettings в jar.
    r = subprocess.run([str(JAVA), "-jar", str(FREEROUTING), "--gui.enabled=false",
                        "--router.fanout.enabled=false",
                        "-de", str(dsn), "-do", str(ses), "-mp", str(PASSES)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=1800)
    (WORK / "freerouting.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    # Файл .ses при ненулевом коде - недоделанный: не загружать (проверка 2027-01-02, п. 3)
    if r.returncode or not ses.exists():
        sys.exit(f"Freerouting: код {r.returncode}, .ses {'есть' if ses.exists() else 'нет'}, "
                 f"лог: {WORK / 'freerouting.log'}")

    # Загрузка .ses — в отдельном процессе: в этой сборке объекты pcbnew после
    # Remove/Save в том же процессе «пустеют» (SwigPyObject без Save, 2026-10-08).
    r = subprocess.run([sys.executable, __file__, BOARD, "--import"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    out = (r.stdout + r.stderr).strip()
    if r.returncode or "загружена" not in out:
        sys.exit(f"импорт .ses не удался: {out}")
    r = subprocess.run([sys.executable, __file__, BOARD, "--widen"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    out = (r.stdout + r.stderr).strip()
    if r.returncode or not out:
        sys.exit(f"--widen: ошибка {r.returncode}: {out[-300:]}")
    print(out.splitlines()[-1])
    # chamfer() за проход срезает у отрезка только один угол: отрезок с углами
    # на обоих концах оставался с прямым углом (3 угла 90° на сигнальной плате,
    # board_report.py, 2026-11-18). Повторные проходы - отдельными процессами.
    for _ in range(4):
        r = subprocess.run([sys.executable, __file__, BOARD, "--chamfer"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        m = re.search(r"срезано углов: (\d+)", r.stdout or "")
        if r.returncode or not m:
            sys.exit(f"--chamfer: ошибка {r.returncode}: {(r.stderr or '')[-300:]}")
        if m.group(1) == "0":
            break
        print(f"повторный срез углов: {m.group(1)}")
    fit_class_widths()


# Нарушения DRC, из-за которых расширенный отрезок возвращается к прежней ширине
WIDEN_BLOCKERS = {"clearance", "copper_edge_clearance", "hole_clearance", "shorting_items",
                  "track_width", "solder_mask_bridge"}


def fit_class_widths():
    """Дорожки уже ширины своего класса цепей — расширить до неё (руководство
    §4.1: ширина по току; Freerouting сужает у площадок, на плате питания
    2026-10-08 +12V шла 25 мм шириной 1,9 вместо 2,5, +5V — 0,9 вместо 1,5).
    Где расширение даёт нарушение DRC — отрезок возвращается к прежней
    ширине; такие места выводятся списком."""
    import json
    import os
    state = WORK / "class_widen.json"
    cli = Path(os.environ["LOCALAPPDATA"]) / "Programs/KiCad/10.0/bin/kicad-cli.exe"
    r = subprocess.run([sys.executable, __file__, BOARD, "--classwiden", str(state)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode or not state.exists():
        sys.exit(f"--classwiden: ошибка {r.returncode}: {(r.stderr or '')[-400:]}")
    orig = json.loads(state.read_text(encoding="utf-8"))
    rpt = WORK / "drc_widen.json"
    rpt.unlink(missing_ok=True)     # не разобрать отчёт прошлого прогона
    r = subprocess.run([str(cli), "pcb", "drc", "--format", "json", "--severity-error", "-o", str(rpt), str(PCB)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode or not rpt.is_file():
        sys.exit(f"kicad-cli drc: код {r.returncode}: {((r.stdout or '') + (r.stderr or ''))[-300:]}")
    bad = set()
    for v in json.loads(rpt.read_text(encoding="utf-8")).get("violations", []):
        if v["type"] in WIDEN_BLOCKERS:
            bad.update(i["uuid"] for i in v["items"] if i["uuid"] in orig)
    if bad:
        (WORK / "class_revert.json").write_text(json.dumps({u: orig[u] for u in bad}), encoding="utf-8")
        r = subprocess.run([sys.executable, __file__, BOARD, "--revert", str(WORK / "class_revert.json")],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode:
            sys.exit(f"--revert: ошибка {r.returncode}: {(r.stderr or '')[-300:]}")
    print(f"до ширины класса расширено отрезков: {len(orig) - len(bad)}, "
          f"оставлено узкими из-за зазоров: {len(bad)}")


def class_widen(state_path):
    import json
    from make_boards import rules_of
    classes = rules_of(BOARD)["classes"]     # ширины этой платы, а не общие (F06)
    board = pcbnew.LoadBoard(str(PCB))
    orig = {}
    for t in board.GetTracks():
        if t.GetClass() != "PCB_TRACK":
            continue
        if LAYERS == 2 and not PLATED and t.GetNetname() == "/GND":
            continue        # дорожки GND двусторонней платы - 0,6 мм намеренно (dense_gnd_only)
        want = pcbnew.FromMM(classes.get(t.GetNetClassName(), classes["Default"]))
        if t.GetWidth() < want:
            orig[t.m_Uuid.AsString()] = t.GetWidth()
            t.SetWidth(want)
    board.Save(str(PCB))
    Path(state_path).write_text(json.dumps(orig), encoding="utf-8")


def revert_widths(path):
    import json
    back = json.loads(Path(path).read_text(encoding="utf-8"))
    board = pcbnew.LoadBoard(str(PCB))
    for t in board.GetTracks():
        u = t.m_Uuid.AsString()
        if t.GetClass() == "PCB_TRACK" and u in back:
            t.SetWidth(back[u])
    board.Save(str(PCB))


def import_ses():
    ses = WORK / f"{BOARD}.ses"
    board = pcbnew.LoadBoard(str(PCB))
    if not pcbnew.ImportSpecctraSES(board, str(ses)):
        sys.exit("ImportSpecctraSES: ошибка")
    board.Save(str(PCB))
    print(f"{PCB}: трассировка загружена; лог {WORK / 'freerouting.log'}")


def widen():
    """Дорожки уже минимума правил расширить до минимума.

    Freerouting у площадок сужает дорожку (на сигнальной плате 2026-10-08 —
    два отрезка I2C_SCL по 0,3 мм). Отдельным процессом после --import (см.
    про SwigPyObject выше). Зазоры после расширения проверяет DRC.
    """
    board = pcbnew.LoadBoard(str(PCB))
    wmin = board.GetDesignSettings().m_TrackMinWidth
    n = 0
    tracks = [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK"]
    for t in tracks:
        if t.GetWidth() < wmin:
            t.SetWidth(wmin)
            n += 1
    k = chamfer(board, tracks)
    board.Save(str(PCB))
    print(f"{PCB}: трассировка загружена, расширено дорожек до {pcbnew.ToMM(wmin):g} мм: {n}, "
          f"срезано углов 90° и острее: {k}")


def chamfer(board, tracks):
    """Углы 90° и острее срезать отрезком 45° (руководство §7.2, §11 п.7:
    прямой угол — скачок ширины и «кислотная ловушка» при травлении).

    Угол — точка, где на одном слое сходятся ровно два отрезка одной цепи и
    нет площадки или перехода (там угол закрыт медью площадки). Оба отрезка укорачиваются на c (до 1 мм, не
    больше 45 % длины), концы соединяются новым отрезком той же ширины.
    Сначала все расчёты, потом правки и одно сохранение — объекты pcbnew в
    этой сборке после Add «пустеют» (см. выше)."""
    import math
    ends = {}
    for t in tracks:
        if t.GetLength() < pcbnew.FromMM(0.05):
            continue      # огрызок нулевой длины у стыка не мешает найти угол (2026-11-25: угол 45 град у GND)
        for which in ("s", "e"):
            p = t.GetStart() if which == "s" else t.GetEnd()
            # Ключ - с точностью 1 мкм: Freerouting стыкует отрезки через
            # огрызки 0,1 мкм, и концы расходятся на 100 нм (2026-11-25).
            key = (round(p.x / 1000) * 1000, round(p.y / 1000) * 1000, t.GetLayer(), t.GetNetCode())
            ends.setdefault(key, []).append((t, which))
    blocked = set()
    for v in board.GetTracks():
        if v.GetClass() == "PCB_VIA":
            blocked.add((round(v.GetPosition().x / 1000) * 1000, round(v.GetPosition().y / 1000) * 1000))
    for f in board.GetFootprints():
        for p in f.Pads():
            blocked.add((round(p.GetPosition().x / 1000) * 1000, round(p.GetPosition().y / 1000) * 1000))
    # Угол, которого касается ещё что-то той же цепи, резать нельзя: срез уводит
    # медь и рвёт цепь (сигнальная, 2027-01-02: +3V3_ESP у (46,1; 37,1) - конец
    # третьей дорожки стоял в 0,14 мм от угла, KiCad считал их соединёнными).
    pads = {}
    for f in board.GetFootprints():
        for p in f.Pads():
            pads.setdefault(p.GetNetCode(), []).append(p)
    vias = [(v.GetNetCode(), v.GetPosition().x, v.GetPosition().y, v.GetWidth(pcbnew.F_Cu) / 2)
            for v in board.GetTracks() if v.GetClass() == "PCB_VIA"]

    def touched(x, y, layer, net, own, half):
        if any(n == net and math.hypot(vx - x, vy - y) < r + half for n, vx, vy, r in vias):
            return True
        if any(p.IsOnLayer(layer) and p.HitTest(pcbnew.VECTOR2I(int(x), int(y)), int(half)) for p in pads.get(net, ())):
            return True
        for t in tracks:
            if t.GetNetCode() != net or t.GetLayer() != layer or id(t) in own:
                continue
            a, b = t.GetStart(), t.GetEnd()
            dx, dy = b.x - a.x, b.y - a.y
            u = max(0.0, min(1.0, ((x - a.x) * dx + (y - a.y) * dy) / ((dx * dx + dy * dy) or 1)))
            if t.GetLength() >= pcbnew.FromMM(0.05) and math.hypot(a.x + u * dx - x, a.y + u * dy - y) < half + t.GetWidth() / 2:
                return True
        return False

    jobs, used = [], set()
    for (x, y, layer, net), lst in ends.items():
        if len(lst) != 2 or (x, y) in blocked:
            continue
        (t1, w1), (t2, w2) = lst
        if id(t1) in used or id(t2) in used:
            continue
        def far(t, w):
            q = t.GetEnd() if w == "s" else t.GetStart()
            return q.x - x, q.y - y
        (ax, ay), (bx, by) = far(t1, w1), far(t2, w2)
        la, lb = math.hypot(ax, ay), math.hypot(bx, by)
        if la < pcbnew.FromMM(0.05) or lb < pcbnew.FromMM(0.05):
            continue                  # вырожденный отрезок — угол не определён
        ang = math.degrees(math.acos(max(-1.0, min(1.0, (ax * bx + ay * by) / la / lb))))
        if ang > 91 or touched(x, y, layer, net, {id(t1), id(t2)}, min(t1.GetWidth(), t2.GetWidth()) / 2):
            continue
        c = min(pcbnew.FromMM(1.0), 0.45 * la, 0.45 * lb)
        pa = pcbnew.VECTOR2I(int(x + ax / la * c), int(y + ay / la * c))
        pb = pcbnew.VECTOR2I(int(x + bx / lb * c), int(y + by / lb * c))
        # На стыке разной ширины (Freerouting сузил у площадки) — по меньшей
        jobs.append((t1, w1, pa, t2, w2, pb, layer, net, min(t1.GetWidth(), t2.GetWidth())))
        used.update((id(t1), id(t2)))
    for t1, w1, pa, t2, w2, pb, layer, net, width in jobs:
        (t1.SetStart if w1 == "s" else t1.SetEnd)(pa)
        (t2.SetStart if w2 == "s" else t2.SetEnd)(pb)
        nt = pcbnew.PCB_TRACK(board)
        nt.SetStart(pa)
        nt.SetEnd(pb)
        nt.SetLayer(layer)
        nt.SetWidth(width)
        nt.SetNetCode(net)
        board.Add(nt)
    return len(jobs)


def split_t_junctions(board, tracks):
    """Конец отрезка, лежащий в середине другого отрезка той же цепи и слоя
    (Т-узел без стыка), - разбить сквозной отрезок в этой точке, чтобы узел
    стал стыком трёх отрезков и его увидел fix_acute_tees() (сигнальная
    rev 6, 2026-12-14: TUNER_L у (201,2; 86,5), +3V3_ESP у (72; 62) и у
    (95,2; 88,0) - copper_angles.py находил острые клинья, --tees - нет).
    Сначала расчёт, потом правки (объекты pcbnew «пустеют» после Add).
    Возвращает число разбиений."""
    import math
    segs = [t for t in tracks if t.GetLength() >= pcbnew.FromMM(0.05)]
    ends = [(t.GetNetCode(), t.GetLayer(), q.x, q.y) for t in segs for q in (t.GetStart(), t.GetEnd())]
    jobs = {}
    for net, layer, x, y in ends:
        for s in segs:
            if s.GetNetCode() != net or s.GetLayer() != layer:
                continue
            a, c = s.GetStart(), s.GetEnd()
            ax, ay, cx, cy = a.x, a.y, c.x, c.y
            L2 = (cx - ax) ** 2 + (cy - ay) ** 2
            u = ((x - ax) * (cx - ax) + (y - ay) * (cy - ay)) / L2
            L = math.sqrt(L2)
            if u * L < pcbnew.FromMM(0.05) or (1 - u) * L < pcbnew.FromMM(0.05):
                continue                                  # у конца - обычный стык
            if math.hypot(ax + u * (cx - ax) - x, ay + u * (cy - ay) - y) > 1000:   # 1 мкм
                continue
            jobs.setdefault(id(s), (s, []))[1].append((u, int(x), int(y)))
    n = 0
    for s, pts in jobs.values():
        far = pcbnew.VECTOR2I(int(s.GetEnd().x), int(s.GetEnd().y))
        layer, width, net = s.GetLayer(), s.GetWidth(), s.GetNetCode()
        pts = sorted(set(pts))
        s.SetEnd(pcbnew.VECTOR2I(pts[0][1], pts[0][2]))
        chain = [pcbnew.VECTOR2I(px, py) for _u, px, py in pts] + [far]
        for p, q in zip(chain, chain[1:]):
            nt = pcbnew.PCB_TRACK(board)
            nt.SetStart(p); nt.SetEnd(q); nt.SetLayer(layer); nt.SetWidth(width); nt.SetNetCode(net)
            board.Add(nt)
        n += len(pts)
    return n


def fix_acute_tees(board, tracks, d_mm=1.0):
    """Т-узел, где ответвление сходится со сквозной линией под острым углом
    (сигнальная rev 4, 2026-11-27: ENC1_A, 45° у (86,0; 62,8) - находит
    copper_angles.py, chamfer() не видит: он берёт только узлы из двух
    отрезков). Ответвление подводится к линии под прямым углом: точка J на
    сквозной линии в d мм от узла в сторону острого угла, из неё - перпендикуляр
    до ответвления (точка Q), дальше ответвление как было. Сквозной отрезок
    делится в J. Только узлы ровно из трёх отрезков одной цепи на одном слое,
    без площадки и перехода; углы в J - 90°, в Q - тупой. Зазоры проверяет DRC.
    Возвращает число исправленных узлов."""
    import math
    ends = {}
    for tr in tracks:
        if tr.GetLength() < pcbnew.FromMM(0.05):
            continue
        for which in ("s", "e"):
            q = tr.GetStart() if which == "s" else tr.GetEnd()
            key = (round(q.x / 1000) * 1000, round(q.y / 1000) * 1000, tr.GetLayer(), tr.GetNetCode())
            ends.setdefault(key, []).append((tr, which))
    blocked = set()
    for v in board.GetTracks():
        if v.GetClass() == "PCB_VIA":
            blocked.add((round(v.GetPosition().x / 1000) * 1000, round(v.GetPosition().y / 1000) * 1000))
    for f in board.GetFootprints():
        for pd in f.Pads():
            blocked.add((round(pd.GetPosition().x / 1000) * 1000, round(pd.GetPosition().y / 1000) * 1000))
    jobs = []
    for (x, y, layer, net), lst in ends.items():
        if len(lst) != 3 or (x, y) in blocked:
            continue
        vec = []
        for tr, w in lst:
            q = tr.GetEnd() if w == "s" else tr.GetStart()
            dx, dy = q.x - x, q.y - y
            ln = math.hypot(dx, dy)
            vec.append((dx / ln, dy / ln, ln, tr, w))
        pair = next(((i, j) for i in range(3) for j in range(i + 1, 3)
                     if vec[i][0] * vec[j][0] + vec[i][1] * vec[j][1] < -0.999), None)
        if not pair:
            continue
        k = 3 - pair[0] - pair[1]
        bx, by, bl, btr, bw = vec[k]
        i = max(pair, key=lambda m: vec[m][0] * bx + vec[m][1] * by)
        lx, ly, ll, ltr, lw = vec[i]
        cos = lx * bx + ly * by
        if cos < math.cos(math.radians(89)):
            continue                       # угол не острый
        nx, ny = -ly, lx
        if nx * bx + ny * by < 0:
            nx, ny = -nx, -ny
        sin = nx * bx + ny * by
        # Отступ d - не больше 0,7 длины сквозной половины со стороны угла
        # (сигнальная rev 6, 2026-12-14: +3V3_ESP у (70,8; 84,1) - половина
        # 0,9 мм, при d = 1 мм узел пропускался), но не меньше 0,15 мм.
        # Половина короче 0,7 мм - J ставится в её дальний конец (излом линии):
        # уступ в доли миллиметра оставлял клин по контуру меди (+3V3_ESP у
        # R16-2, 75,9° при d = 0,19 мм).
        d = min(pcbnew.FromMM(d_mm), 0.7 * ll)
        if d < pcbnew.FromMM(0.5):
            d = ll
        tq = d / cos                       # Q = узел + b * tq
        if tq > 0.8 * bl or sin < 1e-6:
            continue
        J = pcbnew.VECTOR2I(int(x + lx * d), int(y + ly * d))
        Q = pcbnew.VECTOR2I(int(x + bx * tq), int(y + by * tq))
        jobs.append((ltr, lw, btr, bw, J, Q, layer, net, btr.GetWidth()))
    done = set()
    n = 0
    for ltr, lw, btr, bw, J, Q, layer, net, width in jobs:
        if id(ltr) in done or id(btr) in done:
            continue
        done.update((id(ltr), id(btr)))
        _f = ltr.GetEnd() if lw == "s" else ltr.GetStart()
        far = pcbnew.VECTOR2I(int(_f.x), int(_f.y))      # копия: GetEnd() - ссылка, после SetEnd(J) стала бы J
        if math.hypot(far.x - J.x, far.y - J.y) > 1000:    # J внутри отрезка - делим
            (ltr.SetEnd if lw == "s" else ltr.SetStart)(J)     # узел - J остаётся
            rest = pcbnew.PCB_TRACK(board)
            rest.SetStart(J); rest.SetEnd(far); rest.SetLayer(layer); rest.SetWidth(ltr.GetWidth()); rest.SetNetCode(net)
            board.Add(rest)
        # иначе J - дальний конец половины: отрезок узел-J остаётся как есть
        # ответвление: из узла убирается, начинается в Q; J-Q - новый отрезок
        (btr.SetStart if bw == "s" else btr.SetEnd)(Q)
        jq = pcbnew.PCB_TRACK(board)
        jq.SetStart(J); jq.SetEnd(Q); jq.SetLayer(layer); jq.SetWidth(width); jq.SetNetCode(net)
        board.Add(jq)
        n += 1
    return n


if __name__ == "__main__":
    require_candidate()
    if "--import" in sys.argv:
        import_ses()
    elif "--tees" in sys.argv:
        # Т-узлы без стыка сначала разбить (отдельная загрузка: объекты после Add «пустеют»)
        _b = pcbnew.LoadBoard(str(PCB))
        _s = split_t_junctions(_b, [t for t in _b.GetTracks() if t.GetClass() == "PCB_TRACK"])
        if _s:
            _b.Save(str(PCB))
        print(f"Т-узлов без стыка разбито: {_s}")
        _b = pcbnew.LoadBoard(str(PCB))
        _n = fix_acute_tees(_b, [t for t in _b.GetTracks() if t.GetClass() == "PCB_TRACK"])
        _b.Save(str(PCB))
        print(f"острых Т-узлов исправлено: {_n}")
    elif "--chamfer" in sys.argv:
        _b = pcbnew.LoadBoard(str(PCB))
        _n = chamfer(_b, [t for t in _b.GetTracks() if t.GetClass() == "PCB_TRACK"])
        _b.Save(str(PCB))
        print(f"срезано углов: {_n}")
    elif "--widen" in sys.argv:
        widen()
    elif "--classwiden" in sys.argv:
        class_widen(sys.argv[sys.argv.index("--classwiden") + 1])
    elif "--revert" in sys.argv:
        revert_widths(sys.argv[sys.argv.index("--revert") + 1])
    else:
        main()

"""Автотрассировка платы KiCadRoutingTools: односторонней (только B.Cu) или
двусторонней металлизированной (F.Cu + B.Cu, переходы).

Запускать питоном KiCad, из корня репозитория:
    "%LOCALAPPDATA%/Programs/KiCad/10.0/bin/python.exe" hardware/skidl/route_krt.py presets

KiCadRoutingTools v0.24.1 (github.com/drandyhaas/KiCadRoutingTools, MIT) пишет
дорожки прямо в .kicad_pcb, без DSN/SES. Установлен в C:/Users/telen/tools/
KiCadRoutingTools со своим окружением .venv. Выбран для платы кнопок пресетов
решением оператора 2026-11-20 (профиль board-presets.md); опыт - сравнение с
Freerouting на плате current-loop проекта mlm-trainer 2026-11-19.

Роутер работает с копией платы в kicad/<плата>/route/; в саму плату из его
результата переносятся только дорожки (segment/arc/via). Ловушки, которые
так обходятся:
- Роутер не считает медный текст препятствием и при записи БЕЗУСЛОВНО
  переносит gr_text с B.Cu на B.SilkS (py_router/output_writer.py:93,
  move_copper_text_to_silkscreen). Поэтому в копии вокруг каждого текста
  B.Cu ставится запретная зона (add_rule_area.py), а текст самой платы
  роутер не трогает.
- Площадки с одинаковым номером, замкнутые внутри детали (посадочное место
  с duplicate_pad_numbers_are_jumpers yes - пары выводов кнопки), роутер
  трассирует как отдельные точки цепи и соединяет дорожкой. На плате кнопок
  2026-11-20 такая лишняя связь BTN_P3 обошла пол-платы (109,9 мм против
  26,0; журнал роутера: «multi-point net with 3 pads»). Поэтому в копии цепь
  остаётся только на первой площадке каждого номера, остальные - препятствия;
  KiCad считает их соединёнными через деталь (DRC unconnected = 0).
- По умолчанию роутер подгоняет правила DRC в .kicad_pro под проложенное:
  --no-fix-drc-settings.
Свои запретные для дорожек области - ключ "route_keepouts" платы в boards.py.
Земля GND трассировщику не отдаётся - её соединяет заливка (add_gnd_zone.py,
база промптов §6.3). Углы 90° и острее срезает route_board.py --chamfer.

Настройки платы в boards.py (2026-11-27, сигнальная rev 4):
- "krt_layers" - слои трассировки (по умолчанию ["B.Cu"]); двусторонняя
  трассировка - только на плате с "plated": True: на самодельной без
  металлизации вывод под корпусом сверху не пропаять (route_board.py,
  bottom_only_pads), а KiCadRoutingTools этого ограничения не знает;
- "krt_via_cost" - цена перехода, ключ --via-cost у route.py (единицы -
  шаги сетки 0,1 мм; по умолчанию у route.py 75 = 7,5 мм пути);
- "krt_via" - (диаметр, сверло) перехода, мм; без ключа route.py берёт
  переход класса Default из .kicad_pro (2,0/0,8, make_boards.py);
- "krt_args" - прочие ключи route.py списком, как есть;
- "krt_fans" - веер меди заданной цепи до трассировки: (цепь, слой,
  [(x, y), ...][, ширина]) - ломаная в мм от левого верхнего угла платы,
  ширина по умолчанию TRACK (сигнальная rev 5: +5V к U4 - 1,5 мм, класс
  POWER_5V; решение оператора 2026-12-03).
  Ведёт выводы GND, зажатые в плотных рядах, к месту, где их берёт заливка
  (сигнальная rev 4: выводы GND вилки J3 и разъёмов XH). Роутер с
  --keep-input-copper её не трогает и обходит; в плату переносится вместе с
  дорожками;
- ширина силовых классов (make_boards.CLASSES/PATTERNS, кроме GND) передаётся
  route.py ключами --power-nets/--power-nets-widths: класс из .kicad_pro
  route.py берёт как ширину цепи, только если --track-width не задан
  (py_router/route.py:3051-3057, «track_width_from_class»), а route_krt.py его
  задаёт - сигнальная rev 4 (2026-11-27) получила +5V 0,6 мм вместо 1,5;
- "krt_first" - цепи, которые route.py ведёт первыми (с --ordering original);
- "krt_stubs" - короткие прямые выходы из площадок, которые кладутся в копию
  до трассировки: (обозначение, площадка, dx, dy[, слой[, ширина]]) в мм от
  центра площадки, слой по умолчанию F.Cu, ширина - TRACK (сигнальная rev 5:
  у SOT-23-6 U6 - 0,4 мм, решение оператора 2026-12-03). Роутер ведёт цепь от конца выхода, а с
  --keep-input-copper его не трогает. Нужны у тесных SMD-рядов: на тюнере
  RRD-102 (площадки 2,0 x 1,2 мм с шагом 2,0) route.py уходил от вывода
  наискосок и задевал соседнюю площадку на 0,1 мм ближе зазора 0,4 - с
  --escalation off такая цепь не разводится (прогон 2026-11-27: ANT, RDA_ROUT).
Ширину дорожек классов (POWER_5V 1,5 мм и пр.) route.py читает из .kicad_pro
сам («Auto-read netclass track widths» в журнале).
Заливку и сшивку GND делает add_gnd_zone.py. route_planes.py KiCadRoutingTools
(py_router/route_planes.py:1-15) ставит только полигон («bare pour») и, по
ключам, переходы сшивки; выводы, до которых заливка не дошла, по его же
описанию подключает route.py с цепью полигона в задании («in-run plane
finalize»). Проверено на сигнальной rev 4 (2026-11-27): route_planes.py +
route.py с /GND вторым проходом по разведённой плате - 5 минут, 476 отрезков и
38 переходов меди GND, итог «/GND failed»; вместе с сигналами - 41 переход
GND и висящие переходы. Поэтому route_planes.py конвейер не использует:
доступ заливки к зажатым выводам GND обеспечивают запреты route_keepouts.
"""

import fnmatch
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pcbnew

BOARD = sys.argv[1] if len(sys.argv) > 1 else "presets"
HERE = Path(__file__).resolve().parent
KICAD = HERE.parent / "kicad"
PCB = KICAD / BOARD / f"{BOARD}.kicad_pcb"
WORK = KICAD / BOARD / "route"
HARDWARE = KICAD.parent
KRT = Path(r"C:\Users\telen\tools\KiCadRoutingTools")
KRT_PY = KRT / ".venv" / "Scripts" / "python.exe"
ROUTER = KRT / "app" / "plugins" / "py_router"

sys.path.insert(0, str(HERE))
from boards import BOARDS, layers_of, plated  # noqa: E402
from candidate import require_candidate  # noqa: E402
from route_board import strip_copper  # noqa: E402
from make_boards import PATTERNS, rules_of  # noqa: E402

TRACK, CLEAR, EDGE = 0.6, 0.4, 1.0      # правила кода (make_boards.py, база §6.1)
# Свои числа платы - ключ "rules" в boards.py (сигнальная rev 6: 0,3 / 0,2 / 1,0,
# решение оператора 2026-12-14 п. 4); без ключа - числа выше (power, presets).
_R = BOARDS[BOARD].get("rules", {})
TRACK, CLEAR, EDGE = _R.get("krt_track", TRACK), _R.get("krt_clear", CLEAR), _R.get("krt_edge", EDGE)
CLASSES = rules_of(BOARD)["classes"]    # ширины классов этой платы
TEXT_KEEPOUT_MM = 0.4                   # запас зоны вокруг медного текста = зазор
GROUND = {"/GND"}
X0, Y0 = 50.0, 50.0                     # левый верхний угол контура (make_board.py)


def block_end(text, a):
    """Индекс за закрывающей скобкой S-выражения, начинающегося в text[a]
    (строки в кавычках учитываются)."""
    depth, i, in_str = 0, a, False
    while True:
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
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1


def top_blocks(text, heads):
    """Верхнеуровневые S-выражения файла платы, начинающиеся с heads."""
    out = []
    for m in re.finditer(r"(?m)^\t\((\w+)", text):
        if ("(" + m.group(1)) in heads:
            a = m.start() + 1
            out.append("\t" + text[a:block_end(text, a)] + "\n")
    return out


def jumper_pads_unnetted(text):
    """Копия текста платы, где у посадочных мест с duplicate_pad_numbers_are_jumpers
    yes цепь снята со второй и следующих площадок каждого номера."""
    cut, parts, pos = 0, [], 0
    for m in re.finditer(r"(?m)^\t\(footprint ", text):
        a = m.start() + 1
        k = block_end(text, a)
        fp = text[a:k]
        if "(duplicate_pad_numbers_are_jumpers yes)" in fp:
            seen, out, p = set(), [], 0
            for pm in re.finditer(r'\(pad "([^"]*)"', fp):
                pa = pm.start()
                pk = block_end(fp, pa)
                pad = fp[pa:pk]
                if pm.group(1) in seen:
                    pad, n = re.subn(r'\s*\(net "[^"]*"\)', "", pad, count=1)
                    cut += n
                seen.add(pm.group(1))
                out.append(fp[p:pa] + pad)
                p = pk
            fp = "".join(out) + fp[p:]
        parts.append(text[pos:a] + fp)
        pos = k
    parts.append(text[pos:])
    return "".join(parts), cut


# Медь, положенная в копию до трассировки (krt_stubs, krt_fans), route.py по
# умолчанию может снять как «малую чужую цепь» и развести заново - и развёл
# цепь GND, которой нет в задании, 397 отрезками (прогон 2026-11-27, сигнальная
# rev 4). Выключатель - KICAD_RIP_PREEXISTING=0 (py_router/route.py:4397-4406).
KRT_ENV = {**os.environ, "KICAD_RIP_PREEXISTING": "0"}


def krt(script, *args):
    r = subprocess.run([str(KRT_PY), "-X", "utf8", str(ROUTER / script), *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=KRT_ENV)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def under_pad(block, net, board, cache, refs):
    """Дорожка или переход ближе зазора к чужой площадке переставленных деталей refs
    (площадка - прямоугольником, у круглой это с запасом по углам)."""
    if not cache:
        cache.append(board)
        cache.append([(p.GetNetname(), {board.GetLayerName(k) for k in (pcbnew.F_Cu, pcbnew.B_Cu) if p.IsOnLayer(k)},
                       *(pcbnew.ToMM(v) for v in (b.GetLeft(), b.GetTop(), b.GetRight(), b.GetBottom())))
                      for f in board.GetFootprints() if f.GetReference() in refs
                      for p in f.Pads() for b in [p.GetBoundingBox()]])
    pts = [tuple(map(float, m)) for m in re.findall(r"\((?:start|mid|end|at) ([-\d.]+) ([-\d.]+)", block)]
    half = float(re.search(r"\((?:width|size) ([\d.]+)", block).group(1)) / 2 + CLEAR - 0.01
    lay = re.search(r'\(layer "([^"]+)"\)', block)
    steps = max(1, int(max(math.dist(pts[0], q) for q in pts) / 0.1))
    way = [(a[0] + (b[0] - a[0]) * i / steps, a[1] + (b[1] - a[1]) * i / steps)
           for a, b in zip(pts, pts[1:] or pts) for i in range(steps + 1)]
    return any(n != net and (lay is None or lay.group(1) in on)
               and any(math.hypot(max(l - x, x - r, 0), max(t - y, y - b, 0)) < half for x, y in way)
               for n, on, l, t, r, b in cache[1])


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    require_candidate()
    cfg = BOARDS[BOARD]
    layers = cfg.get("krt_layers", ["B.Cu"])
    if layers_of(BOARD) == 1 and layers != ["B.Cu"]:
        sys.exit("односторонняя плата: krt_layers - только B.Cu")
    if len(layers) > 1 and not plated(BOARD):
        sys.exit("трассировка на двух слоях - только для металлизированной платы (boards.py, plated)")
    # Местная переразводка (run_board.py --local): заново ведутся только названные
    # цепи, дорожки остальных берутся с прежней платы как есть и не сдвигаются
    local, kept, kept_board = None, [], []
    if (HARDWARE / "LOCAL.json").is_file():
        local = json.loads((HARDWARE / "LOCAL.json").read_text(encoding="utf-8"))
        local, moved = local["цепи"], set(local["детали"])
        old = (HARDWARE / "LOCAL.kicad_pcb").read_text(encoding="utf-8").replace("\r\n", "\n")
        for b in top_blocks(old, ("(segment", "(arc", "(via")):
            net = re.search(r'\(net "([^"]*)"\)', b)
            if not net:
                sys.exit("местная переразводка: у дорожки прежней платы не читается цепь")
            if net.group(1) not in local and net.group(1) not in GROUND:
                kept.append((net.group(1), b))
        # Прежняя дорожка, на которую встала переставленная деталь, - тоже заново
        now = pcbnew.LoadBoard(str(PCB))
        hit = {n for n, b in kept if under_pad(b, n, now, kept_board, moved)}
        if hit:
            print(f"местная переразводка: деталь встала на прежние дорожки, ведутся заново: {', '.join(sorted(hit))}")
            local += sorted(hit)
        kept = [b for n, b in kept if n not in hit]
    print(f"снято прежней меди (дорожки, заливки): {strip_copper(PCB)}")
    board = pcbnew.LoadBoard(str(PCB))
    rects = []
    for d in board.GetDrawings():
        if d.GetClass() == "PCB_TEXT" and d.GetLayer() in (pcbnew.B_Cu, pcbnew.F_Cu):
            t = d.GetEffectiveTextShape().BBox()
            m = TEXT_KEEPOUT_MM
            rects.append((pcbnew.ToMM(t.GetLeft()) - m, pcbnew.ToMM(t.GetTop()) - m,
                          pcbnew.ToMM(t.GetRight()) + m, pcbnew.ToMM(t.GetBottom()) + m,
                          d.GetLayerName()))
    nets = sorted({p.GetNetname() for f in board.GetFootprints() for p in f.Pads()
                   if p.GetNetname() and not p.GetNetname().startswith("unconnected")} - GROUND)
    # Свой порядок цепей (boards.py, "krt_first"; работает с --ordering original):
    # эти цепи - первыми, в заданном порядке, остальные - по алфавиту
    first = [n for n in cfg.get("krt_first", []) if n in nets]
    nets = first + [n for n in nets if n not in first]
    if local is not None:
        if set(local) - set(nets):
            sys.exit(f"местная переразводка: нет таких цепей: {', '.join(sorted(set(local) - set(nets)))}")
        nets = [n for n in nets if n in local]
        print(f"местная переразводка: цепей {len(nets)}; прежних элементов меди оставлено: {len(kept)}")
    stubs = list(kept)
    for ref, num, dx, dy, *lay in cfg.get("krt_stubs", []):
        width = lay[1] if len(lay) > 1 else TRACK
        pad = next(p for f in board.GetFootprints() if f.GetReference() == ref
                   for p in f.Pads() if p.GetNumber() == num)
        if local is not None and pad.GetNetname() not in local:
            continue                        # выход уже есть в прежней меди
        x, y = pcbnew.ToMM(pad.GetPosition().x), pcbnew.ToMM(pad.GetPosition().y)
        stubs.append(f'\t(segment\n\t\t(start {x:.4f} {y:.4f})\n\t\t(end {x + dx:.4f} {y + dy:.4f})\n'
                     f'\t\t(width {width})\n\t\t(layer "{lay[0] if lay else "F.Cu"}")\n'
                     f'\t\t(net "{pad.GetNetname()}")\n\t\t(uuid "{uuid.uuid4()}")\n\t)\n')

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir()
    cur = WORK / "a0.kicad_pcb"
    text, cut = jumper_pads_unnetted(PCB.read_text(encoding="utf-8").replace("\r\n", "\n"))
    for net, lay, pts, *fw in cfg.get("krt_fans", []):
        if local is not None and net not in local and net not in GROUND:
            continue
        for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
            stubs.append(f'\t(segment\n\t\t(start {X0 + xa:.4f} {Y0 + ya:.4f})\n\t\t(end {X0 + xb:.4f} {Y0 + yb:.4f})\n'
                         f'\t\t(width {fw[0] if fw else TRACK})\n\t\t(layer "{lay}")\n'
                         f'\t\t(net "{net}")\n\t\t(uuid "{uuid.uuid4()}")\n\t)\n')
    if stubs:
        text = text.rstrip()[:-1].rstrip() + "\n" + "".join(stubs) + ")\n"
        print(f"выходов из площадок и отрезков веера (krt_stubs, krt_fans): {len(stubs)}")
    cur.write_bytes(text.encode("utf-8"))
    shutil.copy(PCB.with_suffix(".kicad_pro"), cur.with_suffix(".kicad_pro"))
    print(f"площадок-дублей (перемычка внутри детали) без цепи в копии для роутера: {cut}")
    # Свои запреты (boards.py, "route_keepouts"): (x0, y0, x1, y1[, слои]) от
    # левого верхнего угла платы; без слоёв - все слои трассировки.
    extra = [(X0 + k[0], Y0 + k[1], X0 + k[2], Y0 + k[3], *(k[4:] or [" ".join(layers)]))
             for k in cfg.get("route_keepouts", [])]
    # Запреты вокруг выводов (boards.py, "pad_keepouts"): (обозначение, площадка,
    # полуширина, слои) - квадрат вокруг центра площадки, где бы деталь ни стояла.
    for ref, num, half, lay in cfg.get("pad_keepouts", []):
        c = next(p for f in board.GetFootprints() if f.GetReference() == ref
                 for p in f.Pads() if p.GetNumber() == num).GetPosition()
        x, y = pcbnew.ToMM(c.x), pcbnew.ToMM(c.y)
        extra.append((x - half, y - half, x + half, y + half, lay))
    for i, (x0, y0, x1, y1, lay) in enumerate(rects + extra, 1):
        nxt = WORK / f"a{i}.kicad_pcb"
        code, out = krt("add_rule_area.py", cur, nxt, "--name", f"KO_{i}", "--layers", *lay.split(),
                        "--rect", f"{x0:.3f}", f"{y0:.3f}", f"{x1:.3f}", f"{y1:.3f}")
        if code:
            sys.exit(f"add_rule_area.py: код {code}\n{out[-600:]}")
        cur = nxt
    print(f"запретных зон: вокруг медного текста {len(rects)}, своих (boards.py) {len(extra)}")

    routed = WORK / "routed.kicad_pcb"
    routed.unlink(missing_ok=True)      # не принять плату прошлого прогона за новую
    t0 = time.time()
    opts = []
    if "krt_via_cost" in cfg:
        opts += ["--via-cost", cfg["krt_via_cost"]]
    if "krt_via" in cfg:
        opts += ["--via-size", cfg["krt_via"][0], "--via-drill", cfg["krt_via"][1]]
    pw = {}
    for cls, pat in PATTERNS:
        if cls != "GND" and CLASSES[cls] > TRACK and any(fnmatch.fnmatchcase(n, pat) for n in nets):
            pw[pat] = CLASSES[cls]
    if pw:
        opts += ["--power-nets", *pw, "--power-nets-widths", *pw.values()]
    opts += cfg.get("krt_args", [])
    if stubs:
        opts.append("--keep-input-copper")
    print(f"слои {' '.join(layers)}; ключи route.py: {' '.join(map(str, opts)) or 'по умолчанию'}")
    # GND роутер не разводит и не трогает (решение оператора 2026-12-03, сигнальная
    # rev 5): «!/GND» в --nets кладёт цепь в hands-off - её веер не снимается и не
    # перекладывается проходом дочистки (py_router/route.py:8782-8790, #1757;
    # net_queries.split_net_patterns). Попытки 1-3 rev 5: route.py положил до
    # 788,9 мм дорожек и 5 переходов GND. Землю соединяет заливка (add_gnd_zone.py).
    code, out = krt("route.py", cur, routed, "--nets", *nets, *[f"!{g}" for g in sorted(GROUND)],
                    "--layers", *layers,
                    "--track-width", TRACK, "--clearance", CLEAR, "--board-edge-clearance", EDGE,
                    "--no-fix-drc-settings", *opts)
    (WORK / "krt.log").write_text(out, encoding="utf-8")
    took = time.time() - t0
    # Итог - последняя сводка журнала: route.py может печатать её не раз
    # (проходы дочистки), последняя - окончательная
    m = ([None] + list(re.finditer(r"Single-ended:\s+(\d+)/(\d+) routed", out)))[-1]
    if code or not m or not routed.exists():
        sys.exit(f"route.py: код {code}, журнал {WORK / 'krt.log'}")
    vias = re.search(r'JSON_SUMMARY_MIN: .*?"vias": (\d+)', out) or re.search(r"Total vias:\s+(\d+)", out)
    print(f"KiCadRoutingTools: цепей {m.group(1)}/{m.group(2)}, переходов {vias.group(1) if vias else '?'}, "
          f"{took:.1f} с; журнал {WORK / 'krt.log'}")
    if m.group(1) != m.group(2):
        sys.exit("разведены не все цепи")

    tracks = top_blocks(routed.read_text(encoding="utf-8").replace("\r\n", "\n"),
                        ("(segment", "(arc", "(via"))
    base = PCB.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip()
    if not base.endswith(")"):
        sys.exit("конец .kicad_pcb не найден")
    PCB.write_bytes((base[:-1].rstrip() + "\n" + "".join(tracks) + ")\n").encode("utf-8"))
    print(f"в плату перенесено элементов дорожек: {len(tracks)}; медный текст и прочее не тронуты")

    # Срез углов - отдельными процессами (объекты pcbnew «пустеют», route_board.py)
    for _ in range(5):
        r = subprocess.run([sys.executable, str(HERE / "route_board.py"), BOARD, "--chamfer"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        k = re.search(r"срезано углов: (\d+)", r.stdout or "")
        if r.returncode or not k:
            sys.exit(f"--chamfer: ошибка {r.returncode}: {(r.stderr or '')[-300:]}")
        print(f"срезано углов: {k.group(1)}")
        if k.group(1) == "0":
            break
    # Острые Т-узлы (ответвление к сквозной линии под 45°) - отдельно,
    # route_board.py --tees (copper_angles.py, 2026-11-27: ENC1_A)
    r = subprocess.run([sys.executable, str(HERE / "route_board.py"), BOARD, "--tees"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    k = re.search(r"острых Т-узлов исправлено: (\d+)", r.stdout or "")
    if r.returncode or not k:
        sys.exit(f"--tees: ошибка {r.returncode}: {(r.stderr or '')[-300:]}")
    print(f"острых Т-узлов исправлено: {k.group(1)}")
    raw = PCB.read_bytes()
    if b"\r\n" in raw:
        PCB.write_bytes(raw.replace(b"\r\n", b"\n"))
        print("переводы строк CRLF -> LF")


if __name__ == "__main__":
    main()

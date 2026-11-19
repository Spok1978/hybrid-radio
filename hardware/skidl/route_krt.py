"""Автотрассировка односторонней платы KiCadRoutingTools (только B.Cu).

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
"""

import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pcbnew

BOARD = sys.argv[1] if len(sys.argv) > 1 else "presets"
HERE = Path(__file__).resolve().parent
KICAD = HERE.parent / "kicad"
PCB = KICAD / BOARD / f"{BOARD}.kicad_pcb"
WORK = KICAD / BOARD / "route"
KRT = Path(r"C:\Users\telen\tools\KiCadRoutingTools")
KRT_PY = KRT / ".venv" / "Scripts" / "python.exe"
ROUTER = KRT / "app" / "plugins" / "py_router"

sys.path.insert(0, str(HERE))
from boards import BOARDS, layers_of  # noqa: E402
from route_board import strip_copper  # noqa: E402

TRACK, CLEAR, EDGE = 0.6, 0.4, 1.0      # правила кода (make_boards.py, база §6.1)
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


def krt(script, *args):
    r = subprocess.run([str(KRT_PY), "-X", "utf8", str(ROUTER / script), *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if layers_of(BOARD) != 1:
        sys.exit("route_krt.py - только для односторонней платы (B.Cu)")
    print(f"снято прежней меди (дорожки, заливки): {strip_copper(PCB)}")
    board = pcbnew.LoadBoard(str(PCB))
    rects = []
    for d in board.GetDrawings():
        if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.B_Cu:
            t = d.GetEffectiveTextShape().BBox()
            m = TEXT_KEEPOUT_MM
            rects.append((pcbnew.ToMM(t.GetLeft()) - m, pcbnew.ToMM(t.GetTop()) - m,
                          pcbnew.ToMM(t.GetRight()) + m, pcbnew.ToMM(t.GetBottom()) + m))
    nets = sorted({p.GetNetname() for f in board.GetFootprints() for p in f.Pads()
                   if p.GetNetname() and not p.GetNetname().startswith("unconnected")} - GROUND)

    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir()
    cur = WORK / "a0.kicad_pcb"
    text, cut = jumper_pads_unnetted(PCB.read_text(encoding="utf-8").replace("\r\n", "\n"))
    cur.write_bytes(text.encode("utf-8"))
    shutil.copy(PCB.with_suffix(".kicad_pro"), cur.with_suffix(".kicad_pro"))
    print(f"площадок-дублей (перемычка внутри детали) без цепи в копии для роутера: {cut}")
    extra = [(X0 + a, Y0 + b, X0 + c, Y0 + d) for a, b, c, d in BOARDS[BOARD].get("route_keepouts", [])]
    for i, (x0, y0, x1, y1) in enumerate(rects + extra, 1):
        nxt = WORK / f"a{i}.kicad_pcb"
        code, out = krt("add_rule_area.py", cur, nxt, "--name", f"KO_{i}", "--layers", "B.Cu",
                        "--rect", f"{x0:.3f}", f"{y0:.3f}", f"{x1:.3f}", f"{y1:.3f}")
        if code:
            sys.exit(f"add_rule_area.py: код {code}\n{out[-600:]}")
        cur = nxt
    print(f"запретных зон: вокруг медного текста {len(rects)}, своих (boards.py) {len(extra)}")

    routed = WORK / "routed.kicad_pcb"
    t0 = time.time()
    code, out = krt("route.py", cur, routed, "--nets", *nets, "--layers", "B.Cu",
                    "--track-width", TRACK, "--clearance", CLEAR, "--board-edge-clearance", EDGE,
                    "--no-fix-drc-settings")
    (WORK / "krt.log").write_text(out, encoding="utf-8")
    took = time.time() - t0
    m = re.search(r"Single-ended:\s+(\d+)/(\d+) routed", out)
    if code or not m or not routed.exists():
        sys.exit(f"route.py: код {code}, журнал {WORK / 'krt.log'}")
    vias = re.search(r"Total vias:\s+(\d+)", out)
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
        if not k:
            sys.exit(f"--chamfer: ошибка {r.returncode}: {(r.stderr or '')[-300:]}")
        print(f"срезано углов: {k.group(1)}")
        if k.group(1) == "0":
            break
    raw = PCB.read_bytes()
    if b"\r\n" in raw:
        PCB.write_bytes(raw.replace(b"\r\n", b"\n"))
        print("переводы строк CRLF -> LF")


if __name__ == "__main__":
    main()

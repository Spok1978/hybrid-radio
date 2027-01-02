"""Перестановка деталей, мешающих разводке, - сама, в копиях проекта.

    PY hardware/skidl/auto_place.py power
    PY hardware/skidl/auto_place.py signal --parallel 2 --max-routes 12 --max-minutes 60
    PY hardware/skidl/auto_place.py signal --goal vias          # плата разводится, нужно меньше переходов

PY - любой Python 3.11+. Ключи:
    --goal pass|vias     pass - до первой платы, у которой все проверки прошли;
                         vias - дальше уменьшать число сигнальных переходов
    --start <файл.json>  начать с такой перестановки ({"fixed": {...}})
    --only R18,C25       двигать только эти детали
    --local /A,/B        вести заново только эти цепи, остальные - как на рабочей плате
    --max-routes N       всего трассировок, вместе с исходной (12)
    --max-minutes N      предел времени, новые трассировки после него не начинаются (60)
    --route-minutes N    предел на один вариант (6): на плохой расстановке
                         трассировщик ищет путь в разы дольше, ждать его незачем
    --parallel N         трассировок одновременно (3)
    --work, --skill      как у run_board.py

Рабочая плата не меняется: каждый вариант - отдельный прогон run_board.py --moves
в своей папке (расстановка place_parts.py, трассировка, заливка, пять проверок).
Лучший вариант переносится обычной командой run_board.py <плата> --apply <папка>
после согласия владельца.

Порядок работы:
1. Развести как есть. Где не соединилось или DRC красный - место беды.
2. Кто мешает: свободные детали на пути неразведённой связи, детали самой этой
   цепи, детали цепей, чьи дорожки проходят у места беды, и детали, стоящие далеко
   от своих выводов: их длинные дорожки режут заливку земли на куски.
3. Для каждой такой детали - варианты: повернуть, поменять местами с такой же,
   сдвинуть ровно на 1-3 прохода (n дорожек + n+1 зазор), переставить дальше,
   туда, где связи короче и реже пересекаются. Место обязано быть законным
   (legal()). Дешёвая оценка - пересечения и длина прямых связей - только
   выбирает, что разводить первым; решает настоящая трассировка.
4. Вариант лучше прежнего - он становится основой, и поиск идёт от него. Хуже -
   отброшен и второй раз не пробуется. Одиночные перестановки не помогли -
   пробуются пары. Если явно не на месте сразу несколько деталей, первым идёт
   вариант «вместе»: по одной их возврат результат не улучшает (signal, 2027-01-02).

Без разрешения владельца не двигаются (why_pinned): разъёмы, кнопки, крепёж,
подстроечники, контрольные точки, детали с подписью на плате, детали, к которым
привязаны заранее заданные дорожки и запреты (krt_fans, krt_stubs,
route_keepouts), и перечисленные в ключе "pinned" платы (boards.py). Размер
платы и число слоёв не меняются.

Скрипт знает только записанные правила: зазоры, края, расстояние развязки,
"max_dist" платы. Остальное (тепло, помехи, удобство ремонта) смотрит
независимое ревью расстановки - один раз, по лучшему варианту.

Выход: 0 - найдена плата, у которой все проверки прошли; 1 - не найдена (что
мешает и что спросить у владельца - в result.md); 2 - неверный вызов.
"""

import argparse
import itertools
import json
import math
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_board as rb  # noqa: E402
from boards import BOARDS  # noqa: E402
from make_boards import rules_of  # noqa: E402

X0 = Y0 = 50.0              # левый верхний угол контура (make_board.py)
GROUND = "/GND"             # землю соединяет заливка, а не дорожки
GAP = 1.5                   # между габаритами деталей, база §6.3
EDGE, CORNER = 1.0, 9.0     # край платы; угол с отверстием M3 (place_parts.py)
DECOUPLE = 5.0              # развязка не дальше от вывода питания, мм
NEAR = 3.0                  # чужая дорожка ближе - участник беды, мм
NOWHERE = (-999.0, -999.0)  # у замечания нет координат, известна только цепь
FIXED_KINDS = {"J": "разъём", "SW": "кнопка", "H": "крепёж", "RV": "подстроечник", "TP": "контрольная точка"}

# Питон KiCad: габариты, площадки, надписи и дорожки платы, мм от угла листа
DUMP = r'''
import json, sys, pcbnew
b = pcbnew.LoadBoard(sys.argv[1]); mm = pcbnew.ToMM
def box(r): return [mm(r.GetLeft()), mm(r.GetTop()), mm(r.GetRight()), mm(r.GetBottom())]
parts = {}
for f in b.GetFootprints():
    c = f.GetCourtyard(f.GetLayer())
    p = f.GetPosition()
    parts[f.GetReference()] = {"fp": f.GetFPIDAsString(), "value": f.GetValue(), "x": mm(p.x), "y": mm(p.y),
        "rot": f.GetOrientationDegrees() % 360, "flip": f.IsFlipped(),
        "box": box(c.BBox()) if c.OutlineCount() else box(f.GetBoundingBox(False)),
        "pads": [[q.GetNumber(), q.GetNetname(), mm(q.GetPosition().x), mm(q.GetPosition().y),
                  max(mm(q.GetSize().x), mm(q.GetSize().y)) / 2] for q in f.Pads()]}
texts = [[d.GetText(), *box(d.GetBoundingBox())] for d in b.GetDrawings()
         if d.GetClass() == "PCB_TEXT" and d.GetLayer() == pcbnew.F_SilkS]
tracks = [[t.GetNetname(), mm(t.GetStart().x), mm(t.GetStart().y), mm(t.GetEnd().x), mm(t.GetEnd().y)]
          for t in b.GetTracks()]
json.dump({"parts": parts, "texts": texts, "tracks": tracks, "edge": box(b.GetBoardEdgesBoundingBox())},
          open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
'''


# ---------- геометрия ----------

def turn(x, y, rot):
    """Поворот KiCad против часовой при оси Y вниз (place_parts.rotate)."""
    return {0: (x, y), 90: (y, -x), 180: (-x, -y), 270: (-y, x)}[int(round(rot)) % 360]


def seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = dx * dx + dy * dy
    t = 0 if n == 0 else max(0, min(1, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def cross(a, b, c, d):
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def inside(a, b, box):
    """Сколько мм отрезка a-b лежит внутри рамки."""
    t0, t1 = 0.0, 1.0
    for p, d, lo, hi in ((a[0], b[0] - a[0], box[0], box[2]), (a[1], b[1] - a[1], box[1], box[3])):
        if abs(d) < 1e-9:
            if not lo < p < hi:
                return 0.0
            continue
        u, v = sorted(((lo - p) / d, (hi - p) / d))
        t0, t1 = max(t0, u), min(t1, v)
    return max(0.0, t1 - t0) * math.dist(a, b)


def gap(a, b):
    """Расстояние между рамками; перекрытие - отрицательное."""
    dx, dy = max(a[0] - b[2], b[0] - a[2]), max(a[1] - b[3], b[1] - a[3])
    return math.hypot(dx, dy) if dx > 0 and dy > 0 else max(dx, dy)


def tree(points):
    """Связи цепи кратчайшим деревом по площадкам: [(a, b)]."""
    left, out = list(points[1:]), []
    near = {i: (math.dist(points[0], p), points[0]) for i, p in enumerate(left)}
    while near:
        i = min(near, key=lambda k: near[k][0])
        _d, a = near.pop(i)
        out.append((a, left[i]))
        for k in near:
            d = math.dist(left[i], left[k])
            if d < near[k][0]:
                near[k] = (d, left[i])
    return out


class Layout:
    """Расстановка: детали с габаритом и площадками, готовые к примерке."""

    def __init__(self, dump, board):
        self.board, self.cfg, self.parts = board, BOARDS[board], dump["parts"]
        self.texts, self.edge, self.tracks = dump["texts"], dump["edge"], dump["tracks"]
        for p in self.parts.values():       # смещения от начала посадочного места при повороте 0
            back = -p["rot"]
            l, t, r, b = p["box"]
            pts = [turn(x - p["x"], y - p["y"], back) for x in (l, r) for y in (t, b)]
            p["box0"] = (min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts))
            p["pads0"] = [(n, net, *turn(x - p["x"], y - p["y"], back), r_) for n, net, x, y, r_ in p["pads"]]
        self.pose = {ref: (p["x"], p["y"], p["rot"]) for ref, p in self.parts.items()}
        self.boxes = {ref: self.box(ref) for ref in self.parts}
        self.pinned = {ref: why for ref in self.parts if (why := self.why_pinned(ref))}
        self.free = sorted(set(self.parts) - set(self.pinned))
        self.power = self.decoupling()

    def box(self, ref, pose=None):
        x, y, rot = pose or self.pose[ref]
        l, t, r, b = self.parts[ref]["box0"]
        pts = [turn(u, v, rot) for u in (l, r) for v in (t, b)]
        return (x + min(q[0] for q in pts), y + min(q[1] for q in pts), x + max(q[0] for q in pts), y + max(q[1] for q in pts))

    def pads(self, ref, pose=None):
        x, y, rot = pose or self.pose[ref]
        for n, net, u, v, r in self.parts[ref]["pads0"]:
            a, b = turn(u, v, rot)
            yield n, net, x + a, y + b, r

    def why_pinned(self, ref):
        p = self.parts[ref]
        kind = re.match(r"[A-Z]+", ref)
        if kind and kind.group() in FIXED_KINDS:
            return FIXED_KINDS[kind.group()]
        if ref in self.cfg.get("pinned", ()):
            return "pinned в boards.py"
        if ref not in self.cfg["fixed"]:
            return "нет места в fixed"
        if isinstance(self.cfg["fixed"][ref][0], str):
            return "прижата к краю платы"
        if p["flip"] or p["rot"] % 90:
            return "на нижней стороне или под углом"
        if any(s[0] == ref for s in self.cfg.get("krt_stubs", ())):
            return "заданы выходы krt_stubs"
        box = self.box(ref)
        for net, _lay, pts, *_w in self.cfg.get("krt_fans", ()):
            pts = [(X0 + a, Y0 + b) for a, b in pts]
            for _n, pad_net, x, y, r in self.pads(ref):
                if pad_net == net and any(seg_dist((x, y), a, b) < r for a, b in zip(pts, pts[1:])):
                    return "к ней ведёт заданная дорожка krt_fans"
        for k in self.cfg.get("route_keepouts", ()):
            if gap(box, (X0 + k[0], Y0 + k[1], X0 + k[2], Y0 + k[3])) < 0:
                return "на ней запрет route_keepouts"
        # Подпись принадлежит ближайшей детали; если рядом разъём, кнопка или
        # контрольная точка - то ей (подписи контактов стоят между деталями)
        for text, *tb in self.texts:
            if gap(box, tb) < 0.8 and not text.startswith("IP-Radio"):
                near = {o: gap(b, tb) for o, b in self.boxes.items() if o != ref}
                if not any(d < 5 and re.match(r"(J|SW|TP|RV)\d", o) for o, d in near.items()) \
                        and all(d >= gap(box, tb) for d in near.values()):
                    return f"подпись на плате «{text}»"
        return ""

    def decoupling(self):
        """{конденсатор: (цепь питания, деталь, предел мм)} - развязка у микросхем."""
        out = {}
        for ref in self.free:
            nets = {n for _p, n, *_ in self.pads(ref)}
            if not ref.startswith("C") or GROUND not in nets or len(nets) != 2:
                continue
            net = (nets - {GROUND}).pop()
            found = [(self.reach(ref, o, net), o) for o in self.parts if o.startswith("U")
                     and any(n == net for _p, n, *_ in self.pads(o))]
            if found and min(found)[0] <= 2 * DECOUPLE:
                d, o = min(found)
                out[ref] = (net, o, max(DECOUPLE, d))
        return out

    def reach(self, a, b, net, pose=None, pose_b=None):
        """Зазор между ближайшими площадками двух деталей на одной цепи."""
        return min(max(0.0, math.hypot(x - u, y - v) - r - s) for _n, m, x, y, r in self.pads(a, pose) if m == net
                   for _k, w, u, v, s in self.pads(b, pose_b) if w == net)

    def legal(self, moves):
        """Место законно: зазоры, край, углы с отверстиями, подписи, развязка, max_dist."""
        new = {ref: self.box(ref, pose) for ref, pose in moves.items()}
        e = self.edge
        corners = [(x, y, x + CORNER, y + CORNER) for x in (e[0], e[2] - CORNER) for y in (e[1], e[3] - CORNER)]
        for ref, box in new.items():
            if box[0] < e[0] + EDGE or box[1] < e[1] + EDGE or box[2] > e[2] - EDGE or box[3] > e[3] - EDGE:
                return False
            if any(gap(box, c) < 0 for c in corners):
                return False
            for o, ob in self.boxes.items():
                if o == ref or (o in new and o < ref):
                    continue
                d = gap(box, new.get(o, ob))
                # Пара, которая уже стояла теснее, не должна стать ещё теснее
                if d < GAP - 1e-6 and (o in new or d < self.was_gap(ref, o) - 1e-6):
                    return False
            # Подпись под габаритом не прячем; какая уже задета сейчас - не хуже, чем есть
            if any(gap(box, tb) < min(0.0, gap(self.boxes[ref], tb)) - 1e-6
                   for text, *tb in self.texts if not text.startswith("IP-Radio")):
                return False
            if ref in self.power:
                net, ic, limit = self.power[ref]
                if self.reach(ref, ic, net, moves[ref], moves.get(ic)) > limit + 1e-6:
                    return False
        # Развязка не отстаёт и тогда, когда едет сама микросхема
        for c, (net, ic, limit) in self.power.items():
            if ic in moves and c not in moves and self.reach(c, ic, net, None, moves[ic]) > limit + 1e-6:
                return False
        for a, pa, b, pb, limit in self.cfg.get("max_dist", ()):
            if a in moves or b in moves:
                p = next((x, y) for n, _m, x, y, _r in self.pads(a, moves.get(a)) if n == pa)
                q = next((x, y) for n, _m, x, y, _r in self.pads(b, moves.get(b)) if n == pb)
                if math.dist(p, q) > limit:
                    return False
        return True

    def was_gap(self, a, b):
        if not hasattr(self, "_gaps"):
            self._gaps = {}
        k = (a, b) if a < b else (b, a)
        if k not in self._gaps:
            # Рамки фигурных габаритов могут уже пересекаться: новое место такое пересечение не наследует
            self._gaps[k] = max(0.0, gap(self.boxes[a], self.boxes[b]))
        return self._gaps[k]

    # ---------- дешёвая оценка: прямые связи ----------

    def links(self, moves, nets):
        """Прямые связи цепей nets, если детали moves стоят на новых местах."""
        out = {}
        for net in nets:
            pts = [q for ref, q in self.net_pads.get(net, ()) if ref not in moves]
            pts += [(x, y) for ref, pose in moves.items() for _n, m, x, y, _r in self.pads(ref, pose) if m == net]
            if len(pts) > 1:
                out[net] = tree(pts)
        return out

    def prepare(self):
        self.net_pads, self.base = {}, {}
        for ref in self.parts:
            for _n, net, x, y, _r in self.pads(ref):
                if net and net != GROUND and not net.startswith("unconnected"):
                    self.net_pads.setdefault(net, []).append((ref, (x, y)))
        self.now = self.links({}, list(self.net_pads))

    def stretch(self, ref):
        """На сколько мм короче были бы связи детали, стой она посреди своих цепей."""
        if not hasattr(self, "now"):
            self.prepare()
        nets = {n for _p, n, *_ in self.pads(ref) if n in self.net_pads}
        ends = [q for n in nets for r, q in self.net_pads[n] if r != ref]
        if not ends:
            return 0.0
        x, y = (sorted(q[i] for q in ends)[len(ends) // 2] for i in (0, 1))

        def length(links):
            return sum(math.dist(*s) for e in links.values() for s in e)
        return max(0.0, length({n: self.now.get(n, []) for n in nets}) - length(self.links({ref: (x, y, self.pose[ref][2])}, nets)))

    def grade(self, nets, links):
        """Пересечения связей nets между собой и с остальными и их длина."""
        mine = [(n, s) for n in nets for s in links.get(n, ())]
        other = [s for n, e in self.now.items() if n not in nets for s in e]
        x = 0
        for _n, (a, b) in mine:
            l, r, t, d = min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])
            x += sum(cross(a, b, c, e) for c, e in other
                     if not (c[0] < l and e[0] < l or c[0] > r and e[0] > r or c[1] < t and e[1] < t or c[1] > d and e[1] > d))
        x += sum(cross(*s, *o) for (n, s), (m, o) in itertools.combinations(mine, 2) if n != m)
        return 5 * x + 0.2 * sum(math.dist(*s) for _n, s in mine)

    def cost(self, moves, troubles):
        """Чем меньше, тем вероятнее поможет: пересечения, длина связей, габариты на пути беды."""
        if not hasattr(self, "now"):
            self.prepare()
        nets = tuple(sorted({n for r in moves for _p, n, *_ in self.pads(r) if n in self.net_pads}))
        if nets not in self.base:
            self.base[nets] = self.grade(nets, self.now)
        blocked = sum(inside(t["a"], t["b"], self.box(r, pose)) - inside(t["a"], t["b"], self.boxes[r])
                      for t in troubles for r, pose in moves.items())
        dist = sum(math.dist(pose[:2], self.pose[r][:2]) for r, pose in moves.items())
        return self.grade(nets, self.links(moves, nets)) - self.base[nets] + blocked + 0.05 * dist


# ---------- где беда и кто мешает ----------

def dump(pcb, work, name):
    out = work / f"{name}.json"
    code, text = rb.run([rb.KPY, "-X", "utf8", "-c", DUMP, pcb, out], work / "logs" / f"{name}.log", rb.READ_TIMEOUT)
    if code or not out.is_file():
        raise RuntimeError(f"плата {pcb} не читается: {text[-300:]}")
    return json.loads(out.read_text(encoding="utf-8"))


def measure(board, run, layout_only=False):
    """Итог прогона run_board.py --moves. -> {"ok", "open", "red", "vias", "troubles", ...}"""
    state = json.loads((run / "state.json").read_text(encoding="utf-8"))
    d = run / "hardware" / "kicad" / board
    steps = {s["шаг"]: s["код"] for s in state["шаги"]}
    out = {"итог": state["итог"], "ok": state["итог"] == rb.PASSED, "open": 0, "red": 0, "vias": None, "troubles": []}
    router = next((n for n in ("krt", "freerouting") if n in steps), None)
    pcb, drc = d / f"{board}.kicad_pcb", run / "drc.json"
    if steps.get("place") or router is None:
        out.update(open=10 ** 6)                # до трассировки не дошло
        return out
    if steps[router]:
        # Трассировщик развёл не всё: где не соединилось - DRC по его плате
        pcb, drc = d / "route" / "routed.kicad_pcb", run / "drc_open.json"
        log = d / "route" / "krt.log"
        text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
        m = re.findall(r"JSON_SUMMARY_MIN: (\{.*\})", text)
        if not pcb.is_file() or not m:
            out.update(open=10 ** 6)
            return out
        s = json.loads(m[-1])
        out["open"] = max(1, s.get("failed") or 0, (s.get("pad_pairs_open") or {}).get("count") or 0)
        out["vias"] = s.get("vias")
        pcb.with_suffix(".kicad_pro").write_bytes((d / f"{board}.kicad_pro").read_bytes())
        rb.run([rb.KCLI, "pcb", "drc", "--severity-all", "--format", "json", "-o", drc, pcb],
               run / "logs" / "drc_open.log", rb.CHECK_TIMEOUT)
    else:
        bad_steps = [n for n, c in steps.items() if c]
        res = state["проверки"]
        out["vias"] = (state.get("медь") or {}).get("стало", {}).get("переходов сигнальных")
        out["red"] = len(bad_steps) + sum(1 for n in rb.CHECKS if res.get(n) != 0 and n != "drc") \
            if res else len(rb.CHECKS) + len(bad_steps)
        if res.get("drc"):
            log = (run / "logs" / "check_drc.log").read_text(encoding="utf-8")
            # Одно нарушение одной цепи - один раз, сколько бы отрезков в нём ни было
            kinds = {(k, *re.findall(r"\[[^\]]+\]|of \w+", rest)[:2]) if k == "track_width" else (k, rest)
                     for k, rest in re.findall(r"(?m)^\s+- \w+: (\w+): (.*)", log)}
            out["red"] += max(1, len(kinds))
    place = (run / "logs" / "step_place.log")
    m = re.search(r"обозначениям нет места: (.*)", place.read_text(encoding="utf-8")) if place.is_file() else None
    out["без обозначений"] = [] if not m or m.group(1) == "нет" else m.group(1).split()
    if drc.is_file():
        out["troubles"] = troubles(json.loads(drc.read_text(encoding="utf-8")), routed=not steps[router])
    if not steps[router]:
        out["troubles"] += other_troubles(run, state["проверки"])
    return out


def other_troubles(run, res):
    """Беды, о которых DRC не знает: острые углы меди и замечания layout_review."""
    out = []
    if res.get("copper_angles"):
        text = (run / "logs" / "check_copper_angles.log").read_text(encoding="utf-8")
        for deg, net, x, y in re.findall(r"(?m)^\s+([\d.]+)°\s+(\S+)\s+\S+\s+\(([\d.]+); ([\d.]+)\)", text):
            if float(deg) < 89:
                out.append({"вид": "острый угол", "цепи": [net], "a": (float(x), float(y)), "b": (float(x), float(y)),
                            "текст": f"{deg}° {net} ({float(x) - X0:.1f}; {float(y) - Y0:.1f})"})
    if res.get("board_report"):
        text = (run / "logs" / "check_board_report.log").read_text(encoding="utf-8")
        for net, x, y, line in ((m[2], float(m[3]), float(m[4]), m[1]) for m in re.finditer(
                r"(?m)^\s+(СУЖЕНИЕ ДЛИННЕЕ [\d.]+ мм: (\S+) .*\(([\d.]+); ([\d.]+)\))", text)):
            out.append({"вид": "сужение", "цепи": [net], "a": (x, y), "b": (x, y), "текст": line})
    if res.get("layout_review"):
        text = (run / "logs" / "check_layout_review.log").read_text(encoding="utf-8")
        for line in re.findall(r"(?m)^\s+([PR]\d .*)", text.partition("== FAIL")[2]):
            out.append({"вид": "layout_review", "цепи": re.findall(r"/\S+", line), "a": NOWHERE, "b": NOWHERE, "текст": line})
    return out


def troubles(report, routed):
    """Места беды: неразведённые связи, а на разведённой плате - и нарушения."""
    out = []
    for section in ("unconnected_items", "violations") if routed else ("unconnected_items",):
        for v in report.get(section, []):
            pts = [(i["pos"]["x"], i["pos"]["y"]) for i in v["items"] if "pos" in i]
            nets = re.findall(r"\[([^\]]+)\]", " ".join(i["description"] for i in v["items"]))
            if v["type"] == "starved_thermal":      # первый элемент - угол заливки, место - площадка
                pts = pts[1:]
            if not pts or (not routed and GROUND in nets):
                continue                            # землю до заливки не считаем
            out.append({"вид": v["type"], "цепи": sorted(set(nets)), "a": pts[0], "b": pts[-1],
                        "текст": " - ".join(i["description"] for i in v["items"][-2:])})
    return out


def suspects(lay, found):
    """Свободные детали, причастные к беде: {обозначение: вес}."""
    score = {}

    def add(ref, w):
        if ref in lay.free:
            score[ref] = score.get(ref, 0) + w
    on_net = {}
    for ref in lay.parts:
        for _p, net, *_ in lay.pads(ref):
            on_net.setdefault(net, set()).add(ref)
    for t in found:
        for ref in lay.free:                                    # стоит на прямой линии связи
            if inside(t["a"], t["b"], lay.box(ref)) > 0:
                add(ref, 3)
        for net in t["цепи"]:
            if net != GROUND:
                for ref in on_net.get(net, ()):                 # деталь самой цепи
                    add(ref, 2)
        walls = {}
        for net, x1, y1, x2, y2 in lay.tracks:                  # чьи дорожки запирают место
            if net in t["цепи"] or net == GROUND:
                continue
            d = min(seg_dist(t["a"], (x1, y1), (x2, y2)), seg_dist(t["b"], (x1, y1), (x2, y2)))
            if d < NEAR or cross(t["a"], t["b"], (x1, y1), (x2, y2)):
                walls[net] = min(d, walls.get(net, 99))
        for net, d in walls.items():
            for ref in on_net.get(net, ()):
                add(ref, 1 + 1 / (1 + d))
        for ref in lay.free:                                    # рядом с концами связи
            if min(seg_dist(q, (b := lay.box(ref))[:2], b[2:]) for q in (t["a"], t["b"])) < 2 * NEAR:
                add(ref, 1)
    for ref in lay.free:                                        # далеко от своих выводов
        add(ref, lay.stretch(ref) / 10)
    return dict(sorted(score.items(), key=lambda kv: -kv[1]))


# ---------- варианты ----------

def variants(lay, refs, found, done):
    """Законные перестановки подозреваемых: [(оценка, вид, {ref: место})], лучшие первыми,
    от каждой детали - по одной каждого вида."""
    r = rules_of(lay.board)
    track, clear = r["classes"]["Default"], r["clearance"]
    passes = [n * track + (n + 1) * clear for n in (1, 2, 3)]
    best = {}

    def offer(kind, moves):
        key = frozenset((k, *v) for k, v in moves.items())
        if key in done or not lay.legal(moves):
            return
        c = lay.cost(moves, found)
        who = (kind, *sorted(moves))
        if who not in best or c < best[who][0]:
            best[who] = (c, kind, moves)

    def centred(ref, cx, cy, rot):
        """Место начала, чтобы середина габарита встала в (cx, cy)."""
        l, t, rr, b = lay.box(ref, (0.0, 0.0, rot))
        return (round(cx - (l + rr) / 2, 2), round(cy - (t + b) / 2, 2), rot)

    for ref in refs:
        x, y, rot = lay.pose[ref]
        l, t, rr, b = lay.box(ref)
        cx, cy = (l + rr) / 2, (t + b) / 2
        for d in (180, 90, 270):
            offer("поворот", {ref: centred(ref, cx, cy, (rot + d) % 360)})
        for o in lay.free:
            if o != ref and lay.parts[o]["fp"] == lay.parts[ref]["fp"]:
                u, v, w = lay.pose[o]
                offer("обмен", {ref: (u, v, w), o: (x, y, rot)})
        for s in passes:
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                offer("сдвиг", {ref: (round(x + dx * s, 2), round(y + dy * s, 2), rot)})
        e = lay.edge
        for i in range(int((e[2] - e[0]) / 2)):
            for j in range(int((e[3] - e[1]) / 2)):
                px, py = e[0] + 2 * i, e[1] + 2 * j
                if max(abs(px - cx), abs(py - cy)) <= max(passes):
                    continue
                for d in (0, 90, 180, 270):
                    offer("переезд", {ref: centred(ref, px, py, d)})
    return sorted(best.values(), key=lambda t_: t_[0])


def grade(m):
    """Меньше - лучше; сначала соединённость, потом проверки, потом переходы."""
    return (m["open"], m["red"] + len(m.get("без обозначений", [])), m["vias"] if m["vias"] is not None else 10 ** 6)


# ---------- поиск ----------

def search(a):
    board, work = a.board, Path(a.work) if a.work else \
        Path(tempfile.gettempdir()) / "board-place" / f"{a.board}-{time.strftime('%Y%m%d-%H%M%S')}"
    if work.exists() and (not work.is_dir() or any(work.iterdir())):
        print(f"папка не пуста или это файл: {work}")
        return 2
    (work / "logs").mkdir(parents=True, exist_ok=True)
    start = json.loads(Path(a.start).read_text(encoding="utf-8")) if a.start else {"fixed": {}}
    base = dict(start["fixed"])
    own = rb.HERE / "moves" / f"{board}.json"           # прежняя перестановка платы остаётся основой
    if own.is_file():
        prev = json.loads(own.read_text(encoding="utf-8"))
        base = {**prev["fixed"], **base}
        start = {**prev, **start}
    extra = {"pad_keepouts": start["pad_keepouts"]} if start.get("pad_keepouts") else {}
    t0, log, done = time.time(), [], set()

    def route(job):
        n, kind, fixed, text = job
        run = work / f"run{n:02d}"
        args = [sys.executable, "-B", "-X", "utf8", rb.HERE / "run_board.py", board, "--work", run, "--skill", a.skill,
                "--router", a.router]
        if a.local:
            args += ["--local", a.local]
        if fixed:
            mv = work / f"moves{n:02d}.json"
            mv.write_text(json.dumps({"fixed": fixed, **extra}, ensure_ascii=False, indent=1), encoding="utf-8")
            args += ["--moves", mv]
        t = time.time()
        code, _out = rb.run(args, work / "logs" / f"run{n:02d}.log", a.route_minutes * 60)
        if not (run / "state.json").is_file():
            tail = (work / "logs" / f"run{n:02d}.log").read_text(encoding="utf-8")[-400:]
            raise RuntimeError(f"run_board.py не начал работу: {tail}")
        m = measure(board, run)
        if code == 124:
            m.update(open=10 ** 6, ok=False, итог=f"не успел за {a.route_minutes:g} мин")
        m.update(n=n, вид=kind, что=text, fixed=fixed, папка=str(run), секунд=round(time.time() - t))
        return m

    def tell(m, verdict):
        log.append({**m, "решение": verdict})
        (work / "result.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{m['n']:3}  {m['вид']:8} {m['что'][:60]:60} не соединено {m['open'] if m['open'] < 10 ** 6 else '?'}, красного {m['red']}, "
              f"переходов {m['vias']}, {m['секунд']} с: {verdict}", flush=True)

    def done_enough(m):
        return m["ok"] and (a.goal == "pass" or not m["vias"])

    best = route((0, "исходная", base, "как есть"))
    tell(best, "основа")
    routes, lay, queue = 1, None, []
    why = ""
    while not done_enough(best):
        if lay is None:
            d = Path(best["папка"]) / "hardware" / "kicad" / board
            part = d / f"{board}.kicad_pcb"
            lay = Layout(dump(part, work, f"place{best['n']:02d}"), board)
            if best["open"] and (d / "route" / "routed.kicad_pcb").is_file():
                lay.tracks = dump(d / "route" / "routed.kicad_pcb", work, f"copper{best['n']:02d}")["tracks"]
            found = best["troubles"]
            if best["ok"]:                      # цель vias: беда - сами переходы
                found = [{"вид": "переход", "цепи": [n], "a": (x1, y1), "b": (x2, y2), "текст": f"переход {n}"}
                         for n, x1, y1, x2, y2 in lay.tracks if (x1, y1) == (x2, y2) and n != GROUND]
            who = suspects(lay, found)
            only = [r for r in a.only.split(",") if r]
            if set(only) - set(lay.free):
                print(f"--only: закреплены или нет таких деталей: {', '.join(sorted(set(only) - set(lay.free)))}")
                return 2
            refs = [r for r in who if r in only] + [r for r in only if r not in who] if only else list(who)[:a.suspects]
            singles = variants(lay, refs, found, done)
            pairs = [(x[0] + y[0], "пара", {**x[2], **y[2]}) for x, y in itertools.combinations(singles[:12], 2)
                     if not x[2].keys() & y[2].keys()]
            together = {}                       # несколько деталей не на месте: по одной их возврат не виден
            for c, _kind, mv in singles:
                if c < min(-60.0, singles[0][0] / 2) and not mv.keys() & together.keys() and lay.legal({**together, **mv}):
                    together.update(mv)
            queue = [(0, "вместе", together)] if len(together) > 1 and \
                frozenset((k, *v) for k, v in together.items()) not in done else []
            queue += singles[:a.per_step] + sorted((p for p in pairs if lay.legal(p[2])), key=lambda p: p[0])[:a.per_step]
            print(f"     мест беды {len(found)}; подозреваемые: {' '.join(refs) or 'нет'}; вариантов {len(queue)}", flush=True)
        if not queue:
            why = "подходящих законных перестановок больше нет"
            break
        if routes >= a.max_routes or time.time() - t0 > a.max_minutes * 60:
            why = f"исчерпан предел: трассировок {routes}, {(time.time() - t0) / 60:.0f} мин"
            break
        batch, queue = queue[:min(a.parallel, a.max_routes - routes)], queue[min(a.parallel, a.max_routes - routes):]
        jobs = []
        for _c, kind, mv in batch:
            done.add(frozenset((k, *v) for k, v in mv.items()))
            fixed = {**best["fixed"], **{r: [round(x - X0, 2), round(y - Y0, 2), rot] for r, (x, y, rot) in mv.items()}}
            text = ", ".join(f"{r} ({lay.pose[r][0] - X0:g}; {lay.pose[r][1] - Y0:g}; {lay.pose[r][2]:g}°) -> "
                             f"({x - X0:g}; {y - Y0:g}; {rot:g}°)" for r, (x, y, rot) in mv.items())
            jobs.append((routes, kind, fixed, text))
            routes += 1
        with ThreadPoolExecutor(a.parallel) as pool:
            got = sorted(pool.map(route, jobs), key=grade)
        better = got[0] if grade(got[0]) < grade(best) else None
        for m in sorted(got, key=lambda m: m["n"]):
            tell(m, "новая основа" if m is better else "отброшено")
        if better:
            best, lay = better, None
    return report(a, work, best, log, why, time.time() - t0, lay)


def report(a, work, best, log, why, took, lay):
    lines = [f"# Перестановка деталей: {a.board}", "",
             f"Трассировок {len(log)}, время {took / 60:.0f} мин. Лучший вариант - {best['n']}: {best['итог']}", "",
             "| № | вид | что сделано | не соединено | красного | переходов | решение |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {m['n']} | {m['вид']} | {m['что']} | {m['open']} | {m['red']} | {m['vias']} | {m['решение']} |" for m in log]
    if best["fixed"]:
        lines += ["", "Новые места (x, y от угла платы, поворот): " +
                  ", ".join(f"{r} ({v[0]:g}; {v[1]:g}; {v[2]:g}°)" for r, v in sorted(best["fixed"].items()))]
    if best["ok"]:
        lines += ["", "Дальше: независимое ревью расстановки этого варианта, согласие владельца, затем "
                  f"`run_board.py {a.board} --apply \"{best['папка']}\"`."]
    if why:
        lines += ["", f"Остановка: {why}."]
    if not best["ok"]:
        lines += ["", "Что осталось:", *[f"- {t['вид']}: {t['текст']}" for t in best["troubles"][:20]]]
        if lay:
            near = [r for r in lay.pinned if any(inside(t["a"], t["b"], lay.box(r)) > 0 for t in best["troubles"])]
            lines += ["", "Закреплённые детали на пути этих связей (двигать - только с разрешения владельца): " +
                      (", ".join(f"{r} - {lay.pinned[r]}" for r in near) or "нет")]
        krt = list(Path(best["папка"]).glob("hardware/kicad/*/route/krt.log"))
        hints = dict.fromkeys(re.findall(r"(?m)^\s*Hint: (.*)", krt[0].read_text(encoding="utf-8", errors="replace"))) if krt else {}
        if best["open"] and hints:
            lines += ["", "Подсказка трассировщика (если тесно у самого вывода между соседними выводами той же детали, перестановка "
                      "не поможет - нужен короткий вход krt_stubs):", *[f"- {h}" for h in list(hints)[:3]]]
        if best["open"] == 0 and {t["вид"] for t in best["troubles"]} <= {"острый угол", "starved_thermal"}:
            lines += ["", "Все цепи соединены, остались углы меди или спицы заливки. Это след трассировки и заливки: искать "
                      "причину в их шагах (route_fix.py, --tees, krt_fans), а не просить владельца двигать детали."]
        else:
            lines += ["", "Спросить владельца: разрешить ли сдвиг закреплённых деталей выше или размер платы в пределах ±10 мм."]
    (work / "result.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"лучший - {best['n']}: {best['итог'].splitlines()[0]}\n{why}\nотчёт: {work / 'result.md'}")
    return 0 if best["ok"] else 1


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("board", choices=sorted(BOARDS))
    ap.add_argument("--goal", choices=("pass", "vias"), default="pass")
    ap.add_argument("--start")
    ap.add_argument("--local", metavar="ЦЕПИ", help="вести заново только эти цепи, остальные - как на рабочей плате")
    ap.add_argument("--only", default="", help="двигать только эти детали: R18,R19,C25")
    ap.add_argument("--router", choices=("krt", "freerouting"), default="krt")
    ap.add_argument("--max-routes", type=int, default=12)
    ap.add_argument("--max-minutes", type=float, default=60)
    ap.add_argument("--route-minutes", type=float, default=6)
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--suspects", type=int, default=8, help="сколько деталей рассматривать за шаг")
    ap.add_argument("--per-step", type=int, default=8, help="сколько вариантов ставить в очередь за шаг")
    ap.add_argument("--work")
    ap.add_argument("--skill", default=str(rb.SKILL))
    return search(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

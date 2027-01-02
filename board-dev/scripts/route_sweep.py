"""Перебор настроек KiCadRoutingTools на копиях входа (скилл board-dev, S4 разбора 2026-12-04).

Берёт уже подготовленный вход роутера и команду из журнала прошлого прогона
(первая строка `CMD:` в krt.log пишется route_krt.py), повторяет её с вариантами
ключей и печатает таблицу. Файлы проекта не трогает: копии и журналы - в --out.
Модель читает только таблицу; лучший вариант переносится в проект штатным
`route_krt.py` с выбранными ключами (это делает компоновщик, не этот скрипт).

    python route_sweep.py <krt.log> --out <папка> [--ordering mps,original,inside_out]
        [--escalation off,board] [--via-cost 600,300] [--krt-python <python.exe>] [--timeout 900]

Вход берётся из CMD журнала (путь .kicad_pcb после route.py); рядом с ним должен
лежать .kicad_pro с тем же именем. Значения из журнала, которых нет в списках
вариантов, остаются как были. Первая строка таблицы - контроль: ключи журнала
без изменений; если он не повторил прошлый итог, вход не тот.

Итог каждого прогона - из строки JSON_SUMMARY_MIN финального блока «Run complete».
Выход: 0 - есть вариант без неразведённых цепей; 1 - нет; 2 - ошибка запуска.
"""
import argparse
import itertools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


def set_opt(args, key, value):
    out = list(args)
    if key in out:
        out[out.index(key) + 1] = value
    else:
        out += [key, value]
    return out


def board_errors(path):
    """Чем плох файл платы: обрывок, непарные скобки, нет настоящих дорожек
    (проверка 2027-01-02, п. 7: строка «(kicad_pcb (segment» считалась успехом)."""
    text = path.read_bytes().decode("utf-8", errors="replace")
    bare = re.sub(r'"(?:[^"\\]|\\.)*"', '""', text)
    depth = low = 0
    for c in re.findall(r"[()]", bare):
        depth += 1 if c == "(" else -1
        low = min(low, depth)
    if not bare.lstrip().startswith("(kicad_pcb") or depth or low < 0:
        return "плата повреждена"
    if not re.search(r"\(segment\s+\(start [^()]+\)\s+\(end [^()]+\)", bare):
        return "плата без дорожек"
    return ""


def number(v):
    return v if type(v) is int else None        # false - не ноль


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ordering", default="mps,original")
    ap.add_argument("--escalation", default="off,board")
    ap.add_argument("--via-cost", default="")
    ap.add_argument("--krt-python")
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()

    lines = Path(a.log).read_text(encoding="utf-8", errors="replace").splitlines()
    cmd = next((l[4:].strip() for l in lines if l.startswith("CMD:")), None)
    if not cmd:
        print("в журнале нет строки CMD:", file=sys.stderr)
        sys.exit(2)
    env = dict(os.environ)
    knobs = next((l for l in lines if l.startswith("ENV KNOBS:")), "")
    for k, v in re.findall(r"(\w+)=(\S+)", knobs):
        env[k] = v

    parts = shlex.split(cmd, posix=False)
    parts = [p[1:-1] if len(p) > 1 and p[0] == p[-1] == '"' else p for p in parts]
    ri = next(i for i, p in enumerate(parts) if p.replace("\\", "/").endswith("route.py"))
    route_py = Path(parts[ri])
    src_pcb = Path(parts[ri + 1])
    base = parts[ri + 3:]  # после входа и выхода
    kpy = a.krt_python or str(route_py.parents[3] / ".venv" / "Scripts" / "python.exe")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_pcb, out / "in.kicad_pcb")
    pro = src_pcb.with_suffix(".kicad_pro")
    if pro.exists():
        shutil.copy2(pro, out / "in.kicad_pro")

    variants = [("control", base)]
    vc = [v for v in a.via_cost.split(",") if v] or [None]
    for o, e, v in itertools.product(a.ordering.split(","), a.escalation.split(","), vc):
        args = set_opt(set_opt(base, "--ordering", o), "--escalation", e)
        if v:
            args = set_opt(args, "--via-cost", v)
        if args != base:
            variants.append((f"{o}_{e}" + (f"_via{v}" if v else ""), args))

    rows, ok_any = [], False
    for name, args in variants:
        made = out / f"out_{name}.kicad_pcb"
        made.unlink(missing_ok=True)        # не принять плату прошлого перебора
        code = None
        try:
            r = subprocess.run([kpy, "-X", "utf8", str(route_py), "in.kicad_pcb", f"out_{name}.kicad_pcb", *args],
                               cwd=out, env=env, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=a.timeout)
            txt, code = r.stdout + r.stderr, r.returncode
        except subprocess.TimeoutExpired:
            txt = "TIMEOUT"
        (out / f"log_{name}.txt").write_text(txt, encoding="utf-8")
        m = re.findall(r"JSON_SUMMARY_MIN: (\{.*\})", txt)
        try:
            s = json.loads(m[-1]) if m else {}
        except ValueError:
            s = {}                          # повреждённая сводка - отказ этого варианта, не всего перебора
        wall = re.findall(r"Wall time: ([\d.]+)s", txt)
        opened = s.get("pad_pairs_open")
        opened = opened if isinstance(opened, dict) else {}
        open_nets = opened.get("nets", [])
        # Успех варианта - не слова роутера, а всё вместе: код 0, новая плата на
        # диске с дорожками, в сводке нет неразведённых цепей и открытых пар
        # (аудит 2027-01-02, F05)
        pairs = number(opened.get("count"))
        why = []
        if code != 0:
            why.append("таймаут" if code is None else f"код {code}")
        if not made.is_file():
            why.append("платы нет")
        elif board_errors(made):
            why.append(board_errors(made))
        if "Traceback (most recent call last)" in txt:
            why.append("исключение в журнале")
        if not s:
            why.append("нет сводки")
        elif number(s.get("failed")) != 0 or open_nets or pairs != 0:
            why.append("не всё разведено")
        row = {"variant": name, "ok": not why, "why": ", ".join(why), "code": code, "routed": s.get("routed"), "failed": s.get("failed"), "vias": s.get("vias"),
               "open_nets": open_nets, "escalations": s.get("escalations"), "wall_s": wall[-1] if wall else None}
        rows.append(row)
        ok_any |= not why
    print("| вариант | пригоден | разведено | не разведено | переходов | сужений | не дошли | время, с |")
    print("|---|---|---|---|---|---|---|---|")
    for x in rows:
        print(f"| {x['variant']} | {'да' if x['ok'] else 'НЕТ: ' + x['why']} | {x['routed']} | {x['failed']} | {x['vias']} | {x['escalations']} | "
              f"{', '.join(x['open_nets']) or '—'} | {x['wall_s']} |")
    (out / "sweep.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    sys.exit(0 if ok_any else 1)


if __name__ == "__main__":
    main()

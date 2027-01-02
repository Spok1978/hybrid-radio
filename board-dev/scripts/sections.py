"""Вырезка нумерованных разделов из markdown (скилл board-dev, S9 разбора 2026-12-04).

Роль получает не всю базу (85 КБ), а только нужные разделы:

    python sections.py 00-base.md 6.1 6.3 7 3А --out <scratch>/base_cut.md

Номер раздела - начало заголовка после решёток: «## 7. ОКРУЖЕНИЕ», «### 6.3. Топология»,
«### 3А. Межплатные». Раздел идёт до следующего заголовка того же или более высокого
уровня; подразделы входят в него («7» включает «Трассировщики» и этапы).
Ключ --list печатает заголовки с номерами строк и размером раздела в символах.
Выход: 0 - все разделы найдены; 1 - какой-то раздел не найден (имя в stderr).
"""
import argparse
import re
import sys
from pathlib import Path

HEAD = re.compile(r"^(#{1,6})\s+(\S+?)\.?\s")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--out")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()
    lines = Path(a.file).read_text(encoding="utf-8").splitlines(keepends=True)
    heads = []
    for i, l in enumerate(lines):
        m = HEAD.match(l)
        if m:
            heads.append((i, len(m.group(1)), m.group(2).rstrip(".")))

    def span(k):
        i, lvl, _ = heads[k]
        end = next((j for j, l2, _ in heads[k + 1:] if l2 <= lvl), len(lines))
        return i, end

    if a.list:
        for k, (i, lvl, num) in enumerate(heads):
            s, e = span(k)
            print(f"{i + 1:5} {'#' * lvl} {num:6} {sum(len(x) for x in lines[s:e]):7}  {lines[i].strip()[:70]}")
        return
    out, missing = [], []
    for want in a.ids:
        k = next((k for k, (_, _, num) in enumerate(heads) if num == want), None)
        if k is None:
            missing.append(want)
            continue
        s, e = span(k)
        out.append(f"<!-- {Path(a.file).name}:{s + 1}-{e} -->\n")
        out.extend(lines[s:e])
    text = "".join(out)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"{a.out}: {len(text)} символов, разделы {', '.join(x for x in a.ids if x not in missing)}")
    else:
        sys.stdout.write(text)
    if missing:
        print("не найдены: " + ", ".join(missing), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

"""Защита рабочей платы: трассировка идёт только в копии проекта.

run_board.py копирует hardware/skidl и hardware/kicad в отдельную папку и
кладёт рядом с ними файл-метку CANDIDATE. Скрипты, которые снимают или
меняют медь (route_krt.py, route_board.py, route_fix.py, add_gnd_zone.py),
первым делом вызывают require_candidate(): без метки они не запускаются.

Зачем: route_krt.py и route_board.py снимают прежнюю медь до запуска
трассировщика. При сбое трассировщика в рабочей папке осталась бы плата
без дорожек (аудит 2027-01-02, F03).
"""

import sys
from pathlib import Path

MARK = "CANDIDATE"
ROOT = Path(__file__).resolve().parents[1]      # папка hardware


def is_candidate():
    return (ROOT / MARK).is_file()


def require_candidate():
    if not is_candidate():
        name = Path(sys.argv[0]).name
        sys.exit(f"{name}: это рабочая плата, а не копия - скрипт меняет медь и здесь не запускается.\n"
                 f"Запускать через hardware/skidl/run_board.py <плата> (правка в копии, проверки, "
                 f"перенос отдельной командой --apply).")

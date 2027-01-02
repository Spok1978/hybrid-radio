# board-dev — скилл разводки печатных плат

Скилл для Claude Code: ведёт плату в KiCad от вопросов и схемы до разводки, проверок и отчёта.
Запуск: `/board-dev` или словами «разработай плату».

**Это единственная рабочая копия.** Папка `C:\Users\telen\.claude\skills\board-dev` — ссылка (junction) сюда,
поэтому правки в любом из двух мест попадают в один и тот же файл. Второй копии заводить не нужно.

## Что внутри

| Папка | Содержимое |
|---|---|
| `SKILL.md` | порядок работы: фазы, роли, приёмка |
| `roles/` | задания исполнителям |
| `reference/` | критерии оптимальности v1.1, проверка качества работы, журналы качества и прогнозов, правила обмена с Kimi |
| `scripts/` | проверки компоновки, углов и выводимости, перебор ключей трассировщика |
| `templates/` | вопросы владельцу, заготовка профиля платы |
| `prompts-review/` | `00-base.md` — общие правила; `board-*.md` — профили плат; `history/` — отчёты прежних проверок; `datasheets/` — даташиты |
| `guides/` | руководство по разводке, из которого взяты правила базы §6.4 |
| `tests/` | `faults.py` (82 нарочно внесённые ошибки), `test_auto_place.py` |
| `tools/` | списки пакетов Python |

Скрипты прогона и трассировки лежат рядом, в `hardware/skidl/` этого репозитория (`run_board.py`, `auto_place.py`,
`route_krt.py` и другие): они работают с описаниями плат и без них не запускаются.

## Чего нет на GitHub

Репозиторий открытый, поэтому две части есть только на ноутбуке (`.gitignore`):

- `prompts-review/datasheets/` — документы производителей и фотографии модулей;
- `prompts-review/board-current-loop.md` — профиль платы другого, закрытого проекта.

## Установка на другом компьютере

1. KiCad 10.0.6, Python 3.14; для запасного трассировщика Java 25.
2. Клонировать репозиторий и сделать ссылку (PowerShell, пути — свои):
   `New-Item -ItemType Junction -Path "$HOME\.claude\skills\board-dev" -Target "<папка репозитория>\board-dev"`
3. В корне репозитория создать `.venv` и поставить `board-dev/tools/requirements-skidl.txt`.
4. KiCadRoutingTools 0.24.1 (https://github.com/drandyhaas/KiCadRoutingTools) — в `tools\KiCadRoutingTools\app`
   домашней папки, рядом `.venv` с пакетами из `board-dev/tools/requirements-kicadroutingtools.txt`.
5. Freerouting 2.5.0 (https://github.com/freerouting/freerouting) — по желанию, запасной.
6. Если имя пользователя другое, поправить пути `C:\Users\telen\...` в `SKILL.md` §0, `00-base.md`,
   профилях плат, `reference/kimi-delegation.md`, `route_board.py` и `route_krt.py`.

## Проверка

```
python -X utf8 board-dev/tests/faults.py <пустая временная папка>
python -X utf8 board-dev/tests/test_auto_place.py <временная папка>
```

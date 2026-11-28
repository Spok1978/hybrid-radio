"""Графики и таблица сроков. Запуск: python report.py  -> out/*.png, out/report-data.md"""
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from params import Params, LOAD_SCENARIOS
from scenarios import run_off, run_on

OUT = Path(__file__).with_name("out")
OUT.mkdir(exist_ok=True)
P = Params()
T_OFF = 0.01


def plot(tr, fw, title, fname, t0, t1, p):
    m = (tr.t >= t0) & (tr.t <= t1)
    t = (tr.t[m] - t0) * 1e3
    fig, (a, b) = plt.subplots(2, 1, figsize=(10, 6.5), sharex=True,
                               gridspec_kw={"height_ratios": [3, 1]})
    a.plot(t, tr.v12[m], label="+12V шина")
    a.plot(t, tr.v5[m], label="+5V (наша шина = USB к P4)")
    a.plot(t, tr.vp4[m], label="VCC_5V платы P4", ls="--")
    a.plot(t, tr.vtuner[m], label="VDD тюнера")
    a.plot(t, tr.vsense[m], label="PWR_SENSE на выводе P4")
    a.axhline(p.vih, color="grey", lw=0.6, ls=":")
    a.axhline(p.vil, color="grey", lw=0.6, ls=":")
    a.text(t[-1], p.vih, " VIH", va="center", fontsize=7)
    a.text(t[-1], p.vil, " VIL", va="center", fontsize=7)
    a.set_ylabel("В")
    a.set_title(title)
    a.legend(fontsize=8, loc="upper right")
    a.grid(alpha=0.3)
    ys = 0
    for e in fw.events:
        if t0 <= e.t <= t1:
            x = (e.t - t0) * 1e3
            b.axvline(x, color="C3", lw=0.8)
            b.text(x, (ys % 4) * 0.25, " " + e.name, fontsize=7, rotation=0)
            ys += 1
    b.set_yticks([])
    b.set_xlabel("мс")
    b.set_title("события прошивки (модель)", fontsize=9)
    fig.tight_layout()
    fig.savefig(OUT / fname, dpi=110)
    plt.close(fig)


def fmt(x):
    if x is None:
        return "—"
    if x == float("inf"):
        return "∞"
    return f"{x:.2f}"


lines = ["# Результаты моделирования\n",
         "Все времена в мс от пропадания 12 В. Модель с допущениями (см. params.py: ASSUMED).\n"]

for path in ("seamless", "diode", "gap"):
    lines.append(f"\n## Переход P4 на аккумулятор: `{path}`\n")
    lines.append("| нагрузка | PWR_SENSE < VIH | PWR_SENSE < VIL | усилитель выкл. | отказ ЦАП | отказ тюнера | сброс P4 | запас MUTE | запас TUNER_OFF | запас I2S_STOP | запас SAVE | итог прошивки |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for load, kw in LOAD_SCENARIOS.items():
        p = P.with_(p4_path=path, **kw)
        tr, fw, dl, m = run_off(p, p.vih, t_off=T_OFF)
        ms = lambda k: fmt(None if dl[k] is None else dl[k] * 1e3)
        last = fw.names()[-1] if fw.events else "нет событий"
        lines.append(f"| {load} | {ms('sense_below_vih')} | {ms('sense_below_vil')} | {ms('amp_off')} | "
                     f"{ms('dac_fail')} | {ms('tuner_fail')} | {ms('p4_brownout')} | "
                     f"{fmt(m['MUTE до отказа ЦАП'])} | {fmt(m['TUNER_OFF до отказа тюнера'])} | "
                     f"{fmt(m['I2S_STOP до отказа ЦАП (F-02)'])} | {fmt(m['SAVE до сброса P4'])} | {last} |")
        if load == "громко" and path in ("seamless", "gap"):
            plot(tr, fw, f"Пропадание 12 В, громко, переход P4: {path}",
                 f"off_{path}_loud.png", T_OFF - 0.002, T_OFF + 0.06, p)

# худший порог: что видит прошивка, если вывод переключается у VIL
p = P.with_(p4_path="seamless", **LOAD_SCENARIOS["средне"])
tr, fw, dl, m = run_off(p, p.vil, t_off=T_OFF, t_end=2.0)
lines.append("\n## Порог вывода у VIL (худший край даташита), средняя нагрузка, 2 с\n")
lines.append(f"- события прошивки: {fw.names() or 'нет — пропадание не обнаружено'}")
lines.append(f"- шина 12 В через 2 с: {tr.v12[-1]:.2f} В, PWR_SENSE: {tr.vsense[-1]:.2f} В (VIL {p.vil:.3f}, VIH {p.vih:.3f})")
plot(tr, fw, "Порог у VIL: пропадание не обнаружено", "off_vil_threshold.png", T_OFF - 0.002, 2.0, p)

# включение
p = P.with_(p4_path="seamless", psu_ramp=20e-3)
tr, fw = run_on(p, p.vih)
lines.append("\n## Включение (БП нарастает 20 мс, P4 спит на аккумуляторе)\n")
lines.append("| событие | мс от подачи 12 В |")
lines.append("|---|---|")
for e in fw.events:
    lines.append(f"| {e.name} | {(e.t - 0.05) * 1e3:.1f} |")
plot(tr, fw, "Возврат 12 В: пробуждение", "on_seamless.png", 0.04, 1.0, p)

# аккумулятор
lines.append("\n## Время сна от 18650 на 2000 мА·ч (пересчёт: 2000 / ток)\n")
lines.append("| ток сна платы, мА | часов | суток |")
lines.append("|---|---|---|")
for i_ma in (1, 5, 20, 50, 100):
    h = 2000 / i_ma
    lines.append(f"| {i_ma} | {h:.0f} | {h / 24:.1f} |")

(OUT / "report-data.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines))

"""Параметры модели питания IP-Radio.

Каждое значение помечено:
  SOURCE   - взято из документа/даташита (указан где);
  CALC     - пересчёт из SOURCE;
  ASSUMED  - допущение: в документах проекта и найденных даташитах значения нет,
             результат модели по нему - оценка, а не факт; закрывается замером.
"""
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class Params:
    # ---------- шина 12 В (плата питания) ----------
    c12: float = 470e-6        # SOURCE: C1 470 мкФ, board-power.md:12
    c12_extra: float = 470e-6  # ASSUMED: конденсаторы на входе модуля усилителя и SY8205 (не измерены)
    psu_holdup_c: float = 0.0  # ASSUMED: выходные конденсаторы БП при пропадании сети (0 = выдернули штекер / J18)
    psu_ramp: float = 20e-3    # ASSUMED: время нарастания 12 В у БП при включении
    v12_nom: float = 12.0      # SOURCE: БП 12 В / 5 А, board-power.md:9

    # ---------- усилитель (модуль TPA3116 на 12 В) ----------
    p_amp: float = 5.0         # ASSUMED: потребляемая мощность, Вт (сценарии ниже: 0.5 / 5 / 20)
    amp_uvlo: float = 4.5      # ASSUMED: порог отключения усилителя по входу, В

    # ---------- DC-DC 12 -> 5 В (WeAct SY8205) ----------
    v5_set: float = 5.0        # SOURCE: docs/33:90
    buck_headroom: float = 0.4 # ASSUMED: минимальная разница вход-выход в режиме 100 % заполнения
    buck_uvlo: float = 4.5     # SOURCE (предварительный документ Silergy): VIN 4,5...30 В
    buck_eff: float = 0.9      # ASSUMED: КПД
    buck_softstart: float = 2e-3  # ASSUMED: мягкий старт модуля
    c5: float = 470e-6         # SOURCE: C4 470 мкФ на выходе SY8205, docs/33:90

    # ---------- нагрузки на нашей шине 5 В ----------
    i5_signal: float = 0.08    # CALC/ASSUMED: ЦАП-модуль + тюнер 21 мА (board-signal.md:17) + светодиоды; ~80 мА
    p_p4: float = 0.35 * 5.0   # SOURCE: ток P4 ~0,35 А обычный, 0,77 А худший (review-report.md:156, расчёт B5)

    # ---------- плата P4 (схема Waveshare, лист 1) ----------
    r12_bleed: float = 2.2e3   # SOURCE/приближение: D3+R20 2,2 кОм на +12V (board-power.md:21), диод не учтён
    r5_bleed: float = 1.0e3    # SOURCE/приближение: D4+R21 1 кОм на +5V (board-power.md:21)

    c_p4: float = 100e-6       # ASSUMED: суммарная ёмкость на VCC'_5V/VCC_5V платы P4 (C13, C15, C86, C162..C165...)
    q5_vth: float = 1.2        # ASSUMED: порог BSS138 (Q5), держит EN бустера в 0, пока VCC'_5V выше
    boost_delay: float = 3e-3  # ASSUMED: старт SCT12A0 от EN до выхода (мягкий старт C166 47 нФ, формулы нет)
    boost_vout: float = 5.0    # ASSUMED: выход бустера U17 (делитель R88/R92 360k/110k, формула не проверена)
    # Гипотезы перехода P4 на аккумулятор (схема прочитана, поведение не измерено):
    #   "gap"      - пути BAT -> VCC_5V нет, пока бустер выключен (Q5 держит EN, пока VCC'_5V > q5_vth);
    #   "diode"    - есть путь через диод выключенного бустера и Q7: VCC_5V ~ VBAT - 0,4 В;
    #   "seamless" - переход без провала (то, на что, видимо, рассчитывал Waveshare).
    p4_path: str = "seamless"
    body_diode: bool = False   # устарело, оставлено для совместимости: True == p4_path "diode"
    v_bat: float = 3.8         # ASSUMED: 18650 в середине заряда
    p4_min: float = 3.6        # ASSUMED: ниже этого на VCC_5V стабилизатор MP1658 не держит 3,27 В -> сброс P4

    # ---------- сигнальная плата ----------
    ldo_drop: float = 0.09     # SOURCE: HT7333 VDROP 90 мВ при 40 мА, Holtek HT73xx Rev 1.80, с. 4
    r23_drop: float = 0.21     # SOURCE: 21 мА * 10 Ом, board-signal.md:17
    tuner_vmin: float = 2.7    # SOURCE: RDA5807M VDD мин 2,7 В, даташит с. 6
    dac_vmin: float = 4.3      # ASSUMED: ниже этого модуль GY-PCM5102A не держит питание ЦАП

    # ---------- PWR_SENSE (делитель на плате питания) ----------
    r_top: float = 39e3        # SOURCE: board-power.md:20
    r_bot: float = 12e3        # SOURCE: board-power.md:20
    c_sense: float = 100e-9    # SOURCE: board-power.md:20
    vih: float = 0.75 * 3.3    # SOURCE: ESP32-P4 VIH = 0,75 VDD (docs/33:108-115, даташит с. 89)
    vil: float = 0.25 * 3.3    # SOURCE: VIL = 0,25 VDD (тот же раздел даташита)

    # ---------- прошивка (предлагаемая последовательность) ----------
    isr_latency: float = 50e-6     # ASSUMED
    debounce_off: float = 1e-3     # предложение: подтверждать пропадание 1 мс
    debounce_on: float = 200e-3    # предложение: подтверждать возврат 200 мс
    t_mute: float = 10e-6          # ASSUMED: две записи в GPIO
    t_tuner_off: float = 0.3e-3    # CALC: 2 транзакции I2C 400 кГц ~ 2*(4 байта*9 бит)/400k + накладные
    t_i2s_stop: float = 0.5e-3     # ASSUMED: остановка драйвера I2S
    t_save: float = 30e-3          # ASSUMED: запись настроек в NVS / закрытие файла на карте
    t_periph_off: float = 5e-3     # ASSUMED: подсветка, C6, SD, кодек
    t_boot: float = 300e-3         # ASSUMED: загрузка ESP32-P4 из deep sleep до app_main
    t_rail_settle: float = 50e-3   # предложение: ждать после подтверждения 12 В
    t_tuner_init: float = 5e-3     # ASSUMED
    t_dac_init: float = 5e-3       # ASSUMED

    def with_(self, **kw):
        return replace(self, **kw)


# Сценарии нагрузки на момент пропадания питания
LOAD_SCENARIOS = {
    "тихо":     dict(p_amp=0.5, p_p4=0.35 * 5.0),
    "средне":   dict(p_amp=5.0, p_p4=0.35 * 5.0),
    "громко":   dict(p_amp=20.0, p_p4=0.77 * 5.0),
}

"""Модель предлагаемой последовательности прошивки поверх электрической трассы.

Состояния: RUN -> SHUTDOWN -> SLEEP -> BOOT -> WAIT_STABLE -> RUN.
Вход PWR_SENSE читается как цифра с порогом `thr` (реальный порог вывода
лежит где-то между VIL и VIH - тесты прогоняют оба края).
"""
from dataclasses import dataclass, field
import numpy as np
from params import Params


@dataclass
class Event:
    t: float
    name: str


@dataclass
class FwResult:
    events: list = field(default_factory=list)
    state_log: list = field(default_factory=list)   # (t, state)
    reset_by_brownout: bool = False

    def t_of(self, name, after=0.0):
        for e in self.events:
            if e.name == name and e.t >= after:
                return e.t
        return None

    def names(self):
        return [e.name for e in self.events]


def run_firmware(tr, p: Params, thr: float, start_state: str = "RUN",
                 noise: np.ndarray | None = None) -> FwResult:
    r = FwResult()
    state = start_state
    pending = []            # [(t_done, name)] шаги, которые идут сейчас
    low_since = high_since = None
    boot_done_at = float(tr.t[0]) + p.t_boot if start_state == "BOOT" else None
    stable_done_at = None
    init_done_at = None
    r.state_log.append((float(tr.t[0]), state))

    def ev(ti, name):
        r.events.append(Event(ti, name))

    def set_state(ti, s):
        nonlocal state
        state = s
        r.state_log.append((ti, s))

    for i, ti in enumerate(tr.t):
        vs = tr.vsense[i] + (noise[i] if noise is not None else 0.0)
        level = vs >= thr
        p4_alive = tr.p4_ok[i]

        # провал VCC_5V сбрасывает процессор где угодно, кроме сна
        if not p4_alive and state not in ("SLEEP", "DEAD"):
            ev(ti, "BROWNOUT_RESET")
            r.reset_by_brownout = True
            set_state(ti, "DEAD")
            pending.clear()
            continue
        if state == "DEAD":
            if p4_alive:                      # питание P4 вернулось - холодный старт
                set_state(ti, "BOOT")
                boot_done_at = ti + p.t_boot
            continue

        if state == "RUN":
            if not level:
                low_since = ti if low_since is None else low_since
                if ti - low_since >= p.isr_latency + p.debounce_off:
                    ev(ti, "LOSS_CONFIRMED")
                    set_state(ti, "SHUTDOWN")
                    t0 = ti
                    seq = [("MUTE", p.t_mute), ("TUNER_OFF", p.t_tuner_off),
                           ("I2S_STOP", p.t_i2s_stop), ("SAVE", p.t_save),
                           ("PERIPH_OFF", p.t_periph_off)]
                    for name, dur in seq:
                        t0 += dur
                        pending.append((t0, name))
            else:
                low_since = None

        elif state == "SHUTDOWN":
            while pending and pending[0][0] <= ti:
                ev(ti, pending.pop(0)[1])
            if not pending:
                if level:                     # шаг 6: 12 В вернулись - перезапуск
                    ev(ti, "RESTART_POWER_BACK")
                    set_state(ti, "BOOT")
                    boot_done_at = ti + p.t_boot
                else:
                    ev(ti, "DEEP_SLEEP")
                    set_state(ti, "SLEEP")

        elif state == "SLEEP":
            if level:                         # GPIO3 будит по высокому уровню
                ev(ti, "WAKE")
                set_state(ti, "BOOT")
                boot_done_at = ti + p.t_boot

        elif state == "BOOT":
            if ti >= boot_done_at:
                ev(ti, "BOOTED")
                set_state(ti, "WAIT_STABLE")
                high_since = None

        elif state == "WAIT_STABLE":
            if level:
                high_since = ti if high_since is None else high_since
                if ti - high_since >= p.debounce_on:
                    ev(ti, "POWER_STABLE")
                    stable_done_at = ti + p.t_rail_settle
                    set_state(ti, "INIT")
            else:
                if high_since is not None:
                    ev(ti, "UNSTABLE_RESET_DEBOUNCE")
                high_since = None
                # нет 12 В после загрузки (запуск от аккумулятора) - обратно спать
                if ti - (boot_done_at or ti) >= p.debounce_on:
                    ev(ti, "NO_POWER_SLEEP")
                    set_state(ti, "SLEEP")

        elif state == "INIT":
            if ti >= stable_done_at and init_done_at is None:
                ev(ti, "TUNER_INIT")
                init_done_at = ti + p.t_tuner_init + p.t_dac_init
            if init_done_at is not None and ti >= init_done_at:
                ev(ti, "DAC_INIT")
                ev(ti, "UNMUTE")
                set_state(ti, "RUN")
                init_done_at = None
                low_since = None
            if not level:                      # пропало во время запуска
                ev(ti, "LOSS_DURING_INIT")
                set_state(ti, "RUN")           # обычная ветка RUN подтвердит и выключит
                init_done_at = None

    return r

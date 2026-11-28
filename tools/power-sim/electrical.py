"""Электрическая модель: шина 12 В, наш DC-DC 5 В, переход платы P4 на аккумулятор.

Явная схема Эйлера, шаг 10 мкс. Нагрузки усилителя, DC-DC и P4 - постоянная
мощность (импульсные преобразователи), сигнальная плата - постоянный ток.
Модель нужна, чтобы получить порядок времён и проверить последовательность
прошивки на разных допущениях, а не чтобы заменить замер осциллографом.
"""
from dataclasses import dataclass
import numpy as np
from params import Params

DT = 10e-6


@dataclass
class Trace:
    t: np.ndarray
    v12: np.ndarray
    v5: np.ndarray        # наша шина 5 В (= VCC'_5V платы P4 через USB)
    vp4: np.ndarray       # VCC_5V платы P4
    vsense: np.ndarray    # PWR_SENSE на выводе P4
    v3fm: np.ndarray      # +3V3_FM после HT7333
    vtuner: np.ndarray    # VDD тюнера после R23
    boost_on: np.ndarray
    p4_ok: np.ndarray
    amp_on: np.ndarray

    def first(self, mask, t_from=0.0):
        """Первый момент t >= t_from, где mask истинна; None, если нет."""
        idx = np.nonzero(mask & (self.t >= t_from))[0]
        return float(self.t[idx[0]]) if idx.size else None


def simulate(p: Params, psu, t_end: float, init_on: bool = True) -> Trace:
    """psu(t) -> True, если БП даёт 12 В в момент t."""
    n = int(t_end / DT)
    t = np.arange(n) * DT
    c12 = p.c12 + p.c12_extra
    rs = p.r_top * p.r_bot / (p.r_top + p.r_bot)
    tau_s = rs * p.c_sense
    k_div = p.r_bot / (p.r_top + p.r_bot)

    v12 = p.v12_nom if init_on else 0.0
    v5 = p.v5_set if init_on else 0.0
    vp = p.v5_set if init_on else p.boost_vout
    vs = v12 * k_div
    boost_on = not init_on
    boost_ready_at = None
    buck_start = None if not init_on else -1.0
    psu_on_since = None

    out = {k: np.empty(n) for k in ("v12", "v5", "vp4", "vs", "v3", "vt")}
    flags = {k: np.empty(n, dtype=bool) for k in ("boost", "p4", "amp")}

    for i in range(n):
        ti = t[i]
        on = psu(ti)
        # --- шина 12 В ---
        if on:
            if psu_on_since is None:
                psu_on_since = ti
            target = p.v12_nom * min(1.0, (ti - psu_on_since) / p.psu_ramp) if p.psu_ramp > 0 else p.v12_nom
            v12 = max(v12, target)          # БП - источник напряжения с конечным нарастанием
        else:
            psu_on_since = None
        amp_on = v12 > p.amp_uvlo
        i_amp = (p.p_amp / v12 if amp_on else 0.0) + v12 / p.r12_bleed

        # --- DC-DC 12 -> 5 ---
        buck_can = v12 > p.buck_uvlo
        if buck_can and buck_start is None:
            buck_start = ti
        if not buck_can:
            buck_start = None
        if buck_start is not None:
            ss = 1.0 if buck_start < 0 else min(1.0, (ti - buck_start) / p.buck_softstart)
            v5_target = min(p.v5_set * ss, v12 - p.buck_headroom)
        else:
            v5_target = 0.0

        # нагрузка шины 5 В: сигнальная плата + P4, пока идеальный диод открыт
        p4_from_usb = v5 >= vp - 0.02 and v5 > 0.1
        # сигнальная плата: постоянный ток, пока живы её стабилизаторы, дальше - резистивно
        i5 = (p.i5_signal if v5 > 3.0 else p.i5_signal * v5 / 3.0) + v5 / p.r5_bleed
        if p4_from_usb and vp > p.p4_min * 0.5:
            i5 += p.p_p4 / max(v5, 0.5)

        i_buck_in = 0.0
        if v5_target > 0 and v5 <= v5_target:
            # DC-DC держит выход: ток нагрузки и подзаряд C5 берёт с 12 В
            dv = v5_target - v5
            i_charge = min(dv * p.c5 / DT, 5.0)
            p_out = v5_target * (i5 + i_charge)
            i_buck_in = p_out / p.buck_eff / max(v12, 0.5)
            v5 = min(v5_target, v5 + i_charge * DT / p.c5) if dv > 0 else v5_target
        else:
            v5 = max(0.0, v5 - i5 * DT / p.c5)

        if not on:
            v12 = max(0.0, v12 - (i_amp + i_buck_in) * DT / c12)

        # --- плата P4: VCC_5V ---
        path = "diode" if p.body_diode else p.p4_path
        if path == "seamless":
            vp = max(v5, p.boost_vout)
            boost_on = v5 < p.boost_vout - 0.02
        elif v5 >= vp - 0.02:
            vp = v5                     # питается от USB через Q3/Q4
            boost_on, boost_ready_at = False, None
        else:
            if v5 < p.q5_vth:           # Q5 отпустил EN бустера
                if boost_ready_at is None:
                    boost_ready_at = ti + p.boost_delay
                boost_on = ti >= boost_ready_at
            else:
                boost_on, boost_ready_at = False, None
            if boost_on:
                vp = max(vp, p.boost_vout)
            else:
                src = p.v_bat - 0.4 if path == "diode" else 0.0
                if vp > src:
                    vp = max(src, vp - (p.p_p4 / max(vp, 0.5)) * DT / p.c_p4)
                else:
                    vp = src
        # --- производные узлы ---
        vs += (v12 * k_div - vs) * DT / tau_s
        v3 = max(0.0, min(3.3, v5 - p.ldo_drop))
        vt = max(0.0, v3 - p.r23_drop) if v3 > 0 else 0.0

        out["v12"][i], out["v5"][i], out["vp4"][i] = v12, v5, vp
        out["vs"][i], out["v3"][i], out["vt"][i] = vs, v3, vt
        flags["boost"][i], flags["p4"][i], flags["amp"][i] = boost_on, vp >= p.p4_min, amp_on

    return Trace(t, out["v12"], out["v5"], out["vp4"], out["vs"], out["v3"], out["vt"],
                 flags["boost"], flags["p4"], flags["amp"])

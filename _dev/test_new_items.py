"""新料描述补全回归测试（不启动 KiCad）。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins"))

import erp_config  # noqa: E402
import erp_match  # noqa: E402

CFG = erp_config.Config(path=Path(tempfile.mkdtemp(prefix="erp-new-")) / "config.json")


def _component(ref: str, value: str, footprint: str, lib_id: str) -> erp_match.Component:
    return erp_match.analyze_component(erp_match.Component(
        file="x", uuid="u", reference=ref, value=value,
        footprint=footprint, lib_id=lib_id,
    ), CFG)


def main() -> int:
    # Value 明确写 3W 时，新料描述不能用 2512 的默认 1W 覆盖。
    resistor = _component(
        "RS202", "5mR 1% 3W (待热验证/定料)",
        "Resistor_SMD:R_Shunt_Vishay_WSK2512_6332Metric_T1.19mm",
        "Device:R_Shunt",
    )
    _, desc = erp_match.build_new_item(resistor, CFG)
    assert ",3W," in desc and ",1W," not in desc, desc

    # Value 没写功率时，仍按封装补默认值。
    resistor = _component(
        "R1", "22k 1W", "Resistor_SMD:R_2512_6332Metric", "Device:R",
    )
    _, desc = erp_match.build_new_item(resistor, CFG)
    assert ",1W," in desc, desc

    # THT 电解：Footprint 没高度时只写确定的直径和脚距，高度留空。
    elec = _component(
        "C218", "330uF/35V Poly",
        "Capacitor_THT:CP_Radial_D10.0mm_P5.00mm", "Device:C_Polarized",
    )
    assert elec.electrolytic_diameter == 10
    assert elec.electrolytic_height is None
    assert elec.electrolytic_pitch == 5
    rule, display = erp_match.canonical_new_rule(elec)
    assert rule == "插件电解电容" and display == "插件电解电容"
    _, desc = erp_match.build_new_item(elec, CFG)
    assert "10*Xmm,F=5mm" in desc and "高度" not in desc, desc
    assert "±20%" in desc, desc

    elec = _component(
        "C212", "220uF/100V Low-ESR",
        "Capacitor_THT:CP_Radial_D12.5mm_P5.00mm", "Device:C_Polarized",
    )
    _, desc = erp_match.build_new_item(elec, CFG)
    assert "12.5*Xmm,F=5mm" in desc and "高度" not in desc, desc

    # Value 明确写高度时直接使用确定尺寸。
    elec = _component(
        "C2", "220uF/100V 12.5x25mm",
        "Capacitor_THT:CP_Radial_D12.5mm_P5.00mm", "Device:C_Polarized",
    )
    _, desc = erp_match.build_new_item(elec, CFG)
    assert "12.5*25mm,F=5mm" in desc, desc

    print("new item description regression tests: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""测试点过滤回归测试（不启动 KiCad）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins"))

import erp_match  # noqa: E402


def _comp(reference: str, lib_id: str = "Device:R", value: str = "10K",
          footprint: str = "Resistor_SMD:R_0603_1608Metric",
          description: str = "Resistor") -> erp_match.Component:
    return erp_match.analyze_component(erp_match.Component(
        file="test.kicad_sch",
        uuid="u1",
        reference=reference,
        value=value,
        footprint=footprint,
        lib_id=lib_id,
        description=description,
    ), None)


def main() -> int:
    cases = [
        ("TP101", "Connector:TestPoint", "TP_HV_IN",
         "TestPoint:TestPoint_Pad_D1.5mm", "test point"),
        ("AE401", "Connector:TestPoint", "BLE_PCB_ANT",
         "TestPoint:TestPoint_Pad_D1.5mm", "test point"),
        ("X1", "MyLib:Pad", "TP_VBUS", "Custom:Test_Point", ""),
        ("X2", "MyLib:Probe", "PROBE", "Custom:Probe", "测试点"),
    ]
    for args in cases:
        comp = _comp(*args)
        assert comp.test_point is True, (args[0], comp.test_point)

    normal_cases = [
        ("R1", "Device:R", "10K", "Resistor_SMD:R_0603_1608Metric", "Resistor"),
        ("U1", "Power_Management:TP4056", "TP4056", "SOT-23-8", "Battery charger"),
    ]
    for args in normal_cases:
        comp = _comp(*args)
        assert comp.test_point is False, (args[0], comp.test_point)

    print("test point filter regression tests: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

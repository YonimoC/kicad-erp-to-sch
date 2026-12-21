"""电容硬约束、贴片电解和库名分类回归测试（不启动 KiCad）。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins"))

import erp_config  # noqa: E402
import erp_match  # noqa: E402
from erp_data import Material  # noqa: E402

CFG = erp_config.Config(path=Path(tempfile.mkdtemp(prefix="erp-match-")) / "config.json")


def _component(ref: str, value: str, footprint: str, lib_id: str,
               description: str = "") -> erp_match.Component:
    comp = erp_match.Component(
        file="test.kicad_sch",
        uuid="u1",
        reference=ref,
        value=value,
        footprint=footprint,
        lib_id=lib_id,
        description=description,
    )
    return erp_match.analyze_component(comp, CFG)


def _parsed(pn: str, name: str, spec: str, brand: str = "FH",
            stock: float = 100) -> erp_match.ParsedMaterial:
    return erp_match.parse_material(
        Material(pn=pn, name=name, spec=spec, brand=brand,
                 stock=stock, disabled=False),
        CFG,
    )


def main() -> int:
    # 显式耐压：16V 不能顶替 100V；100V 的另一种介质仍不能顶替 X7R。
    cap = _component(
        "C1", "10uF/100V X7R", "Capacitor_SMD:C_1210_3225Metric", "Device:C",
        "Unpolarized capacitor",
    )
    assert cap.kind == "C" and cap.voltage == 100 and cap.dielectric == "X7R"
    low_voltage = _parsed(
        "102099991", "贴片电容", "贴片电容,1210,10uF,16V,±20%,Y5V,FH",
    )
    wrong_dielectric = _parsed(
        "102099992", "贴片电容", "贴片电容,1210,10uF,100V,±20%,Y5V,FH",
    )
    good = _parsed(
        "102099993", "贴片电容", "贴片电容,1210,10uF,100V,±10%,X7R,FH",
    )
    assert not erp_match.material_fits(cap, low_voltage)
    assert not erp_match.material_fits(cap, wrong_dielectric)
    assert erp_match.material_fits(cap, good)

    # 贴片电解：识别 CP_Elec 尺寸，允许 8x10 对 ERP 的 8*10.5mm 标称差异。
    elec = _component(
        "C2", "220uF/25V", "Capacitor_SMD:CP_Elec_8x10",
        "Device:C_Polarized", "Polarized capacitor",
    )
    assert elec.kind == "C" and elec.electrolytic and elec.size == "8x10"
    elec_mat = _parsed(
        "102099994", "贴片电解电容",
        "贴片电解电容,220uF,35V,±20%,8*10.5mm,-40~+105℃,2000H,K.T",
        brand="K.T",
    )
    assert elec_mat.kind == "C" and elec_mat.electrolytic and elec_mat.size == "8x10.5"
    assert erp_match.material_fits(elec, elec_mat)

    small = _parsed(
        "102099995", "贴片电解电容",
        "贴片电解电容,220uF,35V,±20%,6.3*7.7mm,-40~+105℃,2000H,K.T",
        brand="K.T",
    )
    assert not erp_match.material_fits(elec, small)

    # 贴片电解尺寸只能来自 Footprint；Value 里写了 8x10 也不能顶替封装。
    no_footprint = _component(
        "C9", "220uF/25V Elec 8x10", "", "Device:C_Polarized",
        "Polarized capacitor",
    )
    assert no_footprint.electrolytic and no_footprint.size == ""
    assert not erp_match.material_fits(no_footprint, elec_mat)

    # 自定义库名/位号也不能绕过封装检查，即使 Value 不含任何尺寸文字。
    custom = _component(
        "CE9", "220uF/25V", "", "Custom:ECap",
        "Aluminum electrolytic capacitor",
    )
    assert custom.kind == "C" and custom.electrolytic and custom.size == ""
    assert not erp_match.material_fits(custom, elec_mat)

    # 电解电容的常见品牌不在 FH/国巨列表时，仍允许选择库存现有料。
    candidates = erp_match.build_candidates(elec, [elec_mat.material], CFG, [elec_mat])
    assert candidates
    assert erp_match.auto_select(candidates, CFG, "C") is None
    assert erp_match.auto_select(candidates, CFG, "C", allow_nonpreferred=True).pn == "102099994"
    assert erp_match.canonical_new_rule(elec)[0] == "贴片电解电容"

    # 普通 MLCC 不能拿电解电容料，反之亦然。
    mlcc = _component(
        "C3", "220uF/35V", "Capacitor_SMD:C_1210_3225Metric", "Device:C",
        "Unpolarized capacitor",
    )
    assert not erp_match.material_fits(mlcc, elec_mat)

    # 插件电解电容的旧能力不能被新规则破坏。
    tht = _component(
        "C4", "100uF/25V", "Capacitor_THT:CP_Radial_D8.0mm_P3.50mm",
        "Device:C_Polarized", "Polarized capacitor",
    )
    tht_mat = _parsed(
        "102099996", "插件电解电容",
        "插件电解电容,100uF,25V,±20%,8*12mm,F=3.5mm,-40~+105℃,2000H,AiSHi",
        brand="AiSHi",
    )
    assert tht.size == "D8"
    assert erp_match.material_fits(tht, tht_mat)
    wrong_diameter = _parsed(
        "102099997", "插件电解电容",
        "插件电解电容,100uF,25V,±20%,6.3*11mm,F=2.5mm,-40~+105℃,2000H,AiSHi",
        brand="AiSHi",
    )
    assert not erp_match.material_fits(tht, wrong_diameter)

    # 型号类库名中的 usb/battery/switch 不应再把 IC/二极管误判为 OTHER。
    for ref, lib_id, want in [
        ("D503", "Power_Protection:USBLC6-2SC6", "D"),
        ("U1", "Battery_Management:BQ25101", "IC"),
        ("U2", "Regulator_Switching:TPS61099", "IC"),
        ("U3", "Interface_USB:CH340C", "IC"),
    ]:
        comp = _component(ref, "MODEL", "Package_SO:SOIC-8", lib_id)
        assert comp.kind == want, (ref, comp.kind)

    connector = _component(
        "J1", "USB_C", "Connector_USB:USB_C_Receptacle", "Connector:USB_C_Receptacle",
    )
    assert connector.kind == ""

    print("matching constraint regression tests: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

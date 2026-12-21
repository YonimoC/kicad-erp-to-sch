"""扫描初始状态回归测试（使用 KiCad 自带 Python/wx 运行）。"""

from __future__ import annotations

import sys
import tempfile
from types import SimpleNamespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins"))

import erp_gui  # noqa: E402
import erp_config  # noqa: E402
import erp_match  # noqa: E402
from erp_data import Material  # noqa: E402


def _component(description: str = "", partnumber: str = "",
               value: str = "10K", dnp: bool = False) -> erp_match.Component:
    comp = erp_match.Component(
        file="test.kicad_sch",
        uuid="u1",
        reference="R1",
        value=value,
        footprint="Resistor_SMD:R_0603_1608Metric",
        lib_id="Device:R",
        description=description,
        partnumber=partnumber,
        dnp=dnp,
    )
    return erp_match.analyze_component(comp, None)


def _row(comp: erp_match.Component):
    return erp_gui.ErpToSchDialog._row_from_schematic(None, comp)


def main() -> int:
    # 匹配类别下拉：电阻、电容固定在前两位，空类别最后。
    ordered = sorted(["U", "C", "D", "R", "", "IC"],
                     key=erp_gui.match_kind_sort_key)
    assert ordered[:2] == ["R", "C"], ordered
    assert ordered[-1] == "", ordered

    # KiCad 自带的英文描述不能代替 PartNumber。
    row = _row(_component(description="Resistor"))
    assert row.status == "未匹配", row.status
    assert row.pn == "", row.pn
    assert row.description == "Resistor", row.description

    # 真正已有料号的元件仍进入核对流程，由后续 ERP 核对决定最终状态。
    row = _row(_component(description="Resistor", partnumber="101010674"))
    assert row.status == "已是最新", row.status
    assert row.pn == "101010674", row.pn

    # 既没有料号也没有描述，同样待匹配。
    row = _row(_component())
    assert row.status == "未匹配", row.status

    # DNP 的跳过逻辑不受影响。
    row = _row(_component(description="Resistor", dnp=True))
    assert row.status == "不上件跳过", row.status

    # 有正确料号但 Description 为空时，不能判为已是最新。
    cfg = erp_config.Config(path=Path(tempfile.mkdtemp(prefix="erp-status-")) / "config.json")
    material = Material(
        pn="101010674", name="贴片电阻",
        spec="贴片电阻,0603,10KΩ,±5%,1/10W,FH",
        brand="FH", stock=100, disabled=False,
    )
    parsed = [erp_match.parse_material(material, cfg)]
    comp = _component(description="", partnumber="101010674")
    comp.fields_hidden = {"PartNumber": True, "Description": True}
    row = _row(comp)
    row.members = [comp]
    dummy = SimpleNamespace(
        config=cfg, materials=[material], parsed_materials=parsed,
        matindex=erp_match.MaterialIndex(parsed), rows=[row],
        _desc_key=erp_gui.ErpToSchDialog._desc_key,
    )
    erp_gui.ErpToSchDialog._refresh_group_status(dummy, row)
    counts = erp_gui.ErpToSchDialog._verify_existing(dummy)
    assert row.status == "描述不符", row.status
    assert "缺少描述" in row.note, row.note
    assert counts["描述不符"] == 1, counts

    # 自定义电解电容符号、无 Footprint、Value 只有容值耐压：必须判缺少封装。
    elec = erp_match.analyze_component(erp_match.Component(
        file="x", uuid="u", reference="CE9", value="220uF/25V",
        footprint="", lib_id="Custom:ECap",
        description="Aluminum electrolytic capacitor",
    ), cfg)
    matched = erp_gui.ErpToSchDialog._match_component(dummy, elec)
    assert elec.kind == "C" and elec.electrolytic and elec.size == ""
    assert matched.status == "缺少封装" and matched.pn == "", (matched.status, matched.pn)

    print("scan status regression tests: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

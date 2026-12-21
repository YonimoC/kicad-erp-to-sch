"""DNP 状态解析回归测试（不启动 KiCad）。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins"))

import erp_match  # noqa: E402
import sch_sexpr  # noqa: E402


def _symbol(ref: str, value: str, dnp: str = "") -> str:
    dnp_line = f"\t\t(dnp {dnp})\n" if dnp else ""
    return f"""\t(symbol
\t\t(lib_id "Device:R")
\t\t(at 100 100 0)
\t\t(unit 1)
{dnp_line}\t\t(uuid "aaaaaaaa-0000-0000-0000-{ref.lower():0>12}")
\t\t(property "Reference" "{ref}" (at 0 0 0))
\t\t(property "Value" "{value}" (at 0 0 0))
\t\t(property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at 0 0 0))
\t)"""


SAMPLE = "(kicad_sch\n\t(version 20231120)\n" + "\n".join([
    _symbol("R1", "10K", "yes"),
    _symbol("R2", "10K", "no"),
    _symbol("R3", "DNP"),
    _symbol("R4", "10K"),
]) + "\n)\n"


def _component(symbol: sch_sexpr.Symbol) -> erp_match.Component:
    comp = erp_match.Component(
        file="test.kicad_sch",
        uuid=symbol.uuid,
        reference=symbol.reference,
        value=symbol.value,
        footprint=symbol.footprint,
        lib_id=symbol.lib_id,
        dnp=symbol.dnp,
    )
    return erp_match.analyze_component(comp, None)


def main() -> int:
    symbols = {s.reference: s for s in sch_sexpr.read_symbols(SAMPLE)}

    assert symbols["R1"].dnp is True, "应读取真实的 (dnp yes)"
    assert symbols["R2"].dnp is False, "(dnp no) 不应视为 DNP"
    assert symbols["R3"].dnp is False, "缺少 dnp 字段时默认为 False"
    assert symbols["R4"].dnp is False

    real_dnp = _component(symbols["R1"])
    assert real_dnp.do_not_place is True, "真实 DNP 即使 Value 是 10K 也必须跳过"

    disabled = _component(symbols["R2"])
    assert disabled.do_not_place is False and disabled.kind == "R"

    value_marker = _component(symbols["R3"])
    assert value_marker.do_not_place is True, "旧的 Value=DNP 写法应继续兼容"

    normal = _component(symbols["R4"])
    assert normal.do_not_place is False and normal.kind == "R"

    print("DNP regression tests: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""品牌优先级与旧配置迁移回归测试（不启动 KiCad）。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugins"))

import erp_config  # noqa: E402
import erp_match  # noqa: E402
from erp_data import Material  # noqa: E402


def _material(pn: str, brand: str) -> Material:
    return Material(
        pn=pn, name="贴片电容",
        spec=f"贴片电容,0603,100nF,50V,±10%,X7R,{brand}",
        brand=brand, stock=100, disabled=False,
    )


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="erp-brand-"))

    # 上一版中间配置应自动迁移回最终策略。
    old_path = tmp / "old.json"
    old_path.write_text(json.dumps({
        "preferred_brands": ["FH", "厚声", "YAGEO", "SUP", "SAMSUNG"],
        "fallback_brands": [],
    }, ensure_ascii=False), encoding="utf-8")
    cfg = erp_config.Config(path=old_path)
    assert cfg.get("preferred_brands") == ["FH", "厚声", "YAGEO", "国巨"]
    assert cfg.get("fallback_brands") == ["SUP"]

    # 用户自己排过的顺序不能被迁移覆盖。
    custom_path = tmp / "custom.json"
    custom_path.write_text(json.dumps({
        "preferred_brands": ["厚声", "FH"],
    }, ensure_ascii=False), encoding="utf-8")
    assert erp_config.Config(path=custom_path).get("preferred_brands") == ["厚声", "FH"]

    # 别名归一化与品牌等级。
    expected_rank = {
        "FH": 0, "风华": 0,
        "厚声": 1,
        "YAGEO": 2, "国巨": 2,
        "SUP": 100,
        "SAMSUNG": 1000, "三星": 1000, "Samsung Electro-Mechanics": 1000,
        "Chang": 1000,
    }
    for raw, want in expected_rank.items():
        brand = erp_match.normalize_brand(raw, cfg)
        assert erp_match._brand_rank(brand, cfg, "C") == want, (raw, brand)

    comp = erp_match.analyze_component(erp_match.Component(
        file="x", uuid="u", reference="C1", value="100nF",
        footprint="Capacitor_SMD:C_0603_1608Metric", lib_id="Device:C",
    ), cfg)
    ordered = ["FH", "厚声", "国巨", "SUP", "Samsung Electro-Mechanics"]
    supplies = [
        _material(f"1020999{i:02d}", brand)
        for i, brand in enumerate(ordered, 1)
    ]
    parsed = [erp_match.parse_material(m, cfg) for m in supplies]

    # 每删掉当前最高优先品牌，下一级就应成为最优。
    want_brands = ["FH", "厚声", "YAGEO", "SUP"]
    for index, want in enumerate(want_brands):
        # 按前缀保留当前等级及以下：删除前面更高优先级的品牌。
        removed = set(ordered[:index])
        active = [p for p in parsed if p.material.brand not in removed]
        candidates = erp_match.build_candidates(comp, [p.material for p in active], cfg, active)
        chosen = erp_match.auto_select(candidates, cfg, "C")
        assert chosen is not None and chosen.brand == want, (index, want, chosen.brand if chosen else None)

    # SAMSUNG 和其它品牌不自动选为最优；SUP 库存为 0 时也不选。
    for brand in ("Samsung Electro-Mechanics", "Chang"):
        other = erp_match.parse_material(_material("102099999", brand), cfg)
        candidates = erp_match.build_candidates(comp, [other.material], cfg, [other])
        assert erp_match.auto_select(candidates, cfg, "C") is None
    sup_zero = _material("102099998", "SUP")
    sup_zero.stock = 0
    sup_parsed = erp_match.parse_material(sup_zero, cfg)
    candidates = erp_match.build_candidates(comp, [sup_zero], cfg, [sup_parsed])
    assert erp_match.auto_select(candidates, cfg, "C") is None

    print("brand priority regression tests: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

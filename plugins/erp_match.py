"""元件 <-> ERP 物料匹配规则。

支持的类别
----------
* R   贴片电阻      ：Value + 封装尺寸（10K + 0603）
* C   贴片电容      ：Value + 封装尺寸（100nF + 0603）
* L   贴片电感      ：Value + 封装（0603 / 0630 / 0850 / 5.0*5.0*4.0mm）
* LED 发光二极管    ：封装尺寸（0603 / 2835 / 5050）+ 颜色
* D   贴片二极管    ：型号（SS14 …）
* IC  贴片集成电路  ：型号（LM358 / BS84B08A-3 …）
* Q   贴片三极管    ：型号（BC847C …）
* MOS 贴片 MOS 管   ：型号（AO3400A ……）

品牌策略（仅电阻/电容）
----------------------
FH(风华) > 厚声 > YAGEO(国巨) > SUP(仅库存>0) > 新建 FH 新料。
"""

from __future__ import annotations

import re
import unicodedata
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from erp_config import Config
from erp_data import Material

#: 物料解析缓存格式版本（ParsedMaterial 字段变动时 +1）
PARSE_CACHE_VERSION = 3

# --------------------------------------------------------------------------
# 正则
# --------------------------------------------------------------------------
#: 贴片尺寸
SIZE_RE = re.compile(r"(?<!\d)(0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)")

#: 常见封装
PACKAGE_RE = re.compile(
    r"(?<![A-Za-z0-9])("
    r"SOT-?\d{2,3}(?:-\d+)?|SOD-?\d{2,3}|"
    r"TSSOP-?\d+|SSOP-?\d+|MSOP-?\d+|SOP-?\d+|SOIC-?\d+|SO-?\d+|"
    r"QFN-?\d+|DFN-?\d+|LQFP-?\d+|TQFP-?\d+|QFP-?\d+|BGA-?\d+|"
    r"SC-?\d+(?:-\d+)?|SMA|SMB|SMC|DO-?\d+|TO-?\d+(?:-\d+)?|DIP-?\d+"
    r")",
    re.I,
)

_RES_COMPACT_RE = re.compile(r"^(\d+(?:\.\d+)?)([kKmMuU]?)(\d*)$")
_CAP_COMPACT_RE = re.compile(r"^(\d+(?:\.\d+)?)([pnuµμPNU])?(\d*)$")
_L_COMPACT_RE = re.compile(r"^(\d+(?:\.\d+)?)([pnuµmM]?)(\d*)$")
_RES_DECIMAL_RE = re.compile(r"^(\d+)R(\d+)$", re.I)
_TOL_RE = re.compile(r"±?\s*(\d+(?:\.\d+)?)\s*%")
_VOLT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*V(?![A-Za-z])")
_POWER_RE = re.compile(r"(\d+)\s*/\s*(\d+)\s*W", re.I)
_DIELECTRIC_RE = re.compile(r"(X7R|X5R|X6S|X6T|NPO|NP0|C0G|COG|Y5V|Z5U)", re.I)
_MODEL_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-/\+_]*$")
_FREQ_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([kKmMgG]?)\s*Hz", re.I)
_FREQ_SHORT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([kKmMgG])$")
#: 常见晶振封装尺寸（4 位代码）
CRYSTAL_SIZE_RE = re.compile(r"(?<!\d)(1612|2016|2520|3225|5032|7050|6035|8038)(?!\d)")

#: 贴片 LED 常见封装尺寸（含 2835 / 5050 等功率 LED）
LED_SIZE_RE = re.compile(
    r"(?<!\d)(0201|0402|0603|0805|1206|1210|1615|2016|2835|3014|3020|3030|"
    r"3528|3535|4014|5050|5630|5730|7030)(?!\d)"
)

#: 芯片类尺寸（电阻/电容/芯片电感），做电感封装识别时要排除
_CHIP_SIZE_SET = {"0201", "0402", "0603", "0805", "1206", "1210", "1812", "2010", "2512"}
_CRYSTAL_SIZE_SET = {"1612", "2016", "2520", "3225", "5032", "7050", "6035", "8038"}
#: 任意 4 位数字（电感封装代码 / 尺寸代码）
_SIZE_TOKEN_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)")
#: 外形尺寸写法 6.0*6.0*3.0mm / 5.0x5.0x4.0mm
_DIMENSION_RE = re.compile(
    r"(?<!\d)(\d+(?:\.\d+)?)\s*[*xX×]\s*(\d+(?:\.\d+)?)"
    r"(?:\s*[*xX×]\s*(\d+(?:\.\d+)?))?\s*(?:mm|MM|毫米)"
)

#: 电解电容外形尺寸：6.3x5.4 / 8×10.5mm / D10*10.2mm / φ8x12mm
_ELEC_SIZE_RE = re.compile(
    r"(?<!\d)(\d+(?:\.\d+)?)\s*[*xX×]\s*(\d+(?:\.\d+)?)"
)

#: LED 颜色（中文 / 英文写法 → 规范色名）；含裸色字，兼容“红绿双色”这种写法
_LED_COLOR_TABLE = (
    ("红", ("红", "Red")),
    ("绿", ("绿", "Green")),
    ("蓝", ("蓝", "Blue")),
    ("白", ("白", "White")),
    ("黄", ("黄", "Yellow", "Amber")),
    ("橙", ("橙", "Orange")),
    ("紫", ("紫", "Purple", "Violet")),
)

_UNIT_SCALE = {
    "p": 1e-12, "P": 1e-12,
    "n": 1e-9, "N": 1e-9,
    "u": 1e-6, "U": 1e-6,
    "µ": 1e-6, "μ": 1e-6,
}

#: 电阻单位倍率（小写 m 为毫欧，大写 M 为兆欧）
_RES_SCALE = {
    "k": 1e3, "K": 1e3,
    "M": 1e6,
    "m": 1e-3,
    "u": 1e-6, "U": 1e-6,
}

KIND_LABELS = {
    "R": "电阻",
    "C": "电容",
    "L": "电感",
    "X": "晶振",
    "XO": "有源晶振",
    "D": "二极管",
    "LED": "发光二极管",
    "IC": "芯片",
    "Q": "三极管",
    "MOS": "MOS管",
}

#: 插件封装前缀（第一版只匹配贴片）
THT_PACKAGES = ("DIP-", "TO-92", "TO-126", "TO-220", "TO-247", "TO-3")

#: 库名/封装名里出现这些字样也按插件处理
THT_HINTS = ("THT", "THROUGHHOLE", "PINHEADER", "PINSOCKET", "TERMINALBLOCK", "HC49")


def is_tht_footprint(footprint: str) -> bool:
    """判断是否为插件（THT）封装。"""
    footprint = footprint or ""
    if not footprint:
        return False
    library, _, name = footprint.partition(":")
    library_upper = library.upper()
    name_upper = name.upper()
    if "DIP" in library_upper or "DIP" in name_upper:
        return True
    if any(k in library_upper or k in name_upper for k in THT_HINTS):
        return True
    return name_upper.startswith(THT_PACKAGES)


# --------------------------------------------------------------------------
# 数值解析
# --------------------------------------------------------------------------
def extract_size(text: str) -> str:
    m = SIZE_RE.search(text or "")
    return m.group(1) if m else ""


def extract_electrolytic_size(text: str) -> str:
    """提取贴片电解电容直径×高度，返回规范化文本（如 6.3x5.4）。"""
    m = _ELEC_SIZE_RE.search(text or "")
    if not m:
        return ""
    try:
        diameter, height = float(m.group(1)), float(m.group(2))
    except ValueError:
        return ""
    if diameter <= 0 or height <= 0:
        return ""
    return f"{diameter:g}x{height:g}"


def extract_electrolytic_diameter(text: str) -> float:
    """从插件电解 Footprint 读取直径，如 CP_Radial_D10.0mm_P5.00mm → 10.0。"""
    m = re.search(r"(?:^|[_:])(?:D|Φ|φ)\s*(\d+(?:\.\d+)?)\s*mm",
                  text or "", re.I)
    if not m:
        return 0.0
    try:
        return float(m.group(1))
    except ValueError:
        return 0.0


def extract_electrolytic_pitch(text: str) -> float:
    """从插件电解 Footprint 读取脚距，如 ..._P5.00mm → 5.0。"""
    m = re.search(r"(?:^|[_:])P\s*(\d+(?:\.\d+)?)\s*mm", text or "", re.I)
    if not m:
        return 0.0
    try:
        return float(m.group(1))
    except ValueError:
        return 0.0


def _is_electrolytic_text(text: str) -> bool:
    """名称/封装/描述是否明确表示电解电容。"""
    raw = text or ""
    low = raw.lower()
    if any(k in low for k in ("cp_elec", "cp_radial", "electrolytic",
                              "aluminum", "aluminium")):
        return True
    if "电解" in raw:
        return True
    return bool(re.search(r"\belec\b", low))


def _electrolytic_size_matches(a: str, b: str) -> bool:
    """比较封装标称尺寸；允许高度标称 0.5~0.7mm 的常见差异。"""
    ma = re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", a or "")
    mb = re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", b or "")
    if not ma or not mb:
        return False
    da, ha = float(ma.group(1)), float(ma.group(2))
    db, hb = float(mb.group(1)), float(mb.group(2))
    diameter_ok = abs(da - db) <= max(0.2, 0.02 * max(da, db))
    height_ok = abs(ha - hb) <= max(0.6, 0.06 * max(ha, hb))
    return diameter_ok and height_ok


def _tht_electrolytic_size_matches(comp_size: str, material_size: str) -> bool:
    """插件电解 Footprint 通常只有直径，ERP 规格为 直径×高度。"""
    m_comp = re.fullmatch(r"D(\d+(?:\.\d+)?)", comp_size or "")
    m_mat = re.fullmatch(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", material_size or "")
    if not m_comp or not m_mat:
        return False
    comp_d = float(m_comp.group(1))
    mat_d = float(m_mat.group(1))
    return abs(comp_d - mat_d) <= max(0.2, 0.02 * max(comp_d, mat_d))


def extract_led_size(text: str) -> str:
    """LED 封装尺寸：支持 0603 这类贴片尺寸和 2835/5050 这类功率 LED 封装。"""
    m = LED_SIZE_RE.search(text or "")
    if m:
        return m.group(1)
    return extract_size(text)


def _decode_inductor_code(token: str) -> set:
    """把 4 位电感封装代码解成 (宽 mm, 高 mm) 的候选集合。

    三种常见写法都支持：`4030` = 4.0×3.0mm、`0630` = 6.0×3.0mm、`1050` = 10×5.0mm。
    """
    dims = set()
    token = (token or "").strip()
    if len(token) != 4 or not token.isdigit():
        return dims
    head, tail = token[:2], token[2:]
    dims.add((round(int(head) / 10.0, 1), round(int(tail) / 10.0, 1)))
    if head.startswith("0") or int(head) >= 10:
        dims.add((round(float(int(head)), 1), round(int(tail) / 10.0, 1)))
    return dims


def inductor_dimensions(text: str) -> set:
    """功率电感外形尺寸集合（(宽, 高) mm），识别不出返回空集合。"""
    text = text or ""
    m = _DIMENSION_RE.search(text)
    if m:
        width = float(m.group(1))
        height = float(m.group(3) or m.group(2))
        return {(round(width, 1), round(height, 1))}
    dims = set()
    for token in _SIZE_TOKEN_RE.findall(text):
        if token in _CHIP_SIZE_SET or token in _CRYSTAL_SIZE_SET:
            continue
        dims |= _decode_inductor_code(token)
    return dims


def extract_inductor_size(text: str) -> str:
    """功率电感封装代码：0630 / 0850 / 1050，或从 6.0*6.0*3.0mm 换算。

    封装名里同时有芯片尺寸（如 `L_0603_1608Metric`）时，优先用芯片尺寸 0603。
    """
    text = text or ""
    chip = extract_size(text)
    if chip:
        return chip
    for token in _SIZE_TOKEN_RE.findall(text):
        if token in _CHIP_SIZE_SET or token in _CRYSTAL_SIZE_SET:
            continue
        if _decode_inductor_code(token):
            return token
    m = _DIMENSION_RE.search(text)
    if m:
        width = float(m.group(1))
        height = float(m.group(3) or m.group(2))
        if width >= 1 and height >= 0.5:
            return f"{int(round(width * 10)):02d}{int(round(height * 10)):02d}"
    return ""


def led_color(text: str) -> str:
    """识别 LED 颜色（红/绿/蓝/白/黄/橙/紫），识别不出返回空串。"""
    colours = led_colors(text)
    return next(iter(colours), "")


def led_colors(text: str) -> frozenset:
    """识别 LED 涉及的所有颜色（双色 LED 会返回两个）。"""
    upper = (text or "").upper()
    found = set()
    for colour, words in _LED_COLOR_TABLE:
        for word in words:
            if word.isascii():
                if re.search(r"(?<![A-Z])" + re.escape(word.upper()) + r"(?![A-Z])", upper):
                    found.add(colour)
                    break
            elif word in (text or ""):
                found.add(colour)
                break
    # “翠绿” 同时含“绿”，已按表顺序处理
    return frozenset(found)


def normalize_package(raw: str) -> str:
    if not raw:
        return ""
    text = raw.upper().replace(" ", "")
    m = re.match(r"^(SOT|SOD|SOIC|SO|SOP|SSOP|TSSOP|MSOP|QFN|DFN|LQFP|TQFP|QFP|BGA|SC|DO|TO|DIP)-?(\d.*)$", text)
    return f"{m.group(1)}-{m.group(2)}" if m else text


def extract_package(text: str) -> str:
    m = PACKAGE_RE.search(text or "")
    return normalize_package(m.group(1)) if m else ""


def package_equal(a: str, b: str) -> bool:
    if not a or not b:
        return False
    a, b = a.upper(), b.upper()
    if a == b:
        return True
    return a.startswith(b + "-") or b.startswith(a + "-")


def _normalize_decimal_comma(text: str) -> str:
    return re.sub(r"(\d),(\d)", r"\1.\2", text)


def _res_multiplier(unit: str) -> float:
    return _RES_SCALE.get(unit, 1.0)


def _parse_compact_resistance(token: str) -> Optional[float]:
    t = _normalize_decimal_comma((token or "").strip())
    if not t:
        return None
    t = t.replace("Ω", "").replace("ω", "")
    t = re.sub(r"(?i)ohms?$", "", t)
    # 0R026 / 4R7：字母 R 当小数点
    decimal = _RES_DECIMAL_RE.match(t)
    if decimal:
        try:
            return float(f"{decimal.group(1)}.{decimal.group(2)}")
        except ValueError:
            return None
    # 26mR：末尾 R 只是单位符号，去掉后再看倍率
    if len(t) > 1 and t[-1] in "Rr":
        t = t[:-1]
    m = _RES_COMPACT_RE.match(t)
    if not m:
        return None
    whole, unit, frac = m.group(1), m.group(2), m.group(3)
    try:
        base = float(f"{whole}.{frac}") if frac else float(whole)
    except ValueError:
        return None
    return base * _res_multiplier(unit or "")


def parse_resistance(text: str) -> Optional[float]:
    """从描述里解析阻值（欧姆）。"""
    if not text:
        return None
    if "Ω" in text or "ω" in text:
        for m in re.finditer(r"([^\s,，;；()（）]+?)\s*[Ωω]", text):
            value = _parse_compact_resistance(m.group(1))
            if value is not None:
                return value
        return None
    stripped = text.strip()
    value = _parse_compact_resistance(stripped)
    if value is not None:
        return value
    first = re.split(r"[\s,，;；]+", stripped)[0]
    return _parse_compact_resistance(first)


def _parse_compact_capacitance(token: str) -> Optional[float]:
    t = _normalize_decimal_comma((token or "").strip()).replace("µ", "u").replace("μ", "u")
    if not t:
        return None
    if t[-1:] in ("F", "f"):
        t = t[:-1]
    m = _CAP_COMPACT_RE.match(t)
    if not m:
        return None
    whole, unit, frac = m.group(1), m.group(2), m.group(3)
    try:
        base = float(f"{whole}.{frac}") if frac else float(whole)
    except ValueError:
        return None
    if unit:
        return base * _UNIT_SCALE.get(unit, 1.0)
    return base if token.strip()[-1:] in ("F", "f") else None


def parse_capacitance(text: str) -> Optional[float]:
    """从描述里解析容值（法拉）。"""
    if not text:
        return None
    for m in re.finditer(r"([^\s,，;；()（）]+?)F\b", text, re.I):
        value = _parse_compact_capacitance(m.group(1) + "F")
        if value is not None:
            return value
    for m in re.finditer(r"([^\s,，;；()（）]+?)\s*F(?![A-Za-z])", text):
        value = _parse_compact_capacitance(m.group(1))
        if value is not None:
            return value
    stripped = text.strip()
    m = _CAP_COMPACT_RE.match(stripped.replace("µ", "u").replace("μ", "u"))
    if m and m.group(2):
        return _parse_compact_capacitance(stripped)
    return None


def _parse_compact_inductance(token: str) -> Optional[float]:
    """10uH / 4u7 / 100nH / 2m2 → 亨利。"""
    t = _normalize_decimal_comma((token or "").strip()).replace("µ", "u").replace("μ", "u")
    if not t:
        return None
    if t[-1:] in ("H", "h"):
        t = t[:-1]
    m = _L_COMPACT_RE.match(t)
    if not m:
        return None
    whole, unit, frac = m.group(1), m.group(2), m.group(3)
    try:
        base = float(f"{whole}.{frac}") if frac else float(whole)
    except ValueError:
        return None
    scale = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "M": 1e-3}.get(unit or "", 1.0)
    return base * scale


def parse_inductance(text: str) -> Optional[float]:
    """从描述里解析感值（亨利）。"""
    if not text:
        return None
    for m in re.finditer(r"(\d+(?:\.\d+)?\s*[pnuµmM]?\d*)\s*[Hh](?![A-Za-z])", text):
        value = _parse_compact_inductance(m.group(1))
        if value is not None:
            return value
    return None


def parse_current(text: str) -> Optional[float]:
    """从描述里解析额定电流（安培），如 10uH/5A 里的 5。"""
    if not text:
        return None
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*A(?![A-Za-z])", text):
        try:
            return float(m.group(1))
        except ValueError:
            continue
    return None


def format_inductance(value: float) -> str:
    if value >= 1e-3:
        return f"{value * 1e3:g}mH"
    if value >= 1e-6:
        return f"{value * 1e6:g}uH"
    return f"{value * 1e9:g}nH"


def parse_frequency(text: str) -> Optional[float]:
    """从描述/数值里解析频率（Hz）：8MHz / 32.768kHz / 8M。"""
    if not text:
        return None
    scale = {"k": 1e3, "m": 1e6, "g": 1e9}
    for m in _FREQ_RE.finditer(text):
        try:
            base = float(m.group(1))
        except ValueError:
            continue
        unit = (m.group(2) or "").lower()
        return base * scale.get(unit, 1.0)
    short = _FREQ_SHORT_RE.match((text or "").strip())
    if short:
        try:
            base = float(short.group(1))
        except ValueError:
            return None
        return base * scale.get(short.group(2).lower(), 1.0)
    return None


def format_frequency(value: float) -> str:
    if value >= 1e6:
        return f"{value / 1e6:g}MHz"
    if value >= 1e3:
        return f"{value / 1e3:g}kHz"
    return f"{value:g}Hz"


def extract_crystal_size(text: str) -> str:
    m = CRYSTAL_SIZE_RE.search(text or "")
    return m.group(1) if m else ""


def parse_tolerance(text: str) -> Optional[float]:
    if not text:
        return None
    m = _TOL_RE.search(text)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


def parse_voltage(text: str) -> Optional[float]:
    if not text:
        return None
    m = _VOLT_RE.search(text)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


def parse_power(text: str) -> str:
    if not text:
        return ""
    m = _POWER_RE.search(text)
    if m:
        return f"{m.group(1)}/{m.group(2)}W"
    m = re.search(r"(\d+(?:\.\d+)?)\s*W(?![A-Za-z])", text)
    return f"{m.group(1)}W" if m else ""


def parse_dielectric(text: str) -> str:
    if not text:
        return ""
    m = _DIELECTRIC_RE.search(text)
    if not m:
        return ""
    return {"NP0": "NPO", "COG": "C0G"}.get(m.group(1).upper(), m.group(1).upper())


def format_resistance(value: float) -> str:
    if value == 0:
        return "0Ω"
    if value >= 1e6:
        return f"{value / 1e6:g}MΩ"
    if value >= 1e3:
        return f"{value / 1e3:g}KΩ"
    if value < 1:
        return f"{value * 1e3:g}mΩ"
    return f"{value:g}Ω"


def format_capacitance(value: float) -> str:
    if value >= 1e-6:
        return f"{value * 1e6:g}uF"
    if value >= 1e-9:
        return f"{value * 1e9:g}nF"
    return f"{value * 1e12:g}pF"


def format_tolerance(value: Optional[float]) -> str:
    return f"±{value:g}%" if value else ""


# --------------------------------------------------------------------------
# 型号
# --------------------------------------------------------------------------
def normalize_model(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


def search_normalize(text: str) -> str:
    """搜索用归一化：全角→半角，欧姆/微符号统一，再转大写。"""
    raw = unicodedata.normalize("NFKC", text or "")
    raw = raw.replace("\u2126", "\u03a9")            # 欧姆符号 → 希腊大写 Ω
    raw = raw.replace("\u00b5", "\u03bc")            # 微符号 → 希腊小写 μ
    raw = raw.replace("\u03c9", "\u03a9").replace("\u03bc", "\u03bc")
    return raw.upper()


def is_electronic_pn(pn: str) -> bool:
    """电子物料的料号：1 开头且 9 位（如 101010511）。

    搜索与自动匹配都只认这种料号，其它（5xxxxx 成品、13 位旧编码等）一律不参与。
    """
    code = (pn or "").strip()
    return len(code) == 9 and code.startswith("1") and code.isdigit()


def search_keyword(comp: "Component") -> str:
    """右键搜索 ERP 时的预填关键字：类别 + 大致封装 + Value/型号。

    电阻额外把阻值写成 ",100KΩ"（带逗号前缀）以便精确命中规格字段，
    避免搜 1KΩ 时把 5.1KΩ 也带出来。
    """
    kind = getattr(comp, "kind", "") or ""
    label = KIND_LABELS.get(kind, "")
    if kind in ("R", "C", "L", "X", "XO", "LED"):
        package = getattr(comp, "size", "") or getattr(comp, "package", "") or ""
    else:
        package = getattr(comp, "package", "") or getattr(comp, "size", "") or ""
    value = (getattr(comp, "model", "") or getattr(comp, "value", "") or "").strip()
    if kind == "LED":
        # ERP 里 LED 描述用中文色名（红光/绿光…）
        value = led_color(getattr(comp, "value", "") or "")
    if kind == "R":
        number = getattr(comp, "value_num", None)
        if number is None:
            number = parse_resistance(value)
        if number is not None:
            value = "," + format_resistance(number)
    parts = [p for p in (label, package, value) if p]
    if not parts:
        parts = [value] if value else []
    return " ".join(parts)


def _looks_like_model(token: str) -> bool:
    t = (token or "").strip()
    if len(t) < 4 or len(t) > 40:
        return False
    if not _MODEL_TOKEN_RE.match(t):
        return False
    if "." in t:
        return False
    if re.fullmatch(r"\d+(\.\d+)?[A-Za-z%]{1,2}", t):
        return False
    if not any(c.isalpha() for c in t) or not any(c.isdigit() for c in t):
        return False
    package = extract_package(t)
    if package and package.replace("-", "") == t.upper().replace("-", ""):
        return False
    return True


def extract_model_from_spec(spec: str) -> str:
    for token in re.split(r"[,，;；\s]+", spec or ""):
        if _looks_like_model(token):
            return token
    return ""


# --------------------------------------------------------------------------
# 物料解析
# --------------------------------------------------------------------------
@dataclass
class ParsedMaterial:
    material: Material
    kind: str = ""              # R / C / D / IC / Q / MOS
    mount: str = ""             # SMT / THT（贴片 / 插件）
    size: str = ""              # 0603…
    model: str = ""             # SS14 / LM358 / BC847C / AO3400A
    package: str = ""           # SOT-23 / SOD-123 / SOP-8
    value: Optional[float] = None
    tolerance: Optional[float] = None
    voltage: Optional[float] = None
    current: Optional[float] = None
    dielectric: str = ""
    power: str = ""
    brand: str = ""
    electrolytic: bool = False


def _material_mount(text: str) -> str:
    """从名称+描述判断是贴片还是插件。"""
    if "插件" in text and "贴片" not in text:
        return "THT"
    if "贴片" in text and "插件" not in text:
        return "SMT"
    low = text.lower()
    if "smd" in low:
        return "SMT"
    if any(k in low for k in ("hc-49", "hc49", "dip")):
        return "THT"
    return ""


def _classify_material(material: Material, mount: str = "") -> str:
    name = material.name or ""
    spec = material.spec or ""
    text = f"{name} {spec}"
    if not mount:
        mount = _material_mount(text)

    if "集成电路" in text or "集成块" in text or "芯片" in text:
        return "IC"
    if "热敏" in text or "可调" in text or "电位" in text or "采样" in text or "压敏" in text:
        return ""
    if "MOS" in name.upper() or "场效应" in text:
        return "MOS"
    if "三极管" in text:
        return "Q"
    if "发光" in text or "LED" in text.upper():
        return "LED"
    if "二极管" in text:
        return "D"
    if "有源" in text or "oscillator" in text.lower():
        return "XO"
    if "晶振" in text or "crystal" in text.lower():
        return "X"
    if "电感" in text and "共模" not in text and "磁珠" not in text:
        return "L"
    if "电阻" in text and "排阻" not in text and "合金" not in text:
        return "R"
    if "电容" in text:
        # 贴片钽电容仍不自动匹配；贴片/插件铝电解电容允许匹配
        if mount == "SMT" and "钽" in text:
            return ""
        return "C"
    return ""


def normalize_brand(raw: str, config: Config) -> str:
    aliases: Dict[str, str] = config.get("brand_aliases") or {}
    upper_map = {str(k).upper(): v for k, v in aliases.items() if str(k).isascii()}
    text = (raw or "").strip()
    if not text:
        return ""
    if text in aliases:
        return aliases[text]
    if text.upper() in upper_map:
        return upper_map[text.upper()]
    return text


def _brand_from_text(text: str, config: Config) -> str:
    aliases: Dict[str, str] = config.get("brand_aliases") or {}
    upper_text = text.upper()
    for key, value in aliases.items():
        if str(key).isascii():
            if re.search(r"(?<![A-Za-z])" + re.escape(str(key).upper()) + r"(?![A-Za-z])", upper_text):
                return value
        elif str(key) in text:
            return value
    return ""


def parse_material(material: Material, config: Config) -> ParsedMaterial:
    parsed = ParsedMaterial(material=material, brand=normalize_brand(material.brand, config))
    text = f"{material.name} {material.spec}"
    parsed.mount = _material_mount(text)
    parsed.kind = _classify_material(material, parsed.mount)
    if not parsed.brand:
        parsed.brand = _brand_from_text(text, config)

    parsed.size = extract_size(text) or extract_crystal_size(text)
    parsed.package = extract_package(material.spec) or extract_package(material.name)
    parsed.tolerance = parse_tolerance(material.spec)
    parsed.electrolytic = parsed.kind == "C" and _is_electrolytic_text(text)

    if parsed.kind == "L":
        # 功率电感常见封装 0630 / 0850 / 5.0*5.0*4.0mm
        parsed.size = extract_inductor_size(text) or parsed.size
    elif parsed.kind == "LED":
        parsed.size = extract_led_size(text) or parsed.size

    if parsed.kind == "R":
        value = parse_resistance(material.spec)
        if value is None:
            value = parse_resistance(material.name)
        parsed.value = value
        parsed.power = parse_power(material.spec)
    elif parsed.kind in ("X", "XO"):
        value = parse_frequency(material.spec)
        if value is None:
            value = parse_frequency(material.name)
        parsed.value = value
    elif parsed.kind == "L":
        value = parse_inductance(material.spec)
        if value is None:
            value = parse_inductance(material.name)
        parsed.value = value
        parsed.current = parse_current(material.spec)
    elif parsed.kind == "C":
        value = parse_capacitance(material.spec)
        if value is None:
            value = parse_capacitance(material.name)
        parsed.value = value
        parsed.voltage = parse_voltage(material.spec)
        parsed.dielectric = parse_dielectric(material.spec)
        if parsed.electrolytic:
            parsed.size = extract_electrolytic_size(text) or parsed.size
    elif parsed.kind in ("D", "IC", "Q", "MOS"):
        parsed.model = extract_model_from_spec(material.spec) or extract_model_from_spec(material.name)
        if not parsed.package:
            parsed.package = extract_package(material.spec)
    return parsed


# --------------------------------------------------------------------------
# 批量解析（带磁盘缓存：1.5 万条物料首次 0.9s，缓存后 ~0.1s）
# --------------------------------------------------------------------------
def _parsed_to_row(index: int, parsed: ParsedMaterial) -> list:
    return [index, parsed.kind, parsed.mount, parsed.size, parsed.model,
            parsed.package, parsed.value, parsed.tolerance, parsed.voltage,
            parsed.current, parsed.dielectric, parsed.power, parsed.brand,
            int(parsed.electrolytic)]


def _row_to_parsed(material: Material, row: Sequence) -> Optional[ParsedMaterial]:
    if not row:
        return None
    return ParsedMaterial(
        material=material,
        kind=row[1] or "",
        mount=row[2] or "",
        size=row[3] or "",
        model=row[4] or "",
        package=row[5] or "",
        value=row[6],
        tolerance=row[7],
        voltage=row[8],
        current=row[9],
        dielectric=row[10] or "",
        power=row[11] or "",
        brand=row[12] or "",
        electrolytic=bool(row[13]) if len(row) > 13 else False,
    )


def parse_materials(materials: Iterable[Material], config: Config,
                    cache_file: Optional[Path] = None) -> List[ParsedMaterial]:
    """批量解析物料；给了 cache_file 时优先读缓存，解析完写回。"""
    materials = list(materials)
    if cache_file is not None:
        try:
            if Path(cache_file).is_file():
                data = json.loads(Path(cache_file).read_text(encoding="utf-8"))
                rows = data.get("rows") or []
                if data.get("version") == PARSE_CACHE_VERSION and data.get("count") == len(materials):
                    parsed: List[ParsedMaterial] = []
                    for row in rows:
                        index = int(row[0])
                        if not 0 <= index < len(materials):
                            raise ValueError("cache index out of range")
                        item = _row_to_parsed(materials[index], row)
                        if item is not None:
                            parsed.append(item)
                    if parsed:
                        return parsed
        except Exception:  # noqa: BLE001  缓存坏了就重算
            pass

    parsed = []
    rows: List[list] = []
    for index, material in enumerate(materials):
        if material.disabled:
            continue
        item = parse_material(material, config)
        parsed.append(item)
        rows.append(_parsed_to_row(index, item))

    if cache_file is not None:
        try:
            Path(cache_file).parent.mkdir(parents=True, exist_ok=True)
            Path(cache_file).write_text(
                json.dumps({"version": PARSE_CACHE_VERSION, "count": len(materials), "rows": rows},
                           ensure_ascii=False),
                encoding="utf-8")
        except Exception:  # noqa: BLE001  写不进缓存不影响使用
            pass
    return parsed


# --------------------------------------------------------------------------
# 原理图元件
# --------------------------------------------------------------------------
@dataclass
class Component:
    file: str
    uuid: str
    reference: str
    value: str
    footprint: str
    lib_id: str
    kind: str = ""
    size: str = ""
    package: str = ""
    model: str = ""
    value_num: Optional[float] = None
    tolerance: Optional[float] = None
    #: 电容显式耐压（V）与介质；未写时为 None / ""
    voltage: Optional[float] = None
    dielectric: str = ""
    #: 是否为铝电解电容
    electrolytic: bool = False
    electrolytic_diameter: Optional[float] = None
    electrolytic_height: Optional[float] = None
    electrolytic_pitch: Optional[float] = None
    description: str = ""
    partnumber: str = ""
    #: "SMT" 贴片 / "THT" 插件
    mount: str = "SMT"
    #: 额定电流（电感等，单位 A）
    current: Optional[float] = None
    #: KiCad 元件实例是否勾选 DNP（独立的 dnp 字段）
    dnp: bool = False
    #: 不上件（KiCad 的 DNP 标记，或 Value 为 NC/DNP 等标记）
    do_not_place: bool = False
    #: 测试点不作为采购器件参与 ERP 匹配
    test_point: bool = False
    #: 属性是否已隐藏（False/缺失 表示会显示在原理图上）
    fields_hidden: Dict[str, bool] = field(default_factory=dict)

    def hidden(self, canonical: str) -> bool:
        """该字段是否隐藏（缺失字段视为隐藏）。"""
        return bool(self.fields_hidden.get(canonical, True))

    @property
    def label(self) -> str:
        return self.reference or self.uuid[:8]

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind or "其他")


def _looks_like_led(lib_id: str, value: str) -> bool:
    lib = (lib_id or "").lower()
    if "led" in lib or "发光" in (value or ""):
        return True
    text = (value or "").upper()
    return text.startswith("LED") or "_LED" in text


#: “不上件”的 Value 写法
NOPOP_VALUES = {"NC", "N/C", "DNP", "DNF", "DNI"}


def is_test_point(comp: Component) -> bool:
    """判断是否为测试点（兼容不同位号、符号库、封装和描述写法）。"""
    ref = (comp.reference or "").strip().upper()
    if re.match(r"^TP(?:\d|[_ -]|$)", ref):
        return True

    text = " ".join((comp.lib_id, comp.footprint, comp.value, comp.description))
    text = re.sub(r"[\s_:./-]+", "", text).casefold()
    return "testpoint" in text or "测试点" in text


#: 库名里出现这些字样 → 明确不是电阻/电容/芯片等（不参与自动匹配）。
#: 不收录 usb / battery / switch 这类过宽片段：它们也会出现在 IC 库名中
#: （如 Interface_USB、Battery_Management、Regulator_Switching）。
OTHER_LIB_HINTS = (
    "connector", "jack", "header", "socket", "terminal", "pinheader",
    "relay", "buzzer", "fuse", "mounting",
    "testpoint", "net_tie", "jumper", "screw",
)


def _kind_from_lib(lib_low: str) -> str:
    """根据库名判断元件类别；返回 "" 表示无法判断，"OTHER" 表示明确不匹配。"""
    if not lib_low:
        return ""
    if any(k in lib_low for k in OTHER_LIB_HINTS):
        return "OTHER"
    if "led" in lib_low:
        return "LED"
    if any(k in lib_low for k in ("oscillator", "tcxo", "vctcxo")):
        return "XO"
    if any(k in lib_low for k in ("crystal", "resonator", "xtal")):
        return "X"
    if any(k in lib_low for k in ("mosfet", "nmos", "pmos", "transistor_fet")):
        return "MOS"
    if re.search(r"(^|:)(mos|fet)(_|$)", lib_low) or "mos" in lib_low or "fet" in lib_low:
        return "MOS"
    if "transistor" in lib_low or re.search(r"(^|:)q(_|$)", lib_low):
        return "Q"
    if "diode" in lib_low or re.search(r"(^|:)d(_|$)", lib_low) or "bridge" in lib_low:
        return "D"
    if "inductor" in lib_low or "ferrite" in lib_low or re.search(r"(^|:)l(_|$)", lib_low):
        return "L"
    if "resistor" in lib_low or re.search(r"(^|:)r(_|$)", lib_low):
        return "R"
    if "capacitor" in lib_low or re.search(r"(^|:)c(_|$)", lib_low):
        return "C"
    return ""


def analyze_component(comp: Component, config: Config) -> Component:
    """补全类别 / 尺寸 / 封装 / 数值 / 型号。"""
    ref = (comp.reference or "").upper()
    if not ref or ref.startswith("#"):
        return comp

    lib = comp.lib_id or ""
    lib_low = lib.lower()
    text = f"{lib_low} {comp.footprint} {comp.value}".lower()
    prefix_match = re.match(r"([A-Z]+)", ref)
    prefix = prefix_match.group(1) if prefix_match else ""

    # 尺寸/封装/容差对任何类别都先填好（未自动匹配的元件也能一键生成描述）
    comp.size = extract_size(comp.footprint) or extract_size(comp.value)
    comp.package = extract_package(comp.footprint) or extract_package(comp.value)
    comp.tolerance = parse_tolerance(comp.value)
    comp.mount = "THT" if is_tht_footprint(comp.footprint) else "SMT"
    comp.electrolytic = _is_electrolytic_text(
        f"{lib} {comp.footprint} {comp.value} {comp.description}"
    )

    # KiCad 实例上的 DNP 与 Value 里的 NC/DNP 等标记都表示不上件。
    # 前者是真实属性，后者保留用于兼容旧图纸/习惯写法。
    comp.do_not_place = bool(comp.dnp or (comp.value or "").strip().upper() in NOPOP_VALUES)
    comp.test_point = is_test_point(comp)
    if comp.do_not_place or comp.test_point:
        return comp

    kind = _kind_from_lib(lib_low)
    if not kind and comp.electrolytic:
        # 自定义电解电容符号可能没有标准的 C 位号或 Capacitor 库名。
        # 先归入电容，避免掉到“按 Value 通用匹配”而绕过封装检查。
        kind = "C"
    if kind == "OTHER":
        return comp  # 连接器/开关等不自动匹配

    if not kind:
        # 库名看不出类别时，退回按位号前缀判断
        if prefix.startswith("LED"):
            kind = "LED"
        elif prefix.startswith("R"):
            if any(k in text for k in ("potentiometer", "thermistor", "network", "r_pack")):
                return comp
            kind = "R"
        elif prefix.startswith(("C", "EC")):
            kind = "C"
        elif prefix.startswith("L"):
            kind = "L"
        elif prefix.startswith("D"):
            if _looks_like_led(lib, comp.value):
                kind = "LED"
            else:
                kind = "D"
        elif prefix.startswith(("Q", "T")):
            kind = "MOS" if any(k in lib_low for k in ("mos", "fet", "nmos", "pmos")) else "Q"
        elif prefix.startswith("U") or prefix.startswith("IC"):
            kind = "IC"
        else:
            return comp

    comp.kind = kind
    if kind in ("X", "XO"):
        comp.size = extract_crystal_size(comp.footprint) or comp.size
    elif kind == "L":
        # 功率电感封装：L_0630 / Inductor_SMD:L_0850，或 6.0*6.0*3.0mm
        comp.size = (extract_inductor_size(comp.footprint)
                     or extract_inductor_size(comp.value) or comp.size)
    elif kind == "LED":
        comp.size = (extract_led_size(comp.footprint)
                     or extract_led_size(comp.value) or comp.size)
        # LED 的 Value 通常是颜色（Red / 红光）或就是 LED，不算型号
        value = (comp.value or "").strip()
        comp.model = "" if (led_color(value) or value.upper() in ("LED", "")) else value

    if kind == "R":
        comp.value_num = parse_resistance(comp.value)
    elif kind == "C":
        comp.value_num = parse_capacitance(comp.value)
        comp.voltage = parse_voltage(comp.value)
        comp.dielectric = parse_dielectric(comp.value)
        if comp.electrolytic and comp.mount == "SMT":
            # 贴片电解必须从 Footprint 读取外径×高度；不能拿 Value 里的文字
            # 代替封装，否则没填封装的器件也会被错误匹配。
            comp.size = extract_electrolytic_size(comp.footprint)
        elif comp.electrolytic and comp.mount == "THT":
            # 插件电解 Footprint 常见 CP_Radial_D10.0mm_P5.00mm，只标直径。
            diameter = extract_electrolytic_diameter(comp.footprint)
            comp.size = f"D{diameter:g}" if diameter else ""
            if diameter:
                comp.electrolytic_diameter = diameter
                comp.electrolytic_pitch = extract_electrolytic_pitch(comp.footprint) or None
                height = 0.0
                value_size = extract_electrolytic_size(comp.value)
                match = re.fullmatch(
                    r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", value_size or "",
                )
                if match:
                    value_d, value_h = float(match.group(1)), float(match.group(2))
                    if abs(value_d - diameter) <= max(0.2, 0.02 * max(value_d, diameter)):
                        height = value_h
                comp.electrolytic_height = height or None
    elif kind == "L":
        comp.value_num = parse_inductance(comp.value)
        comp.current = parse_current(comp.value)
    elif kind in ("X", "XO"):
        comp.value_num = parse_frequency(comp.value)
    elif kind == "LED":
        pass  # 型号已经在上面按 LED 规则处理（颜色/纯 LED 不算型号）
    else:
        comp.model = (comp.value or "").strip()
    return comp


# --------------------------------------------------------------------------
# 候选与选择
# --------------------------------------------------------------------------
@dataclass
class Candidate:
    parsed: ParsedMaterial
    brand_rank: int = 9999

    @property
    def material(self) -> Material:
        return self.parsed.material

    @property
    def pn(self) -> str:
        return self.material.pn

    @property
    def description(self) -> str:
        return self.material.spec

    @property
    def brand(self) -> str:
        return self.parsed.brand


def _num_equal(a: float, b: float) -> bool:
    if a == 0 or b == 0:
        return abs(a - b) <= 1e-12
    return abs(a - b) <= max(abs(a), abs(b)) * 1e-6


def _brand_rank(brand: str, config: Config, kind: str) -> int:
    preferred = [str(b).upper() for b in (config.get("preferred_brands") or [])]
    fallback = [str(b).upper() for b in (config.get("fallback_brands") or [])]
    b = (brand or "").upper()
    if not b:
        return 500 if kind not in ("R", "C") else 1000
    if b in preferred:
        return preferred.index(b)
    if b in fallback:
        return 100 + fallback.index(b)
    return 1000


def _tolerance_rank(tol: Optional[float], want: Optional[float], kind: str,
                    config: Config) -> int:
    if want:
        return 0 if (tol is not None and abs(tol - want) < 1e-9) else 1
    order = ("resistor_tolerance_priority" if kind == "R" else "capacitor_tolerance_priority")
    values: List[float] = []
    for v in (config.get(order) or []):
        try:
            values.append(float(v))
        except (TypeError, ValueError):
            continue
    if tol is None:
        return len(values) + 1
    for i, v in enumerate(values):
        if abs(tol - v) < 1e-9:
            return i
    return len(values)


def _dielectric_rank(dielectric: str, kind: str, config: Config) -> int:
    if kind != "C":
        return 0
    order = [str(v).upper() for v in (config.get("capacitor_dielectric_priority") or [])]
    d = (dielectric or "").upper()
    if not d:
        return len(order) + 1
    return order.index(d) if d in order else len(order)


def _inductor_size_conflict(a: str, b: str) -> bool:
    """电感封装是否矛盾。

    两侧都认得出尺寸时：尺寸集合相交则视为一致；
    认不出尺寸但代码不同（如 0603 芯片电感 vs 4030 功率电感）也算矛盾。
    """
    if not a or not b:
        return False
    if a == b:
        return False
    dims_a = inductor_dimensions(a)
    dims_b = inductor_dimensions(b)
    if not dims_a or not dims_b:
        return True
    return not (dims_a & dims_b)


def _inductor_size_rank(comp_size: str, material_size: str) -> int:
    """0 = 尺寸对得上，1 = 物料没写尺寸，2 = 尺寸不符。"""
    if not material_size:
        return 1
    return 2 if _inductor_size_conflict(comp_size, material_size) else 0


def _material_matches(comp: Component, parsed: ParsedMaterial) -> bool:
    if not parsed.kind or parsed.kind != comp.kind:
        return False
    # 贴片/插件必须是同一类，避免把插件料用到贴片元件上
    if parsed.mount:
        if comp.mount and parsed.mount != comp.mount:
            return False
    elif comp.mount == "THT":
        # 物料没写贴片/插件时按贴片处理，插件元件不套用
        return False
    material = parsed.material

    if comp.kind == "R":
        if comp.size and parsed.size and comp.size != parsed.size:
            return False
        if comp.value_num is None or parsed.value is None:
            return False
        return _num_equal(parsed.value, comp.value_num)

    if comp.kind == "C":
        if comp.electrolytic != parsed.electrolytic:
            return False
        if comp.electrolytic and comp.mount == "SMT":
            # 贴片电解按直径×高度匹配；ERP 常写 8*10.5mm，而 KiCad 封装
            # 标称 CP_Elec_8x10，允许常见的标称差异。
            if not (comp.size and parsed.size
                    and _electrolytic_size_matches(comp.size, parsed.size)):
                return False
        elif comp.electrolytic and comp.mount == "THT":
            if not (comp.size and parsed.size
                    and _tht_electrolytic_size_matches(comp.size, parsed.size)):
                return False
        elif comp.size and parsed.size and comp.size != parsed.size:
            return False
        if comp.value_num is None or parsed.value is None:
            return False
        if not _num_equal(parsed.value, comp.value_num):
            return False
        if comp.voltage is not None:
            # 显式耐压是硬约束：更高耐压可用，未知或更低耐压不可用。
            if parsed.voltage is None or parsed.voltage + 1e-9 < comp.voltage:
                return False
        if comp.dielectric and (parsed.dielectric or "").upper() != comp.dielectric.upper():
            # 显式写了 X7R/NPO/C0G 等介质时，不能用另一种介质替代。
            return False
        return True

    if comp.kind in ("X", "XO"):
        if comp.size and parsed.size and comp.size != parsed.size:
            return False
        if comp.value_num is None or parsed.value is None:
            return False
        return _num_equal(parsed.value, comp.value_num)

    if comp.kind == "L":
        if _inductor_size_conflict(comp.size, parsed.size):
            return False
        if comp.value_num is None or parsed.value is None:
            return False
        if not _num_equal(parsed.value, comp.value_num):
            return False
        # 物料额定电流低于元件需求时排除（任一侧未知则不比较）
        if comp.current and parsed.current and parsed.current + 1e-9 < comp.current:
            return False
        return True

    # 发光二极管：按封装尺寸 + 颜色匹配（两侧都要认得出尺寸，避免错配插件灯）
    if comp.kind == "LED":
        if not comp.size or not parsed.size:
            return False
        led_comp = extract_led_size(comp.size)
        led_mat = extract_led_size(parsed.size)
        if not (led_comp and led_mat and led_comp == led_mat):
            return False
        colour_comp = led_colors(comp.value)
        colour_mat = led_colors(f"{material.name} {material.spec}")
        if colour_comp and colour_mat and not (colour_comp & colour_mat):
            return False
        return True

    # 二极管 / IC / 三极管 / MOS：按型号匹配
    if not comp.model:
        return False
    needle = normalize_model(comp.model)
    if len(needle) < 3:
        return False
    haystack = normalize_model(material.spec) + "|" + normalize_model(material.name)
    return needle in haystack


def material_fits(comp: Component, parsed: ParsedMaterial) -> bool:
    """公开接口：这份物料是否适配该元件（与自动匹配同一套规则）。"""
    return _material_matches(comp, parsed)


#: 数值分桶精度（保留 9 位小数，避免浮点直接相等比较）
def _bucket_value(value: Optional[float]) -> Optional[int]:
    return None if value is None else int(round(value * 1e9))


class MaterialIndex:
    """物料索引：把物料按「类别 + 贴片/插件 + 数值或封装」预先分桶。

    物料表有上万条时，每行都全表比较会很慢（1.5 万 × 300 行 ≈ 1.5s）；
    建一次索引后每行只在自己那个桶里比较（几条），快两个数量级。
    认不出的（数值没解析出来等）自动退回全表，与原先行为一致。
    """

    def __init__(self, parsed_materials: Sequence[ParsedMaterial]):
        self.all: List[ParsedMaterial] = list(parsed_materials)
        self.buckets: Dict[tuple, List[ParsedMaterial]] = {}
        for parsed in self.all:
            for key in self._keys(parsed):
                self.buckets.setdefault(key, []).append(parsed)

    @staticmethod
    def _keys(parsed: ParsedMaterial) -> Tuple[tuple, ...]:
        kind = parsed.kind
        if not kind:
            return ()
        mount = parsed.mount or ""
        if kind in ("R", "C", "L", "X", "XO"):
            value = _bucket_value(parsed.value)
            if value is None:
                return ()
            return ((kind, mount, value), (kind, "", value))
        if kind == "LED":
            if not parsed.size:
                return ()
            return ((kind, mount, parsed.size), (kind, "", parsed.size))
        # 型号类（二极管/IC/三极管/MOS）：只按类别 + 贴片/插件分桶
        return ((kind, mount, ""), (kind, "", ""))

    def pool(self, comp: Component) -> Optional[List[ParsedMaterial]]:
        """该元件可能要比较的物料；返回 None 表示要退回全表。"""
        kind = comp.kind
        if not kind:
            return []
        mount = comp.mount or ""
        if kind in ("R", "C", "L", "X", "XO"):
            value = _bucket_value(comp.value_num)
            if value is None:
                return None
            keys = [(kind, mount, value), (kind, "", value)]
        elif kind == "LED":
            if not comp.size:
                return []
            keys = [(kind, mount, comp.size), (kind, "", comp.size)]
        else:
            keys = [(kind, mount, ""), (kind, "", "")]
        result: List[ParsedMaterial] = []
        seen = set()
        for key in keys:
            for parsed in self.buckets.get(key, ()):
                marker = id(parsed)
                if marker in seen:
                    continue
                seen.add(marker)
                result.append(parsed)
        return result or None


def build_candidates(comp: Component, materials: Iterable[Material],
                     config: Config,
                     parsed_materials: Optional[Sequence[ParsedMaterial]] = None,
                     index: Optional[MaterialIndex] = None) -> List[Candidate]:
    """返回按优先级排序的候选（含非优选品牌，供人工挑选）。"""
    if not comp.kind:
        return []
    pool: Optional[Sequence[ParsedMaterial]] = list(parsed_materials) if parsed_materials else None
    if index is not None:
        pool = index.pool(comp)
    if pool is None:
        if parsed_materials is None:
            pool = [parse_material(m, config) for m in materials if not m.disabled]
        else:
            pool = parsed_materials

    result: List[Candidate] = []
    for parsed in pool:
        if parsed.material.disabled:
            continue
        if not is_electronic_pn(parsed.material.pn):
            continue  # 只认电子物料料号（1 开头 9 位），排除 5xxxxx 成品等
        if not _material_matches(comp, parsed):
            continue
        result.append(Candidate(parsed=parsed,
                                brand_rank=_brand_rank(parsed.brand, config, comp.kind)))

    def sort_key(candidate: Candidate):
        stock = -candidate.material.stock
        if comp.kind == "L":
            return (
                candidate.brand_rank,
                _inductor_size_rank(comp.size, candidate.parsed.size),
                _tolerance_rank(candidate.parsed.tolerance, comp.tolerance, comp.kind, config),
                0 if candidate.parsed.current else 1,
                -(candidate.parsed.current or 0.0),
                stock,
                candidate.pn,
            )
        if comp.kind in ("X", "XO"):
            return (
                candidate.brand_rank,
                0 if (comp.size and candidate.parsed.size == comp.size) else 1,
                stock,
                candidate.pn,
            )
        if comp.kind == "R":
            return (
                candidate.brand_rank,
                _tolerance_rank(candidate.parsed.tolerance, comp.tolerance, comp.kind, config),
                stock,
                candidate.pn,
            )
        if comp.kind == "C":
            return (
                candidate.brand_rank,
                _tolerance_rank(candidate.parsed.tolerance, comp.tolerance, comp.kind, config),
                _dielectric_rank(candidate.parsed.dielectric, comp.kind, config),
                0 if (not comp.electrolytic or candidate.parsed.size == comp.size) else 1,
                stock,
                candidate.pn,
            )
        if comp.kind == "LED":
            colour_comp = led_colors(comp.value)
            colour_mat = led_colors(f"{candidate.material.name} {candidate.material.spec}")
            if colour_comp and colour_mat:
                if colour_comp == colour_mat:
                    colour_rank = 0
                elif colour_comp <= colour_mat:
                    colour_rank = 1
                else:
                    colour_rank = 3
            else:
                colour_rank = 2
            return (
                candidate.brand_rank,
                0 if candidate.parsed.size == comp.size else 1,
                colour_rank,
                stock,
                candidate.pn,
            )
        # 型号类：型号完全一致 > 封装一致 > 库存多
        model_exact = 0 if normalize_model(comp.model) == normalize_model(candidate.parsed.model) else 1
        package_rank = 0 if package_equal(comp.package, candidate.parsed.package) else 1
        return (model_exact, package_rank, stock, candidate.pn)

    result.sort(key=sort_key)
    return result


def build_generic_candidates(comp: Component, config: Config,
                             parsed_materials: Sequence[ParsedMaterial]) -> List[Candidate]:
    """未分类元件（连接器/开关/晶振等）按型号在所有物料里找。"""
    needle = normalize_model(comp.model or comp.value)
    if len(needle) < 4:
        return []
    result: List[Candidate] = []
    for parsed in parsed_materials:
        if parsed.material.disabled:
            continue
        if not is_electronic_pn(parsed.material.pn):
            continue
        if parsed.mount and comp.mount and parsed.mount != comp.mount:
            continue
        haystack = (normalize_model(parsed.material.spec) + "|"
                    + normalize_model(parsed.material.name))
        if needle in haystack:
            result.append(Candidate(parsed=parsed,
                                    brand_rank=_brand_rank(parsed.brand, config, comp.kind)))
    result.sort(key=lambda c: (-c.material.stock, c.pn))
    return result


def auto_select(candidates: Sequence[Candidate], config: Config,
                kind: str = "", allow_nonpreferred: bool = False) -> Optional[Candidate]:
    """按策略选一个；返回 None 表示需要新建。"""
    if kind in ("R", "C"):
        for candidate in candidates:
            if candidate.brand_rank < 100:
                return candidate
        for candidate in candidates:
            if candidate.brand_rank < 1000 and candidate.material.stock > 0:
                return candidate
        if allow_nonpreferred:
            # 贴片电解电容的常见品牌（K.T、昱电、Chang 等）不在优选列表，
            # 有可用规格时直接选库存最多的现有料，不强行建议新建 FH。
            in_stock = [c for c in candidates if c.material.stock > 0]
            if in_stock:
                return in_stock[0]
            return candidates[0] if candidates else None
        return None

    for candidate in candidates:
        if candidate.material.stock > 0:
            return candidate
    return candidates[0] if candidates else None


# --------------------------------------------------------------------------
# 新建物料
# --------------------------------------------------------------------------
#: 插件（THT）新料对应的《物料参数要求表》类别
THT_KIND_RULES = {
    "R": "插件电阻",
    "C": "插件电容",
    "L": "插件电感",
    "X": "插件晶振",
    "XO": "插件晶振",
    "D": "插件二极管",
    "LED": "插件发光二极管",
    "IC": "插件集成电路",
    "Q": "插件三极管",
    "MOS": "插件场效应管",
}

#: 贴片（SMT）新料对应的规则类别
SMT_KIND_RULES = {
    "R": "贴片电阻",
    "C": "贴片电容",
    "L": "贴片电感",
    "X": "贴片晶振",
    "XO": "贴片晶振",
    "D": "贴片二极管",
    "LED": "贴片发光二极管",
    "IC": "IC类",
    "Q": "贴片三极管",
    "MOS": "贴片场效应管",
}

#: 规则类别名 → 实际写入描述的首字段名
RULE_DISPLAY_NAMES = {
    "IC类": "贴片集成电路",
    "贴片场效应管": "贴片MOS管",
    "插件场效应管": "插件MOS管",
    "贴片晶振": "贴片晶振",
}


def canonical_new_rule(comp: Component) -> Tuple[str, str]:
    """返回新料应使用的 (规则类别, 写入描述的首字段名)。"""
    kind = comp.kind or ""
    if not kind:
        return "", ""
    if comp.mount == "THT":
        rule = THT_KIND_RULES.get(kind, "")
        if kind == "C" and (comp.value_num or 0) >= 1e-6:
            rule = "插件电解电容"
    else:
        rule = ("贴片电解电容" if kind == "C" and comp.electrolytic
                else SMT_KIND_RULES.get(kind, ""))
    if not rule:
        return "", ""
    return rule, RULE_DISPLAY_NAMES.get(rule, rule)


def build_new_item(comp: Component, config: Config) -> Tuple[str, str]:
    """返回 (PartNumber, 描述)。

    与界面右键「生成新料描述」使用**同一个**规则引擎，保证两边文本一致。
    品牌只在电阻/电容新料里补 FH。
    """
    pn = config.get("new_partnumber") or "新料"
    package = comp.package or comp.size or ""

    try:
        import erp_rules

        rule_name, display = canonical_new_rule(comp)
        if not rule_name:
            rule_name = erp_rules.suggest_rule_name(comp)
            display = RULE_DISPLAY_NAMES.get(rule_name, rule_name)
        description = erp_rules.build_description(rule_name, comp, config, display_name=display)
        if description:
            return pn, description
    except Exception:
        pass

    parts = [guess_category_name(comp), comp.model or comp.value, package]
    return pn, ",".join([p for p in parts if p])


def guess_category_name(comp: Component) -> str:
    """给未自动匹配的元件猜一个物料名称，用于一键生成新料描述。"""
    lib = (comp.lib_id or "").lower()
    value = (comp.value or "").upper()
    if "led" in lib or value.startswith("LED"):
        return "贴片发光二极管"
    if any(k in lib for k in ("conn", "jack", "usb", "header", "terminal", "socket")):
        return "贴片连接器"
    if "switch" in lib or "sw_" in lib:
        return "贴片轻触开关"
    if "crystal" in lib or "resonator" in lib:
        return "贴片晶振"
    if "fuse" in lib:
        return "贴片保险丝"
    if "inductor" in lib or lib.startswith("device:l"):
        return "贴片电感"
    return "贴片元件"

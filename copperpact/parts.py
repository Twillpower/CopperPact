"""候选目录与连接意图。价格为固定网页样本，来源与限制见 docs/p2.md。"""

from decimal import Decimal, ROUND_FLOOR

from .coordination import TRIPS

NCE = "https://uploadcdn.oneyac.com/attachments/files/brand_pdf/nce/D6/18/NCEA09N70A.pdf"
TPA = "https://static.3peak.com/res/doc/ds/Datasheet_TPA1881-TPA1882.pdf"
LMV = "https://static.3peak.com/res/doc/ds/Datasheet_LMV331TP-LMV393TP.pdf"
MCU = "https://www.arterychip.com/download/DS/DS_AT32F403A_V2.04_EN.pdf#page=79"
LINEAR = ("https://www.littelfuse.com/products/power-semiconductors-control-ics/"
          "mosfets-si-sic/n-channel-linear/l2/ixth75n10l2")


def candidates() -> list[dict]:
    # 分开记录渠道包装名与数据手册，避免将名称相似当成焊盘已匹配。
    return [
        dict(refs=["U3"], maker="雅特力", mpn="AT32F403ACGU7", package="QFN-48-EP 6x6",
             role="USB 控制、定时器、双 ADC、DAC、DMA", source=MCU,
             lcsc="C528438", unit_usd="3.2321", order_qty=1,
             review="待核对封装脚号、复用、同步触发、DMA、DAC 低端和参考电压"),
        dict(refs=["U1", "U2"], maker="思瑞浦", mpn="TPA1882-SR", package="SOP8",
             role="恒流环及采样", source=TPA + "#page=5",
             lcsc="C5118858", unit_usd="1.6899", order_qty=2,
             review="渠道 SOIC-8，核对尺寸、共模、低端摆幅、环路补偿和 ADC 建立"),
        dict(refs=["R9"], maker="Milliohm", mpn="HoLLR2512-3W-50mR-1%", package="2512",
             role="50 mΩ / 3 W / ±1% 两端分流", resistance_mohm=50,
             source="https://www.lcsc.com/product-detail/C2994645.html",
             lcsc="C2994645", unit_usd=None, order_qty=None,
             review="需验证 Kelvin 引线布局、自热漂移与降额"),
        dict(refs=["Q1"], maker="Littelfuse / IXYS", mpn="IXTH75N10L2", package="TO-247",
             role="线性耗散替代提案", source=LINEAR, pins={"1": "G", "2": "D", "3": "S", "tab": "D"},
             lcsc="C3290688", unit_usd=None, order_qty=None,
             review="变更待确认，核查实际壳温、背板绝缘、最低压差、栅驱稳定性与报价"),
    ]


def cost(parts: list[dict]) -> dict:
    # 美元单价有四位小数。按板用量与首单数量分别汇总，最后才将询价限额向下取分。
    rate = Decimal("7.00")
    reserves = {"cooling": 40, "protection": 20, "auxiliary": 12, "connectors_usb": 10,
                "monitor_and_passives": 13}
    board = order = Decimal(0)
    missing = list(reserves)
    for part in parts:
        if part["unit_usd"] is None or part["order_qty"] is None:
            missing.extend(part["refs"])
            continue
        price = Decimal(part["unit_usd"])
        board += len(part["refs"]) * price * rate
        order += part["order_qty"] * price * rate
    remaining = Decimal(180) - order - sum(reserves.values())
    return {
        "basis": "LoadLab 30 单板参考情景，不推断用户预算是否满足",
        "sample_review_date": "2026-12-18", "channel": "LCSC", "currency": "CNY",
        "assumed_cny_per_usd": str(rate), "reference_cny": 180,
        "known_board_cny": f"{board:.4f}", "known_first_order_cny": f"{order:.4f}",
        "reserves_cny": reserves, "unquoted": missing,
        "remaining_after_reserves_cny": str(remaining.quantize(Decimal("0.01"), rounding=ROUND_FLOOR)),
        "total_cny": None, "within_budget": None,
        "excluded": ["制板", "贴装", "外壳", "物流", "外接辅助电源", "返板", "税费差异"],
    }


def topology() -> dict:
    # TPA1882 表 2 中 1～8 依次为 A 输出、A−、A+、负电源、B+、B−、B 输出、正电源。
    # 节点名描述期望连接。独立的板级封装映射和 EDA 回读仍是必需步骤。
    return {
        "stage": "单支路低侧线性恒流，外部独立 12 V 供电",
        "power_path": ["J3.1", "F1", "D1", "K1.4", "K1.3", "Q1.D", "Q1.S", "R9", "J3.2"],
        "sense": {"SH_HI": "R9 高端内侧 Kelvin", "AGND": "R9 低端内侧 Kelvin 星点",
                  "DUT_POS": "F1 后端，未补偿保险压降，反接时需保护采样输入"},
        "permit": "外部独立关断驱动经 J4 控制 K1 线圈，失电常开，锁存及栅极关断待接入",
        "pin_intent": {
            "U1": {"1": "DAC_BUF", "2": "DAC_BUF", "3": "DAC_RAW", "4": "AGND",
                   "5": "I_SET", "6": "FB_NEG", "7": "GATE_DRIVE", "8": "AUX_12V"},
            "U2": {"1": "V_BUF", "2": "V_BUF", "3": "V_DIV", "4": "AGND",
                   "5": "SH_HI", "6": "I_FB", "7": "I_BUF", "8": "AUX_5V"},
        },
        "resistors_ohm": [
            ["DAC_BUF", "I_SET", 19000], ["I_SET", "AGND", 1000],
            ["DUT_POS", "V_DIV", 110000], ["V_DIV", "AGND", 10000],
            ["I_BUF", "I_FB", 17000], ["I_FB", "AGND", 1000],
        ],
        "feedback_trial": {"sense_ohm": 1000, "compensation_nf": 100,
                           "gate_ohm": 100, "gate_source_ohm": 100000, "bypass_nf": 100},
        "interfaces": ["关片内缓冲的 DAC → DAC_RAW", "SH_HI → R6 → FB_NEG，C2 跨接 FB_NEG 与 GATE_DRIVE",
                       "GATE_DRIVE → R7 → Q1.G，R8 跨接栅源，参数待验证",
                       "V_BUF、I_BUF → 分别限幅、滤波 → ADC_V、ADC_I",
                       "独立监测 → 故障锁存 → 拉低栅源并断开主通路",
                       "12 V 风扇与模拟回流分开，降压至 5 V 和 3.3 V，核查 USB 共地"],
        "resources": {"adc_channels": 2, "samples_per_second_each": 200000, "pre_ms": 5,
                      "post_ms": 15, "raw_bytes": 2 * 200000 * (5 + 15) * 2 // 1000,
                      "reserved": ["DAC", "timer", "DMA", "USB", "SWD"]},
        "protection_candidate": {
            "mpn": "LMV393TP-SR", "maker": "思瑞浦", "package": "SOIC-8", "source": LMV,
            "min_comparator_channels": 2 * len(TRIPS),
            "logic": "每段独立过流，首段常开监测，其余按电压使能，末端另设过压。任一故障锁断",
            "independent_path": ["Kelvin 独立放大 ×18", "独立基准与比较器", "故障锁存", "关栅及常断开关"],
            "fail_closed": ["失电", "检测失效", "过温", "风扇故障", "断线"],
            "review": "不采用直接比较分流毫伏信号的接法。另核独立放大、温度、断线和锁存通道",
        },
        "excluded_q1": {"mpn": "NCEA09N70A", "source": NCE, "reason": "缺热态直流证据"},
    }

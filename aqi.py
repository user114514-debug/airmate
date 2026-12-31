"""PM2.5 → AQI 换算（HJ 633-2012 分段线性插值）。"""

# (浓度下限, 浓度上限, AQI 下限, AQI 上限)
BREAKPOINTS = [
    (0.0, 35.0, 0, 50),
    (35.0, 75.0, 51, 100),
    (75.0, 115.0, 101, 150),
    (115.0, 150.0, 151, 200),
    (150.0, 250.0, 201, 300),
    (250.0, 500.0, 301, 500),
]


def pm25_to_aqi(pm25: float | None) -> int:
    """把 PM2.5 浓度换成 AQI 整数。缺数据返回 0。"""
    if pm25 is None:
        return 0
    c = max(0.0, min(float(pm25), 500.0))
    for c_lo, c_hi, i_lo, i_hi in BREAKPOINTS:
        if c_lo <= c <= c_hi:
            value = (i_hi - i_lo) / (c_hi - c_lo) * (c - c_lo) + i_lo
            return int(round(value))
    return 500


def aqi_to_pm25(aqi: float) -> float:
    """反算：写固件阈值时用（固件吃 PM2.5 原值，不吃 AQI）。"""
    a = max(0.0, min(float(aqi), 500.0))
    for c_lo, c_hi, i_lo, i_hi in BREAKPOINTS:
        if i_lo <= a <= i_hi:
            return (c_hi - c_lo) / (i_hi - i_lo) * (a - i_lo) + c_lo
    return 500.0

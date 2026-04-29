"""
公共辅助函数
所有模块共享的工具函数放在这里，避免重复定义。
"""

from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")


def get_level_name(level: int) -> str:
    """将等级数字转为中文名称"""
    names = {1: "一等奖", 2: "二等奖", 3: "三等奖", 4: "四等奖", 5: "五等奖"}
    return names.get(level, f"第{level}等奖")


def parse_datetime(dt) -> datetime | None:
    """
    安全解析 datetime（兼容 naive / aware / ISO 字符串）
    返回 Asia/Shanghai 时区的 datetime 或 None
    """
    if isinstance(dt, datetime):
        result = dt
    elif isinstance(dt, str):
        result = None
        for fmt in (
            '%Y-%m-%d %H:%M:%S',
            '%Y-%m-%d %H:%M',
            '%Y-%m-%dT%H:%M:%S',
            '%Y-%m-%dT%H:%M:%S.%f',
            '%Y-%m-%dT%H:%M',
        ):
            try:
                result = datetime.strptime(dt, fmt)
                break
            except ValueError:
                continue
    else:
        return None

    if result is None:
        return None

    if result.tzinfo is None:
        result = result.replace(tzinfo=TZ)
    return result

#!/usr/bin/env python3
"""
数据库初始化脚本
直接运行即可创建所有表
"""

import sys
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from database import Database
from config import get_config

def main():
    config = get_config("config.yaml")
    db = Database(config.db_path)
    print(f"✅ 数据库初始化完成: {config.db_path}")
    print("📋 已创建的表：")
    print("  - group_admins（群组管理员）")
    print("  - lotteries（抽奖活动）")
    print("  - prize_levels（奖项配置）")
    print("  - participations（参与者）")
    print("  - winners（中奖记录）")
    print("  - user_history（用户历史）")

if __name__ == "__main__":
    main()

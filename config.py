"""
配置加载模块
从 config.yaml 读取配置，支持运行时自动同步后写回文件
"""

import yaml
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Config:
    bot_token: str
    db_path: str
    group_id: int
    channel_id: int
    channel_required: bool
    creator_id: int          # 机器人启动后自动填充
    timezone: str
    group_link: str          # 机器人启动后自动获取
    channel_link: str        # 机器人启动后自动获取

    @classmethod
    def load(cls, path: str = "config.yaml") -> "Config":
        if not os.path.exists(path):
            raise FileNotFoundError(f"配置文件不存在: {path}")

        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)

        tg = data.get('telegram', {})
        db = data.get('database', {})
        group = data.get('group', {})
        channel = data.get('channel', {})

        return cls(
            bot_token=tg.get('bot_token', ''),
            db_path=db.get('path', './data/lottery.db'),
            group_id=group.get('chat_id', 0),
            channel_id=channel.get('channel_id', 0),
            channel_required=channel.get('required', True),
            creator_id=group.get('creator_id', 0),
            timezone=data.get('timezone', 'Asia/Shanghai'),
            group_link=group.get('link', ''),
            channel_link=channel.get('link', '')
        )

    def save(self, path: str = "config.yaml"):
        """将当前配置写回文件（保留原结构，只更新自动获取的字段）"""
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)

        if 'group' not in data:
            data['group'] = {}
        if 'channel' not in data:
            data['channel'] = {}

        data['group']['creator_id'] = self.creator_id
        data['group']['link'] = self.group_link
        data['channel']['link'] = self.channel_link

        with open(path, 'w', encoding='utf-8') as f:
            yaml.dump(data, f, allow_unicode=True, default_flow_style=False)

    def reload(self, path: str = "config.yaml"):
        """重新从文件加载配置"""
        return Config.load(path)


# 全局配置实例（延迟加载）
_config: Config = None


def get_config(path: str = "config.yaml") -> Config:
    global _config
    if _config is None:
        _config = Config.load(path)
    return _config


def reload_config(path: str = "config.yaml"):
    global _config
    _config = Config.load(path)
    return _config

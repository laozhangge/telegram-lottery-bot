# Telegram 群抽奖机器人

一个功能完整的 Telegram 群组抽奖机器人，支持单项奖、多等奖、定时开奖、手动提前开奖、私聊通知等功能。

## 功能特性

- ✅ **单项奖抽奖** - 单个奖品抽奖
- ✅ **多等奖抽奖** - 支持一等奖、二等奖、三等奖等
- ✅ **定时开奖** - 到时间自动开奖
- ✅ **手动提前开奖** - 管理员可随时提前开奖
- ✅ **参与验证** - 验证群组成员身份 + 频道关注
- ✅ **防重复参与** - 数据库唯一约束
- ✅ **私聊通知** - 参与成功、开奖结果、取消通知全部私聊
- ✅ **群组通知** - 发布、开奖、取消群组通知
- ✅ **历史记录** - 查看历史抽奖、中奖者
- ✅ **管理员同步** - 自动从 TG API 同步群管理员
- ✅ **自动重启恢复** - 服务器重启后自动恢复定时任务

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置机器人

编辑 `config.yaml`，填入以下信息：

```yaml
telegram:
  bot_token: "你的BotToken"    # 从 @BotFather 获取

group:
  chat_id: -1001234567890     # 群组ID

channel:
  channel_id: -1001987654321  # 频道ID
  required: true               # 是否强制关注频道
```

### 3. 添加机器人为管理员

将机器人加入群组和频道，并设为**管理员**（否则无法读取成员列表和发送消息）。

### 4. 运行

```bash
# 初始化数据库
python scripts/init_db.py

# 启动机器人
python bot.py
```

### 5. systemd 守护进程（推荐）

```bash
# 复制 service 文件
sudo cp telegram-lottery-bot.service /etc/systemd/system/

# 重新加载
sudo systemctl daemon-reload

# 启动
sudo systemctl start telegram-lottery-bot

# 开机自启
sudo systemctl enable telegram-lottery-bot
```

## 目录结构

```
telegram_lottery_bot/
├── bot.py                    # 入口文件
├── config.yaml               # 配置文件
├── config.py                 # 配置加载模块
├── database/
│   └── db.py                 # 数据库模块
├── services/
│   ├── lottery_service.py    # 抽奖核心逻辑
│   ├── notification.py        # 通知服务
│   ├── scheduler_service.py  # 定时任务
│   └── user_service.py       # 用户/权限服务
├── handlers/
│   ├── admin.py              # 管理员命令
│   ├── member.py             # 成员命令
│   └── callbacks.py          # 按钮回调
├── keyboards/
│   └── inline.py             # 内联键盘
├── scripts/
│   └── init_db.py            # 数据库初始化
├── data/                     # 数据库文件目录（自动创建）
├── logs/                     # 日志目录（自动创建）
├── requirements.txt
└── README.md
```

## 管理员命令

在群组内使用：

| 命令 | 说明 |
|------|------|
| `/create_single` | 创建单项奖抽奖 |
| `/create_multi` | 创建多等奖抽奖 |
| `/active` | 查看进行中的抽奖 |
| `/participants` | 查看参与人列表 |
| `/draw` | 手动提前开奖 |
| `/cancel` | 取消抽奖 |
| `/history` | 查看历史记录 |
| `/sync_admins` | 同步群组管理员 |

## 成员命令

| 命令 | 说明 |
|------|------|
| `/start` | 打开主页 |
| `/lottery` | 查看进行中的抽奖 |
| `/my_history` | 我的参与记录 |
| `/help` | 使用帮助 |

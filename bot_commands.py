"""
Telegram Bot Commands 注册
在机器人启动时调用 setMyCommands 注册命令菜单

命令菜单结构：
- 公共命令（默认作用域）：所有用户在任何聊天都可见
- 管理员命令（各管理员私聊作用域）：在每个管理员的私聊中，公共命令+管理员命令都显示
  由于 Telegram setMyCommands 为指定 chat_id 设置的是"该聊天可见的所有命令"（替换而非追加），
  因此管理员私聊需要注册「公共+管理员」合并命令列表。
"""

import logging
from telegram import BotCommand, BotCommandScopeDefault, BotCommandScopeChat

logger = logging.getLogger(__name__)

# ── 公共命令：所有用户在任何聊天都可用 ──────────────────────────────────────
PUBLIC_COMMANDS = [
    BotCommand("start", "开始使用机器人"),
    BotCommand("help", "获取帮助"),
    BotCommand("lottery", "查看进行中的抽奖"),
]

# ── 管理员命令：所有管理员在私聊中可用 ──────────────────────────────
ADMIN_COMMANDS_ONLY = [
    BotCommand("create_single", "创建单项奖抽奖"),
    BotCommand("create_multi", "创建多等奖抽奖"),
    BotCommand("history", "查看抽奖历史"),
    BotCommand("participants", "查看参与人数"),
    BotCommand("cancel", "取消抽奖"),
    BotCommand("draw", "提前开奖"),
    BotCommand("sync_admins", "同步群组管理员"),
]

# ── 管理员私聊可见的命令：管理员在前，成员在后 ──────────────────────────────
ADMIN_PRIVATE_COMMANDS = ADMIN_COMMANDS_ONLY + PUBLIC_COMMANDS


async def setup_bot_commands(app, creator_id: int):
    """
    在机器人启动时注册命令菜单
    - 公共命令注册为默认作用域（所有用户可见）
    - 管理员命令注册为创建者私聊作用域（仅创建者可见）
    """
    bot = app.bot

    # 1. 注册公共命令（所有人可用）
    try:
        await bot.set_my_commands(PUBLIC_COMMANDS, scope=BotCommandScopeDefault())
        logger.info("Public bot commands registered (default scope)")
    except Exception as e:
        logger.error(f"Failed to set public commands: {e}")

    # 2. 注册管理员命令（仅创建者私聊可用）
    await register_admin_commands_for_creator(bot, creator_id)


async def register_admin_commands_for_creator(bot, creator_id: int):
    """仅为创建者注册管理员命令"""
    if not creator_id or creator_id == 0:
        logger.warning("creator_id not set, admin commands not registered for creator")
        return

    try:
        await bot.set_my_commands(
            ADMIN_PRIVATE_COMMANDS,
            scope=BotCommandScopeChat(chat_id=creator_id)
        )
        logger.info(f"Admin+public commands registered for creator {creator_id} (private chat scope)")
    except Exception as e:
        logger.error(f"Failed to set admin commands for creator {creator_id}: {e}")


async def setup_bot_commands_for_all_admins(app, admin_user_ids: list[int]):
    """
    为所有管理员注册命令菜单（在私聊中显示公共+管理员命令）
    admin_user_ids: 所有管理员的 user_id 列表（包含 creator）
    """
    bot = app.bot

    # 1. 公共命令（默认作用域）
    try:
        await bot.set_my_commands(PUBLIC_COMMANDS, scope=BotCommandScopeDefault())
    except Exception as e:
        logger.error(f"Failed to set public commands: {e}")

    # 2. 每个管理员的私聊：公共 + 管理员合并命令
    for admin_id in admin_user_ids:
        try:
            await bot.set_my_commands(
                ADMIN_PRIVATE_COMMANDS,
                scope=BotCommandScopeChat(chat_id=admin_id)
            )
            logger.info(f"Commands registered for admin {admin_id} (private chat scope)")
        except Exception as e:
            logger.warning(f"Failed to set commands for admin {admin_id}: {e}")

    logger.info(f"Bot commands setup done for {len(admin_user_ids)} admins")

#!/usr/bin/env python3
"""
Telegram 抽奖机器人
入口文件
"""

import os
import sys
import logging
import asyncio
from pathlib import Path

# 添加项目根目录到 path
sys.path.insert(0, str(Path(__file__).parent))

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)

from config import get_config, Config
from database import Database
from services import LotteryService, NotificationService, SchedulerService, UserService
from bot_commands import setup_bot_commands_for_all_admins
from handlers import (
    cmd_create_single, cmd_create_multi,
    cmd_active, cmd_history, cmd_participants,
    cmd_cancel, cmd_draw, cmd_sync_admins,
    handle_admin_text_input,
    cmd_start, cmd_help,
    handle_callback,
)
from handlers.member import cmd_lottery

# 日志配置
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
    handlers=[
        logging.FileHandler("./logs/bot.log", encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class LotteryBot:
    def __init__(self, config_path: str = "config.yaml"):
        self.config = get_config(config_path)
        self.db = Database(self.config.db_path)
        self.lottery_service = LotteryService(self.db)
        self.notification_service = NotificationService(None, self.db, self.config)
        self.user_service = UserService(None, self.db, self.config)
        self.scheduler_service = SchedulerService(
            self.db, self.lottery_service, self.notification_service, self.config
        )
        self.app = None  # Telegram Application 实例

    def build_app(self) -> Application:
        """构建 Telegram Application"""
        # post_init 回调需要访问 self，用 closure 包装
        async def _post_init_callback(app):
            self.app = app
            self.notification_service.bot = app.bot
            self.user_service.bot = app.bot
            self.scheduler_service.attach_app(app)
            self.scheduler_service.start()
            self.scheduler_service.load_pending_draws()
            try:
                await self.user_service.sync_admins()
            except Exception as e:
                logger.warning(f"Auto sync failed: {e}")
            # sync_admins 会更新 creator_id 并保存到文件，重新加载确保拿到最新值
            self.config.reload()
            # 获取所有管理员 ID（包括创建者），为每个管理员私聊注册命令
            admins = self.db.get_group_admins(self.config.group_id)
            admin_ids = [a['user_id'] for a in admins]
            await setup_bot_commands_for_all_admins(app, admin_ids)

        app = (
            Application.builder()
            .token(self.config.bot_token)
            .post_init(_post_init_callback)
            .build()
        )

        # 填充 bot 引用
        self.notification_service.bot = app.bot
        self.user_service.bot = app.bot

        # ── 管理员命令（私聊执行）──
        app.add_handler(CommandHandler("active", self._wrap_admin_cmd(cmd_active)))
        app.add_handler(CommandHandler("create_single", self._wrap_admin_cmd(cmd_create_single)))
        app.add_handler(CommandHandler("create_multi", self._wrap_admin_cmd(cmd_create_multi)))
        app.add_handler(CommandHandler("history", self._wrap_admin_cmd(cmd_history)))
        app.add_handler(CommandHandler("participants", self._wrap_admin_cmd(cmd_participants)))
        app.add_handler(CommandHandler("cancel", self._wrap_admin_cmd(cmd_cancel)))
        app.add_handler(CommandHandler("draw", self._wrap_admin_cmd(cmd_draw)))
        app.add_handler(CommandHandler("sync_admins", self._wrap_admin_cmd(cmd_sync_admins)))

        # ── 成员命令 ──
        app.add_handler(CommandHandler("start", cmd_start))
        app.add_handler(CommandHandler("help", cmd_help))
        app.add_handler(CommandHandler("lottery", self._wrap_member_cmd(cmd_lottery)))
        # ── 按钮回调 ──
        app.add_handler(CallbackQueryHandler(self._wrap_callback))

        # ── 管理员文本输入（私聊执行抽奖流程） ──
        app.add_handler(MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            self._wrap_admin_text
        ))

        # ── 错误处理 ──
        app.add_error_handler(self._error_handler)

        return app

    def _wrap_member_cmd(self, func):
        """包装成员命令，自动注入 services，捕获异常避免用户无响应"""
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
            try:
                await func(
                    update, context,
                    user_service=self.user_service,
                    db=self.db,
                    config=self.config,
                    lottery_service=self.lottery_service,
                    notification_service=self.notification_service,
                )
            except Exception as e:
                logger.error(f'Member cmd error: {e}', exc_info=True)
                try:
                    await update.message.reply_text(
                        "⚠️ 处理命令时出错，请稍后重试或联系管理员",
                        parse_mode='HTML',
                    )
                except Exception:
                    pass
        return wrapper

    def _wrap_admin_cmd(self, func):
        """包装管理员命令，自动注入 services"""
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
            await func(
                update, context,
                user_service=self.user_service,
                db=self.db,
                config=self.config,
                lottery_service=self.lottery_service,
                notification_service=self.notification_service,
            )
        return wrapper

    async def _wrap_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await handle_callback(
            update, context,
            user_service=self.user_service,
            db=self.db,
            config=self.config,
            lottery_service=self.lottery_service,
            notification_service=self.notification_service,
            scheduler_service=self.scheduler_service,
        )

    async def _wrap_admin_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """处理管理员在创建流程中的文本输入"""
        handled = await handle_admin_text_input(
            update, context,
            user_service=self.user_service,
            db=self.db,
            config=self.config,
            lottery_service=self.lottery_service,
            notification_service=self.notification_service,
        )
        if not handled:
            pass  # 普通成员文本不处理

    async def _error_handler(self, update: object, context: ContextTypes.DEFAULT_TYPE):
        logger.error(f"Exception while handling an update: {context.error}")

    def run(self):
        """启动机器人（同步入口，内部管理 event loop）"""
        logger.info("Starting lottery bot...")

        # 检查 bot_token
        if not self.config.bot_token or self.config.bot_token == "YOUR_BOT_TOKEN_HERE":
            logger.error("Bot token not configured! Please edit config.yaml and set your bot_token")
            sys.exit(1)

        # 构建应用
        self.app = self.build_app()

        # 启动 polling（会阻塞当前线程，_post_init 在 polling 前自动调用）
        logger.info("Bot started, polling...")
        try:
            self.app.run_polling(drop_pending_updates=True)
        finally:
            self.scheduler_service.shutdown()


def main():
    # 切换到脚本所在目录
    os.chdir(Path(__file__).parent)

    config_path = os.environ.get("CONFIG_PATH", "config.yaml")

    bot = LotteryBot(config_path)

    try:
        bot.run()
    except KeyboardInterrupt:
        logger.info("Bot stopped by keyboard interrupt")
        sys.exit(0)


if __name__ == "__main__":
    main()

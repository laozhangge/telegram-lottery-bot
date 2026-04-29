"""
成员命令处理器
"""

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from telegram import Update
from telegram.ext import ContextTypes

from utils.helpers import get_level_name, parse_datetime

logger = logging.getLogger(__name__)


def get_lottery_status_emoji(status: str) -> str:
    mapping = {
        'active': '进行中 ✅',
        'drawing': '开奖中 🔄',
        'completed': '已完成 ✅',
        'cancelled': '已取消 ❌',
    }
    return mapping.get(status, status)



async def cmd_lottery(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """查看进行中的抽奖（成员命令）"""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    from keyboards.inline import join_button, lottery_detail_keyboard

    user_id = update.effective_user.id
    is_private = update.effective_chat.type == 'private'

    # 私聊场景：先验证群组成员 + 频道关注状态
    if is_private:
        ok, in_group, subscribed_channel, reason = await user_service.check_membership(user_id)
        if not ok:
            buttons = []
            parts = [f"⚠️ {reason}"]

            # 按缺失情况分别显示对应链接
            if not in_group and not subscribed_channel:
                # 两者都没有
                if config.group_link:
                    buttons.append(InlineKeyboardButton("💬 加入群组", url=config.group_link))
                    parts.append(f"👉 <a href='{config.group_link}'>点击加入群组</a>")
                if config.channel_required and config.channel_id and config.channel_link:
                    buttons.append(InlineKeyboardButton("📢 关注频道", url=config.channel_link))
                    parts.append(f"👉 <a href='{config.channel_link}'>点击关注频道</a>")
            elif not in_group:
                # 已关注频道但没加群
                if config.group_link:
                    buttons.append(InlineKeyboardButton("💬 加入群组", url=config.group_link))
                    parts.append(f"👉 <a href='{config.group_link}'>点击加入群组</a>")
            elif not subscribed_channel:
                # 已加群但没关注频道
                if config.channel_required and config.channel_id and config.channel_link:
                    buttons.append(InlineKeyboardButton("📢 关注频道", url=config.channel_link))
                    parts.append(f"👉 <a href='{config.channel_link}'>点击关注频道</a>")

            parts.append("完成后再发送 /lottery 即可参与抽奖 🎰")
            reply_markup = InlineKeyboardMarkup([buttons]) if buttons else None
            await update.message.reply_text(
                "\n\n".join(parts),
                parse_mode='HTML',
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
            return
        # 私聊用户已满足群组+频道条件 → 继续显示抽奖信息

    lotteries = db.get_active_lotteries(config.group_id)
    if not lotteries:
        await update.message.reply_text("🎰 当前没有进行中的抽奖", parse_mode='HTML')
        return

    for lot in lotteries:
        prizes = db.get_prizes(lot['id'])
        has_joined = db.is_participated(lot['id'], user_id)
        count = db.get_participation_count(lot['id'])

        # 安全解析开奖时间
        scheduled_str = '手动开奖'
        if lot['scheduled_at']:
            try:
                parsed = parse_datetime(lot['scheduled_at'])
                scheduled_str = parsed.strftime('%Y-%m-%d %H:%M') if parsed else '待定'
            except Exception:
                scheduled_str = '待定'

        if not prizes:
            prize_text = "（奖品信息缺失）"
        elif lot['mode'] == 'single':
            prize_text = f"{prizes[0]['name']} × {prizes[0]['quantity']}"
        else:
            lines = [
                f"{get_level_name(p['level'])}：{p['name']} × {p['quantity']}"
                for p in prizes
            ]
            prize_text = "\n".join(lines)

        if has_joined:
            participation = db.get_participation(lot['id'], user_id)
            ticket_no = f"#LOT-{lot['id']:04d}-{participation['id']:04d}"
            msg = (
                f"🎰 {lot['title']}\n"
                f"🎁 奖品：\n{prize_text}\n"
                f"⏰ 开奖：{scheduled_str}\n"
                f"👥 已有 {count} 人参与（最低 {lot['min_participants']} 人）\n\n"
                f"✅ 你已参与该抽奖\n"
                f"🎫 凭证号：{ticket_no}\n\n"
                f"请等待开奖结果，开奖后我会第一时间通知你 🎉"
            )
            await update.message.reply_text(msg, parse_mode='HTML')
        else:
            msg = (
                f"🎰 {lot['title']}\n"
                f"🎁 奖品：\n{prize_text}\n"
                f"⏰ 开奖：{scheduled_str}\n"
                f"👥 已有 {count} 人参与（最低 {lot['min_participants']} 人）"
            )
            await update.message.reply_text(
                msg,
                reply_markup=lottery_detail_keyboard(lot['id'], has_joined),
                parse_mode='HTML'
            )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/start 命令"""
    args = context.args
    if args and args[0].startswith('lottery_'):
        # 从频道/链接分享过来的参与入口，直接引导参与
        lottery_id = args[0].replace('lottery_', '')
        await update.message.reply_text(
            f"🎰 参与抽奖 ID: {lottery_id}\n\n"
            f"请在群组中点击参与按钮参与抽奖\n"
            f"或发送 /lottery 查看所有进行中的抽奖",
            parse_mode='HTML'
        )
    else:
        await update.message.reply_text(
            "🎉 欢迎使用抽奖机器人！\n\n"
            "📌 使用说明：\n"
            "• 发送 /lottery 查看当前进行中的抽奖\n"
            "• 点击「参与抽奖」按钮即可参加\n"
            "• 开奖结果会自动私聊通知你\n\n"
            "请先加入群组并关注频道后再参与抽奖 🎰",
            parse_mode='HTML'
        )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """帮助命令"""
    await update.message.reply_text(
        "📖 抽奖机器人使用帮助\n\n"
        "🎰 【参与抽奖】\n"
        "1. 发送 /lottery 查看当前进行中的抽奖\n"
        "2. 点击「参与抽奖」按钮即可参加\n"
        "3. 参与成功后会收到私聊确认\n\n"
        "📢 【开奖通知】\n"
        "开奖结果公布后会自动私聊通知您\n\n"
        "❓ 如有问题请联系群组管理员",
        parse_mode='HTML'
    )



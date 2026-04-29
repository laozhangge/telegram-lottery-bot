"""
按钮回调处理器
处理所有内联键盘按钮的点击事件
"""

import asyncio
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from telegram import Update
from telegram.ext import ContextTypes

TZ = ZoneInfo("Asia/Shanghai")
from utils.helpers import parse_datetime

from keyboards.inline import (
    lottery_detail_keyboard,
    join_button,
    back_to_menu_keyboard,
    cancel_confirm_keyboard,
    draw_confirm_keyboard,
)
from handlers.admin import admin_conversation_states, reset_admin_state, _get_admin_state, _set_admin_state, _clear_admin_state, _get_user_lock, _get_admin_state_unsafe, _set_admin_state_unsafe
from utils.helpers import get_level_name

logger = logging.getLogger(__name__)


async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE,
                          user_service, db, config, lottery_service, notification_service,
                          scheduler_service=None):
    """统一处理所有按钮回调"""
    query = update.callback_query
    user_id = query.from_user.id
    data = query.data

    # 必须先回应 callback，否则按钮会一直显示 loading
    await query.answer()

    # 管理员操作相关
    if data == "create_single":
        from handlers.admin import cmd_create_single
        msg = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="📦 【创建单项奖抽奖】\n\n请输入奖品名称："
        )
        # 删除原命令消息
        try:
            await query.message.delete()
        except:
            pass
        try:
            await msg.delete()
        except:
            pass
        return

    if data == "create_multi":
        from handlers.admin import cmd_create_multi
        msg = await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="🎁 【创建多等奖抽奖】\n\n请输入抽奖标题："
        )
        try:
            await query.message.delete()
        except:
            pass
        try:
            await msg.delete()
        except:
            pass
        return

    # ── 参与抽奖 ──
    if data.startswith("join_"):
        try:
            lottery_id = int(data.replace("join_", ""))
        except (ValueError, KeyError):
            await query.answer("⚠️ 无效的请求", show_alert=True)
            return
        await handle_join_lottery(query, user_id, lottery_id, db, config, user_service, notification_service)
        return

    # ── 查看我的凭证 ──
    if data.startswith("my_ticket_"):
        try:
            lottery_id = int(data.replace("my_ticket_", ""))
        except (ValueError, KeyError):
            await query.answer("⚠️ 无效的请求", show_alert=True)
            return
        participation = db.get_participation(lottery_id, user_id)
        if participation:
            ticket_no = f"#LOT-{lottery_id:04d}-{participation['id']:04d}"
            await query.edit_message_text(
                text=(
                    f"✅ 你已参加该抽奖\n\n"
                    f"🎫 凭证号：{ticket_no}\n\n"
                    f"开奖结果公布后我会第一时间通知你 🎉"
                ),
                parse_mode='HTML'
            )
        return

    # ── 查看进行中的抽奖列表 ──
    if data == "lottery_list":
        await handle_lottery_list(query, user_id, db, config)
        return

    # ── 抽奖详情 ──
    if data.startswith("lottery_detail_"):
        try:
            lottery_id = int(data.replace("lottery_detail_", ""))
        except (ValueError, KeyError):
            await query.answer("⚠️ 无效的请求", show_alert=True)
            return
        await handle_lottery_detail(query, user_id, lottery_id, db, config)
        return

    # ── 我的历史记录 ──
    # ── 历史记录翻页 ──
    if data.startswith("history_prev_") or data.startswith("history_next_"):
        parts = data.rsplit("_", 1)
        target_page = int(parts[1])
        if data.startswith("history_prev_"):
            target_page = target_page - 1
        try:
            await query.message.delete()
        except:
            pass
        from handlers.admin import render_history_page
        msgs = render_history_page(target_page, db, config)
        for msg in msgs:
            await query.message.chat.send_message(**msg)
        return

    # ── 管理员：选择要操作的抽奖 ──
    if data.startswith("select_lottery_"):
        try:
            lottery_id = int(data.replace("select_lottery_", ""))
        except (ValueError, KeyError):
            await query.answer("⚠️ 无效的请求", show_alert=True)
            return
        # 原子读-改-写状态，防止并发管理员互相覆盖
        async def modify_cancel_select(old):
            if old and old.get("step") == "waiting_cancel_lottery":
                old["data"]["lottery_id"] = lottery_id
                old["step"] = "waiting_cancel_reason"
            return old

        async def modify_draw_select(old):
            if old and old.get("step") == "waiting_draw_lottery":
                old["data"]["lottery_id"] = lottery_id
                old["step"] = "waiting_draw_confirm"
            return old

        state = await _modify_admin_state(user_id, modify_cancel_select)
        if state and state.get("step") == "waiting_cancel_reason":
            await query.edit_message_text(
                text=f"❌ 请输入取消原因（将通知所有参与者）：",
                parse_mode='HTML'
            )
            return

        state = await _modify_admin_state(user_id, modify_draw_select)
        if state and state.get("step") == "waiting_draw_confirm":
            lottery = db.get_lottery(lottery_id)
            scheduled_str = '未设置'
            if lottery.get('scheduled_at'):
                try:
                    parsed = parse_datetime(lottery['scheduled_at'])
                    scheduled_str = parsed.strftime('%Y-%m-%d %H:%M') if parsed else '待定'
                except Exception:
                    scheduled_str = '待定'
            keyboard = draw_confirm_keyboard(lottery_id)
            await query.edit_message_text(
                text=(
                    f"🎲 确认提前开奖？\n\n"
                    f"📌 抽奖：{lottery['title']}\n"
                    f"原定开奖时间：{scheduled_str}\n\n"
                    f"⚠️ 确认后将立即开奖，请谨慎操作"
                ),
                reply_markup=keyboard,
                parse_mode='HTML'
            )
            return

    # ── 取消确认 ──
    if data.startswith("cancel_confirm_"):
        try:
            lottery_id = int(data.replace("cancel_confirm_", ""))
        except (ValueError, KeyError):
            await query.answer("⚠️ 无效的请求", show_alert=True)
            return
        await handle_cancel_confirm(query, user_id, lottery_id, db, lottery_service, notification_service, scheduler_service)
        return

    if data == "cancel_abort":
        await query.edit_message_text("❌ 已取消操作")
        reset_admin_state(user_id)
        return

    # ── 开奖确认 ──
    if data.startswith("draw_confirm_"):
        try:
            lottery_id = int(data.replace("draw_confirm_", ""))
        except (ValueError, KeyError):
            await query.answer("⚠️ 无效的请求", show_alert=True)
            return
        await handle_draw_confirm(query, user_id, lottery_id, db, lottery_service, notification_service)
        return

    if data == "draw_abort":
        await query.edit_message_text("❌ 已取消操作")
        reset_admin_state(user_id)
        return

    # ── 发布确认（单项奖） ──
    if data == "publish_confirm":
        await handle_publish_confirm(query, user_id, db, config, notification_service, scheduler_service)
        return

    if data == "publish_abort":
        await query.edit_message_text("❌ 已取消发布")
        reset_admin_state(user_id)
        return

    # ── 返回菜单 ──
    if data == "back_to_menu":
        reset_admin_state(user_id)
        await query.edit_message_text("📌 请选择操作：")
        return


# ─────────────────────────────────────────────────────────────
# 辅助处理函数
# ─────────────────────────────────────────────────────────────

async def handle_join_lottery(query, user_id, lottery_id, db, config, user_service, notification_service):
    """处理参与抽奖"""
    # 0. 先消除按钮 loading 状态
    await query.answer()

    # 1. 验证抽奖是否存在且进行中
    lottery = db.get_lottery(lottery_id)
    if not lottery:
        await query.edit_message_text("❌ 抽奖不存在或已结束")
        return
    if lottery['status'] != 'active':
        await query.edit_message_text("❌ 该抽奖已结束或已开奖")
        return

    # 2. 验证是否已参与
    if db.is_participated(lottery_id, user_id):
        participation = db.get_participation(lottery_id, user_id)
        ticket_no = f"#LOT-{lottery_id:04d}-{participation['id']:04d}"
        await query.edit_message_text(
            text=(
                f"✅ 你已参加该抽奖\n\n"
                f"🎫 凭证号：{ticket_no}\n\n"
                f"开奖结果公布后我会第一时间通知你 🎉"
            ),
            parse_mode='HTML'
        )
        return

    # 3. 验证成员身份
    ok, in_group, subscribed_channel, reason = await user_service.check_membership(user_id)
    if not ok:
        parts = [f"❌ {reason}"]
        buttons = []

        if not in_group and not subscribed_channel:
            if config.group_link:
                parts.append(f"👉 加群链接：{config.group_link}")
            if config.channel_link:
                parts.append(f"👉 关注频道：{config.channel_link}")
        elif not in_group:
            if config.group_link:
                parts.append(f"👉 加群链接：{config.group_link}")
        elif not subscribed_channel:
            if config.channel_link:
                parts.append(f"👉 关注频道：{config.channel_link}")

        await query.edit_message_text(
            text="\n\n".join(parts),
            parse_mode='HTML'
        )
        return

    # 4. 执行参与
    user = query.from_user
    success = db.add_participation(
        lottery_id=lottery_id,
        user_id=user_id,
        username=user.username or '',
        full_name=user.full_name
    )

    if not success:
        await query.answer("⚠️ 你已参加过该抽奖", show_alert=True)
        await query.edit_message_text("⚠️ 你已参加过该抽奖")
        return

    # 5. 记录用户历史
    db.add_user_history(user_id, lottery_id, 'participated')

    # 6. 发私聊确认
    participation = db.get_participation(lottery_id, user_id)
    ticket_no = f"#LOT-{lottery_id:04d}-{participation['id']:04d}"
    await notification_service.notify_participation_success(lottery_id, user_id, ticket_no)

    # 7. 弹出提示框 + 更新按钮消息
    await query.answer(f"🎉 参与成功！请查收私聊消息~", show_alert=True)
    await query.edit_message_text(
        text=(
            f"✅ 参与成功！\n\n"
            f"🎫 凭证号：{ticket_no}\n\n"
            f"开奖结果公布后我会第一时间通知你 🎉"
        ),
        parse_mode='HTML'
    )


async def handle_lottery_list(query, user_id, db, config):
    """显示进行中的抽奖列表"""
    lotteries = db.get_active_lotteries(config.group_id)
    if not lotteries:
        await query.edit_message_text("🎰 当前没有进行中的抽奖")
        return

    texts = []
    for lot in lotteries:
        prizes = db.get_prizes(lot['id'])
        has_joined = db.is_participated(lot['id'], user_id)
        count = db.get_participation_count(lot['id'])
        scheduled_str = '待定'
        if lot.get('scheduled_at'):
            try:
                parsed = parse_datetime(lot['scheduled_at'])
                scheduled_str = parsed.strftime('%Y-%m-%d %H:%M') if parsed else '待定'
            except Exception:
                scheduled_str = '待定'
        prize_text = " / ".join(f"{p['name']} × {p['quantity']}" for p in prizes)

        status_line = "✅ 你已参加" if has_joined else f"🎰 参与抽奖"
        keyboard = lottery_detail_keyboard(lot['id'], has_joined)

        texts.append({
            "text": (
                f"🎰 {lot['title']}\n"
                f"🎁 {prize_text}\n"
                f"⏰ 开奖：{scheduled_str}\n"
                f"👥 {count} 人参与（最少 {lot['min_participants']} 人）\n"
                f"状态：{status_line}"
            ),
            "reply_markup": keyboard,
            "parse_mode": 'HTML',
        })

    # 逐条发送，间隔避免刷屏
    for i, msg_kwargs in enumerate(texts):
        if i > 0:
            await asyncio.sleep(0.8)
        await query.message.chat.send_message(**msg_kwargs)

    # 替换按钮消息本身为列表提示
    await query.edit_message_text(
        text=f"📋 共 {len(texts)} 个进行中的抽奖",
        reply_markup=None,
    )


async def handle_lottery_detail(query, user_id, lottery_id, db, config):
    """显示抽奖详情"""
    lottery = db.get_lottery(lottery_id)
    if not lottery:
        await query.edit_message_text("❌ 抽奖不存在")
        return

    prizes = db.get_prizes(lottery_id)
    has_joined = db.is_participated(lottery_id, user_id)
    count = db.get_participation_count(lottery_id)
    scheduled_str = '待定'
    if lottery.get('scheduled_at'):
        try:
            parsed = parse_datetime(lottery['scheduled_at'])
            scheduled_str = parsed.strftime('%Y-%m-%d %H:%M') if parsed else '待定'
        except Exception:
            scheduled_str = '待定'

    prize_text = "\n".join(
        f"  {get_level_name(p['level'])}：{p['name']} × {p['quantity']}"
        for p in prizes
    )
    keyboard = lottery_detail_keyboard(lottery_id, has_joined)

    await query.edit_message_text(
        text=(
            f"🎰 {lottery['title']}\n\n"
            f"🎁 奖品：\n{prize_text}\n\n"
            f"👥 参与：{count}人 / 最少{lot['min_participants']}人\n"
            f"⏰ 开奖：{scheduled_str}"
        ),
        reply_markup=keyboard,
        parse_mode='HTML'
    )


async def handle_cancel_confirm(query, user_id, lottery_id, db, lottery_service, notification_service, scheduler_service=None):
    """确认取消抽奖"""
    # 从 state 获取取消原因
    reason = "管理员取消"
    if user_id in admin_conversation_states:
        state = admin_conversation_states[user_id]
        reason = state.get("data", {}).get("cancel_reason", "管理员取消")

    # 取消抽奖（统一经 service 层）
    result = await lottery_service.cancel_lottery(lottery_id, reason)
    if "error" in result:
        await query.answer(f"⚠️ {result['error']}", show_alert=True)
        return

    # 取消定时开奖任务（防止残留）
    if scheduler_service:
        scheduler_service.cancel_draw_job(lottery_id)

    # 发送通知（群组 + 私聊参与者 + 频道）
    await notification_service.notify_lottery_cancelled(lottery_id, reason)

    await query.edit_message_text(f"✅ 抽奖 #{lottery_id} 已取消并已通知所有参与者")
    reset_admin_state(user_id)


async def handle_draw_confirm(query, user_id, lottery_id, db, lottery_service, notification_service):
    """确认提前开奖"""
    lottery = db.get_lottery(lottery_id)
    if not lottery or lottery['status'] not in ('active', 'drawing'):
        await query.edit_message_text("❌ 抽奖不存在或已结束")
        reset_admin_state(user_id)
        return

    result = lottery_service.execute_draw(lottery_id)
    if "error" in result:
        # 开奖失败（人数不足等）：通知参与者抽奖已取消
        await notification_service.notify_lottery_cancelled(lottery_id, result['error'])
        await query.edit_message_text(f"❌ 开奖失败：{result['error']}，已通知所有参与者")
        reset_admin_state(user_id)
        return

    winners = result.get('winners', {})
    await notification_service.notify_draw_completed(lottery_id, winners)

    await query.edit_message_text(
        f"✅ 抽奖 #{lottery_id} 开奖完成！\n"
        f"共 {result.get('participant_count', 0)} 人参与，产生 {sum(len(w) for w in winners.values())} 位中奖者"
    )
    reset_admin_state(user_id)


async def handle_publish_confirm(query, user_id, db, config, notification_service, scheduler_service=None):
    """处理发布确认按钮（单项奖和多奖项通用）"""
    state = _get_admin_state(user_id)
    if not state:
        await query.edit_message_text("⚠️ 操作状态已失效，请重新发起创建命令。")
        return

    step = state.get("step")
    mode = state.get("mode")
    # 支持单项确认（waiting_single_confirm）和多奖确认（waiting_confirm）
    if step not in ("waiting_single_confirm", "waiting_confirm"):
        await query.edit_message_text("⚠️ 操作状态异常，请重新发起创建命令。")
        await _clear_admin_state(user_id)
        return

    data = state["data"]
    mode = state["mode"]
    await _clear_admin_state(user_id)

    try:
        if mode == "single":
            lottery_id = db.create_lottery(
                chat_id=config.group_id,
                channel_id=config.channel_id if config.channel_required else None,
                mode='single',
                title=data["prize_name"],
                min_participants=data["min_participants"],
                scheduled_at=data["scheduled_at"],
                created_by=user_id
            )
            db.add_prize_level(lottery_id, 1, data["prize_name"], data["prize_quantity"])
            await query.edit_message_text(
                f"✅ 抽奖发布成功！\n\n"
                f"🎰 抽奖ID：{lottery_id}\n"
                f"📌 标题：{data['prize_name']}\n"
                f"🎁 奖品：{data['prize_name']} × {data['prize_quantity']}\n"
                f"👥 最低参与：{data['min_participants']}人\n"
                f"⏰ 开奖时间：{data['scheduled_at'].strftime('%Y-%m-%d %H:%M')}",
                parse_mode='HTML'
            )
        else:
            lottery_id = db.create_lottery(
                chat_id=config.group_id,
                channel_id=config.channel_id if config.channel_required else None,
                mode='multi',
                title=data["title"],
                min_participants=data["min_participants"],
                scheduled_at=data["scheduled_at"],
                created_by=user_id
            )
            for p in data["prizes"]:
                db.add_prize_level(lottery_id, p["level"], p["name"], p["quantity"])
            await query.edit_message_text(
                f"✅ 多等奖抽奖发布成功！\n\n"
                f"🎰 抽奖ID：{lottery_id}\n"
                f"📌 标题：{data['title']}\n"
                f"共 {len(data['prizes'])} 个奖项\n"
                f"⏰ 开奖时间：{data['scheduled_at'].strftime('%Y-%m-%d %H:%M')}",
                parse_mode='HTML'
            )

        await notification_service.notify_lottery_published(lottery_id)
        await notification_service.notify_channel_lottery(lottery_id)

        # 注册定时开奖任务
        if scheduler_service and data["scheduled_at"]:
            scheduler_service.schedule_draw_job(lottery_id, data["scheduled_at"])

        logger.info(f"Created lottery {lottery_id} by admin {user_id} (mode={mode})")

    except Exception as e:
        logger.error(f"Failed to create lottery: {e}")
        await query.edit_message_text(f"❌ 创建失败：{str(e)}")



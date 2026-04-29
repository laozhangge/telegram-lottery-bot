"""
管理员命令处理器
"""

import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from telegram import Update
from telegram.ext import ContextTypes

from utils.helpers import get_level_name

from keyboards.inline import (
    active_lotteries_keyboard,
    cancel_confirm_keyboard,
    draw_confirm_keyboard,
    back_to_menu_keyboard,
    publish_confirm_keyboard,
)

import asyncio

logger = logging.getLogger(__name__)

# 统一时区：Asia/Shanghai
TZ = ZoneInfo("Asia/Shanghai")

# 管理员命令处理时的上下文状态存储
# 每个用户一把锁，防止多管理员并发操作时状态互相覆盖
#
# ⚠️ 注意：状态存储在进程内存中，机器人重启后丢失
#   多实例部署时会状态不一致（仅适合单实例部署）
#   如需生产级持久化，建议迁移到 Redis
admin_conversation_states: dict[int, dict] = {}
_admin_locks: dict[int, asyncio.Lock] = {}


def _get_user_lock(user_id: int) -> asyncio.Lock:
    """获取或创建指定用户的锁"""
    if user_id not in _admin_locks:
        _admin_locks[user_id] = asyncio.Lock()
    return _admin_locks[user_id]


async def _set_admin_state(user_id: int, state: dict):
    """线程安全地设置用户状态（外部调用，自动加锁）"""
    lock = _get_user_lock(user_id)
    async with lock:
        admin_conversation_states[user_id] = state

def _set_admin_state_unsafe(user_id: int, state: dict):
    """设置用户状态（假设调用方已持有锁，锁内使用）"""
    admin_conversation_states[user_id] = state


def _get_admin_state(user_id: int) -> dict | None:
    """获取用户状态（直接读取，写操作由锁保护）"""
    return admin_conversation_states.get(user_id)

def _get_admin_state_unsafe(user_id: int) -> dict | None:
    """获取用户状态（假设调用方已持有锁，锁内使用）"""
    return admin_conversation_states.get(user_id)


async def _clear_admin_state(user_id: int):
    """线程安全地清除用户状态"""
    lock = _get_user_lock(user_id)
    async with lock:
        admin_conversation_states.pop(user_id, None)


def reset_admin_state(user_id: int):
    """同步清除状态（兼容非 async 上下文）"""
    if user_id in admin_conversation_states:
        del admin_conversation_states[user_id]




async def _modify_admin_state(user_id: int, modifier):
    """
    线程安全地修改用户状态。
    modifier 是 callable，接受当前 state dict（或 None），返回新 state dict。
    整个读-改-写在同一把锁内完成，防止并发覆盖。
    """
    lock = _get_user_lock(user_id)
    async with lock:
        old_state = admin_conversation_states.get(user_id)
        new_state = modifier(old_state)
        if new_state is None:
            admin_conversation_states.pop(user_id, None)
        else:
            admin_conversation_states[user_id] = new_state
        return new_state


def reset_admin_state(user_id: int):
    """清除用户状态（同步接口，保留兼容性）"""
    admin_conversation_states.pop(user_id, None)


async def cmd_create_single(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """创建单项奖抽奖"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    # 权限检查
    if not user_service.is_admin(user_id, chat_id):
        await update.message.reply_text("⛔ 只有管理员才能执行此操作")
        return

    # 私聊专用检查
    if update.effective_chat.type != 'private':
        await update.message.reply_text(
            "📌 管理命令请在私聊中使用，请点击：\n"
            "👉 @kooya_lucky_bot",
            parse_mode='HTML'
        )
        return

    # 重置状态，开始分步引导
    await _set_admin_state(user_id, {
        "step": "waiting_prize_name",
        "mode": "single",
        "data": {}
    })

    await update.message.reply_text(
        "📦 【创建单项奖抽奖】\n\n"
        "请输入奖品名称：\n"
        "例如：端午节福利礼品",
        parse_mode='HTML'
    )


async def cmd_create_multi(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """创建多等奖抽奖"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    if not user_service.is_admin(user_id, chat_id):
        await update.message.reply_text("⛔ 只有管理员才能执行此操作")
        return

    if update.effective_chat.type != 'private':
        await update.message.reply_text(
            "📌 管理命令请在私聊中使用，请点击：\n"
            "👉 @kooya_lucky_bot",
            parse_mode='HTML'
        )
        return


    await _set_admin_state(user_id, {
        "step": "waiting_title",
        "mode": "multi",
        "data": {}
    })

    await update.message.reply_text(
        "🎁 【创建多等奖抽奖】\n\n"
        "请输入抽奖标题：\n"
        "例如：端午节大型抽奖活动",
        parse_mode='HTML'
    )


async def handle_admin_text_input(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """
    处理管理员在创建抽奖过程中的文本输入
    返回 True 表示已处理，False 表示不是管理员的创建流程
    """
    # 奖项等级中文映射（必须放在函数开头，避免 Python 局部作用域问题）
    user_id = update.effective_user.id
    text = update.message.text.strip()

    # 整个函数在用户锁内执行，防止并发消息覆盖状态
    lock = _get_user_lock(user_id)
    async with lock:
        state = _get_admin_state_unsafe(user_id)
        if state and state.get("step") == "waiting_cancel_reason":
            reason = update.message.text.strip()
            if not reason:
                await update.message.reply_text("⚠️ 取消原因不能为空，请输入：")
                return True
            state["data"]["cancel_reason"] = reason
            state["step"] = "waiting_cancel_confirm"
            _set_admin_state_unsafe(user_id, state)
            keyboard = cancel_confirm_keyboard(state["data"]["lottery_id"])
            await update.message.reply_text(
                f"❓ 确认取消该抽奖？\n\n📝 取消原因：{reason}",
                reply_markup=keyboard,
                parse_mode='HTML'
            )
            return True

    state = _get_admin_state_unsafe(user_id)
    if state is None:
        return False
    step = state["step"]
    mode = state["mode"]

    # ── 单奖项模式 ──
    if mode == "single":
        if step == "waiting_prize_name":
            state["data"]["prize_name"] = text
            state["step"] = "waiting_prize_quantity"
            _set_admin_state_unsafe(user_id, state)
            await update.message.reply_text("请输入奖品数量：")
            return True

        elif step == "waiting_prize_quantity":
            try:
                qty = int(text)
                if qty <= 0:
                    raise ValueError
                state["data"]["prize_quantity"] = qty
            except ValueError:
                await update.message.reply_text("⚠️ 请输入有效的正整数")
                return True
            state["step"] = "waiting_min_participants"
            _set_admin_state_unsafe(user_id, state)
            await update.message.reply_text(
                "请输入最低参与人数（达不到该人数则开奖时自动取消）：\n"
                "例如：10"
            )
            return True

        elif step == "waiting_min_participants":
            try:
                min_p = int(text)
                if min_p <= 0 or min_p > 10000:
                    raise ValueError
                state["data"]["min_participants"] = min_p
            except ValueError:
                await update.message.reply_text("⚠️ 请输入 1~10000 之间的整数")
                return True
            state["step"] = "waiting_scheduled_at"
            _set_admin_state_unsafe(user_id, state)
            await update.message.reply_text(
                "请输入定时开奖时间（格式：YYYY-MM-DD HH:MM）：\n"
                "例如：2026-04-15 20:00\n\n"
                "※ 到时间自动开奖"
            )
            return True

        elif step == "waiting_scheduled_at":
            try:
                # 解析为 Asia/Shanghai 时区（用户输入的就是本地时间）
                naive_dt = datetime.strptime(text, "%Y-%m-%d %H:%M")
                scheduled_at = naive_dt.replace(tzinfo=TZ)
                if scheduled_at <= datetime.now(tz=TZ):
                    await update.message.reply_text("⚠️ 开奖时间必须是将来的时间，请重新输入：")
                    return True
                state["data"]["scheduled_at"] = scheduled_at
            except ValueError:
                await update.message.reply_text(
                    "⚠️ 时间格式错误，请按格式输入（YYYY-MM-DD HH:MM）：\n"
                    "例如：2026-04-15 20:00"
                )
                return True

            # 显示确认预览
            data = state["data"]
            preview = (
                f"📋 【抽奖预览】\n\n"
                f"📌 标题：{data['prize_name']}\n"
                f"🎁 奖品：{data['prize_name']} × {data['prize_quantity']}\n"
                f"👥 最低参与：{data['min_participants']}人\n"
                f"⏰ 开奖时间：{scheduled_at.strftime('%Y-%m-%d %H:%M')}\n\n"
                f"请确认发布？"
            )
            state["step"] = "waiting_single_confirm"
            _set_admin_state_unsafe(user_id, state)
            await update.message.reply_text(preview, reply_markup=publish_confirm_keyboard(), parse_mode='HTML')
            return True

    # ── 多奖项模式 ──
    elif mode == "multi":
        if step == "waiting_title":
            state["data"]["title"] = text
            state["step"] = "waiting_prize_1_name"
            state["data"]["prizes"] = []
            state["data"]["current_level"] = 1
            _set_admin_state_unsafe(user_id, state)
            await update.message.reply_text(
                f"请输入【一等奖】奖品名称：\n"
                "例如：iPhone 15"
            )
            return True

        elif step.startswith("waiting_prize_"):
            # 解析 step：waiting_prize_{level}_name | waiting_prize_{level}_quantity | waiting_prize_{level}_name_more
            # _name_more split 后 parts[3]="name", parts[4]="more"，所以先判断 endswith
            level = int(step.split("_")[2])

            if step.endswith("_name_more"):
                # 用户回复：添加下一等奖 or 结束
                if text in ["完成了", "完成", "没有了", "没", "不加了", "q", "done", "end"]:
                    state["step"] = "waiting_min_participants"
                    _set_admin_state_unsafe(user_id, state)
                    await update.message.reply_text("请输入最低参与人数：")
                else:
                    # 用户输入当作下一等奖名称
                    level = len(state["data"]["prizes"]) + 1
                    state["data"]["prizes"].append({"level": level, "name": text, "quantity": 0})
                    state["step"] = f"waiting_prize_{level}_quantity"
                    _set_admin_state_unsafe(user_id, state)
                    await update.message.reply_text(
                        f"请输入【{get_level_name(level)}】数量："
                    )
                return True

            elif step.endswith("_name"):
                state["data"]["prizes"].append({"level": level, "name": text, "quantity": 0})
                state["step"] = f"waiting_prize_{level}_quantity"
                _set_admin_state_unsafe(user_id, state)
                await update.message.reply_text(
                    f"请输入【{get_level_name(level)}】数量："
                )
                return True

            elif step.endswith("_quantity"):
                try:
                    qty = int(text)
                    if qty <= 0:
                        raise ValueError
                    state["data"]["prizes"][-1]["quantity"] = qty
                except ValueError:
                    await update.message.reply_text("⚠️ 请输入有效的正整数")
                    return True

                # 添加完该等奖后，问是否继续添加下一等奖
                next_level = level + 1
                if next_level <= 5:
                    state["step"] = f"waiting_prize_{level}_name_more"
                    _set_admin_state_unsafe(user_id, state)
                    await update.message.reply_text(
                        f"添加完成！\n\n"
                        f"请输入【{get_level_name(next_level)}】奖品名称\n"
                        f"（输入 \"完成\" 结束添加，直接输入奖品名称继续）："
                    )
                else:
                    state["step"] = "waiting_min_participants"
                    _set_admin_state_unsafe(user_id, state)
                    await update.message.reply_text("请输入最低参与人数：")
                return True

        elif step == "waiting_min_participants":
            try:
                min_p = int(text)
                if min_p <= 0 or min_p > 10000:
                    raise ValueError
                state["data"]["min_participants"] = min_p
            except ValueError:
                await update.message.reply_text("⚠️ 请输入 1~10000 之间的整数")
                return True
            state["step"] = "waiting_scheduled_at"
            _set_admin_state_unsafe(user_id, state)
            await update.message.reply_text(
                "请输入定时开奖时间（格式：YYYY-MM-DD HH:MM）：\n"
                "例如：2026-04-15 20:00"
            )
            return True

        elif step == "waiting_scheduled_at":
            try:
                naive_dt = datetime.strptime(text, "%Y-%m-%d %H:%M")
                scheduled_at = naive_dt.replace(tzinfo=TZ)
                if scheduled_at <= datetime.now(tz=TZ):
                    await update.message.reply_text("⚠️ 开奖时间必须是将来的时间，请重新输入：")
                    return True
                state["data"]["scheduled_at"] = scheduled_at
            except ValueError:
                await update.message.reply_text(
                    "⚠️ 时间格式错误，请按格式输入（YYYY-MM-DD HH:MM）："
                )
                return True

            # 预览确认
            data = state["data"]
            prizes_text = "\n".join(
                f"  {get_level_name(p['level'])}：{p['name']} × {p['quantity']}"
                for p in data["prizes"]
            )
            preview = (
                f"📋 【抽奖预览】\n\n"
                f"📌 标题：{data['title']}\n"
                f"🎁 奖品：\n{prizes_text}\n"
                f"👥 最低参与：{data['min_participants']}人\n"
                f"⏰ 开奖时间：{scheduled_at.strftime('%Y-%m-%d %H:%M')}\n\n"
                f"请确认发布？"
            )
            state["step"] = "waiting_confirm"
            _set_admin_state_unsafe(user_id, state)
            await update.message.reply_text(preview, reply_markup=publish_confirm_keyboard(), parse_mode='HTML')
            return True

        elif step == "waiting_confirm":
            # 多奖项已迁移到按钮确认，文本输入不再处理（由 handle_publish_confirm 处理）
            await update.message.reply_text("⚠️ 请点击下方「确认发布」或「取消发布」按钮。")
            return True

    # ── 兜底：未知 step（防止状态丢失后管理员输入被吞） ──
    logger.warning(f"Unknown admin state step '{step}' for user {user_id}, resetting")
    reset_admin_state(user_id)
    await update.message.reply_text("⚠️ 操作状态已失效，请重新发起命令。")
    return True


async def cmd_active(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """查看进行中的抽奖"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    if not user_service.is_admin(user_id, chat_id):
        await update.message.reply_text("⛔ 只有管理员才能执行此操作")
        return

    if update.effective_chat.type != 'private':
        await update.message.reply_text(
            "📌 管理命令请在私聊中使用，请点击：\n"
            "👉 @kooya_lucky_bot",
            parse_mode='HTML'
        )
        return

    lotteries = db.get_active_lotteries(config.group_id)
    if not lotteries:
        await update.message.reply_text("📭 当前没有进行中的抽奖")
        return

    for lot in lotteries:
        prizes = db.get_prizes(lot['id'])
        count = db.get_participation_count(lot['id'])
        # 安全解析开奖时间（兼容 datetime 对象和 ISO 字符串）
        scheduled_str = '手动开奖'
        if lot['scheduled_at']:
            try:
                dt = lot['scheduled_at']
                if isinstance(dt, str):
                    dt = datetime.fromisoformat(dt)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=TZ)
                scheduled_str = dt.strftime('%Y-%m-%d %H:%M')
            except Exception:
                scheduled_str = '待定'

        if lot['mode'] == 'single':
            prize_text = f"{prizes[0]['name']} × {prizes[0]['quantity']}"
        else:
            lines = [f"{get_level_name(p['level'])}：{p['name']} × {p['quantity']}" for p in prizes]
            prize_text = "\n".join(lines)

        msg = (
            f"🎰 #LOT-{lot['id']:04d}\n"
            f"📌 标题：{lot['title']}\n"
            f"🎁 奖品：\n{prize_text}\n"
            f"👥 参与：{count}人 / 最少{lot['min_participants']}人\n"
            f"⏰ 开奖：{scheduled_str}\n"
            f"状态：进行中 ✅"
        )
        await update.message.reply_text(msg, parse_mode='HTML')


async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """查看抽奖历史"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    if not user_service.is_admin(user_id, chat_id):
        await update.message.reply_text("⛔ 只有管理员才能执行此操作")
        return

    if update.effective_chat.type != 'private':
        await update.message.reply_text(
            "📌 管理命令请在私聊中使用，请点击：\n"
            "👉 @kooya_lucky_bot",
            parse_mode='HTML'
        )
        return

    page = 1
    if context.args:
        try:
            page = int(context.args[0])
        except ValueError:
            page = 1

    total = db.get_completed_lotteries_count(config.group_id)
    if total == 0:
        await update.message.reply_text("📭 暂无历史记录")
        return

    for msg in render_history_page(page, db, config):
        await update.message.reply_text(**msg)


def render_history_page(page: int, db, config) -> list[dict]:
    """渲染指定页的历史记录，返回消息字典列表（供 reply_text）"""
    total = db.get_completed_lotteries_count(config.group_id)
    if total == 0:
        return [{"text": "📭 暂无历史记录"}]

    lotteries = db.get_completed_lotteries(config.group_id, page=page, limit=10)
    total_pages = max(1, (total + 9) // 10)

    msgs = []
    header = (
        f"📋 <b>抽奖历史</b>　共 {total} 条（第 {page}/{total_pages} 页）\n\n"
        "<code>"
        f"{'ID':<4} {'开奖时间':<12} {'标题':<10} {'奖品':<12} {'参与':<5} {'中奖者'}\n"
        f"{'-'*4} {'': <12} {'': <10} {'': <12} {'': <5} {'-'*20}"
        "</code>"
    )
    msgs.append({"text": header, "parse_mode": "HTML"})

    for lot in lotteries:
        prizes = db.get_prizes(lot['id'])
        winners = db.get_winners(lot['id'])
        count = db.get_participation_count(lot['id'])

        drawn_str = '-'
        if lot.get('drawn_at'):
            try:
                dt = lot['drawn_at']
                if isinstance(dt, str):
                    dt = datetime.fromisoformat(dt)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=TZ)
                drawn_str = dt.strftime('%m-%d %H:%M')
            except Exception:
                drawn_str = '-'

        prize_desc = " / ".join(f"{p['name'][:5]}×{p['quantity']}" for p in prizes) if prizes else '-'
        winner_text = ", ".join(
            f"@{w.get('username', w['full_name'][:4])}" for w in winners[:2]
        ) or "无"
        if len(winners) > 2:
            winner_text += f" +{len(winners)-2}"

        status_icon = "✅" if lot['status'] == 'completed' else "❌"

        row = (
            f"<code>"
            f"{lot['id']:<4} "
            f"{drawn_str:<12} "
            f"{lot['title'][:8]:<10} "
            f"{prize_desc[:10]:<12} "
            f"{count:<5} "
            f"{winner_text} {status_icon}"
            "</code>"
        )
        msgs.append({"text": row, "parse_mode": "HTML"})

    from keyboards.inline import history_page_keyboard
    msgs.append({"text": "翻页：", "reply_markup": history_page_keyboard(page, total)})
    return msgs


async def cmd_participants(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """查看活动参与人"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    if not user_service.is_admin(user_id, chat_id):
        await update.message.reply_text("⛔ 只有管理员才能执行此操作")
        return

    if update.effective_chat.type != 'private':
        await update.message.reply_text(
            "📌 管理命令请在私聊中使用，请点击：\n"
            "👉 @kooya_lucky_bot",
            parse_mode='HTML'
        )
        return

    lotteries = db.get_active_lotteries(config.group_id)
    if not lotteries:
        await update.message.reply_text("📭 当前没有进行中的抽奖")
        return

    for lot in lotteries:
        participants = db.get_participants(lot['id'])
        count = db.get_participation_count(lot['id'])
        msg = (
            f"👥 #LOT-{lot['id']:04d} {lot['title']}\n"
            f"参与人数：{count}人 / 最少{lot['min_participants']}人\n"
        )
        if participants:
            # 截断避免消息过长，最多显示10人
            display = participants[:10]
            names = ", ".join(p['full_name'] for p in display)
            if len(participants) > 10:
                names += f"  等共 {len(participants)} 人"
            msg += f"成员：{names}"
        else:
            msg += "（暂无参与者）"

        await update.message.reply_text(msg, parse_mode='HTML')


async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """取消抽奖"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    if not user_service.is_admin(user_id, chat_id):
        await update.message.reply_text("⛔ 只有管理员才能执行此操作")
        return

    if update.effective_chat.type != 'private':
        await update.message.reply_text(
            "📌 管理命令请在私聊中使用，请点击：\n"
            "👉 @kooya_lucky_bot",
            parse_mode='HTML'
        )
        return

    lotteries = db.get_active_lotteries(config.group_id)
    if not lotteries:
        await update.message.reply_text("📭 当前没有进行中的抽奖可取消")
        return

    # 保存状态，等待用户选择要取消的抽奖
    await _set_admin_state(user_id, {"step": "waiting_cancel_lottery", "data": {}})

    keyboard = active_lotteries_keyboard(lotteries)
    await update.message.reply_text(
        "❌ 请选择要取消的抽奖：",
        reply_markup=keyboard
    )


async def cmd_draw(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """手动提前开奖"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    if not user_service.is_admin(user_id, chat_id):
        await update.message.reply_text("⛔ 只有管理员才能执行此操作")
        return

    if update.effective_chat.type != 'private':
        await update.message.reply_text(
            "📌 管理命令请在私聊中使用，请点击：\n"
            "👉 @kooya_lucky_bot",
            parse_mode='HTML'
        )
        return

    lotteries = db.get_active_lotteries(config.group_id)
    if not lotteries:
        await update.message.reply_text("📭 当前没有进行中的抽奖可开奖")
        return

    await _set_admin_state(user_id, {"step": "waiting_draw_lottery", "data": {}})

    keyboard = active_lotteries_keyboard(lotteries)
    await update.message.reply_text(
        "🎲 请选择要提前开奖的抽奖：",
        reply_markup=keyboard
    )


async def cmd_sync_admins(update: Update, context: ContextTypes.DEFAULT_TYPE, user_service, db, config, lottery_service, notification_service):
    """同步群组管理员"""
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    if not user_service.is_admin(user_id, chat_id):
        await update.message.reply_text("⛔ 只有管理员才能执行此操作")
        return

    if update.effective_chat.type != 'private':
        await update.message.reply_text(
            "📌 管理命令请在私聊中使用，请点击：\n"
            "👉 @kooya_lucky_bot",
            parse_mode='HTML'
        )
        return

    await update.message.reply_text("🔄 正在同步管理员信息...")

    try:
        count = await user_service.sync_admins()
        # 同步完成后，为所有管理员私聊注册公共+管理员合并命令
        admins = db.get_group_admins(config.group_id)
        admin_ids = [a['user_id'] for a in admins]
        from bot_commands import setup_bot_commands_for_all_admins
        await setup_bot_commands_for_all_admins(context.application, admin_ids)
        await update.message.reply_text(f"✅ 管理员同步完成！\n\n共同步 {count} 位管理员\n已刷新命令菜单。")
    except Exception as e:
        logger.error(f"Sync admins failed: {e}")
        await update.message.reply_text(f"❌ 同步失败：{str(e)}")

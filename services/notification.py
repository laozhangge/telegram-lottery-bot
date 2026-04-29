"""
通知服务
封装所有机器人主动发送的消息（群组通知 + 私聊通知）
所有方法均为 async，调用方需 await。

速率控制策略：
- 每条消息间隔 50ms（约 20 条/秒），远低于 TG 的 30 条/秒上限
- 遇到 429：自动提取 retry_after 秒数，等待后重试（最多 3 次，指数退避）
- 批量发送有进度日志，方便追踪
"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

from utils.helpers import get_level_name, parse_datetime

logger = logging.getLogger(__name__)

TZ = ZoneInfo("Asia/Shanghai")

# ── 速率控制常量 ──────────────────────────────────────────────
# TG 每秒约 30 条，50ms/条 ≈ 20 条/秒，留足余量
MSG_INTERVAL = 0.05   # 两条消息之间的最小间隔（秒）
BATCH_REPORT = 50      # 每发多少条报告一次进度


class NotificationService:
    def __init__(self, bot, db, config):
        self.bot = bot
        self.db = db
        self.config = config
        self._bot_username: Optional[str] = None

    async def _get_bot_username(self) -> str:
        if self._bot_username is None:
            me = await self.bot.get_me()
            self._bot_username = me.username
        return self._bot_username

    # ─────────────────────────────────────────────────────────
    # 辅助方法
    # ─────────────────────────────────────────────────────────

    async def _send_dm(self, user_id: int, text: str) -> bool:
        """发送私聊消息，异常返回 False（不向上抛）"""
        try:
            await self.bot.send_message(chat_id=user_id, text=text, parse_mode='HTML')
            return True
        except Exception as e:
            logger.warning(f"Failed to DM user {user_id}: {e}")
            return False

    async def _send_dm_safe(self, user_id: int, text: str) -> bool:
        """
        发送私聊消息，带速率控制 + 429 自动重试。
        - 每条消息间隔 MSG_INTERVAL 秒，防止触发 TG 限流。
        - 收到 429 时，自动解析 retry_after 并等待后重试（最多3次，指数退避）。
        """
        for attempt in range(3):
            try:
                await asyncio.sleep(MSG_INTERVAL)
                await self.bot.send_message(chat_id=user_id, text=text, parse_mode='HTML')
                return True
            except Exception as e:
                err_str = str(e)
                if attempt < 2 and ('429' in err_str or 'Too Many Requests' in err_str or 'retry after' in err_str.lower()):
                    # 尝试从错误信息中提取 retry_after 秒数
                    match = re.search(r'retry after\s*(\d+)', err_str, re.IGNORECASE)
                    wait = int(match.group(1)) if match else 2 ** attempt
                    logger.warning(
                        f"TG rate limited (attempt {attempt+1}/3), waiting {wait:.1f}s "
                        f"before retry for user {user_id}"
                    )
                    await asyncio.sleep(wait)
                    continue
                logger.warning(f"Failed to DM user {user_id} after {attempt+1} attempts: {e}")
                return False
        return False

    async def _batch_send_rate_limited(self, tasks: list, label: str = "", mark_notified: bool = False, lottery_id: int = 0):
        """
        批量发送私聊消息，速率控制 + 进度日志。
        tasks: [(user_id, text)...] 或 [(user_id, text, level)...]（中奖者专用，带 level 用于 mark_winner_notified）
        mark_notified: 是否调用 db.mark_winner_notified（仅中奖者需要）
        """
        total = len(tasks)
        if total == 0:
            return
        logger.info(f"Batch sending {total} DMs for {label}")
        for idx, task in enumerate(tasks, 1):
            user_id = task[0]
            text = task[1]
            level = task[2] if len(task) > 2 else 0

            ok = await self._send_dm_safe(user_id, text)

            if mark_notified and ok and lottery_id:
                self.db.mark_winner_notified(lottery_id, user_id, level)

            if idx % BATCH_REPORT == 0 or idx == total:
                logger.info(f"  {label}: {idx}/{total} DMs sent")
            if not ok:
                logger.warning(f"  failed to DM {user_id} at {idx}/{total}")
        logger.info(f"Batch complete: {total} DMs sent for {label}")

    async def _notify_channel_draw(self, lottery_id: int, winners: dict[int, list[dict]], prize_lines: list[str], participant_count: int):
        """在频道发送开奖结果公告"""
        lottery = self.db.get_lottery(lottery_id)
        winner_ids = {w['user_id'] for level_list in winners.values() for w in level_list}
        winner_count = len(winner_ids)

        msg = (
            f"🎊 【抽奖开奖】\n\n"
            f"📌 标题：{lottery['title']}\n"
            f"👥 参与人数：{participant_count}人\n"
            f"🏆 中奖人数：{winner_count}人\n\n"
            + "\n\n".join(prize_lines)
            + "\n\n感谢参与！下次抽奖见 👋"
        )
        try:
            await self.bot.send_message(chat_id=self.config.channel_id, text=msg, parse_mode='HTML')
            logger.info(f"Channel draw notification sent for lottery {lottery_id}")
        except Exception as e:
            logger.error(f"Failed to send channel draw notification: {e}")

    # ─────────────────────────────────────────────────────────
    # 抽奖发布通知（群组）
    # ─────────────────────────────────────────────────────────

    async def notify_lottery_published(self, lottery_id: int) -> Optional[int]:
        """在群组发送抽奖发布通知，返回消息ID"""
        lottery = self.db.get_lottery(lottery_id)
        prizes = self.db.get_prizes(lottery_id)

        if lottery['mode'] == 'single':
            prize_text = f"{prizes[0]['name']} × {prizes[0]['quantity']}"
        else:
            lines = []
            for p in prizes:
                lines.append(f"{get_level_name(p['level'])}：{p['name']} × {p['quantity']}")
            prize_text = "\n".join(lines)

        scheduled_str = ""
        parsed = parse_datetime(lottery['scheduled_at'])
        if parsed:
            scheduled_str = f"\n⏰ 开奖时间：{parsed.strftime('%Y-%m-%d %H:%M')}"
        else:
            scheduled_str = ""

        msg = (
            f"🎉 【抽奖发布】\n\n"
            f"📌 标题：{lottery['title']}\n"
            f"🎁 奖品：\n{prize_text}\n"
            f"👥 最低参与：{lottery['min_participants']}人"
            f"{scheduled_str}\n\n"
            f"👇 点击下方按钮参与 👇\n\n"
            f"[ 🎰 参与抽奖 ]\n\n"
            f"⚠️ 参与即表示同意抽奖规则"
        )

        from keyboards.inline import join_button

        try:
            message = await self.bot.send_message(
                chat_id=self.config.group_id,
                text=msg,
                parse_mode='HTML',
                reply_markup=join_button(lottery_id)
            )
            logger.info(f"Sent lottery published notification, message_id={message.message_id}")
            return message.message_id
        except Exception as e:
            logger.error(f"Failed to send lottery published notification: {e}")
            return None

    async def notify_channel_lottery(self, lottery_id: int) -> Optional[int]:
        """在频道发送抽奖通知（如果配置了频道）"""
        if not self.config.channel_id:
            return None

        lottery = self.db.get_lottery(lottery_id)
        prizes = self.db.get_prizes(lottery_id)

        if len(prizes) == 1:
            prize_text = f"{prizes[0]['name']} × {prizes[0]['quantity']}"
        else:
            prize_text = "\n".join(
                f"{get_level_name(p['level'])}：{p['name']} × {p['quantity']}"
                for p in prizes
            )

        bot_username = await self._get_bot_username()

        msg = (
            f"🎉 【抽奖活动】\n\n"
            f"📌 群组抽奖进行中！\n"
            f"🎁 奖品：\n{prize_text}\n"
            f"👥 已有 0 人参与\n\n"
            f"👉 点击参与：https://t.me/{bot_username}?start=lottery_{lottery_id}"
        )

        try:
            message = await self.bot.send_message(
                chat_id=self.config.channel_id,
                text=msg,
                parse_mode='HTML'
            )
            return message.message_id
        except Exception as e:
            logger.warning(f"Failed to send channel notification: {e}")
            return None

    # ─────────────────────────────────────────────────────────
    # 开奖结果通知
    # ─────────────────────────────────────────────────────────

    async def notify_draw_completed(self, lottery_id: int, winners: dict[int, list[dict]]) -> bool:
        """
        开奖完成后：发送开奖结果到群组 + 私聊每个参与者。
        使用速率控制的串行发送，300 人约 15 秒发完，不触发 429。
        """
        lottery = self.db.get_lottery(lottery_id)
        prizes = self.db.get_prizes(lottery_id)
        participants = self.db.get_participants(lottery_id)

        # 1. 群组开奖结果
        prize_lines = []
        for level, winner_list in winners.items():
            prize_name = next((p['name'] for p in prizes if p['level'] == level), '')
            qty = next((p['quantity'] for p in prizes if p['level'] == level), 0)
            lines = [f"🏆 {get_level_name(level)}：{prize_name} × {qty}"]
            for w in winner_list:
                mention = f"<a href='tg://user?id={w['user_id']}'>{w['full_name']}</a>"
                lines.append(f"   🥳 {mention}")
            prize_lines.append("\n".join(lines))

        group_msg = (
            f"🎊 【抽奖开奖】\n\n"
            f"📌 标题：{lottery['title']}\n"
            f"👥 参与人数：{len(participants)}人\n\n"
            + "\n\n".join(prize_lines)
            + "\n\n感谢参与！下次抽奖见 👋"
        )

        try:
            await self.bot.send_message(chat_id=self.config.group_id, text=group_msg, parse_mode='HTML')
        except Exception as e:
            logger.error(f"Failed to send draw group notification: {e}")

        # 2. 私聊中奖者
        winner_ids = {w['user_id'] for level_list in winners.values() for w in level_list}
        winner_tasks = []
        for level, winner_list in winners.items():
            prize_name = next((p['name'] for p in prizes if p['level'] == level), '')
            for w in winner_list:
                dm_msg = (
                    f"🎉 恭喜！你中奖了！\n\n"
                    f"📌 抽奖：{lottery['title']}\n"
                    f"🏆 奖品：{get_level_name(level)} - {prize_name}\n\n"
                    f"请在 7 天内联系管理员领取，逾期视为放弃。\n\n"
                    f"─────────────\n"
                    f"🎫 凭证号：#LOT-{lottery_id:04d}"
                )
                winner_tasks.append((w['user_id'], dm_msg, w.get('level', 1)))

        # 3. 私聊未中奖者
        non_winners = [p for p in participants if p['user_id'] not in winner_ids]
        non_winner_tasks = []
        for p in non_winners:
            dm_msg = (
                f"😢 抽奖结果\n\n"
                f"📌 抽奖：{lottery['title']}\n"
                f"👥 参与人数：{len(participants)}人\n\n"
                f"很遗憾，本次未中奖。\n"
                f"感谢参与，下次抽奖见！👋"
            )
            non_winner_tasks.append((p['user_id'], dm_msg))

        if winner_tasks:
            logger.info(f"Sending {len(winner_tasks)} winner notifications...")
        if non_winner_tasks:
            logger.info(f"Sending {len(non_winner_tasks)} non-winner notifications...")

        # 中奖者和未中奖者都走 _batch_send_rate_limited，受速率控制保护
        await self._batch_send_rate_limited(winner_tasks, label=f"lottery {lottery_id} winners", mark_notified=True, lottery_id=lottery_id)
        await self._batch_send_rate_limited(non_winner_tasks, label=f"lottery {lottery_id} non-winners")

        # 4. 频道公布开奖结果
        if self.config.channel_id:
            await self._notify_channel_draw(lottery_id, winners, prize_lines, len(participants))

        logger.info(f"Lottery {lottery_id}: all notifications sent")
        return True

    # ─────────────────────────────────────────────────────────
    # 取消通知
    # ─────────────────────────────────────────────────────────

    async def notify_lottery_cancelled(self, lottery_id: int, reason: str) -> bool:
        """取消抽奖后：发送取消通知到群组 + 私聊每个参与者（速率控制）"""
        lottery = self.db.get_lottery(lottery_id)
        participants = self.db.get_participants(lottery_id)

        group_msg = (
            f"❌ 【抽奖已取消】\n\n"
            f"📌 标题：{lottery['title']}\n"
            f"📝 取消原因：{reason}\n\n"
            f"抱歉给您带来不便，下次抽奖见 👋"
        )
        try:
            await self.bot.send_message(chat_id=self.config.group_id, text=group_msg, parse_mode='HTML')
        except Exception as e:
            logger.error(f"Failed to send cancel group notification: {e}")

        # 频道取消公告
        if self.config.channel_id:
            channel_msg = (
                f"❌ 【抽奖已取消】\n\n"
                f"📌 标题：{lottery['title']}\n"
                f"📝 取消原因：{reason}\n\n"
                f"抱歉给您带来不便，下次抽奖见 👋"
            )
            try:
                await self.bot.send_message(chat_id=self.config.channel_id, text=channel_msg, parse_mode='HTML')
            except Exception as e:
                logger.error(f"Failed to send cancel channel notification: {e}")

        tasks = []
        for p in participants:
            dm_msg = (
                f"❌ 抽奖已取消\n\n"
                f"📌 抽奖：{lottery['title']}\n"
                f"📝 取消原因：{reason}\n\n"
                f"你的参与已失效，奖品将不会发放。\n"
                f"如有疑问，请联系管理员。\n\n"
                f"感谢理解，下次抽奖见 👋"
            )
            tasks.append((p['user_id'], dm_msg))

        await self._batch_send_rate_limited(tasks, label=f"lottery {lottery_id} cancellation")
        logger.info(f"Lottery {lottery_id}: cancel notifications sent")
        return True

    # ─────────────────────────────────────────────────────────
    # 参与成功通知
    # ─────────────────────────────────────────────────────────

    async def notify_participation_success(self, lottery_id: int, user_id: int, ticket_no: str) -> bool:
        """用户参与抽奖成功后，发送私聊确认"""
        try:
            lottery = self.db.get_lottery(lottery_id)
            count = self.db.get_participation_count(lottery_id)
        except Exception as e:
            logger.error(f"notify_participation_success: DB error lottery={lottery_id}: {e}")
            return False

        parsed = parse_datetime(lottery.get('scheduled_at'))
        scheduled_str = parsed.strftime('%Y-%m-%d %H:%M') if parsed else '待定'

        msg = (
            f"✅ 参与成功！\n\n"
            f"📌 抽奖：{lottery['title']}\n"
            f"🎫 凭证号：{ticket_no}\n"
            f"👥 当前参与人数：{count}人\n\n"
            f"⏰ 开奖时间：{scheduled_str}\n"
            f"开奖结果公布后我会第一时间通知你 🎉"
        )
        try:
            await self.bot.send_message(chat_id=user_id, text=msg, parse_mode='HTML')
            logger.info(f"DM sent to {user_id} for lottery {lottery_id}")
            return True
        except Exception as e:
            logger.warning(f"Failed to send participation DM to {user_id}: {e}")
            return False

    async def notify_participation_failed(self, user_id: int, reason: str) -> bool:
        """用户参与失败时回复"""
        try:
            await self.bot.send_message(chat_id=user_id, text=reason, parse_mode='HTML')
            return True
        except Exception as e:
            logger.warning(f"Failed to send failure message to {user_id}: {e}")
            return False

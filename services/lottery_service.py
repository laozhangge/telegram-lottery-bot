"""
抽奖核心服务
包含抽奖算法、开奖流程等核心逻辑
"""

import random
import logging
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)


class LotteryService:
    def __init__(self, db):
        self.db = db

    def draw_winners(self, participants: list[dict], prizes: list[dict]) -> dict[int, list[dict]]:
        """
        执行抽奖算法
        返回格式: {level: [winner_dict, ...], ...}
        """
        results = {}
        available = participants.copy()

        for prize in prizes:   # prizes 已按 level 排序
            if not available:
                break
            quantity = prize['quantity']
            winners = random.sample(available, min(quantity, len(available)))
            results[prize['level']] = winners
            # 已中奖的人从奖池移除（同一用户不能中多个奖项）
            for w in winners:
                available.remove(w)

        return results

    def execute_draw(self, lottery_id: int) -> dict:
        """
        执行开奖完整流程
        返回 {"success": True, "winners": {...}} 或 {"error": "..."}

        重要：所有数据库写操作完成后才更新状态，避免部分写入后状态已回滚导致数据不一致。
        """
        # 原子更新：只有状态为 active 时才能更新为 drawing，防止竞态
        if not self.db.update_lottery_status_if_active(lottery_id, 'drawing'):
            return {"error": "该抽奖状态已变更，无法开奖（可能已被其他操作处理）"}

        lottery = self.db.get_lottery(lottery_id)
        participants = self.db.get_participants(lottery_id)

        if len(participants) < lottery['min_participants']:
            logger.info(f"Lottery {lottery_id}: insufficient participants ({len(participants)}/{lottery['min_participants']}), cancelling")
            self._cancel_lottery(lottery_id, reason="参与人数未达到最低要求")
            return {"error": "参与人数不足，抽奖已自动取消"}

        try:
            # 执行抽奖算法（纯内存操作）
            prizes = self.db.get_prizes(lottery_id)
            winners = self.draw_winners(participants, prizes)

            # 收集所有待写入的中奖数据（内存中）
            winner_write_data = []
            for level, winner_list in winners.items():
                prize_name = self.db.get_prize_name(lottery_id, level)
                for winner in winner_list:
                    winner_write_data.append({
                        'user_id': winner['user_id'],
                        'username': winner.get('username', ''),
                        'full_name': winner['full_name'],
                        'prize_level': level,
                        'prize_name': prize_name,
                    })

            # 收集未中奖用户历史更新
            winner_ids = {w['user_id'] for level_list in winners.values() for w in level_list}
            not_won_users = [p for p in participants if p['user_id'] not in winner_ids]

        except Exception as e:
            logger.error(f"Lottery {lottery_id} draw error before db write: {e}")
            self.db.update_lottery_status(lottery_id, 'drawing')
            return {"error": f"开奖异常: {str(e)}"}

        # ── 统一写入数据库（一次性完成，避免部分写入问题） ──
        try:
            # 写入所有中奖者
            for wd in winner_write_data:
                self.db.add_winner(
                    lottery_id=lottery_id,
                    user_id=wd['user_id'],
                    username=wd['username'],
                    full_name=wd['full_name'],
                    prize_level=wd['prize_level'],
                    prize_name=wd['prize_name'],
                )
                self.db.update_user_history_result(
                    wd['user_id'], lottery_id, 'won', wd['prize_name']
                )

            # 写入所有未中奖者历史
            for p in not_won_users:
                self.db.update_user_history_result(p['user_id'], lottery_id, 'not_won')

            # 最后更新状态（此时所有数据已写入）
            self.db.update_lottery_status(lottery_id, 'completed', drawn_at=datetime.now())

            logger.info(f"Lottery {lottery_id}: draw completed, winners = {winners}")
            return {"success": True, "winners": winners, "participant_count": len(participants)}
        except Exception as e:
            logger.error(f"Lottery {lottery_id} db write error: {e}")
            # 回滚到 active（drawing 是中间状态，不能留在那里）
            self.db.update_lottery_status(lottery_id, 'active')
            return {"error": f"开奖数据写入异常: {str(e)}"}

    def _cancel_lottery(self, lottery_id: int, reason: str):
        """内部方法：取消抽奖"""
        self.db.update_lottery_status(lottery_id, 'cancelled', cancel_reason=reason)
        # 更新所有参与者的历史
        participants = self.db.get_participants(lottery_id)
        for p in participants:
            self.db.update_user_history_result(p['user_id'], lottery_id, 'cancelled')

    def cancel_lottery(self, lottery_id: int, reason: str) -> dict:
        """
        对外取消抽奖接口（会触发通知）
        注意：实际通知由调用方在 handlers 层处理
        """
        lottery = self.db.get_lottery(lottery_id)
        if not lottery:
            return {"error": "抽奖不存在"}
        if lottery['status'] != 'active':
            return {"error": f"该抽奖状态为 {lottery['status']}，无法取消"}

        self._cancel_lottery(lottery_id, reason)
        logger.info(f"Lottery {lottery_id} cancelled: {reason}")
        return {"success": True}

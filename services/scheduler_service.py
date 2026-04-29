"""
定时任务服务
使用 python-telegram-bot 内置的 JobQueue 管理定时开奖任务
JobQueue 与 Application 的 event loop 深度集成，无需自己管理 loop
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from apscheduler.triggers.date import DateTrigger

logger = logging.getLogger(__name__)

# 统一时区
TZ = ZoneInfo("Asia/Shanghai")


class SchedulerService:
    def __init__(self, db, lottery_service, notification_service, config, app=None):
        self.db = db
        self.lottery_service = lottery_service
        self.notification_service = notification_service
        self.config = config
        self.app = app  # Telegram Application 实例
        self._jobs = {}  # {lottery_id: Job}
        self._pending_tasks = []  # 保存 task 引用防止被 GC 回收

    def attach_app(self, app):
        """将 JobQueue 的 application 绑定到 app"""
        self.app = app
        app.job_queue.set_application(app)

    def schedule_draw_job(self, lottery_id: int, scheduled_at: datetime) -> bool:
        """
        添加一个定时开奖任务
        scheduled_at: 必须是 Asia/Shanghai 时区（tzinfo）的 datetime
        """
        if not self.app or not self.app.job_queue:
            logger.error("JobQueue not attached to app")
            return False

        # 确保 scheduled_at 有 Asia/Shanghai 时区（防止 APScheduler 误当 UTC）
        if scheduled_at.tzinfo is None:
            scheduled_at = scheduled_at.replace(tzinfo=TZ)

        job_id = f"draw_{lottery_id}"

        # 移除已存在的同名任务
        try:
            self.app.job_queue.scheduler.remove_job(job_id, jobstore=None)
        except Exception:
            pass

        try:
            # 注意：JobQueue.run_once() 只接受 callback, data, when, name, chat_id, user_id
            # 不接受 replace_existing（去重由上面的 remove_job 保证）
            self.app.job_queue.run_once(
                self._execute_scheduled_draw,
                when=scheduled_at,
                data=lottery_id,
                name=job_id,
            )
            logger.info(f"Scheduled draw job for lottery {lottery_id} at {scheduled_at} (CST)")
            return True
        except Exception as e:
            logger.error(f"Failed to schedule draw job: {e}")
            return False

    def _execute_scheduled_draw(self, context):
        """
        定时任务回调：执行开奖并发送通知
        context 是 telegram.ext.JobQueue 传入的 JobContext
        """
        import asyncio
        lottery_id = context.job.data if hasattr(context.job, 'data') else context.args[0]

        async def _async_draw():
            try:
                logger.info(f"Scheduler triggered draw for lottery {lottery_id}")
                # 竞态保护：如果状态已经不是 active（已被手动开奖），跳过
                lottery = self.db.get_lottery(lottery_id)
                if not lottery or lottery['status'] != 'active':
                    logger.info(f"Lottery {lottery_id} is no longer active (status={lottery['status'] if lottery else 'N/A'}), skipping scheduled draw")
                    return

                result = self.lottery_service.execute_draw(lottery_id)
                if "error" in result:
                    logger.warning(f"Scheduled draw failed for {lottery_id}: {result['error']}")
                    # 只有参与人数不足才发取消通知；状态变更等错误不通知
                    if "参与人数" in result["error"]:
                        await self.notification_service.notify_lottery_cancelled(lottery_id, result['error'])
                else:
                    winners = result.get('winners', {})
                    await self.notification_service.notify_draw_completed(lottery_id, winners)
            except Exception as e:
                logger.error(f"Error in scheduled draw for lottery {lottery_id}: {e}")
            finally:
                # 必须放 finally，确保任务完成后一定移除，防止 job 残留
                try:
                    self.app.job_queue.scheduler.remove_job(f"draw_{lottery_id}")
                except Exception:
                    pass
                # 任务完成后清理引用
                self._pending_tasks = [t for t in self._pending_tasks if not t.done()]

        # 在 app 的 event loop 中执行，保存引用防止被 GC
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_async_draw())
            self._pending_tasks.append(task)
        except Exception as e:
            logger.error(f"Failed to schedule async draw: {e}")

    def cancel_draw_job(self, lottery_id: int):
        """取消某个抽奖的定时开奖任务"""
        if not self.app or not self.app.job_queue:
            return
        job_id = f"draw_{lottery_id}"
        try:
            self.app.job_queue.scheduler.remove_job(job_id)
            logger.info(f"Cancelled draw job for lottery {lottery_id}")
        except Exception:
            pass

    def load_pending_draws(self):
        """
        启动时从数据库加载所有待开奖任务
        防止服务器重启导致定时任务丢失
        同时处理所有已过时间但未开奖的抽奖（因重启导致调度器丢失）
        """
        if not self.app or not self.app.job_queue:
            logger.warning("JobQueue not ready, skipping load_pending_draws")
            return

        lotteries = self.db.get_active_lotteries_with_schedule()
        now = datetime.now(tz=TZ)  # Asia/Shanghai 现在时间
        reschedule_count = 0
        overdue_count = 0

        for lot in lotteries:
            scheduled_at = lot['scheduled_at']
            if isinstance(scheduled_at, str):
                scheduled_at = datetime.fromisoformat(scheduled_at)
            if scheduled_at.tzinfo is None:
                scheduled_at = scheduled_at.replace(tzinfo=TZ)

            if scheduled_at > now:
                # 未来时间：正常重新注册
                self.schedule_draw_job(lot['id'], scheduled_at)
                reschedule_count += 1
            else:
                # 已过时间但仍是 active（重启丢失了调度器）：立即触发开奖
                logger.info(f"Lottery {lot['id']} overdue (scheduled {scheduled_at}, now {now}), triggering draw")
                asyncio.create_task(self._trigger_overdue_draw(lot['id']))
                overdue_count += 1

        logger.info(f"Loaded {reschedule_count} pending draws, processed {overdue_count} overdue draws")

    async def _trigger_overdue_draw(self, lottery_id: int):
        """触发超时抽奖的开奖（异步，不阻塞启动流程）"""
        try:
            # 防御检查：确保状态仍是 active
            lottery = self.db.get_lottery(lottery_id)
            if not lottery or lottery['status'] != 'active':
                logger.info(f"Overdue draw skipped for {lottery_id}: status={lottery['status'] if lottery else 'N/A'}")
                return

            result = self.lottery_service.execute_draw(lottery_id)
            if "error" in result:
                logger.warning(f"Overdue draw failed for {lottery_id}: {result['error']}")
                # 只有"参与人数不足"才发取消通知；状态变更等错误不通知
                if "参与人数" in result["error"]:
                    await self.notification_service.notify_lottery_cancelled(lottery_id, result['error'])
                return
            winners = result.get('winners', {})
            await self.notification_service.notify_draw_completed(lottery_id, winners)
        except Exception as e:
            logger.error(f"Error triggering overdue draw for {lottery_id}: {e}")

    def start(self):
        """启动调度器（JobQueue 由 app.start() 自动启动）"""
        # 定期检查已移除（改由启动时 load_pending_draws + draw job 自身触发）
        # 如需恢复，定期检查需在 app 启动完成后的 async 上下文中启动
        logger.info("SchedulerService ready (JobQueue managed by Application)")

    async def _check_overdue_draws_async(self, context):
        """定期检查过期抽奖（每分钟运行，异步版本）"""
        try:
            lotteries = self.db.get_active_lotteries_with_schedule()
            now = datetime.now(tz=TZ)
            for lot in lotteries:
                scheduled_at = lot['scheduled_at']
                if isinstance(scheduled_at, str):
                    scheduled_at = datetime.fromisoformat(scheduled_at)
                if scheduled_at.tzinfo is None:
                    scheduled_at = scheduled_at.replace(tzinfo=TZ)
                if scheduled_at <= now and lot['status'] == 'active':
                    logger.info(f"Periodic check: lottery {lot['id']} overdue, triggering draw")
                    await self._trigger_overdue_draw(lot['id'])
        except Exception as e:
            logger.error(f"Error in periodic overdue check: {e}")

    def shutdown(self):
        """关闭调度器"""
        if self.app and self.app.job_queue:
            self.app.job_queue.stop()
        logger.info("Scheduler shutdown")

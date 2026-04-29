"""
用户服务
包含成员身份验证、权限判定等
"""

import logging

logger = logging.getLogger(__name__)


class UserService:
    def __init__(self, bot, db, config):
        self.bot = bot
        self.db = db
        self.config = config

    async def check_membership(self, user_id: int) -> tuple[bool, bool, bool, str]:
        """
        验证用户是否为群组成员、是否关注频道
        返回: (是否通过, 是否已加群, 是否已关注频道, 失败原因)
        两项验证全部执行，失败原因全部返回，不提前退出
        """
        errors: list[str] = []
        in_group = False
        subscribed_channel = False

        # 1. 检查群组成员
        try:
            member = await self.bot.get_chat_member(self.config.group_id, user_id)
            in_group = member.status in ['member', 'administrator', 'creator']
            if not in_group:
                errors.append("请先加入群组才能参与抽奖")
        except Exception as e:
            err_str = str(e)
            if 'Member not found' in err_str or 'Participant_id_invalid' in err_str:
                errors.append("请先加入群组才能参与抽奖")
            else:
                logger.warning(f"Failed to check group membership for {user_id}: {e}")
                errors.append("无法验证群组成员身份，请联系管理员")

        # 2. 检查频道关注（必须关注时才检查）
        if self.config.channel_required and self.config.channel_id:
            try:
                sub = await self.bot.get_chat_member(self.config.channel_id, user_id)
                subscribed_channel = sub.status in ['member', 'administrator', 'creator']
                if not subscribed_channel:
                    errors.append("请先关注频道才能参与抽奖")
            except Exception as e:
                err_str = str(e)
                if 'Member not found' in err_str or 'Participant_id_invalid' in err_str:
                    errors.append("请先关注频道才能参与抽奖")
                else:
                    logger.warning(f"Failed to check channel subscription for {user_id}: {e}")
                    errors.append("无法验证频道关注状态，请联系管理员")

        ok = in_group and (not self.config.channel_required or subscribed_channel or not self.config.channel_id)
        if self.config.channel_required and self.config.channel_id:
            ok = in_group and subscribed_channel
        elif in_group:
            ok = True

        if errors:
            return False, in_group, subscribed_channel, "\n".join(errors)
        return True, True, True, ""

    def is_admin(self, user_id: int, chat_id: int) -> bool:
        """
        判定用户是否为管理员。
        权限只看 user_id，不看 chat_id（因为管理员命令可在私聊执行）。
        只要用户在 group_admins 表中（creator 或 admin 角色）即有权限。
        """
        # 只用 user_id 判定，忽略 chat_id（支持私聊执行管理命令）
        return self.db.is_admin_by_user(user_id)

    async def sync_admins(self) -> int:
        """
        从 Telegram API 同步群组管理员到数据库
        返回同步的管理员数量
        """
        try:
            # 清空旧数据
            self.db.clear_group_admins(self.config.group_id)

            # 获取群组信息（创建者、链接）
            chat = await self.bot.get_chat(self.config.group_id)
            self.config.group_link = chat.invite_link or ''

            # 获取所有管理员
            admins = await self.bot.get_chat_administrators(self.config.group_id)
            count = 0
            for admin in admins:
                role = 'creator' if admin.status == 'creator' else 'admin'
                self.db.upsert_group_admin(
                    chat_id=self.config.group_id,
                    user_id=admin.user.id,
                    username=getattr(admin.user, 'username', '') or '',
                    full_name=admin.user.full_name,
                    role=role
                )
                if admin.status == 'creator':
                    self.config.creator_id = admin.user.id
                count += 1

            # 获取频道链接
            if self.config.channel_id:
                try:
                    channel_chat = await self.bot.get_chat(self.config.channel_id)
                    self.config.channel_link = channel_chat.invite_link or ''
                except Exception as e:
                    logger.warning(f"Failed to get channel info: {e}")

            # 写回配置
            self.config.save()

            logger.info(f"Synced {count} admins for group {self.config.group_id}")
            return count

        except Exception as e:
            logger.error(f"Failed to sync admins: {e}")
            raise

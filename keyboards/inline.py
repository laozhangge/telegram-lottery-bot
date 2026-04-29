"""
内联键盘构建
"""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup


def lottery_list_keyboard(lotteries: list[dict]) -> InlineKeyboardMarkup:
    """进行中抽奖列表的内联键盘"""
    keyboard = []
    for lot in lotteries:
        keyboard.append([
            InlineKeyboardButton(
                f"🎰 {lot['title']} (ID:{lot['id']})",
                callback_data=f"lottery_detail_{lot['id']}"
            )
        ])
    return InlineKeyboardMarkup(keyboard)


def join_button(lottery_id: int) -> InlineKeyboardMarkup:
    """参与抽奖按钮"""
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🎰 参与抽奖", callback_data=f"join_{lottery_id}")
    ]])




def lottery_detail_keyboard(lottery_id: int, has_joined: bool) -> InlineKeyboardMarkup:
    """抽奖详情键盘"""
    keyboard = []
    if has_joined:
        keyboard.append([
            InlineKeyboardButton("✅ 你已参加该抽奖", callback_data=f"my_ticket_{lottery_id}")
        ])
    else:
        keyboard.append([
            InlineKeyboardButton("🎰 参与抽奖", callback_data=f"join_{lottery_id}")
        ])
    return InlineKeyboardMarkup(keyboard)


def cancel_confirm_keyboard(lottery_id: int) -> InlineKeyboardMarkup:
    """取消确认键盘"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ 确认取消", callback_data=f"cancel_confirm_{lottery_id}"),
            InlineKeyboardButton("❎ 暂不取消", callback_data="cancel_abort"),
        ]
    ])


def draw_confirm_keyboard(lottery_id: int) -> InlineKeyboardMarkup:
    """提前开奖确认键盘"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ 确认开奖", callback_data=f"draw_confirm_{lottery_id}"),
            InlineKeyboardButton("❎ 暂不开奖", callback_data="draw_abort"),
        ]
    ])


def publish_confirm_keyboard() -> InlineKeyboardMarkup:
    """发布抽奖确认键盘"""
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ 确认发布", callback_data="publish_confirm"),
            InlineKeyboardButton("❎ 取消发布", callback_data="publish_abort"),
        ]
    ])


def active_lotteries_keyboard(lotteries: list[dict]) -> InlineKeyboardMarkup:
    """进行中抽奖选择键盘（用于选择要操作的抽奖）"""
    keyboard = []
    for lot in lotteries:
        keyboard.append([
            InlineKeyboardButton(
                f"🎰 {lot['title']} (ID:{lot['id']})",
                callback_data=f"select_lottery_{lot['id']}"
            )
        ])
    return InlineKeyboardMarkup(keyboard)


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    """返回菜单"""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 返回菜单", callback_data="back_to_menu")]
    ])


def history_page_keyboard(page: int, total: int, limit: int = 10) -> InlineKeyboardMarkup:
    """历史记录翻页键盘"""
    total_pages = max(1, (total + limit - 1) // limit)
    keyboard = []
    row = []
    if page > 1:
        row.append(InlineKeyboardButton("⬅️ 上一页", callback_data=f"history_prev_{page - 1}"))
    if page < total_pages:
        row.append(InlineKeyboardButton("下一页 ➡️", callback_data=f"history_next_{page + 1}"))
    if row:
        keyboard.append(row)
    keyboard.append([
        InlineKeyboardButton(f"📄 第 {page}/{total_pages} 页", callback_data="history_page_info")
    ])
    return InlineKeyboardMarkup(keyboard)

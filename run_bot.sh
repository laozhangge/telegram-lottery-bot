#!/bin/bash
cd /root/.openclaw/workspace/telegram_lottery_bot
exec python3 bot.py >> /tmp/lottery_bot_restart.log 2>&1

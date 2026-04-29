#!/bin/bash
# 看门狗脚本 - 监测并自动拉起抽奖机器人
# 原则：只管自己拉起的 bot，不碰其他进程

BOT_DIR="/root/.openclaw/workspace/telegram_lottery_bot"
BOT_SCRIPT="bot.py"
LOG_FILE="/tmp/lottery_bot.log"
WATCHDOG_LOG="/tmp/watchdog.log"
BOT_PID_FILE="/tmp/lottery_bot.pid"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$WATCHDOG_LOG"; }

# ── 防止重复启动 ──
if [ -f "$BOT_PID_FILE" ] && kill -0 "$(cat "$BOT_PID_FILE")" 2>/dev/null; then
    log "⚠️ 已有 watchdog 在运行 (PID $(cat "$BOT_PID_FILE"))，退出"
    exit 1
fi

log "🚀 看门狗启动 (PID $$)"

# ── 启动 bot：放入独立进程组，不受 pkill 影响 ──
start_bot() {
    cd "$BOT_DIR"
    # setsid 让 bot 在新会话中运行，pgrep -f 不会扫到 watchdog 自己的 python3
    setsid python3 "$BOT_SCRIPT" >> "$LOG_FILE" 2>&1 &
    BOT_PID=$!
    log "✅ 机器人已拉起 (PID $BOT_PID)"
    echo "$BOT_PID" > "$BOT_PID_FILE"
}

# ── 初始启动 ──
start_bot

# ── 主循环：每 30 秒检查自己拉起的 bot 是否还活着 ──
while true; do
    sleep 30

    # 读取自己拉起的 bot PID
    if [ ! -f "$BOT_PID_FILE" ]; then
        log "⚠️ PID 文件丢失，重新拉起"
        start_bot
        continue
    fi

    BOT_PID=$(cat "$BOT_PID_FILE")
    if ! kill -0 "$BOT_PID" 2>/dev/null; then
        log "⚠️ 机器人已停止 (PID $BOT_PID)，重启中..."
        start_bot
    fi
done

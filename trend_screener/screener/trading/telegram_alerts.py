"""
Telegram Alert Service for Stock Options Trading.
Sends formatted alerts for trade entries, exits, TSL updates, and daily summaries.
"""
import logging
import threading

import requests

from screener.trading.trading_config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

logger = logging.getLogger(__name__)

_instance = None
_lock = threading.Lock()


class TelegramAlerts:
    def __init__(self):
        self.token = TELEGRAM_BOT_TOKEN
        self.chat_id = TELEGRAM_CHAT_ID
        self.enabled = bool(self.token and self.chat_id
                            and self.token != "your_bot_token_here")
        self.base_url = f"https://api.telegram.org/bot{self.token}" if self.enabled else ""
        if self.enabled:
            logger.info("Telegram alerts: ENABLED")
        else:
            logger.info("Telegram alerts: DISABLED (no token/chat_id)")

    def _send(self, text: str, parse_mode: str = "HTML") -> bool:
        if not self.enabled:
            return False
        try:
            resp = requests.post(
                f"{self.base_url}/sendMessage",
                json={
                    "chat_id": self.chat_id,
                    "text": text,
                    "parse_mode": parse_mode,
                    "disable_web_page_preview": True,
                },
                timeout=10,
            )
            if resp.status_code == 200:
                return True
            logger.warning(f"Telegram send failed: {resp.status_code} {resp.text}")
            return False
        except Exception as e:
            logger.error(f"Telegram send error: {e}")
            return False

    def alert_trade_entry(self, ticker: str, option_type: str, strike: float,
                          tradingsymbol: str, entry_price: float, qty: int,
                          sl: float, target1: float, target2: float,
                          score: float, bias: str, delta: float,
                          trade_id: str, trading_mode: str,
                          expiry: str = "", lot_size: int = 0,
                          signals: list = None, spot_price: float = 0,
                          entry_time: str = ""):
        direction = "BULLISH" if option_type == "CE" else "BEARISH"
        risk_per_qty = round(entry_price - sl, 2)
        total_risk = round(risk_per_qty * qty, 2)
        rr_t1 = round((target1 - entry_price) / risk_per_qty, 1) if risk_per_qty > 0 else 0
        rr_t2 = round((target2 - entry_price) / risk_per_qty, 1) if risk_per_qty > 0 else 0
        lots = qty // lot_size if lot_size > 0 else 1
        signals_text = ", ".join(signals) if signals else "-"
        mode_tag = "PAPER " if trading_mode == "paper" else ""

        msg = (
            f"{'='*30}\n"
            f"<b>{mode_tag}NEW TRADE - {ticker}</b>\n"
            f"{'='*30}\n\n"
            f"Spot: <b>Rs {spot_price:,.2f}</b>\n"
            f"Direction: <b>{direction}</b>\n"
            f"Option: <b>{option_type} {strike}</b>\n"
            f"Expiry: <b>{expiry}</b>\n"
            f"Symbol: <code>{tradingsymbol}</code>\n"
            f"Timeframe: <b>Intraday (MIS)</b>\n\n"
            f"Entry: <b>Rs {entry_price}</b>\n"
            f"SL: <b>Rs {sl}</b> ({risk_per_qty} pts)\n"
            f"Target 1: <b>Rs {target1}</b> (R:R {rr_t1})\n"
            f"Target 2: <b>Rs {target2}</b> (R:R {rr_t2})\n\n"
            f"Qty: {qty} ({lots} lot{'s' if lots > 1 else ''})\n"
            f"Delta: {delta} | Risk: <b>Rs {total_risk:,.0f}</b>\n"
            f"Score: {score}/100 | Bias: {bias}\n\n"
            f"Signals: <i>{signals_text}</i>\n"
        )
        if entry_time:
            msg += f"Time: {entry_time}\n"
        msg += f"ID: <code>{trade_id}</code>"
        self._send(msg)

    def alert_trade_exit(self, ticker: str, option_type: str,
                         entry_price: float, exit_price: float,
                         qty: int, pnl: float, reason: str,
                         trade_id: str, trading_mode: str,
                         strike: float = 0, expiry: str = "",
                         sl: float = 0, target1: float = 0,
                         target2: float = 0, entry_time: str = "",
                         trailing_phase: str = "", spot_price: float = 0,
                         spot_price_exit: float = 0):
        pnl_sign = "+" if pnl >= 0 else ""
        pnl_label = "PROFIT" if pnl >= 0 else "LOSS"
        pct_move = round((exit_price - entry_price) / entry_price * 100, 1) if entry_price > 0 else 0
        mode_tag = "PAPER " if trading_mode == "paper" else ""

        # Calculate duration
        duration_text = ""
        exit_time_text = ""
        if entry_time:
            try:
                from datetime import datetime
                entry_dt = datetime.strptime(entry_time, "%Y-%m-%d %H:%M:%S")
                now = datetime.now()
                exit_time_text = now.strftime("%Y-%m-%d %H:%M:%S")
                diff = now - entry_dt
                mins = int(diff.total_seconds() // 60)
                hours = mins // 60
                remaining_mins = mins % 60
                if hours > 0:
                    duration_text = f"{hours}h {remaining_mins}m"
                else:
                    duration_text = f"{mins}m"
            except Exception:
                duration_text = "-"

        # R:R achieved
        risk_per_qty = entry_price - sl if sl > 0 else 0
        rr_achieved = round((exit_price - entry_price) / risk_per_qty, 1) if risk_per_qty > 0 else 0

        msg = (
            f"{'='*30}\n"
            f"<b>{mode_tag}EXIT - {ticker} {option_type} {strike}</b>\n"
            f"{'='*30}\n\n"
            f"Reason: <b>{reason}</b>\n"
            f"Expiry: {expiry}\n"
        )
        if spot_price > 0 or spot_price_exit > 0:
            msg += f"Spot: {spot_price:,.2f} -> {spot_price_exit:,.2f}\n"
        msg += (
            f"\nEntry: Rs {entry_price} at {entry_time}\n"
            f"Exit: <b>Rs {exit_price}</b>"
        )
        if exit_time_text:
            msg += f" at {exit_time_text}"
        msg += (
            f"\nMove: {pct_move:+.1f}%\n"
            f"SL was: Rs {sl} | T1: Rs {target1} | T2: Rs {target2}\n"
            f"R:R Achieved: <b>{rr_achieved:+.1f}R</b>\n"
        )
        if trailing_phase:
            msg += f"TSL Phase: <b>{trailing_phase}</b>\n"
        msg += (
            f"\nQty: {qty}\n"
            f"P&L: <b>{pnl_sign}Rs {pnl:,.2f} ({pnl_label})</b>\n"
        )
        if duration_text:
            msg += f"Duration: {duration_text}\n"
        msg += f"ID: <code>{trade_id}</code>"

        self._send(msg)

    def alert_trailing_sl_update(self, ticker: str, option_type: str,
                                 old_tsl: float, new_tsl: float,
                                 phase: str, trade_id: str):
        msg = (
            f"TSL UPDATE - {ticker} {option_type}\n"
            f"Phase: {phase}\n"
            f"SL: {old_tsl} -> <b>{new_tsl}</b>\n"
            f"ID: <code>{trade_id}</code>"
        )
        self._send(msg)

    def alert_square_off(self, positions_closed: int, total_pnl: float,
                         reason: str, trading_mode: str):
        pnl_emoji = "+" if total_pnl >= 0 else ""
        msg = (
            f"<b>SQUARE OFF</b>\n"
            f"{'PAPER ' if trading_mode == 'paper' else ''}"
            f"Reason: {reason}\n"
            f"Positions closed: {positions_closed}\n"
            f"Total P&L: <b>{pnl_emoji}Rs {total_pnl:,.2f}</b>"
        )
        self._send(msg)

    def alert_daily_summary(self, total_trades: int, winning: int,
                            losing: int, total_pnl: float,
                            trading_mode: str):
        win_rate = round(winning / total_trades * 100, 1) if total_trades > 0 else 0
        pnl_emoji = "+" if total_pnl >= 0 else ""
        msg = (
            f"<b>DAILY SUMMARY</b>\n"
            f"{'PAPER ' if trading_mode == 'paper' else ''}"
            f"Trades: {total_trades} | W: {winning} | L: {losing}\n"
            f"Win Rate: {win_rate}%\n"
            f"P&L: <b>{pnl_emoji}Rs {total_pnl:,.2f}</b>"
        )
        self._send(msg)

    def alert_daily_limit_hit(self, daily_pnl: float, limit: float,
                              trading_mode: str):
        msg = (
            f"<b>DAILY LOSS LIMIT HIT</b>\n"
            f"{'PAPER ' if trading_mode == 'paper' else ''}"
            f"Daily P&L: Rs {daily_pnl:,.2f}\n"
            f"Limit: Rs {limit:,.2f}\n"
            f"<b>Trading halted for the day.</b>"
        )
        self._send(msg)

    def send_custom(self, message: str):
        self._send(message)

    def test(self) -> dict:
        if not self.enabled:
            return {"success": False, "error": "Telegram not configured"}
        ok = self._send("Test message from Trend Screener Auto-Trading")
        return {"success": ok}


def get_telegram_alerts() -> TelegramAlerts:
    global _instance
    with _lock:
        if _instance is None:
            _instance = TelegramAlerts()
        return _instance

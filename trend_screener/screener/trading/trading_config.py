"""
Trading Configuration - all settings loaded from .env with safe defaults.
"""
import os
from datetime import time

from dotenv import load_dotenv

load_dotenv()

# --- Core Mode ---
TRADING_MODE = os.getenv("TRADING_MODE", "paper")  # "paper" or "live"
AUTO_TRADE_ENABLED = os.getenv("AUTO_TRADE_ENABLED", "false").lower() == "true"

# --- Capital & Risk ---
DEFAULT_CAPITAL = float(os.getenv("DEFAULT_CAPITAL", "1000000"))
MAX_RISK_PER_TRADE_PCT = float(os.getenv("MAX_RISK_PER_TRADE", "2.0"))
MAX_PORTFOLIO_RISK_PCT = float(os.getenv("MAX_PORTFOLIO_RISK", "10.0"))
MAX_CONCURRENT_POSITIONS = int(os.getenv("MAX_CONCURRENT_POSITIONS", "3"))
MAX_ORDERS_PER_DAY = int(os.getenv("MAX_ORDERS_PER_DAY", "10"))

# --- Entry Criteria ---
ENTRY_SCORE_THRESHOLD = int(os.getenv("ENTRY_SCORE_THRESHOLD", "70"))
MIN_STRONG_SIGNALS = int(os.getenv("MIN_STRONG_SIGNALS", "3"))

# --- Delta-Based Strike Selection ---
DELTA_MIN = float(os.getenv("DELTA_MIN", "0.40"))
DELTA_MAX = float(os.getenv("DELTA_MAX", "0.60"))
DELTA_TARGET = 0.50  # prefer closest to this
DEFAULT_IV = 0.20  # fallback annualised IV (20%)
RISK_FREE_RATE = 0.065  # India 10Y yield approx

# --- Stop Loss ---
SL_ATR_MULTIPLIER = float(os.getenv("SL_ATR_MULTIPLIER", "1.5"))
SL_PREMIUM_FLOOR_PCT = float(os.getenv("SL_PREMIUM_FLOOR_PCT", "50"))
SL_MAX_LOSS_PCT = float(os.getenv("SL_MAX_LOSS_PCT", "1.0"))  # Max premium loss %

# --- Trailing Stop Loss Phases ---
TSL_BREAKEVEN_TRIGGER_PCT = float(os.getenv("TSL_BREAKEVEN_TRIGGER_PCT", "5.0"))
TSL_TRAIL_T1_PCT = float(os.getenv("TSL_TRAIL_T1_PCT", "12.0"))
TSL_TRAIL_T2_PCT = float(os.getenv("TSL_TRAIL_T2_PCT", "8.0"))
TSL_TIGHT_PCT = float(os.getenv("TSL_TIGHT_PCT", "5.0"))
TSL_TIGHT_TRIGGER_PCT = float(os.getenv("TSL_TIGHT_TRIGGER_PCT", "50.0"))

# --- Targets (Risk-Reward Ratios) ---
TARGET1_RR = float(os.getenv("TARGET1_RR", "1.5"))
TARGET2_RR = float(os.getenv("TARGET2_RR", "2.5"))

# --- Time-Based Exits ---
SQUARE_OFF_HOUR = 15
SQUARE_OFF_MIN = 15
SQUARE_OFF_TIME = time(SQUARE_OFF_HOUR, SQUARE_OFF_MIN)

EXPIRY_SQUARE_OFF_HOUR = 14
EXPIRY_SQUARE_OFF_MIN = 30
EXPIRY_SQUARE_OFF_TIME = time(EXPIRY_SQUARE_OFF_HOUR, EXPIRY_SQUARE_OFF_MIN)

NO_NEW_ENTRY_HOUR = 14
NO_NEW_ENTRY_MIN = 30
NO_NEW_ENTRY_TIME = time(NO_NEW_ENTRY_HOUR, NO_NEW_ENTRY_MIN)

# --- Monitoring ---
MONITOR_INTERVAL_SEC = int(os.getenv("MONITOR_INTERVAL_SEC", "30"))

# --- Telegram ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

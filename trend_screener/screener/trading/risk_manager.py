"""
Risk Manager for Stock Options Trading.
Handles position sizing, daily P&L tracking, and trade gating.
"""
import logging
import threading
from dataclasses import dataclass, field, asdict
from datetime import datetime, date

from screener.trading.trading_config import (
    DEFAULT_CAPITAL, MAX_RISK_PER_TRADE_PCT, MAX_PORTFOLIO_RISK_PCT,
    MAX_CONCURRENT_POSITIONS, MAX_ORDERS_PER_DAY,
)

logger = logging.getLogger(__name__)


@dataclass
class TradeRecord:
    trade_id: str
    ticker: str
    tradingsymbol: str
    option_type: str  # CE / PE
    strike: float
    expiry: str
    entry_price: float
    entry_time: str
    quantity: int
    lot_size: int
    sl: float
    target1: float
    target2: float
    trailing_sl: float
    score: float
    bias: str
    signals: list = field(default_factory=list)
    delta: float = 0.50
    status: str = "OPEN"  # OPEN, CLOSED
    exit_price: float = 0.0
    exit_time: str = ""
    pnl: float = 0.0
    exit_reason: str = ""
    highest_price: float = 0.0
    trailing_phase: str = "INITIAL"
    t1_hit: bool = False
    instrument_token: str = ""

    def to_dict(self):
        return asdict(self)


class RiskManager:
    def __init__(self):
        self.capital = DEFAULT_CAPITAL
        self.max_risk_per_trade = self.capital * MAX_RISK_PER_TRADE_PCT / 100
        self.daily_loss_limit = -(self.capital * MAX_PORTFOLIO_RISK_PCT / 100)
        self.max_concurrent = MAX_CONCURRENT_POSITIONS
        self.max_orders_per_day = MAX_ORDERS_PER_DAY

        self._trades: dict[str, TradeRecord] = {}
        self._realised_pnl: float = 0.0
        self._unrealised_pnl: float = 0.0
        self._orders_today: int = 0
        self._trading_halted: bool = False
        self._today: date = date.today()
        self._lock = threading.Lock()

        logger.info(
            f"RiskManager: capital={self.capital:,.0f}, "
            f"risk/trade={self.max_risk_per_trade:,.0f}, "
            f"daily_limit={self.daily_loss_limit:,.0f}, "
            f"max_concurrent={self.max_concurrent}"
        )

    def _check_day_reset(self):
        today = date.today()
        if today != self._today:
            logger.info(f"New trading day: resetting risk manager ({self._today} -> {today})")
            self._today = today
            self._realised_pnl = 0.0
            self._unrealised_pnl = 0.0
            self._orders_today = 0
            self._trading_halted = False
            # Close stale open trades from previous day
            for tid, rec in list(self._trades.items()):
                if rec.status == "OPEN":
                    rec.status = "CLOSED"
                    rec.exit_reason = "DAY_RESET"
                    rec.exit_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def calculate_quantity(self, entry_price: float, stop_loss: float,
                           lot_size: int) -> int:
        """Position sizing: max lots such that risk <= max_risk_per_trade."""
        risk_per_unit = abs(entry_price - stop_loss)
        if risk_per_unit <= 0:
            return lot_size  # minimum 1 lot

        risk_per_lot = risk_per_unit * lot_size
        max_lots = int(self.max_risk_per_trade / risk_per_lot)
        lots = max(1, max_lots)
        return lots * lot_size

    def can_take_trade(self, risk_amount: float) -> dict:
        """Pre-trade validation. Returns {allowed: bool, reason: str}."""
        with self._lock:
            self._check_day_reset()

            if self._trading_halted:
                return {"allowed": False, "reason": "Trading halted (daily loss limit hit)"}

            open_count = sum(1 for t in self._trades.values() if t.status == "OPEN")
            if open_count >= self.max_concurrent:
                return {"allowed": False,
                        "reason": f"Max concurrent positions ({self.max_concurrent}) reached"}

            if self._orders_today >= self.max_orders_per_day:
                return {"allowed": False,
                        "reason": f"Max orders per day ({self.max_orders_per_day}) reached"}

            daily_pnl = self._realised_pnl + self._unrealised_pnl
            if daily_pnl <= self.daily_loss_limit:
                self._trading_halted = True
                return {"allowed": False, "reason": "Daily loss limit breached"}

            if risk_amount > self.max_risk_per_trade:
                return {"allowed": False,
                        "reason": f"Risk {risk_amount:,.0f} exceeds max {self.max_risk_per_trade:,.0f}"}

            return {"allowed": True, "reason": "OK"}

    def register_trade(self, trade: TradeRecord):
        with self._lock:
            self._trades[trade.trade_id] = trade
            self._orders_today += 1
            logger.info(f"Trade registered: {trade.trade_id} | {trade.ticker} "
                        f"{trade.option_type} @ {trade.entry_price}")

    def close_trade(self, trade_id: str, exit_price: float, reason: str) -> TradeRecord | None:
        with self._lock:
            trade = self._trades.get(trade_id)
            if not trade or trade.status != "OPEN":
                return None

            trade.exit_price = exit_price
            trade.exit_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            trade.pnl = round((exit_price - trade.entry_price) * trade.quantity, 2)
            trade.exit_reason = reason
            trade.status = "CLOSED"

            self._realised_pnl += trade.pnl
            self._orders_today += 1

            # Check daily loss limit after closing
            daily_pnl = self._realised_pnl + self._unrealised_pnl
            if daily_pnl <= self.daily_loss_limit:
                self._trading_halted = True
                logger.warning(f"DAILY LOSS LIMIT HIT: {daily_pnl:,.2f}")

            logger.info(f"Trade closed: {trade_id} | PnL: {trade.pnl:,.2f} | Reason: {reason}")
            return trade

    def update_trade_field(self, trade_id: str, **kwargs):
        """Update specific fields on a trade record."""
        with self._lock:
            trade = self._trades.get(trade_id)
            if trade:
                for k, v in kwargs.items():
                    if hasattr(trade, k):
                        setattr(trade, k, v)

    def update_unrealised_pnl(self, position_pnls: dict[str, float]):
        """Update unrealised P&L from current option prices."""
        with self._lock:
            self._unrealised_pnl = sum(position_pnls.values())

    @property
    def trading_halted(self) -> bool:
        with self._lock:
            self._check_day_reset()
            return self._trading_halted

    def get_open_trades(self) -> list[TradeRecord]:
        with self._lock:
            return [t for t in self._trades.values() if t.status == "OPEN"]

    def get_status(self) -> dict:
        with self._lock:
            self._check_day_reset()
            open_trades = [t for t in self._trades.values() if t.status == "OPEN"]
            closed_trades = [t for t in self._trades.values() if t.status == "CLOSED"]
            winning = [t for t in closed_trades if t.pnl > 0]
            losing = [t for t in closed_trades if t.pnl <= 0]

            return {
                "capital": self.capital,
                "daily_pnl": round(self._realised_pnl + self._unrealised_pnl, 2),
                "realised_pnl": round(self._realised_pnl, 2),
                "unrealised_pnl": round(self._unrealised_pnl, 2),
                "daily_loss_limit": self.daily_loss_limit,
                "trading_halted": self._trading_halted,
                "open_positions": len(open_trades),
                "max_concurrent": self.max_concurrent,
                "orders_today": self._orders_today,
                "max_orders_day": self.max_orders_per_day,
                "trades_today": len(closed_trades),
                "winning": len(winning),
                "losing": len(losing),
                "win_rate": round(len(winning) / len(closed_trades) * 100, 1) if closed_trades else 0,
            }

    def get_all_trades(self) -> list[dict]:
        with self._lock:
            return [t.to_dict() for t in self._trades.values()]

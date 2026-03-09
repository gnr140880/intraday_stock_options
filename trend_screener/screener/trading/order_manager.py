"""
Order Manager - Places and manages orders via Kite Connect.
Supports paper mode (default) and live mode.
Handles position persistence to survive server restarts.
"""
import json
import logging
import threading
from dataclasses import dataclass, field, asdict
from datetime import datetime, date
from pathlib import Path

from screener.trading.trading_config import TRADING_MODE

logger = logging.getLogger(__name__)

PERSISTENCE_FILE = Path(__file__).parent.parent.parent / "positions_state.json"


@dataclass
class ManagedPosition:
    trade_id: str
    ticker: str
    tradingsymbol: str
    option_type: str  # CE / PE
    strike: float
    expiry: str
    entry_price: float
    quantity: int
    lot_size: int
    sl: float
    target1: float
    target2: float
    trailing_sl: float
    highest_price: float
    trailing_phase: str = "INITIAL"
    t1_hit: bool = False
    delta: float = 0.50
    score: float = 0.0
    bias: str = ""
    spot_price: float = 0.0
    signals: list = field(default_factory=list)
    status: str = "ACTIVE"  # ACTIVE / CLOSED
    created_at: str = ""
    entry_order_id: str = ""
    sl_order_id: str = ""
    exit_order_id: str = ""
    exit_price: float = 0.0
    exit_reason: str = ""
    pnl: float = 0.0
    instrument_token: str = ""

    def to_dict(self):
        return asdict(self)


class OrderManager:
    def __init__(self, trading_mode: str = None):
        self.trading_mode = trading_mode or TRADING_MODE
        self.positions: dict[str, ManagedPosition] = {}
        self._lock = threading.Lock()
        self._load_state()
        logger.info(f"OrderManager initialised in {self.trading_mode.upper()} mode "
                    f"| {len(self.get_active_positions())} active positions restored")

    def enter_trade(self, kite_provider, ticker: str, tradingsymbol: str,
                    option_type: str, strike: float, expiry: str,
                    quantity: int, lot_size: int, sl: float,
                    target1: float, target2: float, delta: float,
                    score: float, bias: str, signals: list,
                    entry_ltp: float, spot_price: float = 0.0,
                    instrument_token: str = "") -> ManagedPosition | None:
        """
        Place entry order and create a managed position.
        Paper mode: simulate fill at entry_ltp.
        Live mode: place MARKET BUY on NFO, then SL-M SELL.
        """
        trade_id = f"ST_{datetime.now().strftime('%H%M%S')}_{ticker[:6]}"

        if self.trading_mode == "paper":
            entry_order_id = f"PAPER_ENTRY_{datetime.now().strftime('%H%M%S%f')}"
            fill_price = entry_ltp
            logger.info(f"[PAPER] Entry order for {tradingsymbol}: {fill_price} x {quantity}")
        else:
            # Live mode: place market buy order
            try:
                result = kite_provider.place_order(
                    tradingsymbol=tradingsymbol,
                    exchange="NFO",
                    transaction_type="BUY",
                    quantity=quantity,
                    order_type="MARKET",
                    product="MIS",
                    tag="AutoEntry",
                )
                if not result or not result.get("order_id"):
                    logger.error(f"Entry order failed for {tradingsymbol}: {result}")
                    return None
                entry_order_id = result["order_id"]
                fill_price = entry_ltp  # approximate; real fill may differ
                logger.info(f"[LIVE] Entry order placed: {entry_order_id} for {tradingsymbol}")
            except Exception as e:
                logger.error(f"Entry order exception for {tradingsymbol}: {e}")
                return None

        # Place SL order
        sl_order_id = ""
        if self.trading_mode == "paper":
            sl_order_id = f"PAPER_SL_{datetime.now().strftime('%H%M%S%f')}"
        else:
            try:
                sl_result = kite_provider.place_sl_order(
                    tradingsymbol=tradingsymbol,
                    exchange="NFO",
                    transaction_type="SELL",
                    quantity=quantity,
                    trigger_price=sl,
                    product="MIS",
                    tag="AutoSL",
                )
                if sl_result and sl_result.get("order_id"):
                    sl_order_id = sl_result["order_id"]
                else:
                    logger.warning(f"SL order failed for {tradingsymbol}: {sl_result}")
            except Exception as e:
                logger.warning(f"SL order exception: {e}")

        pos = ManagedPosition(
            trade_id=trade_id,
            ticker=ticker,
            tradingsymbol=tradingsymbol,
            option_type=option_type,
            strike=strike,
            expiry=expiry,
            entry_price=round(fill_price, 2),
            quantity=quantity,
            lot_size=lot_size,
            sl=round(sl, 2),
            target1=round(target1, 2),
            target2=round(target2, 2),
            trailing_sl=round(sl, 2),
            highest_price=round(fill_price, 2),
            delta=delta,
            score=score,
            bias=bias,
            spot_price=spot_price,
            signals=signals,
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            entry_order_id=entry_order_id,
            sl_order_id=sl_order_id,
            instrument_token=str(instrument_token),
        )

        with self._lock:
            self.positions[trade_id] = pos
        self._save_state()
        return pos

    def exit_trade(self, kite_provider, trade_id: str, reason: str,
                   exit_ltp: float) -> ManagedPosition | None:
        """Exit a position fully."""
        with self._lock:
            pos = self.positions.get(trade_id)
            if not pos or pos.status != "ACTIVE":
                return None

        if self.trading_mode == "paper":
            exit_order_id = f"PAPER_EXIT_{datetime.now().strftime('%H%M%S%f')}"
            fill_price = exit_ltp
            logger.info(f"[PAPER] Exit order for {pos.tradingsymbol}: {fill_price} x {pos.quantity}")
        else:
            # Cancel existing SL order first
            if pos.sl_order_id:
                try:
                    kite_provider.cancel_order(pos.sl_order_id)
                except Exception as e:
                    logger.warning(f"Failed to cancel SL order {pos.sl_order_id}: {e}")

            # Place market sell
            try:
                result = kite_provider.place_order(
                    tradingsymbol=pos.tradingsymbol,
                    exchange="NFO",
                    transaction_type="SELL",
                    quantity=pos.quantity,
                    order_type="MARKET",
                    product="MIS",
                    tag="AutoExit",
                )
                if not result or not result.get("order_id"):
                    logger.error(f"Exit order failed for {pos.tradingsymbol}: {result}")
                    return None
                exit_order_id = result["order_id"]
                fill_price = exit_ltp
                logger.info(f"[LIVE] Exit order placed: {exit_order_id}")
            except Exception as e:
                logger.error(f"Exit order exception: {e}")
                return None

        with self._lock:
            pos.exit_order_id = exit_order_id
            pos.exit_price = round(fill_price, 2)
            pos.exit_reason = reason
            pos.pnl = round((fill_price - pos.entry_price) * pos.quantity, 2)
            pos.status = "CLOSED"

        self._save_state()
        return pos

    def update_sl_order(self, kite_provider, trade_id: str,
                        new_trigger: float) -> bool:
        """Update the SL-M order trigger price on broker."""
        with self._lock:
            pos = self.positions.get(trade_id)
            if not pos or pos.status != "ACTIVE":
                return False

        if self.trading_mode == "paper":
            with self._lock:
                pos.sl_order_id = f"PAPER_SL_{datetime.now().strftime('%H%M%S%f')}"
            return True

        if not pos.sl_order_id:
            return False

        try:
            # Cancel old, place new (more reliable than modify for SL-M orders)
            kite_provider.cancel_order(pos.sl_order_id)
            result = kite_provider.place_sl_order(
                tradingsymbol=pos.tradingsymbol,
                exchange="NFO",
                transaction_type="SELL",
                quantity=pos.quantity,
                trigger_price=new_trigger,
                product="MIS",
                tag="AutoTSL",
            )
            if result and result.get("order_id"):
                with self._lock:
                    pos.sl_order_id = result["order_id"]
                return True
        except Exception as e:
            logger.error(f"TSL order update failed for {trade_id}: {e}")

        return False

    def update_position_fields(self, trade_id: str, **kwargs):
        """Update tracking fields on a position (TSL, watermark, phase, etc.)."""
        with self._lock:
            pos = self.positions.get(trade_id)
            if pos:
                for k, v in kwargs.items():
                    if hasattr(pos, k):
                        setattr(pos, k, v)
        self._save_state()

    def get_active_positions(self) -> list[dict]:
        with self._lock:
            return [p.to_dict() for p in self.positions.values() if p.status == "ACTIVE"]

    def get_all_positions(self) -> list[dict]:
        with self._lock:
            return [p.to_dict() for p in self.positions.values()]

    def get_active_position_objects(self) -> list[ManagedPosition]:
        with self._lock:
            return [p for p in self.positions.values() if p.status == "ACTIVE"]

    def _save_state(self):
        try:
            with self._lock:
                data = {
                    "saved_at": datetime.now().isoformat(),
                    "trading_mode": self.trading_mode,
                    "positions": {tid: p.to_dict() for tid, p in self.positions.items()},
                }
            PERSISTENCE_FILE.write_text(json.dumps(data, indent=2, default=str))
        except Exception as e:
            logger.error(f"Failed to save position state: {e}")

    def _load_state(self):
        if not PERSISTENCE_FILE.exists():
            return
        try:
            data = json.loads(PERSISTENCE_FILE.read_text())
            saved_at = data.get("saved_at", "")
            # Only restore same-day positions
            if saved_at:
                saved_date = saved_at[:10]
                today = date.today().isoformat()
                if saved_date != today:
                    logger.info(f"Discarding stale positions from {saved_date}")
                    return

            for tid, pdata in data.get("positions", {}).items():
                # Only restore ACTIVE positions
                if pdata.get("status") == "ACTIVE":
                    self.positions[tid] = ManagedPosition(**{
                        k: v for k, v in pdata.items()
                        if k in ManagedPosition.__dataclass_fields__
                    })
            logger.info(f"Restored {len(self.positions)} positions from state file")
        except Exception as e:
            logger.error(f"Failed to load position state: {e}")

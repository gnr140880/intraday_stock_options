"""
Stock Options Trade Engine - Central Orchestrator.

Consumes screener signals, selects option strikes via delta-based selection,
places trades, and monitors positions with ATR-based SL + phase-based trailing SL.
"""
import math
import logging
import threading
from datetime import datetime, date, time

from screener.trading.trading_config import (
    TRADING_MODE, AUTO_TRADE_ENABLED,
    ENTRY_SCORE_THRESHOLD, MIN_STRONG_SIGNALS,
    DELTA_MIN, DELTA_MAX, DELTA_TARGET, DEFAULT_IV, RISK_FREE_RATE,
    SL_ATR_MULTIPLIER,
    SQUARE_OFF_TIME, EXPIRY_SQUARE_OFF_TIME, NO_NEW_ENTRY_TIME,
    MONITOR_INTERVAL_SEC, MAX_CONCURRENT_POSITIONS,
)
from screener.trading.risk_manager import RiskManager, TradeRecord
from screener.trading.order_manager import OrderManager
from screener.trading.sl_manager import compute_initial_sl_and_targets, TrailingSLManager
from screener.trading.telegram_alerts import get_telegram_alerts

logger = logging.getLogger(__name__)

_engine_instance = None
_engine_lock = threading.Lock()


class StockTradeEngine:
    def __init__(self):
        self.trading_mode = TRADING_MODE
        self.auto_trade_enabled = AUTO_TRADE_ENABLED
        self.risk_mgr = RiskManager()
        self.order_mgr = OrderManager(self.trading_mode)
        self.tsl_mgr = TrailingSLManager()
        self.telegram = get_telegram_alerts()

        self._today: date | None = None
        self._traded_tickers: set = set()
        self._last_scan_results: list = []
        self._monitor_lock = threading.Lock()

        self._init_day()
        logger.info(f"StockTradeEngine initialised | mode={self.trading_mode} "
                    f"| auto_trade={self.auto_trade_enabled}")

    def _init_day(self):
        today = date.today()
        if self._today != today:
            self._today = today
            self._traded_tickers.clear()
            logger.info(f"Trade engine: new day initialised ({today})")

    # ------------------------------------------------------------------ #
    #  Signal Evaluation (called after each screener scan)
    # ------------------------------------------------------------------ #

    def evaluate_signals(self, screener_stocks: list):
        """
        Evaluate screener output and enter trades for top candidates.
        Called from background_fetch_all() after fetch_all_stocks().
        """
        if not self.auto_trade_enabled:
            return

        self._init_day()
        self._last_scan_results = screener_stocks

        now = datetime.now().time()

        # No new entries after cutoff
        if now >= NO_NEW_ENTRY_TIME:
            return

        # Don't enter if market not open (basic check)
        if now < time(9, 16) or now > time(15, 29):
            return

        if self.risk_mgr.trading_halted:
            return

        # Filter candidates
        candidates = []
        for stock in screener_stocks:
            ticker = stock.get("ticker", "")
            score = stock.get("score", 0)
            bias = stock.get("bias", "NEUTRAL")
            signals = stock.get("signals", [])

            if ticker in self._traded_tickers:
                continue
            if score < ENTRY_SCORE_THRESHOLD:
                continue
            if bias == "NEUTRAL":
                continue

            # Count directional signals
            if bias == "BULLISH":
                strong = sum(1 for s in signals if s.get("type") == "bullish")
            else:
                strong = sum(1 for s in signals if s.get("type") == "bearish")

            if strong < MIN_STRONG_SIGNALS:
                continue

            candidates.append(stock)

        # Sort by score descending
        candidates.sort(key=lambda x: x.get("score", 0), reverse=True)

        # Enter trades for top candidates
        open_count = len(self.order_mgr.get_active_positions())
        slots = MAX_CONCURRENT_POSITIONS - open_count

        for stock in candidates[:slots]:
            try:
                self._enter_trade_for_stock(stock)
            except Exception as e:
                logger.error(f"Error entering trade for {stock.get('ticker')}: {e}")

    def _enter_trade_for_stock(self, stock: dict):
        """Attempt to enter an option trade for a screener stock."""
        from screener.kite_data import get_kite_provider

        ticker = stock["ticker"]
        bias = stock["bias"]
        score = stock["score"]
        signals = stock.get("signals", [])
        price = stock.get("price", 0)
        atr_raw = stock.get("atr_raw")

        if not price or not atr_raw:
            logger.warning(f"Skipping {ticker}: missing price or ATR data")
            return

        kite = get_kite_provider()
        if not kite or not kite.is_initialized:
            logger.warning("Kite not available for trading")
            return

        direction = "BULLISH" if bias == "BULLISH" else "BEARISH"
        option_type = "CE" if direction == "BULLISH" else "PE"

        # Select option strike
        strike_info = self._select_option_strike(kite, ticker, price, option_type)
        if not strike_info:
            logger.warning(f"No suitable strike found for {ticker} {option_type}")
            return

        tradingsymbol = strike_info["tradingsymbol"]
        instrument_token = str(strike_info.get("instrument_token", ""))
        strike = strike_info["strike"]
        expiry = strike_info["expiry"]
        lot_size = strike_info["lot_size"]
        entry_ltp = strike_info["ltp"]
        delta = strike_info["delta"]

        if entry_ltp <= 0:
            logger.warning(f"Invalid LTP for {tradingsymbol}: {entry_ltp}")
            return

        # Compute SL and targets
        sl_data = compute_initial_sl_and_targets(
            spot_price=price,
            entry_premium=entry_ltp,
            atr_value=atr_raw,
            delta=delta,
            direction=direction,
        )
        sl = sl_data["sl"]
        target1 = sl_data["target1"]
        target2 = sl_data["target2"]
        risk_points = sl_data["risk_points"]

        # Position sizing
        quantity = self.risk_mgr.calculate_quantity(entry_ltp, sl, lot_size)
        risk_amount = risk_points * quantity

        # Pre-trade risk check
        check = self.risk_mgr.can_take_trade(risk_amount)
        if not check["allowed"]:
            logger.info(f"Trade rejected for {ticker}: {check['reason']}")
            return

        # Place the trade
        pos = self.order_mgr.enter_trade(
            kite_provider=kite,
            ticker=ticker,
            tradingsymbol=tradingsymbol,
            option_type=option_type,
            strike=strike,
            expiry=expiry,
            quantity=quantity,
            lot_size=lot_size,
            sl=sl,
            target1=target1,
            target2=target2,
            delta=delta,
            score=score,
            bias=bias,
            signals=[s.get("name", "") for s in signals],
            entry_ltp=entry_ltp,
            spot_price=price,
            instrument_token=instrument_token,
        )

        if not pos:
            return

        # Register with risk manager
        trade_rec = TradeRecord(
            trade_id=pos.trade_id,
            ticker=ticker,
            tradingsymbol=tradingsymbol,
            option_type=option_type,
            strike=strike,
            expiry=expiry,
            entry_price=pos.entry_price,
            entry_time=pos.created_at,
            quantity=quantity,
            lot_size=lot_size,
            sl=sl,
            target1=target1,
            target2=target2,
            trailing_sl=sl,
            score=score,
            bias=bias,
            signals=[s.get("name", "") for s in signals],
            delta=delta,
            instrument_token=instrument_token,
        )
        self.risk_mgr.register_trade(trade_rec)

        self._traded_tickers.add(ticker)

        # Telegram alert
        self.telegram.alert_trade_entry(
            ticker=ticker, option_type=option_type, strike=strike,
            tradingsymbol=tradingsymbol, entry_price=pos.entry_price,
            qty=quantity, sl=sl, target1=target1, target2=target2,
            score=score, bias=bias, delta=delta,
            trade_id=pos.trade_id, trading_mode=self.trading_mode,
            expiry=expiry, lot_size=lot_size,
            signals=[s.get("name", "") for s in signals],
            spot_price=price, entry_time=pos.created_at,
        )

        logger.info(f"TRADE ENTERED: {pos.trade_id} | {ticker} {option_type} "
                    f"@ {pos.entry_price} x {quantity} | SL: {sl} | T1: {target1} | T2: {target2}")

    # ------------------------------------------------------------------ #
    #  Strike Selection
    # ------------------------------------------------------------------ #

    def _select_option_strike(self, kite, ticker: str, spot_price: float,
                              option_type: str) -> dict | None:
        """
        Select the best option strike for a stock based on delta.
        1. Get NFO option instruments for ticker
        2. Find nearest expiry
        3. Get strikes around ATM
        4. Estimate delta, pick closest to 0.50 in [0.40, 0.60]
        """
        instruments = kite.get_nfo_option_instruments(ticker)
        if not instruments:
            return None

        # Filter by option type
        filtered = [i for i in instruments if i.get("instrument_type") == option_type]
        if not filtered:
            return None

        # Find nearest expiry (>= today)
        today = date.today()
        expiries = sorted(set(
            i["expiry"] for i in filtered
            if i["expiry"] >= today
        ))
        if not expiries:
            return None

        nearest_expiry = expiries[0]
        expiry_instruments = [i for i in filtered if i["expiry"] == nearest_expiry]

        if not expiry_instruments:
            return None

        # Find ATM and nearby strikes
        strikes = sorted(set(i["strike"] for i in expiry_instruments))
        if not strikes:
            return None

        # Find ATM strike (closest to spot)
        atm_strike = min(strikes, key=lambda s: abs(s - spot_price))
        atm_idx = strikes.index(atm_strike)

        # Get ATM +/- 3 strikes
        start = max(0, atm_idx - 3)
        end = min(len(strikes), atm_idx + 4)
        nearby_strikes = strikes[start:end]

        # Get instruments for these strikes
        candidates = [i for i in expiry_instruments if i["strike"] in nearby_strikes]

        # Build NFO symbols for LTP fetch
        nfo_symbols = [f"NFO:{c['tradingsymbol']}" for c in candidates]
        ltp_data = kite.get_option_ltp(nfo_symbols)

        # Days to expiry
        dte = (nearest_expiry - today).days
        dte = max(dte, 1)  # at least 1 day

        best = None
        best_delta_dist = float("inf")

        for inst in candidates:
            sym_key = f"NFO:{inst['tradingsymbol']}"
            ltp_info = ltp_data.get(sym_key, {})
            ltp = ltp_info.get("last_price", 0) if isinstance(ltp_info, dict) else 0

            if ltp <= 0:
                continue

            # Estimate IV from premium (simplified)
            iv = self._estimate_iv_from_premium(spot_price, inst["strike"],
                                                dte, ltp, option_type)

            delta = self._estimate_delta(spot_price, inst["strike"],
                                         dte, iv, option_type)
            abs_delta = abs(delta)

            if DELTA_MIN <= abs_delta <= DELTA_MAX:
                dist = abs(abs_delta - DELTA_TARGET)
                if dist < best_delta_dist:
                    best_delta_dist = dist
                    best = {
                        "tradingsymbol": inst["tradingsymbol"],
                        "instrument_token": inst["instrument_token"],
                        "strike": inst["strike"],
                        "expiry": nearest_expiry.isoformat() if hasattr(nearest_expiry, "isoformat") else str(nearest_expiry),
                        "lot_size": inst.get("lot_size", 1),
                        "ltp": ltp,
                        "delta": round(abs_delta, 4),
                        "iv": round(iv, 4),
                        "dte": dte,
                        "option_type": option_type,
                    }

        if not best:
            # Fallback: pick ATM strike
            for inst in candidates:
                if inst["strike"] == atm_strike:
                    sym_key = f"NFO:{inst['tradingsymbol']}"
                    ltp_info = ltp_data.get(sym_key, {})
                    ltp = ltp_info.get("last_price", 0) if isinstance(ltp_info, dict) else 0
                    if ltp > 0:
                        best = {
                            "tradingsymbol": inst["tradingsymbol"],
                            "instrument_token": inst["instrument_token"],
                            "strike": inst["strike"],
                            "expiry": nearest_expiry.isoformat() if hasattr(nearest_expiry, "isoformat") else str(nearest_expiry),
                            "lot_size": inst.get("lot_size", 1),
                            "ltp": ltp,
                            "delta": 0.50,  # assume ATM
                            "iv": DEFAULT_IV,
                            "dte": dte,
                            "option_type": option_type,
                        }
                        break

        return best

    # ------------------------------------------------------------------ #
    #  Black-Scholes Delta Estimation
    # ------------------------------------------------------------------ #

    @staticmethod
    def _estimate_delta(spot: float, strike: float, dte_days: int,
                        iv: float, option_type: str) -> float:
        """Black-Scholes delta estimation."""
        try:
            from scipy.stats import norm
        except ImportError:
            # Fallback if scipy not installed - use rough approximation
            moneyness = spot / strike if strike > 0 else 1.0
            if option_type == "CE":
                return min(0.95, max(0.05, 0.5 + (moneyness - 1.0) * 5))
            else:
                return min(-0.05, max(-0.95, -0.5 + (moneyness - 1.0) * 5))

        if dte_days <= 0 or iv <= 0 or spot <= 0 or strike <= 0:
            if option_type == "CE":
                return 1.0 if spot > strike else 0.0
            else:
                return -1.0 if spot < strike else 0.0

        T = dte_days / 365
        r = RISK_FREE_RATE

        try:
            d1 = (math.log(spot / strike) + (r + iv ** 2 / 2) * T) / (iv * math.sqrt(T))
            if option_type == "CE":
                return round(norm.cdf(d1), 4)
            else:
                return round(norm.cdf(d1) - 1, 4)
        except (ValueError, ZeroDivisionError):
            return 0.50 if option_type == "CE" else -0.50

    @staticmethod
    def _estimate_iv_from_premium(spot: float, strike: float,
                                  dte_days: int, premium: float,
                                  option_type: str) -> float:
        """
        Rough IV estimate using bisection on Black-Scholes price.
        Falls back to DEFAULT_IV if estimation fails.
        """
        try:
            from scipy.stats import norm
        except ImportError:
            return DEFAULT_IV

        if dte_days <= 0 or premium <= 0 or spot <= 0 or strike <= 0:
            return DEFAULT_IV

        T = dte_days / 365
        r = RISK_FREE_RATE

        def bs_price(sigma):
            try:
                d1 = (math.log(spot / strike) + (r + sigma ** 2 / 2) * T) / (sigma * math.sqrt(T))
                d2 = d1 - sigma * math.sqrt(T)
                if option_type == "CE":
                    return spot * norm.cdf(d1) - strike * math.exp(-r * T) * norm.cdf(d2)
                else:
                    return strike * math.exp(-r * T) * norm.cdf(-d2) - spot * norm.cdf(-d1)
            except (ValueError, ZeroDivisionError):
                return 0

        # Bisection method
        low, high = 0.01, 3.0
        for _ in range(50):
            mid = (low + high) / 2
            p = bs_price(mid)
            if abs(p - premium) < 0.01:
                return mid
            if p < premium:
                low = mid
            else:
                high = mid

        return (low + high) / 2

    # ------------------------------------------------------------------ #
    #  Position Monitoring (called every 30 seconds)
    # ------------------------------------------------------------------ #

    def monitor_positions(self):
        """
        Monitor all open positions: check exits, update trailing SL.
        Called by the APScheduler every MONITOR_INTERVAL_SEC seconds.
        """
        if not self._monitor_lock.acquire(blocking=False):
            return  # skip if previous cycle still running
        try:
            self._do_monitor()
        except Exception as e:
            logger.error(f"Monitor cycle error: {e}", exc_info=True)
        finally:
            self._monitor_lock.release()

    def _do_monitor(self):
        from screener.kite_data import get_kite_provider

        self._init_day()
        active = self.order_mgr.get_active_position_objects()
        if not active:
            return

        kite = get_kite_provider()
        if not kite or not kite.is_initialized:
            return

        now = datetime.now()
        now_time = now.time()

        # Check time-based square-off
        is_squareoff_time = now_time >= SQUARE_OFF_TIME

        unrealised = {}

        for pos in active:
            try:
                # Check expiry day early exit
                if pos.expiry:
                    try:
                        expiry_date = date.fromisoformat(pos.expiry) if isinstance(pos.expiry, str) else pos.expiry
                        if expiry_date == date.today() and now_time >= EXPIRY_SQUARE_OFF_TIME:
                            is_squareoff_time = True
                    except (ValueError, TypeError):
                        pass

                # Get current LTP
                sym_key = f"NFO:{pos.tradingsymbol}"
                ltp_data = kite.get_option_ltp([sym_key])
                ltp_info = ltp_data.get(sym_key, {})
                current_ltp = ltp_info.get("last_price", 0) if isinstance(ltp_info, dict) else 0

                if current_ltp <= 0:
                    continue

                pnl = (current_ltp - pos.entry_price) * pos.quantity
                unrealised[pos.trade_id] = pnl

                # --- Exit Checks (priority order) ---

                # 1. Time-based square-off
                if is_squareoff_time:
                    self._exit_position(kite, pos, current_ltp, "TIME_EXIT")
                    continue

                # 2. Fixed SL hit
                if current_ltp <= pos.sl:
                    self._exit_position(kite, pos, current_ltp, "SL_HIT")
                    continue

                # 3. Trailing SL hit (when TSL > initial SL)
                if pos.trailing_sl > pos.sl and current_ltp <= pos.trailing_sl:
                    self._exit_position(kite, pos, current_ltp, "TRAILING_SL_HIT")
                    continue

                # 4. Target T2 hit - full exit
                if current_ltp >= pos.target2:
                    self._exit_position(kite, pos, current_ltp, "TARGET2_HIT")
                    continue

                # 5. Signal reversal check
                if self._check_signal_reversal(pos):
                    self._exit_position(kite, pos, current_ltp, "SIGNAL_REVERSAL")
                    continue

                # 6. Target T1 hit - update TSL to breakeven, mark t1
                if not pos.t1_hit and current_ltp >= pos.target1:
                    pos.t1_hit = True
                    self.order_mgr.update_position_fields(pos.trade_id, t1_hit=True)
                    logger.info(f"T1 hit for {pos.trade_id}: {current_ltp} >= {pos.target1}")

                # --- Trailing SL Update ---
                new_tsl, new_phase, new_highest, was_updated = self.tsl_mgr.compute_trailing_sl(
                    entry_price=pos.entry_price,
                    current_ltp=current_ltp,
                    current_tsl=pos.trailing_sl,
                    highest_price=pos.highest_price,
                    trailing_phase=pos.trailing_phase,
                    t1_hit=pos.t1_hit,
                    target1=pos.target1,
                    target2=pos.target2,
                )

                if was_updated or new_phase != pos.trailing_phase or new_highest != pos.highest_price:
                    old_tsl = pos.trailing_sl
                    self.order_mgr.update_position_fields(
                        pos.trade_id,
                        trailing_sl=new_tsl,
                        trailing_phase=new_phase,
                        highest_price=new_highest,
                    )
                    # Update risk manager too
                    self.risk_mgr.update_trade_field(
                        pos.trade_id,
                        trailing_sl=new_tsl,
                        trailing_phase=new_phase,
                        highest_price=new_highest,
                        t1_hit=pos.t1_hit,
                    )

                    if was_updated:
                        # Update SL order on broker
                        self.order_mgr.update_sl_order(kite, pos.trade_id, new_tsl)
                        self.telegram.alert_trailing_sl_update(
                            ticker=pos.ticker, option_type=pos.option_type,
                            old_tsl=old_tsl, new_tsl=new_tsl,
                            phase=new_phase, trade_id=pos.trade_id,
                        )
                        logger.info(f"TSL updated: {pos.trade_id} | {old_tsl} -> {new_tsl} | Phase: {new_phase}")

            except Exception as e:
                logger.error(f"Error monitoring position {pos.trade_id}: {e}", exc_info=True)

        # Update unrealised P&L
        self.risk_mgr.update_unrealised_pnl(unrealised)

        # Check daily loss limit after update
        if self.risk_mgr.trading_halted:
            # Square off all remaining positions
            status = self.risk_mgr.get_status()
            self.telegram.alert_daily_limit_hit(
                daily_pnl=status["daily_pnl"],
                limit=status["daily_loss_limit"],
                trading_mode=self.trading_mode,
            )
            self.square_off_all(reason="DAILY_LOSS_LIMIT")

    def _exit_position(self, kite, pos, exit_ltp: float, reason: str):
        """Exit a position and send alerts."""
        # Capture trailing phase before exit closes the position
        trailing_phase = pos.trailing_phase

        # Get current spot price from last scan results
        spot_price = 0.0
        for stock in self._last_scan_results:
            if stock.get("ticker") == pos.ticker:
                spot_price = stock.get("price", 0)
                break

        result = self.order_mgr.exit_trade(kite, pos.trade_id, reason, exit_ltp)
        if result:
            trade = self.risk_mgr.close_trade(pos.trade_id, result.exit_price, reason)
            self.telegram.alert_trade_exit(
                ticker=pos.ticker, option_type=pos.option_type,
                entry_price=pos.entry_price, exit_price=result.exit_price,
                qty=pos.quantity, pnl=result.pnl, reason=reason,
                trade_id=pos.trade_id, trading_mode=self.trading_mode,
                strike=pos.strike, expiry=pos.expiry,
                sl=pos.sl, target1=pos.target1, target2=pos.target2,
                entry_time=pos.created_at, trailing_phase=trailing_phase,
                spot_price=pos.spot_price, spot_price_exit=spot_price,
            )
            logger.info(f"POSITION EXITED: {pos.trade_id} | Reason: {reason} | PnL: {result.pnl:,.2f}")

    def _check_signal_reversal(self, pos) -> bool:
        """Check if the screener bias for this ticker has reversed."""
        for stock in self._last_scan_results:
            if stock.get("ticker") == pos.ticker:
                current_bias = stock.get("bias", "NEUTRAL")
                if pos.option_type == "CE" and current_bias == "BEARISH":
                    return True
                if pos.option_type == "PE" and current_bias == "BULLISH":
                    return True
                break
        return False

    # ------------------------------------------------------------------ #
    #  Square Off All
    # ------------------------------------------------------------------ #

    def square_off_all(self, reason: str = "MANUAL_SQUAREOFF"):
        """Emergency square-off of all open positions."""
        from screener.kite_data import get_kite_provider

        kite = get_kite_provider()
        active = self.order_mgr.get_active_position_objects()
        total_pnl = 0.0
        count = 0

        for pos in active:
            try:
                # Get current LTP
                if kite and kite.is_initialized:
                    sym_key = f"NFO:{pos.tradingsymbol}"
                    ltp_data = kite.get_option_ltp([sym_key])
                    ltp_info = ltp_data.get(sym_key, {})
                    current_ltp = ltp_info.get("last_price", 0) if isinstance(ltp_info, dict) else 0
                else:
                    current_ltp = pos.entry_price * 0.95  # conservative estimate

                if current_ltp <= 0:
                    current_ltp = pos.entry_price * 0.95

                self._exit_position(kite, pos, current_ltp, reason)
                total_pnl += (current_ltp - pos.entry_price) * pos.quantity
                count += 1
            except Exception as e:
                logger.error(f"Square-off error for {pos.trade_id}: {e}")

        if count > 0:
            self.telegram.alert_square_off(
                positions_closed=count, total_pnl=total_pnl,
                reason=reason, trading_mode=self.trading_mode,
            )

        logger.info(f"Square-off complete: {count} positions | PnL: {total_pnl:,.2f}")

    # ------------------------------------------------------------------ #
    #  Dashboard State
    # ------------------------------------------------------------------ #

    def get_dashboard_state(self) -> dict:
        """Return full state for the Trading tab API."""
        risk = self.risk_mgr.get_status()
        active_positions = self.order_mgr.get_active_positions()
        all_positions = self.order_mgr.get_all_positions()
        all_trades = self.risk_mgr.get_all_trades()

        return {
            "trading_mode": self.trading_mode,
            "auto_trade_enabled": self.auto_trade_enabled,
            "risk": risk,
            "active_positions": active_positions,
            "all_positions": all_positions,
            "trades": all_trades,
            "traded_tickers_today": list(self._traded_tickers),
            "last_scan_count": len(self._last_scan_results),
            "monitor_interval": MONITOR_INTERVAL_SEC,
        }


def get_trade_engine() -> StockTradeEngine:
    """Get or create the singleton trade engine."""
    global _engine_instance
    with _engine_lock:
        if _engine_instance is None:
            _engine_instance = StockTradeEngine()
        return _engine_instance

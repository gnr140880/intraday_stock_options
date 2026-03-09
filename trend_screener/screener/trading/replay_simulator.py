"""
Replay Simulator - Test trading alerts using historical Kite data.

Fetches historical 5-min candles for a past trading day, replays them
bar-by-bar through the screener pipeline, simulates option premiums
via Black-Scholes, and fires real Telegram alerts for entries, SL/TSL
updates, and exits.

Usage (standalone):
    python -m screener.trading.replay_simulator --date 2026-03-06 --stocks RELIANCE,HDFCBANK,INFY

Usage (from app.py API):
    POST /api/trading/simulate  {"date": "2026-03-06", "stocks": ["RELIANCE","HDFCBANK"]}
"""
import logging
import math
import time as time_mod
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

from screener.stock_data import (
    calculate_indicators,
    generate_signals,
    calculate_score,
    determine_bias,
    calculate_vwap,
)
from screener.trading.sl_manager import compute_initial_sl_and_targets, TrailingSLManager
from screener.trading.telegram_alerts import get_telegram_alerts
from screener.trading.trading_config import (
    ENTRY_SCORE_THRESHOLD,
    MIN_STRONG_SIGNALS,
    SL_ATR_MULTIPLIER,
    DEFAULT_IV,
    RISK_FREE_RATE,
    DELTA_TARGET,
    DELTA_MIN,
    DELTA_MAX,
    SQUARE_OFF_TIME,
    TARGET1_RR,
    TARGET2_RR,
    DEFAULT_CAPITAL,
    MAX_RISK_PER_TRADE_PCT,
    MAX_CONCURRENT_POSITIONS,
)

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ #
#  Black-Scholes helpers (standalone, no dependency on trade_engine)
# ------------------------------------------------------------------ #

def _bs_price(spot, strike, T, r, iv, option_type):
    """Black-Scholes option price."""
    try:
        from scipy.stats import norm
    except ImportError:
        # rough intrinsic + time value
        intrinsic = max(0, spot - strike) if option_type == "CE" else max(0, strike - spot)
        return intrinsic + spot * 0.02

    if T <= 0 or iv <= 0:
        return max(0, spot - strike) if option_type == "CE" else max(0, strike - spot)

    d1 = (math.log(spot / strike) + (r + iv ** 2 / 2) * T) / (iv * math.sqrt(T))
    d2 = d1 - iv * math.sqrt(T)

    if option_type == "CE":
        return spot * norm.cdf(d1) - strike * math.exp(-r * T) * norm.cdf(d2)
    else:
        return strike * math.exp(-r * T) * norm.cdf(-d2) - spot * norm.cdf(-d1)


def _bs_delta(spot, strike, T, r, iv, option_type):
    """Black-Scholes delta."""
    try:
        from scipy.stats import norm
    except ImportError:
        moneyness = spot / strike if strike > 0 else 1.0
        return 0.5 + (moneyness - 1.0) * 5 if option_type == "CE" else -0.5 + (moneyness - 1.0) * 5

    if T <= 0 or iv <= 0:
        if option_type == "CE":
            return 1.0 if spot > strike else 0.0
        else:
            return -1.0 if spot < strike else 0.0

    d1 = (math.log(spot / strike) + (r + iv ** 2 / 2) * T) / (iv * math.sqrt(T))
    return norm.cdf(d1) if option_type == "CE" else norm.cdf(d1) - 1


def _simulate_option_premium(spot, strike, dte_days, iv, option_type):
    """Simulate an option premium using Black-Scholes."""
    T = max(dte_days, 1) / 365
    return round(_bs_price(spot, strike, T, RISK_FREE_RATE, iv, option_type), 2)


def _get_monthly_expiry(ref_date: date) -> date:
    """
    Get the nearest monthly stock option expiry (last Thursday of the month).
    If ref_date is past this month's expiry, returns next month's expiry.
    """
    import calendar

    def _last_thursday(year, month):
        # Find the last Thursday of the given month
        last_day = calendar.monthrange(year, month)[1]
        d = date(year, month, last_day)
        # weekday(): Monday=0, Thursday=3
        offset = (d.weekday() - 3) % 7
        return d - timedelta(days=offset)

    # Try this month
    expiry = _last_thursday(ref_date.year, ref_date.month)
    if expiry >= ref_date:
        return expiry

    # This month's expiry has passed, use next month
    if ref_date.month == 12:
        return _last_thursday(ref_date.year + 1, 1)
    else:
        return _last_thursday(ref_date.year, ref_date.month + 1)


def _select_simulated_strike(spot, option_type, dte_days=20, iv=DEFAULT_IV):
    """
    Pick a strike with delta close to 0.50.
    Simulates what _select_option_strike does with real NFO data.
    """
    # Estimate strike gap based on spot price
    if spot < 500:
        gap = 10
    elif spot < 2000:
        gap = 25
    elif spot < 5000:
        gap = 50
    else:
        gap = 100

    atm = round(spot / gap) * gap
    strikes = [atm + i * gap for i in range(-3, 4)]

    T = max(dte_days, 1) / 365
    best = None
    best_dist = float("inf")

    for s in strikes:
        premium = _simulate_option_premium(spot, s, dte_days, iv, option_type)
        delta = abs(_bs_delta(spot, s, T, RISK_FREE_RATE, iv, option_type))

        if DELTA_MIN <= delta <= DELTA_MAX and premium > 0:
            dist = abs(delta - DELTA_TARGET)
            if dist < best_dist:
                best_dist = dist
                best = {
                    "strike": s,
                    "premium": premium,
                    "delta": round(delta, 4),
                    "dte": dte_days,
                }

    if not best:
        # Fallback: ATM
        premium = _simulate_option_premium(spot, atm, dte_days, iv, option_type)
        delta = abs(_bs_delta(spot, atm, T, RISK_FREE_RATE, iv, option_type))
        best = {"strike": atm, "premium": premium, "delta": round(delta, 4), "dte": dte_days}

    return best


# ------------------------------------------------------------------ #
#  Simulated Position
# ------------------------------------------------------------------ #

class SimPosition:
    """Tracks a simulated position during replay."""
    def __init__(self, ticker, option_type, strike, entry_premium, qty,
                 sl, target1, target2, delta, score, bias, signals,
                 spot_entry, expiry_str, entry_time_str, trade_id,
                 tradingsymbol="", instrument_token=""):
        self.ticker = ticker
        self.option_type = option_type
        self.strike = strike
        self.entry_premium = entry_premium
        self.qty = qty
        self.sl = sl
        self.target1 = target1
        self.target2 = target2
        self.trailing_sl = sl
        self.highest_price = entry_premium
        self.trailing_phase = "INITIAL"
        self.t1_hit = False
        self.delta = delta
        self.score = score
        self.bias = bias
        self.signals = signals
        self.spot_entry = spot_entry
        self.expiry_str = expiry_str
        self.entry_time_str = entry_time_str
        self.trade_id = trade_id
        self.tradingsymbol = tradingsymbol
        self.instrument_token = instrument_token
        self.status = "ACTIVE"


# ------------------------------------------------------------------ #
#  Core Replay Engine
# ------------------------------------------------------------------ #

def run_replay(sim_date: str, stock_list: list[str], send_telegram: bool = True,
               delay_between_bars: float = 1.0) -> dict:
    """
    Replay a past trading day bar-by-bar.

    Args:
        sim_date: Date string "YYYY-MM-DD" of the day to replay.
        stock_list: List of stock tickers (e.g. ["RELIANCE", "HDFCBANK"]).
        send_telegram: Whether to fire real Telegram alerts.
        delay_between_bars: Seconds to wait between bars (for pacing alerts).

    Returns:
        dict with summary: trades taken, P&L, etc.
    """
    from screener.kite_data import get_kite_provider

    telegram = get_telegram_alerts() if send_telegram else None
    tsl_mgr = TrailingSLManager()

    kite = get_kite_provider()
    if not kite or not kite.is_initialized:
        return {"error": "Kite not initialized. Need valid access token."}

    target_date = date.fromisoformat(sim_date)
    # We need ~5 prior days of data for indicators (RSI, MACD need history)
    from_date = target_date - timedelta(days=8)
    to_date = target_date + timedelta(days=1)

    logger.info(f"REPLAY: Starting simulation for {sim_date} | Stocks: {stock_list}")

    if telegram:
        telegram.send_custom(
            f"<b>SIMULATION STARTED</b>\n"
            f"Date: {sim_date}\n"
            f"Stocks: {', '.join(stock_list)}\n"
            f"{'='*30}"
        )

    # --- Step 1: Fetch historical 5-min candles for each stock ---
    stock_data = {}
    for ticker in stock_list:
        df = kite.get_historical_data(ticker, from_date, to_date, interval="5minute")
        if df.empty:
            logger.warning(f"REPLAY: No data for {ticker}, skipping")
            continue
        stock_data[ticker] = df
        logger.info(f"REPLAY: Loaded {len(df)} bars for {ticker}")

    if not stock_data:
        return {"error": "No historical data available for any stock"}

    # --- Step 2: Build per-bar time slices for the target date ---
    # Get all unique 5-min timestamps for the target day
    all_times = set()
    for ticker, df in stock_data.items():
        day_df = df[df.index.date == target_date]
        for ts in day_df.index:
            all_times.add(ts)

    if not all_times:
        return {"error": f"No intraday data found for {sim_date}"}

    bar_times = sorted(all_times)
    logger.info(f"REPLAY: {len(bar_times)} bars to replay ({bar_times[0]} to {bar_times[-1]})")

    # --- State ---
    positions: list[SimPosition] = []
    closed_trades: list[dict] = []
    traded_tickers = set()
    trade_counter = 0
    monthly_expiry = _get_monthly_expiry(target_date)
    dte_days = max(1, (monthly_expiry - target_date).days)

    # --- Step 3: Replay bar by bar ---
    for bar_idx, bar_time in enumerate(bar_times):
        current_time = bar_time.time()

        # Skip pre-market
        if current_time < time(9, 20):
            continue

        # Process each stock at this bar
        screener_results = []
        for ticker, full_df in stock_data.items():
            # All data up to and including this bar
            df_slice = full_df[full_df.index <= bar_time]
            if len(df_slice) < 30:
                continue

            # Get data for the target date only (for VWAP, ORB etc.)
            day_slice = df_slice[df_slice.index.date == target_date]
            if day_slice.empty:
                continue

            price = round(df_slice['Close'].iloc[-1], 2)

            # Previous day data
            prev_data = df_slice[df_slice.index.date < target_date]
            if not prev_data.empty:
                prev_close = prev_data['Close'].iloc[-1]
                pdh = round(prev_data.groupby(prev_data.index.date)['High'].max().iloc[-1], 2)
                pdl = round(prev_data.groupby(prev_data.index.date)['Low'].min().iloc[-1], 2)
                chg_pct = round(((price - prev_close) / prev_close) * 100, 2)
            else:
                prev_close, pdh, pdl, chg_pct = price, None, None, 0.0

            # VWAP
            vwap = calculate_vwap(day_slice)

            # ORB (first 5-min bar of the day)
            orb_h = round(day_slice['High'].iloc[0], 2) if len(day_slice) > 0 else None
            orb_l = round(day_slice['Low'].iloc[0], 2) if len(day_slice) > 0 else None

            # Volume
            today_vol = int(day_slice['Volume'].sum())
            if not prev_data.empty:
                daily_vols = prev_data.groupby(prev_data.index.date)['Volume'].sum()
                avg_vol = daily_vols.mean() if len(daily_vols) > 0 else 1
                rvol = round(today_vol / avg_vol, 1) if avg_vol > 0 else 1.0
            else:
                rvol = 1.0

            # Indicators
            indicators = calculate_indicators(df_slice)
            if not indicators:
                continue

            # Signals, Score, Bias
            signals = generate_signals(price, vwap, pdh, pdl, orb_h, orb_l, indicators, rvol)
            score = calculate_score(indicators, signals, chg_pct)
            bias = determine_bias(score, signals)

            screener_results.append({
                "ticker": ticker,
                "price": price,
                "atr_raw": indicators.get("atr_raw"),
                "score": score,
                "bias": bias,
                "signals": signals,
                "chg_pct": chg_pct,
            })

        # --- Entry evaluation (only before 14:30) ---
        if current_time < time(14, 30):
            for stock in screener_results:
                ticker = stock["ticker"]
                score = stock["score"]
                bias_val = stock["bias"]
                signals = stock["signals"]
                spot = stock["price"]
                atr_raw = stock.get("atr_raw")

                if ticker in traded_tickers:
                    continue
                if len(positions) >= MAX_CONCURRENT_POSITIONS:
                    continue
                if score < ENTRY_SCORE_THRESHOLD:
                    continue
                if bias_val == "NEUTRAL":
                    continue

                # Count directional signals
                direction = "BULLISH" if bias_val == "BULLISH" else "BEARISH"
                sig_type = "bullish" if direction == "BULLISH" else "bearish"
                strong_count = sum(1 for s in signals if s["type"] == sig_type)
                if strong_count < MIN_STRONG_SIGNALS:
                    continue

                if not atr_raw or atr_raw <= 0:
                    continue

                option_type = "CE" if direction == "BULLISH" else "PE"

                # Select simulated strike
                strike_info = _select_simulated_strike(spot, option_type, dte_days)
                strike = strike_info["strike"]
                entry_premium = strike_info["premium"]
                delta = strike_info["delta"]

                if entry_premium <= 0:
                    continue

                # Compute SL & targets
                sl_data = compute_initial_sl_and_targets(
                    spot_price=spot, entry_premium=entry_premium,
                    atr_value=atr_raw, delta=delta, direction=direction,
                )
                sl = sl_data["sl"]
                target1 = sl_data["target1"]
                target2 = sl_data["target2"]
                risk_points = sl_data["risk_points"]

                # Position sizing
                risk_per_trade = DEFAULT_CAPITAL * MAX_RISK_PER_TRADE_PCT / 100
                qty_by_risk = int(risk_per_trade / risk_points) if risk_points > 0 else 0
                lot_size = 1  # simulated
                qty = max(lot_size, qty_by_risk)

                trade_counter += 1
                trade_id = f"SIM_{sim_date.replace('-', '')}_{trade_counter:02d}_{ticker[:6]}"

                expiry_str = monthly_expiry.isoformat()
                entry_time_str = bar_time.strftime("%Y-%m-%d %H:%M:%S")

                # Build tradingsymbol (simulated)
                tradingsymbol = f"{ticker}{monthly_expiry.strftime('%y%b').upper()}{int(strike)}{option_type}"

                pos = SimPosition(
                    ticker=ticker, option_type=option_type, strike=strike,
                    entry_premium=entry_premium, qty=qty,
                    sl=sl, target1=target1, target2=target2,
                    delta=delta, score=score, bias=bias_val,
                    signals=[s["name"] for s in signals],
                    spot_entry=spot, expiry_str=expiry_str,
                    entry_time_str=entry_time_str, trade_id=trade_id,
                    tradingsymbol=tradingsymbol,
                )
                positions.append(pos)
                traded_tickers.add(ticker)

                logger.info(f"REPLAY ENTRY: {trade_id} | {ticker} {option_type} {strike} "
                            f"@ {entry_premium} | SL: {sl} | T1: {target1} | T2: {target2}")

                if telegram:
                    telegram.alert_trade_entry(
                        ticker=ticker, option_type=option_type, strike=strike,
                        tradingsymbol=tradingsymbol, entry_price=entry_premium,
                        qty=qty, sl=sl, target1=target1, target2=target2,
                        score=score, bias=bias_val, delta=delta,
                        trade_id=trade_id, trading_mode="simulation",
                        expiry=expiry_str, lot_size=lot_size,
                        signals=[s["name"] for s in signals],
                        spot_price=spot, entry_time=entry_time_str,
                    )

        # --- Monitor active positions ---
        is_squareoff = current_time >= SQUARE_OFF_TIME

        for pos in [p for p in positions if p.status == "ACTIVE"]:
            # Find current spot for this stock
            current_spot = 0
            for sr in screener_results:
                if sr["ticker"] == pos.ticker:
                    current_spot = sr["price"]
                    break

            if current_spot <= 0:
                continue

            # Simulate current option premium from current spot
            remaining_dte = max(1, dte_days - (bar_time.date() - target_date).days)
            current_premium = _simulate_option_premium(
                current_spot, pos.strike, remaining_dte, DEFAULT_IV, pos.option_type
            )

            if current_premium <= 0:
                continue

            # Track watermark
            if current_premium > pos.highest_price:
                pos.highest_price = current_premium

            exit_reason = None

            # 1. Time exit
            if is_squareoff:
                exit_reason = "TIME_EXIT"

            # 2. SL hit
            elif current_premium <= pos.sl:
                exit_reason = "SL_HIT"

            # 3. Trailing SL hit
            elif pos.trailing_sl > pos.sl and current_premium <= pos.trailing_sl:
                exit_reason = "TRAILING_SL_HIT"

            # 4. T2 hit
            elif current_premium >= pos.target2:
                exit_reason = "TARGET2_HIT"

            # 5. Signal reversal
            elif _check_reversal(pos, screener_results):
                exit_reason = "SIGNAL_REVERSAL"

            # 6. T1 hit (mark, don't exit)
            if not exit_reason and not pos.t1_hit and current_premium >= pos.target1:
                pos.t1_hit = True

            # --- TSL update ---
            if not exit_reason:
                new_tsl, new_phase, new_highest, was_updated = tsl_mgr.compute_trailing_sl(
                    entry_price=pos.entry_premium,
                    current_ltp=current_premium,
                    current_tsl=pos.trailing_sl,
                    highest_price=pos.highest_price,
                    trailing_phase=pos.trailing_phase,
                    t1_hit=pos.t1_hit,
                    target1=pos.target1,
                    target2=pos.target2,
                )
                if was_updated:
                    old_tsl = pos.trailing_sl
                    pos.trailing_sl = new_tsl
                    pos.trailing_phase = new_phase
                    pos.highest_price = new_highest

                    if telegram:
                        telegram.alert_trailing_sl_update(
                            ticker=pos.ticker, option_type=pos.option_type,
                            old_tsl=old_tsl, new_tsl=new_tsl,
                            phase=new_phase, trade_id=pos.trade_id,
                        )
                elif new_phase != pos.trailing_phase or new_highest != pos.highest_price:
                    pos.trailing_phase = new_phase
                    pos.highest_price = new_highest

            # --- Exit ---
            if exit_reason:
                pnl = round((current_premium - pos.entry_premium) * pos.qty, 2)
                exit_time_str = bar_time.strftime("%Y-%m-%d %H:%M:%S")

                logger.info(f"REPLAY EXIT: {pos.trade_id} | Reason: {exit_reason} | "
                            f"Premium: {pos.entry_premium} -> {current_premium} | P&L: {pnl}")

                if telegram:
                    telegram.alert_trade_exit(
                        ticker=pos.ticker, option_type=pos.option_type,
                        entry_price=pos.entry_premium, exit_price=current_premium,
                        qty=pos.qty, pnl=pnl, reason=exit_reason,
                        trade_id=pos.trade_id, trading_mode="simulation",
                        strike=pos.strike, expiry=pos.expiry_str,
                        sl=pos.sl, target1=pos.target1, target2=pos.target2,
                        entry_time=pos.entry_time_str,
                        trailing_phase=pos.trailing_phase,
                        spot_price=pos.spot_entry,
                        spot_price_exit=current_spot,
                    )

                pos.status = "CLOSED"
                closed_trades.append({
                    "trade_id": pos.trade_id,
                    "ticker": pos.ticker,
                    "tradingsymbol": pos.tradingsymbol,
                    "instrument_token": pos.instrument_token,
                    "option_type": pos.option_type,
                    "strike": pos.strike,
                    "entry_premium": pos.entry_premium,
                    "exit_premium": current_premium,
                    "qty": pos.qty,
                    "pnl": pnl,
                    "reason": exit_reason,
                    "entry_time": pos.entry_time_str,
                    "exit_time": exit_time_str,
                    "trailing_phase": pos.trailing_phase,
                    "spot_entry": pos.spot_entry,
                    "spot_exit": current_spot,
                })

        # Pace the alerts
        if delay_between_bars > 0:
            time_mod.sleep(delay_between_bars)

    # --- Square off any remaining open positions ---
    for pos in [p for p in positions if p.status == "ACTIVE"]:
        last_spot = 0
        for ticker, df in stock_data.items():
            if ticker == pos.ticker:
                day_df = df[df.index.date == target_date]
                if not day_df.empty:
                    last_spot = round(day_df['Close'].iloc[-1], 2)
                break

        if last_spot > 0:
            remaining_dte = max(1, dte_days)
            current_premium = _simulate_option_premium(
                last_spot, pos.strike, remaining_dte, DEFAULT_IV, pos.option_type
            )
        else:
            current_premium = pos.entry_premium

        pnl = round((current_premium - pos.entry_premium) * pos.qty, 2)
        exit_time_str = bar_times[-1].strftime("%Y-%m-%d %H:%M:%S") if bar_times else ""

        if telegram:
            telegram.alert_trade_exit(
                ticker=pos.ticker, option_type=pos.option_type,
                entry_price=pos.entry_premium, exit_price=current_premium,
                qty=pos.qty, pnl=pnl, reason="SESSION_END",
                trade_id=pos.trade_id, trading_mode="simulation",
                strike=pos.strike, expiry=pos.expiry_str,
                sl=pos.sl, target1=pos.target1, target2=pos.target2,
                entry_time=pos.entry_time_str,
                trailing_phase=pos.trailing_phase,
                spot_price=pos.spot_entry,
                spot_price_exit=last_spot,
            )

        pos.status = "CLOSED"
        closed_trades.append({
            "trade_id": pos.trade_id,
            "ticker": pos.ticker,
            "tradingsymbol": pos.tradingsymbol,
            "instrument_token": pos.instrument_token,
            "option_type": pos.option_type,
            "strike": pos.strike,
            "entry_premium": pos.entry_premium,
            "exit_premium": current_premium,
            "qty": pos.qty,
            "pnl": pnl,
            "reason": "SESSION_END",
            "entry_time": pos.entry_time_str,
            "exit_time": exit_time_str,
            "trailing_phase": pos.trailing_phase,
            "spot_entry": pos.spot_entry,
            "spot_exit": last_spot,
        })

    # --- Summary ---
    total_pnl = sum(t["pnl"] for t in closed_trades)
    winners = sum(1 for t in closed_trades if t["pnl"] > 0)
    losers = sum(1 for t in closed_trades if t["pnl"] <= 0)

    summary = {
        "date": sim_date,
        "stocks_scanned": len(stock_data),
        "bars_replayed": len(bar_times),
        "total_trades": len(closed_trades),
        "winners": winners,
        "losers": losers,
        "win_rate": round(winners / len(closed_trades) * 100, 1) if closed_trades else 0,
        "total_pnl": total_pnl,
        "trades": closed_trades,
    }

    logger.info(f"REPLAY COMPLETE: {len(closed_trades)} trades | P&L: {total_pnl:,.2f} | "
                f"Win rate: {summary['win_rate']}%")

    if telegram:
        telegram.alert_daily_summary(
            total_trades=len(closed_trades),
            winning=winners,
            losing=losers,
            total_pnl=total_pnl,
            trading_mode="simulation",
        )

    return summary


def _check_reversal(pos: SimPosition, screener_results: list) -> bool:
    """Check if the screener bias has reversed for a position."""
    for stock in screener_results:
        if stock.get("ticker") == pos.ticker:
            current_bias = stock.get("bias", "NEUTRAL")
            if pos.option_type == "CE" and current_bias == "BEARISH":
                return True
            if pos.option_type == "PE" and current_bias == "BULLISH":
                return True
    return False


# ------------------------------------------------------------------ #
#  CLI entry point
# ------------------------------------------------------------------ #

if __name__ == "__main__":
    import argparse
    import sys

    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    parser = argparse.ArgumentParser(description="Replay simulator for trading alerts")
    parser.add_argument("--date", required=True, help="Date to simulate (YYYY-MM-DD)")
    parser.add_argument("--stocks", required=True, help="Comma-separated stock tickers")
    parser.add_argument("--no-telegram", action="store_true", help="Disable Telegram alerts")
    parser.add_argument("--delay", type=float, default=1.0, help="Delay between bars in seconds")

    args = parser.parse_args()

    # Load env
    from dotenv import load_dotenv
    load_dotenv()

    stock_list = [s.strip().upper() for s in args.stocks.split(",")]
    result = run_replay(
        sim_date=args.date,
        stock_list=stock_list,
        send_telegram=not args.no_telegram,
        delay_between_bars=args.delay,
    )

    if "error" in result:
        print(f"ERROR: {result['error']}")
        sys.exit(1)

    print(f"\n{'='*40}")
    print(f"SIMULATION RESULTS - {result['date']}")
    print(f"{'='*40}")
    print(f"Stocks scanned: {result['stocks_scanned']}")
    print(f"Bars replayed:  {result['bars_replayed']}")
    print(f"Total trades:   {result['total_trades']}")
    print(f"Winners:        {result['winners']}")
    print(f"Losers:         {result['losers']}")
    print(f"Win rate:       {result['win_rate']}%")
    print(f"Total P&L:      Rs {result['total_pnl']:,.2f}")
    print()

    for t in result["trades"]:
        pnl_str = f"+{t['pnl']:,.2f}" if t['pnl'] > 0 else f"{t['pnl']:,.2f}"
        print(f"  {t['trade_id']} | {t['ticker']} {t['option_type']} {t['strike']} | "
              f"{t['entry_premium']} -> {t['exit_premium']} | "
              f"Rs {pnl_str} | {t['reason']}")

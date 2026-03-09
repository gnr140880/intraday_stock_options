"""
Stop Loss Manager - ATR-based initial SL and phase-based trailing SL.

Initial SL:
  Computed on the underlying stock's ATR, then mapped to option premium via delta.

Trailing SL phases (for bought options - TSL only moves UP):
  INITIAL    -> SL stays at initial level
  BREAKEVEN  -> SL moves to entry price after trigger % gain
  TRAIL_T1   -> SL trails X% below watermark, floor = entry price
  TRAIL_T2   -> SL trails tighter, floor = T1 level
  TIGHT      -> SL trails tightly after large gain, floor = T2 level
"""
import logging

from screener.trading.trading_config import (
    SL_ATR_MULTIPLIER, SL_PREMIUM_FLOOR_PCT,
    TARGET1_RR, TARGET2_RR,
    TSL_BREAKEVEN_TRIGGER_PCT, TSL_TRAIL_T1_PCT,
    TSL_TRAIL_T2_PCT, TSL_TIGHT_PCT, TSL_TIGHT_TRIGGER_PCT,
)

logger = logging.getLogger(__name__)


def compute_initial_sl_and_targets(
    spot_price: float,
    entry_premium: float,
    atr_value: float,
    delta: float,
    direction: str,
) -> dict:
    """
    Compute ATR-based stop loss and R:R-based targets for an option trade.

    For BULLISH (BUY CE):
      spot_sl = spot - ATR * multiplier
      premium_sl = entry - (spot - spot_sl) * |delta|, floored at 50% of entry

    For BEARISH (BUY PE):
      spot_sl = spot + ATR * multiplier
      premium_sl = entry - (spot_sl - spot) * |delta|, floored at 50% of entry

    Returns dict with: sl, target1, target2, risk_points, risk_reward
    """
    abs_delta = abs(delta) if delta else 0.50

    if direction == "BULLISH":
        spot_sl = spot_price - atr_value * SL_ATR_MULTIPLIER
        sl_move_spot = spot_price - spot_sl
    else:
        spot_sl = spot_price + atr_value * SL_ATR_MULTIPLIER
        sl_move_spot = spot_sl - spot_price

    sl_move_premium = sl_move_spot * abs_delta
    premium_sl = entry_premium - sl_move_premium

    # Floor: never let SL be below X% of entry premium
    floor = entry_premium * (SL_PREMIUM_FLOOR_PCT / 100)
    premium_sl = max(premium_sl, floor)
    premium_sl = round(premium_sl, 2)

    # Risk in premium points
    risk_points = round(entry_premium - premium_sl, 2)
    if risk_points <= 0:
        risk_points = round(entry_premium * 0.20, 2)  # fallback 20%
        premium_sl = round(entry_premium - risk_points, 2)

    # Targets from risk-reward ratios
    target1 = round(entry_premium + risk_points * TARGET1_RR, 2)
    target2 = round(entry_premium + risk_points * TARGET2_RR, 2)

    risk_reward = round(TARGET2_RR, 2)

    result = {
        "sl": premium_sl,
        "target1": target1,
        "target2": target2,
        "risk_points": risk_points,
        "risk_reward": risk_reward,
        "spot_sl": round(spot_sl, 2),
        "sl_move_spot": round(sl_move_spot, 2),
    }
    logger.info(
        f"SL computed: entry={entry_premium}, SL={premium_sl}, "
        f"T1={target1}, T2={target2}, risk={risk_points}, R:R=1:{risk_reward}"
    )
    return result


class TrailingSLManager:
    """Phase-based trailing stop loss for bought options."""

    def compute_trailing_sl(
        self,
        entry_price: float,
        current_ltp: float,
        current_tsl: float,
        highest_price: float,
        trailing_phase: str,
        t1_hit: bool,
        target1: float,
        target2: float,
    ) -> tuple[float, str, float, bool]:
        """
        Compute updated trailing SL based on current phase.

        Returns: (new_tsl, new_phase, new_highest, was_updated)

        CRITICAL RULE: TSL can only move UP, never down.
        """
        # Update watermark
        new_highest = max(highest_price, current_ltp)
        gain_pct = ((current_ltp - entry_price) / entry_price * 100) if entry_price > 0 else 0
        new_phase = trailing_phase
        new_tsl = current_tsl
        updated = False

        # Phase transitions (one-way: can only advance, never go back)
        if trailing_phase == "INITIAL":
            if gain_pct >= TSL_BREAKEVEN_TRIGGER_PCT:
                new_phase = "BREAKEVEN"
                new_tsl = max(current_tsl, entry_price)
                updated = new_tsl > current_tsl

        if new_phase == "BREAKEVEN" or trailing_phase == "BREAKEVEN":
            if new_phase != "BREAKEVEN":
                pass
            elif t1_hit or current_ltp >= target1:
                new_phase = "TRAIL_T1"
            else:
                candidate = entry_price
                if candidate > current_tsl:
                    new_tsl = candidate
                    updated = True

        if new_phase == "TRAIL_T1" or trailing_phase == "TRAIL_T1":
            if trailing_phase == "TRAIL_T1" or new_phase == "TRAIL_T1":
                new_phase = "TRAIL_T1"
                if current_ltp >= target2:
                    new_phase = "TRAIL_T2"
                elif gain_pct >= TSL_TIGHT_TRIGGER_PCT:
                    new_phase = "TIGHT"
                else:
                    trail_val = new_highest * (1 - TSL_TRAIL_T1_PCT / 100)
                    floor = entry_price
                    candidate = max(trail_val, floor)
                    candidate = round(candidate, 2)
                    if candidate > current_tsl:
                        new_tsl = candidate
                        updated = True

        if new_phase == "TRAIL_T2" or trailing_phase == "TRAIL_T2":
            if trailing_phase == "TRAIL_T2" or new_phase == "TRAIL_T2":
                new_phase = "TRAIL_T2"
                if gain_pct >= TSL_TIGHT_TRIGGER_PCT:
                    new_phase = "TIGHT"
                else:
                    trail_val = new_highest * (1 - TSL_TRAIL_T2_PCT / 100)
                    floor = target1
                    candidate = max(trail_val, floor)
                    candidate = round(candidate, 2)
                    if candidate > current_tsl:
                        new_tsl = candidate
                        updated = True

        if new_phase == "TIGHT" or trailing_phase == "TIGHT":
            new_phase = "TIGHT"
            trail_val = new_highest * (1 - TSL_TIGHT_PCT / 100)
            floor = target2 if target2 < current_ltp else target1
            candidate = max(trail_val, floor)
            candidate = round(candidate, 2)
            if candidate > current_tsl:
                new_tsl = candidate
                updated = True

        # CRITICAL: TSL must never decrease
        if new_tsl < current_tsl:
            new_tsl = current_tsl
            updated = False

        new_tsl = round(new_tsl, 2)
        return new_tsl, new_phase, new_highest, updated

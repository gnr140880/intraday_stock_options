"""
Stock Data Fetcher & Technical Indicator Engine
Fetches 1-minute intraday data from Kite Connect (with yfinance fallback)
and calculates technical indicators.
"""
import yfinance as yf
import pandas as pd
import numpy as np
import ta
import logging
import threading
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import FALLBACK_NSE_STOCKS, ORB_MINUTES, STOCK_UNIVERSE
from screener.kite_data import get_kite_provider

logger = logging.getLogger(__name__)

# Cache for stock data
_cache = {
    'stocks': [],
    'last_updated': None,
    'summary': {}
}
_lock = threading.Lock()


def _sanitize(val):
    """Convert numpy / NaN values to JSON-safe Python types."""
    if val is None:
        return None
    if isinstance(val, (np.integer,)):
        return int(val)
    if isinstance(val, (np.floating,)):
        v = float(val)
        if np.isnan(v) or np.isinf(v):
            return None
        return v
    if isinstance(val, np.ndarray):
        return val.tolist()
    if isinstance(val, float) and (np.isnan(val) or np.isinf(val)):
        return None
    return val


def _clean_stock_dict(d):
    """Sanitize all values in a stock result dict so it's JSON-safe."""
    return {k: _sanitize(v) if not isinstance(v, (str, list, dict)) else v for k, v in d.items()}


def get_stock_list():
    """Get list of stocks to scan from Kite Connect (or fallback)."""
    provider = get_kite_provider()
    if provider and provider.is_initialized:
        if STOCK_UNIVERSE == 'kite_fo':
            stocks = provider.get_fo_stock_list()
        elif STOCK_UNIVERSE == 'kite_all':
            stocks = provider.get_all_nse_symbols()
        else:
            stocks = list(FALLBACK_NSE_STOCKS)

        if stocks:
            logger.info(f"Stock universe: {len(stocks)} stocks via Kite Connect ({STOCK_UNIVERSE})")
            return stocks

    logger.warning("Kite Connect unavailable — using fallback stock list")
    return list(FALLBACK_NSE_STOCKS)


def fetch_intraday_data(symbol, period='5d', interval='1m'):
    """Fetch 1-minute intraday data. Tries Kite Connect first, falls back to yfinance."""
    provider = get_kite_provider()
    if provider and provider.is_initialized:
        to_date = datetime.now()
        from_date = to_date - timedelta(days=7)  # 7 calendar days covers 5 trading days
        df = provider.get_historical_data(symbol, from_date, to_date, interval='minute')
        if not df.empty:
            return df
        logger.warning(f"Kite historical data empty for {symbol}, falling back to yfinance")

    # yfinance fallback
    try:
        ticker = yf.Ticker(f"{symbol}.NS")
        df = ticker.history(period=period, interval=interval)
        return df
    except Exception as e:
        logger.error(f"Error fetching {symbol} from yfinance: {e}")
        return pd.DataFrame()


def calculate_vwap(df):
    """Calculate Volume Weighted Average Price"""
    if df.empty or 'Volume' not in df.columns or len(df) < 2:
        return None
    try:
        typical_price = (df['High'] + df['Low'] + df['Close']) / 3
        cum_tp_vol = (typical_price * df['Volume']).cumsum()
        cum_vol = df['Volume'].cumsum()
        cum_vol = cum_vol.replace(0, np.nan)
        vwap = cum_tp_vol / cum_vol
        return round(vwap.iloc[-1], 2) if not vwap.empty and not np.isnan(vwap.iloc[-1]) else None
    except Exception:
        return None


def calculate_orb(df, minutes=5):
    """Calculate Opening Range Breakout levels (first N minutes of the day)"""
    if df.empty or len(df) < minutes:
        return None, None
    try:
        # Get today's data only
        today = df.index[-1].date() if hasattr(df.index[-1], 'date') else None
        if today:
            today_data = df[df.index.date == today]
            if len(today_data) >= minutes:
                orb_data = today_data.head(minutes)
                orb_high = round(orb_data['High'].max(), 2)
                orb_low = round(orb_data['Low'].min(), 2)
                return orb_high, orb_low
        # Fallback
        orb_data = df.head(minutes)
        return round(orb_data['High'].max(), 2), round(orb_data['Low'].min(), 2)
    except Exception:
        return None, None


def calculate_indicators(df):
    """Calculate RSI, MACD, ADX, ATR%, EMA"""
    if df.empty or len(df) < 30:
        return {}
    try:
        close = df['Close']
        high = df['High']
        low = df['Low']

        # RSI (14-period)
        rsi_ind = ta.momentum.RSIIndicator(close, window=14)
        rsi_val = rsi_ind.rsi().iloc[-1]
        rsi = round(rsi_val, 1) if not np.isnan(rsi_val) else None

        # MACD (12, 26, 9)
        macd_ind = ta.trend.MACD(close)
        macd_diff = macd_ind.macd_diff().iloc[-1]
        macd = round(macd_diff, 4) if not np.isnan(macd_diff) else None
        macd_line_val = macd_ind.macd().iloc[-1]
        macd_signal_val = macd_ind.macd_signal().iloc[-1]

        # ADX (14-period) — suppress DI division-by-zero when true range is 0
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            adx_ind = ta.trend.ADXIndicator(high, low, close, window=14)
            adx_val = adx_ind.adx().iloc[-1]
        adx = round(adx_val, 1) if not np.isnan(adx_val) else None

        # ATR% (14-period)
        atr_ind = ta.volatility.AverageTrueRange(high, low, close, window=14)
        atr_val = atr_ind.average_true_range().iloc[-1]
        price = close.iloc[-1]
        atr_pct = round((atr_val / price) * 100, 2) if not np.isnan(atr_val) and price > 0 else None

        # EMA 20
        ema20 = round(close.ewm(span=20).mean().iloc[-1], 2)

        return {
            'rsi': rsi,
            'macd': macd,
            'adx': adx,
            'atr_pct': atr_pct,
            'atr_raw': round(atr_val, 2) if not np.isnan(atr_val) else None,
            'ema20': ema20,
            'macd_line': round(macd_line_val, 4) if not np.isnan(macd_line_val) else 0,
            'macd_signal': round(macd_signal_val, 4) if not np.isnan(macd_signal_val) else 0,
        }
    except Exception as e:
        logger.error(f"Indicator error: {e}")
        return {}


# ------------------------------------------------------------------ #
#  Candle Pattern Detection
# ------------------------------------------------------------------ #

def detect_candle_patterns(df):
    """
    Detect candlestick patterns on the last few bars.
    Returns list of signal dicts: [{'name': '...', 'type': 'bullish'/'bearish'}]
    """
    patterns = []
    if df.empty or len(df) < 3:
        return patterns

    try:
        # Last 3 candles
        c0 = df.iloc[-1]  # current
        c1 = df.iloc[-2]  # previous
        c2 = df.iloc[-3]  # two back

        o0, h0, l0, cl0 = c0['Open'], c0['High'], c0['Low'], c0['Close']
        o1, h1, l1, cl1 = c1['Open'], c1['High'], c1['Low'], c1['Close']

        body0 = abs(cl0 - o0)
        body1 = abs(cl1 - o1)
        range0 = h0 - l0 if h0 > l0 else 0.001
        range1 = h1 - l1 if h1 > l1 else 0.001

        # Bullish Engulfing: prev red, current green, current body engulfs prev body
        if cl1 < o1 and cl0 > o0 and o0 <= cl1 and cl0 >= o1 and body0 > body1:
            patterns.append({'name': 'Bullish Engulfing', 'type': 'bullish'})

        # Bearish Engulfing: prev green, current red, current body engulfs prev body
        if cl1 > o1 and cl0 < o0 and o0 >= cl1 and cl0 <= o1 and body0 > body1:
            patterns.append({'name': 'Bearish Engulfing', 'type': 'bearish'})

        # Hammer (bullish): small body at top, long lower shadow, little upper shadow
        upper_shadow0 = h0 - max(o0, cl0)
        lower_shadow0 = min(o0, cl0) - l0
        if lower_shadow0 > body0 * 2 and upper_shadow0 < body0 * 0.5 and body0 > 0:
            patterns.append({'name': 'Hammer', 'type': 'bullish'})

        # Shooting Star (bearish): small body at bottom, long upper shadow
        if upper_shadow0 > body0 * 2 and lower_shadow0 < body0 * 0.5 and body0 > 0:
            patterns.append({'name': 'Shooting Star', 'type': 'bearish'})

        # Doji: very small body relative to range (< 10% of range)
        if body0 < range0 * 0.10 and range0 > 0:
            patterns.append({'name': 'Doji', 'type': 'neutral'})

        # Morning Star (bullish reversal): big red -> small body (doji-like) -> big green
        o2, cl2 = c2['Open'], c2['Close']
        body2 = abs(cl2 - o2)
        if (cl2 < o2 and body2 > range0 * 0.3  # first candle: strong red
                and body1 < range1 * 0.3  # middle: small body / doji
                and cl0 > o0 and body0 > range0 * 0.3  # third: strong green
                and cl0 > (o2 + cl2) / 2):  # closes above midpoint of first
            patterns.append({'name': 'Morning Star', 'type': 'bullish'})

        # Evening Star (bearish reversal): big green -> small body -> big red
        if (cl2 > o2 and body2 > range0 * 0.3
                and body1 < range1 * 0.3
                and cl0 < o0 and body0 > range0 * 0.3
                and cl0 < (o2 + cl2) / 2):
            patterns.append({'name': 'Evening Star', 'type': 'bearish'})

    except Exception as e:
        logger.error(f"Candle pattern error: {e}")

    return patterns


def generate_signals(price, vwap, pdh, pdl, orb_h, orb_l, indicators, rvol,
                     candle_patterns=None, oi_data=None, rs_vs_nifty=None,
                     sector_info=None):
    """Generate intraday trading signals (enhanced with volume, candles, OI, RS, sector)"""
    signals = []
    if not indicators or not price:
        return signals

    rsi = indicators.get('rsi')
    macd = indicators.get('macd')
    adx = indicators.get('adx')
    ema20 = indicators.get('ema20')
    macd_line = indicators.get('macd_line', 0)
    macd_signal = indicators.get('macd_signal', 0)

    # Volume confirmation flag
    vol_confirmed = rvol and rvol > 1.5

    # PDH / PDL (with volume confirmation)
    if pdh and price > pdh:
        name = 'PDH Breakout + Vol' if vol_confirmed else 'PDH Breakout'
        signals.append({'name': name, 'type': 'bullish'})
    if pdl and price < pdl:
        name = 'PDL Breakdown + Vol' if vol_confirmed else 'PDL Breakdown'
        signals.append({'name': name, 'type': 'bearish'})

    # 5m ORB (with volume confirmation)
    if orb_h and price > orb_h:
        name = '5m ORB Breakout + Vol' if vol_confirmed else '5m ORB Breakout'
        signals.append({'name': name, 'type': 'bullish'})
    if orb_l and price < orb_l:
        name = '5m ORB Breakdown + Vol' if vol_confirmed else '5m ORB Breakdown'
        signals.append({'name': name, 'type': 'bearish'})

    # Volume Spike (standalone when exceptionally high)
    if rvol and rvol > 2.5:
        signals.append({'name': f'Volume Spike ({rvol}x)', 'type': 'neutral'})

    # VWAP (with volume confirmation)
    if vwap:
        if price < vwap * 0.997:
            name = 'VWAP Rejection + Vol' if vol_confirmed else 'VWAP Rejection'
            signals.append({'name': name, 'type': 'bearish'})
        elif price > vwap * 1.003:
            name = 'VWAP Breakout + Vol' if vol_confirmed else 'VWAP Breakout'
            signals.append({'name': name, 'type': 'bullish'})

    # RSI
    if rsi:
        if rsi > 70:
            signals.append({'name': 'RSI Overbought', 'type': 'bearish'})
        elif rsi < 30:
            signals.append({'name': 'RSI Oversold', 'type': 'bullish'})

    # MACD Cross
    if macd_line and macd_signal:
        if macd_line > macd_signal and macd and macd > 0:
            signals.append({'name': 'MACD Bullish Cross', 'type': 'bullish'})
        elif macd_line < macd_signal and macd and macd < 0:
            signals.append({'name': 'MACD Bearish Cross', 'type': 'bearish'})

    # EMA
    if ema20:
        if price > ema20 * 1.001:
            signals.append({'name': 'EMA Bullish', 'type': 'bullish'})
        elif price < ema20 * 0.999:
            signals.append({'name': 'EMA Bearish', 'type': 'bearish'})

    # Supertrend Simplified
    if adx and adx > 25:
        if price > (ema20 or 0) and macd and macd > 0:
            signals.append({'name': 'Supertrend Buy', 'type': 'bullish'})
        elif price < (ema20 or float('inf')) and macd and macd < 0:
            signals.append({'name': 'Supertrend Sell', 'type': 'bearish'})

    # --- Candle Patterns ---
    if candle_patterns:
        for cp in candle_patterns:
            signals.append(cp)

    # --- OI Buildup ---
    if oi_data and oi_data.get('buildup'):
        buildup = oi_data['buildup']
        oi_chg = oi_data.get('oi_change_pct', 0)
        if buildup == 'LONG_BUILDUP':
            signals.append({'name': f'OI Long Buildup ({oi_chg:+.1f}%)', 'type': 'bullish'})
        elif buildup == 'SHORT_BUILDUP':
            signals.append({'name': f'OI Short Buildup ({oi_chg:+.1f}%)', 'type': 'bearish'})
        elif buildup == 'SHORT_COVERING':
            signals.append({'name': f'OI Short Covering ({oi_chg:+.1f}%)', 'type': 'bullish'})
        elif buildup == 'LONG_UNWINDING':
            signals.append({'name': f'OI Long Unwinding ({oi_chg:+.1f}%)', 'type': 'bearish'})

    # --- Relative Strength vs NIFTY ---
    if rs_vs_nifty is not None:
        if rs_vs_nifty > 1.5:
            signals.append({'name': f'RS vs NIFTY Strong ({rs_vs_nifty:+.1f}%)', 'type': 'bullish'})
        elif rs_vs_nifty < -1.5:
            signals.append({'name': f'RS vs NIFTY Weak ({rs_vs_nifty:+.1f}%)', 'type': 'bearish'})

    # --- Sector Alignment ---
    if sector_info and sector_info.get('aligned'):
        trend = sector_info.get('sector_trend', '')
        sector = sector_info.get('sector', '')
        chg = sector_info.get('sector_change_pct', 0)
        if trend == 'UP':
            signals.append({'name': f'Sector {sector} Bullish ({chg:+.1f}%)', 'type': 'bullish'})
        elif trend == 'DOWN':
            signals.append({'name': f'Sector {sector} Bearish ({chg:+.1f}%)', 'type': 'bearish'})

    return signals


def calculate_score(indicators, signals, chg_pct, oi_data=None,
                    rs_vs_nifty=None, sector_info=None):
    """Calculate composite score 0-100 (enhanced with OI, RS, sector)"""
    score = 50.0

    rsi = indicators.get('rsi', 50)
    macd = indicators.get('macd', 0)
    adx = indicators.get('adx', 20)

    # RSI contribution
    if rsi:
        if rsi > 70:
            score -= 15
        elif rsi > 60:
            score -= 5
        elif rsi < 30:
            score += 15
        elif rsi < 40:
            score += 5

    # MACD contribution
    if macd:
        score += max(-10, min(10, macd * 50))

    # ADX contribution
    if adx and adx > 25:
        score += 5

    # Signal contributions (volume-confirmed breakouts count more)
    bullish = 0
    bearish = 0
    for s in signals:
        if s['type'] == 'bullish':
            # Volume-confirmed signals get 1.5x weight
            if '+ Vol' in s.get('name', ''):
                bullish += 1.5
            else:
                bullish += 1
        elif s['type'] == 'bearish':
            if '+ Vol' in s.get('name', ''):
                bearish += 1.5
            else:
                bearish += 1
    score += (bullish - bearish) * 4

    # Change % contribution
    if chg_pct:
        if chg_pct > 3:
            score += 10
        elif chg_pct > 1:
            score += 5
        elif chg_pct < -3:
            score -= 10
        elif chg_pct < -1:
            score -= 5

    # OI Buildup contribution
    if oi_data and oi_data.get('buildup'):
        buildup = oi_data['buildup']
        if buildup == 'LONG_BUILDUP':
            score += 8
        elif buildup == 'SHORT_BUILDUP':
            score -= 8
        elif buildup == 'SHORT_COVERING':
            score += 4
        elif buildup == 'LONG_UNWINDING':
            score -= 4

    # Relative Strength vs NIFTY contribution
    if rs_vs_nifty is not None:
        if rs_vs_nifty > 2.0:
            score += 6
        elif rs_vs_nifty > 1.0:
            score += 3
        elif rs_vs_nifty < -2.0:
            score -= 6
        elif rs_vs_nifty < -1.0:
            score -= 3

    # Sector alignment contribution
    if sector_info and sector_info.get('aligned'):
        score += 5

    return max(0, min(100, round(score)))


def determine_bias(score, signals):
    """Determine stock BULLISH / BEARISH / NEUTRAL"""
    bullish = sum(1 for s in signals if s['type'] == 'bullish')
    bearish = sum(1 for s in signals if s['type'] == 'bearish')

    if score >= 58 or bullish > bearish + 1:
        return 'BULLISH'
    elif score <= 42 or bearish > bullish + 1:
        return 'BEARISH'
    else:
        return 'NEUTRAL'


def process_single_stock(ticker, sector_trends=None, nifty_change_pct=None):
    """Process a single stock - fetch data and calculate everything (enhanced)"""
    try:
        # Fetch intraday data (1-min candles) — Kite first, yfinance fallback
        df = fetch_intraday_data(ticker, period='5d', interval='1m')
        if df.empty or len(df) < 30:
            return None

        # Get today's data
        latest_date = df.index[-1].date() if hasattr(df.index[-1], 'date') else None
        today_df = df[df.index.date == latest_date] if latest_date else df

        # Current price info
        price = round(df['Close'].iloc[-1], 2)

        # Previous day data for PDH/PDL and change%
        if latest_date:
            prev_data = df[df.index.date < latest_date]
        else:
            prev_data = pd.DataFrame()

        if not prev_data.empty:
            prev_close = prev_data['Close'].iloc[-1]
            pdh = round(prev_data.groupby(prev_data.index.date)['High'].max().iloc[-1], 2)
            pdl = round(prev_data.groupby(prev_data.index.date)['Low'].min().iloc[-1], 2)
            chg_pct = round(((price - prev_close) / prev_close) * 100, 2)
        else:
            prev_close = price
            pdh = None
            pdl = None
            chg_pct = 0.0

        # Volume
        today_vol = int(today_df['Volume'].sum()) if not today_df.empty else int(df['Volume'].iloc[-1])
        # Relative volume (today vs average)
        if not prev_data.empty and latest_date:
            daily_vols = prev_data.groupby(prev_data.index.date)['Volume'].sum()
            avg_vol = daily_vols.mean() if len(daily_vols) > 0 else 1
            rvol = round(today_vol / avg_vol, 1) if avg_vol > 0 else 1.0
        else:
            rvol = 1.0

        # Format volume
        if today_vol >= 10000000:
            vol_str = f"{today_vol / 10000000:.1f}Cr"
        elif today_vol >= 100000:
            vol_str = f"{today_vol / 100000:.1f}L"
        elif today_vol >= 1000:
            vol_str = f"{today_vol / 1000:.1f}K"
        else:
            vol_str = str(today_vol)

        # VWAP
        vwap = calculate_vwap(today_df if not today_df.empty else df)

        # ORB (5-min)
        orb_h, orb_l = calculate_orb(df, ORB_MINUTES)

        # Technical Indicators (use more data for accuracy)
        indicators = calculate_indicators(df)

        # Candle Patterns (on today's data, preferring 5-min for cleaner patterns)
        candle_df = today_df if len(today_df) >= 3 else df
        candle_patterns = detect_candle_patterns(candle_df)

        # OI Buildup (from Kite futures data)
        oi_data = None
        provider = get_kite_provider()
        if provider and provider.is_initialized:
            try:
                oi_data = provider.get_oi_buildup(ticker)
            except Exception as e:
                logger.debug(f"OI fetch skipped for {ticker}: {e}")

        # Relative Strength vs NIFTY
        rs_vs_nifty = None
        if nifty_change_pct is not None and chg_pct is not None:
            rs_vs_nifty = round(chg_pct - nifty_change_pct, 2)

        # Sector Alignment
        sector_info = None
        if sector_trends:
            from screener.sector_data import check_sector_alignment
            # We need bias first (preliminary) to check alignment
            prelim_signals = generate_signals(price, vwap, pdh, pdl, orb_h, orb_l,
                                              indicators, rvol)
            prelim_score = calculate_score(indicators, prelim_signals, chg_pct)
            prelim_bias = determine_bias(prelim_score, prelim_signals)
            sector_info = check_sector_alignment(ticker, prelim_bias, sector_trends)

        # Signals (enhanced with all new data)
        signals = generate_signals(price, vwap, pdh, pdl, orb_h, orb_l, indicators, rvol,
                                   candle_patterns=candle_patterns, oi_data=oi_data,
                                   rs_vs_nifty=rs_vs_nifty, sector_info=sector_info)

        # Score (enhanced)
        score = calculate_score(indicators, signals, chg_pct,
                                oi_data=oi_data, rs_vs_nifty=rs_vs_nifty,
                                sector_info=sector_info)

        # Bias
        bias = determine_bias(score, signals)

        return {
            'ticker': ticker,
            'price': _sanitize(price),
            'chg_pct': _sanitize(chg_pct),
            'vol': vol_str,
            'vol_raw': int(today_vol),
            'rvol': _sanitize(rvol),
            'vwap': _sanitize(vwap),
            'pdh': _sanitize(pdh),
            'pdl': _sanitize(pdl),
            'orb_h': _sanitize(orb_h),
            'orb_l': _sanitize(orb_l),
            'rsi': _sanitize(indicators.get('rsi')),
            'macd': _sanitize(indicators.get('macd')),
            'atr_pct': _sanitize(indicators.get('atr_pct')),
            'atr_raw': _sanitize(indicators.get('atr_raw')),
            'adx': _sanitize(indicators.get('adx')),
            'score': int(_sanitize(score) or 50),
            'bias': bias,
            'signals': signals,
            'oi_buildup': oi_data.get('buildup') if oi_data else None,
            'oi_change_pct': _sanitize(oi_data.get('oi_change_pct')) if oi_data else None,
            'rs_vs_nifty': _sanitize(rs_vs_nifty),
            'sector': sector_info.get('sector') if sector_info else None,
            'sector_aligned': sector_info.get('aligned') if sector_info else None,
        }

    except Exception as e:
        logger.error(f"Error processing {ticker}: {e}")
        return None


def fetch_all_stocks():
    """Fetch and process all stocks in parallel (enhanced with sector + NIFTY data)"""
    stock_list = get_stock_list()
    stocks = []
    logger.info(f"Starting scan of {len(stock_list)} stocks...")

    # Pre-fetch shared data (sector trends + NIFTY change) once for all stocks
    sector_trends = {}
    nifty_change_pct = None
    provider = get_kite_provider()
    if provider and provider.is_initialized:
        try:
            from screener.sector_data import fetch_sector_trends
            sector_trends = fetch_sector_trends(provider)
            if sector_trends:
                logger.info(f"Sector trends loaded: {len(sector_trends)} sectors")
        except Exception as e:
            logger.warning(f"Sector trend fetch failed: {e}")

        try:
            nifty_change_pct = provider.get_nifty_change_pct()
            if nifty_change_pct is not None:
                logger.info(f"NIFTY 50 change: {nifty_change_pct:+.2f}%")
        except Exception as e:
            logger.warning(f"NIFTY change fetch failed: {e}")

    # Use 3 workers to respect Kite historical-data rate limit (3 req/sec)
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {
            executor.submit(process_single_stock, t, sector_trends, nifty_change_pct): t
            for t in stock_list
        }
        for future in as_completed(futures):
            ticker = futures[future]
            try:
                result = future.result()
                if result:
                    stocks.append(result)
                    logger.info(f"Processed {ticker}: {result['bias']} (Score: {result['score']})")
            except Exception as e:
                logger.error(f"Failed {ticker}: {e}")

    # Sort by score descending
    stocks.sort(key=lambda x: x['score'], reverse=True)

    # Calculate summary
    bullish = sum(1 for s in stocks if s['bias'] == 'BULLISH')
    bearish = sum(1 for s in stocks if s['bias'] == 'BEARISH')
    neutral = sum(1 for s in stocks if s['bias'] == 'NEUTRAL')
    avg_score = round(sum(s['score'] for s in stocks) / len(stocks), 1) if stocks else 0

    summary = {
        'scanned': len(stocks),
        'bullish': bullish,
        'bearish': bearish,
        'neutral': neutral,
        'avg_score': avg_score,
    }

    with _lock:
        _cache['stocks'] = stocks
        _cache['summary'] = summary
        _cache['last_updated'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    logger.info(f"Scan complete: {len(stocks)} stocks | B:{bullish} Be:{bearish} N:{neutral} | Avg:{avg_score}")
    return stocks, summary


def get_cached_stocks():
    """Get cached stock data"""
    with _lock:
        return _cache['stocks'], _cache['summary'], _cache['last_updated']

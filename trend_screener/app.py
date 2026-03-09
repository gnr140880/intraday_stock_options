"""
India Intraday Screener - Flask Application
Main entry point with API routes, background data fetching, and auto-trading engine.
"""
import os
import sys
import json
import logging
import threading
import math
import atexit
from datetime import datetime

import numpy as np
from flask import Flask, render_template, jsonify, request
from flask.json.provider import DefaultJSONProvider
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.executors.pool import ThreadPoolExecutor

# Setup path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import REFRESH_INTERVAL_SEC, DATA_SOURCES, MARKET_OPEN_HOUR, MARKET_OPEN_MIN, MARKET_CLOSE_HOUR, MARKET_CLOSE_MIN
from screener.stock_data import fetch_all_stocks, get_cached_stocks
from screener.market_intel import fetch_all_market_intel, get_cached_market_intel
from screener.news_data import fetch_all_news, get_cached_news
from screener.kite_data import get_kite_provider
from screener.trading.trade_engine import get_trade_engine
from screener.trading.trading_config import MONITOR_INTERVAL_SEC

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler('screener.log', encoding='utf-8'),
    ]
)
logger = logging.getLogger(__name__)


# Custom JSON provider that safely handles numpy types and NaN
class _SafeEncoder(json.JSONEncoder):
    """Encoder that converts numpy types and NaN/Inf to null."""

    def default(self, o):
        if isinstance(o, np.integer):
            return int(o)
        if isinstance(o, np.floating):
            v = float(o)
            if math.isnan(v) or math.isinf(v):
                return None
            return v
        if isinstance(o, np.ndarray):
            return o.tolist()
        return super().default(o)

    def encode(self, o):
        return super().encode(self._clean(o))

    def _clean(self, o):
        if isinstance(o, (np.floating, float)):
            v = float(o)
            return None if (math.isnan(v) or math.isinf(v)) else v
        if isinstance(o, (np.integer,)):
            return int(o)
        if isinstance(o, dict):
            return {k: self._clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [self._clean(v) for v in o]
        return o


class SafeJSONProvider(DefaultJSONProvider):
    def dumps(self, obj, **kwargs):
        kwargs.setdefault("cls", _SafeEncoder)
        return json.dumps(obj, **kwargs)


app = Flask(__name__)
app.json_provider_class = SafeJSONProvider
app.json = SafeJSONProvider(app)
app.config['SECRET_KEY'] = 'india-intraday-screener-2026'

# Track if initial data load is complete
_initial_load_done = threading.Event()
_loading_status = {'status': 'initializing', 'message': 'Starting up...'}


def is_market_open():
    """Check if NSE market is currently open"""
    now = datetime.now()
    weekday = now.weekday()
    if weekday >= 5:  # Saturday, Sunday
        return False
    market_open = now.replace(hour=MARKET_OPEN_HOUR, minute=MARKET_OPEN_MIN, second=0)
    market_close = now.replace(hour=MARKET_CLOSE_HOUR, minute=MARKET_CLOSE_MIN, second=0)
    return market_open <= now <= market_close


def background_fetch_all():
    """Background job to fetch all data"""
    global _loading_status
    is_refresh = _initial_load_done.is_set()
    try:
        # Only show loading messages on the INITIAL load.
        # During scheduled refreshes, keep status 'ready' so the UI stays usable.
        if not is_refresh:
            _loading_status = {'status': 'loading', 'message': 'Fetching news...'}
        news, news_sentiment = fetch_all_news()

        if not is_refresh:
            _loading_status = {'status': 'loading', 'message': 'Fetching market intelligence...'}
        market_intel = fetch_all_market_intel(news_sentiment)

        if not is_refresh:
            _loading_status = {'status': 'loading', 'message': 'Scanning stocks...'}
        stocks, summary = fetch_all_stocks()

        # Evaluate signals for auto-trading (if enabled)
        try:
            engine = get_trade_engine()
            if engine and engine.auto_trade_enabled:
                engine.evaluate_signals(stocks)
        except Exception as e:
            logger.error(f"Trade engine signal evaluation error: {e}")

        _loading_status = {'status': 'ready', 'message': 'Data loaded successfully'}
        _initial_load_done.set()
        logger.info("Background fetch complete")
    except Exception as e:
        logger.error(f"Background fetch error: {e}")
        if not is_refresh:
            _loading_status = {'status': 'error', 'message': str(e)}
        _initial_load_done.set()  # Set anyway so UI can show error


# ===================== ROUTES =====================

@app.route('/')
def index():
    """Main page"""
    return render_template('index.html')


@app.route('/api/status')
def api_status():
    """Get loading status"""
    return jsonify({
        'status': _loading_status['status'],
        'message': _loading_status['message'],
        'market_open': is_market_open(),
    })


@app.route('/api/screener')
def api_screener():
    """Get stock screener data"""
    stocks, summary, last_updated = get_cached_stocks()

    # Apply filters from query params
    bias_filter = request.args.get('bias', 'All')
    min_score = int(request.args.get('min_score', 0))
    search = request.args.get('search', '').upper().strip()
    sort_by = request.args.get('sort', 'score')

    filtered = stocks[:]

    # Filter by bias
    if bias_filter and bias_filter != 'All':
        filtered = [s for s in filtered if s['bias'] == bias_filter.upper()]

    # Filter by min score
    if min_score > 0:
        filtered = [s for s in filtered if s['score'] >= min_score]

    # Filter by search
    if search:
        filtered = [s for s in filtered if search in s['ticker']]

    # Sort
    if sort_by == 'score':
        filtered.sort(key=lambda x: x['score'], reverse=True)
    elif sort_by == 'chg_pct':
        filtered.sort(key=lambda x: x['chg_pct'], reverse=True)
    elif sort_by == 'ticker':
        filtered.sort(key=lambda x: x['ticker'])
    elif sort_by == 'volume':
        filtered.sort(key=lambda x: x['vol_raw'], reverse=True)

    return jsonify({
        'stocks': filtered,
        'summary': summary,
        'last_updated': last_updated,
        'market_open': is_market_open(),
        'data_sources': DATA_SOURCES,
    })


@app.route('/api/market-intel')
def api_market_intel():
    """Get pre-market intelligence data"""
    data = get_cached_market_intel()
    return jsonify(data)


@app.route('/api/news')
def api_news():
    """Get market news"""
    news, sentiment_summary, last_updated = get_cached_news()

    # Filter by sentiment
    sentiment_filter = request.args.get('sentiment', '')
    if sentiment_filter and sentiment_filter.upper() in ('BULLISH', 'BEARISH', 'NEUTRAL'):
        news = [n for n in news if n['sentiment'] == sentiment_filter.upper()]

    return jsonify({
        'news': news,
        'sentiment_summary': sentiment_summary,
        'last_updated': last_updated,
        'sources': DATA_SOURCES,
    })


@app.route('/api/refresh', methods=['POST'])
def api_refresh():
    """Trigger a manual data refresh"""
    thread = threading.Thread(target=background_fetch_all, daemon=True)
    thread.start()
    return jsonify({'status': 'refresh_started'})


# ===================== TRADING ROUTES =====================

@app.route('/api/trading/status')
def api_trading_status():
    """Get trading engine status and dashboard data."""
    engine = get_trade_engine()
    return jsonify(engine.get_dashboard_state())


@app.route('/api/trading/positions')
def api_trading_positions():
    """Get all open and closed positions."""
    engine = get_trade_engine()
    return jsonify({
        'active_positions': engine.order_mgr.get_active_positions(),
        'all_positions': engine.order_mgr.get_all_positions(),
        'risk': engine.risk_mgr.get_status(),
        'trades': engine.risk_mgr.get_all_trades(),
    })


@app.route('/api/trading/toggle', methods=['POST'])
def api_trading_toggle():
    """Enable/disable auto-trading."""
    engine = get_trade_engine()
    data = request.get_json() or {}
    enabled = data.get('enabled', False)
    engine.auto_trade_enabled = bool(enabled)
    logger.info(f"Auto-trading {'ENABLED' if engine.auto_trade_enabled else 'DISABLED'} via API")
    return jsonify({'auto_trade_enabled': engine.auto_trade_enabled})


@app.route('/api/trading/config')
def api_trading_config():
    """Get current trading configuration."""
    from screener.trading import trading_config as tc
    return jsonify({
        'trading_mode': tc.TRADING_MODE,
        'capital': tc.DEFAULT_CAPITAL,
        'max_risk_per_trade_pct': tc.MAX_RISK_PER_TRADE_PCT,
        'max_portfolio_risk_pct': tc.MAX_PORTFOLIO_RISK_PCT,
        'max_concurrent': tc.MAX_CONCURRENT_POSITIONS,
        'entry_score_threshold': tc.ENTRY_SCORE_THRESHOLD,
        'min_strong_signals': tc.MIN_STRONG_SIGNALS,
        'delta_range': [tc.DELTA_MIN, tc.DELTA_MAX],
        'sl_atr_multiplier': tc.SL_ATR_MULTIPLIER,
        'target1_rr': tc.TARGET1_RR,
        'target2_rr': tc.TARGET2_RR,
        'tsl_breakeven_pct': tc.TSL_BREAKEVEN_TRIGGER_PCT,
        'monitor_interval': tc.MONITOR_INTERVAL_SEC,
        'max_orders_day': tc.MAX_ORDERS_PER_DAY,
        'auto_trade_enabled': tc.AUTO_TRADE_ENABLED,
    })


@app.route('/api/trading/square-off', methods=['POST'])
def api_trading_squareoff():
    """Manual square-off all positions."""
    engine = get_trade_engine()
    engine.square_off_all(reason="MANUAL_SQUAREOFF")
    return jsonify({'status': 'squared_off'})


@app.route('/api/trading/telegram-test', methods=['POST'])
def api_telegram_test():
    """Send a test Telegram message."""
    engine = get_trade_engine()
    result = engine.telegram.test()
    return jsonify(result)


@app.route('/api/trading/simulate', methods=['POST'])
def api_trading_simulate():
    """Run a historical replay simulation with Telegram alerts."""
    data = request.get_json() or {}
    sim_date = data.get('date', '')
    stocks = data.get('stocks', [])
    send_telegram = data.get('send_telegram', True)
    delay = data.get('delay', 0.5)

    if not sim_date:
        return jsonify({'error': 'date is required (YYYY-MM-DD)'}), 400
    if not stocks:
        return jsonify({'error': 'stocks list is required'}), 400

    # Run simulation in background thread so API returns immediately
    from screener.trading.replay_simulator import run_replay

    result_holder = {}

    def _run():
        result_holder['result'] = run_replay(
            sim_date=sim_date,
            stock_list=stocks,
            send_telegram=send_telegram,
            delay_between_bars=delay,
        )

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    thread.join(timeout=300)  # 5 min max

    if 'result' in result_holder:
        return jsonify(result_holder['result'])
    else:
        return jsonify({'error': 'Simulation timed out'}), 504


# ===================== MAIN =====================

if __name__ == '__main__':
    logger.info("=" * 60)
    logger.info("  INDIA INTRADAY SCREENER + AUTO TRADING - Starting up")
    logger.info("=" * 60)

    # Initialize Kite Connect
    kite = get_kite_provider()
    if kite and kite.is_initialized:
        fo_count = len(kite.get_fo_stock_list())
        logger.info(f"Kite Connect: CONNECTED ({fo_count} F&O stocks loaded)")
    else:
        logger.warning("Kite Connect: UNAVAILABLE - using fallback stock list + yfinance")

    # Initialize trade engine
    engine = get_trade_engine()
    logger.info(f"Trading mode: {engine.trading_mode.upper()} | "
                f"Auto-trade: {'ON' if engine.auto_trade_enabled else 'OFF'}")

    # Start initial data fetch in background
    init_thread = threading.Thread(target=background_fetch_all, daemon=True)
    init_thread.start()

    # Setup scheduler for periodic refresh
    executors = {'default': ThreadPoolExecutor(max_workers=4)}
    scheduler = BackgroundScheduler(executors=executors)
    scheduler.add_job(
        background_fetch_all,
        'interval',
        seconds=REFRESH_INTERVAL_SEC,
        id='data_refresh',
        max_instances=1,
        replace_existing=True,
    )

    # Trading position monitor (every 30 seconds)
    scheduler.add_job(
        engine.monitor_positions,
        'interval',
        seconds=MONITOR_INTERVAL_SEC,
        id='trade_monitor',
        max_instances=1,
        replace_existing=True,
    )
    logger.info(f"Trade monitor scheduled (every {MONITOR_INTERVAL_SEC}s)")

    scheduler.start()
    atexit.register(lambda: scheduler.shutdown(wait=False))

    logger.info(f"Auto-refresh every {REFRESH_INTERVAL_SEC} seconds")
    logger.info(f"Market status: {'OPEN' if is_market_open() else 'CLOSED'}")

    # Run Flask
    app.run(
        host='127.0.0.1',
        port=5000,
        debug=False,
        use_reloader=False,
    )

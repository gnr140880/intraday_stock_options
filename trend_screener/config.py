"""
Configuration for India Intraday Screener
"""
import os
from dotenv import load_dotenv

load_dotenv()

# Kite Connect settings (loaded from .env)
KITE_API_KEY = os.getenv('KITE_API_KEY', '')
KITE_API_SECRET = os.getenv('KITE_API_SECRET', '')
KITE_ACCESS_TOKEN = os.getenv('KITE_ACCESS_TOKEN', '')

# Stock universe: 'kite_fo' (F&O stocks from Kite), 'kite_all' (all NSE), or 'fallback'
STOCK_UNIVERSE = os.getenv('STOCK_UNIVERSE', 'kite_fo')

# Fallback stock list used when Kite Connect is unavailable
FALLBACK_NSE_STOCKS = [
    'RELIANCE', 'TCS', 'INFY', 'HDFCBANK', 'ICICIBANK', 'SBIN', 'BHARTIARTL',
    'WIPRO', 'HCLTECH', 'LT', 'TATAMOTORS', 'TATASTEEL', 'MARUTI', 'BAJFINANCE',
    'AXISBANK', 'KOTAKBANK', 'TITAN', 'ADANIENT', 'HINDALCO', 'JSWSTEEL',
    'NTPC', 'POWERGRID', 'ONGC', 'COALINDIA', 'BPCL', 'IOC',
    'RVNL', 'IEX', 'SIEMENS', 'PETRONET', 'IDFCFIRSTB', 'CONCOR', 'BANKBARODA',
    'HAL', 'INOXWIND', 'INDHOTEL', 'LODHA', 'SUZLON', 'GAIL', 'VEDL',
    'BHEL', 'ZEEL', 'DLF', 'TATAPOWER', 'PNB', 'IRCTC', 'NHPC',
    'DRREDDY', 'SUNPHARMA', 'DIVISLAB'
]

# India ADR mappings {US_TICKER: NSE_TICKER}
INDIA_ADRS = {
    'YTRA': {'nse': 'YATRA', 'name': 'Yatra Online'},
    'SIFY': {'nse': 'SIFY', 'name': 'Sify Technologies'},
    'MMYT': {'nse': 'MMYT', 'name': 'MakeMyTrip'},
    'INFY': {'nse': 'INFY', 'name': 'Infosys'},
    'WIT': {'nse': 'WIPRO', 'name': 'Wipro'},
    'HDB': {'nse': 'HDFCBANK', 'name': 'HDFC Bank'},
    'RDY': {'nse': 'DRREDDY', 'name': 'Dr. Reddys'},
    'IBN': {'nse': 'ICICIBANK', 'name': 'ICICI Bank'},
}

# Global indices {Display_Name: (yfinance_ticker, region, is_live_eligible)}
GLOBAL_INDICES = {
    # India
    'NIFTY 50': ('^NSEI', 'INDIA', True),
    'SENSEX': ('^BSESN', 'INDIA', True),
    'NIFTY BANK': ('^NSEBANK', 'INDIA', True),
    # US
    'S&P 500': ('^GSPC', 'US', True),
    'DOW JONES': ('^DJI', 'US', True),
    'NASDAQ': ('^IXIC', 'US', True),
    # Asia
    'NIKKEI 225': ('^N225', 'ASIA', False),
    'HANG SENG': ('^HSI', 'ASIA', False),
    'KOSPI': ('^KS11', 'ASIA', False),
    'STRAITS TIMES': ('^STI', 'ASIA', False),
    'TAIWAN TAIEX': ('^TWII', 'ASIA', False),
    'SHANGHAI': ('000001.SS', 'ASIA', False),
    # Europe
    'FTSE 100': ('^FTSE', 'EUROPE', False),
    'DAX': ('^GDAXI', 'EUROPE', False),
}

# RSS News feeds
RSS_FEEDS = {
    'Economic Times': 'https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms',
    'Moneycontrol': 'https://www.moneycontrol.com/rss/marketreports.xml',
    'Livemint': 'https://www.livemint.com/rss/markets',
}

# Data sources display
DATA_SOURCES = [
    'Kite Connect (Live Quotes + Historical Candles)',
    'Kite Instruments (F&O Stock Discovery)',
    'NSE India (FII/DII Data)',
    'yfinance (Global Indices / VIX / Fallback)',
    'Moneycontrol RSS',
    'Economic Times RSS',
    'Livemint RSS',
]

# Screener settings
SCREENER_INTERVAL = '1m'        # Candle interval
ORB_MINUTES = 5                 # Opening Range Breakout window (minutes)
REFRESH_INTERVAL_SEC = 300       # Auto-refresh interval (5 min — scan of ~200 F&O stocks takes ~3 min)
MARKET_OPEN_HOUR = 9
MARKET_OPEN_MIN = 15
MARKET_CLOSE_HOUR = 15
MARKET_CLOSE_MIN = 30

# Sentiment keywords
BULLISH_KEYWORDS = [
    'rally', 'surge', 'gain', 'rise', 'jump', 'soar', 'bull', 'bullish',
    'buy', 'upgrade', 'upside', 'positive', 'growth', 'record high',
    'breakout', 'recovery', 'boom', 'strong', 'outperform', 'optimism',
    'up', 'higher', 'advance', 'profit', 'dividend', 'buyback'
]

BEARISH_KEYWORDS = [
    'fall', 'drop', 'decline', 'crash', 'plunge', 'bear', 'bearish',
    'sell', 'downgrade', 'downside', 'negative', 'loss', 'record low',
    'breakdown', 'correction', 'bust', 'weak', 'underperform', 'pessimism',
    'down', 'lower', 'retreat', 'deficit', 'debt', 'risk', 'fear',
    'slump', 'tumble', 'unlikely'
]

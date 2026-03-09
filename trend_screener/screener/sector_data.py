"""
Sector Correlation Module
Maps F&O stocks to NIFTY sectoral indices and checks sector trend alignment.
"""
import logging
import threading
import time as _time

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ #
#  Stock → Sector Mapping (covers major F&O stocks)
# ------------------------------------------------------------------ #

SECTOR_MAP = {
    # Banking & Financial
    "HDFCBANK": "BANK", "ICICIBANK": "BANK", "SBIN": "BANK", "KOTAKBANK": "BANK",
    "AXISBANK": "BANK", "BANKBARODA": "BANK", "INDUSINDBK": "BANK", "PNB": "BANK",
    "IDFCFIRSTB": "BANK", "FEDERALBNK": "BANK", "AUBANK": "BANK", "BANDHANBNK": "BANK",
    "CANBK": "BANK", "UNIONBANK": "BANK",
    "BAJFINANCE": "FINANCE", "BAJAJFINSV": "FINANCE", "CHOLAFIN": "FINANCE",
    "SHRIRAMFIN": "FINANCE", "MUTHOOTFIN": "FINANCE", "MANAPPURAM": "FINANCE",
    "SBILIFE": "FINANCE", "HDFCLIFE": "FINANCE", "ICICIPRULI": "FINANCE",
    "ICICIGI": "FINANCE", "SBICARD": "FINANCE", "MFSL": "FINANCE",
    "LICHSGFIN": "FINANCE", "PEL": "FINANCE",

    # IT
    "TCS": "IT", "INFY": "IT", "WIPRO": "IT", "HCLTECH": "IT", "TECHM": "IT",
    "LTIM": "IT", "MPHASIS": "IT", "COFORGE": "IT", "PERSISTENT": "IT",
    "LTTS": "IT", "OFSS": "IT",

    # Pharma & Healthcare
    "SUNPHARMA": "PHARMA", "DRREDDY": "PHARMA", "CIPLA": "PHARMA",
    "DIVISLAB": "PHARMA", "APOLLOHOSP": "PHARMA", "BIOCON": "PHARMA",
    "LUPIN": "PHARMA", "AUROPHARMA": "PHARMA", "TORNTPHARM": "PHARMA",
    "ALKEM": "PHARMA", "IPCALAB": "PHARMA", "LAURUSLABS": "PHARMA",
    "GRANULES": "PHARMA", "MAXHEALTH": "PHARMA", "FORTIS": "PHARMA",
    "ZYDUSLIFE": "PHARMA",

    # Auto
    "MARUTI": "AUTO", "TATAMOTORS": "AUTO", "M&M": "AUTO", "BAJAJ-AUTO": "AUTO",
    "EICHERMOT": "AUTO", "HEROMOTOCO": "AUTO", "ASHOKLEY": "AUTO",
    "TVSMOTOR": "AUTO", "BHARATFORG": "AUTO", "BALKRISIND": "AUTO",
    "MRF": "AUTO", "MOTHERSON": "AUTO", "EXIDEIND": "AUTO", "BOSCHLTD": "AUTO",

    # Metal & Mining
    "TATASTEEL": "METAL", "JSWSTEEL": "METAL", "HINDALCO": "METAL",
    "VEDL": "METAL", "COALINDIA": "METAL", "NMDC": "METAL",
    "SAIL": "METAL", "NATIONALUM": "METAL", "JINDALSTEL": "METAL",
    "APLAPOLLO": "METAL",

    # Energy & Oil
    "RELIANCE": "ENERGY", "ONGC": "ENERGY", "BPCL": "ENERGY", "IOC": "ENERGY",
    "GAIL": "ENERGY", "NTPC": "ENERGY", "POWERGRID": "ENERGY", "TATAPOWER": "ENERGY",
    "ADANIGREEN": "ENERGY", "ADANIPORTS": "ENERGY", "PETRONET": "ENERGY",
    "IGL": "ENERGY", "MGL": "ENERGY", "GUJGASLTD": "ENERGY",

    # FMCG
    "HINDUNILVR": "FMCG", "ITC": "FMCG", "NESTLEIND": "FMCG",
    "BRITANNIA": "FMCG", "DABUR": "FMCG", "MARICO": "FMCG",
    "GODREJCP": "FMCG", "COLPAL": "FMCG", "TATACONSUM": "FMCG",
    "UBL": "FMCG", "MCDOWELL-N": "FMCG", "VBL": "FMCG",
    "EMAMILTD": "FMCG", "PIDILITIND": "FMCG",

    # Infra & Realty
    "LT": "INFRA", "ULTRACEMCO": "INFRA", "GRASIM": "INFRA",
    "SHREECEM": "INFRA", "AMBUJACEM": "INFRA", "ACC": "INFRA",
    "DLF": "REALTY", "GODREJPROP": "REALTY", "OBEROIRLTY": "REALTY",
    "PRESTIGE": "REALTY", "PHOENIXLTD": "REALTY", "BRIGADE": "REALTY",
    "LODHA": "REALTY",

    # Telecom & Media
    "BHARTIARTL": "TELECOM", "IDEA": "TELECOM", "ZEEL": "MEDIA",
    "PVR": "MEDIA",

    # Cement (subset of infra, explicitly mapped)
    "RAMCOCEM": "INFRA", "DALBHARAT": "INFRA",

    # Miscellaneous large caps
    "TITAN": "CONSUMER", "PAGEIND": "CONSUMER", "HAVELLS": "CONSUMER",
    "VOLTAS": "CONSUMER", "CROMPTON": "CONSUMER", "WHIRLPOOL": "CONSUMER",
    "DIXON": "CONSUMER", "ABB": "CAPITAL_GOODS", "SIEMENS": "CAPITAL_GOODS",
    "BEL": "CAPITAL_GOODS", "HAL": "CAPITAL_GOODS", "BHEL": "CAPITAL_GOODS",
    "HINDPETRO": "ENERGY", "RECLTD": "FINANCE", "PFC": "FINANCE",
    "IRCTC": "CONSUMER", "INDIGO": "CONSUMER", "CONCOR": "INFRA",
}

# NIFTY Sectoral Index symbols (NSE)
SECTOR_INDEX_MAP = {
    "BANK": "NIFTY BANK",
    "FINANCE": "NIFTY FIN SERVICE",
    "IT": "NIFTY IT",
    "PHARMA": "NIFTY PHARMA",
    "AUTO": "NIFTY AUTO",
    "METAL": "NIFTY METAL",
    "ENERGY": "NIFTY ENERGY",
    "FMCG": "NIFTY FMCG",
    "REALTY": "NIFTY REALTY",
    "INFRA": "NIFTY INFRA",
    "MEDIA": "NIFTY MEDIA",
    "CONSUMER": "NIFTY CONSUMPTION",
    "CAPITAL_GOODS": "NIFTY INFRA",
    "TELECOM": "NIFTY IT",  # Closest proxy
}


# ------------------------------------------------------------------ #
#  Sector Trend Cache (refreshed every 1 min – live data)
# ------------------------------------------------------------------ #

_sector_cache = {
    "data": {},       # sector_name -> {"change_pct": float, "trending": "UP"/"DOWN"/"FLAT"}
    "timestamp": 0,
}
_sector_lock = threading.Lock()
_CACHE_TTL = 60  # 1 minute


def fetch_sector_trends(kite_provider) -> dict:
    """
    Fetch current change% for all sectoral indices.
    Returns dict: sector_name -> {"change_pct": ..., "trending": "UP"/"DOWN"/"FLAT"}
    """
    global _sector_cache

    with _sector_lock:
        if _time.time() - _sector_cache["timestamp"] < _CACHE_TTL and _sector_cache["data"]:
            return _sector_cache["data"]

    if not kite_provider or not kite_provider.is_initialized:
        return {}

    # Build unique index symbols to fetch
    unique_indices = set(SECTOR_INDEX_MAP.values())
    index_symbols = [f"NSE:{idx}" for idx in unique_indices]

    try:
        quotes = kite_provider.kite.quote(index_symbols)
    except Exception as e:
        logger.error(f"Error fetching sector index quotes: {e}")
        return _sector_cache.get("data", {})

    index_change = {}
    for idx_name in unique_indices:
        key = f"NSE:{idx_name}"
        q = quotes.get(key, {})
        ohlc = q.get("ohlc", {})
        ltp = q.get("last_price", 0)
        prev_close = ohlc.get("close", 0)
        if ltp and prev_close:
            change = round((ltp - prev_close) / prev_close * 100, 2)
        else:
            change = 0.0
        index_change[idx_name] = change

    # Map sectors to trends
    result = {}
    for sector, idx_name in SECTOR_INDEX_MAP.items():
        change = index_change.get(idx_name, 0.0)
        if change > 0.5:
            trend = "UP"
        elif change < -0.5:
            trend = "DOWN"
        else:
            trend = "FLAT"
        result[sector] = {"change_pct": change, "trending": trend}

    with _sector_lock:
        _sector_cache["data"] = result
        _sector_cache["timestamp"] = _time.time()

    return result


def get_stock_sector(ticker: str) -> str:
    """Get sector for a stock ticker. Returns empty string if unknown."""
    return SECTOR_MAP.get(ticker, "")


def check_sector_alignment(ticker: str, bias: str, sector_trends: dict) -> dict:
    """
    Check if the stock's bias aligns with its sector trend.

    Returns:
        {"sector": str, "sector_trend": "UP"/"DOWN"/"FLAT",
         "sector_change_pct": float, "aligned": bool}
    """
    sector = get_stock_sector(ticker)
    if not sector or sector not in sector_trends:
        return {"sector": sector or "UNKNOWN", "sector_trend": "UNKNOWN",
                "sector_change_pct": 0, "aligned": False}

    trend_data = sector_trends[sector]
    trend = trend_data["trending"]
    change = trend_data["change_pct"]

    # Check alignment
    if bias == "BULLISH" and trend == "UP":
        aligned = True
    elif bias == "BEARISH" and trend == "DOWN":
        aligned = True
    else:
        aligned = False

    return {
        "sector": sector,
        "sector_trend": trend,
        "sector_change_pct": change,
        "aligned": aligned,
    }

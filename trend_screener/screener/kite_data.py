"""
Kite Connect Data Provider
Handles connection to Zerodha Kite Connect API for live market data,
instrument discovery, and historical candle data.
"""
import os
import time
import logging
import threading
import pandas as pd
from datetime import datetime, timedelta

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

# Singleton
_kite_provider = None
_kite_lock = threading.Lock()


class _RateLimiter:
    """Simple rate limiter for Kite API (max 3 historical requests/sec)"""

    def __init__(self, max_per_second=3):
        self.min_interval = 1.0 / max_per_second
        self.last_call = 0.0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.time()
            elapsed = now - self.last_call
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
            self.last_call = time.time()


class KiteDataProvider:
    """
    Provides live market data via Zerodha Kite Connect.

    - Discovers F&O-eligible stocks from NSE/NFO instrument lists
    - Fetches historical OHLCV candle data (minute / day)
    - Fetches real-time quotes and LTP
    - Rate-limits historical requests to stay within Kite API limits
    """

    def __init__(self):
        from kiteconnect import KiteConnect

        api_key = os.getenv("KITE_API_KEY")
        access_token = os.getenv("KITE_ACCESS_TOKEN")

        if not api_key or not access_token:
            raise ValueError("KITE_API_KEY and KITE_ACCESS_TOKEN must be set in .env")

        self.kite = KiteConnect(api_key=api_key)
        self.kite.set_access_token(access_token)

        self._nse_instruments = {}   # symbol -> {token, name, ...}
        self._fo_symbols = set()     # F&O eligible symbols
        self._nfo_instruments = []   # Full list of NFO instruments (options + futures)
        self._initialized = False
        self._rate_limiter = _RateLimiter(max_per_second=3)
        self._trading_mode = os.getenv("TRADING_MODE", "paper")

    # ------------------------------------------------------------------ #
    #  Initialisation
    # ------------------------------------------------------------------ #

    def initialize(self):
        """Load instruments from Kite and build symbol maps."""
        try:
            logger.info("Loading Kite Connect instruments...")

            # NSE equity instruments
            nse_instruments = self.kite.instruments("NSE")
            for inst in nse_instruments:
                if inst["instrument_type"] == "EQ":
                    self._nse_instruments[inst["tradingsymbol"]] = {
                        "token": inst["instrument_token"],
                        "name": inst["name"],
                        "lot_size": inst.get("lot_size", 1),
                        "tick_size": inst.get("tick_size", 0.05),
                        "exchange": "NSE",
                    }

            # NFO instruments → unique underlying symbols (F&O stocks)
            nfo_instruments = self.kite.instruments("NFO")
            self._nfo_instruments = nfo_instruments  # Cache full list for option chain
            seen = set()
            for inst in nfo_instruments:
                if inst["instrument_type"] == "FUT" and inst["segment"] == "NFO-FUT":
                    sym = inst["name"]
                    if sym not in seen and sym in self._nse_instruments:
                        self._fo_symbols.add(sym)
                        seen.add(sym)

            self._initialized = True
            nfo_opt_count = sum(1 for i in nfo_instruments
                                if i.get("instrument_type") in ("CE", "PE"))
            logger.info(
                f"Kite instruments loaded: {len(self._nse_instruments)} NSE equities, "
                f"{len(self._fo_symbols)} F&O stocks, {nfo_opt_count} NFO options"
            )
            return True

        except Exception as e:
            logger.error(f"Failed to initialise Kite instruments: {e}")
            return False

    # ------------------------------------------------------------------ #
    #  Stock lists
    # ------------------------------------------------------------------ #

    def get_fo_stock_list(self):
        """Return sorted list of F&O-eligible stock symbols."""
        if not self._initialized:
            self.initialize()
        return sorted(self._fo_symbols)

    def get_all_nse_symbols(self):
        """Return all NSE equity symbols."""
        if not self._initialized:
            self.initialize()
        return sorted(self._nse_instruments.keys())

    # ------------------------------------------------------------------ #
    #  Instrument helpers
    # ------------------------------------------------------------------ #

    def get_instrument_token(self, symbol):
        """Get instrument token for *symbol*."""
        inst = self._nse_instruments.get(symbol)
        return inst["token"] if inst else None

    # ------------------------------------------------------------------ #
    #  Historical data
    # ------------------------------------------------------------------ #

    def get_historical_data(self, symbol, from_date, to_date, interval="minute"):
        """
        Fetch historical candle data from Kite Connect.

        Returns a DataFrame with columns: Open, High, Low, Close, Volume
        indexed by a DatetimeIndex — same shape as yfinance output.
        """
        from kiteconnect.exceptions import TokenException

        token = self.get_instrument_token(symbol)
        if not token:
            logger.warning(f"No instrument token found for {symbol}")
            return pd.DataFrame()

        self._rate_limiter.wait()

        try:
            data = self.kite.historical_data(
                instrument_token=token,
                from_date=from_date,
                to_date=to_date,
                interval=interval,
            )
            if not data:
                return pd.DataFrame()

            df = pd.DataFrame(data)
            df.set_index("date", inplace=True)
            df.index = pd.to_datetime(df.index)
            df.rename(
                columns={
                    "open": "Open",
                    "high": "High",
                    "low": "Low",
                    "close": "Close",
                    "volume": "Volume",
                },
                inplace=True,
            )
            # Drop OI column if present
            if "oi" in df.columns:
                df.drop(columns=["oi"], inplace=True)
            return df

        except TokenException:
            logger.error(
                "Kite access token expired or invalid. "
                "Please re-authenticate and update KITE_ACCESS_TOKEN in .env"
            )
            self._initialized = False
            return pd.DataFrame()
        except Exception as e:
            logger.error(f"Error fetching historical data for {symbol}: {e}")
            return pd.DataFrame()

    # ------------------------------------------------------------------ #
    #  Real-time data
    # ------------------------------------------------------------------ #

    def get_quote(self, symbols):
        """
        Get full quotes for a list of symbols.

        Returns dict keyed by 'NSE:SYMBOL' with OHLC, volume, etc.
        """
        from kiteconnect.exceptions import TokenException

        try:
            instruments = [f"NSE:{s}" for s in symbols]
            quotes = {}
            batch_size = 500
            for i in range(0, len(instruments), batch_size):
                batch = instruments[i : i + batch_size]
                batch_quotes = self.kite.quote(batch)
                quotes.update(batch_quotes)
            return quotes
        except TokenException:
            logger.error("Kite access token expired during quote fetch.")
            self._initialized = False
            return {}
        except Exception as e:
            logger.error(f"Error fetching quotes: {e}")
            return {}

    def get_ltp(self, symbols):
        """Get last traded price for a list of symbols."""
        from kiteconnect.exceptions import TokenException

        try:
            instruments = [f"NSE:{s}" for s in symbols]
            ltp_data = {}
            batch_size = 500
            for i in range(0, len(instruments), batch_size):
                batch = instruments[i : i + batch_size]
                batch_ltp = self.kite.ltp(batch)
                ltp_data.update(batch_ltp)
            return ltp_data
        except TokenException:
            logger.error("Kite access token expired during LTP fetch.")
            self._initialized = False
            return {}
        except Exception as e:
            logger.error(f"Error fetching LTP: {e}")
            return {}

    # ------------------------------------------------------------------ #
    #  NFO Option Instruments
    # ------------------------------------------------------------------ #

    def get_nfo_option_instruments(self, underlying):
        """
        Get all NFO option instruments for a given underlying stock.
        Returns list of dicts with: tradingsymbol, instrument_token, strike,
        instrument_type (CE/PE), expiry, lot_size, tick_size, name
        """
        from datetime import date as _date

        if not self._initialized:
            self.initialize()

        today = _date.today()
        results = []
        for inst in self._nfo_instruments:
            if inst.get("name") != underlying:
                continue
            if inst.get("instrument_type") not in ("CE", "PE"):
                continue
            expiry = inst.get("expiry")
            if expiry and hasattr(expiry, "date"):
                expiry = expiry.date()
            if expiry and expiry < today:
                continue
            results.append({
                "tradingsymbol": inst["tradingsymbol"],
                "instrument_token": inst["instrument_token"],
                "strike": float(inst.get("strike", 0)),
                "instrument_type": inst["instrument_type"],
                "expiry": expiry,
                "lot_size": inst.get("lot_size", 1),
                "tick_size": inst.get("tick_size", 0.05),
                "name": inst.get("name", ""),
            })
        return results

    def get_option_ltp(self, nfo_symbols):
        """
        Get LTP for NFO instruments.
        nfo_symbols: list of strings like ['NFO:RELIANCE24MAR2800CE']
        Returns dict keyed by symbol with {'last_price': ...}
        """
        from kiteconnect.exceptions import TokenException

        if not nfo_symbols:
            return {}
        try:
            ltp_data = {}
            batch_size = 500
            for i in range(0, len(nfo_symbols), batch_size):
                batch = nfo_symbols[i:i + batch_size]
                batch_ltp = self.kite.ltp(batch)
                ltp_data.update(batch_ltp)
            return ltp_data
        except TokenException:
            logger.error("Kite access token expired during option LTP fetch.")
            self._initialized = False
            return {}
        except Exception as e:
            logger.error(f"Error fetching option LTP: {e}")
            return {}

    # ------------------------------------------------------------------ #
    #  Order Placement (Paper + Live)
    # ------------------------------------------------------------------ #

    def place_order(self, tradingsymbol, exchange, transaction_type, quantity,
                    order_type="MARKET", product="MIS", price=None,
                    trigger_price=None, tag="AutoTrade"):
        """
        Place order via Kite Connect.
        In paper mode, returns simulated order ID.
        """
        from kiteconnect.exceptions import TokenException

        if self._trading_mode == "paper":
            order_id = f"PAPER_{datetime.now().strftime('%H%M%S%f')}"
            logger.info(f"[PAPER] Order: {transaction_type} {tradingsymbol} x{quantity} "
                        f"@ {order_type} | id={order_id}")
            return {"order_id": order_id, "paper_trade": True}

        try:
            params = {
                "tradingsymbol": tradingsymbol,
                "exchange": exchange,
                "transaction_type": transaction_type,
                "quantity": quantity,
                "order_type": order_type,
                "product": product,
                "variety": "regular",
                "tag": tag,
            }
            if price is not None:
                params["price"] = price
            if trigger_price is not None:
                params["trigger_price"] = trigger_price

            order_id = self.kite.place_order(**params)
            logger.info(f"[LIVE] Order placed: {transaction_type} {tradingsymbol} "
                        f"x{quantity} | id={order_id}")
            return {"order_id": order_id, "paper_trade": False}
        except TokenException:
            logger.error("Kite token expired during order placement.")
            self._initialized = False
            return None
        except Exception as e:
            logger.error(f"Order placement failed: {e}")
            return None

    def place_sl_order(self, tradingsymbol, exchange, transaction_type,
                       quantity, trigger_price, product="MIS", tag="AutoSL"):
        """Place SL-M (stop-loss market) order."""
        from kiteconnect.exceptions import TokenException

        if self._trading_mode == "paper":
            order_id = f"PAPER_SL_{datetime.now().strftime('%H%M%S%f')}"
            logger.info(f"[PAPER] SL-M Order: {transaction_type} {tradingsymbol} "
                        f"x{quantity} trigger={trigger_price} | id={order_id}")
            return {"order_id": order_id, "paper_trade": True}

        try:
            order_id = self.kite.place_order(
                tradingsymbol=tradingsymbol,
                exchange=exchange,
                transaction_type=transaction_type,
                quantity=quantity,
                order_type="SL-M",
                trigger_price=trigger_price,
                product=product,
                variety="regular",
                tag=tag,
            )
            logger.info(f"[LIVE] SL-M placed: {tradingsymbol} trigger={trigger_price} | id={order_id}")
            return {"order_id": order_id, "paper_trade": False}
        except TokenException:
            logger.error("Kite token expired during SL order.")
            self._initialized = False
            return None
        except Exception as e:
            logger.error(f"SL order failed: {e}")
            return None

    def cancel_order(self, order_id):
        """Cancel an order by order_id."""
        if self._trading_mode == "paper" or (isinstance(order_id, str) and order_id.startswith("PAPER")):
            logger.info(f"[PAPER] Cancel order: {order_id}")
            return {"status": "cancelled", "paper_trade": True}

        try:
            self.kite.cancel_order(variety="regular", order_id=order_id)
            logger.info(f"[LIVE] Order cancelled: {order_id}")
            return {"status": "cancelled"}
        except Exception as e:
            logger.error(f"Cancel order failed ({order_id}): {e}")
            return None

    # ------------------------------------------------------------------ #
    #  Status
    # ------------------------------------------------------------------ #

    @property
    def is_initialized(self):
        return self._initialized

    # ------------------------------------------------------------------ #
    #  OI Data (Futures) for buildup analysis
    # ------------------------------------------------------------------ #

    def get_oi_buildup(self, symbol):
        """
        Fetch OI data for the nearest-month futures contract.
        Returns dict: {oi_current, oi_prev, oi_change_pct, price_change_pct, buildup}
        buildup: 'LONG_BUILDUP', 'SHORT_BUILDUP', 'SHORT_COVERING', 'LONG_UNWINDING', None
        """
        from kiteconnect.exceptions import TokenException
        from datetime import date as _date

        if not self._initialized:
            self.initialize()

        # Find nearest-month futures instrument
        today = _date.today()
        fut_instruments = [
            i for i in self._nfo_instruments
            if i.get("name") == symbol
            and i.get("instrument_type") == "FUT"
            and i.get("segment") == "NFO-FUT"
            and i.get("expiry") and i["expiry"] >= today
        ]
        if not fut_instruments:
            return None

        fut_instruments.sort(key=lambda x: x["expiry"])
        fut = fut_instruments[0]
        token = fut["instrument_token"]

        self._rate_limiter.wait()
        try:
            from_dt = today - timedelta(days=5)
            to_dt = today + timedelta(days=1)
            data = self.kite.historical_data(
                instrument_token=token,
                from_date=from_dt,
                to_date=to_dt,
                interval="day",
                oi=True,
            )
            if not data or len(data) < 2:
                return None

            current = data[-1]
            previous = data[-2]

            oi_current = current.get("oi", 0)
            oi_prev = previous.get("oi", 0)
            price_current = current.get("close", 0)
            price_prev = previous.get("close", 0)

            oi_change_pct = round((oi_current - oi_prev) / oi_prev * 100, 2) if oi_prev > 0 else 0
            price_change_pct = round((price_current - price_prev) / price_prev * 100, 2) if price_prev > 0 else 0

            # Determine OI buildup type
            if oi_change_pct > 2 and price_change_pct > 0.5:
                buildup = "LONG_BUILDUP"
            elif oi_change_pct > 2 and price_change_pct < -0.5:
                buildup = "SHORT_BUILDUP"
            elif oi_change_pct < -2 and price_change_pct > 0.5:
                buildup = "SHORT_COVERING"
            elif oi_change_pct < -2 and price_change_pct < -0.5:
                buildup = "LONG_UNWINDING"
            else:
                buildup = None

            return {
                "oi_current": oi_current,
                "oi_prev": oi_prev,
                "oi_change_pct": oi_change_pct,
                "price_change_pct": price_change_pct,
                "buildup": buildup,
            }

        except TokenException:
            logger.error("Kite token expired during OI fetch.")
            self._initialized = False
            return None
        except Exception as e:
            logger.error(f"Error fetching OI for {symbol}: {e}")
            return None

    # ------------------------------------------------------------------ #
    #  NIFTY 50 change % (for relative strength)
    # ------------------------------------------------------------------ #

    _nifty_cache = {"change_pct": None, "timestamp": None}

    def get_nifty_change_pct(self):
        """Get NIFTY 50 intraday change %. Cached for 1 minute (live data)."""
        import time as _time

        # Return cached if fresh (within 1 min)
        if (self._nifty_cache["timestamp"] and
                _time.time() - self._nifty_cache["timestamp"] < 60 and
                self._nifty_cache["change_pct"] is not None):
            return self._nifty_cache["change_pct"]

        try:
            # NIFTY 50 index token: NSE:NIFTY 50
            quote = self.kite.quote(["NSE:NIFTY 50"])
            nifty_data = quote.get("NSE:NIFTY 50", {})
            ohlc = nifty_data.get("ohlc", {})
            ltp = nifty_data.get("last_price", 0)
            prev_close = ohlc.get("close", 0)

            if ltp and prev_close:
                change_pct = round((ltp - prev_close) / prev_close * 100, 2)
            else:
                change_pct = 0.0

            self._nifty_cache["change_pct"] = change_pct
            self._nifty_cache["timestamp"] = _time.time()
            return change_pct
        except Exception as e:
            logger.error(f"Error fetching NIFTY change: {e}")
            return 0.0


# ------------------------------------------------------------------ #
#  Module-level singleton accessor
# ------------------------------------------------------------------ #

def get_kite_provider():
    """Get (or create) the singleton KiteDataProvider instance."""
    global _kite_provider
    with _kite_lock:
        if _kite_provider is None:
            try:
                _kite_provider = KiteDataProvider()
                _kite_provider.initialize()
            except Exception as e:
                logger.error(f"Failed to create KiteDataProvider: {e}")
                return None
        return _kite_provider

"""
Improved Simple Trade Simulator for Demo/Testing

Enhancements:
- More accurate summary reporting
- Cleaner trade logging with consistent ticker handling
- Added total PnL statistics and win-rate
- More robust price parsing
"""

from typing import Optional, List, Dict


class TradeSimulator:
    def __init__(self):
        self.position: Optional[Dict[str, float]] = None
        self.last_direction: Optional[str] = None
        self.trade_history: List[Dict] = []

    # ---------------------------------------------------------------
    # ----------------------- PRICE PARSER ---------------------------
    # ---------------------------------------------------------------
    def _parse_price(self, price_str: Optional[str]) -> Optional[float]:
        """Convert price string to float, handling $, commas, and spaces."""
        if not price_str:
            return None
        try:
            clean = (
                str(price_str)
                .strip()
                .replace("$", "")
                .replace(",", "")
                .replace(" ", "")
            )
            return float(clean)
        except ValueError:
            return None

    # ---------------------------------------------------------------
    # ------------------------- SIGNAL -------------------------------
    # ---------------------------------------------------------------
    def on_signal(self, trend: str, price_str: Optional[str], ticker: Optional[str] = None, auto: bool = True) -> Dict:
        """Main signal handler for auto trading."""
        price = self._parse_price(price_str)
        if price is None:
            return self.summary()

        trend = trend.lower()

        if auto:
            if trend == "up" and self.position is None:
                self.buy(price, ticker)
            elif trend == "down" and self.position is not None:
                self.sell(price, ticker)

        return self.summary()

    # ---------------------------------------------------------------
    # -------------------------- BUY --------------------------------
    # ---------------------------------------------------------------
    def buy(self, price: float, ticker: Optional[str] = None) -> bool:
        """Open a long position if flat."""
        if self.position is not None:
            return False

        self.position = {
            "entry_price": price,
            "ticker": ticker or "UNKNOWN"
        }

        self.last_direction = "buy"
        self._log_trade("buy", price, self.position["ticker"])
        return True

    # ---------------------------------------------------------------
    # -------------------------- SELL -------------------------------
    # ---------------------------------------------------------------
    def sell(self, price: float, ticker: Optional[str] = None) -> bool:
        """Close long position and record profit."""
        if self.position is None:
            return False

        entry_price = self.position["entry_price"]
        entry_ticker = self.position["ticker"]

        profit = price - entry_price

        self.last_direction = "sell"
        self._log_trade("sell", price, entry_ticker, profit)

        self.position = None
        return True

    # ---------------------------------------------------------------
    # ---------------------- MANUAL TOGGLE ---------------------------
    # ---------------------------------------------------------------
    def manual_toggle(self, price_str: Optional[str], ticker: Optional[str] = None) -> Dict:
        price = self._parse_price(price_str)
        if price is None:
            return self.summary()

        if self.position is None:
            self.buy(price, ticker)
        else:
            self.sell(price, ticker)

        return self.summary()

    # ---------------------------------------------------------------
    # ------------------------ LOGGING -------------------------------
    # ---------------------------------------------------------------
    def _log_trade(self, direction: str, price: float, ticker: str, profit: Optional[float] = None):
        self.trade_history.append({
            "direction": direction,
            "price": price,
            "profit": profit,
            "ticker": ticker,
        })

    # ---------------------------------------------------------------
    # ------------------------ SUMMARY -------------------------------
    # ---------------------------------------------------------------
    def summary(self) -> Dict:
        """Return detailed summary of system state."""

        # last BUY
        last_buy = next((t for t in reversed(self.trade_history) if t["direction"] == "buy"), None)
        # last SELL
        last_sell = next((t for t in reversed(self.trade_history) if t["direction"] == "sell"), None)

        # PnL stats
        closed_profits = [t["profit"] for t in self.trade_history if t["profit"] is not None]
        total_pnl = sum(closed_profits) if closed_profits else 0
        wins = sum(1 for p in closed_profits if p > 0)
        losses = sum(1 for p in closed_profits if p <= 0)
        win_rate = (wins / len(closed_profits)) * 100 if closed_profits else 0

        return {
            "position": "long" if self.position else "flat",
            "current_entry_price": self.position["entry_price"] if self.position else None,
            "current_ticker": self.position["ticker"] if self.position else None,

            "last_buy_price": last_buy["price"] if last_buy else None,
            "last_sell_price": last_sell["price"] if last_sell else None,
            "last_profit": last_sell["profit"] if last_sell else None,
            "last_direction": self.last_direction,

            "total_pnl": total_pnl,
            "wins": wins,
            "losses": losses,
            "win_rate": round(win_rate, 2),

            "trade_history": self.trade_history.copy()
        }

"""Local technical indicator calculations for free-compat."""

from __future__ import annotations

from typing import Any

import pandas as pd


def _rows_to_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    frame = pd.DataFrame(rows or [])
    if frame.empty:
        return frame
    if "date" not in frame.columns and "time" in frame.columns:
        frame["date"] = pd.to_datetime(frame["time"], unit="ms", errors="coerce")
    else:
        frame["date"] = pd.to_datetime(frame["date"], format="mixed", errors="coerce")
    for column in ("open", "high", "low", "close", "volume"):
        if column in frame.columns:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        else:
            frame[column] = None
    frame = frame.dropna(subset=["date"]).sort_values("date")
    return frame


def _frame_to_output(frame: pd.DataFrame, indicator_fields: list[str]) -> list[dict[str, Any]]:
    if frame.empty:
        return []

    output: list[dict[str, Any]] = []
    for _, row in frame.iterrows():
        item = {
            "date": row["date"].strftime("%Y-%m-%d %H:%M:%S")
            if (row["date"].hour or row["date"].minute or row["date"].second)
            else row["date"].strftime("%Y-%m-%d"),
            "open": None if pd.isna(row["open"]) else round(float(row["open"]), 4),
            "high": None if pd.isna(row["high"]) else round(float(row["high"]), 4),
            "low": None if pd.isna(row["low"]) else round(float(row["low"]), 4),
            "close": None if pd.isna(row["close"]) else round(float(row["close"]), 4),
            "volume": None if pd.isna(row["volume"]) else float(row["volume"]),
        }
        for field in indicator_fields:
            value = row.get(field)
            item[field] = None if pd.isna(value) else round(float(value), 6)
        output.append(item)

    output.sort(key=lambda row: row["date"], reverse=True)
    return output


def compute_indicator(
    rows: list[dict[str, Any]],
    indicator: str,
    period: int = 14,
) -> list[dict[str, Any]]:
    """Compute a supported technical indicator from OHLCV rows."""

    frame = _rows_to_frame(rows)
    if frame.empty:
        return []

    indicator_name = indicator.lower()
    close = frame["close"]
    high = frame["high"]
    low = frame["low"]

    if indicator_name == "sma":
        frame["sma"] = close.rolling(window=period).mean()
        return _frame_to_output(frame, ["sma"])

    if indicator_name == "ema":
        frame["ema"] = close.ewm(span=period, adjust=False).mean()
        return _frame_to_output(frame, ["ema"])

    if indicator_name == "wma":
        weights = pd.Series(range(1, period + 1), dtype="float64")
        frame["wma"] = close.rolling(period).apply(
            lambda values: (values * weights).sum() / weights.sum(),
            raw=True,
        )
        return _frame_to_output(frame, ["wma"])

    if indicator_name == "dema":
        ema = close.ewm(span=period, adjust=False).mean()
        frame["dema"] = (2 * ema) - ema.ewm(span=period, adjust=False).mean()
        return _frame_to_output(frame, ["dema"])

    if indicator_name == "tema":
        ema1 = close.ewm(span=period, adjust=False).mean()
        ema2 = ema1.ewm(span=period, adjust=False).mean()
        ema3 = ema2.ewm(span=period, adjust=False).mean()
        frame["tema"] = (3 * ema1) - (3 * ema2) + ema3
        return _frame_to_output(frame, ["tema"])

    if indicator_name == "standarddeviation":
        frame["standardDeviation"] = close.rolling(window=period).std()
        return _frame_to_output(frame, ["standardDeviation"])

    if indicator_name == "bollinger":
        middle = close.rolling(window=period).mean()
        std = close.rolling(window=period).std()
        frame["middleBand"] = middle
        frame["upperBand"] = middle + (2 * std)
        frame["lowerBand"] = middle - (2 * std)
        return _frame_to_output(frame, ["middleBand", "upperBand", "lowerBand"])

    if indicator_name == "macd":
        fast = max(3, period)
        slow = max(fast + 2, period * 2)
        signal_span = max(3, period // 2)
        frame["macd"] = close.ewm(span=fast, adjust=False).mean() - close.ewm(
            span=slow, adjust=False
        ).mean()
        frame["signal"] = frame["macd"].ewm(span=signal_span, adjust=False).mean()
        frame["histogram"] = frame["macd"] - frame["signal"]
        return _frame_to_output(frame, ["macd", "signal", "histogram"])

    if indicator_name == "rsi":
        delta = close.diff()
        gains = delta.clip(lower=0)
        losses = -delta.clip(upper=0)
        avg_gain = gains.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        avg_loss = losses.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        rs = avg_gain / avg_loss
        frame["rsi"] = 100 - (100 / (1 + rs))
        return _frame_to_output(frame, ["rsi"])

    if indicator_name == "williams":
        highest_high = high.rolling(window=period).max()
        lowest_low = low.rolling(window=period).min()
        frame["williams"] = -100 * ((highest_high - close) / (highest_high - lowest_low))
        return _frame_to_output(frame, ["williams"])

    if indicator_name == "adx":
        up_move = high.diff()
        down_move = -low.diff()
        plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
        minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
        true_range = pd.concat(
            [
                high - low,
                (high - close.shift()).abs(),
                (low - close.shift()).abs(),
            ],
            axis=1,
        ).max(axis=1)
        atr = true_range.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        plus_di = 100 * plus_dm.ewm(
            alpha=1 / period, min_periods=period, adjust=False
        ).mean() / atr
        minus_di = 100 * minus_dm.ewm(
            alpha=1 / period, min_periods=period, adjust=False
        ).mean() / atr
        dx = ((plus_di - minus_di).abs() / (plus_di + minus_di)) * 100
        frame["adx"] = dx.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
        return _frame_to_output(frame, ["adx"])

    raise ValueError(
        "Unsupported free-compat indicator. Supported values: "
        "adx, bollinger, dema, ema, macd, rsi, sma, standardDeviation, tema, williams, wma."
    )

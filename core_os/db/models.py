"""ORM models for Core Agent OS database."""

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Text, UniqueConstraint

from core_os.db.engine import Base





class Bar(Base):
    """1-minute OHLCV bar for a symbol on a trading date."""

    __tablename__ = "bars"

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String, nullable=False)
    date = Column(String, nullable=False)  # YYYY-MM-DD
    timestamp = Column(DateTime, nullable=False)  # naive PST
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("symbol", "timestamp", name="uq_bar_symbol_timestamp"),
    )

    def __repr__(self) -> str:
        return f"<Bar {self.symbol} {self.timestamp} O={self.open} H={self.high} L={self.low} C={self.close}>"


class Alert(Base):
    """A setup_detector alert that fired during market hours."""

    __tablename__ = "alerts"

    id               = Column(Integer, primary_key=True, autoincrement=True)
    symbol           = Column(String,  nullable=False)
    fired_at         = Column(DateTime, nullable=False)   # naive PST, from setup.trigger_bar_ts
    pattern_type     = Column(String,  nullable=False)   # vwap_acceptance|vwap_rejection|range_breakout|vwap_reclaim
    direction        = Column(String,  nullable=False)   # LONG|SHORT
    reference_level  = Column(Float,   nullable=False)   # VWAP value or session high/low
    current_price    = Column(Float,   nullable=False)   # bar close at alert time
    location_tag     = Column(String,  nullable=False)
    acceptance_type  = Column(String,  nullable=False)
    setup_tag        = Column(String,  nullable=False)
    market_state     = Column(String,  nullable=False)
    auction_state    = Column(String,  nullable=False)
    edge_signal      = Column(String,  nullable=True)    # POSITIVE_EDGE|NEGATIVE_EDGE|UNCERTAIN|NEUTRAL|INSUFFICIENT_DATA|None
    expectancy       = Column(Float,   nullable=True)    # from edge table; None if no entry
    win_rate         = Column(Float,   nullable=True)    # from edge table; None if no entry
    recommendation   = Column(String,  nullable=False)   # TRADE|NO-TRADE|UNCERTAIN
    dry_run          = Column(Integer, nullable=False, default=0)  # 1 if --dry-run flag was set
    # Outcome columns — populated by replay_alerts.py after market close
    replay_outcome       = Column(String, nullable=True)   # WIN|LOSS|FLAT; None until replayed
    replay_pnl_per_share = Column(Float,  nullable=True)   # exit_price - entry_price (dir-adjusted)
    replay_pnl_dollar    = Column(Float,  nullable=True)   # pnl_per_share * 100
    replay_exit_price    = Column(Float,  nullable=True)   # close of exit bar

    def __repr__(self) -> str:
        return f"<Alert {self.symbol} {self.fired_at} {self.pattern_type} {self.direction} {self.recommendation}>"


class IntradayFill(Base):
    """A fill captured intraday by the fills daemon (A9). Not the canonical journal."""

    __tablename__ = "intraday_fills"

    id                = Column(Integer,  primary_key=True, autoincrement=True)
    date              = Column(String,   nullable=False)   # YYYY-MM-DD
    external_trade_id = Column(String,   nullable=False)   # schwab_<activityId>
    timestamp         = Column(DateTime, nullable=False)   # UTC-aware
    symbol            = Column(String,   nullable=False)
    side              = Column(String,   nullable=False)   # BUY|SELL
    quantity          = Column(Integer,  nullable=False)
    price             = Column(Float,    nullable=False)
    account           = Column(String,   nullable=True)
    fetched_at        = Column(DateTime, nullable=False)   # UTC when row was written

    __table_args__ = (
        UniqueConstraint("external_trade_id", name="uq_intraday_fill_ext_id"),
    )

    def __repr__(self) -> str:
        return f"<IntradayFill {self.external_trade_id} {self.symbol} {self.side} {self.quantity}sh @ {self.price}>"


class FillRecord(Base):
    """Canonical fill from the journal (append-only, fill_id is dedup key)."""

    __tablename__ = "fills"

    id            = Column(Integer,  primary_key=True, autoincrement=True)
    fill_id       = Column(String,   nullable=False)   # SHA-256 content hash
    date          = Column(String,   nullable=False)   # YYYY-MM-DD
    timestamp     = Column(DateTime, nullable=False)   # UTC-aware
    symbol        = Column(String,   nullable=False)
    side          = Column(String,   nullable=False)   # BUY|SELL
    quantity      = Column(Float,    nullable=False)
    price         = Column(Float,    nullable=False)
    commission    = Column(Float,    nullable=True)
    fees          = Column(Float,    nullable=True)
    broker        = Column(String,   nullable=True)
    account       = Column(String,   nullable=True)
    order_id      = Column(String,   nullable=True)
    raw_spread    = Column(String,   nullable=True)

    __table_args__ = (
        UniqueConstraint("fill_id", name="uq_fill_fill_id"),
    )

    def __repr__(self) -> str:
        return f"<FillRecord {self.fill_id[:8]} {self.symbol} {self.side} {self.quantity}sh @ {self.price}>"


class TradeRecord(Base):
    """Derived trade from the journal (clear-and-rewrite per date on re-derivation)."""

    __tablename__ = "trades"

    id                 = Column(Integer,  primary_key=True, autoincrement=True)
    trade_id           = Column(String,   nullable=False)   # SHA-256 of fill IDs
    date               = Column(String,   nullable=False)   # YYYY-MM-DD from open_timestamp
    symbol             = Column(String,   nullable=False)
    direction          = Column(String,   nullable=False)   # LONG|SHORT
    open_timestamp     = Column(DateTime, nullable=False)
    close_timestamp    = Column(DateTime, nullable=False)
    total_quantity     = Column(Float,    nullable=False)
    avg_entry_price    = Column(Float,    nullable=False)
    avg_exit_price     = Column(Float,    nullable=False)
    gross_pnl          = Column(Float,    nullable=False)
    total_commission   = Column(Float,    nullable=False)
    total_fees         = Column(Float,    nullable=False)
    net_pnl            = Column(Float,    nullable=False)
    holding_minutes    = Column(Integer,  nullable=False)
    max_abs_position   = Column(Float,    nullable=False)
    entry_fill_ids     = Column(Text,     nullable=False)   # JSON array
    exit_fill_ids      = Column(Text,     nullable=False)   # JSON array
    # Auto-computed tag columns
    auction_state      = Column(String,   nullable=False, default="")
    setup_tag          = Column(String,   nullable=False, default="")
    trade_allowed      = Column(String,   nullable=False, default="")
    location_tag       = Column(String,   nullable=False, default="")
    market_state       = Column(String,   nullable=False, default="")
    acceptance_type    = Column(String,   nullable=False, default="")
    setup_quality      = Column(Integer,  nullable=False, default=0)
    vwap_condition     = Column(String,   nullable=False, default="")
    entry_type         = Column(String,   nullable=False, default="")
    decision_quality   = Column(String,   nullable=False, default="")
    mae                = Column(Float,    nullable=True)
    mfe                = Column(Float,    nullable=True)
    vwap_at_entry      = Column(Float,    nullable=True)
    # Manual fields — never overwritten by pipeline
    execution_quality  = Column(String,   nullable=True)
    mistake_tag        = Column(String,   nullable=True)

    __table_args__ = (
        UniqueConstraint("trade_id", name="uq_trade_trade_id"),
    )

    def __repr__(self) -> str:
        return f"<TradeRecord {self.trade_id[:8]} {self.symbol} {self.direction} net_pnl={self.net_pnl}>"


class Level(Base):
    """A detected price zone for a symbol on a given trading date (WF31)."""

    __tablename__ = "levels"

    id                 = Column(Integer,  primary_key=True, autoincrement=True)
    date               = Column(String,   nullable=False)   # YYYY-MM-DD (trading date levels apply to)
    symbol             = Column(String,   nullable=False)
    price_centroid     = Column(Float,    nullable=False)   # centre of the zone
    zone_low           = Column(Float,    nullable=False)   # lower edge of zone
    zone_high          = Column(Float,    nullable=False)   # upper edge of zone
    level_type         = Column(String,   nullable=False)   # PDH|PDL|PDC|swing_high|swing_low|vwap|round_number|week_high|week_low
    touch_count        = Column(Integer,  nullable=False, default=1)
    significance_score = Column(Float,    nullable=False, default=1.0)
    setup_types        = Column(String,   nullable=True)    # JSON array e.g. '["trap","breakout"]'
    is_tradeable       = Column(Boolean,  nullable=False, default=True)
    premarket_status   = Column(String,   nullable=True)    # VALID|BROKEN|WATCH; null until premarket run
    mode               = Column(String,   nullable=False)   # eod|premarket
    created_at         = Column(DateTime, nullable=False)
    updated_at         = Column(DateTime, nullable=False)

    def __repr__(self) -> str:
        return (
            f"<Level {self.symbol} {self.date} {self.level_type} "
            f"${self.zone_low:.2f}–${self.zone_high:.2f} score={self.significance_score:.1f}>"
        )


class MarketStateSignal(Base):
    """Computed market context signals for a symbol on a given date (WF31)."""

    __tablename__ = "market_state_signals"

    id                       = Column(Integer, primary_key=True, autoincrement=True)
    date                     = Column(String,  nullable=False)   # YYYY-MM-DD
    symbol                   = Column(String,  nullable=False)
    mode                     = Column(String,  nullable=False)   # eod|premarket
    atr_expansion_ratio      = Column(Float,   nullable=True)    # today's range / 10-day avg range
    vwap_distance_pct        = Column(Float,   nullable=True)    # (close - VWAP) / VWAP × 100
    above_below_vwap         = Column(String,  nullable=True)    # ABOVE|BELOW
    prior_day_range_pct      = Column(Float,   nullable=True)    # (PDH - PDL) / PDC × 100
    prior_week_high          = Column(Float,   nullable=True)    # rolling 5-day max high
    prior_week_low           = Column(Float,   nullable=True)    # rolling 5-day min low
    prior_week_avg_range_pct = Column(Float,   nullable=True)    # avg daily range % over last 5 days
    premarket_flush_level    = Column(Float,   nullable=True)    # lowest premarket price
    premarket_reclaim_level  = Column(Float,   nullable=True)    # highest price after flush
    premarket_direction      = Column(String,  nullable=True)    # UP|DOWN|FLAT vs prior close
    premarket_trap_detected  = Column(Boolean, nullable=True)    # flush + reclaim > 0.5%
    created_at               = Column(DateTime, nullable=False)

    def __repr__(self) -> str:
        return (
            f"<MarketStateSignal {self.symbol} {self.date} mode={self.mode} "
            f"atr_ratio={self.atr_expansion_ratio}>"
        )


class TradePlan(Base):
    """AI-generated trade plan for a symbol on a given trading date (WF32)."""

    __tablename__ = "trade_plans"

    id                         = Column(Integer,  primary_key=True, autoincrement=True)
    date                       = Column(String,   nullable=False)   # YYYY-MM-DD (trading date plan applies to)
    symbol                     = Column(String,   nullable=False)
    mode                       = Column(String,   nullable=False)   # eod|premarket
    market_state               = Column(String,   nullable=False)
    market_state_detail        = Column(Text,     nullable=False)
    prior_week_context_shift   = Column(Text,     nullable=False)
    setups_json                = Column(Text,     nullable=False)   # JSON array of setup dicts
    opening_scenarios_json     = Column(Text,     nullable=False)   # JSON object
    no_trade_zone_low          = Column(Float,    nullable=True)
    no_trade_zone_high         = Column(Float,    nullable=True)
    no_trade_reason            = Column(Text,     nullable=True)
    key_shift                  = Column(Text,     nullable=True)
    raw_claude_response        = Column(Text,     nullable=False)   # full API response for audit
    created_at                 = Column(DateTime, nullable=False)

    def __repr__(self) -> str:
        return (
            f"<TradePlan {self.symbol} {self.date} mode={self.mode} "
            f"market_state={self.market_state!r}>"
        )

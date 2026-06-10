# Auction System v1 (context/auction_system_v1.md)

This is the **authoritative** trading “constitution” for the copilot agent.
It is versioned. Changes must be deliberate and committed.

## Purpose
Given a frozen MarketSnapshot, classify the current **auction state** and produce a **trade/no-trade gate**.
Default is **NO TRADE (BLOCK)** unless clear edge and sufficient data.

## Allowed inputs
The agent may use only the fields present in MarketSnapshot:
- symbol
- timestamp / session (if provided)
- last price
- optional features (volume, VWAP, prior day levels, overnight levels, opening range, etc.)

If required context is missing, output **BLOCK** with reasoning: “insufficient data”.

## Auction state taxonomy (keep 4–6 states maximum)
Choose and maintain a small fixed set of labels. Example set (edit to match your system):

1) BALANCED
- Rotational / range behavior; weak directional follow-through; mean reversion dominates.

2) TRENDING_UP
- Higher highs/higher lows; acceptance above prior range/value; pullbacks are shallow.

3) TRENDING_DOWN
- Lower highs/lower lows; acceptance below prior range/value; bounces are shallow.

4) BREAKOUT_ATTEMPT
- Probing outside balance; direction not confirmed until acceptance/rejection is clear.

(Optional)
5) EXHAUSTION / REVERSAL
- Strong move stalls; sharp rejection; continuation fails.

## Trade environment gate (ALLOW vs BLOCK)
Output ALLOW only if ALL are true:
- auction_state is tradable under this system (define which ones)
- conditions are “clean enough” (define what qualifies)
- risk is definable (clear invalidation concept)
- time/session filters pass (if you use them)

Otherwise output BLOCK.

## Explicit no-trade conditions (hard BLOCK)
List your must-block conditions here (edit as you refine):
- unclear auction state
- chop / noise / low quality conditions
- missing required data
- kill switch active (system-level)

## Output requirements
The agent must output ONLY valid JSON matching the GateDecision schema with:
- decision: ALLOW or BLOCK
- confidence: 0..1
- auction_state: one of the labels above
- reasoning: <= 240 characters, advisory, non-prescriptive (avoid “you should”)

## Language constraints
- Advisory only; no guarantees; no financial advice.
- Avoid prescriptive wording (“you should”, “I recommend”).

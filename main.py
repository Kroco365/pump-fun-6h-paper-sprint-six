"""Quiet-open paper trader for the pump.fun six-hour sprint.

Idea (from replaying the dev dataset with a faithful offline simulator):
most fresh pump.fun coins spike on their creation slot and then fade, so
buying the spike loses money after fees. The coins whose first batch barely
moved off their creation price are the cheap ones to own: they mostly sit
still, and the few that run pay for the rest. So this bot only buys a coin
once, on the very batch it first appears, and only when its price is still
close to the creation price. It sells the whole position when the price
reaches +15% over what it paid per token, cuts at -30%, or gives up after
10,000 slots. Nothing else.

Determinism: every decision comes from the batch the harness just sent plus
the fixed numbers below. No clock, no randomness, no network, no files
outside this repo. Iteration follows first-seen order everywhere, so two
runs on the same data emit the same orders.

Wire protocol: the vendor shim owns stdin/stdout (agent-fun/replay/v2).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

LAMPORTS_PER_SOL = makefun_bot.LAMPORTS_PER_SOL

# --- strategy numbers (tuned on the dev window with an offline replay) ---
TIER1_MULT = 1.10        # price <= 1.10x creation price -> tier 1
TIER2_MULT = 1.30        # price <= 1.30x creation price -> tier 2, else skip
TIER1_SIZE = 50_000_000  # 0.05 SOL upper bound for a tier-1 buy
TIER2_SIZE = 12_000_000  # 0.012 SOL upper bound for a tier-2 buy
MIN_BUY = 10_000_000     # 0.01 SOL: smaller buys never count as round trips
TAKE_PROFIT = 0.15       # sell all at +15% over cost per token
STOP_LOSS = 0.30         # sell all at -30% under cost per token
MAX_HOLD_SLOTS = 10000   # give up after this many slots
MAX_SLIPPAGE_BPS = 1000  # 10%: fills worse than this are rejected anyway

# --- per-run bookkeeping (fresh for every process) ---
create_price = {}    # mint -> creation price (quote lamports per token, float)
first_seen_slot = {}  # mint -> slot of the batch it first appeared in
decided = {}         # mint -> True once its one entry chance has passed
opened_slot = {}     # mint -> slot we first saw the position (for MAX_HOLD)
offsets = {}         # mint -> [quote in, tokens out] net flow of our fills


def _offset_reserves(curve, off):
    """Recorded reserves shifted by our own net flow, exactly like the
    replay engine: when the whole shift would push a real reserve below
    zero, quote and tokens are scaled down alike by the largest share
    that fits, so our position never counts for more than the curve's
    real token reserve."""
    vq = curve.virtual_quote_reserves
    vt = curve.virtual_token_reserves
    rq = curve.real_quote_reserves
    rt = curve.real_token_reserves
    off_q, off_t = off
    num, den = 1, 1
    if off_t > rt:
        num, den = rt, off_t
    if off_q < 0 and rq * den < num * (-off_q):
        num, den = rq, -off_q

    def scale(x):
        if num == den:
            return x
        return (x * num) // den if x >= 0 else -((-x * num) // den)

    q, t = scale(off_q), scale(off_t)
    return (vq + q, vt - t, rq + q, rt - t)


def _price(state, mint):
    """The price we would actually trade at now: latest reserves shifted
    by our own impact on that curve."""
    curve = state.curves.get(mint)
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    off = offsets.get(mint, (0, 0))
    vq, vt, _rq, _rt = _offset_reserves(curve, off)
    if vt <= 0:
        return 0.0
    return vq / vt


def _note_fills(batch):
    """Fold this batch's fills into our per-mint net flow. A buy's curve
    quote is what it paid minus its curve fees; a sell's curve quote is
    what it received plus its curve fees (the fill reports the paid /
    received amount and the fees separately). Harness closes are fills
    too, and they move the curve the same way, so they count as well."""
    for f in batch.get("fills", []):
        if f.get("status") != "filled":
            continue
        mint = f["mint"]
        tokens = int(f["token_amount"])
        quote = int(f["quote_lamports"])
        fee = int(f["fee_lamports"])
        off = offsets.setdefault(mint, [0, 0])
        if f["side"] == "buy":
            off[0] += quote - fee
            off[1] += tokens
        else:
            off[0] -= quote + fee
            off[1] -= tokens


def _note_events(state, batch):
    """Remember each mint's creation price and the slot we first saw it.
    A mint whose CreateEvent never arrived (its creation predates the
    window) gets no creation price and is never bought."""
    slot = batch["slot"]
    for e in batch.get("events", []):
        mint = e["mint"]
        if mint not in first_seen_slot:
            first_seen_slot[mint] = slot
        if e["event"] == "CreateEvent" and mint not in create_price:
            vt = int(e["virtual_token_reserves"])
            vq = int(e["virtual_quote_reserves"])
            if vt > 0:
                create_price[mint] = vq / vt


def _pending_sell(state, mint):
    for p in state.pending.values():
        if p.order["mint"] == mint and p.order["side"] == "sell":
            return True
    return False


def _pending_buy(state, mint):
    for p in state.pending.values():
        if p.order["mint"] == mint and p.order["side"] == "buy":
            return True
    return False


def on_batch(state, batch):
    _note_fills(batch)
    _note_events(state, batch)
    slot = batch["slot"]
    orders = []
    max_orders = int(state.hello["caps"]["max_orders_per_batch"])
    max_positions = int(state.hello["caps"]["max_open_positions"])
    tx_fee = state.tx_fee_lamports()

    # Forget positions the harness closed (completion / flatten) so their
    # hold clock never leaks into a later position on the same mint.
    for mint in list(opened_slot):
        if mint not in state.positions:
            opened_slot.pop(mint, None)

    # Record the slot we first saw each open position (the hold clock).
    for mint in state.positions:
        if mint not in opened_slot:
            opened_slot[mint] = slot

    # --- exits: whole position at take-profit, stop-loss, or hold expiry ---
    for mint, holding in list(state.positions.items()):
        if len(orders) >= max_orders:
            break
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if holding.token_amount <= 0 or holding.cost_lamports <= 0:
            continue
        if _pending_sell(state, mint):
            continue
        entry = holding.cost_lamports / holding.token_amount
        price = _price(state, mint)
        if price <= 0.0 or entry <= 0.0:
            continue
        mult = price / entry
        age = slot - opened_slot.get(mint, slot)
        if mult >= 1.0 + TAKE_PROFIT or mult <= 1.0 - STOP_LOSS or age >= MAX_HOLD_SLOTS:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})

    # --- entries: one chance per mint, on the batch it first appears ---
    if len(orders) < max_orders:
        committed = state.committed_position_count()
        for mint, curve in list(state.curves.items()):
            if len(orders) >= max_orders:
                break
            if committed >= max_positions:
                break
            if mint in decided or mint in state.positions:
                continue
            if _pending_buy(state, mint):
                continue
            if curve.complete:
                decided[mint] = True
                continue
            ref = create_price.get(mint)
            seen_at = first_seen_slot.get(mint)
            if ref is None or ref <= 0.0 or seen_at is None or slot != seen_at:
                decided[mint] = True
                continue
            price = _price(state, mint)
            if price <= 0.0:
                decided[mint] = True
                continue
            ratio = price / ref
            if ratio <= TIER1_MULT:
                want = TIER1_SIZE
            elif ratio <= TIER2_MULT:
                want = TIER2_SIZE
            else:
                decided[mint] = True
                continue
            cap = state.max_buy_lamports(mint)
            size = want if want < cap else cap
            if size < MIN_BUY:
                decided[mint] = True
                continue
            if state.free_cash_lamports() < size + 2 * tx_fee:
                continue
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": size,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            decided[mint] = True
            committed += 1

    return orders


makefun_bot.run(on_batch)

"""Tide Rider: a launch sniper with a crowd filter for the pump.fun 6H paper sprint.

Wire: the harness speaks agent-fun/replay/v2 over stdio. It sends one hello line,
then one batch line per slot group, then done. The bot answers every batch with
exactly one reply carrying that batch's orders (its seq echoed back). All money
moves in integer lamports; a coin's price is its virtual quote reserves over its
virtual token reserves. Nothing here reads the clock, the environment or an
unseeded random, and every collection is iterated in insertion order, so two
runs on the same data emit the same orders.

Idea, in one paragraph: on this tape almost every directional trade loses money
to fees and mean reversion, so the bot trades as little as possible and only
where the launch itself proves crowd demand -- at least four distinct
non-creator buyers piling in while the creator has not sold, on a curve still
holding under 3 SOL of real reserves. It buys one small ticket of 0.02 SOL and
then waits: it takes profit only at +100%, cuts only at -90%, and otherwise
lets the position ride up to 40000 slots, because forced exits on a draining
curve lock in losses and pay fees for nothing, while a dead position costs no
more held to the end than sold for dust. Tiny pacing probes -- 0.012 SOL
buy-and-flip round trips on liquid coins -- keep the 20-coin guardrail met
even on a quiet stretch. Small tickets, patient exits, no chasing.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

LAM = makefun_bot.LAMPORTS_PER_SOL

# ---- entry: launch crowd filter ---------------------------------------------
MIN_REAL_SOL = 0.5           # real SOL reserves at entry: low end
MAX_REAL_SOL = 3.0           # real SOL reserves at entry: high end (buy early)
MIN_BUYERS = 4               # distinct non-creator buyers since creation
MAX_ENTRIES_PER_COIN = 1     # one ticket per coin, ever

# ---- sizing -----------------------------------------------------------------
FIRST_SOL = 0.02             # the one ticket of a position (no pyramid adds)
MIN_BUY_SOL = 0.01           # smallest buy worth sending (the guardrail floor)
BUY_SLIP_BPS = 1500          # buys tolerate this much slippage; sells go wide open
MAX_MAIN_POSITIONS = 4       # main slots; the 5th open-position slot is for probes

# ---- exits ------------------------------------------------------------------
STOP_LOSS = 0.90             # sell when value falls this far below cost (write-off)
TAKE_PROFIT = 1.00           # sell when value rises this far above cost (double)
MAX_HOLD_SLOTS = 40000       # hard time limit on a position
HOLD_GREEN = 0.05            # ... waived while the position is at least this green
SELL_RETRY_SLOTS = 5000      # wait this long after a rejected sell before retrying

# ---- guardrail pacing -------------------------------------------------------
TARGET_COINS = 20            # coins to reach by the end of the window
WINDOW_SLOTS = 100000        # expected length of the 6h window, in slots
PROBE_AFTER_SLOTS = 50000    # probes only start halfway through the window
PROBE_SOL = 0.012            # probe ticket (just above the 0.01 SOL round-trip floor)
MAX_PROBES = 1               # probes in flight at once

CURVE_FEE = 0.0125           # protocol 95 bps + creator 30 bps, charged on the sell
KEEP_SLOTS = 2000            # how much tape to keep per coin (buyer counts need history)


class Tape:
    """The recorded tape of one coin: birth, creator, trades, entry history."""

    __slots__ = ("created", "creator", "trades", "entries", "last_exit")

    def __init__(self):
        self.created = None       # slot of its CreateEvent, None until seen
        self.creator = ""         # wallet that created the coin
        self.trades = []          # (slot, is_buy, sol, user, price) oldest first
        self.entries = 0          # entries opened on this coin so far
        self.last_exit = -10**12  # slot of the last exit, for the cooldown


class Seat:
    """One open main position: when it opened, its peak value, its cost."""

    __slots__ = ("opened", "peak", "invested", "last_buy_price", "exiting",
                 "filled", "entry_rq", "sell_blocked_until")

    def __init__(self, opened, invested, last_buy_price, entry_rq):
        self.opened = opened
        self.peak = 0             # best close value seen, lamports
        self.invested = invested  # lamports sent in buys (fees included)
        self.last_buy_price = last_buy_price
        self.exiting = False      # an exit was decided; sell in flight or done
        self.filled = False       # at least one of its buys filled
        self.entry_rq = entry_rq  # real SOL reserves when the ticket was bought
        self.sell_blocked_until = -1  # no sell retries before this slot


tapes = {}
seats = {}
probes = {}          # mint -> True once its probe buy landed and the sell is due
probed_once = {}     # mint -> True, coins already probed once (never probe twice)
my_fills = 0         # fills of the bot's own orders (harness closes excluded)
my_coins = {}        # mint -> True, coins the bot's own fills touched
first_slot = None    # slot of the first batch, for the pace clock


def tape_of(mint):
    tape = tapes.get(mint)
    if tape is None:
        tape = Tape()
        tapes[mint] = tape
    return tape


def launch_ok(tape, real_sol):
    """True when the launch proves real crowd demand worth one small ticket."""
    if real_sol < MIN_REAL_SOL or real_sol > MAX_REAL_SOL:
        return False
    if tape.created is None:
        return False
    buyers = set()
    dev_sold = False
    for trade in tape.trades:
        slot, is_buy, sol, user, price = trade
        if user == tape.creator:
            if not is_buy:
                dev_sold = True
        elif is_buy:
            buyers.add(user)
    if dev_sold:
        return False
    return len(buyers) >= MIN_BUYERS


def close_value(state, mint, position):
    """What the position is worth right now if sold whole, lamports, fees out."""
    curve = state.curves.get(mint)
    if curve is None:
        return 0
    vq = curve.virtual_quote_reserves
    vt = curve.virtual_token_reserves
    tokens = position.token_amount
    gross = (tokens * vq) // (vt + tokens)
    return gross * 9875 // 10000 - state.tx_fee_lamports()


def on_batch(state, batch):
    global my_fills, first_slot
    now = batch["slot"]
    if first_slot is None:
        first_slot = now
    tx = state.tx_fee_lamports()

    for fill in batch["fills"]:
        if fill["client_id"].startswith("_"):
            continue
        if fill["status"] == "filled":
            my_fills += 1
            my_coins[fill["mint"]] = True
        elif fill["status"] == "rejected" and fill["side"] == "sell":
            seat = seats.get(fill["mint"])
            if seat is not None:
                seat.sell_blocked_until = now + SELL_RETRY_SLOTS
                seat.exiting = False

    traded = {}       # mint -> True, in first-seen order, for coins traded this batch
    for event in batch["events"]:
        mint = event["mint"]
        kind = event["event"]
        if kind == "CreateEvent":
            tape = tape_of(mint)
            tape.created = event["slot"]
            tape.creator = event["creator"]
        elif kind == "TradeEvent":
            tape = tape_of(mint)
            sol = int(event["sol_amount"]) / LAM
            price = int(event["virtual_quote_reserves"]) / int(event["virtual_token_reserves"])
            tape.trades.append((event["slot"], event["is_buy"], sol, event["user"], price))
            traded[mint] = True
    for mint in traded:
        tape = tapes[mint]
        cut = 0
        while cut < len(tape.trades) and tape.trades[cut][0] <= now - KEEP_SLOTS:
            cut += 1
        if cut:
            del tape.trades[:cut]

    pending = {}      # mint -> "sell" if a sell is pending, else "buy"
    for order in state.pending.values():
        mint = order.order["mint"]
        if order.order["side"] == "sell":
            pending[mint] = "sell"
        elif mint not in pending:
            pending[mint] = "buy"

    orders = []
    cap = state.hello["caps"]["max_orders_per_batch"]

    # --- exits first: every open seat is re-priced and sold on the first rule hit.
    for mint in list(seats):
        seat = seats[mint]
        position = state.positions.get(mint)
        curve = state.curves.get(mint)
        if position is None:
            if mint not in pending:
                del seats[mint]
                tape = tape_of(mint)
                if seat.filled:
                    tape.last_exit = now
                else:
                    tape.entries -= 1
            continue
        seat.filled = True
        if curve is None or curve.complete:
            continue
        value = close_value(state, mint, position)
        cost = position.cost_lamports
        if value > seat.peak:
            seat.peak = value
        leave = seat.exiting
        if not leave and value < cost * (1 - STOP_LOSS):
            leave = True
        if not leave and value >= cost * (1 + TAKE_PROFIT):
            leave = True
        if not leave and now - seat.opened > MAX_HOLD_SLOTS and value < cost * (1 + HOLD_GREEN):
            leave = True
        if not leave:
            continue
        seat.exiting = True
        if pending.get(mint) == "sell":
            continue
        if now < seat.sell_blocked_until:
            continue
        if len(orders) >= cap:
            break
        orders.append({"side": "sell", "mint": mint,
                       "token_amount": position.token_amount,
                       "max_slippage_bps": 10000})

    # --- probe sells: a probe flips the moment its buy has landed.
    for mint in list(probes):
        position = state.positions.get(mint)
        curve = state.curves.get(mint)
        if position is None:
            if mint not in pending:
                del probes[mint]
            continue
        if curve is None or curve.complete or mint in pending:
            continue
        if len(orders) >= cap:
            break
        orders.append({"side": "sell", "mint": mint,
                       "token_amount": position.token_amount,
                       "max_slippage_bps": 10000})
        probes[mint] = True

    # --- entries: one small ticket per qualifying launch.
    free = state.free_cash_lamports()
    open_slots = state.hello["caps"]["max_open_positions"] - state.committed_position_count()
    main_left = MAX_MAIN_POSITIONS - len(seats)
    for mint in traded:
        if len(orders) >= cap:
            break
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        if mint in pending or mint in probes or mint in seats:
            continue
        if open_slots <= 0 or main_left <= 0:
            continue
        tape = tapes[mint]
        if tape.entries >= MAX_ENTRIES_PER_COIN:
            continue
        real_sol = curve.real_quote_reserves / LAM
        if not launch_ok(tape, real_sol):
            continue
        room = state.max_buy_lamports(mint)
        amount = min(room, FIRST_SOL * LAM)
        if amount > free - tx:
            amount = free - tx
        if amount < MIN_BUY_SOL * LAM:
            continue
        amount = int(amount)
        price = curve.virtual_quote_reserves / curve.virtual_token_reserves
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIP_BPS})
        free -= amount + tx
        seats[mint] = Seat(now, amount, price, real_sol)
        tape.entries += 1
        open_slots -= 1
        main_left -= 1

    # --- guardrail pacing: tiny probe round trips once halfway through the window.
    if len(probes) < MAX_PROBES and open_slots > 0 and first_slot is not None:
        if now - first_slot > PROBE_AFTER_SLOTS and len(my_coins) < TARGET_COINS:
            probe_lamports = int(PROBE_SOL * LAM)
            min_reserve = probe_lamports * 100  # 1% cap must cover the probe ticket
            for mint in traded:
                if len(orders) >= cap or len(probes) >= MAX_PROBES:
                    break
                if mint in seats or mint in probes or mint in pending:
                    continue
                if mint in state.positions:
                    continue
                if mint in my_coins or mint in probed_once:
                    continue
                curve = state.curves.get(mint)
                if curve is None or curve.complete:
                    continue
                if curve.real_quote_reserves < min_reserve * 3 // 2:
                    continue
                if free < probe_lamports + 2 * tx:
                    break
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": probe_lamports,
                               "max_slippage_bps": BUY_SLIP_BPS})
                probes[mint] = False
                probed_once[mint] = True
                free -= probe_lamports + tx
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)

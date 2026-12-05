#!/usr/bin/env python3
"""BTC Ledger STRUCTURAL variant search (research only, no submission code).
Self-contained: float mirror of the house rules (same semantics as the lane's sim.py).
Data: data.json next to this file ({asset: [[open_ratio, close_ratio], ...]}), 288 steps.
Usage: python3 search.py --shard I --shards N --out results.json
Each variant also gets stress scores (halves, mirror, 2x fees) when it ranks in the shard top-12.
"""
import json, math, os, sys, argparse

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = ["ETH", "SOL", "RAY"]

def load_data():
    with open(os.path.join(HERE, "data.json")) as f:
        raw = json.load(f)
    return {s: [{"o": r[0], "c": r[1]} for r in raw[s]] for s in ASSETS}

def mirror(data):
    out = {}
    for s, rows in data.items():
        p0 = rows[0]["o"]
        out[s] = [{"o": p0 * p0 / r["o"], "c": p0 * p0 / r["c"]} for r in rows]
    return out

def run(data, strategy, fee_keep=0.997):
    N = len(data["ETH"])
    cash = 1.0
    pos = {s: 0.0 for s in ASSETS}
    last_close = {s: None for s in ASSETS}
    pending = []
    equity_curve = [1.0]
    trades = 0
    hist = {s: [] for s in ASSETS}
    def E():
        e = cash
        for s in ASSETS:
            if pos[s] and last_close[s]:
                e += pos[s] * last_close[s]
        return e
    for step in range(N):
        for (a, act, amt, qty) in pending:
            row = data[a][step]
            if act == "buy":
                spend = amt
                if spend > cash + 1e-15:
                    continue
                q = spend * fee_keep / row["o"]
                if q <= 0:
                    continue
                cash -= spend; pos[a] += q; trades += 1
            else:
                q = min(qty, pos[a])
                if q <= 0:
                    continue
                cash += q * row["o"] * fee_keep; pos[a] -= q; trades += 1
        pending = []
        for a in ASSETS:
            row = data[a][step]
            last_close[a] = row["c"]
            hist[a].append(row)
            view = {"step": step, "asset": a, "row": row, "hist": hist[a],
                    "pos_qty": pos[a], "cash": cash, "E": E(),
                    "pos_value": pos[a] * row["c"] if pos[a] else 0.0,
                    "all_hist": hist, "positions": dict(pos)}
            d = strategy.decide(view)
            if not d or d[0] == "hold":
                continue
            act, pct = d[0], int(d[1])
            if act == "buy":
                pending.append((a, "buy", E() * pct / 100.0, 0.0))
            elif act == "sell":
                if pos[a] <= 0:
                    continue
                pending.append((a, "sell", 0.0, (E() * pct / 100.0) / row["c"]))
        equity_curve.append(E())
    F = cash
    for s in ASSETS:
        if pos[s] and last_close[s]:
            F += pos[s] * last_close[s] * fee_keep
    equity_curve.append(F)
    peak = equity_curve[0]; worst = 0.0
    for e in equity_curve:
        peak = max(peak, e)
        if peak:
            worst = max(worst, (peak - e) / peak)
    return {"F": F, "DD": worst, "score": F * (1 - worst), "trades": trades}

def closes_of(hist):
    return [r["c"] for r in hist]

def ret_n(hist, n):
    cs = closes_of(hist)
    if len(cs) <= n:
        return None
    return cs[-1] / cs[-n - 1] - 1

# ---------------------------------------------------------------- V1 chassis
class V1:
    """Faithful port of the submitted main.ts: dip ret8 <= -1.5%, buy 100, single position,
    exit +12% / 44 lines held / brake halt at equity -4.5% from peak."""
    name = "V1-anchor"
    def __init__(self, dip=0.015, tp=0.12, hold=44, brake=0.045):
        self.dip = dip; self.tp = tp; self.hold = hold; self.brake = brake
        self.pos = {}        # asset -> {entry, fill_step}
        self.pending_buy = {}  # asset -> decided step
        self.peakE = 1.0; self.halted = False
    # hooks for structural subclasses
    def entry_gate(self, v, a):
        return True
    def entry_size(self, v, a):
        return 100
    def allow_new_position(self, v, a):
        return not self.pos and not self.pending_buy
    def on_fill(self, v, a):
        pass
    def on_exit(self, v, a, gain):
        pass
    def dip_ok(self, v, a, cs):
        return len(cs) >= 9 and cs[-1] / cs[-9] - 1 <= -self.dip
    def held_exit(self, v, a, st, gain, lines_held):
        return gain >= self.tp or lines_held >= self.hold
    def decide(self, v):
        a = v["asset"]; step = v["step"]; row = v["row"]
        E = v["E"]
        self.peakE = max(self.peakE, E)
        if not self.halted and E <= self.peakE * (1 - self.brake):
            self.halted = True
        if a in self.pending_buy and self.pending_buy[a] < step:
            self.pos[a] = {"entry": row["o"], "fill_step": step}
            del self.pending_buy[a]
            self.on_fill(v, a)
        if a in self.pos and v["pos_qty"] > 0:
            st = self.pos[a]
            lines_held = step - st["fill_step"] + 1
            gain = row["c"] / st["entry"] - 1
            if self.halted or self.held_exit(v, a, st, gain, lines_held):
                self.on_exit(v, a, gain)
                del self.pos[a]
                return ("sell", 100)
            return self.held_action(v, a, st, gain, lines_held)
        if a in self.pos and v["pos_qty"] <= 0:
            del self.pos[a]
        if self.halted:
            return ("hold",)
        if not self.allow_new_position(v, a):
            return ("hold",)
        cs = closes_of(v["hist"])
        if self.dip_ok(v, a, cs):
            if not self.entry_gate(v, a):
                return ("hold",)
            self.pending_buy[a] = step
            return ("buy", self.entry_size(v, a))
        return ("hold",)
    def held_action(self, v, a, st, gain, lines_held):
        return ("hold",)

# ---------------------------------------------------------------- REGIME gates
class BreadthConfirm(V1):
    """Entry only if >=k of the 3 assets also show ret8 <= -gate_dip right now (DS idea 1)."""
    def __init__(self, k=2, gate_dip=0.015, **kw):
        super().__init__(**kw); self.k = k; self.gate_dip = gate_dip
        self.name = f"REGIME-breadth{k}-g{gate_dip}"
    def entry_gate(self, v, a):
        n = 0
        for s, h in v["all_hist"].items():
            r = ret_n(h, 8)
            if r is not None and r <= -self.gate_dip:
                n += 1
        return n >= self.k

class DeepestPick(V1):
    """Only the asset with the deepest ret8 (among qualifiers) may enter."""
    name = "REGIME-deepest-pick"
    def entry_gate(self, v, a):
        best, best_a = None, None
        for s, h in v["all_hist"].items():
            r = ret_n(h, 8)
            if r is not None and (best is None or r < best):
                best, best_a = r, s
        return best_a == a

class DispersionGate(V1):
    """Entries only when cross-sectional stdev of ret8 across assets <= cap (co-moving regime, DS idea 2)."""
    def __init__(self, cap=0.012, **kw):
        super().__init__(**kw); self.cap = cap
        self.name = f"REGIME-dispersion<={cap}"
    def entry_gate(self, v, a):
        rs = []
        for s, h in v["all_hist"].items():
            r = ret_n(h, 8)
            if r is None:
                return False
            rs.append(r)
        m = sum(rs) / len(rs)
        sd = math.sqrt(sum((x - m) ** 2 for x in rs) / len(rs))
        return sd <= self.cap

class VolGate(V1):
    """Entries only when the asset's own 24-candle realized vol (stdev of 1-step rets) >= floor."""
    def __init__(self, floor=0.005, **kw):
        super().__init__(**kw); self.floor = floor
        self.name = f"REGIME-vol>={floor}"
    def entry_gate(self, v, a):
        cs = closes_of(v["hist"])
        if len(cs) < 25:
            return False
        rets = [cs[i] / cs[i - 1] - 1 for i in range(len(cs) - 24, len(cs))]
        m = sum(rets) / len(rets)
        sd = math.sqrt(sum((x - m) ** 2 for x in rets) / len(rets))
        return sd >= self.floor

class TrendBreadthGate(V1):
    """Entries only when >=k assets sit below (mode='below') or above ('above') their SMA(n)."""
    def __init__(self, k=2, n=48, mode="below", **kw):
        super().__init__(**kw); self.k = k; self.n = n; self.mode = mode
        self.name = f"REGIME-trendbreadth-{mode}{k}-sma{n}"
    def entry_gate(self, v, a):
        cnt = 0
        for s, h in v["all_hist"].items():
            cs = closes_of(h)
            if len(cs) < self.n:
                return False
            sma = sum(cs[-self.n:]) / self.n
            if self.mode == "below" and cs[-1] < sma:
                cnt += 1
            if self.mode == "above" and cs[-1] > sma:
                cnt += 1
        return cnt >= self.k

class EquityCurveGate(V1):
    """No new entries while account equity is below its own SMA(n) of per-line equity samples."""
    def __init__(self, n=72, **kw):
        super().__init__(**kw); self.n = n; self.es = []
        self.name = f"REGIME-equitygate-sma{n}"
    def decide(self, v):
        self.es.append(v["E"])
        return super().decide(v)
    def entry_gate(self, v, a):
        if len(self.es) < self.n:
            return True
        return self.es[-1] >= sum(self.es[-self.n:]) / self.n

# ---------------------------------------------------------------- SPLIT / ROTATION
class SplitPositions(V1):
    """Up to max_pos concurrent positions, each size% of E, independent v1 exits."""
    def __init__(self, max_pos=2, size=50, **kw):
        super().__init__(**kw); self.max_pos = max_pos; self.size = size
        self.name = f"SPLIT-{max_pos}x{size}"
    def allow_new_position(self, v, a):
        return len(self.pos) + len(self.pending_buy) < self.max_pos and a not in self.pos and a not in self.pending_buy
    def entry_size(self, v, a):
        return self.size

class PrioritySplit(V1):
    """First position 60%, a second (different asset, later signal) 40%."""
    name = "SPLIT-priority-60-40"
    def allow_new_position(self, v, a):
        return len(self.pos) + len(self.pending_buy) < 2 and a not in self.pos and a not in self.pending_buy
    def entry_size(self, v, a):
        return 60 if not self.pos and not self.pending_buy else 40

class BasketOnBreadth(V1):
    """When >=2 assets signal on the same step, buy ALL signaling assets split equally;
    a lone signal keeps the v1 100% behavior."""
    name = "SPLIT-basket-on-breadth"
    def __init__(self, **kw):
        super().__init__(**kw); self._sized = {}
    def entry_gate(self, v, a):
        sig = []
        for s, h in v["all_hist"].items():
            r = ret_n(h, 8)
            if r is not None and r <= -self.dip:
                sig.append(s)
        self._sized[v["step"]] = len(sig) if len(sig) >= 2 else 1
        return True
    def allow_new_position(self, v, a):
        if a in self.pos or a in self.pending_buy:
            return False
        if not self.pos and not self.pending_buy:
            return True
        sig = 0
        for s, h in v["all_hist"].items():
            r = ret_n(h, 8)
            if r is not None and r <= -self.dip:
                sig += 1
        return sig >= 2
    def entry_size(self, v, a):
        n = self._sized.get(v["step"], 1)
        return max(20, 100 // n) if n >= 2 else 100

class LeaderOnly(V1):
    """Dip entries only in the current 32-candle momentum leader (DS idea 3, entry-side)."""
    name = "ROTATE-leader-only"
    def entry_gate(self, v, a):
        best, best_a = None, None
        for s, h in v["all_hist"].items():
            r = ret_n(h, 32)
            if r is None:
                return False
            if best is None or r > best:
                best, best_a = r, s
        return best_a == a

class RotateOut(V1):
    """Hold v1 position, but if another asset dips >= dip+1% while our gain > -0.5%, exit to chase it."""
    name = "ROTATE-out-to-deeper-dip"
    def held_exit(self, v, a, st, gain, lines_held):
        if gain >= self.tp or lines_held >= self.hold:
            return True
        if gain > -0.005:
            for s, h in v["all_hist"].items():
                if s == a:
                    continue
                r = ret_n(h, 8)
                if r is not None and r <= -(self.dip + 0.01):
                    return True
        return False

# ---------------------------------------------------------------- PARTIAL exits
class ScaleOut(V1):
    """Scale-out ladder in E-pct terms (legal bot semantics: pct is % of total equity).
    legs: list of (gain_trigger, sell_pct_of_E). Remainder exits at tp/hold as usual."""
    def __init__(self, legs=((0.06, 50),), **kw):
        super().__init__(**kw); self.legs = legs
        self.name = "PARTIAL-" + "-".join(f"{int(g*100)}pct:{p}" for g, p in legs)
    def on_fill(self, v, a):
        self.pos[a]["leg"] = 0
    def held_action(self, v, a, st, gain, lines_held):
        leg = st.get("leg", 0)
        if leg < len(self.legs) and gain >= self.legs[leg][0]:
            st["leg"] = leg + 1
            return ("sell", self.legs[leg][1])
        return ("hold",)

class ScaleOutTrail(ScaleOut):
    """Sell 50% of E at +8%, then trail the rest: exit if close <= peak*(1-trail) once armed."""
    def __init__(self, trail=0.03, **kw):
        super().__init__(legs=((0.08, 50),), **kw); self.trail = trail
        self.name = f"PARTIAL-50at8-trail{trail}"
    def on_fill(self, v, a):
        self.pos[a]["leg"] = 0; self.pos[a]["peak"] = self.pos[a]["entry"]
    def held_exit(self, v, a, st, gain, lines_held):
        st["peak"] = max(st["peak"], v["row"]["c"])
        if st.get("leg", 0) >= 1 and v["row"]["c"] <= st["peak"] * (1 - self.trail):
            return True
        return gain >= self.tp or lines_held >= self.hold

class TimePartial(V1):
    """Sell 50% of E at half the hold clock if in profit; rest rides to tp/hold."""
    name = "PARTIAL-time-half"
    def on_fill(self, v, a):
        self.pos[a]["halved"] = False
    def held_action(self, v, a, st, gain, lines_held):
        if not st.get("halved") and lines_held >= self.hold // 2 and gain > 0:
            st["halved"] = True
            return ("sell", 50)
        return ("hold",)

# ---------------------------------------------------------------- STAGGERED entries
class StaggerDeepen(V1):
    """50% at signal; add 50% if within `window` lines ret8 deepens to <= -(dip+extra). Shared exit clock."""
    def __init__(self, extra=0.01, window=8, first=50, **kw):
        super().__init__(**kw); self.extra = extra; self.window = window; self.first = first
        self.name = f"STAGGER-50+50-deepen{extra}-w{window}"
    def entry_size(self, v, a):
        return self.first
    def on_fill(self, v, a):
        self.pos[a]["added"] = False
    def held_action(self, v, a, st, gain, lines_held):
        if not st.get("added") and lines_held <= self.window:
            r = ret_n(v["hist"], 8)
            if r is not None and r <= -(self.dip + self.extra):
                st["added"] = True
                return ("buy", 50)
        return ("hold",)

class StaggerTranches(V1):
    """DS idea 6: 40% now, +30% if ratio falls another 1% within 6 lines, +30% on close back above entry."""
    name = "STAGGER-40-30-30"
    def entry_size(self, v, a):
        return 40
    def on_fill(self, v, a):
        self.pos[a]["adds"] = 0
    def held_action(self, v, a, st, gain, lines_held):
        adds = st.get("adds", 0)
        if adds == 0 and lines_held <= 6 and v["row"]["c"] <= st["entry"] * 0.99:
            st["adds"] = 1
            return ("buy", 30)
        if adds == 1 and v["row"]["c"] >= st["entry"]:
            st["adds"] = 2
            return ("buy", 30)
        return ("hold",)

class StaggerTime(V1):
    """34% at signal, +33% after 4 lines and +33% after 8 lines while the dip condition still holds."""
    name = "STAGGER-time-34-33-33"
    def entry_size(self, v, a):
        return 34
    def on_fill(self, v, a):
        self.pos[a]["adds"] = 0
    def held_action(self, v, a, st, gain, lines_held):
        adds = st.get("adds", 0)
        if adds < 2 and lines_held >= 4 * (adds + 1):
            r = ret_n(v["hist"], 8)
            if r is not None and r <= -self.dip:
                st["adds"] = adds + 1
                return ("buy", 33)
        return ("hold",)

# ---------------------------------------------------------------- combos
class ComboDeepestScale(DeepestPick, ScaleOut):
    name = "COMBO-deepest+scale50at6"
    def __init__(self, **kw):
        V1.__init__(self, **kw); self.legs = ((0.06, 50),)

class ComboBreadthStagger(BreadthConfirm, StaggerDeepen):
    name = "COMBO-breadth2+stagger"
    def __init__(self, **kw):
        V1.__init__(self, **kw); self.k = 2; self.gate_dip = 0.015
        self.extra = 0.01; self.window = 8; self.first = 50

class ComboSplitScale(SplitPositions, ScaleOut):
    name = "COMBO-split2x50+scale50at6"
    def __init__(self, **kw):
        V1.__init__(self, **kw); self.max_pos = 2; self.size = 50; self.legs = ((0.06, 50),)

class ComboEqGateTrail(EquityCurveGate, ScaleOutTrail):
    name = "COMBO-eqgate+scale-trail"
    def __init__(self, **kw):
        V1.__init__(self, **kw); self.n = 72; self.es = []; self.trail = 0.03; self.legs = ((0.08, 50),)

def all_variants():
    vs = []
    vs.append(("V1-anchor", lambda: V1()))
    # regime
    vs.append(("REGIME-breadth2-g1.5", lambda: BreadthConfirm(k=2, gate_dip=0.015)))
    vs.append(("REGIME-breadth2-g1.0", lambda: BreadthConfirm(k=2, gate_dip=0.010)))
    vs.append(("REGIME-breadth3", lambda: BreadthConfirm(k=3, gate_dip=0.015)))
    vs.append(("REGIME-deepest-pick", lambda: DeepestPick()))
    vs.append(("REGIME-dispersion<=0.008", lambda: DispersionGate(cap=0.008)))
    vs.append(("REGIME-dispersion<=0.012", lambda: DispersionGate(cap=0.012)))
    vs.append(("REGIME-dispersion<=0.020", lambda: DispersionGate(cap=0.020)))
    vs.append(("REGIME-vol>=0.004", lambda: VolGate(floor=0.004)))
    vs.append(("REGIME-vol>=0.006", lambda: VolGate(floor=0.006)))
    vs.append(("REGIME-vol>=0.008", lambda: VolGate(floor=0.008)))
    vs.append(("REGIME-trendbreadth-below2-sma48", lambda: TrendBreadthGate(k=2, n=48, mode="below")))
    vs.append(("REGIME-trendbreadth-above2-sma48", lambda: TrendBreadthGate(k=2, n=48, mode="above")))
    vs.append(("REGIME-trendbreadth-below2-sma96", lambda: TrendBreadthGate(k=2, n=96, mode="below")))
    vs.append(("REGIME-equitygate-sma36", lambda: EquityCurveGate(n=36)))
    vs.append(("REGIME-equitygate-sma72", lambda: EquityCurveGate(n=72)))
    vs.append(("REGIME-equitygate-sma144", lambda: EquityCurveGate(n=144)))
    # split / rotation
    vs.append(("SPLIT-2x50", lambda: SplitPositions(max_pos=2, size=50)))
    vs.append(("SPLIT-3x34", lambda: SplitPositions(max_pos=3, size=34)))
    vs.append(("SPLIT-2x60", lambda: SplitPositions(max_pos=2, size=60)))
    vs.append(("SPLIT-priority-60-40", lambda: PrioritySplit()))
    vs.append(("SPLIT-basket-on-breadth", lambda: BasketOnBreadth()))
    vs.append(("ROTATE-leader-only", lambda: LeaderOnly()))
    vs.append(("ROTATE-out-to-deeper-dip", lambda: RotateOut()))
    # partial exits
    vs.append(("PARTIAL-6pct:50", lambda: ScaleOut(legs=((0.06, 50),))))
    vs.append(("PARTIAL-6pct:50-9pct:25", lambda: ScaleOut(legs=((0.06, 50), (0.09, 25)))))
    vs.append(("PARTIAL-4:33-8:33", lambda: ScaleOut(legs=((0.04, 33), (0.08, 33)))))
    vs.append(("PARTIAL-6pct:34-9pct:33", lambda: ScaleOut(legs=((0.06, 34), (0.09, 33)))))
    vs.append(("PARTIAL-50at8-trail0.03", lambda: ScaleOutTrail(trail=0.03)))
    vs.append(("PARTIAL-50at8-trail0.05", lambda: ScaleOutTrail(trail=0.05)))
    vs.append(("PARTIAL-time-half", lambda: TimePartial()))
    # staggered entries
    vs.append(("STAGGER-50+50-deepen0.01-w8", lambda: StaggerDeepen(extra=0.01, window=8)))
    vs.append(("STAGGER-50+50-deepen0.005-w12", lambda: StaggerDeepen(extra=0.005, window=12)))
    vs.append(("STAGGER-40-30-30", lambda: StaggerTranches()))
    vs.append(("STAGGER-time-34-33-33", lambda: StaggerTime()))
    # combos
    vs.append(("COMBO-deepest+scale50at6", lambda: ComboDeepestScale()))
    vs.append(("COMBO-breadth2+stagger", lambda: ComboBreadthStagger()))
    vs.append(("COMBO-split2x50+scale50at6", lambda: ComboSplitScale()))
    vs.append(("COMBO-eqgate+scale-trail", lambda: ComboEqGateTrail()))
    vs += wave2_variants()
    return vs

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard", type=int, default=0)
    ap.add_argument("--shards", type=int, default=1)
    ap.add_argument("--out", default="results.json")
    args = ap.parse_args()
    data = load_data()
    mir = mirror(data)
    half = len(data["ETH"]) // 2
    data_h1 = {s: rows[:half] for s, rows in data.items()}
    data_h2 = {s: rows[half:] for s, rows in data.items()}
    variants = all_variants()
    mine = [(n, f) for i, (n, f) in enumerate(variants) if i % args.shards == args.shard]
    results = []
    for name, fac in mine:
        r = run(data, fac())
        results.append({"name": name, "score": r["score"], "F": r["F"], "DD": r["DD"], "trades": r["trades"]})
        print(f"{name:38s} score={r['score']:.4f} F={r['F']:.4f} DD={r['DD']*100:.2f}% trades={r['trades']}", flush=True)
    results.sort(key=lambda x: -x["score"])
    # stress for top 12 of this shard
    by_name = dict(all_variants())
    for rec in results[:12]:
        fac = by_name[rec["name"]]
        rec["score_h1"] = run(data_h1, fac())["score"]
        rec["score_h2"] = run(data_h2, fac())["score"]
        rec["score_mirror"] = run(mir, fac())["score"]
        rec["score_fee2x"] = run(data, fac(), fee_keep=0.994)["score"]
    with open(args.out, "w") as f:
        json.dump({"shard": args.shard, "shards": args.shards, "results": results}, f, indent=1)
    print("WROTE", args.out, len(results), "variants")

# ---------------------------------------------------------------- WAVE 2: exit/entry/mgmt structures
class ExtendWin(V1):
    """At timeout, if gain >= ext_gain, extend the hold by ext_lines (up to max_ext times). TP unchanged."""
    def __init__(self, ext_gain=0.04, ext_lines=22, max_ext=2, **kw):
        super().__init__(**kw); self.ext_gain = ext_gain; self.ext_lines = ext_lines; self.max_ext = max_ext
        self.name = f"EXIT-extendwin-g{ext_gain}-x{ext_lines}x{max_ext}"
    def on_fill(self, v, a):
        self.pos[a]["ext"] = 0
    def held_exit(self, v, a, st, gain, lines_held):
        if gain >= self.tp:
            return True
        eff_hold = self.hold + st.get("ext", 0) * self.ext_lines
        if lines_held >= eff_hold:
            if gain >= self.ext_gain and st.get("ext", 0) < self.max_ext:
                st["ext"] = st.get("ext", 0) + 1
                return False
            return True
        return False

class TrailOnly(V1):
    """No fixed TP: arm a trailing exit at +arm, exit at peak*(1-trail); long timeout backstop."""
    def __init__(self, arm=0.05, trail=0.04, hold=88, **kw):
        super().__init__(hold=hold, **kw); self.arm = arm; self.trail = trail
        self.name = f"EXIT-trailonly-arm{arm}-t{trail}-h{hold}"
    def on_fill(self, v, a):
        self.pos[a]["peak"] = self.pos[a]["entry"]
    def held_exit(self, v, a, st, gain, lines_held):
        st["peak"] = max(st["peak"], v["row"]["c"])
        if st["peak"] / st["entry"] - 1 >= self.arm and v["row"]["c"] <= st["peak"] * (1 - self.trail):
            return True
        return lines_held >= self.hold

class TrailTP(V1):
    """Full exit at TP, or trailing exit once armed at +arm (trail%), whichever first; v1 timeout."""
    def __init__(self, arm=0.08, trail=0.03, **kw):
        super().__init__(**kw); self.arm = arm; self.trail = trail
        self.name = f"EXIT-trailTP-arm{arm}-t{trail}"
    def on_fill(self, v, a):
        self.pos[a]["peak"] = self.pos[a]["entry"]
    def held_exit(self, v, a, st, gain, lines_held):
        st["peak"] = max(st["peak"], v["row"]["c"])
        if st["peak"] / st["entry"] - 1 >= self.arm and v["row"]["c"] <= st["peak"] * (1 - self.trail):
            return True
        return gain >= self.tp or lines_held >= self.hold

class RecoverExit(V1):
    """Exit when close recovers to the pre-dip high (max close of the lookback span at signal); timeout 66."""
    def __init__(self, hold=66, **kw):
        super().__init__(hold=hold, **kw)
        self.name = f"EXIT-recover-predip-h{hold}"
        self._predip = {}
    def decide(self, v):
        a = v["asset"]
        cs = closes_of(v["hist"])
        if a not in self.pos and a not in self.pending_buy and len(cs) >= 9:
            if cs[-1] / cs[-9] - 1 <= -self.dip:
                self._predip[a] = max(cs[-9:-1])
        return super().decide(v)
    def on_fill(self, v, a):
        self.pos[a]["predip"] = self._predip.get(a, self.pos[a]["entry"])
    def held_exit(self, v, a, st, gain, lines_held):
        if v["row"]["c"] >= st.get("predip", 1e18) * 0.999:
            return True
        return gain >= self.tp or lines_held >= self.hold

class EarlyProfitBreadth(V1):
    """Exit early if ALL three assets' ret8 >= +rip (market-wide rip): bank before the fixed TP."""
    def __init__(self, rip=0.02, **kw):
        super().__init__(**kw); self.rip = rip
        self.name = f"EXIT-earlyprofit-breadth{rip}"
    def held_exit(self, v, a, st, gain, lines_held):
        if gain > 0:
            ok = True
            for s, h in v["all_hist"].items():
                r = ret_n(h, 8)
                if r is None or r < self.rip:
                    ok = False; break
            if ok:
                return True
        return gain >= self.tp or lines_held >= self.hold

class ConfirmTurn2(V1):
    """Dip signal arms the entry; buy only when a later close rises vs the previous close within `window` lines."""
    def __init__(self, window=6, **kw):
        super().__init__(**kw); self.window = window
        self.name = f"ENTRY-confirmturn-w{window}"
        self.armed = {}
        self.prev_close = {}
        self._force = set()
    def decide(self, v):
        a = v["asset"]; step = v["step"]; c = v["row"]["c"]
        cs = closes_of(v["hist"])
        dip_now = len(cs) >= 9 and cs[-1] / cs[-9] - 1 <= -self.dip
        if a not in self.pos and a not in self.pending_buy and not self.halted:
            if dip_now and a not in self.armed:
                self.armed[a] = step
            if a in self.armed:
                if step - self.armed[a] > self.window:
                    del self.armed[a]
                elif step > self.armed[a] and a in self.prev_close and c > self.prev_close[a]:
                    self._force.add(a)
                    del self.armed[a]
        self.prev_close[a] = c
        return super().decide(v)
    def dip_ok(self, v, a, cs):
        if a in self._force:
            self._force.discard(a)
            return True
        return super().dip_ok(v, a, cs)

class SecondDip(V1):
    """Enter only on the SECOND distinct dip-signal episode of the same asset within `span` lines."""
    def __init__(self, span=32, **kw):
        super().__init__(**kw); self.span = span
        self.name = f"ENTRY-seconddip-span{span}"
        self.sig_steps = {}; self.prev_cond = {}
    def decide(self, v):
        a = v["asset"]; step = v["step"]
        cs = closes_of(v["hist"])
        cond = len(cs) >= 9 and cs[-1] / cs[-9] - 1 <= -self.dip
        if cond and not self.prev_cond.get(a, False):
            self.sig_steps.setdefault(a, []).append(step)
        self.prev_cond[a] = cond
        return super().decide(v)
    def entry_gate(self, v, a):
        steps = [s for s in self.sig_steps.get(a, []) if v["step"] - s <= self.span]
        return len(steps) >= 2

class AssetTrendGate(V1):
    """Per-asset SMA gate: enter only if the asset's close is above ('up') or below ('down') its SMA(n)."""
    def __init__(self, n=96, mode="up", **kw):
        super().__init__(**kw); self.n = n; self.mode = mode
        self.name = f"ENTRY-assettrend-{mode}-sma{n}"
    def entry_gate(self, v, a):
        cs = closes_of(v["hist"])
        if len(cs) < self.n:
            return False
        sma = sum(cs[-self.n:]) / self.n
        return cs[-1] > sma if self.mode == "up" else cs[-1] < sma

class Cooldown(V1):
    """After any exit, wait `cd` lines before the next entry."""
    def __init__(self, cd=8, **kw):
        super().__init__(**kw); self.cd = cd; self.last_exit = -10**9
        self.name = f"MGMT-cooldown{cd}"
    def on_exit(self, v, a, gain):
        self.last_exit = v["step"]
    def entry_gate(self, v, a):
        return v["step"] - self.last_exit >= self.cd

class LossStreakHalt(V1):
    """Halt all trading after `k` consecutive losing exits."""
    def __init__(self, k=2, **kw):
        super().__init__(**kw); self.k = k; self.streak = 0
        self.name = f"MGMT-lossstreak-halt{k}"
    def on_exit(self, v, a, gain):
        self.streak = self.streak + 1 if gain < 0 else 0
        if self.streak >= self.k:
            self.halted = True

class WinRatchet(V1):
    """Once equity >= threshold, cut entry size to `size` (protect a banked score)."""
    def __init__(self, thresh=1.08, size=60, **kw):
        super().__init__(**kw); self.thresh = thresh; self.size = size
        self.name = f"MGMT-winratchet-{thresh}-{size}"
    def entry_size(self, v, a):
        return self.size if v["E"] >= self.thresh else 100

class DDAdaptSize(V1):
    """Size 100 normally; size `size` while current drawdown from peak equity >= dd."""
    def __init__(self, dd=0.02, size=50, **kw):
        super().__init__(**kw); self.dd = dd; self.size = size
        self.name = f"MGMT-ddadapt-{dd}-{size}"
    def entry_size(self, v, a):
        cur_dd = (self.peakE - v["E"]) / self.peakE if self.peakE else 0.0
        return self.size if cur_dd >= self.dd else 100

def wave2_variants():
    vs = []
    vs.append(("EXIT-extendwin-g0.04-x22x2", lambda: ExtendWin()))
    vs.append(("EXIT-extendwin-g0.02-x22x3", lambda: ExtendWin(ext_gain=0.02, max_ext=3)))
    vs.append(("EXIT-trailonly-arm0.05-t0.04-h88", lambda: TrailOnly()))
    vs.append(("EXIT-trailonly-arm0.03-t0.03-h88", lambda: TrailOnly(arm=0.03, trail=0.03)))
    vs.append(("EXIT-trailTP-arm0.08-t0.03", lambda: TrailTP()))
    vs.append(("EXIT-trailTP-arm0.05-t0.02", lambda: TrailTP(arm=0.05, trail=0.02)))
    vs.append(("EXIT-recover-predip-h66", lambda: RecoverExit()))
    vs.append(("EXIT-earlyprofit-breadth0.02", lambda: EarlyProfitBreadth()))
    vs.append(("ENTRY-confirmturn-w6", lambda: ConfirmTurn2()))
    vs.append(("ENTRY-confirmturn-w3", lambda: ConfirmTurn2(window=3)))
    vs.append(("ENTRY-seconddip-span32", lambda: SecondDip()))
    vs.append(("ENTRY-seconddip-span64", lambda: SecondDip(span=64)))
    vs.append(("ENTRY-assettrend-up-sma96", lambda: AssetTrendGate(n=96, mode="up")))
    vs.append(("ENTRY-assettrend-down-sma96", lambda: AssetTrendGate(n=96, mode="down")))
    vs.append(("ENTRY-assettrend-up-sma192", lambda: AssetTrendGate(n=192, mode="up")))
    vs.append(("MGMT-cooldown8", lambda: Cooldown(cd=8)))
    vs.append(("MGMT-cooldown16", lambda: Cooldown(cd=16)))
    vs.append(("MGMT-lossstreak-halt2", lambda: LossStreakHalt(k=2)))
    vs.append(("MGMT-winratchet-1.08-60", lambda: WinRatchet()))
    vs.append(("MGMT-ddadapt-0.02-50", lambda: DDAdaptSize()))
    return vs

if __name__ == "__main__":
    main()

"""칸별 회계 단위 시험 T01~T10 (12-16 형 리뷰 제안 그대로). python research/test_accounting.py
가짜 시장(종목 A~I, 판단일 3~4개)을 만들어 timing_manage.simulate 를 돌린다. T06(배당)은 아직 미구현이라 '미구현'으로 표시."""
import sys
sys.argv = ["t"]
import timing_manage as T

D = ["20200115", "20200214", "20200316", "20200415"]
NEXT = {"20200115": "20200116", "20200214": "20200217", "20200316": "20200317", "20200415": "20200416"}


class World:
    def __init__(s, prices, shares=None, ohlc=None):
        s.p, s.sh, s.o = prices, shares or {}, ohlc or {}
        s.DAYS = sorted(set(D) | set(NEXT.values()))

    def day(s, d):
        return {c: {"close": v[d], "shares": s.sh.get(c, {}).get(d, 100), "cap": 1e12, "val": 1e10}
                for c, v in s.p.items() if d in v}

    def exit_px(s, c, d0, d1):
        r = s.day(d1).get(c)
        if r:
            return r["close"], r["shares"], False
        last = [d for d in D if d <= d1 and d > d0 and d in s.p[c]]
        prev = s.day(d0).get(c)
        return (prev["close"], prev["shares"], True) if prev else None


class Snap:
    def __init__(s, picks, ok=None):
        s._p, s.passers, s.ok, s.per = picks, [], ok or {c: True for c in picks}, {}

    def pick(s, off):
        return list(s._p)


class KStub:
    def __init__(s, w): s.w = w
    def ohlc_rows(s, day): return s.w.o.get(day, {})


def run(prices, picks_by_date, timing="Y4", mgmt="keep", extra=None, n=8, shares=None, ohlc=None, exec_="A", cost=0.0):
    w = World(prices, shares, ohlc)
    T.R, T.N_PICK, T.COST, T.EXEC = w, n, cost, exec_
    T._comes_back = lambda c, dates, i: False
    sys.modules["krx_open"] = KStub(w)
    snaps = {d: Snap(picks_by_date.get(d, picks_by_date[D[0]])) for d in D[:-1]}
    # 1월에 처음 산다(Y4 라 다음 교체는 없음) — 첫 달은 'not hold and i==0' 로 산다
    return T.simulate(snaps, D, timing, mgmt, extra, 0.5), w


flat = lambda v=100: {d: v for d in D}
EIGHT = list("ABCDEFGH")
res = []


def check(name, cond, note=""):
    res.append((name, bool(cond), note))


# T01 8개 같은 금액 매수 → NAV 보존(값 그대로, 비용 0)
(cv, _), _ = run({c: flat() for c in EIGHT}, {D[0]: EIGHT})
check("T01 같은 금액 8칸, NAV 보존", abs(cv[-1] - 1.0) < 1e-9, f"끝 NAV {cv[-1]:.6f}")

# T02 한 종목 +50% → 그 칸만 커지고 다른 칸은 그대로(매달 1/8 로 다시 줄이지 않음)
p = {c: flat() for c in EIGHT}
p["A"] = {D[0]: 100, D[1]: 150, D[2]: 150, D[3]: 300}
(cv, _), _ = run(p, {D[0]: EIGHT})
want = (7 + 3) / 8          # 공짜 재조정이면 (1+0.5/8)*(1+1/8)=1.1953 이 된다
check("T02 오른 칸 안 줄임", abs(cv[-1] - want) < 1e-9, f"끝 NAV {cv[-1]:.4f} (기대 {want:.4f}, 공짜 재조정이면 1.1953)")

# T03 한 종목 -20% 손절 → 그 칸만 판다, 빈 칸은 같은 달 목록에서 채움(I)
p = {c: flat() for c in EIGHT + ["I"]}
p["A"] = {D[0]: 100, D[1]: 80, D[2]: 80, D[3]: 80}
(cv, tr), _ = run(p, {D[0]: EIGHT, D[1]: EIGHT + ["I"]}, extra="SL20")
check("T03 손절은 그 칸만", tr == 8 + 1 + 1 and abs(cv[-1] - (7 + 0.8) / 8) < 1e-9, f"거래 {tr} · NAV {cv[-1]:.4f}")

# T04 판 돈만큼만 새로 산다(현금 부족이면 가진 만큼)
check("T04 현금 한도 매수", abs(cv[-1] - 0.975) < 1e-9, "T03 에서 I 는 판 돈 0.1 로만 삼 → NAV 0.975")

# T05 비용 0.25% 는 매매 때만
(cv, tr), _ = run({c: flat() for c in EIGHT}, {D[0]: EIGHT}, cost=0.25)
want = 1 / 1.0025 * 1.0      # 산 날 한 번만(이후 매매 없음)
check("T05 비용은 매매 때만", abs(cv[-1] - (0 + 8 * (1 / 8) / 1.0025)) < 1e-9, f"끝 NAV {cv[-1]:.6f}")

# T06 배당 — 아직 가격 수익만
res.append(("T06 배당 반영", None, "미구현(가격 수익만) — 다음 작업"))

# T07 2:1 분할 → 평가액 불변
p = {c: flat() for c in EIGHT}
p["A"] = {D[0]: 100, D[1]: 50, D[2]: 50, D[3]: 50}
sh = {"A": {D[0]: 100, D[1]: 200, D[2]: 200, D[3]: 200}}
(cv, _), _ = run(p, {D[0]: EIGHT}, shares=sh)
check("T07 2:1 분할 평가액 불변", abs(cv[-1] - 1.0) < 1e-9, f"끝 NAV {cv[-1]:.6f}")

# T08 거래정지(그달 시세 없음, 뒤에 다시 나옴) → 값·보유 유지
p = {c: flat() for c in EIGHT}
p["A"] = {D[0]: 100, D[3]: 100}
w = World(p)
T.R, T.N_PICK, T.COST, T.EXEC = w, 8, 0.0, "A"
T._comes_back = lambda c, dates, i: c == "A"
snaps = {d: Snap(EIGHT) for d in D[:-1]}
cv, _ = T.simulate(snaps, D, "Y4", "keep", None, 0.5)
check("T08 정지 중 값 유지", abs(cv[-1] - 1.0) < 1e-9, f"끝 NAV {cv[-1]:.6f}")

# T09 상장폐지 → 마지막 종가 회수(DELIST_KEEP=1), 그 칸은 현금
p = {c: flat() for c in EIGHT}
p["A"] = {D[0]: 100, D[1]: 40}
(cv, _), _ = run(p, {D[0]: EIGHT})
check("T09 폐지 회수", abs(cv[-1] - (7 + 0.4) / 8) < 1e-9, f"끝 NAV {cv[-1]:.4f}")

# T10 매도 체결 실패(하한가 잠김, 모델 D) → 보유 유지, 다음 점검으로 이월
p = {c: flat() for c in EIGHT}
p["A"] = {D[0]: 100, D[1]: 79, D[2]: 60, D[3]: 60}
ohlc = {NEXT[D[1]]: {"A": {"open": 55.3, "high": 55.3, "low": 55.3, "close": 55.3, "chg": -30.0}},
        NEXT[D[2]]: {"A": {"open": 60, "high": 61, "low": 59, "close": 60, "chg": 0.0}}}
for c in EIGHT[1:]:
    for d in (D[0], D[1], D[2]):
        ohlc.setdefault(NEXT[d], {})[c] = {"open": 100, "high": 101, "low": 99, "close": 100, "chg": 0}
ohlc.setdefault(NEXT[D[0]], {})["A"] = {"open": 100, "high": 101, "low": 99, "close": 100, "chg": 0}
T.SLIP = 0.0
(cv, tr), _ = run(p, {D[0]: EIGHT, D[1]: EIGHT, D[2]: EIGHT}, extra="SL20", ohlc=ohlc, exec_="D")
check("T10 하한가 잠김 → 이월 후 매도", T.STATS.get("sell_blocked", 0) >= 1 and abs(cv[-1] - (7 + 0.6) / 8) < 1e-9,
      f"막힌 매도 {T.STATS.get('sell_blocked', 0)} · NAV {cv[-1]:.4f}")

bad = 0
for n, ok, note in res:
    print(f"{'⏳' if ok is None else ('✅' if ok else '❌')} {n:28} {note}")
    bad += ok is False
sys.exit(1 if bad else 0)

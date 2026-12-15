"""step_ret 분할·병합·유증 경계 시험(12-16 형 리뷰). python research/test_step_ret.py
마지막 줄(2배 주식수 + 주가 -40%)은 '2:1 분할 후 +20%' 와 시세만으로 구분이 안 된다 — 알려진 한계(기업행사 자료 필요)."""
import sys
sys.argv = ["t"]
import timing_manage as T


class F:
    def __init__(s, v0, e): s.v0, s.e = v0, e
    def day(s, d): return {"X": s.v0} if d == "a" else {}
    def exit_px(s, c, a, b): return s.e


CASES = [("2:1 분할", (10000, 100), (5000, 200, False), 1.0, True),
         ("1:2 병합", (5000, 200), (10000, 100, False), 1.0, True),
         ("5:1 분할 +10%", (10000, 100), (2200, 500, False), 1.1, True),
         ("유증 1.5배 -10%", (10000, 100), (9000, 150, False), 0.9, True),
         ("평소 +5%", (10000, 100), (10500, 100, False), 1.05, True),
         ("유증 2배 -40% (모호)", (10000, 100), (6000, 200, False), 0.6, False)]
bad = 0
for n, v0, e, want, must in CASES:
    T.R = F({"close": v0[0], "shares": v0[1]}, e)
    r, how = T.step_ret("X", "a", "b")
    ok = abs(r - want) < 1e-6
    bad += must and not ok
    print(f"{n:20} {r:.3f} {how:6} {'OK' if ok else ('FAIL' if must else '알려진 한계')}")
sys.exit(1 if bad else 0)

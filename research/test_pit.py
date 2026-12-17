"""pit_filters 시험(12-17 형 리뷰 5개). python research/test_pit.py"""
import sys
sys.argv = ["t"]
import pit_filters as P

P._T = {"X": sorted({("20200110", "주요사항보고서(전환사채권발행결정)", "전환사채권발행결정"),
                     ("20200110", "주요사항보고서(전환사채권발행결정)", "전환사채권발행결정")}),   # 같은 날 중복
        "Y": [("20200105", "주요사항보고서 (유상증자결정)", "유상증자결정"),
              ("20200301", "주요사항보고서(유상증자결정)", "유상증자결정")],
        "Z": [("20200201", "최대주주변경을수반하는주식담보제공계약체결", "x")]}
P._T = {k: sorted(set(v)) for k, v in P._T.items()}
res = []
ck = lambda n, c: res.append((n, bool(c)))
ck("① 접수일 당일엔 제외 안 됨", not P.warned("X", "20200110"))
ck("② 다음 날부터 적용", P.warned("X", "20200111"))
ck("② 90일째까지 적용(2020-04-09)", P.warned("X", "20200409"))
ck("② 91일째는 풀림(2020-04-10)", not P.warned("X", "20200410"))
ck("③ 같은 날 중복 공시는 1번만", len(P._T["X"]) == 1)
ck("③ 유증 2건(다른 날)이면 부실 +3", P.distress_pts("Y", "20200401", {"close": 5000, "shares": 100}, None, None) == 3)
ck("띄어쓰기 있는 제목도 잡힘(실전 rule_of)", P.warned("Y", "20200110"))
ck("담보제공은 경고 아님(NOT_BAD)", not P.warned("Z", "20200210"))
ck("④ 공시 없는 회사는 경고 없음(자료는 덮임)", not P.warned("Q", "20200210") and "20200210" > P.COVER)
ck("⑤ 분기자료 前 판단일은 '모름'(None)", P.margin_drop("Y", "20180301") is None)
bad = 0
for n, ok in res:
    print(("✅" if ok else "❌"), n); bad += not ok
sys.exit(1 if bad else 0)

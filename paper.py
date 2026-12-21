"""모의 계좌 — 추천 8 을 '정해 둔 규칙대로' 굴려 본다. 실제 돈은 안 쓴다(2026-11-13 사용자: 모의로 검증한 뒤 실제 돈).

규칙(research/timing_manage.py · timing_ops.py 에서 합격한 것, 바꾸지 않는다)
  시작        처음 돈 날의 '이번 달 추천 8' 을 그날 종가로 같은 금액씩, 1주 단위로 산다.
              시작 금액 = 가장 비싼 종목 2주 값(수수료 포함) × 8, 100만 원 단위 올림(11-13 사용자: 400만, 남는 돈은 예수금).
              2주씩 똑같이 사면 한 주 값 차이로 한 종목이 73% 가 돼 규칙 검증이 안 된다.
  매달 15일   (그날 또는 그 뒤 첫 실행 하루만) 산 값보다 20% 넘게 빠진 종목을 판다.
  해마다 8월  같은 점검 날에 규칙(PER 15 미만·매출 +10%)에서 빠진 종목도 판다.
  판 칸은     그날 바로 추천 목록 순서(추천 → 미리보기 → 나머지 후보 시총순)에서 안 가진 종목으로 채운다.
              그날 판 종목은 다시 안 산다(다시 사도 +10.2% · 안 사면 +10.7%, timing_ops rebuy — 차이 작고 덜 헷갈린다).
  그 외 날    아무것도 안 한다. 값만 매긴다(매일 보고 팔면 오히려 나빴다: 매일 +3.9% vs 매달 +10.2%).
  비용        사고팔 때마다 0.25%. 값은 거래소 Open API 종가(krx_open).
  폐지·거래정지 10영업일 넘게 값이 없으면 마지막 종가로 판다.

점검한 날에만 폰으로 알린다(ntfy + 웹푸시) — 판 것·산 것, 없으면 '바꿀 것 없음'.

  python paper.py             # 매일 작업에서(recommend.py 다음)
  python paper.py --dry       # 저장·알림 없이 오늘 무엇을 할지
상태: DATA_DIR/paper.json · 화면용: DATA_DIR/paper_holdings.csv · paper_trades.csv · paper_nav.csv
"""
import json
import math
import os
import subprocess
import sys
from datetime import date, datetime

import config
import krx_open

STATE = config.DATA_DIR / "paper.json"
REC = config.DATA_DIR / "recommend.csv"
MIN_TOP_SHARES = 2       # 가장 비싼 종목도 이만큼은 사지게 시작 금액을 정한다
SLOTS = 8
COST = 0.0025
STOP = 0.20
REBAL_MONTH = 8
CHECK_DAY = 15
STALE_DAYS = 10
# ── 모의 계좌 B(12-17, 형 리뷰: 기존 A 와 나란히 최소 12개월) ─────────────────────────
# 30종목 같은 비중 · 경고 공시·이익률 급락 제외(부실 점수는 안 씀) · 같은 시작금·비용·손절·8월 교체.
# ⟶ 12-21 3번째 판(사용자: '소수점은 현실성 없다'·'8개가 실제로 살 수 있는 수'):
#    모의1 규칙 그대로(큰 2 + 고르게 6 · 부실·상장요건 제외 포함) + 60일 평균 거래대금 10억 이상 · 1주 단위 · 시작 400만.
#    1~2번째 판(30종목·소수점) 기록은 paper_b_v12.json 으로 보관.
# ⟶ 12-21 4번째 판(#12 합격·Codex 리뷰·형 리뷰 동의): 걸러진 후보(3번째 판 조건)를 '영업이익 증가율 큰 순' 으로 세워 위에서 8개.
#    흑자 전환 등 처리(미리 고정): 전년 영업이익 > 0 인 회사만 증가율로 줄 세우고, 전년 ≤ 0(흑자 전환·적자 지속)·값 없음은 그 뒤에 시총순.
#    --bs = 그림자(부채비율 낮은 순 8개): 앱 탭 없이 기록만, 2027-01-15 부터 4번째 판과 같은 날 시작.
B = "--b" in sys.argv or "--bs" in sys.argv
SHADOW = "--bs" in sys.argv
PREFIX = "paper_bs" if SHADOW else ("paper_b" if B else "paper")
SHADOW_START = "20270115"
STATE = config.DATA_DIR / f"{PREFIX}.json"


def load_a():
    p = config.DATA_DIR / "paper.json"
    return json.loads(p.read_text()) if p.exists() else None


def load():
    return json.loads(STATE.read_text()) if STATE.exists() else None


def _b_excluded(r):
    """B 가 빼는 것: 경고 공시('MM/DD 종류')·이익률 급락. 부실·상장요건만인 '제외' 는 B 에선 후보로 둔다."""
    why = r.get("사유", "")
    return bool(why) and any(k in why for k in ("유상증자", "전환사채", "전환청구권행사", "최대주주변경", "영업이익률"))


B_MIN_VAL = 20.0        # 2번째 판 10억(research/liq_test.py) → 4번째 판 20억(#13: 8개로 추릴 때 20억+, +13.5%·MDD -45.7 · 사용자 '거래 없는 회사 사면 고생')
B_BIG = 2               # 3번째 판: 모의1 과 같은 '시총 큰 2 + 고르게 6'


def queue_b():
    """모의1 과 같은 후보(제외 없는 것) 중 거래대금 10억 이상 → 큰 2 + 나머지 같은 간격 6(recommend.py 와 같은 뽑기), 그다음 시총순."""
    rows = config.read_csv(REC) if REC.exists() else []
    ok = sorted((r for r in rows if r.get("구분") in ("추천", "미리보기", "후보") and not r.get("사유")
                 and float(r.get("거래대금억") or 0) >= B_MIN_VAL),
                key=lambda r: -float(r.get("시총억") or 0))
    f = lambda r, k: float(r.get(k) or 0) if (r.get(k) or "").replace("-", "").replace(".", "").isdigit() else None
    if SHADOW:                                        # 그림자: 부채비율 낮은 순(값 없음은 뒤)
        ok = sorted(ok, key=lambda r: (f(r, "부채비율") is None, f(r, "부채비율") or 0))
    else:                                             # 4번째 판: 영업이익 증가율 큰 순
        grow = [r for r in ok if (f(r, "전년영업이익억") or 0) > 0 and f(r, "영업이익억") is not None]
        grow.sort(key=lambda r: -(f(r, "영업이익억") / f(r, "전년영업이익억") - 1))
        ok = grow + [r for r in ok if r not in grow]  # 전년 ≤ 0·값 없음은 뒤(시총순 그대로)
    return ok, {r["종목코드"] for r in rows}


def queue():
    if B:
        return queue_b()
    """채울 순서 — 추천 → 미리보기 → 후보(시총순). 제외는 안 산다."""
    rows = config.read_csv(REC) if REC.exists() else []
    rank = {"추천": 0, "미리보기": 1, "후보": 2}
    ok = [r for r in rows if r.get("구분") in rank]
    ok.sort(key=lambda r: (rank[r["구분"]], 0 if r["구분"] != "후보" else -float(r.get("시총억") or 0)))
    return ok, {r["종목코드"] for r in rows}          # 규칙 통과 = 목록에 있음(제외 포함 — 규칙 자체는 통과)


def value(st, px):
    return st["cash"] + sum(h["qty"] * px.get(h["code"], h["last"]) for h in st["holdings"])


def buy_fill(st, day, prices, today_q, note, skip=()):
    held = {h["code"] for h in st["holdings"]} | set(skip)
    out = []
    for r in today_q:
        if len(st["holdings"]) >= SLOTS:
            break
        c = r["종목코드"]
        p = (prices.get(c) or {}).get("close", 0)
        if c in held or p <= 0:
            continue
        budget = min(st["cash"], value(st, {k: v["close"] for k, v in prices.items()}) / SLOTS)
        qty = int(budget / (p * (1 + COST)))         # 1주 단위 — 칸 값으로 1주도 못 사면 다음 종목
        if qty < 1:
            continue
        st["cash"] -= qty * p * (1 + COST)
        st["holdings"].append({"code": c, "name": r["종목명"], "buy_day": day, "buy_px": p, "qty": qty,
                               "last": p, "last_day": day})
        held.add(c)
        st["trades"].append({"day": day, "kind": "산다", "code": c, "name": r["종목명"], "px": p,
                             "why": note, "ret": ""})
        out.append(f"+ {r['종목명']} {p:,.0f}원 × {qty}주")
    return out


def sell(st, h, day, px, why):
    st["cash"] += h["qty"] * px * (1 - COST)
    st["holdings"].remove(h)
    ret = (px / h["buy_px"] - 1) * 100
    st["trades"].append({"day": day, "kind": "판다", "code": h["code"], "name": h["name"], "px": px,
                         "why": why, "ret": round(ret, 1)})
    return f"- {h['name']} {ret:+.1f}% ({why})"


def is_check(st, day):
    m = day[:6]
    return int(day[6:]) >= CHECK_DAY and m not in st["checked"]


def run(dry=False):
    day, prices = krx_open.nearest(date.today().strftime("%Y%m%d"))
    q, passing = queue()
    if not q:
        print("  추천 목록이 없습니다 — 건너뜀")
        return
    st = load()
    msgs, title = [], ""
    if SHADOW and not st and day < SHADOW_START:
        print(f"  그림자(부채비율 순)는 {SHADOW_START} 부터 — 건너뜀")
        return
    if not st:
        first = q[:SLOTS] if B else [r for r in q if r["구분"] == "추천"][:SLOTS]
        if B:
            cash0 = (load_a() or {}).get("start_cash", 4e6)   # 모의1 과 같은 시작금(400만)
        else:
            top = max((prices.get(r["종목코드"]) or {}).get("close", 0) for r in first)
            cash0 = math.ceil(top * MIN_TOP_SHARES * (1 + COST) * SLOTS / 1e6) * 1e6
        st = {"start": day, "start_cash": cash0, "cash": cash0, "holdings": [], "trades": [], "checked": [day[:6]],
              "nav": []}
        msgs = buy_fill(st, day, prices, first + q, "시작")
        title = f"모의 계좌{' B' if B else ''} 시작 — {len(st['holdings'])}종목"
    else:
        # 값 매기기 · 오래 값이 없는 종목은 마지막 종가로 정리
        for h in list(st["holdings"]):
            r = prices.get(h["code"])
            if r and r["close"] > 0:
                h["last"], h["last_day"] = r["close"], day
            elif (datetime.strptime(day, "%Y%m%d") - datetime.strptime(h["last_day"], "%Y%m%d")).days > STALE_DAYS * 7 // 5 + 1:
                msgs.append(sell(st, h, day, h["last"], "값 없음(폐지·정지)"))
        if is_check(st, day):
            rebal = int(day[4:6]) == REBAL_MONTH
            for h in list(st["holdings"]):
                if h["last"] <= h["buy_px"] * (1 - STOP):
                    msgs.append(sell(st, h, day, h["last"], f"손절 -{STOP * 100:.0f}%"))
                elif B and st.get("sweep_once") and h["code"] not in {r["종목코드"] for r in q[:SLOTS]}:
                    msgs.append(sell(st, h, day, h["last"], f"{st['versions'][-1]['v']} 규칙 밖(거래대금 등)"))
                elif rebal and h["code"] not in passing:
                    msgs.append(sell(st, h, day, h["last"], "8월 교체 — 규칙 탈락"))
            st.pop("sweep_once", None)            # 버전 바뀐 뒤 첫 점검 한 번만 정리
            sold = {t["code"] for t in st["trades"] if t["day"] == day and t["kind"] == "판다"}
            msgs += buy_fill(st, day, prices, q, "빈 칸 채움" if not rebal else "8월 교체", skip=sold)
            st["checked"].append(day[:6])
            title = f"모의 계좌{' B' if B else ''} {int(day[4:6])}월 점검" + ("(8월 교체)" if rebal else "")
            if not msgs:
                msgs = ["바꿀 것 없음"]
    v = value(st, {h["code"]: h["last"] for h in st["holdings"]})
    st["nav"] = [n for n in st["nav"] if n["day"] != day] + [{"day": day, "value": round(v)}]
    total = (v / st["start_cash"] - 1) * 100
    print(f"  {day} 모의 계좌 {v / 1e4:,.0f}만 ({total:+.1f}%) · {len(st['holdings'])}종목 · 예수금 {st['cash'] / 1e4:,.0f}만")
    for m in msgs:
        print("   ", m)
    if dry:
        print("  (--dry: 저장·알림 안 함)")
        return
    STATE.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    export(st, day)
    if title and not SHADOW:
        notify(title, "\n".join(msgs) + f"\n계좌 {total:+.1f}% (시작 {st['start'][:4]}-{st['start'][4:6]}-{st['start'][6:]})")


def next_check(st, day):
    y, m = int(day[:4]), int(day[4:6])
    if day[:6] in st["checked"]:
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return f"{y}-{m:02d}-{CHECK_DAY}"


def export(st, day):
    hold = []
    for h in sorted(st["holdings"], key=lambda h: h["buy_day"]):
        ret = (h["last"] / h["buy_px"] - 1) * 100
        hold.append({"종목명": h["name"], "종목코드": h["code"], "산날": h["buy_day"], "산값": round(h["buy_px"]), "수량": h["qty"],
                     "지금값": round(h["last"]), "수익률": f"{ret:.1f}", "손절선": round(h["buy_px"] * (1 - STOP)),
                     "손절까지": f"{(h['buy_px'] * (1 - STOP) / h['last'] - 1) * 100:.1f}"})
    config.write_csv(config.DATA_DIR / f"{PREFIX}_holdings.csv", hold, allow_empty=True)
    config.write_csv(config.DATA_DIR / f"{PREFIX}_trades.csv", list(reversed(st["trades"])), allow_empty=True)
    config.write_csv(config.DATA_DIR / f"{PREFIX}_nav.csv", st["nav"], allow_empty=True)
    y = int(day[:4]) + (1 if int(day[4:6]) > REBAL_MONTH or f"{day[:4]}08" in st["checked"] else 0)
    ver = (st.get("versions") or [{}])[-1]
    vbase = next((n["value"] for n in reversed(st["nav"]) if n["day"] <= ver.get("from", "")), st["start_cash"])
    config.write_csv(config.DATA_DIR / f"{PREFIX}_meta.csv", [{"버전": ver.get("v", ""), "버전시작": ver.get("from", ""), "버전시작평가액": round(vbase),
        "시작": st["start"], "시작금액": round(st["start_cash"]), "평가일": day, "평가액": round(st["nav"][-1]["value"]), "현금": round(st["cash"]),
        "다음점검": next_check(st, day), "다음교체": f"{y}-08-{CHECK_DAY}"}])


def notify(title, body):
    topic = config._load().get("NTFY_TOPIC", "").strip('"')
    if topic:
        subprocess.run(["curl", "-s", "-m", "20", "-x", "http://127.0.0.1:8118", "-H", f"Title: {title}",
                        "-H", "Tags: chart_with_upwards_trend", "-d", body[:1500], f"https://ntfy.sh/{topic}",
                        "-o", "/dev/null"], check=False)
    try:
        import push
        push.send(os.environ.get("STOCK_OWNER", "minwoo"), title, body, "/#find")
    except Exception as e:                  # 웹푸시가 안 돼도 계좌 기록은 남는다
        print(f"  웹푸시 실패: {e}")


if __name__ == "__main__":
    run(dry="--dry" in sys.argv)

"""이 회사에게 큰 계약 — 공시 금액을 그 회사 매출과 견줘 후보를 뽑는다.

왜 이 방식인가
  발굴 탭은 재무 숫자(PBR·PER·이익률)로 고른다. 그건 누구나 아는 정보이고,
  국면을 갈라 검증해 보니 4번 중 2~3번, 중앙 +1.3~+4.1%p 로 뚜렷하지 않았다.

  반면 '공시 본문을 읽어 금액을 꺼내는 것' 은 이 도구가 유일하게 잘하는
  일이고 증권사 앱이 안 해주는 부분이다. 같은 300억 계약이라도 매출 3조
  회사에는 1%, 매출 800억 회사에는 38% 다 — 뒤쪽만 사건이다.

  그래서 '매출 대비 큰 계약' 을 후보로 삼는다.

먼저 검증하고 나서 화면에 올린다
  급락 신호는 부호가 뒤집혔고, turnaround 는 +15.6%p 가 국면을 갈라 보니
  +3.9%p 로 줄었으며, 위험 신호 EARLY 는 기저율보다 낮았다. 세 번 다
  '좋아 보이던 것' 이 제대로 재니 사라졌다. 이번엔 재고 나서 내놓는다.

실행:
  python picks.py --collect [개월수]   전 시장 계약 공시 목록 수집(캐시)
  python picks.py --amounts [건수]     본문에서 금액 추출(캐시, 이어서 진행)
  python picks.py --verify             국면별 성적 측정
"""

import json
import random
import re
import sys
from datetime import date, timedelta

import config
import disclosure
import risk_scan

RAW = config.DATA_DIR / "picks_raw.csv"
AMT = config.DATA_DIR / "picks_amount.json"

# 계약이 새로 맺어진 것만. 해지·철회는 반대 사건이고, 정정본은 원본과 같은 건이다.
KEEP = ("단일판매", "공급계약", "수주", "기술이전", "라이선스")
DROP = ("해지", "철회", "취소", "변경")

# 매출 대비 이 비율을 넘으면 '이 회사에게 큰 계약' 으로 본다.
BIG = 0.20


def _num(v):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


def collect(months: int) -> None:
    """전 시장 계약 공시 목록을 모아 둔다(본문은 아직 안 읽는다)."""
    end = date.today()
    seen, rows = set(), []
    if RAW.exists():
        rows = config.read_csv(RAW)
        seen = {r["접수번호"] for r in rows}
        print(f"  기존 {len(rows):,}건 이어서")

    for i in range(months):
        m_end = end - timedelta(days=30 * i)
        m_bgn = end - timedelta(days=30 * (i + 1))
        got = 0
        for cls, label in risk_scan.MARKETS.items():
            for it in risk_scan.fetch_month(m_bgn.strftime("%Y%m%d"),
                                            m_end.strftime("%Y%m%d"), cls):
                t = (it.get("report_nm") or "").strip()
                if not any(k in t for k in KEEP) or any(d in t for d in DROP):
                    continue
                if t.startswith("["):          # 정정본은 원본과 같은 사건
                    continue
                rc = it.get("rcept_no", "")
                if not rc or rc in seen:
                    continue
                seen.add(rc)
                rows.append({"접수번호": rc, "일자": it.get("rcept_dt", ""),
                             "종목명": it.get("corp_name", "").strip(),
                             "종목코드": it.get("stock_code", ""),
                             "시장": label, "제목": t[:80]})
                got += 1
        print(f"  {m_bgn}~{m_end}  누적 {len(rows):,}건 (+{got})")
    config.write_csv(RAW, rows)
    print(f"\n저장 → {RAW.name}  {len(rows):,}건")


def amounts(limit: int) -> None:
    """본문을 읽어 계약 금액을 꺼낸다. 캐시에 쌓아 이어서 진행한다."""
    if not RAW.exists():
        raise SystemExit("먼저 --collect 로 목록을 모으세요.")
    done = {}
    if AMT.exists():
        done = json.loads(AMT.read_text(encoding="utf-8"))

    rows = [r for r in config.read_csv(RAW) if r["접수번호"] not in done]
    random.seed(7)                      # 표본이 매번 바뀌면 검증을 못 믿는다
    random.shuffle(rows)
    rows = rows[:limit]
    print(f"  대상 {len(rows):,}건 (이미 읽은 것 {len(done):,}건)")

    ok = 0
    for i, r in enumerate(rows, 1):
        try:
            t = disclosure.fetch_text(r["접수번호"])
        except Exception:
            done[r["접수번호"]] = None
            continue
        # 처음에는 facts() 가 만든 요약 문장에서 '○○억' 을 찾았다. 100건 중
        # 0건이었다 — 이 공시는 요약이 계약 상대방·조건 위주라 금액이 안 들어간다.
        #
        # 정작 본문 표에는 답이 그대로 적혀 있었다.
        #     계약금액(원)   129,583,401,200
        #     최근매출액(원)  659,478,953,752
        #     매출액대비(%)   19.6           ← 회사가 직접 계산해 둔 값
        # 매출을 따로 붙일 필요도 없다. 이 값을 그대로 쓴다.
        done[r["접수번호"]] = _ratio(t)
        ok += done[r["접수번호"]] is not None
        if i % 50 == 0:
            AMT.write_text(json.dumps(done), encoding="utf-8")
            print(f"    {i}/{len(rows)} · 금액 확보 {ok}")
    AMT.write_text(json.dumps(done), encoding="utf-8")
    print(f"\n  금액 확보 {ok}/{len(rows)} · 누적 {len(done):,}건 → {AMT.name}")


def main() -> None:
    a = sys.argv[1:]
    if "--collect" in a:
        n = next((int(x) for x in a if x.isdigit()), 24)
        collect(n)
    elif "--amounts" in a:
        n = next((int(x) for x in a if x.isdigit()), 400)
        amounts(n)
    elif "--verify" in a:
        verify()
    elif "--sweep" in a:
        # KRX 로그인은 한 시간이면 만료된다. 다섯 구간을 한 프로세스에서
        # 돌렸더니 첫 구간만 나오고 나머지 113번이 전부 실패했다.
        # 구간을 지정할 수 있게 해서 한 번에 하나씩 돌린다.
        n = next((int(x) for x in a if x.isdigit()), 0)
        sweep((n,) if n else (5, 21, 63, 126, 252))
    else:
        sys.exit(__doc__)




def _rev_table() -> dict[str, float]:
    """{종목코드: 최근 연매출(억)}. 연도가 여럿이면 뒤(최신)가 남는다."""
    out = {}
    for p in sorted(config.DATA_DIR.glob("market_scan_*.csv")):
        for r in config.read_csv(p):
            v = _num(r.get("매출억"))
            if v and v > 0:
                out[str(r.get("종목코드", "")).zfill(6)] = v
    return out


def _ratio(text: str) -> float | None:
    """공시 표의 '매출액대비(%)'. 없으면 계약금액÷최근매출액으로 낸다."""
    lines = [l.strip() for l in text.splitlines()]
    for i, l in enumerate(lines):
        if l.replace(" ", "").startswith("매출액대비"):
            for j in range(i + 1, min(i + 4, len(lines))):
                v = _num(lines[j])
                if v is not None and 0 < v < 100000:
                    return v / 100.0
    amt = rev = None
    for i, l in enumerate(lines):
        flat = l.replace(" ", "")
        for key, tgt in (("계약금액", "amt"), ("최근매출액", "rev")):
            if flat.startswith(key):
                for j in range(i + 1, min(i + 3, len(lines))):
                    v = _num(lines[j])
                    if v is not None and v > 0:
                        if tgt == "amt" and amt is None:
                            amt = v
                        elif tgt == "rev" and rev is None:
                            rev = v
                        break
    return (amt / rev) if (amt and rev) else None


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def verify(hold_days: int = 182) -> None:
    """계약 공시 뒤 6개월 수익률을 시장과 견준다.

    공시가 난 달을 기준으로 묶는다. 종목마다 따로 시세를 받으면 수천 번을
    두드려야 하는데, 한 달 단위로 묶으면 시장 전체를 한 번에 받아 쓸 수 있다.

    큰 계약(매출 대비 20% 이상)과 작은 계약을 갈라 본다. 둘 다 시장과 같으면
    '계약 공시' 자체는 신호가 아니라는 뜻이고, 큰 것만 앞서면 규모가 신호다.
    """
    if not (RAW.exists() and AMT.exists()):
        raise SystemExit("먼저 --collect 와 --amounts 를 돌리세요.")
    from datetime import datetime
    import krx_open     # 11-11: pykrx(KDM 차단) → 거래소 Open API

    amt = json.loads(AMT.read_text(encoding="utf-8"))
    rev = _rev_table()
    rows = [r for r in config.read_csv(RAW) if amt.get(r["접수번호"])]

    by_month: dict[str, list] = {}
    for r in rows:
        by_month.setdefault(r["일자"][:6], []).append(r)

    big_all, small_all, mkt_all, months = [], [], [], 0
    print(f'{"기준월":<8}{"큰 계약":>8}{"작은 계약":>10}{"시장중앙":>10}{"큰-시장":>9}')
    print("-" * 48)
    for ym in sorted(by_month):
        d0 = datetime.strptime(ym + "01", "%Y%m%d").date()
        d1 = d0 + timedelta(days=hold_days)
        if d1 >= date.today():
            continue
        ch = {}
        try:
            ch = krx_open.price_change(d0.strftime("%Y%m%d"), d1.strftime("%Y%m%d"))
        except Exception as e:
            print(f"{ym:<8}  시세 실패 ({type(e).__name__})")
            continue
        if not ch:
            continue

        big, small = [], []
        for r in by_month[ym]:
            code = str(r["종목코드"]).zfill(6)
            if code not in ch:
                continue
            ratio = amt[r["접수번호"]]          # 이미 매출 대비 비율이다
            (big if ratio >= BIG else small).append(ch[code])
        if len(big) < 3:
            continue
        mk_med = _median(list(ch.values()))
        b, s = _median(big), (_median(small) if small else None)
        months += 1
        big_all += [x - mk_med for x in big]
        small_all += [x - mk_med for x in small]
        mkt_all.append(mk_med)
        print(f"{ym:<8}{b:>7.1f}%{(f'{s:>9.1f}%' if s is not None else '        -')}"
              f"{mk_med:>9.1f}%{b - mk_med:>+8.1f}%p   (n={len(big)})")

    print("-" * 48)
    if not months:
        print("  잴 수 있는 달이 없습니다.")
        return
    print(f"  {months}개월 · 큰 계약 {len(big_all)}건 · 작은 계약 {len(small_all)}건")
    print(f"  큰 계약   시장 대비 중앙 {_median(big_all):+.1f}%p")
    if small_all:
        print(f"  작은 계약  시장 대비 중앙 {_median(small_all):+.1f}%p")
    print("\n  큰 계약만 앞서야 '규모가 신호' 다. 둘 다 앞서면 계약 공시 자체가,")
    print("  둘 다 비슷하면 이 방법은 값어치가 없다는 뜻이다.")




def sweep(horizons=(5, 21, 63, 126, 252)) -> None:
    """보유 기간을 바꿔 가며 잰다. 그리고 업종 효과를 뺀 값도 같이 낸다.

    왜 업종을 빼나
      계약·수주가 나오는 곳은 건설·조선·전력 같은 업종에 몰린다. 그 업종이
      좋았던 시기라면 '계약 공시가 좋다' 가 아니라 '그 업종이 좋았다' 인데,
      전 시장 중앙값과만 견주면 둘이 구분되지 않는다. 같은 업종 안에서
      견줘야 공시 자체의 값어치가 남는다.

    왜 기간을 여러 개 보나
      단타에서만 되는 신호와 오래 들고 가야 되는 신호는 쓰는 법이 다르다.
      한 기간만 재고 '된다/안 된다' 를 말하면 그 기간에만 맞는 이야기가 된다.
    """
    if not (RAW.exists() and AMT.exists()):
        raise SystemExit("먼저 --collect 와 --amounts 를 돌리세요.")
    from datetime import datetime
    import krx_open     # 11-11: pykrx(KDM 차단) → 거래소 Open API

    amt = json.loads(AMT.read_text(encoding="utf-8"))
    sec = {str(r["종목코드"]).zfill(6): r.get("업종명", "")
           for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
    rows = [r for r in config.read_csv(RAW) if amt.get(r["접수번호"])]
    by_month: dict[str, list] = {}
    for r in rows:
        by_month.setdefault(r["일자"][:6], []).append(r)

    print(f'{"기간":<10}{"건수":>7}{"시장대비":>10}{"업종대비":>10}{"이긴달":>9}')
    print("-" * 48)
    for h in horizons:
        vs_mkt, vs_sec, months, won = [], [], 0, 0
        for ym in sorted(by_month):
            d0 = datetime.strptime(ym + "01", "%Y%m%d").date()
            d1 = d0 + timedelta(days=int(h * 1.45))     # 거래일 → 달력일
            if d1 >= date.today():
                continue
            ch = {}
            try:
                ch = krx_open.price_change(d0.strftime("%Y%m%d"), d1.strftime("%Y%m%d"))
            except Exception:
                continue
            if not ch:
                continue
            # 업종별 중앙값을 미리 만들어 둔다
            per_sec: dict[str, list] = {}
            for c, v in ch.items():
                per_sec.setdefault(sec.get(c, ""), []).append(v)
            per_sec = {k: _median(v) for k, v in per_sec.items() if len(v) >= 5}
            mk_med = _median(list(ch.values()))

            picks_ = [r for r in by_month[ym] if str(r["종목코드"]).zfill(6) in ch]
            if len(picks_) < 3:
                continue
            got = [ch[str(r["종목코드"]).zfill(6)] for r in picks_]
            vs_mkt += [x - mk_med for x in got]
            for r in picks_:
                c = str(r["종목코드"]).zfill(6)
                base = per_sec.get(sec.get(c, ""))
                if base is not None:
                    vs_sec.append(ch[c] - base)
            months += 1
            won += _median(got) > mk_med
        if not months:
            continue
        label = {5: "5일(단타)", 21: "1개월", 63: "3개월",
                 126: "6개월(중타)", 252: "1년(장타)"}.get(h, f"{h}일")
        print(f"{label:<10}{len(vs_mkt):>7}{_median(vs_mkt):>+9.1f}%p"
              f"{(_median(vs_sec) if vs_sec else 0):>+9.1f}%p{won}/{months:>8}")
    print("-" * 48)
    print("  업종대비가 0 근처면 '그 업종이 좋았던 것' 이지 공시 덕이 아니다.")


if __name__ == "__main__":
    main()

"""발굴 기준이 실제로 수익을 냈는지 재는 검증.

만들게 된 이유
  발굴 탭은 '양수면 볼 만하다' 고 단정하고 있었다. 그런데 그 점수는 항목을
  더한 점검표일 뿐 수익률과 맞대 본 적이 없었다. 위험 신호 규칙도 검증
  함수를 만들지 않은 채 주석만 있었고, 막상 재 보니 EARLY 는 기저율보다
  못했다. 같은 일을 발굴에서도 되풀이하지 않으려고 만든다.

미래를 훔쳐보지 않도록
  screen.py 는 PBR·PER 을 '오늘' 시세로 계산한다. 그대로 과거를 재면
  나중 가격으로 과거를 고른 셈이 되어 성적이 부풀려진다. 여기서는 기준일
  당시의 시가총액(패널에 남아 있다)으로 다시 계산한다.
  재무도 그때 공개돼 있던 직전 사업연도만 쓴다.

한계 — 이것도 적어 둔다
  · 종가는 액면분할·배당을 반영하지 않은 명목가다
  · 기준일이 하나뿐이라 그 시점 시장 상황을 탄다
  · 뉴스·희석 가산은 과거 재현이 안 돼 뺐다. 여기서 재는 것은
    'shortlist 의 재무 기준' 이지 deep_screen 의 최종 점수가 아니다

실행:  python verify_screen.py [기준일] [비교일]
       python verify_screen.py 20250818 20260814
"""

import sys
from statistics import median

import config
import shortlist as SL


def panel_day(day: str) -> dict[str, dict]:
    p = config.DATA_DIR / "panel" / f"{day}.csv"
    if not p.exists():
        raise SystemExit(f"패널에 {day} 이 없습니다. edge.py 로 먼저 채우세요.")
    return {r["종목코드"]: r for r in config.read_csv(p)}


def num(v):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


def once(t0: str, t1: str, quiet: bool = False) -> dict:

    # 기준일에 공개돼 있던 사업연도. 8월이면 직전 해 결산이 나와 있다.
    fy = str(int(t0[:4]) - 1)
    src = config.DATA_DIR / f"market_scan_{fy}.csv"
    if not src.exists():
        raise SystemExit(f"{src.name} 이 없습니다.")
    scan = config.read_csv(src)

    # turnaround(직전 적자 → 흑자 전환)를 재려면 그 전 해 결산도 있어야 한다.
    # 없으면 그 프로파일만 조용히 빠지는데, 조용히 빠지는 게 제일 나쁘다.
    pfile = config.DATA_DIR / f"market_scan_{int(fy) - 1}.csv"
    prev = {r["종목코드"]: r for r in config.read_csv(pfile)} if pfile.exists() else {}
    if not prev and not quiet:
        print(f"※ {pfile.name} 이 없어 turnaround 는 못 잽니다"
              f" (python market_scan.py {int(fy) - 1} 로 만들 수 있습니다)")

    a, b = panel_day(t0), panel_day(t1)
    if not quiet:
        print(f"기준일 {t0} ({fy}년 결산 기준) → 비교일 {t1}")
        print(f"패널 {len(a):,} / {len(b):,} 종목 · 재무 {len(scan):,} 종목\n")

    rows, rets = [], {}
    for f in scan:
        code = f["종목코드"]
        pa, pb = a.get(code), b.get(code)
        if not pa or not pb:
            continue
        p0, p1, cap = num(pa["종가"]), num(pb["종가"]), num(pa["시총"])
        if not p0 or not p1 or not cap:
            continue
        rets[code] = (p1 / p0 - 1) * 100

        # market_scan 의 PER·PBR 은 그 파일을 만든 날 시세로 계산돼 있다.
        # 그걸 그대로 쓰면 나중 가격으로 과거를 고르는 셈이다. 시총을 되돌려
        # 순이익·자본(사업연도 값이라 시점과 무관)을 꺼낸 뒤, 기준일 시총으로
        # 다시 계산한다.
        cap0 = num(f["시총억"])
        per, pbr = num(f["PER"]), num(f["PBR"])
        net = (cap0 / per) if (cap0 and per and per > 0) else None
        eq = (cap0 / pbr) if (cap0 and pbr and pbr > 0) else None
        cap_t = cap / 1e8          # 원 → 억
        rows.append({
            "종목코드": code, "종목명": f["종목명"],
            "PER": round(cap_t / net, 1) if net and net > 0 else None,
            "PBR": round(cap_t / eq, 2) if eq and eq > 0 else None,
            "이익률": num(f["영업이익률%"]),
            "부채비율": num(f["부채비율%"]),
            "적자": str(f.get("적자", "")).strip() in ("True", "1", "Y", "예"),
            "전년적자": str(prev.get(code, {}).get("적자", "")).strip()
                        in ("True", "1", "Y", "예"),
        })

    base = [rets[r["종목코드"]] for r in rows]
    bmed = median(base)
    out = {"시장": bmed, "n": len(base)}
    if not quiet:
        print(f'{"기준":<12}{"종목수":>7}{"평균":>10}{"중앙값":>10}{"시장대비":>10}{"이긴비율":>10}')
        print("-" * 60)
    for key, prof in SL.PROFILES.items():
        pick = [r for r in rows if prof["조건"](r)]
        if len(pick) < 5:
            if not quiet:
                print(f"{key:<12}{len(pick):>7}   표본 부족")
            continue
        rs = [rets[r["종목코드"]] for r in pick]
        out[key] = (median(rs) - bmed, len(rs), sum(rs) / len(rs))
        if not quiet:
            win = sum(1 for x in rs if x > bmed) / len(rs) * 100
            print(f"{key:<12}{len(pick):>7}{sum(rs)/len(rs):>9.1f}%{median(rs):>9.1f}%"
                  f"{median(rs) - bmed:>+9.1f}%{win:>9.0f}%")
    if not quiet:
        print("-" * 60)
        print(f'{"(전 종목)":<12}{len(base):>7}{sum(base)/len(base):>9.1f}%{bmed:>9.1f}%'
              f'{0:>+9.1f}%{50:>9.0f}%')
    return out


def main() -> None:
    if len(sys.argv) > 2:
        once(sys.argv[1], sys.argv[2])
        return

    # 기준일이 하나면 그날 시장 상황을 탄다. 여러 날에서 같은 방향이 나와야
    # 기준 덕분이라고 말할 수 있다. 패널에 있는 날짜로 한 달 간격 기준일을
    # 잡고, 각각 6개월 뒤와 견준다.
    # 날짜를 숫자로 빼면 안 된다. 20251229 + 600 = 20251629 이라 1월 2일이
    # '6개월 뒤' 로 잡혔다 — 실제로는 나흘이다. 그 상태로 재면 6개월 성과라며
    # 나흘치를 보여 준다. 진짜 날짜로 센다.
    from datetime import datetime, timedelta

    def d2(x):
        return datetime.strptime(x, "%Y%m%d").date()

    days = sorted(p.stem for p in (config.DATA_DIR / "panel").glob("*.csv"))
    starts = []
    for d in days:
        if not starts or (d2(d) - d2(starts[-1])).days >= 30:
            starts.append(d)
    pairs = []
    for d in starts:
        want = d2(d) + timedelta(days=182)
        later = [x for x in days if d2(x) >= want]
        if later:
            pairs.append((d, later[0]))
    if not pairs:
        raise SystemExit("패널 기간이 짧아 6개월 앞을 못 봅니다.")

    print(f"기준일 {len(pairs)}개 · 각각 6개월 뒤와 비교 (중앙값의 시장 대비 차이)\n")
    print(f'{"기준일":<12}{"→ 비교일":<12}{"value":>10}{"quality":>10}'
          f'{"turnaround":>12}{"시장중앙":>10}')
    print("-" * 68)
    got = {"value": [], "quality": [], "turnaround": []}
    for t0, t1 in pairs:
        try:
            r = once(t0, t1, quiet=True)
        except SystemExit:
            continue
        line = f"{t0:<12}{t1:<12}"
        for k, w in (("value", 10), ("quality", 10), ("turnaround", 12)):
            if k in r:
                got[k].append(r[k][0])
                line += f"{r[k][0]:>+{w - 1}.1f}%"
            else:
                line += f'{"-":>{w}}'
        line += f'{r["시장"]:>+9.1f}%'
        print(line)
    print("-" * 68)
    for k, v in got.items():
        if v:
            wins = sum(1 for x in v if x > 0)
            print(f"{k:<12}{len(v)}개 시점 중 {wins}개에서 시장보다 나음 · "
                  f"평균 {sum(v)/len(v):+.1f}%p · 중앙 {median(v):+.1f}%p")
    print("\n한두 시점만 앞서는 것은 우연일 수 있다. 대부분의 시점에서 같은 방향이어야 한다.")
    print("⚠ 여기 기준일들은 6개월 구간이 서로 겹친다 — 7번 앞섰다고 해서")
    print("  7번 확인한 것이 아니다. 실제로 turnaround 가 '7번 모두 앞섬' 으로")
    print("  나왔지만 국면을 갈라 보니(verify_regime.py) 4번 중 3번이었고,")
    print("  그 큰 차이는 마지막 한 해에서 거의 다 나온 것이었다.")
    print("  국면별 성적은 python verify_regime.py 로 볼 것.")


if __name__ == "__main__":
    main()

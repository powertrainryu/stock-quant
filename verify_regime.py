"""발굴 기준을 여러 시장 국면에서 재는 검증.

왜 따로 만들었나
  verify_screen.py 는 우리가 매일 쌓아 온 패널(2025-07~)만 쓸 수 있어서
  측정 기간이 상승장 한 국면뿐이었다. 그 안에서는 turnaround 가 7번 모두
  시장을 앞섰는데, 오르는 장에서만 되는 것인지 알 수가 없었다.
  과거 구간 수익률을 한 번에 받을 수 있어(11-11부터 거래소 Open API, krx_open.price_change)
  2022년 하락장까지 넣어 다시 잰다.

미래를 훔쳐보지 않도록
  기준일은 그 사업연도 결산이 공개된 뒤로 잡는다(3월 결산 → 8월 기준).
  적자·흑자 판정은 그때 공개돼 있던 두 해 재무만 쓴다.

한계
  · 종가는 배당 미반영. 액면분할 등 상장주식수가 두 배 넘게 바뀐 종목은 뺀다
  · 국면마다 종목 수가 다르고, 상장폐지된 종목은 애초에 빠져 있다
    (살아남은 것만 남은 자료라 성적이 실제보다 좋게 나온다)
  · PER·PBR 은 기준일 당시 시가총액으로 다시 계산한다. market_scan 파일에
    적힌 값은 그 파일을 만든 날 시세라서 그대로 쓰면 나중 가격으로 과거를
    고르는 셈이 된다

실행:  python verify_regime.py
"""

import config

WINDOWS = [
    # (사업연도, 기준일, 6개월 뒤)  — 기준일은 결산 공개 뒤 8월
    ("2021", "20220818", "20230217"),
    ("2022", "20230818", "20240219"),
    ("2023", "20240819", "20250218"),
    ("2024", "20250818", "20260217"),
]


def loss_flag(v) -> bool:
    return str(v).strip() in ("True", "1", "Y", "예")


def changes(bgn: str, end: str) -> dict[str, float]:
    # 11-11: pykrx(KDM 자동 접속 차단) → 거래소 Open API. 상장주식수가 크게 바뀐(분할 등) 종목은 krx_open 이 뺀다
    import krx_open
    return krx_open.price_change(bgn, end)


def caps(day: str) -> dict[str, float]:
    """기준일 시가총액(억). PER·PBR 을 그날 기준으로 다시 계산하려고 받는다."""
    import krx_open
    _, rows = krx_open.nearest(day)
    return {c: v["cap"] / 1e8 for c, v in rows.items() if v["cap"] > 0}


def num(v):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def main() -> None:

    print("발굴 기준이 국면을 가리지 않는가 — 기준일 4개 · 각 6개월\n")

    import shortlist as SL
    got = {k: [] for k in SL.PROFILES}
    for fy, t0, t1 in WINDOWS:
        now = config.DATA_DIR / f"market_scan_{fy}.csv"
        was = config.DATA_DIR / f"market_scan_{int(fy) - 1}.csv"
        if not now.exists() or not was.exists():
            print(f"{fy}: 재무 자료 없음")
            continue
        prev = {r["종목코드"]: loss_flag(r.get("적자")) for r in config.read_csv(was)}
        scan = config.read_csv(now)
        ch, cap = changes(t0, t1), caps(t0)

        rows = []
        for f in scan:
            code = f["종목코드"]
            if code not in ch or code not in cap:
                continue
            # 파일에 적힌 PER·PBR 은 그 파일 만든 날 시세다. 시총을 되돌려
            # 순이익·자본(사업연도 값)을 꺼낸 뒤 기준일 시총으로 다시 계산한다.
            c0, per, pbr = num(f["시총억"]), num(f["PER"]), num(f["PBR"])
            net = (c0 / per) if (c0 and per and per > 0) else None
            eq = (c0 / pbr) if (c0 and pbr and pbr > 0) else None
            ct = cap[code]
            rows.append({
                "종목코드": code, "종목명": f["종목명"],
                "PER": round(ct / net, 1) if net and net > 0 else None,
                "PBR": round(ct / eq, 2) if eq and eq > 0 else None,
                "이익률": num(f["영업이익률%"]),
                "부채비율": num(f["부채비율%"]),
                "적자": loss_flag(f.get("적자")),
                "전년적자": prev.get(code, False),
            })

        base = [ch[r["종목코드"]] for r in rows]
        bm = median(base)
        print(f"── {fy}년 결산 · {t0} → {t1} · 전 종목 중앙 {bm:+.1f}% ({len(base)}종목)")
        for key, prof in SL.PROFILES.items():
            pick = [ch[r["종목코드"]] for r in rows if prof["조건"](r)]
            if len(pick) < 5:
                print(f"   {key:<12}{len(pick):>5}   표본 부족")
                continue
            pm = median(pick)
            got[key].append(pm - bm)
            beat = sum(1 for x in pick if x > bm) / len(pick) * 100
            print(f"   {key:<12}{len(pick):>5}{pm:>8.1f}%{pm - bm:>+8.1f}%p"
                  f"{beat:>7.0f}% 이김")
        print()

    print("=" * 58)
    for k, v in got.items():
        if not v:
            continue
        wins = sum(1 for x in v if x > 0)
        print(f"{k:<12}{len(v)}개 국면 중 {wins}개 앞섬 · "
              f"평균 {sum(v)/len(v):+.1f}%p · 중앙 {median(v):+.1f}%p")
    print("\n하락장이 섞여 있는데도 방향이 같아야 '국면을 안 탄다' 고 말할 수 있다.")
    print("한 국면에서만 크게 앞선 것은 그 해 이야기지 기준의 값어치가 아니다.")


if __name__ == "__main__":
    main()

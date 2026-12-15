"""상장폐지·부실 조기 감지 — 시장 전체 공시를 훑는다.

만들게 된 이유
  주가 하락은 시간이 해결할 여지가 있지만 상장폐지는 -100% 이고 복구가 없다.
  그런데 흔히 알려진 위험 신호(자본잠식·불성실공시·소송)는 대부분 상폐 사유가
  발생한 *뒤에* 뜬다. 그때는 이미 거래정지라 팔 수도 없다.

셀리버리(268600) 역추적에서 확인한 것
  2021-09  유상증자 + 전환사채 동시 발행, 기재정정 반복      18개월 전
  2022-08  전환사채 만기전취득이 다섯 달 연속                7개월 전  ← 실질적 마지막 기회
  2023-03  감사의견 비적정 → 상장폐지 사유 발생
  2023-08  자본잠식률 50% 이상 (이미 늦음)

  '전환사채 만기전취득'은 CB 투자자가 조기상환청구권을 행사해 회사가 사채를
  되사주는 것이다. 회사를 가장 가까이서 본 기관이 먼저 나가고 있다는 뜻이라
  조기 신호로서 값이 크다. 다만 만기 도래분 상환일 수도 있으므로
  '반복되는가'가 핵심이며, 1회는 신호로 치지 않는다.

주의 — 이 규칙은 셀리버리 한 사례에서 뽑았다. 과적합 가능성이 있으므로
      다른 상폐 사례로 검증이 필요하다. verify_cases() 로 확인할 수 있다.

실행:  python risk_scan.py [개월수]
       python risk_scan.py 12
"""

import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta


import config

URL = "https://opendart.fss.or.kr/api/list.json"
# 전 시장 훑기 결과를 남겨 둔다 (검증을 다시 돌릴 때 쓴다)
RAW = config.DATA_DIR / "risk_signals_raw.csv"
MARKETS = {"Y": "유가", "K": "코스닥"}

# (등급, 가중치, 키워드들). 등급 CRITICAL 은 이미 늦은 단계다.
TIERS = [
    ("CRITICAL", 100, ["상장폐지", "감사의견거절", "의견거절", "감사의견 비적정",
                       "비적정", "부적정", "자본잠식", "상장적격성"]),
    ("WARNING", 30, ["불성실공시법인지정", "관리종목", "횡령", "배임",
                     "거래정지", "경영권분쟁"]),
    # 2026-08 검증(risk_scan.py 48 --verify) — 더 나쁜 신호가 하나도 없는
    # 종목만 골라 1년 뒤 CRITICAL 발생률을 기저율(3.1%)과 견줬다.
    #   전환사채권발행결정 5.7% (1.9배)   유상증자결정 5.1% (1.7배)
    #   만기전사채취득   4.5% (1.5배)   ← 셀리버리에서 뽑은 신호
    #   최대주주변경     3.7% (1.2배)   감자결정 2.9% (0.9배)
    # 뒤의 둘은 기저율과 다르지 않다 — 아무 종목이나 찍는 것과 같다.
    # 그런데 종목 수는 이 둘이 제일 많아서(EARLY 378개 중 251개) 화면을
    # 채우고 나머지 신호를 묻었다. EARLY 묶음이 0.9배로 나온 이유가 이것이다.
    ("EARLY", 10, ["만기전사채취득", "전환사채권발행결정", "유상증자결정",
                   "유무상증자결정"]),
]

# 반복될 때만 의미가 있는 신호 (1회는 정상 영업일 수 있음)
REPEAT_ONLY = ["만기전사채취득", "전환사채권발행결정", "유상증자결정", "유무상증자결정"]
REPEAT_MIN = 3

# 같은 단어가 들어가도 위험이 아닌 경우.
# 무상증자·액면분할 때의 거래정지는 자본구조 변경 절차일 뿐이고 오히려 호재에 가깝다.
# 이걸 걸러내지 않으면 알테오젠 같은 우량 종목이 CRITICAL 로 찍힌다.
# 어느 키워드든 이 말이 붙으면 위험이 아니라 위험이 '풀린' 것이다.
RESOLVED = ["해제", "취소", "철회", "기각", "각하"]

EXCLUDE = {
    # 실제 공시 문구는 "주식의 병합"처럼 조사가 들어간다. 부분 문자열로 맞춰 둔다.
    "거래정지": ["무상증자", "액면분할", "분할", "병합", "주식배당",
                "전자등록", "말소", "합병"],
    # 상장폐지라는 말이 붙어도 위험이 아닌 경우가 있다.
    # 알테오젠 2025-11-06 은 코스피 이전상장을 위해 코스닥에서 자진 상장폐지하는
    # 절차였다(본문: "상장폐지목적 = 유가증권시장상장"). 부실과 정반대 사건이다.
    "상장폐지": ["승인을위한의안", "의안상정", "종속회사", "타법인", "관계회사",
                "이전상장", "유가증권시장상장", "자진"],
    "상장적격성": ["종속회사", "타법인"],
    # 자회사 증자는 본인 자금난이 아니다. NAVER 가 이것 때문에 걸렸었다.
    "유상증자결정": ["종속회사", "타법인", "관계회사"],
    "유무상증자결정": ["종속회사", "타법인", "관계회사"],
    "전환사채권발행결정": ["종속회사", "타법인", "관계회사"],
    # 감자결정·최대주주변경은 EARLY 에서 뺐다(검증에서 기저율과 같았다).
    # 규칙만 남겨 둔다 — 나중에 다시 넣어 재볼 때 쓴다.
    "감자결정": ["종속회사", "타법인", "관계회사"],
}

# 반복 신호는 '얼마나 짧은 기간에 몰렸는가'가 핵심이다.
# 셀리버리는 다섯 달 연속이었다. 12개월에 흩어진 3회와는 의미가 다르다.
DENSE_DAYS = 180
DENSE_BONUS = 2.0   # 최근 6개월에 몰려 있으면 가중


def is_amendment(title: str) -> bool:
    """[기재정정]·[첨부정정] 등 정정본인가.

    정정본은 원본과 다른 날짜에 올라오므로 날짜 기준 중복 제거로는 걸러지지 않는다.
    유상증자 1건이 결정→정정→정정으로 3건이 되어 로보티즈·알지노믹스가
    잘못 걸렸던 원인이다. 원본이 이미 집계되므로 정정본은 세지 않는다.
    """
    return title.strip().startswith("[")


def classify(title: str) -> list[tuple[str, int, str]]:
    if any(w in title for w in RESOLVED):
        return []          # 해제·취소·철회는 악재가 아니다
    hits = []
    for tier, weight, words in TIERS:
        for w in words:
            if w not in title:
                continue
            if any(x in title for x in EXCLUDE.get(w, [])):
                continue  # 정상 사유 — 위험으로 세지 않는다
            hits.append((tier, weight, w))
            break  # 같은 등급 안에서 중복 계산하지 않는다
    return hits


# 전 시장을 훑는 도중 한 번이라도 못 받으면, 그만큼 위험 신호가 빠진 채로
# 결과가 나온다. 빠진 쪽이 '위험 없음' 으로 보이는 방향이라 특히 나쁘다.
# 어디서 끊겼는지를 기억해 두고, 끊겼으면 파일을 덮어쓰지 않는다.
INCOMPLETE: list[str] = []


def fetch_month(bgn: str, end: str, corp_cls: str) -> list[dict]:
    out, page = [], 1
    while True:
        try:
            body = config.fetch_json(URL, {
                "crtfc_key": config.get("DART_API_KEY"),
                "bgn_de": bgn, "end_de": end, "corp_cls": corp_cls,
                "page_no": page, "page_count": 100,
            })
        except config.FetchFailed as e:
            print(f"    페이지 {page} 실패 ({e}) — 이 구간은 못 읽었습니다")
            INCOMPLETE.append(f"{bgn[:6]}/{corp_cls}")
            return out

        if body.get("status") == "013":       # 조회 자료 없음 — 정상
            return out
        if body.get("status") != "000":
            print(f"    DART 오류: {body.get('message')}")
            INCOMPLETE.append(f"{bgn[:6]}/{corp_cls}")
            return out

        out.extend(body.get("list", []))
        if page >= body.get("total_page", 1):
            return out
        page += 1
        time.sleep(0.05)


def fetch_range(bgn, end) -> list[dict] | None:
    """한 구간의 위험 신호를 저장 형식으로 받는다. 한 번이라도 못 받으면 None.

    반쪽만 받아 덮으면 그 구간에 위험이 '없는' 것이 된다.
    """
    mark, out = len(INCOMPLETE), []
    d = bgn
    while d <= end:
        e = min(d + timedelta(days=29), end)
        for cls, label in MARKETS.items():
            for it in fetch_month(d.strftime("%Y%m%d"), e.strftime("%Y%m%d"), cls):
                title = (it.get("report_nm") or "").strip()
                if is_amendment(title):
                    continue
                for tier, weight, kw in classify(title):
                    out.append({"종목명": it.get("corp_name", "").strip(),
                                "일자": it.get("rcept_dt", ""), "등급": tier,
                                "가중치": weight, "키워드": kw, "제목": title[:120],
                                "시장": label, "종목코드": it.get("stock_code", "")})
        d = e + timedelta(days=1)
    return None if len(INCOMPLETE) > mark else out


def collect(months: int, end=None, cache: bool = False):
    """전 시장 공시를 훑어 종목별 위험 신호를 모은다.

    main() 과 verify_cases() 가 같은 자료를 봐야 해서 함수로 뗐다.
    검증이 수집과 다른 규칙을 쓰면 검증이 아니다.
    """
    end = end or date.today()
    signals = defaultdict(list)   # 종목 → [(일자, 등급, 가중치, 키워드, 제목)]
    market_of, code_of = {}, {}
    seen = set()                  # (종목, 일자, 정규화 제목) — 정정본 중복 제거

    # 48개월치를 훑는 데 한 시간 반이 걸린다. 규칙을 손볼 때마다 그만큼
    # 기다리면 검증을 안 하게 된다 — 실제로 verify_cases 는 만들지도 않은
    # 채 주석만 남아 있었다. 훑은 결과를 남겨 두고 다음부터는 그걸 읽는다.
    if cache and RAW.exists():
        rows = config.read_csv(RAW)
        want = (end - timedelta(days=30 * months)).strftime("%Y%m%d")
        if rows and min(r["일자"] for r in rows) <= want:
            # 저장된 것이 48개월치인데 12개월을 달라고 했으면 잘라 써야 한다.
            # 안 자르면 매일 돌리는 스캔이 4년치를 한 번에 세어, 오래전에
            # 끝난 일로 지금 위험하다고 말하게 된다.
            # 시작 날짜만 보고 재사용했더니, 한 번 저장한 뒤로 새 공시가
            # 들어오지 않았다. 2026-08-14 에 멈춘 자료로 9월 위험 신호를
            # 그리고 있었다 — 끝 날짜도 보고 모자란 만큼 이어 받는다.
            newest = max(r["일자"] for r in rows)
            behind = (end - datetime.strptime(newest, "%Y%m%d").date()).days
            if behind >= 1:          # 10-31: > 3 이라 사흘씩 늦었다(이뮨온시아 10-28 불성실공시가 안 잡힘)
                tail = fetch_range(
                    datetime.strptime(newest, "%Y%m%d").date() - timedelta(days=2), end)
                if tail is None:
                    print(f"  최근 {behind}일을 못 받았습니다 — 지난 자료만 씁니다")
                else:
                    key = {(r["종목명"], r["일자"], r["키워드"], r["제목"]) for r in rows}
                    add = [r for r in tail
                           if (r["종목명"], r["일자"], r["키워드"], r["제목"]) not in key]
                    rows += add
                    rows.sort(key=lambda r: r["일자"])
                    config.write_csv(RAW, rows)
                    print(f"  {newest} 이후 {len(add):,}건 이어받아 저장했습니다")

            rows = [r for r in rows if r["일자"] >= want]
            for r in rows:
                signals[r["종목명"]].append(
                    (r["일자"], r["등급"], int(r["가중치"]), r["키워드"], r["제목"]))
                market_of[r["종목명"]] = r.get("시장", "")
                code_of[r["종목명"]] = r.get("종목코드", "")
            print(f"  지난 수집 결과 사용 — {len(rows):,}건 "
                  f"({min(r['일자'] for r in rows)}~{max(r['일자'] for r in rows)})")
            return signals, market_of, code_of

    for i in range(months):
        m_end = end - timedelta(days=30 * i)
        m_bgn = end - timedelta(days=30 * (i + 1))
        for cls, label in MARKETS.items():
            items = fetch_month(m_bgn.strftime("%Y%m%d"), m_end.strftime("%Y%m%d"), cls)
            for it in items:
                title = (it.get("report_nm") or "").strip()
                if is_amendment(title):
                    continue
                hits = classify(title)
                if not hits:
                    continue
                name = it.get("corp_name", "").strip()
                key = (name, it.get("rcept_dt", ""), " ".join(title.split()))
                if key in seen:
                    continue
                seen.add(key)
                market_of[name] = label
                code_of[name] = it.get("stock_code", "")
                for tier, weight, kw in hits:
                    signals[name].append((it.get("rcept_dt", ""), tier, weight, kw, title))
            print(f"  {m_bgn}~{m_end} {label:<4} {len(items):>5}건 수집")

    if cache and not INCOMPLETE:
        config.write_csv(RAW, [
            {"종목명": n, "일자": d, "등급": t, "가중치": w, "키워드": kw,
             "제목": ttl[:120], "시장": market_of.get(n, ""),
             "종목코드": code_of.get(n, "")}
            for n, sig in signals.items() for d, t, w, kw, ttl in sig])
        print(f"  수집 결과 저장 → {RAW.name}")

    return signals, market_of, code_of


def score_of(sig, asof=None):
    """신호 목록 → (점수, 근거들). asof 를 주면 그날까지만 센다.

    검증할 때는 '그때 알 수 있었던 것' 만으로 매겨야 한다. 나중 자료가
    한 건이라도 섞이면 미래를 보고 맞춘 셈이라 성적이 부풀려진다.
    """
    end = asof or date.today()
    cut = end.strftime("%Y%m%d")
    dense_cut = (end - timedelta(days=DENSE_DAYS)).strftime("%Y%m%d")
    sig = [x for x in sig if x[0] < cut]
    if not sig:
        return 0, [], None

    kw_count, kw_recent = defaultdict(int), defaultdict(int)
    for d, _, _, kw, _ in sig:
        kw_count[kw] += 1
        if d >= dense_cut:
            kw_recent[kw] += 1

    score, reasons = 0, []
    for tier, weight, words in TIERS:
        for w in words:
            n, recent = kw_count.get(w, 0), kw_recent.get(w, 0)
            if not n:
                continue
            if w in REPEAT_ONLY:
                if n < REPEAT_MIN:
                    continue
                dense = recent >= REPEAT_MIN
                score += weight * n * (DENSE_BONUS if dense else 1)
                reasons.append(f"{w}x{n}" + (f"(최근6개월{recent})" if dense else ""))
            else:
                score += weight * min(n, 3)
                reasons.append(f"{w}" + (f"x{n}" if n > 1 else ""))
    if not score:
        return 0, [], None
    top = min((t for _, t, _, _, _ in sig),
              key=lambda t: ["CRITICAL", "WARNING", "EARLY"].index(t))
    return round(score), reasons, top


def verify_cases(months: int = 48) -> None:
    """이 규칙이 실제로 앞서 경고하는가 — 시장 전체로 검증한다.

    지금까지 이 규칙은 셀리버리 한 사례에서 뽑았고, 그 사실을 주석에만
    적어 두고 검증 함수는 만들지 않았다(verify_cases 를 쓰라고 써 놓고
    함수가 없었다). 한 사례에 맞춘 규칙은 그 사례만 맞히기 쉽다.

    검증 방법 — 시점을 갈라서 본다
      1) 오늘로부터 1년 전을 기준선으로 잡는다
      2) 기준선 '이전' 신호만으로 등급을 매긴다 (그때 알 수 있었던 것만)
      3) 기준선 '이후' 에 CRITICAL(상장폐지·감사의견거절·자본잠식 등)이
         실제로 떴는지 본다

    맞힌 비율만 보면 안 된다. 아무 종목이나 찍어도 나오는 비율(기저율)보다
    얼마나 높은지가 규칙의 값어치다. 그래서 배수를 함께 적는다.
    """
    end = date.today()
    line = end - timedelta(days=365)
    print(f"기준선 {line} · 그 전 {months - 12}개월로 등급을 매기고 "
          f"이후 12개월 결과를 본다\n")

    signals, market_of, _ = collect(months, end, cache=True)

    later = {"CRITICAL": set(), "WARNING": set()}
    cut = line.strftime("%Y%m%d")
    for name, sig in signals.items():
        for d, tier, _, _, _ in sig:
            if d >= cut and tier in later:
                later[tier].add(name)

    buckets = defaultdict(list)
    for name, sig in signals.items():
        score, _, tier = score_of(sig, line)
        if score:
            buckets[tier].append(name)

    # 기저율 — 전체 상장사 가운데 몇 %가 그 1년 안에 CRITICAL 을 맞았나.
    listed = {r.get("corp_name") for r in config.read_csv(config.DATA_DIR / "corp_codes.csv")
              if (r.get("stock_code") or "").strip()}
    base_n = len(listed) or 1
    base_hit = len(later["CRITICAL"] & listed) or len(later["CRITICAL"])
    base = base_hit / base_n * 100

    print(f'{"등급":<10}{"종목수":>7}{"이후 CRITICAL":>15}{"적중률":>9}{"기저 대비":>10}')
    print("-" * 54)
    for tier in ("CRITICAL", "WARNING", "EARLY"):
        names = buckets.get(tier, [])
        if not names:
            continue
        hit = sum(1 for n in names if n in later["CRITICAL"])
        rate = hit / len(names) * 100
        lift = rate / base if base else 0
        print(f"{tier:<10}{len(names):>7}{hit:>15}{rate:>8.1f}%{lift:>9.1f}배")
    print("-" * 54)
    print(f'{"(기저율)":<10}{base_n:>7}{base_hit:>15}{base:>8.1f}%{1.0:>9.1f}배')

    early = buckets.get("EARLY", [])
    hit_names = [n for n in early if n in later["CRITICAL"]]
    print(f"\nEARLY 로 미리 잡은 종목 {len(hit_names)}개: "
          + (", ".join(hit_names[:12]) if hit_names else "없음"))
    if early:
        miss = len(later["CRITICAL"]) - len(hit_names)
        print(f"놓친 종목 {miss}개 — 기준선 이후 CRITICAL {len(later['CRITICAL'])}개 중 "
              f"{len(hit_names)}개만 미리 걸렸다 (민감도 "
              f"{len(hit_names) / max(len(later['CRITICAL']), 1) * 100:.0f}%)")
    # EARLY 를 한 덩어리로 보면 안 된다. 셀리버리에서 값이 있었던 것은
    # '만기전사채취득' 하나인데, 유상증자·전환사채 발행까지 같은 등급에
    # 묶여 있어 좋은 신호가 흔한 신호에 묻힐 수 있다. 낱개로 갈라 본다.
    print("\n── EARLY 신호를 낱개로 갈라 보면 ──")
    print(f'{"신호":<22}{"종목수":>7}{"이후 CRITICAL":>15}{"적중률":>9}{"기저 대비":>10}')
    print("-" * 64)
    kw_rows = []
    for _, _, words in TIERS:
        for w in words:
            names = [n for n, sig in signals.items()
                     if any(kw == w and d < cut for d, _, _, kw, _ in sig)]
            if w in REPEAT_ONLY:
                names = [n for n in names
                         if sum(1 for d, _, _, kw, _ in signals[n]
                                if kw == w and d < cut) >= REPEAT_MIN]
            if len(names) < 5:
                continue
            hit = sum(1 for n in names if n in later["CRITICAL"])
            rate = hit / len(names) * 100
            kw_rows.append((rate / base if base else 0, w, len(names), hit, rate))
    for lift, w, n, hit, rate in sorted(kw_rows, reverse=True):
        mark = "  ←" if lift >= 2 else ""
        print(f"{w:<22}{n:>7}{hit:>15}{rate:>8.1f}%{lift:>9.1f}배{mark}")

    # 위 표는 그대로 읽으면 안 된다. 유상증자를 낸 회사 중 상당수는 이미
    # 상장폐지·감사의견 신호도 갖고 있고, 그 회사들이 수치를 끌어올린다
    # (그래서 낱개는 전부 5~9배인데 EARLY 묶음은 0.9배가 나온다).
    # EARLY 신호가 '혼자서' 앞서 경고하는지 보려면, 더 나쁜 신호가 하나도
    # 없는 회사만 남기고 재야 한다. 그게 실제로 쓰는 상황이기도 하다 —
    # 이미 감사의견 거절이 난 회사라면 유상증자를 볼 이유가 없다.
    print("\n── 더 나쁜 신호가 하나도 없는 종목만 (EARLY 가 혼자 값을 하는가) ──")
    print(f'{"신호":<22}{"종목수":>7}{"이후 CRITICAL":>15}{"적중률":>9}{"기저 대비":>10}')
    print("-" * 64)
    dirty = set()
    for name, sig in signals.items():
        if any(t in ("CRITICAL", "WARNING") and d < cut for d, t, _, _, _ in sig):
            dirty.add(name)
    clean_rows = []
    for _, _, words in TIERS[2:]:          # EARLY 만
        for w in words:
            names = [n for n, sig in signals.items()
                     if n not in dirty
                     and any(kw == w and d < cut for d, _, _, kw, _ in sig)]
            if w in REPEAT_ONLY:
                names = [n for n in names
                         if sum(1 for d, _, _, kw, _ in signals[n]
                                if kw == w and d < cut) >= REPEAT_MIN]
            if len(names) < 5:
                print(f"{w:<22}{len(names):>7}{'표본 부족':>15}")
                continue
            hit = sum(1 for n in names if n in later["CRITICAL"])
            rate = hit / len(names) * 100
            clean_rows.append((rate / base if base else 0, w, len(names), hit, rate))
    for lift, w, n, hit, rate in sorted(clean_rows, reverse=True):
        mark = "  ← 값이 있다" if lift >= 2 else ("  ← 무의미" if lift < 1.3 else "")
        print(f"{w:<22}{n:>7}{hit:>15}{rate:>8.1f}%{lift:>9.1f}배{mark}")
    print(f'{"(기저율)":<22}{base_n:>7}{base_hit:>15}{base:>8.1f}%{1.0:>9.1f}배')

    print("\n적중률이 기저율과 비슷하면 이 규칙은 값어치가 없다는 뜻이다.")


def main() -> None:
    months = int(sys.argv[1]) if len(sys.argv) > 1 else 12
    if "--verify" in sys.argv:
        verify_cases(months if months > 12 else 48)
        return
    end = date.today()
    signals, market_of, code_of = collect(months, end, cache=True)

    dense_cut = (end - timedelta(days=DENSE_DAYS)).strftime("%Y%m%d")

    rows = []
    for name, sig in signals.items():
        kw_count, kw_recent = defaultdict(int), defaultdict(int)
        for d, _, _, kw, _ in sig:
            kw_count[kw] += 1
            if d >= dense_cut:
                kw_recent[kw] += 1

        score, reasons = 0, []
        for tier, weight, words in TIERS:
            for w in words:
                n, recent = kw_count.get(w, 0), kw_recent.get(w, 0)
                if not n:
                    continue
                if w in REPEAT_ONLY:
                    if n < REPEAT_MIN:
                        continue  # 1~2회는 정상 영업일 수 있다
                    dense = recent >= REPEAT_MIN
                    score += weight * n * (DENSE_BONUS if dense else 1)
                    reasons.append(f"{w}x{n}" + (f"(최근6개월{recent})" if dense else ""))
                else:
                    score += weight * min(n, 3)
                    reasons.append(f"{w}" + (f"x{n}" if n > 1 else ""))
        score = round(score)

        if not score:
            continue
        top_tier = min((t for _, t, _, _, _ in sig),
                       key=lambda t: ["CRITICAL", "WARNING", "EARLY"].index(t))
        rows.append({
            "종목명": name, "종목코드": code_of.get(name, ""), "시장": market_of.get(name, ""),
            "등급": top_tier, "점수": score, "신호수": len(sig),
            "최근신호일": max(s[0] for s in sig),
            "근거": " · ".join(reasons[:6]),
        })

    # CRITICAL 은 대개 이미 거래정지라 실전 가치가 낮다. 분리해서 보여준다.
    watch = sorted((r for r in rows if r["등급"] != "CRITICAL"), key=lambda r: -r["점수"])
    late = sorted((r for r in rows if r["등급"] == "CRITICAL"), key=lambda r: -r["점수"])
    rows = watch + late

    out = config.DATA_DIR / "risk_scan.csv"
    if INCOMPLETE:
        # 반쪽 결과로 덮어쓰면 '위험 신호가 줄었다' 로 보인다 — 실제로는
        # 못 읽은 것뿐인데. 지난 결과를 그대로 두고 사실을 알린다.
        print(f"\n⚠ {len(INCOMPLETE)}개 구간을 못 읽어 결과가 반쪽입니다"
              f"({', '.join(INCOMPLETE[:4])}). 지난 파일을 그대로 둡니다 — "
              f"위험 신호가 줄어든 것처럼 보이면 안 되기 때문입니다.")
    else:
        config.write_csv(out, rows)

    mark = {"CRITICAL": "🔴", "WARNING": "🟠", "EARLY": "🟡"}
    print(f"\n최근 {months}개월 · 위험 신호 {len(rows)}건 "
          f"(아직 거래 중 {len(watch)} / 이미 늦음 {len(late)})\n")
    print("=== 아직 거래 중 · 지금 팔 수 있는 종목 — 여기가 실전 가치 ===")
    print(f'{"":3}{"종목명":<16}{"코드":<8}{"시장":<6}{"점수":>6}  근거')
    print("─" * 106)
    for r in watch[:30]:
        print(f'{mark[r["등급"]]:<3}{r["종목명"][:14]:<16}{r["종목코드"]:<8}{r["시장"]:<6}{r["점수"]:>6}  {r["근거"][:60]}')
    print(f"\n=== 이미 늦음 (대개 거래정지 — 참고용) {len(late)}건 ===")
    for r in late[:10]:
        print(f'{mark[r["등급"]]:<3}{r["종목명"][:14]:<16}{r["종목코드"]:<8}{r["시장"]:<6}{r["점수"]:>6}  {r["근거"][:50]}')

    print(f"\n{len(rows)}건 저장 → {out}")
    # '🟡 EARLY 가 실제로 값어치 있는 자리다' 라고 단정하고 있었다. 재 보니
    # 그렇지 않았다. 측정한 값을 그대로 적는다.
    print("\n🔴 CRITICAL 은 잘 맞지만(38%·기저 12.5배) 대개 이미 거래정지라 팔 수 없다.")
    print("🟡 EARLY 는 다른 신호가 없을 때 1년 내 CRITICAL 4~6%(기저 3.1% 대비 1.5~1.9배)."
          " 참고 자료일 뿐 단독 매도 근거로 쓰지 말 것.")
    print("민감도 9% — 1년 안에 터진 121곳 중 11곳만 미리 걸렸다. 안 걸렸다고 안전한 게 아니다.")
    print("반복 신호(만기전사채취득 등)는 3회 이상만 집계한다 — 1~2회는 정상 만기상환일 수 있음.")


if __name__ == "__main__":
    main()

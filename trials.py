"""임상시험 현황 — 바이오 종목의 실체를 확인한다.

바이오는 재무로 판단이 안 된다. 매출이 없거나 미미하고 적자가 기본이라
PER·PBR 이 무의미하다. 가치는 파이프라인에 있고, 파이프라인의 실제 상태는
임상 등록기관에 공개돼 있다.

소스: ClinicalTrials.gov API v2 (미국 NIH) — 키·결제 불필요
  세계 최대 임상 등록부. 한국 기업의 임상도 대부분 여기 등록된다.
  국내 전용은 CRIS(질병관리청), 유럽은 EU CTR 이 따로 있으나
  국내 바이오의 해외 임상까지 한 번에 보려면 여기가 가장 낫다.

상태(overallStatus)를 읽는 법
  RECRUITING / ACTIVE_NOT_RECRUITING   진행 중
  COMPLETED                            완료 — 결과는 별도 확인 필요
  TERMINATED / WITHDRAWN / SUSPENDED   중단·철회 — 실패 신호. 공시보다 빠를 수 있다
  UNKNOWN                              등록자가 2년 넘게 갱신 안 함.
                                       조용히 멈춘 임상에서 흔하다

단계별 성공 확률은 업계에서 대략 1상 통과 60~70%, 2상 30~40%,
3상 55~65%, 최종 승인까지 누적 10% 안팎으로 알려져 있다.
초기 단계 파이프라인이 많다고 가치가 큰 것이 아니다.

실행:  python trials.py Alteogen
       python trials.py --watch        # 관심 바이오 종목 일괄
"""

import sys
import time
from collections import Counter

import requests

import config
import universe

API = "https://clinicaltrials.gov/api/v2/studies"

# 종목명(한글) → ClinicalTrials.gov 등록 스폰서명(영문).
# 등록명이 회사명과 다른 경우가 많다. 특히 해외 임상은 현지 자회사 이름으로
# 등록되므로 모회사명으로 찾으면 0건이 나온다 — 디앤디파마텍이 그 예로,
# 실제 등록명은 미국 자회사 'Neuraly' 다.
#
# 매핑을 추가할 때는 반드시 결과 제목을 눈으로 확인할 것.
# 'Protina' 로 검색하면 2건이 나오지만 마그네슘 보충제 연구로, 프로티나와 무관하다.
# 이름이 비슷하다고 붙이면 남의 임상을 우리 것으로 세게 된다.
SPONSORS = {
    "알테오젠": "Alteogen",      # 플랫폼 기술 판매사라 자체 임상이 적다.
                                # 기술을 사간 MSD·GSK 임상은 그쪽 이름으로 등록된다
    "펩트론": "Peptron",
    "에이비엘바이오": "ABL Bio",   # 6건 확인. ABL103·ABL001 로 공시 내용과 일치
    "엘앤씨바이오": "L&C Bio",     # 4건 확인. MegaCarti·유착방지로 공시와 일치
    "알지노믹스": "Rznomics",
    "지투지바이오": "G2GBIO",
    "이뮨온시아": "ImmuneOncia Therapeutics",   # 5건 확인. IMC-001·IMC-002 로 공시와 일치
    "파마리서치": "PharmaResearch",             # 4건 확인. 등록명 'PharmaResearch Co.,Ltd'
    "디앤디파마텍": "Neuraly",    # 미국 자회사 명의로 등록
    # "프로티나": 등록 확인 안 됨. 'Proteina' 0건, 'Protina' 는 동명의 타 연구.
    #             단백질 상호작용 분석 플랫폼이라 자체 임상이 없을 수 있다.
}

# 손으로 적는 목록만 쓰면, 새로 담는 바이오는 아무도 안 넣어 줄 때까지
# 임상이 통째로 비어 있는다(셀트리온이 그랬다). DART 가 영문 상호를 주므로
# 그걸로 찾아보되, 이름이 비슷하다고 덥석 붙이면 남의 임상을 우리 것으로
# 세게 된다 — 'Protina' 가 독일 마그네슘 회사인 것처럼. 그래서 검색 결과의
# 실제 스폰서명이 우리 영문 상호와 맞을 때만 받아들인다.
LEARNED = "trials_sponsors.csv"

# 회사 이름 뒤에 붙는 법인 형태. 비교 전에 떼어 낸다.
SUFFIXES = ("inc", "co", "ltd", "corp", "corporation", "company", "limited",
            "llc", "plc", "gmbh", "ag", "sa", "kk", "therapeutics", "pharma",
            "pharmaceutical", "pharmaceuticals", "bio", "biotech")

# 임상을 볼 만한 업종(DART induty_code 앞 2자리).
#   21 의료용 물질·의약품   / 20 화학   / 70 연구개발업   / 27 의료·정밀기기
BIO_INDUSTRY = ("21", "70")


def _norm(s: str) -> str:
    """비교용으로 회사명을 다듬는다 — 소문자, 기호 제거, 법인 형태 제거."""
    import re as _re
    t = _re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    words = [w for w in t.split() if w not in SUFFIXES]
    return "".join(words)


def _learned() -> dict[str, str]:
    out = {}
    for r in config.read_csv(config.DATA_DIR / LEARNED):
        if r.get("종목명") and r.get("등록명"):
            out[r["종목명"]] = r["등록명"]
    return out


def _remember(name: str, sponsor: str) -> None:
    rows = [r for r in config.read_csv(config.DATA_DIR / LEARNED)
            if r.get("종목명") != name]
    rows.append({"종목명": name, "등록명": sponsor})
    config.write_csv(config.DATA_DIR / LEARNED, rows)


def _query_names(eng: str) -> list[str]:
    """검색에 넣어 볼 이름 후보.

    등록부 검색은 법인 형태를 그대로 넣으면 거의 안 걸린다 —
    'Celltrion, Inc.' 로는 7건, 'Celltrion' 으로는 101건이 나온다.
    떼어 낸 형태를 먼저 넣고, 안 되면 원래 이름으로 다시 본다.
    """
    import re as _re
    bare = _re.split(r"[,(]", eng)[0].strip()
    words = bare.split()
    while words and words[-1].lower().strip(".") in SUFFIXES:
        words.pop()
    out = []
    for cand in (" ".join(words).strip(), bare, eng):
        if cand and cand not in out:
            out.append(cand)
    return out


def discover(name: str, corp_code: str) -> str | None:
    """DART 영문 상호로 등록명을 찾아본다. 확실할 때만 돌려준다."""
    try:
        info = config.fetch_json(
            "https://opendart.fss.or.kr/api/company.json",
            {"crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code})
    except config.FetchFailed:
        return None
    if info.get("status") != "000":
        return None

    eng = (info.get("corp_name_eng") or "").strip()
    induty = (info.get("induty_code") or "")[:2]
    if not eng or induty not in BIO_INDUSTRY:
        return None

    if len(_norm(eng)) < 4:                # 너무 짧으면 남과 겹친다
        return None

    # 검색이 걸렸어도, 실제 스폰서 이름이 우리 회사와 같아야 받아들인다.
    # 이름이 '들어 있다' 정도로는 안 된다. 셀트리온으로 찾으면 셀트리온제약이
    # 걸리는데 둘은 다른 상장사다. 주관사로 정확히 일치해야 한다.
    for cand in _query_names(eng):
        try:
            studies = fetch(cand)
        except Unavailable:
            return None
        if any(role_of(st, cand) == "주관" for st in studies):
            return cand
    return None


def sponsor_of(name: str, corp_code: str = "") -> str | None:
    """종목명 → 등록명. 손목록 → 배운 것 → 새로 찾기 순."""
    if name in SPONSORS:
        return SPONSORS[name]
    learned = _learned()
    if name in learned:
        return learned[name] or None
    if not corp_code:
        return None
    found = discover(name, corp_code)
    _remember(name, found or "")           # 못 찾은 것도 적어 둬 매번 안 두드린다
    return found


def is_clinical(name: str) -> bool:
    """임상을 볼 만한 회사인가. 화면에 '임상' 탭을 낼지 정할 때 쓴다."""
    return bool(SPONSORS.get(name) or _learned().get(name))


STOPPED = {"TERMINATED", "WITHDRAWN", "SUSPENDED"}
ACTIVE = {"RECRUITING", "ACTIVE_NOT_RECRUITING", "ENROLLING_BY_INVITATION", "NOT_YET_RECRUITING"}


class Unavailable(Exception):
    """등록부를 못 읽었다. '임상이 없다' 와는 전혀 다른 얘기다."""


def fetch(sponsor: str) -> list[dict]:
    """스폰서의 임상 목록. 조회가 실패하면 Unavailable 을 던진다.

    예전에는 실패해도 빈 목록을 돌려줬다. 그러면 화면에 '등록된 임상 없음'
    이라고 나가는데, 이건 임상이 정말 없는 것과 글자가 똑같다. 실제로
    ClinicalTrials.gov 가 간헐적으로 500 을 뱉는 동안 펩트론 임상 4건이
    통째로 사라졌고, 아무도 그게 오류인 줄 몰랐다.
    """
    out, token = [], None
    while True:
        params = {"query.spons": sponsor, "pageSize": 100, "format": "json"}
        if token:
            params["pageToken"] = token
        body = None
        for wait in (0, 2, 5):
            if wait:
                time.sleep(wait)
            try:
                res = requests.get(API, params=params, timeout=30)
                res.raise_for_status()
                body = res.json()
                break
            except Exception as e:
                last = e
        if body is None:
            raise Unavailable(f"{sponsor}: {type(last).__name__}")
        out.extend(body.get("studies", []))
        token = body.get("nextPageToken")
        if not token:
            return out
        time.sleep(0.2)


def _prev(path) -> dict:
    """지난번에 저장해 둔 임상 목록을 종목별로 읽는다."""
    import csv
    out = {}
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                out.setdefault(r.get("종목명", ""), []).append(r)
    except OSError:
        pass
    return out


def role_of(study: dict, sponsor: str) -> str | None:
    """이 임상이 우리 회사 것인가. 주관 / 공동 / (아니면 None).

    등록부 검색(query.spons)은 스폰서뿐 아니라 협력사·연구자 이름까지 훑는다.
    그대로 담으면 남의 임상이 우리 것으로 세어진다 — 실제로 셀트리온 검색에
    '셀트리온제약'(별도 상장사) 4건과 무관한 개인 연구 3건이 딸려 왔다.
    이름이 '비슷한' 것으로는 부족하고, 정확히 같아야 주관으로 본다.
    """
    mod = study.get("protocolSection", {}).get("sponsorCollaboratorsModule", {}) or {}
    want = _norm(sponsor)
    lead = _norm((mod.get("leadSponsor") or {}).get("name", ""))
    if lead and lead == want:
        return "주관"
    for c in mod.get("collaborators", []) or []:
        if _norm(c.get("name", "")) == want:
            return "공동"
    return None


def parse(study: dict) -> dict:
    p = study.get("protocolSection", {})
    idm = p.get("identificationModule", {})
    st = p.get("statusModule", {})
    des = p.get("designModule", {})
    cond = p.get("conditionsModule", {})
    phases = des.get("phases") or []
    return {
        "NCT": idm.get("nctId", ""),
        "제목": (idm.get("briefTitle") or "")[:80],
        "단계": "/".join(x.replace("PHASE", "") for x in phases) or "-",
        "상태": st.get("overallStatus", ""),
        "적응증": ", ".join(cond.get("conditions", [])[:2])[:40],
        "대상자": des.get("enrollmentInfo", {}).get("count"),
        "시작": (st.get("startDateStruct", {}) or {}).get("date", ""),
        "완료예정": (st.get("primaryCompletionDateStruct", {}) or {}).get("date", ""),
        # ESTIMATED = 아직 예정, ACTUAL = 실제로 끝난 날. 예정일이 지났는지는 ESTIMATED 일 때만 본다
        "완료유형": (st.get("primaryCompletionDateStruct", {}) or {}).get("type", ""),
        # 10-29: 예전엔 'lastUpdateSubmitDateStruct' 를 읽어 늘 비어 있었다. 등록부 필드는 문자열 하나다
        "갱신": st.get("lastUpdateSubmitDate", ""),
        "결과공개": "Y" if study.get("hasResults") else "N",
    }


# ── 임상 지연 감지(10-29) ─────────────────────────────────────
# 바이오 주가를 크게 흔드는 건 임상 소식인데, '늦어지고 있다'는 공시보다 등록부에 먼저 드러나는 일이 많다.
#   예정일 지남   아직 진행 중(ACTIVE)인데 완료 예정일(ESTIMATED)이 한 달 넘게 지났다 — 등록자가 날짜를 안 고쳤거나 실제로 늦다
#   예정일 밀림   지난번에 받아 둔 예정일보다 뒤로 갔다. 한 번 밀리면 기록(trials_changes.csv)에 1년 남겨 같이 보여 준다
#   결과 미등록   2·3상이 실제 완료(ACTUAL) 뒤 1~3년인데 등록부에 결과가 없다 — 미국 규정상 대상 임상은 1년 안에 올려야 한다(참고용)
#   상태 악화     진행 → 중단·철회·보류로 바뀌었다
# 못 읽으면(날짜 형식이 이상하면) 아무 말도 안 한다 — 틀린 경보보다 비워 두는 쪽.
CHANGES = config.DATA_DIR / "trials_changes.csv"


def _d(s: str):
    from datetime import date
    try:
        y, m, *rest = (s or "").split("-")
        return date(int(y), int(m), int(rest[0]) if rest else 1)
    except (ValueError, TypeError):
        return None


def _months(a, b) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def changes_since(prev: dict, now: dict, today) -> list[dict]:
    """지난번 줄(prev)과 이번 줄(now)을 비교해 기록할 변화를 돌려준다."""
    out = []
    if not prev:
        return out
    pd_, nd = _d(prev.get("완료예정", "")), _d(now.get("완료예정", ""))
    if pd_ and nd and nd > pd_ and now.get("완료유형") != "ACTUAL":
        out.append({"항목": "예정일 밀림", "전": prev["완료예정"], "후": now["완료예정"]})
    ps, ns = prev.get("상태", ""), now.get("상태", "")
    if ps and ns and ps != ns and ns in STOPPED and ps not in STOPPED:
        out.append({"항목": "상태 악화", "전": ps, "후": ns})
    return out


def delay_flags(row: dict, history: list[dict], today) -> list[str]:
    flags = []
    d, kind, st = _d(row.get("완료예정", "")), row.get("완료유형", ""), row.get("상태", "")
    if d and st in ACTIVE and kind != "ACTUAL" and _months(d, today) >= 1:
        flags.append(f"완료예정 {row['완료예정']} 지남({_months(d, today)}개월)")
    # 1상은 결과를 등록부에 안 올리는 게 보통이라(10-29 시험: 완료 1상이 거의 다 걸렸다) 2·3상만,
    # 너무 오래된 건 지금 주가와 무관하니 완료 뒤 1~3년 사이만 본다.
    late2 = any(x in row.get("단계", "") for x in ("2", "3"))
    if d and late2 and st == "COMPLETED" and kind == "ACTUAL" and row.get("결과공개") == "N" and 12 <= _months(d, today) <= 36:
        flags.append(f"완료 {_months(d, today)}개월째 결과 미등록")
    for h in history:
        if h["항목"] == "예정일 밀림":
            flags.append(f"예정일 밀림 {h['전']}→{h['후']}({h['날짜']})")
        elif h["항목"] == "상태 악화":
            flags.append(f"{h['전']}→{h['후']}({h['날짜']})")
    return flags


def _notify(lines: list[str]) -> None:
    """보유 종목에 새 지연·중단이 생겼을 때만 폰(ntfy)으로. 드문 일이라 알림 총량이 거의 안 는다."""
    import subprocess
    topic = config._load().get("NTFY_TOPIC", "").strip('"')
    if not topic or not lines:
        return
    subprocess.run(["curl", "-s", "-m", "20", "-x", "http://127.0.0.1:8118", "-H", "Title: 보유 종목 임상 변화",
                    "-H", "Tags: hourglass", "-d", "\n".join(lines)[:1500], f"https://ntfy.sh/{topic}", "-o", "/dev/null"],
                   check=False)


def show(name: str, sponsor: str) -> list[dict]:
    raw = fetch(sponsor)                           # 실패하면 Unavailable 이 올라간다
    kept, dropped = [], 0
    for st in raw:
        role = role_of(st, sponsor)
        if not role:
            dropped += 1
            continue
        kept.append({**parse(st), "역할": role})
    if dropped:
        print(f"    (검색에 딸려 온 남의 임상 {dropped}건 제외)")
    studies = kept
    if not studies:
        print(f"\n=== {name} ({sponsor}) — 등록된 임상 없음")
        return []

    studies.sort(key=lambda r: r["갱신"], reverse=True)
    counts = Counter(s["상태"] for s in studies)
    stopped = [s for s in studies if s["상태"] in STOPPED]
    active = [s for s in studies if s["상태"] in ACTIVE]
    unknown = [s for s in studies if s["상태"] == "UNKNOWN"]

    print(f"\n{'='*76}\n  {name}  ({sponsor}) — 임상 {len(studies)}건")
    print(f"  진행 {len(active)} · 완료 {counts.get('COMPLETED', 0)} · "
          f"중단/철회 {len(stopped)} · 미갱신 {len(unknown)}")
    print(f"{'='*76}")

    mark = lambda s: "■" if s in STOPPED else ("▶" if s in ACTIVE else (
                     "?" if s == "UNKNOWN" else " "))
    for s in studies[:12]:
        print(f'{mark(s["상태"]):2}{s["단계"]:>5}상  {s["상태"]:<24} {s["제목"][:44]}')
        detail = f'      {s["적응증"] or "-"}'
        if s["대상자"]:
            detail += f' · {s["대상자"]}명'
        if s["갱신"]:
            detail += f' · 갱신 {s["갱신"]}'
        print(detail)

    if stopped:
        print(f'\n  ■ 중단·철회 {len(stopped)}건 — 실패 신호. 사유는 공시·뉴스로 확인할 것')
    if unknown:
        print(f'  ? 미갱신 {len(unknown)}건 — 2년 이상 상태 갱신 없음. 조용히 멈춘 임상일 수 있음')
    return studies


def main() -> None:
    if "--watch" in sys.argv:
        matched, _, _ = universe.resolve()
        # 그룹 이름은 '보유'·'관심' 두 가지다. 예전에 쓰던 '바이오 관심'을
        # 그대로 찾고 있어서, 관심 종목은 SPONSORS 에 등록해도 통째로 빠졌다.
        # (에이비엘바이오·엘앤씨바이오가 그래서 임상이 안 나왔다.)
        targets = [c["corp_name"] for c in matched
                   if c["group"] in ("보유", "관심")]
        out = config.DATA_DIR / "trials.csv"
        old = _prev(out)

        rows, failed = [], []
        codes = {c["corp_name"]: c["corp_code"] for c in matched}
        for nm in targets:
            sp = sponsor_of(nm, codes.get(nm, ""))
            if not sp:
                print(f"\n=== {nm} — 등록부에서 이 회사 임상을 못 찾았습니다")
                continue
            try:
                for s in show(nm, sp):
                    rows.append({"종목명": nm, **s})
            except Unavailable as e:
                # 못 읽었다고 지우면 안 된다. 지난번에 받아 둔 줄을 그대로 둔다.
                keep = old.get(nm, [])
                rows.extend(keep)
                failed.append(nm)
                print(f"\n=== {nm} ({sp}) — 등록부 조회 실패 ({e}). "
                      f"지난 자료 {len(keep)}건 그대로 둡니다")
            time.sleep(0.3)

        if failed and not rows:
            print(f"\n★ 전부 조회 실패 — 파일을 건드리지 않습니다: {', '.join(failed)}")
            return
        if rows:
            from datetime import date, timedelta
            today = date.today()
            prev_by = {(r.get("종목명"), r.get("NCT")): r for v in old.values() for r in v}
            hist = config.read_csv(CHANGES) if CHANGES.exists() else []
            new_h = []
            for r in rows:
                for c in changes_since(prev_by.get((r["종목명"], r["NCT"]), {}), r, today):
                    new_h.append({"날짜": today.isoformat(), "종목명": r["종목명"], "NCT": r["NCT"], **c})
            if new_h:
                hist += new_h
                config.write_csv(CHANGES, hist)
            cut = (today - timedelta(days=365)).isoformat()
            owned = {c["corp_name"] for c in matched if c["group"] == "보유"}
            print(f"\n{'─'*76}\n  임상 지연 점검 ({today})")
            n_flag = 0
            for r in rows:
                h = [x for x in hist if x["NCT"] == r["NCT"] and x["종목명"] == r["종목명"] and x["날짜"] >= cut]
                fl = delay_flags(r, h, today)
                r["지연"] = " · ".join(fl)
                if fl:
                    n_flag += 1
                    print(f"  ⏳ {r['종목명']:<10} {r['NCT']}  {r['단계']}상 {r['제목'][:36]}\n       {r['지연']}")
            if not n_flag:
                print("  지연 신호 없음")
            _notify([f"{h['종목명']} {h['NCT']}: {h['항목']} {h['전']}→{h['후']}" for h in new_h if h["종목명"] in owned])
            config.write_csv(out, rows)
            print(f"\n저장 → {out}" + (f"  (조회 실패: {', '.join(failed)})" if failed else ""))
        return

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    key = args[0]
    show(key, SPONSORS.get(key, key))


if __name__ == "__main__":
    main()

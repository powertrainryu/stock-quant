"""맥클 판단 — 보유·관심 종목의 최근 공시·뉴스를 Claude 가 읽고 톤과 이유를 붙인다.

왜 필요한가
  제목 규칙은 빠르고 일관되지만 말의 결을 못 읽는다. 실제로
    "펩트론 하한가…비만약 허가 호재도 못 살린 바이오"  → '허가' 에 걸려 긍정
    "릴리 본계약 불발 펩트론…상용화 경험이 갈랐나"      → '상업화' 에 걸려 긍정
  이 나갔다. 규칙은 그대로 두고(검증된 통계는 규칙 위에 서 있다), 그 위에
  사람처럼 읽은 판정을 한 줄 더 얹는다. 화면에는 '맥클 · 악재 — 릴리 본계약
  불발 확정' 처럼 붙고, 뉴스 알림도 이 판정을 먼저 쓴다.

어떻게
  claude -p 한 번에 최대 BATCH 건을 묶어 JSON 으로 받는다(구독 계정, 도구 없음).
  한 건은 한 번만 묻는다 — 결과는 judged.csv 에 쌓이고 열쇠는 종류·종목·날짜·제목.
  하루 호출 상한이 있다. 상한에 닿으면 남은 건은 다음 날 묻는다.

지키는 것
  · 비밀값은 프롬프트에 안 들어간다. 제목·날짜·본문 요약뿐이다.
  · 못 물었으면(로그인 안 됨·시간 초과) 아무것도 안 쓴다. 규칙 판정이 그대로 남는다.
  · 맥에 부하를 안 준다 — 바깥 호출 하나뿐이다.

실행:  python judge.py            # 안 물은 것만 묻는다
       python judge.py --dry      # 무엇을 물을지만 센다
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import config

OUT = config.DATA_DIR / "judged.csv"
CALLS = config.DATA_DIR / "judge_calls.json"
CWD = config.DATA_DIR / "judge_cwd"          # CLAUDE.md 가 없는 빈 방에서 부른다

DAYS = 7                 # 이보다 오래된 공시·뉴스는 안 묻는다
BATCH = 40               # 한 번에 묶어 묻는 건수
MAX_CALLS_DAY = 12       # 하루 호출 상한
MAX_CALLS_RUN = 3        # 한 번 실행에서의 상한
TIMEOUT = 150            # 초
TONES = ("호재", "악재", "주의", "중립")
FIELDS = ["id", "종류", "종목명", "일자", "제목", "톤", "이유", "확신", "판정일"]

SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "string"},
                       "톤": {"type": "string", "enum": list(TONES)},
                       "이유": {"type": "string"},
                       "확신": {"type": "string", "enum": ["상", "중", "하"]}},
        "required": ["id", "톤", "이유", "확신"]}}},
    "required": ["items"],
}

PROMPT = """너는 한국 주식을 들고 있는 개인 투자자를 돕는 공시·뉴스 분석가다.
아래 항목 하나하나를 '그 회사 주주' 관점에서 판정한다. 과장하지 말고 제목(과 요약)에 적힌 사실만으로 판단한다.

톤은 넷 중 하나다.
  호재  확정된 좋은 사실 (계약 체결·승인·실적 개선·자사주 매입 등)
  악재  확정된 나쁜 사실 (계약 불발·종료, 판매 금지, 패소, 큰 폭 할인 증자, 임상 실패 등)
  주의  방향이 갈리거나 지켜볼 일 (공장 투자, 제3자배정 투자 유치, 전환사채, 소송 제기, 리픽싱 등)
  중립  시황(올랐다·내렸다), 전망·기대·포부, 절차 안내, 단순 보도

규칙
  · 주가가 올랐다·내렸다·하한가·급등락은 그 자체로는 중립이다. 다만 제목에 원인(불발·종료·금지 등)이 같이 있으면 그 원인으로 판정한다.
  · '기대·전망·주목·가시화' 는 아직 일어나지 않은 일이라 중립이다.
  · 자회사·종속회사의 일은 모회사 주주에겐 영향이 작다 — 대개 주의나 중립이다.
  · 실적 요약에 '전년동기' 비교가 있으면 그것이 기준이다. 직전 분기 대비 증감은 계절성이라 방향으로 쓰지 않는다 (예: "영업이익 감소 · 전년동기 +13%" 는 호재).
  · 회사와 무관한 제목(도박·광고·다른 회사 이야기)은 중립, 확신 하.
  · 이유는 25자 이내 한국어 한 구절. 왜 그 톤인지 사실만 적는다. 추측·조언 금지.
  · 확신: 제목만으로 분명하면 상, 본문을 봐야 확실하면 중, 애매하면 하.

항목(JSON):
"""


def item_id(kind: str, name: str, day: str, title: str) -> str:
    raw = f"{kind}|{name}|{day}|{' '.join((title or '').split())}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def load() -> dict[str, dict]:
    return {r["id"]: r for r in config.read_csv(OUT) if r.get("id")}


def _day8(s: str) -> str:
    return (s or "").replace("-", "")[:8]


def candidates(names, days: int = DAYS) -> list[dict]:
    """최근 DAYS 일 안의 뉴스·공시 중 아직 안 물은 것."""
    cut = (date.today() - timedelta(days=days)).strftime("%Y%m%d")
    done = load()
    out, seen = [], set()
    names = set(names)
    for r in config.read_csv(config.DATA_DIR / "news.csv"):
        nm, day, title = r.get("종목명", ""), _day8(r.get("일자", "")), r.get("제목", "")
        if nm not in names or not title or day < cut:
            continue
        i = item_id("뉴스", nm, day, title)
        if i in done or i in seen:
            continue
        seen.add(i)
        out.append({"id": i, "종류": "뉴스", "종목명": nm, "일자": day, "제목": title, "요약": ""})
    for nm in sorted(names):
        f = config.DATA_DIR / f"deepdive_{nm}.csv"
        for r in config.read_csv(f):
            day, title = _day8(r.get("일자", "")), r.get("제목", "")
            if not title or day < cut:
                continue
            i = item_id("공시", nm, day, title)
            if i in done or i in seen:
                continue
            seen.add(i)
            brief = " ".join(((r.get("사건") or "") + " " + (r.get("요약") or "")).split())[:120]
            out.append({"id": i, "종류": "공시", "종목명": nm, "일자": day, "제목": title, "요약": brief})
    out.sort(key=lambda x: x["일자"], reverse=True)       # 최신부터 — 상한에 걸려도 새것이 먼저
    return out


def make_prompt(items: list[dict]) -> str:
    rows = []
    for x in items:
        row = {"id": x["id"], "종류": x["종류"], "종목": x["종목명"], "일자": x["일자"], "제목": x["제목"]}
        if x.get("요약"):
            row["요약"] = x["요약"]
        rows.append(row)
    return PROMPT + json.dumps(rows, ensure_ascii=False)


def parse_output(text: str, wanted: set[str]) -> list[dict]:
    """claude --output-format json 의 출력 → [{id, 톤, 이유, 확신}]. 모르는 id·톤은 버린다."""
    try:
        d = json.loads(text)
    except ValueError:
        return []
    so = d.get("structured_output") if isinstance(d, dict) else None
    if not so and isinstance(d, dict) and isinstance(d.get("result"), str):
        try:
            so = json.loads(d["result"])
        except ValueError:
            so = None
    items = (so or {}).get("items") if isinstance(so, dict) else None
    out = []
    for x in items or []:
        if not isinstance(x, dict) or x.get("id") not in wanted or x.get("톤") not in TONES:
            continue
        out.append({"id": x["id"], "톤": x["톤"],
                    "이유": " ".join(str(x.get("이유", "")).split())[:40],
                    "확신": x.get("확신") if x.get("확신") in ("상", "중", "하") else "중"})
    return out


def _calls() -> dict:
    try:
        d = json.loads(CALLS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    today = date.today().isoformat()
    return d if d.get("day") == today else {"day": today, "n": 0}


def _bump(d: dict) -> None:
    d["n"] = d.get("n", 0) + 1
    CALLS.write_text(json.dumps(d), encoding="utf-8")


def claude_bin() -> str:
    return shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")


def ask(items: list[dict]) -> list[dict]:
    """한 묶음을 묻는다. 실패하면 빈 목록 — 호출 쪽이 '못 물었다' 로 다룬다."""
    CWD.mkdir(parents=True, exist_ok=True)
    cmd = [claude_bin(), "-p", make_prompt(items), "--tools", "", "--no-session-persistence",
           "--output-format", "json", "--json-schema", json.dumps(SCHEMA, ensure_ascii=False),
           "--max-turns", "1"]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    try:
        p = subprocess.run(cmd, cwd=CWD, env=env, stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"  맥클 판단 실패: {type(e).__name__}")
        return []
    got = parse_output(p.stdout, {x["id"] for x in items})
    if not got:
        tail = (p.stderr or p.stdout or "").strip().splitlines()
        print(f"  맥클 판단 응답 없음: {tail[-1][:80] if tail else '빈 출력'}")
    return got


def run(max_calls: int = MAX_CALLS_RUN, names=None) -> int:
    """안 물은 것을 묻고 저장한다. 새로 붙인 건수를 돌려준다."""
    if names is None:
        import refresh
        names = [c["corp_name"] for c in refresh.targets()]
    todo = candidates(names)
    if not todo:
        print("  맥클 판단: 새로 물을 것 없음")
        return 0
    calls = _calls()
    by_id = {x["id"]: x for x in todo}
    done = load()
    added, used, t0 = 0, 0, time.time()
    for i in range(0, len(todo), BATCH):
        if used >= max_calls or calls["n"] >= MAX_CALLS_DAY:
            print(f"  맥클 판단: 호출 상한 (오늘 {calls['n']}/{MAX_CALLS_DAY}) — {len(todo) - i}건은 다음에")
            break
        batch = todo[i:i + BATCH]
        got = ask(batch)
        used += 1
        _bump(calls)
        if not got:
            break
        today = date.today().strftime("%Y%m%d")
        for g in got:
            x = by_id[g["id"]]
            done[g["id"]] = {"id": g["id"], "종류": x["종류"], "종목명": x["종목명"], "일자": x["일자"],
                             "제목": x["제목"], "톤": g["톤"], "이유": g["이유"], "확신": g["확신"],
                             "판정일": today}
            added += 1
    if added:
        rows = sorted(done.values(), key=lambda r: (r["일자"], r["종목명"]), reverse=True)
        config.write_csv(OUT, rows, fields=FIELDS)
    kinds = {}
    for g in list(done.values())[-added:] if added else []:
        kinds[g["종류"]] = kinds.get(g["종류"], 0) + 1
    print(f"  맥클 판단 {added}건 붙임 ({', '.join(f'{k} {v}' for k, v in kinds.items()) or '-'})"
          f" · {time.time() - t0:.0f}s · 오늘 호출 {calls['n']}/{MAX_CALLS_DAY}")
    return added


def main() -> None:
    if "--dry" in sys.argv:
        import refresh
        names = [c["corp_name"] for c in refresh.targets()]
        todo = candidates(names)
        print(f"물을 것 {len(todo)}건 (뉴스 {sum(1 for x in todo if x['종류'] == '뉴스')} · "
              f"공시 {sum(1 for x in todo if x['종류'] == '공시')}) · 이미 판정 {len(load())}건")
        for x in todo[:8]:
            print(f"  {x['일자']} {x['종류']} {x['종목명']:8s} {x['제목'][:50]}")
        return
    run(max_calls=MAX_CALLS_DAY)


if __name__ == "__main__":
    main()

"""보유 종목의 매수 단가와 수량 — 사람마다 다른 값이라 사용자 폴더에 둔다.

    ~/.side/users/<이름>/positions.csv     종목명,매수단가,수량

왜 universe.txt 에 같이 안 넣나
  그 파일은 '## 보유' 아래 종목 이름만 줄줄이 적는 형식이고, 사람이 직접
  고치기도 한다. 거기에 숫자를 끼워 넣으면 손으로 고치다 깨지기 쉽고,
  이름만 읽는 곳(수집기 전부)이 전부 파싱을 다시 해야 한다.

안 적어도 된다
  매수 정보는 선택이다. 없으면 카드에 수익률이 안 나올 뿐 나머지는 그대로다.
  일부만 적어도 되고(단가만·수량만), 그때는 계산할 수 있는 것만 보여 준다.
"""

import csv

import config

USERS = config.SECRETS.parent / "users"
FIELDS = ["종목명", "매수단가", "수량"]


def path_for(user: str = ""):
    return (USERS / user / "positions.csv") if user else (config.SECRETS.parent / "positions.csv")


def _num(v):
    s = str(v or "").replace(",", "").strip()
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return f if f > 0 else None


def load(user: str = "") -> dict[str, dict]:
    """{종목명: {"단가": float|None, "수량": float|None}}"""
    p = path_for(user)
    if not p.exists():
        return {}
    out = {}
    try:
        with p.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                nm = (r.get("종목명") or "").strip()
                if not nm:
                    continue
                out[nm] = {"단가": _num(r.get("매수단가")), "수량": _num(r.get("수량"))}
    except OSError:
        return {}
    return out


def save_one(user: str, name: str, price, qty) -> None:
    """한 종목의 매수 정보를 넣거나 지운다. 둘 다 비면 그 줄을 없앤다."""
    data = load(user)
    p, q = _num(price), _num(qty)
    if p is None and q is None:
        data.pop(name, None)
    else:
        data[name] = {"단가": p, "수량": q}
    rows = [{"종목명": nm, "매수단가": v["단가"] or "", "수량": v["수량"] or ""}
            for nm, v in sorted(data.items())]
    path = path_for(user)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        # 다 지웠으면 헤더만 남긴다. 파일을 없애면 다음 읽기에서 또 만들어야 한다.
        # 사용자의 매수단가가 든 파일이라, 쓰다 끊겨도 남아 있게 원자적으로 쓴다.
        config.write_csv(path, [], allow_empty=True, fields=FIELDS)
        return
    config.write_csv(path, rows)


def prune(user: str, keep: set[str]) -> None:
    """보유 목록에서 빠진 종목의 매수 정보를 지운다.

    안 지우면 다시 담았을 때 옛날에 적어 둔 단가가 되살아난다.
    """
    data = load(user)
    gone = [nm for nm in data if nm not in keep]
    for nm in gone:
        save_one(user, nm, None, None)


def gain(pos: dict, now: float | None) -> dict | None:
    """지금 값과 비교한 손익. 계산할 게 없으면 None.

    단가만 있으면 수익률까지, 수량까지 있으면 금액도 낸다.
    """
    if not pos or not now:
        return None
    buy, qty = pos.get("단가"), pos.get("수량")
    if not buy:
        return None
    rate = (now - buy) / buy * 100
    out = {"수익률": rate, "매수단가": buy}
    if qty:
        out["수량"] = qty
        out["평가금액"] = now * qty
        out["매수금액"] = buy * qty
        out["평가손익"] = (now - buy) * qty
    return out

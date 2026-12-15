"""네이버 업종(약 79개) 구성종목 받기 → DATA_DIR/naver_upjong.csv.

KRX 업종(26개)은 반도체·2차전지·전자부품이 '전기전자' 하나로 묶여 있어
'요즘 뜨는 섹터' 를 볼 수 없다. 현재 구성으로 과거를 재는 한계는 있다.
"""
import re, sys, time
from pathlib import Path
import requests
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

H = {"User-Agent": "Mozilla/5.0"}
BASE = "https://finance.naver.com"


def get(url):
    r = requests.get(url, headers=H, timeout=15)
    r.encoding = "euc-kr"
    return r.text


top = get(f"{BASE}/sise/sise_group.naver?type=upjong")
groups = re.findall(r'sise_group_detail\.naver\?type=upjong&no=(\d+)"[^>]*>([^<]+)</a>', top)
print(f"업종 {len(groups)}개", flush=True)
rows, fail = [], 0
for no, name in groups:
    try:
        page = get(f"{BASE}/sise/sise_group_detail.naver?type=upjong&no={no}")
        codes = sorted(set(re.findall(r'/item/main\.naver\?code=(\d{6})', page)))
        for c in codes:
            rows.append({"업종번호": no, "업종": name.strip(), "종목코드": c})
    except Exception:
        fail += 1
    time.sleep(0.3)
config.write_csv(config.DATA_DIR / "naver_upjong.csv", rows)
print(f"구성종목 {len(rows):,}행 · 실패 {fail}")

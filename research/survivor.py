"""패널이 '지금 살아 있는 종목' 으로만 만들어졌는지 확인."""
import bisect, csv, sys
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config, explain as ex

files = sorted((config.DATA_DIR / "panel").glob("*.csv"))
codes = {}
for f in files:
    with f.open(encoding="utf-8-sig") as fh:
        codes[f.stem] = {r["종목코드"] for r in csv.DictReader(fh)}
days = sorted(codes)
first, last = codes[days[0]], codes[days[-1]]
print(f"패널 첫날 {len(first):,}종목 · 마지막날 {len(last):,}종목")
print(f"첫날엔 있고 마지막날엔 없는 종목(상장폐지 등): {len(first - last):,}")
print(f"첫날엔 없고 마지막날엔 있는 종목(신규상장 등): {len(last - first):,}")

rows = config.read_csv(config.DATA_DIR / "titles_raw.csv")
dl = [r for r in rows if "정리매매" in r["제목"].replace(" ", "")]
inpanel = 0
for r in dl:
    i = bisect.bisect_left(days, r["일자"])
    if i < len(days) and r["종목코드"] in codes[days[i]]:
        inpanel += 1
print(f"\n'정리매매' 공시 {len(dl)}건 중 공시일 패널에 있는 것 {inpanel}건")
for r in dl[:5]:
    print(f"   {r['일자']} {r['종목명']} {r['종목코드']} · 마지막날 패널에 {'있음' if r['종목코드'] in last else '없음'}")

miss, tot = Counter(), Counter()
for r in rows:
    i = bisect.bisect_right(days, r["일자"])
    if i >= len(days):
        continue
    t = ex.explain(r["제목"])["톤"] or "판정없음"
    tot[t] += 1
    if r["종목코드"] not in codes[days[i]]:
        miss[t] += 1
print("\n판정별 '패널에 없어서' 검증에서 빠진 비율")
for t in sorted(tot, key=lambda k: -miss[k] / tot[k]):
    print(f"   {t:<5} {miss[t]:>5}/{tot[t]:<6} {miss[t]/tot[t]*100:5.1f}%")

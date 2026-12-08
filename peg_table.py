"""
아침 시황 - 토요일 'PEG 점검표' 그림 (peg.json, peg_hold.png=보유종목, peg_watch.png=관심종목, peg_cyber.png=사이버보안)

하는 일
  1) 이격도·RSI 점검표(score_table.py)와 같은 종목 목록(보유·관심·사이버보안)을 쓴다
  2) 야후 파이낸스 Statistics 화면(Valuation Measures 표)의 'PEG Ratio (current)' 와 'Forward P/E' 를 그 화면에서 그대로 읽는다
  3) 내 기준대로 판정한다: PEG 1 미만 = 저평가, 1~2 = 적정, 2 이상 = 고평가
  4) PEG 를 볼 때 조심할 점을 숫자로 표시한다
       - 최근 3년 안에 적자(EPS 0 이하)가 있었으면 → 성장률이 부풀려져 PEG 가 너무 작게 나올 수 있음
       - PEG 가 0.3 미만이면 → 극단값이니 성장률 가정을 확인
       - 직전 분기 PEG 보다 두 배 넘게 변했으면 → 이유 확인 표시
  5) 토요일(한국시간)에만 실행한다. 손으로 시험할 때는 FORCE_SECTIONS 에 peg 를 적는다.
ETF·한국 주식·비트코인처럼 야후에 PEG 가 없는 종목은 표에서 빼고 아래에 이름만 적는다.
숫자는 전부 코드가 계산하고 AI는 쓰지 않는다. 실패해도 멈추지 않는다. 보유 종목 이름은 로그에 찍지 않는다.
"""
import datetime as dt
import html
import json
import os
import re
import time

import requests

import extras
import ma_signals
import score_table

KST = dt.timezone(dt.timedelta(hours=9))
RUN_DAYS = (5,)          # 토요일. 숫자만 고치면 바뀝니다. (월0 화1 수2 목3 금4 토5 일6)
CHEAP, FAIR = 1.0, 2.0   # 내 기준: PEG 1 미만 저평가 · 1~2 적정 · 2 이상 고평가
EXTREME = 0.3            # 이보다 작으면 극단값 경고
LOSS_YEARS = 3           # 최근 몇 년의 EPS 에서 적자를 찾을지

TS_URL = "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{sym}"

VERDICT = {"cheap": ("저평가", "#2fb67a", "white"), "fair": ("적정", "#ffe27a", "#222222"),
           "rich": ("고평가", "#f28c28", "white"), "na": ("계산 불가", "#d9d4c7", "#444444")}


STATS_URL = "https://finance.yahoo.com/quote/{sym}/key-statistics/"


def num(text):
    try:
        return float(str(text).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def fetch_stats(sym):
    """야후 Statistics 화면(사용자가 보는 그 화면)의 Valuation Measures 표를 그대로 읽는다.
    돌려주는 것: 머리줄(Current, 9/30/2026 ...)과 {항목: [값들]}."""
    r = requests.get(STATS_URL.format(sym=sym), headers=extras.HEADERS, timeout=extras.TIMEOUT)
    r.raise_for_status()
    rows = {}
    header = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, flags=re.S):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip()
                 for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, flags=re.S)]
        if not cells:
            continue
        if "Current" in cells and not header:
            header = cells[cells.index("Current"):]
        elif cells[0] and cells[0] not in rows:
            rows[cells[0]] = cells[1:]
    return header, rows


def fetch_eps(sym):
    """최근 연간 희석 EPS (적자 이력 확인용). 못 가져오면 빈 목록."""
    try:
        now = int(time.time())
        r = requests.get(TS_URL.format(sym=sym), headers=extras.HEADERS, timeout=extras.TIMEOUT,
                         params={"symbol": sym, "type": "annualDilutedEPS", "period1": now - 6 * 365 * 86400, "period2": now})
        r.raise_for_status()
        for res in (r.json().get("timeseries") or {}).get("result") or []:
            vals = [x for x in (res.get("annualDilutedEPS") or []) if x and (x.get("reportedValue") or {}).get("raw") is not None]
            vals.sort(key=lambda x: x.get("asOfDate", ""))
            return [float(x["reportedValue"]["raw"]) for x in vals]
    except Exception:
        pass
    return []


def verdict_of(peg):
    if peg is None or peg <= 0:
        return "na"
    if peg < CHEAP:
        return "cheap"
    if peg < FAIR:
        return "fair"
    return "rich"


def row_of(rows, key):
    for k, v in rows.items():
        if k.startswith(key):
            return v
    return []


def analyze(sym, now):
    header, rows = fetch_stats(sym)
    pegs = row_of(rows, "PEG Ratio")
    peg = num(pegs[0]) if pegs else None
    if peg is None:
        raise LookupError("PEG 없음")
    prev = num(pegs[1]) if len(pegs) > 1 else None
    prev_day = header[1] if len(header) > 1 else ""
    fpes = row_of(rows, "Forward P/E")
    fpe = num(fpes[0]) if fpes else None
    tpes = row_of(rows, "Trailing P/E")
    trailing_loss = bool(tpes) and num(tpes[0]) is None
    eps = fetch_eps(sym)[-LOSS_YEARS:]
    time.sleep(0.2)
    bars = score_table.drop_open_bar(ma_signals.fetch_closes(sym, "6mo"), sym, now)
    price, last_day = bars[-1][1], bars[-1][0]
    notes = []
    if trailing_loss or any(v <= 0 for v in eps):
        notes.append("⚠ 최근 적자 이력·PEG 과소 가능")
    if 0 < peg < EXTREME:
        notes.append("⚠ 극단값·성장률 가정 확인")
    if prev and prev > 0 and peg > 0 and (peg / prev >= 2 or peg / prev <= 0.5):
        notes.append(f"⚠ 직전 분기({prev:.2f})보다 크게 변함 · 이유 확인")
    if peg <= 0:
        notes.append("이익 감소 예상 등으로 PEG 가 음수")
    return {"symbol": sym, "price": price, "date": last_day, "peg": peg, "prev": prev, "prev_day": prev_day,
            "fpe": fpe, "verdict": verdict_of(peg), "notes": notes}


# ---------------------------------------------------------------- 그리기

MY_RULE = ["내 기준 (야후 파이낸스 > Statistics > PEG Ratio (current))",
           "• PEG 1 미만 = 저평가 · 1~2 = 적정 · 2 이상 = 고평가",
           "• PEG = PER ÷ 앞으로의 이익 성장률. 성장에 비해 주가가 싼지 비싼지를 한 숫자로 본다"]
CAUTION = ["PEG 볼 때 꼭 같이 볼 점",
           "1. PEG = PER ÷ 성장률이라, 성장률이 엄청 크면 PEG 가 0에 가까워진다",
           "2. 적자였다가 막 흑자로 돌아선 회사는 이익이 0 근처에서 출발해 성장률이 수백 %로 계산된다. "
           "그래서 PEG 가 비정상적으로 작아진다 (예: 이익 $0.76 → $3.27 이면 성장률 +330% 지만, 사업이 4배 좋아진 것과는 다를 수 있음)",
           "3. 그래서 PEG 는 이익이 꾸준히 늘어나는 회사(구글·마이크로소프트 같은 회사)에서 가장 잘 맞고, "
           "막 흑자 전환한 회사는 '저평가'로 과하게 나오기 쉽다",
           "4. 야후의 'Current' 값은 주가 반영이 늦을 때가 있다. 주가가 크게 움직인 주에는 야후 화면의 날짜와 주가를 같이 확인. "
           "직전 분기 PEG 와 비교해 두 배 넘게 변했으면 메모에 표시했다"]


def render(rows, skipped, path, asof_text, title):
    from PIL import Image, ImageDraw, ImageFont
    import calendar_img
    reg, bold = calendar_img.font_files()
    F = lambda size, b=False: ImageFont.truetype(bold if b else reg, size)
    f_title, f_sub, f_head = F(44, True), F(20), F(20, True)
    f_name, f_num, f_small, f_tag, f_pill, f_label = F(24, True), F(24), F(19), F(17, True), F(19, True), F(16)

    W, M, row_h, HEAD_H = 1640, 28, 62, 54
    cols = [("종목", 330), ("주가", 130), ("Forward PER", 150), ("PEG", 110), ("판정", 130), ("직전 분기", 160), ("메모", 0)]
    cols[-1] = ("메모", W - 2 * M - sum(c[1] for c in cols[:-1]))
    widths = [c[1] for c in cols]
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    lines = []
    for block in (MY_RULE, CAUTION):
        for i, ln in enumerate(block):
            lines += [(w, i == 0) for w in score_table.wrap(probe, ln, f_head if i == 0 else f_small, W - 2 * M)]
        lines.append(("", False))
    if skipped:
        lines += [(w, False) for w in score_table.wrap(
            probe, "• 야후 PEG 를 자동으로 못 가져와 뺀 종목(ETF·적자 등 · 필요하면 야후 화면에서 직접 확인): " + ", ".join(skipped), f_small, W - 2 * M)]
    legend_h = sum(36 if h else 29 for _, h in lines) + 70
    H = 130 + HEAD_H + row_h * len(rows) + 30 + legend_h
    img = Image.new("RGB", (W, H), "#fbf7ee")
    dr = ImageDraw.Draw(img)
    dr.text((M, 22), title, font=f_title, fill="#222222")
    dr.text((M, 84), asof_text, font=f_sub, fill="#666666")

    def center(x, w, y, text, font, fill):
        dr.text((x + w // 2, y + row_h // 2), text, font=font, fill=fill, anchor="mm")

    y, x = 130, M
    for name, w in cols:
        dr.rectangle([x, y, x + w, y + HEAD_H], fill="#262626")
        dr.text((x + w // 2, y + HEAD_H // 2), name, font=f_head, fill="white", anchor="mm")
        x += w
    y += HEAD_H
    for i, r in enumerate(rows):
        dr.rectangle([M, y, W - M, y + row_h], fill="#ffffff" if i % 2 == 0 else "#f6f1e4")
        dr.line([M, y + row_h, W - M, y + row_h], fill="#d8d2c2", width=1)
        x = M
        dr.text((x + 14, y + row_h // 2), r["name"], font=f_name, fill="#1a1a1a", anchor="lm")
        if r.get("label"):
            tw = dr.textlength(r["name"], font=f_name)
            dr.text((x + 14 + tw + 8, y + row_h // 2 + 3), r["label"], font=f_label, fill="#8a8578", anchor="lm")
        x += widths[0]
        center(x, widths[1], y, f"${r['price']:,.2f}", f_num, "#1a1a1a")
        x += widths[1]
        center(x, widths[2], y, "—" if r["fpe"] is None else f"{r['fpe']:.1f}배", f_num, "#1a1a1a")
        x += widths[2]
        if r["verdict"] == "cheap":
            dr.rectangle([x + 4, y + 5, x + widths[3] - 4, y + row_h - 5], outline="#0a8f3c", width=4)
        center(x, widths[3], y, f"{r['peg']:.2f}", f_name, "#1a1a1a")
        x += widths[3]
        lab, bgc, fg = VERDICT[r["verdict"]]
        dr.rounded_rectangle([x + 8, y + 9, x + widths[4] - 8, y + row_h - 9], radius=9, fill=bgc)
        center(x, widths[4], y, lab, f_pill, fg)
        x += widths[4]
        center(x, widths[5], y, "—" if r.get("prev") is None else f"{r['prev']:.2f} ({r['prev_day'][:-5]})", f_small, "#555555")
        x += widths[5]
        ls = score_table.wrap(dr, " · ".join(r["notes"]), f_tag, widths[6] - 20)[:2]
        for j, ln in enumerate(ls):
            yy = y + row_h // 2 + (j - (len(ls) - 1) / 2) * 22
            dr.text((x + 12, yy), ln, font=f_tag, fill="#9a4a00" if "⚠" in ln else "#555555", anchor="lm")
        y += row_h
    y += 30
    for text, is_head in lines:
        if text:
            dr.text((M, y), text, font=f_head if is_head else f_small, fill="#222222" if is_head else "#333333")
        y += 36 if is_head else 29
    dr.text((M, H - 44), "* 초록 테두리 = 내 기준(PEG 1 미만) 해당 · PEG 가 낮은 순서 · 참고용이며 투자 판단은 본인이 합니다",
            font=f_small, fill="#888888")
    img.save(path)


# ---------------------------------------------------------------- 실행

def build(items, now):
    rows, skipped, fails = [], [], 0
    for name, sym, label in items:
        if sym.upper().endswith(".KS") or sym.upper().endswith("-USD"):
            continue  # 한국 주식·코인은 야후 PEG 가 없다
        try:
            time.sleep(0.3)
            row = analyze(sym, now)
            row.update({"name": name, "label": label})
            rows.append(row)
        except LookupError:
            skipped.append(name)
        except Exception:
            fails += 1  # 종목 이름은 기록하지 않는다(공개 저장소 로그)
    rows.sort(key=lambda r: (r["peg"] <= 0, r["peg"]))
    return rows, skipped, fails


def main():
    now = dt.datetime.now(KST)
    for f in ("peg.json", "peg_hold.png", "peg_watch.png", "peg_cyber.png"):
        if os.path.exists(f):
            os.remove(f)
    if now.weekday() not in RUN_DAYS and not extras.forced("peg"):
        print("토요일이 아니라서 PEG 점검표는 건너뜁니다.")
        return
    hold = [(h["ko"], ma_signals.yahoo_symbol(h["symbol"]), "") for h in score_table.holdings_list()]
    have = {s.upper() for _, s, _ in hold}
    watch = [(s, s, lab) for s, lab in score_table.WATCH if s.upper() not in have]
    have |= {s.upper() for _, s, _ in watch}
    cyber = [(s, s, lab) for s, lab in score_table.CYBER if s.upper() not in have]
    result = {"generated_at": now.isoformat(), "failures": [], "images": []}
    for title, path, items, head in (("PEG 점검표 · 보유종목", "peg_hold.png", hold, "보유종목"),
                                     ("PEG 점검표 · 관심종목", "peg_watch.png", watch, "관심종목"),
                                     ("PEG 점검표 · 사이버보안", "peg_cyber.png", cyber, "사이버보안")):
        rows, skipped, fails = build(items, now)
        if fails:
            result["failures"].append({"name": f"PEG 계산 실패({head})", "error": f"{fails}개 종목"})
        if not rows:
            continue
        day = max(r["date"] for r in rows)
        asof = f"미국 {day[5:].replace('-', '/')} 종가 기준 · 야후 파이낸스 PEG Ratio · 1 미만이면 저평가(내 기준)"
        try:
            render(rows, skipped, path, asof, title)
            cheap = [r["name"] for r in rows if r["verdict"] == "cheap"]
            cap = f"🔎 {title} · 미국 {day[5:].replace('-', '/')} 종가"
            cap += ("\n★ PEG 1 미만(저평가): " + ", ".join(cheap)) if cheap else "\n이번 주는 PEG 1 미만 종목이 없어요"
            if any("적자" in n for r in rows if r["verdict"] == "cheap" for n in r["notes"]):
                cap += "\n⚠ 저평가 중 최근 적자 이력이 있는 종목은 PEG 가 과소하게 나올 수 있어요"
            result["images"].append({"image": path, "caption": cap})
        except Exception as e:
            result["failures"].append({"name": f"PEG 그림({head})", "error": extras.err_text(e)})
    with open("peg.json", "w", encoding="utf-8") as fp:
        json.dump(result, fp, ensure_ascii=False, indent=2)
    print(f"PEG 점검표: 그림 {len(result['images'])}장")


if __name__ == "__main__":
    main()

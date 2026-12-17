"""
아침 시황 - 목요일 '흐름 체크' (watch.json 을 만든다)

하는 일
  1) 트레이딩뷰 '데일리 체크' 목록과 같은 그룹으로 ETF·주식·지수를 모아, Yahoo Finance(무료)에서 일봉 종가를 가져온다
  2) 종목마다 '최근 5거래일 등락률'과 '선거(11/03 종가) 이후 등락률'을 코드가 계산한다
  3) 200일선(일봉) 대비 몇 % 위/아래인지도 같이 계산한다 (-15% 이하는 따로 모아 알려준다)
  4) 그룹별 평균과 강한 그룹/약한 그룹을 정리한다 (주도주 → 소외주 순환이 일어나는지 보려는 용도)
  5) 목요일(한국시간)에만 실행한다. 손으로 시험할 때는 FORCE_SECTIONS 에 watch 를 적는다.
실패해도 멈추지 않는다 (아침 시황 본문은 그대로 나간다). 숫자는 전부 코드가 계산하고 AI는 쓰지 않는다.
내 보유 종목 표시(⭐보유)는 실행 때만 HOLDINGS 에서 읽어 붙이고, 파일·로그에는 이름을 남기지 않는다.
"""
import datetime as dt
import json
import re
import time

import requests

import extras  # HEADERS·TIMEOUT·HOLDINGS 를 그대로 가져다 쓴다
import ma_signals  # 200일선 계산·구간(광기~공포)을 이동평균선 점검과 똑같이 쓴다

KST = dt.timezone(dt.timedelta(hours=9))

# 흐름 체크를 보내는 요일 (월=0 … 일=6). 목요일(3). 숫자만 고치면 바뀝니다.
RUN_DAYS = (3,)

# 기준일: 미국 중간선거 당일(11/03) 종가. 이 종가 대비 지금까지 얼마나 움직였는지 같이 본다.
ELECTION_DATE = "2026-11-03"
WEEK_BARS = 5  # 최근 5거래일

# (그룹 이름, 이모지, 한 줄 설명, [(심볼, 짧은 이름), ...]) — 종목은 여기서 마음대로 더하고 뺄 수 있습니다.
GROUPS = [
    ("데일리 체크 · 시장 지표", "📊", "공포지수·지수·달러·채권·유가 — 시장 전체 분위기",
     [("^VIX", "VIX 공포지수"), ("^KS11", "코스피"), ("DX-Y.NYB", "달러지수"), ("KRW=X", "원/달러"),
      ("TLT", "미 장기채 TLT"), ("SGOV", "초단기 국채 SGOV"), ("CL=F", "WTI 유가"), ("^IXIC", "나스닥"),
      ("^GSPC", "S&P500"), ("QQQ", "QQQ"), ("^NDX", "나스닥100"), ("^RUT", "러셀2000"), ("IWM", "IWM")]),
    ("데일리 체크 2 · 환율", "💱", "엔·유로 대비 원화",
     [("JPYKRW=X", "엔/원"), ("EURKRW=X", "유로/원")]),
    ("원자재", "⛏", "금·은·구리·희토류·리튬",
     [("GC=F", "금 선물"), ("GLD", "금 ETF"), ("XME", "금속·광산"), ("MP", "MP머티리얼즈"), ("COPX", "구리광산"),
      ("ALB", "앨버말(리튬)"), ("SLV", "은"), ("GDX", "금광"), ("SIL", "은광")]),
    ("에너지", "🛢", "유가·정유·시추 서비스",
     [("CVX", "셰브론"), ("DVN", "데본에너지"), ("XOM", "엑슨모빌"), ("HAL", "핼리버튼"), ("SLB", "SLB"), ("OIH", "원유서비스 ETF")]),
    ("크립토", "🪙", "코인 가격·코인 관련 주식",
     [("ETH-USD", "이더리움"), ("CRCL", "서클"), ("HOOD", "로빈후드"), ("PURR", "PURR"), ("IBIT", "비트코인 ETF"),
      ("BTC-USD", "비트코인"), ("BMNR", "비트마인"), ("COIN", "코인베이스"), ("MSTR", "스트래티지"), ("ASST", "스트라이브")]),
    ("테마 ETF", "🧺", "리튬·보안·드론·우주·양자·반도체·한국 등 테마",
     [("LIT", "리튬"), ("CIBR", "사이버보안"), ("XLE", "에너지"), ("DRNZ", "드론"), ("NASA", "우주"), ("REMX", "희토류"),
      ("IGV", "소프트웨어"), ("XOP", "석유 탐사"), ("DIA", "다우"), ("QTUM", "양자"), ("AIPO", "AI 전력"),
      ("SOXX", "반도체"), ("DRAM", "메모리"), ("ITB", "주택건설"), ("EWY", "한국"), ("WGMI", "비트코인 채굴"), ("URA", "우라늄")]),
    ("레버리지 ETF", "⚠", "단기용·변동 큼 (2~3배)",
     [("TQQQ", "나스닥 3배"), ("SOXL", "반도체 3배"), ("BITU", "비트코인 2배")]),
    ("빅테크", "🏢", "시장을 이끄는 초대형 기술주",
     [("ANT", "앤트로픽"), ("TSLA", "테슬라"), ("META", "메타"), ("MSFT", "마이크로소프트"), ("AMZN", "아마존"),
      ("AAPL", "애플"), ("GOOGL", "알파벳"), ("TSM", "TSMC"), ("NVDA", "엔비디아")]),
    ("반도체 (설계·종합)", "🧠", "AI 칩·CPU·아날로그",
     [("AVGO", "브로드컴"), ("MRVL", "마벨"), ("ARM", "ARM"), ("TXN", "텍사스인스트루먼트"), ("AMD", "AMD"), ("INTC", "인텔")]),
    ("반도체 장비·메모리", "⚙", "메모리 업황·장비 투자",
     [("MU", "마이크론"), ("ASML", "ASML"), ("LRCX", "램리서치"), ("SNDK", "샌디스크"), ("AMAT", "어플라이드")]),
    ("AI 소프트웨어·서버", "🖥", "AI 도입·서버 수요",
     [("PLTR", "팔란티어"), ("DELL", "델")]),
    ("광통신", "💡", "데이터센터 광연결",
     [("COHR", "코히런트"), ("LITE", "루멘텀"), ("POET", "POET"), ("GLW", "코닝")]),
    ("보안주", "🛡", "사이버보안",
     [("NTSK", "넷스코프"), ("S", "센티넬원"), ("SAIL", "세일포인트"), ("FTNT", "포티넷"), ("BUG", "사이버보안 ETF"),
      ("NET", "클라우드플레어"), ("TENB", "테너블"), ("PANW", "팔로알토"), ("CSCO", "시스코"), ("ZS", "지스케일러"),
      ("CRWD", "크라우드스트라이크"), ("AKAM", "아카마이"), ("OKTA", "옥타")]),
    ("우주", "🚀", "위성·발사체",
     [("PL", "플래닛랩스"), ("SPCX", "스페이스X"), ("RKLB", "로켓랩"), ("ASTS", "AST 스페이스모바일")]),
    ("전력", "⚡", "AI 데이터센터 전력 수요",
     [("CEG", "컨스텔레이션"), ("VST", "비스트라"), ("GEV", "GE버노바"), ("VRT", "버티브"), ("BE", "블룸에너지")]),
    ("AI 인프라·양자 성장주", "🔬", "변동 큰 성장주",
     [("IONQ", "아이온큐"), ("IREN", "아이렌"), ("CRWV", "코어위브"), ("NBIS", "네비우스")]),
    ("항공주", "✈", "유가·전쟁 우려 완화 → 여행주",
     [("DAL", "델타항공"), ("UAL", "유나이티드항공")]),
    ("한국", "🇰🇷", "국내 대형주",
     [("066570.KS", "LG전자"), ("009155.KS", "삼성전기우"), ("000660.KS", "SK하이닉스"), ("005930.KS", "삼성전자"),
      ("017670.KS", "SK텔레콤"), ("373220.KS", "LG에너지솔루션"), ("006400.KS", "삼성SDI"), ("005380.KS", "현대차"),
      ("454910.KS", "두산로보틱스"), ("035420.KS", "네이버"), ("005180.KS", "빙그레")]),
    ("민주당 테마", "🗳", "민주당 정책 기대 (신재생 보조금·규제 완화)",
     [("ICLN", "신재생"), ("MSOS", "대마"), ("TAN", "태양광")]),
    ("차기 주도주 (바이오·헬스케어)", "🧬", "금리 하락·신약 기대",
     [("XBI", "바이오 ETF"), ("IBB", "나스닥 바이오"), ("UNH", "유나이티드헬스"), ("ARKG", "유전체 ETF")]),
    ("방어주", "🏥", "경기 방어",
     [("WM", "웨이스트매니지먼트"), ("KO", "코카콜라")]),
    ("소비·유통·결제", "🛒", "관세 정책 제동 기대 → 소비 회복",
     [("DLTR", "달러트리"), ("COST", "코스트코"), ("XLP", "필수소비재"), ("MA", "마스터카드"), ("WMT", "월마트"),
      ("JPM", "JP모건"), ("XRT", "소매"), ("V", "비자"), ("TGT", "타깃")]),
    ("금리 하락 수혜", "🏗", "금리 하락 기대 → 리츠·배당·건설",
     [("O", "리얼티인컴"), ("VNQ", "리츠"), ("SCHD", "배당 ETF"), ("LEN", "레나")]),
    ("AI 인프라 대장 (데이터센터+발전기)", "🏭", "데이터센터 발전기·장비",
     [("CAT", "캐터필러")]),
    ("게임·광고", "🎮", "게임 엔진·모바일 광고",
     [("RBLX", "로블록스"), ("APP", "앱러빈"), ("U", "유니티")]),
    ("금융·거래소", "🏦", "거래량·금리에 민감",
     [("XLF", "금융 ETF"), ("ICE", "ICE"), ("NDAQ", "나스닥"), ("CBOE", "CBOE")]),
    ("미디어·엔터·광고", "🎬", "광고 경기·콘텐츠",
     [("XLC", "커뮤니케이션 ETF"), ("LYV", "라이브네이션"), ("DIS", "디즈니"), ("OMC", "옴니콤"), ("SPOT", "스포티파이")]),
    ("여행·레저", "🏨", "소비 여력·여행 수요",
     [("XLY", "경기소비재"), ("MAR", "메리어트"), ("ABNB", "에어비앤비"), ("CMG", "치폴레")]),
]


def fetch_bars(sym):
    last_err = None
    for attempt in range(2):
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                             params={"range": "2y", "interval": "1d"}, headers=extras.HEADERS, timeout=extras.TIMEOUT)
            r.raise_for_status()
            res = r.json()["chart"]["result"][0]
            off = res.get("meta", {}).get("gmtoffset", 0)
            bars = []
            for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
                if c is not None:
                    bars.append((dt.datetime.fromtimestamp(t + off, dt.timezone.utc).strftime("%Y-%m-%d"), float(c)))
            if len(bars) < WEEK_BARS + 1:
                raise ValueError("데이터 부족")
            return bars
        except Exception as e:
            last_err = e
            time.sleep(1.0)
    raise last_err


def pct(a, b):
    return (a / b - 1) * 100


def analyze(bars):
    last_date, last = bars[-1]
    week = pct(last, bars[-1 - WEEK_BARS][1])
    base = None
    for d, c in bars:  # 기준일 또는 그 이전 마지막 거래일의 종가
        if d <= ELECTION_DATE:
            base = c
    since = pct(last, base) if base else None
    closes = [c for _, c in bars]
    s200 = ma_signals.sma_at(closes, 200, len(closes) - 1)  # 200일 단순이동평균 (Finviz 의 SMA200 과 같은 방식)
    d200 = round(pct(last, s200), 1) if s200 else None
    zone = ma_signals.zone_of(d200)[0] if d200 is not None else ""
    return {"date": last_date, "price": round(last, 2), "w": round(week, 1),
            "e": round(since, 1) if since is not None else None, "d200": d200, "zone": zone}


def avg(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 1) if vals else None


def held_symbols():
    out = set()
    for h in extras.HOLDINGS:
        out.add(h["symbol"].upper())
        try:
            out.add(ma_signals.yahoo_symbol(h["symbol"]).upper())  # BTC → BTC-USD 처럼 야후 이름도 같이
        except Exception:
            pass
    return out


def main():
    now = dt.datetime.now(KST)
    if now.weekday() not in RUN_DAYS and not extras.forced("watch"):
        print("목요일이 아니라서 흐름 체크는 건너뜁니다.")
        import os
        if os.path.exists("watch.json"):
            os.remove("watch.json")
        return
    held = held_symbols()
    groups, failures, no_data = [], [], 0
    for name, emoji, note, members in GROUPS:
        items = []
        for sym, ko in members:
            try:
                time.sleep(0.3)
                row = analyze(fetch_bars(sym))
                row.update({"symbol": sym, "name": ko, "held": sym.upper() in held})
                items.append(row)
            except Exception:
                no_data += 1
        if items:
            groups.append({"name": name, "emoji": emoji, "note": note, "items": items,
                           "avg_w": avg(i["w"] for i in items), "avg_e": avg(i["e"] for i in items)})
    if no_data:
        failures.append({"name": "흐름 체크 일부 종목", "error": f"{no_data}개 종목 가져오기 실패"})
    ranked = sorted((g for g in groups if g["avg_w"] is not None), key=lambda g: g["avg_w"], reverse=True)
    summary = {}
    if len(ranked) >= 2:
        summary["strong"] = [{"name": g["name"], "emoji": g["emoji"], "avg": g["avg_w"]} for g in ranked[:2]]
        summary["weak"] = [{"name": g["name"], "emoji": g["emoji"], "avg": g["avg_w"]} for g in ranked[-2:][::-1]]
    allitems = [i for g in groups for i in g["items"]]
    if allitems:
        top = sorted(allitems, key=lambda i: i["w"], reverse=True)
        summary["top"] = [{"symbol": i["symbol"], "name": i["name"], "w": i["w"]} for i in top[:3]]
        summary["bottom"] = [{"symbol": i["symbol"], "name": i["name"], "w": i["w"]} for i in top[-3:][::-1]]
    summary["cold"] = [{"symbol": i["symbol"], "name": i["name"], "d200": i["d200"]}
                       for i in sorted(allitems, key=lambda i: (i["d200"] is None, i["d200"] or 0))
                       if i["d200"] is not None and i["d200"] <= ma_signals.BUY1]
    result = {"generated_at": now.isoformat(), "as_of": max((i["date"] for i in allitems), default=""),
              "election_date": ELECTION_DATE, "groups": groups, "summary": summary, "failures": failures}
    with open("watch.json", "w", encoding="utf-8") as fp:
        json.dump(result, fp, ensure_ascii=False, indent=2)
    print(f"흐름 체크: {len(groups)}개 그룹, {len(allitems)}개 종목 계산, 실패 {no_data}개")


if __name__ == "__main__":
    main()

"""
아침 시황 - 3단계: 뉴스 · 주식 공포탐욕 · 일정 모으기

하는 일
  1) 무료 뉴스 목록(RSS)에서 밤사이 기사 제목과 링크를 모은다
  2) Gemini(무료)에게 "시장에 중요한 기사"만 고르고 분야를 나누게 한다
     - 링크는 AI가 쓰지 않는다. 번호로 원래 기사 주소를 찾아 붙인다
  3) CNN 주식 공포탐욕지수를 가져온다
  4) 미국 경제지표 일정(오늘·이번 주)과 주요 기업 실적 일정을 가져온다
  5) extras.json 으로 저장한다. 일부가 실패해도 멈추지 않는다

이번 판에서 늘어난 것
  - 대사관 인력 철수·자국민 대피·여행경보 같은 "안전 신호"는 AI가 빼먹지 못하게 코드가 따로 잡아서 맨 위에 보여준다
  - 대형주 이슈 / AI 자금조달·보안 이슈 / 금 / 정기 보고서(다보스·NDAA·ARK) 뉴스
  - 금요일: 이코노미스트 표지  /  월말: 다음 달 주요 일정  /  매달 1일: 다시 보는 메모(reminders.json)

필요한 것 (GitHub 금고에 저장, 이 파일에 직접 쓰지 않는다)
  - GEMINI_API_KEY  : 뉴스 선별용 (없으면 AI 없이 제목만 모아 보여준다)
  - FINNHUB_API_KEY : 실적 일정용 (없으면 실적 줄만 빠진다)
"""
import datetime as dt
import email.utils
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote

import requests

KST = dt.timezone(dt.timedelta(hours=9))
TIMEOUT = 20
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HEADERS = {"User-Agent": BROWSER_UA}

NEWS_HOURS = 20          # 이 시간 안에 나온 기사만
PER_FEED = 10            # 목록마다 최대 몇 개까지 후보로 쓸지
MAX_CANDIDATES = 280     # AI에게 보여줄 최대 기사 수
MAX_PICK = 38            # 화면에 보여줄 최대 기사 수
MAX_ALERTS = 5           # 안전 신호(대사관 철수 등)는 최대 이만큼 무조건 보여준다
CATEGORIES = ["보유", "월가", "테크", "대형주", "AI", "피지컬AI", "상장·공급", "이슈", "심리·수급", "금", "지정학", "정치", "코인", "보고서"]
IMPL_CATS = ("보고서", "상장·공급", "심리·수급")   # 이 분류는 '추정:' 한 줄 해설을 붙인다
GNEWS_PREFIXES = ("구글뉴스", "보유-", "인물-", "대형주-", "금-", "이슈-", "경보-", "보고서-", "표지-", "공급-", "AI-", "심리-")
LEVEL_ORDER = {"high": 0, "mid": 1, "low": 2}


def gnews(query, lang="ko", days=1):
    q = quote(query + f" when:{days}d")
    if lang == "en":
        return f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    return f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"


def names_query(names):
    return " OR ".join(f'"{n}"' for n in names)


# ---- 발언을 챙겨볼 사람들 (여기 이름만 고치면 됩니다) ----
# 월가: 유명 투자자·애널리스트 / 테크: 빅테크·AI 수장 / 정치: 정책 결정자
PEOPLE_WALLST_KO = ["워런 버핏", "하워드 막스", "폴 튜더 존스", "켄 그리핀", "프레드 윌슨",
                    "스콧 루브너", "스콧 러브너", "스콧 럽너", "레오폴드 아셴브레너", "댄 아이브스", "드러켄밀러",
                    "빌 애크먼", "빌 에크먼", "마크 미너비니", "마크 미네르비니", "래리 윌리엄스", "레이 달리오",
                    "마이클 버리", "제이미 다이먼", "래리 핑크", "제프리 건들락", "톰 리", "모건스탠리 전망"]
PEOPLE_WALLST_EN = ["Warren Buffett", "Howard Marks", "Paul Tudor Jones", "Ken Griffin", "Fred Wilson",
                    "Scott Rubner", "Leopold Aschenbrenner", "Dan Ives", "Stanley Druckenmiller",
                    "Bill Ackman", "Mark Minervini", "Larry Williams", "Ray Dalio", "Michael Burry", "Jamie Dimon",
                    "Larry Fink", "Jeffrey Gundlach", "Tom Lee", "Morgan Stanley Wilson"]
PEOPLE_TECH_KO = ["일론 머스크", "젠슨 황", "샘 올트먼", "다리오 아모데이", "순다르 피차이", "손정의",
                  "마크 저커버그", "사티아 나델라", "팀 쿡", "리사 수", "피터 틸", "나발 라비칸트"]
PEOPLE_TECH_EN = ["Elon Musk", "Jensen Huang", "Sam Altman", "Dario Amodei", "Sundar Pichai",
                  "Masayoshi Son", "Mark Zuckerberg", "Satya Nadella", "Tim Cook", "Lisa Su", "Peter Thiel", "Naval Ravikant"]
PEOPLE_POLICY_KO = ["트럼프", "베선트", "러트닉 상무장관", "파월"]
PEOPLE_POLICY_EN = ["Trump", "Bessent", "Lutnick", "Powell"]


def chunks(lst, n):
    return [lst[i:i + n] for i in range(0, len(lst), n)]


# 열리지 않는 주소가 있어도 나머지로 계속 진행한다. 실행 결과를 보고 고쳐 나간다.
# 이름이 "인물-"로 시작하는 목록은 사람의 발언을 따라가는 목록이다 (AI가 우선해서 고른다).
PEOPLE_FEEDS = []
for i, grp in enumerate(chunks(PEOPLE_WALLST_KO, 7), 1):
    PEOPLE_FEEDS.append((f"인물-월가{i}", gnews(names_query(grp))))
for i, grp in enumerate(chunks(PEOPLE_WALLST_EN, 6), 1):
    PEOPLE_FEEDS.append((f"인물-월가(영문){i}", gnews(names_query(grp), "en")))
for i, grp in enumerate(chunks(PEOPLE_TECH_KO, 5), 1):
    PEOPLE_FEEDS.append((f"인물-테크{i}", gnews(names_query(grp))))
for i, grp in enumerate(chunks(PEOPLE_TECH_EN, 5), 1):
    PEOPLE_FEEDS.append((f"인물-테크(영문){i}", gnews(names_query(grp), "en")))
# 꼭 챙겨볼 사람: 여러 이름을 묶은 검색에서는 기사가 많은 사람에게 밀릴 수 있어서 따로 한 번 더 찾는다
PEOPLE_FOCUS = [("마크 미너비니", '"마크 미너비니" OR "미너비니" OR "미네르비니"', '"Mark Minervini" OR "Minervini"'),
                ("래리 윌리엄스", '"래리 윌리엄스" OR "래리 윌리암스"', '"Larry Williams" (stock OR market OR trader OR forecast OR S&P)')]
# 뉴스 제목에 이 이름이 있으면 텔레그램에서 ⭐ 를 붙인다
STAR_NAMES = ["미너비니", "미네르비니", "Minervini", "래리 윌리엄스", "래리 윌리암스", "Larry Williams"]
for nm, q_ko, q_en in PEOPLE_FOCUS:
    PEOPLE_FEEDS.append((f"인물-집중 {nm}", gnews(q_ko)))
    PEOPLE_FEEDS.append((f"인물-집중 {nm}(영문)", gnews(q_en, "en")))
PEOPLE_FEEDS.append(("인물-정치", gnews(names_query(PEOPLE_POLICY_KO) + " 발언 중간선거")))
PEOPLE_FEEDS.append(("인물-정치(영문)", gnews(names_query(PEOPLE_POLICY_EN) + " says midterm", "en")))

# ---- 내 보유 종목: 코드에 적지 않고 GitHub 금고(HOLDINGS)에서만 읽는다 ----
# 형식: 심볼=이름 (쉼표로 구분). 이름 뒤에 |영문이름을 붙이면 영어 기사도 찾는다.
# 예) MU=마이크론|Micron,000660.KS=SK하이닉스|SK Hynix
def parse_holdings():
    out = []
    for part in re.split(r"[,\n]+", os.environ.get("HOLDINGS", "")):
        if "=" not in part:
            continue
        sym, name = [x.strip() for x in part.split("=", 1)]
        if not sym or not name:
            continue
        ko, _, en = name.partition("|")
        out.append({"symbol": sym, "ko": ko.strip(), "en": en.strip()})
    return out


HOLDINGS = parse_holdings()
HOLD_KO = '(CEO OR 실적 OR EPS OR 목표주가 OR 내부자 OR 매수 OR 가이던스 OR 전망 OR 상향)'
HOLD_EN = '(CEO OR "EPS estimate" OR "price target" OR "insider buying" OR guidance OR upgrade OR downgrade)'
HOLD_FEEDS = []
for i, h in enumerate(HOLDINGS, 1):
    terms = [f'"{h["ko"]}"'] + ([f'"{h["en"]}"'] if h["en"] else [])
    if re.fullmatch(r"[A-Za-z]{1,5}", h["symbol"]):
        terms.append(h["symbol"].upper())
    HOLD_FEEDS.append((f"보유-{i}", gnews("(" + " OR ".join(terms) + ") " + HOLD_KO)))
_en_names = [f'"{h["en"]}"' for h in HOLDINGS if h["en"]]
for i, grp in enumerate(chunks(_en_names, 4), 1):
    HOLD_FEEDS.append((f"보유-영문{i}", gnews("(" + " OR ".join(grp) + ") " + HOLD_EN, "en")))

# 시가총액 상위 대형주 — 앞쪽 15개가 미국 시총 상위권, 뒤쪽은 반도체·AI 관련 주요 기업 (이름만 고치면 됩니다)
MEGA_KO = ["엔비디아", "마이크로소프트", "애플", "구글 알파벳", "아마존", "메타", "브로드컴", "테슬라", "TSMC",
           "버크셔 해서웨이", "JP모건", "일라이릴리", "오라클", "비자", "월마트",
           "AMD", "인텔", "마이크론", "SK하이닉스", "팔란티어", "넷플릭스", "ASML", "퀄컴", "스페이스X"]
MEGA_EN = ["Nvidia", "Microsoft", "Apple", "Alphabet Google", "Amazon", "Meta", "Broadcom", "Tesla", "TSMC",
           "Berkshire Hathaway", "JPMorgan", "Eli Lilly", "Oracle", "Visa", "Walmart",
           "AMD", "Intel", "Micron", "SK Hynix", "Palantir", "Netflix", "ASML", "Qualcomm", "SpaceX"]
MEGA_KO_WORDS = "(실적 OR 인수 OR 소송 OR 규제 OR 가이던스 OR 계약 OR 증자 OR 감원 OR 구조조정 OR 투자 OR CEO)"
MEGA_EN_WORDS = ("(earnings OR guidance OR acquisition OR lawsuit OR probe OR deal OR layoffs OR "
                 '"stock offering" OR "capital raise" OR investment OR CEO)')
MEGA_FEEDS = []
for i, grp in enumerate(chunks(MEGA_KO, 4), 1):
    MEGA_FEEDS.append((f"대형주-{i}", gnews("(" + names_query(grp) + ") " + MEGA_KO_WORDS)))
for i, grp in enumerate(chunks(MEGA_EN, 4), 1):
    MEGA_FEEDS.append((f"대형주-영문{i}", gnews("(" + names_query(grp) + ") " + MEGA_EN_WORDS, "en")))

# 대규모 상장(IPO)·빅테크 증자·보호예수 해제 = '주식 공급물량' 소식, 그리고 AI 업계 주요 소식
SUPPLY_FEEDS = [
    ("공급-상장", gnews("앤트로픽 상장 OR 오픈AI 상장 OR 스페이스X 상장 OR 대형 IPO OR 기업공개 신고서 OR 공모 규모")),
    ("공급-상장(영문)", gnews('(Anthropic OR OpenAI OR SpaceX OR xAI OR Databricks OR Stripe) (IPO OR "S-1" OR "go public" OR listing OR valuation)', "en")),
    ("공급-증자", gnews("빅테크 유상증자 OR 주식 발행 OR 전환사채 AI 투자 재원 OR 메타 증자 OR 오라클 증자")),
    ("공급-증자(영문)", gnews('("stock offering" OR "share sale" OR "convertible notes" OR "equity raise" OR "bond sale") (Meta OR Oracle OR CoreWeave OR Alphabet OR Amazon OR Microsoft) AI', "en")),
    ("공급-보호예수", gnews("보호예수 해제 OR 락업 해제 OR 락업 만료 대형 상장 OR 주식 공급 과잉 OR IPO 물량")),
    ("공급-보호예수(영문)", gnews('"lockup expiration" OR "lock-up expires" OR "IPO supply" OR "equity supply" OR "record IPO"', "en")),
]
AI_FEEDS = [
    ("AI-한국어", gnews("오픈AI OR 앤트로픽 OR xAI OR 제미나이 OR GPT 신모델 OR AI 컴퓨팅 계약 OR AI 데이터센터 계약 OR AI 반도체 수출")),
    ("AI-영문", gnews('(OpenAI OR Anthropic OR xAI OR "Google Gemini" OR "Meta AI") (launch OR release OR deal OR "compute" OR revenue OR funding)', "en")),
    ("AI-규제", gnews("AI 규제 OR AI 반도체 수출 규제 OR 엔비디아 중국 수출 OR AI 칩 관세")),
    # 주요 AI 기업별 (신모델·제품 공개·사업 진출)
    ("AI-앤트로픽", gnews("앤트로픽 OR 클로드 신모델 OR 아모데이")),
    ("AI-오픈AI", gnews("오픈AI OR 챗GPT OR GPT 신모델 OR 올트먼 에이전트")),
    ("AI-구글", gnews("구글 제미나이 신모델 OR 딥마인드 OR 피차이 AI")),
    ("AI-메타", gnews("메타 AI 신모델 OR 저커버그 AI OR 메타 초지능")),
    ("AI-xAI", gnews("xAI 그록 OR 머스크 AI OR 스페이스X xAI")),
    ("AI-기업영문", gnews('(Anthropic OR OpenAI OR "Google DeepMind" OR "Meta Superintelligence" OR xAI OR Grok) (model OR agent OR launch OR enterprise OR IPO)', "en")),
    # 피지컬 AI (로봇·휴머노이드·자율주행)
    ("AI-피지컬", gnews("피지컬 AI OR 휴머노이드 로봇 OR 옵티머스 OR 로보택시 OR 자율주행 로봇")),
    ("AI-피지컬(영문)", gnews('"physical AI" OR humanoid robot OR Optimus OR "Figure AI" OR Waymo OR robotaxi OR "Nvidia robotics" OR "Boston Dynamics"', "en")),
]

TOPIC_FEEDS = [
    # 지켜보는 안전 신호: 대사관 인력 철수, 자국민 대피, 여행경보
    ("경보-대사관", gnews("대사관 인력 철수 OR 대사관 감축 OR 자국민 대피 OR 여행경보 상향 OR 출국 권고")),
    ("경보-대사관(영문)", gnews('embassy "ordered departure" OR "reduce staff" OR evacuate OR "travel advisory" Middle East', "en")),
    ("금-시세·중앙은행", gnews("금값 OR 금 시세 OR 중앙은행 금 매입 OR 금광주")),
    ("금-영문", gnews('gold price OR "central bank" gold buying OR PBOC gold OR "gold miners"', "en")),
    ("이슈-AI자금", gnews("AI 자금조달 우려 OR 데이터센터 투자 부채 OR 오픈AI 자금 OR AI 버블")),
    ("이슈-AI자금(영문)", gnews('AI funding concerns OR data center debt OR OpenAI financing OR "AI bubble"', "en")),
    ("이슈-보안", gnews("사이버 보안 해킹 취약점 OR 보안주 급등")),
    ("이슈-보안(영문)", gnews("cybersecurity breach OR vulnerability CrowdStrike OR Palo Alto OR Cloudflare", "en")),
    # 개인투자자(개미) 쏠림·시장 심리: 레버리지·인버스 ETF, 빚투, 풋/콜, 투자자 설문, 공매도
    ("심리-개미쏠림", gnews("서학개미 순매수 OR 레버리지 ETF 순매수 OR 인버스 ETF 순매수 OR 곱버스 OR 빚투 OR 신용융자 잔고")),
    ("심리-시장심리", gnews("공포탐욕지수 OR 투자심리 극단 OR 비관론 OR 풋콜 비율 OR 개인투자자 매도 OR 공매도 잔고")),
    ("심리-영문", gnews('retail investors leveraged ETF OR "inverse ETF" inflows OR "put/call ratio" OR "AAII" sentiment OR "short interest" OR "bearish bets" OR "retail traders"', "en")),
]

# 해마다 정해진 시기에 나오는 보고서 (그 달에만 찾아본다): {달: [(이름, 검색어, 언어)]}
REPORT_MONTHS = {
    1: [("다보스·WEF", "다보스 포럼 OR 세계경제포럼 글로벌 리스크 보고서", "ko"),
        ("ARK Big Ideas", '"ARK Invest" "Big Ideas"', "en")],
    2: [("ARK Big Ideas", '"ARK Invest" "Big Ideas"', "en")],
    11: [("NDAA", '국방수권법 NDAA OR "National Defense Authorization Act" NDAA', "en")],
    12: [("NDAA", '국방수권법 NDAA OR "National Defense Authorization Act" NDAA', "en"),
         ("ARK Big Ideas", '"ARK Invest" "Big Ideas"', "en")],
}
REPORT_HOURS = 36


def report_feeds(now):
    out = []
    for name, q, lang in REPORT_MONTHS.get(now.month, []):
        out.append((f"보고서-{name}", gnews(q, lang, days=2), REPORT_HOURS))
    return out


def all_feeds(now):
    return FEEDS + report_feeds(now)


# 안전 신호: 대사관·자국민·여행경보 + 철수·감축·대피 같은 말이 함께 나온 제목
ALERT_WHO = re.compile(
    r"대사관|영사관|공관|자국민|교민|미국인|미 국민|외교관|외교 인력|비필수 인력|embassy|consulate|nationals|Americans|diplomats|"
    r"여행경보|여행 경보|travel advisory|여행금지", re.I)
ALERT_WHAT = re.compile(
    r"철수|감축|대피|철군|출국|퇴거|이동 명령|이동시|권고|폐쇄|상향|evacuat|ordered departure|depart|reduc|withdraw|"
    r"draw ?down|leave|suspend|clos|urge|raise|level 4|non-emergency|pull out", re.I)


# 정기 갱신·여러 나라 한꺼번에 나오는 여행경보 목록은 '새 위험 신호'가 아니다 (대사관·자국민 이야기가 같이 없으면 거른다)
ALERT_ROUTINE = re.compile(r"\d+\s*개국|여러\s*나라|갱신|renew|update[sd]? .*advisor|\d+\s*(countries|nations)|(countries|nations).{0,40}(advisor|level\s*[1-4]|do not travel)|travel advisories", re.I)
ALERT_EMBASSY = re.compile(r"대사관|영사관|공관|자국민|교민|외교관|embassy|consulate|diplomats", re.I)


# 스포츠 대회 참가·철수 소식은 시장 안전 신호가 아니다 (대사관·자국민 이야기가 같이 없으면 거른다)
ALERT_SPORTS = re.compile(r"월드컵|올림픽|아시안게임|축구|농구|야구|선수단|국가대표|대회|U-?\d{2}|world cup|olympic|fifa|tournament|soccer|football|basketball|squad", re.I)


def is_routine_advisory(title):
    if ALERT_EMBASSY.search(title):
        return False
    return bool(ALERT_ROUTINE.search(title) or ALERT_SPORTS.search(title))


def is_alert(title):
    return bool(ALERT_WHO.search(title) and ALERT_WHAT.search(title)) and not is_routine_advisory(title)


FEEDS = HOLD_FEEDS + PEOPLE_FEEDS + MEGA_FEEDS + SUPPLY_FEEDS + AI_FEEDS + TOPIC_FEEDS + [
    ("연합뉴스 국제", "https://www.yna.co.kr/rss/international.xml"),
    ("연합뉴스 경제", "https://www.yna.co.kr/rss/economy.xml"),
    ("매일경제 증권", "https://www.mk.co.kr/rss/50200011/"),
    ("구글뉴스 미국증시", gnews("미국 증시 뉴욕증시 마감")),
    ("구글뉴스 연준·금리", gnews("연준 금리 美 국채금리")),
    ("구글뉴스 반도체·AI", gnews("엔비디아 반도체 AI 빅테크")),
    ("구글뉴스 비트코인", gnews("비트코인 암호화폐 ETF")),
    ("구글뉴스 지정학", gnews("美 이란 중동 우크라이나 중국 관세")),
    ("구글뉴스 트럼프", gnews("트럼프 관세 정책 행정부")),
]

# 실적 발표를 보여줄 주요 기업 (심볼: 한글 이름)
WATCH = {
    "AAPL": "애플", "MSFT": "마이크로소프트", "GOOGL": "알파벳", "GOOG": "알파벳", "AMZN": "아마존",
    "META": "메타", "NVDA": "엔비디아", "TSLA": "테슬라", "AVGO": "브로드컴", "AMD": "AMD",
    "INTC": "인텔", "MU": "마이크론", "QCOM": "퀄컴", "TSM": "TSMC", "ASML": "ASML",
    "NFLX": "넷플릭스", "ORCL": "오라클", "CRM": "세일즈포스", "ADBE": "어도비", "PLTR": "팔란티어",
    "COIN": "코인베이스", "MSTR": "스트래티지", "HOOD": "로빈후드", "JPM": "JP모건", "GS": "골드만삭스",
    "MS": "모건스탠리", "BAC": "뱅크오브아메리카", "C": "씨티그룹", "WFC": "웰스파고", "BLK": "블랙록",
    "V": "비자", "MA": "마스터카드", "UNH": "유나이티드헬스", "JNJ": "존슨앤존슨", "LLY": "일라이릴리",
    "PFE": "화이자", "XOM": "엑슨모빌", "CVX": "셰브론", "WMT": "월마트", "COST": "코스트코",
    "HD": "홈디포", "KO": "코카콜라", "PEP": "펩시코", "MCD": "맥도날드", "NKE": "나이키",
    "DIS": "디즈니", "BA": "보잉", "GE": "GE에어로스페이스", "RTX": "RTX", "NOC": "노스롭그루먼",
    "LMT": "록히드마틴", "CAT": "캐터필러", "IBM": "IBM", "TXN": "텍사스인스트루먼트", "LRCX": "램리서치",
    "AMAT": "어플라이드머티리얼즈", "KLAC": "KLA", "SMCI": "슈퍼마이크로", "ARM": "ARM", "UBER": "우버",
    "ABNB": "에어비앤비", "SHOP": "쇼피파이", "T": "AT&T", "VZ": "버라이즌", "TMUS": "T모바일",
    "VRT": "버티브", "ANET": "아리스타", "CEG": "컨스텔레이션에너지", "VST": "비스트라", "BE": "블룸에너지",
    "GLW": "코닝", "COHR": "코히런트", "CRDO": "크레도", "ALAB": "아스테라랩스",
    "RKLB": "로켓랩", "PLUG": "플러그파워", "CRWV": "코어위브", "RGTI": "리게티", "NBIS": "네비우스",
    "CSCO": "시스코", "OXY": "옥시덴탈", "HIMS": "힘스",
}
HOUR_LABEL = {"bmo": "장 전", "dmh": "장 중", "amc": "장 마감 후"}
HOUR_ORDER = {"bmo": 0, "dmh": 1, "amc": 2}

# 경제지표 영어 제목 -> 한글 (위에서부터 먼저 맞는 것을 쓴다)
TITLE_KO = [
    ("Core CPI", "근원 소비자물가(CPI)"), ("CPI", "소비자물가(CPI)"),
    ("Core PPI", "근원 생산자물가(PPI)"), ("PPI", "생산자물가(PPI)"),
    ("Core PCE", "근원 PCE 물가"), ("PCE Price", "PCE 물가"),
    ("Non-Farm Employment Change", "비농업 고용(NFP)"), ("Unemployment Rate", "실업률"),
    ("Unemployment Claims", "신규 실업수당 청구"), ("JOLTS", "JOLTS 구인"),
    ("Federal Funds Rate", "FOMC 금리 결정"), ("FOMC Statement", "FOMC 성명"),
    ("FOMC Press Conference", "FOMC 기자회견"), ("FOMC Meeting Minutes", "FOMC 의사록"),
    ("Advance GDP", "GDP(속보)"), ("Prelim GDP", "GDP(잠정)"), ("Final GDP", "GDP(확정)"), ("GDP", "GDP"),
    ("Core Retail Sales", "근원 소매판매(자동차 제외)"), ("Retail Sales", "소매판매"), ("ISM Manufacturing", "ISM 제조업 PMI"), ("ISM Services", "ISM 서비스업 PMI"),
    ("ADP", "ADP 고용"), ("Consumer Confidence", "소비자신뢰지수"),
    ("Consumer Sentiment", "미시간대 소비자심리"), ("Fed Chair", "연준 의장 발언"),
    ("Powell", "파월 의장 발언"), ("FOMC Member", "FOMC 위원 발언"),
]
WEEKDAYS = "월화수목금토일"


# ---------------------------------------------------------------- 공통

class SafeError(Exception):
    """키나 주소가 들어 있지 않아 그대로 보여줘도 되는 오류"""


def err_text(e):
    """오류 글에 주소(=키)가 섞일 수 있어 종류와 상태 번호만 남긴다."""
    if isinstance(e, SafeError):
        return str(e)
    code = getattr(getattr(e, "response", None), "status_code", None)
    return type(e).__name__ + (f" (HTTP {code})" if code else "")


STOCK_HINT = re.compile(r"주가|주식|증시|실적|목표가|투자의견|매수|매도|공시|배당|ETF|나스닥|뉴욕|NYSE|상장|급등|급락|분기|월가|애널리스트|시총", re.I)


def match_one(h, title):
    """기사 제목에 보유 종목 '하나'(h)의 이름(또는 티커)이 실제로 들어 있는지."""
    low = title.lower()
    for name in (h["ko"], h["en"]):
        if not name:
            continue
        if name.isascii() and name.isupper() and len(name) <= 5:
            # TAN·GDX 같은 짧은 영문 대문자 이름은 단어 그대로(대소문자 구분)일 때만 인정한다 (Tan Thanh 같은 엉뚱한 기사 방지)
            if re.search(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])", title):
                return True
        elif not name.isascii() and len(name) <= 3:
            # '레나' 같은 짧은 한글 이름: 다른 단어 속에 끼어 있으면('에페글레나타이드') 인정하지 않고,
            # 2글자 이름은 주식 이야기라는 단서(주가·실적·영문 이름 등)도 같이 있어야 인정한다 (모델 '레나' 기사 방지)
            if re.search(rf"(?<![가-힣]){re.escape(name)}", title):
                if len(name) >= 3 or STOCK_HINT.search(title) or (h["en"] and h["en"].lower() in low):
                    return True
        elif name.lower() in low:
            return True
    sym = h["symbol"]
    if re.fullmatch(r"[A-Za-z]{3,5}", sym) and re.search(rf"\b{sym.upper()}\b", title):
        return True
    return False


def holding_match(title):
    """기사 제목에 내 보유 종목 이름(또는 티커)이 실제로 들어 있는지. 검색에 딸려 온 엉뚱한 기사를 거른다."""
    return any(match_one(h, title) for h in HOLDINGS)


def norm(title):
    return re.sub(r"[^0-9A-Za-z가-힣]", "", title)[:18]


# ---------------------------------------------------------------- 뉴스

def parse_feed(name, url, now, hours=NEWS_HOURS):
    r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        if not title or not link:
            continue
        source = name
        if " - " in title and name.startswith(GNEWS_PREFIXES):
            title, source = title.rsplit(" - ", 1)
        ts = None
        pub = it.findtext("pubDate")
        if pub:
            try:
                ts = email.utils.parsedate_to_datetime(pub)
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=dt.timezone.utc)
            except (TypeError, ValueError):
                ts = None
        if ts and (now - ts) > dt.timedelta(hours=hours):
            continue
        if ts is None and "news.google.com" in url:
            continue  # 구글뉴스에서 발행 시각을 모르는 기사는 오래된 기사일 수 있어 뺀다
        if ts and ts > now + dt.timedelta(hours=2):
            continue  # 미래 시각으로 찍힌 이상한 기사도 뺀다
        source = source.strip()
        if re.search(r"brand icon|icon image", source, re.I):
            source = "구글뉴스"  # 출처 자리에 엉뚱한 안내 문구가 들어온 경우
        out.append({"title": title, "url": link, "source": source, "ts": ts,
                    "person": name.startswith("인물-"), "holding": name.startswith("보유-"), "alert": is_alert(title),
                    "topic": name.startswith(("공급-", "AI-"))})
    out.sort(key=lambda x: x["ts"] or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    return out[:PER_FEED]


def collect_news(now, failures):
    seen, cands = set(), []
    per_feed = []
    for feed in all_feeds(now):
        name, url = feed[0], feed[1]
        hours = feed[2] if len(feed) > 2 else NEWS_HOURS
        time.sleep(0.3)  # 같은 사이트에 한꺼번에 몰리지 않게 살짝 쉰다
        try:
            per_feed.append(parse_feed(name, url, now, hours))
        except Exception as e:  # 한 곳이 막혀도 계속
            failures.append({"name": f"뉴스: {name}", "error": err_text(e)})
    # 목록들을 번갈아 가며 담아 한쪽으로 쏠리지 않게 한다
    for i in range(PER_FEED):
        for feed in per_feed:
            if i < len(feed):
                k = norm(feed[i]["title"])
                if k and k not in seen:
                    seen.add(k)
                    cands.append(feed[i])
    for c in cands:
        if c.get("holding") and not holding_match(c["title"]):
            c["holding"] = False  # 제목에 종목 이름이 없으면 보유 종목 소식으로 치지 않는다
    alerts = [c for c in cands if c.get("alert")][:MAX_ALERTS * 2]
    held = [c for c in cands if c.get("holding") and not c.get("alert")][:70]
    topics = [c for c in cands if c.get("topic") and not c.get("alert") and c not in held][:70]
    rest = [c for c in cands if not c.get("alert") and not (c.get("holding") and c in held) and c not in topics]
    return (alerts + held + topics + rest)[:MAX_CANDIDATES]


RETRY_STATUS = (429, 500, 502, 503, 504)


def gemini_call(key, model, prompt):
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": key, "Content-Type": "application/json"},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        },
        timeout=90,
    )
    r.raise_for_status()
    parts = r.json()["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?|```$", "", text).strip()
    return json.loads(text)


def list_flash_models(key):
    """내 키로 쓸 수 있는 flash 계열 모델 이름을 구글에 물어본다 (모델 이름이 바뀌어도 따라가기 위해)."""
    r = requests.get(
        "https://generativelanguage.googleapis.com/v1beta/models",
        headers={"x-goog-api-key": key}, params={"pageSize": 100}, timeout=20,
    )
    r.raise_for_status()
    skip = ("image", "tts", "live", "audio", "embed", "robotics", "computer", "thinking", "exp", "preview-")
    names = set()
    for m in r.json().get("models", []):
        n = m.get("name", "").replace("models/", "")
        if "flash" in n and "generateContent" in m.get("supportedGenerationMethods", []) and not any(x in n for x in skip):
            names.add(n)
    return sorted(names, reverse=True)


def gemini_json(prompt):
    """일시적인 오류(503 등)는 쉬었다가 다시 시도하고, 그래도 안 되면 다른 모델로 바꿔 시도한다."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise SafeError("GEMINI_API_KEY 없음")
    main_model = os.environ.get("GEMINI_MODEL", "gemini-flash-latest").strip()
    tried, codes = [], []

    def run(model, tries):
        tried.append(model)
        for attempt in range(1, tries + 1):
            try:
                return gemini_call(key, model, prompt)
            except requests.HTTPError as e:
                code = getattr(e.response, "status_code", None)
                codes.append(str(code))
                if code not in RETRY_STATUS:
                    return None  # 키 오류 등은 다시 해도 소용없으니 다음 모델로
            except (requests.ConnectionError, requests.Timeout, ValueError, KeyError, IndexError) as e:
                codes.append(type(e).__name__)
            if attempt < tries:
                time.sleep(5 * attempt)
        return None

    for model, tries in ((main_model, 3), ("gemini-flash-lite-latest", 2)):
        result = run(model, tries)
        if result is not None:
            return result
    try:
        extra = [m for m in list_flash_models(key) if m not in tried][:2]
    except Exception:
        extra = []
    for model in extra:
        result = run(model, 2)
        if result is not None:
            return result
    raise SafeError(f"AI 서버 응답 실패(모델 {len(tried)}개, 시도 {len(codes)}회: {','.join(sorted(set(codes)))})")


def market_text(data_path="data.json"):
    try:
        with open(data_path, encoding="utf-8") as fp:
            rows = json.load(fp)["rows"]
    except (OSError, ValueError, KeyError):
        return "(없음)"
    lines = []
    for r in rows:
        if r.get("change") is None:
            continue
        sign = "+" if r["change"] >= 0 else ""
        unit = "%" if r["change_kind"] == "pct" else "p"
        lines.append(f"{r['name']} {r['value']:,.2f} ({sign}{r['change']:.2f}{unit})")
    return "\n".join(lines) or "(없음)"


def build_prompt(cands, mkt):
    def tags(c):
        t = ""
        if c.get("alert"):
            t += "[경보] "
        if c.get("person"):
            t += "[인물] "
        if c.get("holding"):
            t += "[보유] "
        return t

    lines = "\n".join(f"{i}|{tags(c)}{c['source']}|{c['title']}" for i, c in enumerate(cands, 1))
    return f"""너는 미국 주식·금·비트코인에 투자하는 사람을 위한 아침 뉴스 편집자다. 오늘 날짜는 {dt.datetime.now(KST):%Y-%m-%d}이다.
아래는 밤사이 모은 뉴스 제목 목록이다. 각 줄 형식은 "번호|출처|제목"이다. 출처 앞의 [인물]은 유명 인물의 발언·행보를 따라가는 검색에서 나온 기사, [경보]는 대사관 인력 철수·자국민 대피·여행경보 관련 기사라는 뜻이다. 영어 제목도 있다.

규칙
1. 미국 증시, 금, 비트코인·암호화폐 시장에 영향을 줄 만한 기사만 최대 {MAX_PICK}개 고른다.
   연예, 스포츠, 사건사고, 국내 정치 가십 등 관련 없는 기사는 버린다.
2. 같은 사건을 다룬 기사는 하나만 고른다.
   이미 1주일 넘게 지난 사건(예: 한참 전에 발표된 분기 실적, 지난달 사건)을 다시 정리한 재탕·사후 분석 기사는 새 소식이 아니므로 버린다. 제목에 "지난달"·"지난주"처럼 지난 일을 돌아보는 표현이 중심이거나, 오늘 날짜에 비해 오래된 사건이 분명하면 고르지 않는다. 오늘 새로 나온 발표·발언·수치만 고른다.
3. category는 {", ".join(f'"{c}"' for c in CATEGORIES)} 중 하나다. 기준과 최대 개수는 아래와 같다.
   - 보유(최대 6, 엄격하게): [보유] 표시가 붙은 기사 중 주가를 실제로 움직일 만한 주요 소식만. 해당 기업 CEO·주요 인사의 발언, 내부자·기관·유명 투자자의 눈에 띄는 매수·매도, EPS 추정치 상향·하향, 목표주가 변경, 실적·가이던스, 인수합병·대형 계약·규제·소송. 아래는 모두 제외한다: 단순 주가 등락 기사, "오를까?" 같은 전망 칼럼, 종목 추천·순위 모음, 투자 블로그성 글, 같은 내용의 반복 기사. 애매하면 고르지 않는다. 고른 기사는 level을 "high" 또는 "mid"로만 쓴다. title에 회사 이름을 꼭 넣는다. [보유] 기사는 다른 분류와 겹쳐도 "보유"로 분류하고, 같은 사건을 월가·테크·대형주 등 다른 분류에 또 넣지 않는다. 제목에 해당 기업 이름이 없는 기사는 [보유] 표시가 있어도 "보유"로 분류하지 않는다.
   - 월가(최대 4): 버핏, 하워드 막스, 폴 튜더 존스, 켄 그리핀, 스콧 루브너·럽너(시타델 주식 전략 총괄), 프레드 윌슨, 댄 아이브스, 드러켄밀러, 빌 애크먼, 마크 미너비니, 레오폴드 아셴브레너, 톰 리, 모건스탠리 같은 유명 투자자·애널리스트·금융사의 발언·매매·전망. 시장 마감 시황 기사는 최대 2개만. 마크 미너비니와 래리 윌리엄스(트레이더·시장 사이클 전망가)의 시장 전망·포지션(숏·롱, 매수·매도) 발언 기사가 있으면 다른 월가 기사보다 먼저 고르고, 요약 제목에 그 사람 이름을 꼭 넣는다(같은 내용 반복은 1개만). 같은 이름의 다른 사람(운동선수·정치인 등) 기사는 고르지 않는다.
   - 테크(최대 4): 머스크, 젠슨 황, 피터 틸, 나발 라비칸트, 앤트로픽 CEO(아모데이), 구글 CEO(피차이), 소프트뱅크 손정의, 올트먼 같은 빅테크·AI 수장의 발언과 주요 소식.
   - 대형주(최대 6): 미국 시가총액 상위 약 15개(엔비디아·마이크로소프트·애플·알파벳·아마존·메타·브로드컴·테슬라·TSMC·버크셔·JP모건·일라이릴리·오라클·비자·월마트)와 AMD·인텔·팔란티어 등 주요 기업의 개별 이슈(실적, 가이던스, 인수합병, 규제·소송, 대형 계약, 대규모 감원·구조조정, 대규모 투자). 단순 주가 등락 기사는 제외. 주식 발행·증자 소식은 "상장·공급"으로 보낸다.
   - AI(최대 6): 오픈AI·앤트로픽·구글(제미나이·딥마인드)·메타·xAI(머스크) 등 AI 업계의 주요 소식(신모델·신제품·에이전트 공개, 기업용 사업 진출, 대형 컴퓨팅·클라우드 계약, 매출·투자 유치, AI 반도체·AI 규제·안전 정책). 이 다섯 회사 소식은 시장 영향이 있으면 우선한다. 이 회사들이 아니어도 시장이 꼭 알아야 할 중요한 AI 이슈(전력·데이터센터 병목, 대규모 규제, 중국 AI 동향 등)는 포함한다. AI 자금조달 우려·부채 경고는 "이슈", 상장 소식은 "상장·공급", 빅테크 수장의 발언은 "테크"로 보내고 겹치게 넣지 않는다. 시장에 큰 영향이 없는 제품 소개·사용법 기사는 제외.
   - 피지컬AI(최대 3): 로봇·휴머노이드·자율주행·로보택시(테슬라 옵티머스, 웨이모, 피겨, 보스턴다이내믹스, 엔비디아 로보틱스 등)의 주요 소식(양산·상용화·대형 계약·투자·규제).
   - 상장·공급(최대 5): 주식 시장에 풀리는 물량 소식. (1) 앤트로픽·오픈AI·스페이스X 등 초대형 기업의 상장(IPO) 신고·일정·공모 규모·기업가치, (2) 메타·오라클 등 빅테크의 유상증자·주식 또는 전환사채 발행(AI 투자 재원 마련), (3) 대규모 보호예수(락업) 해제, 역대급 IPO 물량 전망. 같은 사건은 하나만 고르되 서로 다른 내용(신고서 제출, 규모, 시장 영향 전망)이면 따로 골라도 된다. 이 분류의 기사에는 implication 항목도 쓴다: 제목만 보고 추정한 시사점 한 문장(주식 공급이 늘면 수급 부담이 될 수 있다는 식), 반드시 "추정:"으로 시작하고 제목에 없는 숫자·사실은 만들지 않는다.
   - 이슈(최대 3): 요즘 시장의 쟁점. AI 자금조달 우려(데이터센터 투자·부채·오픈AI 자금), 사이버 보안 사고·보안주, 그 밖의 시장을 흔드는 이슈. title 맨 앞에 [AI자금] [보안] [기타] 중 하나를 붙인다.
   - 심리·수급(최대 3): 개인투자자(서학개미 포함)의 레버리지·인버스 ETF 쏠림, 빚투·신용융자, 풋/콜 비율·투자자 설문·공매도 같은 시장 심리·수급 기사. title에 어느 쪽(상승 베팅/하락 베팅/공포/낙관)에 쏠렸는지를 꼭 쓰고, 숫자는 제목에 있을 때만 쓴다. 상승 베팅과 하락 베팅 기사가 모두 있으면 둘 다 고른다. 이 분류의 기사에는 implication 항목도 쓴다: 제목만 보고 추정한 한 문장, 반드시 "추정:"으로 시작하고 제목에 없는 숫자·사실은 만들지 않으며, 쏠림만으로 바닥·고점을 단정하지 않는다.
   - 금(최대 2): 금값 급변, 중앙은행(특히 중국)의 금 매입, 금광주·금 관련 정책 소식.
   - 지정학: 전쟁, 외교, 제재 등. 소음이 많으니 일반 소식은 최대 2개만 고른다. 단 [경보] 기사는 개수와 상관없이 모두 고르고 category는 "지정학", level은 "high"로 한다.
     [경보] 표시가 없어도 대사관·공관·외교관 철수·감축·퇴거, 자국민(미국인 포함) 대피·출국 명령, 여행경보 상향 소식이면 그 항목에 "safety": true를 쓴다. 같은 사건의 [경보] 기사가 여럿이면 한국어 기사 하나만 고른다.
   - 정치(최대 3): 트럼프의 발언, 상무·재무장관 등 정책 당국자 발언, 중간선거와 관세 등 정책 소식.
   - 코인(최대 3): 비트코인·이더리움·ETF·규제 소식.
   - 보고서(최대 3): 오직 세계경제포럼(다보스)·글로벌 리스크 보고서, 국방수권법(NDAA), ARK Big Ideas 기사일 때만 쓴다. 다른 기관의 보고서나 업종 전망은 보고서로 분류하지 않는다. 이 분류의 기사에는 implication 항목도 쓴다: 제목만 보고 추정한 시장 시사점 한 문장. 반드시 "추정:"으로 시작하고, 제목에 없는 내용은 만들지 않는다.
   사람의 발언·행보를 다룬 기사([인물] 포함)를 시황 기사보다 우선한다.
4. title은 원래 제목의 뜻을 그대로 두고 40자 이내 한국어로 줄인다(영어는 번역한다). 사람의 발언이면 '인물 "핵심 발언"' 형식으로 쓴다.
   제목에 없는 사실, 숫자, 원인, 발언을 절대 덧붙이지 않는다.
5. level은 "high"(시장 방향을 바꿀 수 있어 꼭 확인, 최대 4개), "mid"(참고), "low"(단기 소음일 가능성) 중 하나다.
6. summary는 고른 기사와 아래 시장 숫자만 근거로 밤사이 분위기를 한국어 2문장 이내로 쓴다.
   원인을 단정하지 말고, 근거가 부족하면 "원인은 불명확"이라고 쓴다. 투자를 권유하는 표현은 쓰지 않는다.
   표현 강도는 시장 숫자에 맞춘다: 지수·자산 등락이 ±1% 안이면 '급락·폭락·급등·폭등·패닉' 같은 강한 말을 쓰지 말고 '소폭 하락', '약보합'처럼 쓴다. ±1~3%는 '하락·상승', ±3% 넘을 때만 '급락·급등'을 쓴다.
   숫자로 확인되지 않는 자산의 움직임은 쓰지 않는다. 자산마다 실제 숫자를 따로 보고 쓰며, 하나의 강한 움직임을 다른 자산에 일반화하지 않는다.

JSON만 출력한다. 형식: {{"summary": "...", "items": [{{"id": 번호, "category": "...", "title": "...", "level": "...", "implication": "(보고서 분류에만)", "safety": true(해당할 때만)}}]}}

[시장 숫자]
{mkt}

[뉴스 목록]
{lines}
"""


TAG_RE = re.compile(r"^\s*(\[(?:경보|인물)\]\s*)+")


def clean_title(text):
    """AI가 목록의 [경보]·[인물] 표시를 제목에 그대로 옮겨 적는 경우가 있어 지운다."""
    return TAG_RE.sub("", str(text)).strip()


def clip(text, n=60):
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


def item_sort_key(x):
    return (0 if x.get("alert") else 1, LEVEL_ORDER.get(x["level"], 1),
            CATEGORIES.index(x["category"]) if x["category"] in CATEGORIES else 99)


def pick_with_ai(cands):
    result = gemini_json(build_prompt(cands, market_text()))
    items = []
    used = set()
    for it in result.get("items", []):
        try:
            idx = int(it["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (1 <= idx <= len(cands)) or idx in used:
            continue
        used.add(idx)
        src = cands[idx - 1]
        cat = it.get("category") if it.get("category") in CATEGORIES else "월가"
        level = it.get("level") if it.get("level") in LEVEL_ORDER else "mid"
        title = clean_title(it.get("title") or src["title"])[:60]
        if cat == "보유" and not src.get("holding"):
            cat = "대형주"  # 내 보유 종목 기사가 아니면(AI가 잘못 분류) 보유 칸에 넣지 않는다
        if cat == "보유" and level == "low":
            continue  # 보유 종목은 중요한 소식만
        if cat == "보고서" and not REPORT_MONTHS.get(dt.datetime.now(KST).month):
            cat = "이슈"  # 보고서 시기가 아닐 때는 일반 이슈로 보낸다 (엉뚱한 보고서 기사 방지)
            it = {k: v for k, v in it.items() if k != "implication"}
        row = {"category": cat, "title": title, "url": src["url"], "source": src["source"], "level": level}
        if src.get("alert") or (it.get("safety") is True and not is_routine_advisory(src["title"])):  # 안전 신호는 분류·중요도를 코드가 고정한다
            row.update({"category": "지정학", "level": "high", "alert": True})
        if cat in IMPL_CATS and it.get("implication"):
            row["implication"] = str(it["implication"]).strip()[:120]
        items.append(row)
    # AI가 빠뜨린 안전 신호는 코드가 직접 넣는다 (제목은 원문 그대로)
    n_alert = sum(1 for x in items if x.get("alert"))
    for i, c in enumerate(cands, 1):
        if c.get("alert") and i not in used and n_alert < MAX_ALERTS:
            items.append({"category": "지정학", "title": clip(c["title"]), "url": c["url"], "source": c["source"],
                          "level": "high", "alert": True})
            n_alert += 1
    items.sort(key=item_sort_key)
    alerts = [x for x in items if x.get("alert")][:MAX_ALERTS]
    others = [x for x in items if not x.get("alert")][:MAX_PICK]
    return {"mode": "ai", "summary": str(result.get("summary") or "").strip(), "items": alerts + others}


def pick_raw(cands):
    """AI를 못 쓸 때: 목록마다 번갈아 가며 제목만 보여준다. 안전 신호는 그대로 챙긴다."""
    alerts = [
        {"category": "지정학", "title": clip(c["title"]), "url": c["url"], "source": c["source"], "level": "high", "alert": True}
        for c in cands if c.get("alert")
    ][:MAX_ALERTS]
    items = [
        {"category": "주요 뉴스", "title": c["title"][:60], "url": c["url"], "source": c["source"], "level": "mid"}
        for c in cands if not c.get("alert")
    ][:10]
    return {"mode": "raw", "summary": "", "items": alerts + items}


# ---------------------------------------------------------------- 주식 공포탐욕

def stock_fear_greed():
    r = requests.get(
        "https://production.dataviz.cnn.io/index/fearandgreed/graphdata",
        headers={
            "User-Agent": BROWSER_UA,
            "Accept": "application/json",
            "Referer": "https://edition.cnn.com/",
            "Origin": "https://edition.cnn.com",
        },
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    fg = r.json()["fear_and_greed"]
    return {
        "score": float(fg["score"]),
        "rating": fg.get("rating", ""),
        "prev_close": float(fg["previous_close"]),
        "week": float(fg["previous_1_week"]),
        "month": float(fg["previous_1_month"]),
        "timestamp": fg.get("timestamp"),
    }


# ---------------------------------------------------------------- 일정

def title_ko(title):
    for key, ko in TITLE_KO:
        if key in title:
            if key == "FOMC Member":
                return f"{ko} ({title.replace('FOMC Member', '').replace('Speaks', '').strip()})"
            return ko
    return title


def kind_of(title):
    t = title.lower()
    if any(k in t for k in ("speaks", "testifies", "press conference")):
        return "발언"
    if any(k in t for k in ("federal funds rate", "fomc statement", "fomc meeting minutes", "interest rate")):
        return "정책"
    return "지표"


ECON_URLS = [
    ("https://nfs.faireconomy.media/ff_calendar_thisweek.json", True),
    ("https://nfs.faireconomy.media/ff_calendar_nextweek.json", False),  # 아직 안 올라왔으면 건너뜀
]


def econ_events(now):
    today, week = [], []
    for url, required in ECON_URLS:
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
            r.raise_for_status()
            rows = r.json()
        except Exception:
            if required:
                raise
            continue
        for e in rows:
            if e.get("country") != "USD" or e.get("impact") not in ("High", "Medium"):
                continue
            try:
                when = dt.datetime.fromisoformat(e["date"]).astimezone(KST)
            except (KeyError, ValueError):
                continue
            row = {
                "ymd": f"{when:%Y-%m-%d}",
                "date": f"{when:%m/%d}({WEEKDAYS[when.weekday()]})",
                "time": f"{when:%H:%M}",
                "title": title_ko(e.get("title", "")),
                "kind": kind_of(e.get("title", "")),
                "impact": e.get("impact"),
                "forecast": e.get("forecast") or "",
                "previous": e.get("previous") or "",
            }
            if now <= when < now + dt.timedelta(hours=24):
                today.append((when, row))
            elif now + dt.timedelta(hours=24) <= when <= now + dt.timedelta(days=10) and e.get("impact") == "High":
                week.append((when, row))
    today.sort(key=lambda x: x[0])
    week.sort(key=lambda x: x[0])
    return [r for _, r in today], [r for _, r in week]


MANUAL_HORIZON_DAYS = 60  # events.json 의 일정을 며칠 앞까지 가져올지 (달력의 '다가오는 일정' 그림용)


def manual_events(now, econ_titles, econ_ymds=()):
    """events.json 에 직접 적어 둔 일정(중간선거, 국채 발행계획 등). 파일이 없으면 건너뜀."""
    try:
        with open("events.json", encoding="utf-8") as fp:
            data = json.load(fp)
    except (OSError, ValueError):
        return []
    out = []
    for m in data:
        try:
            d = dt.datetime.strptime(m["date"], "%Y-%m-%d")
        except (KeyError, ValueError, TypeError):
            continue
        title = str(m.get("title", "")).strip()
        if m.get("kind") == "지표" and m["date"] in econ_ymds:
            continue  # 같은 날 경제 캘린더에 지표가 이미 있으면 중복 방지 (없으면 직접 적어 둔 지표 일정을 보여준다)
        if not title or not (now.date() <= d.date() <= (now + dt.timedelta(days=MANUAL_HORIZON_DAYS)).date()):
            continue
        if "베이지북" in title and any("베이지북" in t or "Beige" in t for t in econ_titles):
            continue  # 경제 캘린더에 이미 있으면 중복 방지
        if "FOMC" in title and any("FOMC" in t for t in econ_titles):
            continue  # 경제 캘린더에 이미 있으면 중복 방지
        out.append({"ymd": m["date"], "time": "", "title": title, "kind": m.get("kind") or "이벤트",
                    "impact": m.get("impact")})
    out.sort(key=lambda x: x["ymd"])
    return out


EARN_FAILED_DAYS = []
HELD_NAMES = {h["symbol"].upper(): h["ko"] for h in HOLDINGS if re.fullmatch(r"[A-Za-z]{1,5}", h["symbol"])}


def earnings_range(start, end):
    """Finnhub 실적 일정. 여러 날을 한꺼번에 받으면 일부 날짜가 빠지는 일이 있어 하루씩 조회한다."""
    key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if not key:
        raise RuntimeError("FINNHUB_API_KEY 없음")
    EARN_FAILED_DAYS.clear()
    d0 = dt.datetime.strptime(start, "%Y-%m-%d").date()
    d1 = dt.datetime.strptime(end, "%Y-%m-%d").date()
    out, seen, ok_days, raw_count = [], set(), 0, 0
    day = d0
    while day <= d1:
        ymd = f"{day:%Y-%m-%d}"
        day += dt.timedelta(days=1)
        time.sleep(0.2)
        try:
            r = requests.get("https://finnhub.io/api/v1/calendar/earnings",
                             params={"from": ymd, "to": ymd, "token": key}, timeout=TIMEOUT)
            r.raise_for_status()
            rows = r.json().get("earningsCalendar", []) or []
        except Exception:
            EARN_FAILED_DAYS.append(ymd[5:])
            continue
        ok_days += 1
        raw_count += len(rows)
        for e in rows:
            sym = e.get("symbol")
            held_name = HELD_NAMES.get(sym)
            name = WATCH.get(sym) or held_name
            d = e.get("date") or ymd
            if not name or (name, d) in seen:
                continue
            seen.add((name, d))
            hour = e.get("hour") or ""
            eps = e.get("epsEstimate")
            out.append({
                "symbol": sym, "name": name, "ymd": d, "hour": hour,
                "when": HOUR_LABEL.get(hour, "시간 미정"),
                "eps_estimate": eps if isinstance(eps, (int, float)) else None,
                "held": bool(held_name),
            })
    if ok_days == 0:
        raise SafeError("모든 날짜 조회 실패")
    print(f"실적 일정: {ok_days}일 조회, 전체 {raw_count}건 중 주요 기업 {len(out)}건")
    out.sort(key=lambda x: (x["ymd"], HOUR_ORDER.get(x["hour"], 3), x["name"]))
    return out


IPO_MIN_VALUE = 1_000_000_000   # 공모 규모가 이 금액(달러) 이상인 대형 상장만 보여준다


def ipo_events(now):
    """Finnhub 상장(IPO) 일정 중 대형만. 무료 키로 안 열리면(401/403) 조용히 건너뛴다."""
    key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if not key:
        return []
    start, end = f"{now:%Y-%m-%d}", f"{now + dt.timedelta(days=14):%Y-%m-%d}"
    r = requests.get("https://finnhub.io/api/v1/calendar/ipo",
                     params={"from": start, "to": end, "token": key}, timeout=TIMEOUT)
    if r.status_code in (401, 403):
        print("IPO 일정: 이 키로는 조회 권한이 없어 건너뜁니다")
        return []
    r.raise_for_status()
    out = []
    for e in r.json().get("ipoCalendar", []) or []:
        name, d = str(e.get("name") or "").strip(), e.get("date")
        val = e.get("totalSharesValue")
        if not name or not d or not isinstance(val, (int, float)) or val < IPO_MIN_VALUE:
            continue
        status = str(e.get("status") or "")
        label = {"priced": "공모가 확정", "expected": "상장 예정", "filed": "신고서 제출"}.get(status.lower(), "상장 일정")
        out.append({"ymd": d, "time": "", "kind": "이벤트",
                    "title": f"{name} IPO {label} · 공모 규모 약 {val / 1e8:,.0f}억 달러"})
    out.sort(key=lambda x: x["ymd"])
    print(f"IPO 일정: 대형 {len(out)}건")
    return out


def cmc_fear_greed():
    """코인마켓캡 공포탐욕지수 (CMC_API_KEY 가 있을 때만). 없으면 None."""
    key = os.environ.get("CMC_API_KEY", "").strip()
    if not key:
        return None
    r = requests.get(
        "https://pro-api.coinmarketcap.com/v3/fear-and-greed/latest",
        headers={"X-CMC_PRO_API_KEY": key, "Accept": "application/json"},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    d = r.json()["data"]
    if isinstance(d, list):
        d = d[0]
    return {"value": float(d["value"]), "label": d.get("value_classification", "")}


# ---------------------------------------------------------------- 정기 코너

PREVIEW_EARN = {"NVDA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "TSLA", "AVGO", "TSM", "AMD", "INTC", "MU",
                "ORCL", "PLTR", "NFLX", "CRM", "JPM", "GS", "WMT", "HD", "COST", "LLY", "UNH", "XOM", "BA",
                "COIN", "MSTR", "ASML", "QCOM", "ANET", "SMCI", "VRT", "CRDO"}


def forced(name):
    """GitHub에서 손으로 실행할 때 force_sections 칸에 적은 코너는 오늘이 아니어도 보여준다(테스트용)."""
    return name in [x.strip() for x in os.environ.get("FORCE_SECTIONS", "").split(",")]


def read_json_file(path, default):
    try:
        with open(path, encoding="utf-8") as fp:
            return json.load(fp)
    except (OSError, ValueError):
        return default


def month_preview(now):
    """월말(내일이 다음 달)에 보여줄 다음 달 주요 일정. events.json + 주요 기업 실적."""
    tomorrow = now + dt.timedelta(days=1)
    if tomorrow.month == now.month and not forced("monthend"):
        return None
    # 다음 달 1일 ~ 말일 (테스트로 강제할 때도 같은 계산)
    first = (now.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
    last = (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    events = []
    for m in read_json_file("events.json", []):
        try:
            d = dt.datetime.strptime(m["date"], "%Y-%m-%d")
        except (KeyError, ValueError, TypeError):
            continue
        if first.date() <= d.date() <= last.date():
            events.append({"ymd": m["date"], "title": str(m.get("title", "")), "kind": m.get("kind") or "이벤트"})
    events.sort(key=lambda x: x["ymd"])
    out = {"label": f"{first.month}월", "events": events, "earnings": [], "error": None}
    try:
        for e in earnings_range(f"{first:%Y-%m-%d}", f"{last:%Y-%m-%d}"):
            if e["symbol"] in PREVIEW_EARN or e.get("held"):
                out["earnings"].append(e)
    except Exception as e:
        out["error"] = err_text(e)
    return out


def monthly_reminders(now):
    if now.day != 1 and not forced("monthly"):
        return None
    items = read_json_file("reminders.json", {}).get("monthly", [])
    return [str(x) for x in items if str(x).strip()] or None


def economist_cover(now):
    """이코노미스트 표지지표(반대로 해석하는 참고용). 금요일(새 호 발행 다음 날)에 보여준다.
    표지 그림 자체는 자동으로 읽을 수 없어, 관련 기사 제목 + covers.json 에 직접 적은 내용을 보여준다."""
    if now.weekday() != 4 and not forced("cover"):
        return None
    out = {"manual": None, "links": [], "error": None}
    for c in read_json_file("covers.json", []):
        try:
            d = dt.datetime.strptime(c["date"], "%Y-%m-%d").date()
        except (KeyError, ValueError, TypeError):
            continue
        if 0 <= (now.date() - d).days <= 7:
            out["manual"] = {"date": c["date"], "topic": str(c.get("topic", "")), "reading": str(c.get("reading", ""))}
    try:
        url = gnews('"The Economist" cover OR "this week\'s cover" OR "weekly edition"', "en", days=3)
        found = [it for it in parse_feed("표지-이코노미스트", url, now, 72)
                 if re.search(r"economist|이코노미스트", it["title"] + " " + it["source"], re.I)
                 and re.search(r"cover|표지", it["title"], re.I)]
        for it in found[:3]:
            out["links"].append({"title": it["title"][:80], "url": it["url"], "source": it["source"]})
    except Exception as e:
        out["error"] = err_text(e)
    return out


BIG_MOVE = 5.0  # 전일 대비 이 % 이상 움직인 보유 종목은 원인을 찾을 수 있게 관련 기사도 붙인다


MOVER_REASON = re.compile(r"주가|급등|급락|상승|하락|폭락|폭등|반등|목표가|목표주가|투자의견|실적|가이던스|전망|소송|조사|규제|제재|수출|관세|금리|유가|금값|금 가격|환율|매도|매수|순매|공매도|지수|편출|편입|MSCI|합병|인수|공급|계약|승인|리콜|감산|증산|배당|증자|상장|가격|stock|shares|price|earnings|guidance|downgrade|upgrade|lawsuit|probe", re.I)
MOVER_NOISE = re.compile(r"채용|인사|임원|승진|행사|이벤트|프로모션|할인|후기|맛집|캠페인|기부|봉사|협약식|세미나|포럼|수상|표창|학력|복지|성과급")


def mover_news(h, now):
    """큰 변동 종목의 관련 기사. 주가가 움직일 만한 이유(실적·전망·규제·수급 등)가 제목에 있는 기사만 남기고 채용·행사 같은 기사는 뺀다."""
    terms = [f'"{h["ko"]}"'] + ([f'"{h["en"]}"'] if h["en"] else [])
    url = gnews("(" + " OR ".join(terms) + ")", "ko", days=3)
    items = [i for i in parse_feed("보유-변동", url, now, 72) if match_one(h, i["title"])]  # 이 종목 이야기인 기사만 (다른 보유 종목 기사는 뺀다)
    items = [i for i in items if MOVER_REASON.search(i["title"]) and not MOVER_NOISE.search(i["title"])][:2]
    return [{"title": clip(i["title"], 70), "url": i["url"]} for i in items]


def quote_change(res, now, is_kr):
    """Yahoo 일봉 응답에서 (직전 거래일 종가 대비 등락률 %, 기준 날짜)를 구한다.
    마지막 막대의 종가가 비어 있거나 늦게 반영돼도 흔들리지 않게, 응답의 '현재가(regularMarketPrice)'와
    '직전 거래일 종가'를 따로 찾는다. 한국 종목은 장이 열려 있는 동안엔 어제 종가 기준으로 계산한다."""
    meta = res.get("meta", {})
    off = meta.get("gmtoffset", 0)

    def day_of(ts):
        return (dt.datetime.fromtimestamp(ts, dt.timezone.utc) + dt.timedelta(seconds=off)).strftime("%Y-%m-%d")

    bars = [(day_of(t), c) for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]) if c is not None]
    if not bars:
        raise RuntimeError("값이 비어 있음")
    price, last_day = bars[-1][1], bars[-1][0]
    if meta.get("regularMarketPrice") is not None and meta.get("regularMarketTime"):
        price, last_day = float(meta["regularMarketPrice"]), day_of(meta["regularMarketTime"])
    if is_kr and last_day == f"{now:%Y-%m-%d}" and now.hour * 60 + now.minute < 15 * 60 + 40:
        done = [x for x in bars if x[0] < last_day]  # 오늘 한국 장은 아직 진행 중이라 어제까지만 쓴다
        if not done:
            raise RuntimeError("기록이 부족함")
        last_day, price = done[-1]
    prev = [c for d, c in bars if d < last_day]
    if not prev:
        raise RuntimeError("기록이 부족함")
    return round((price / prev[-1] - 1) * 100, 1), last_day


def holdings_quotes(now):
    """보유 종목의 전일 대비 등락률 (Yahoo Finance). 비트코인은 [시장]에 이미 있어서 뺀다."""
    out, failed = [], 0
    for h in HOLDINGS:
        if h["symbol"].upper() in ("BTC", "BTC-USD"):
            continue
        time.sleep(0.2)
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{h['symbol']}",
                             params={"range": "10d", "interval": "1d"}, headers=HEADERS, timeout=TIMEOUT)
            r.raise_for_status()
            is_kr = h["symbol"].upper().endswith((".KS", ".KQ"))
            chg, day = quote_change(r.json()["chart"]["result"][0], now, is_kr)
            row = {"name": h["ko"], "sym": h["symbol"], "change": chg, "date": day, "kr": is_kr}
            if abs(chg) >= BIG_MOVE:
                row["big"] = True
                try:
                    row["news"] = mover_news(h, now)
                except Exception:
                    row["news"] = []
            out.append(row)
        except Exception:
            failed += 1
    return out, failed


# ---------------------------------------------------------------- 실행

def main():
    now = dt.datetime.now(KST)
    failures = []
    out = {"generated_at": now.isoformat(), "stock_fg": None, "news": None,
           "today_events": [], "week_events": [], "manual_events": [], "earnings": [],
           "today_ymd": f"{now:%Y-%m-%d}", "coin_fg_cmc": None}

    try:
        out["stock_fg"] = stock_fear_greed()
    except Exception as e:
        failures.append({"name": "주식 공포탐욕지수", "error": err_text(e)})

    cands = collect_news(now, failures)
    if cands:
        try:
            out["news"] = pick_with_ai(cands)
        except Exception as e:
            failures.append({"name": "AI 뉴스 선별", "error": err_text(e)})
            out["news"] = pick_raw(cands)
    else:
        failures.append({"name": "뉴스", "error": "후보 기사가 없음"})

    try:
        out["today_events"], out["week_events"] = econ_events(now)
    except Exception as e:
        failures.append({"name": "경제지표 일정", "error": err_text(e)})

    titles = [e["title"] for e in out["today_events"] + out["week_events"]]
    econ_ymds = {e["ymd"] for e in out["today_events"] + out["week_events"] if e.get("kind") == "지표"}
    out["manual_events"] = manual_events(now, titles, econ_ymds)
    try:
        out["manual_events"] += ipo_events(now)
    except Exception as e:
        failures.append({"name": "IPO 일정", "error": err_text(e)})

    try:
        out["earnings"] = earnings_range(f"{now:%Y-%m-%d}", f"{now + dt.timedelta(days=10):%Y-%m-%d}")
        if EARN_FAILED_DAYS:
            failures.append({"name": "실적 일정(일부 날짜)", "error": ",".join(EARN_FAILED_DAYS)})
    except Exception as e:
        failures.append({"name": "실적 일정", "error": err_text(e)})

    try:
        out["coin_fg_cmc"] = cmc_fear_greed()
    except Exception as e:
        failures.append({"name": "코인 공포탐욕(CMC)", "error": err_text(e)})

    if HOLDINGS:
        quotes, failed = holdings_quotes(now)
        out["holdings"] = quotes
        if failed:
            failures.append({"name": "보유 종목 시세", "error": f"{failed}개 실패"})
    try:
        out["month_preview"] = month_preview(now)
    except Exception as e:
        failures.append({"name": "다음 달 일정", "error": err_text(e)})
    out["monthly_reminders"] = monthly_reminders(now)
    try:
        out["cover"] = economist_cover(now)
    except Exception as e:
        failures.append({"name": "이코노미스트 표지", "error": err_text(e)})

    out["failures"] = failures
    with open("extras.json", "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, indent=2)

    news = out["news"] or {}
    print(f"뉴스 {len(news.get('items', []))}건({news.get('mode', '없음')}) / 오늘 지표 {len(out['today_events'])}건 / "
          f"이번 주 지표 {len(out['week_events'])}건 / 실적 {len(out['earnings'])}건 / 주식 공포탐욕 "
          f"{'성공' if out['stock_fg'] else '실패'}")
    for f in failures:
        print(f"  가져오지 못함: {f['name']} - {f['error']}")
    # 일부 실패는 정상으로 취급한다 (send_telegram.py 가 빠진 부분을 알려준다)


if __name__ == "__main__":
    main()

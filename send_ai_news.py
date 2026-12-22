"""AI 소식 전달 - Claude 예약 작업이 정리한 글(TEXT)을 'AI 소식' 텔레그램 방(AI_NEWS_CHAT_ID)으로 보낸다.
아침 시황 방(TELEGRAM_CHAT_ID)으로는 절대 보내지 않는다. 방 번호가 없으면 보내지 않고 실패로 끝낸다."""
import json
import os
import sys
import time
import urllib.request

LIMIT = 3500  # 텔레그램 한 메시지 최대 4096자보다 여유 있게


def chunks(text):
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > LIMIT:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:LIMIT])
            line = line[LIMIT:]
        if len(cur) + len(line) > LIMIT:
            out.append(cur)
            cur = ""
        cur += line
    if cur.strip():
        out.append(cur)
    return out


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("AI_NEWS_CHAT_ID", "").strip()
    text = os.environ.get("TEXT", "").strip()
    if not chat:
        print("AI_NEWS_CHAT_ID 금고 값이 없어서 보내지 않았습니다 (아침 시황 방으로는 보내지 않음).")
        sys.exit(1)
    if not token or not text:
        print("토큰 또는 보낼 글이 비어 있어 보내지 않았습니다.")
        sys.exit(1)
    parts = chunks(text)
    for i, p in enumerate(parts, 1):
        body = json.dumps({"chat_id": chat, "text": p, "disable_web_page_preview": True}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                ok = json.load(r).get("ok")
        except Exception as e:  # 토큰이 오류 문구에 섞이지 않게 종류만 출력
            print(f"{i}/{len(parts)}번째 메시지 전송 실패: {type(e).__name__}")
            sys.exit(1)
        print(f"{i}/{len(parts)}번째 메시지 전송 {'성공' if ok else '실패'}")
        if not ok:
            sys.exit(1)
        time.sleep(1)


if __name__ == "__main__":
    main()

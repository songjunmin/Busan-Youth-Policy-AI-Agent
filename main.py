"""1단계: 청년G대 접속과 디스코드 알림을 테스트한다."""
import os
import re
import sys

import requests

# 확인할 페이지 (이름: 주소)
PAGES = {
    "청년월세 지원": "https://young.busan.go.kr/index.nm?menuCd=37",
    "중개보수 및 이사비 지원": "https://young.busan.go.kr/index.nm?menuCd=271",
}
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; busan-youth-alert/0.1)"}


def html_to_text(html):
    """HTML에서 스크립트와 태그를 지우고 글자만 남긴다."""
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def check_page(name, url):
    """페이지를 열어 본다. (성공 여부, 결과 문장)을 돌려준다."""
    try:
        res = requests.get(url, headers=HEADERS, timeout=20)
        res.raise_for_status()
    except requests.RequestException as e:
        return False, f"❌ {name}: 접속 실패 ({type(e).__name__})"
    res.encoding = res.apparent_encoding
    text = html_to_text(res.text)
    if "신청" not in text:
        return False, f"⚠️ {name}: 열렸지만 공고 내용이 없음 ({len(text)}자)"
    return True, f"✅ {name}: 정상 ({len(text)}자)"


def send_discord(message):
    """디스코드로 메시지를 보낸다. 주소는 Secret에서 읽는다."""
    webhook = os.environ.get("DISCORD_WEBHOOK")
    if not webhook:
        print("DISCORD_WEBHOOK Secret이 없습니다.")
        return False
    try:
        res = requests.post(webhook, json={"content": message}, timeout=20)
        res.raise_for_status()
    except requests.RequestException as e:
        # 오류 내용에 웹훅 주소가 들어 있을 수 있어 종류만 출력한다.
        print(f"디스코드 전송 실패 ({type(e).__name__})")
        return False
    return True


def main():
    results = [check_page(name, url) for name, url in PAGES.items()]
    report = "**[테스트] 부산 청년정책 알리미**\n" + "\n".join(m for _, m in results)
    print(report)
    sent = send_discord(report)
    return 0 if sent and all(ok for ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())

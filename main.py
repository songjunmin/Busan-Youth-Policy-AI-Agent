"""부산 청년정책 알리미: 온통청년 API와 청년G대에서 내게 맞는 새 소식만 알린다."""
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from policy_api import DISTRICT, TITLE_EXCLUDE, PolicyError, check_policies

BASE = "https://young.busan.go.kr"
PROGRAM_URL = f"{BASE}/policySupport/list.nm?menuCd=12"
NOTICE_URL = f"{BASE}/article/list.nm?menuCd=153"
# 신청기간이 바뀌는지 지켜볼 정책 (이름: 주소)
WATCH_PAGES = {
    "청년월세 지원": f"{BASE}/index.nm?menuCd=37",
    "머물자리론": f"{BASE}/index.nm?menuCd=0",
    "중개보수 및 이사비 지원": f"{BASE}/index.nm?menuCd=271",
    "디딤돌카드+": f"{BASE}/index.nm?menuCd=31",
    "부산청년만원+문화패스": f"{BASE}/index.nm?menuCd=234",
}
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; busan-youth-alert/0.3)"}
SEEN_FILE = Path(__file__).parent / "data" / "seen.json"
DATE = re.compile(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}")
KST = timezone(timedelta(hours=9))
MAX_SEEN = 1000      # 목록별로 기억할 최대 개수
MAX_MESSAGE = 1900   # 디스코드 한 메시지 제한은 2000자
RETRY_WAIT = 5       # 접속 실패 시 기다릴 시간(초). 두 번째는 2배로 기다린다
PAGE_WAIT = 2        # 페이지 사이에 쉬는 시간(초)
TIMEOUT = (10, 20)   # 연결 10초, 응답 20초까지 기다린다


# 신청 일정이 적히는 표현들. 예: "신청기간 : ...", "신청일시 : ...", "2027년은 2월부터 신청 가능"
PERIOD = re.compile(
    r"(?:신청|접수|모집)\s*(?:기간|일시)\s*[:：]?\s*.{5,60}"
    r"|20\d\d년은.{2,40}?신청\s*가능"
)
# 연결 하나를 계속 써서 페이지마다 새로 접속하지 않게 한다.
session = requests.Session()
session.headers.update(HEADERS)


# ---------- 1. 수집 ----------
def fetch(url):
    """페이지를 가져온다. 실패하면 최대 3번까지 시도한다."""
    for attempt in range(3):
        try:
            res = session.get(url, timeout=TIMEOUT)
            res.raise_for_status()
            return BeautifulSoup(res.content, "html.parser")
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(RETRY_WAIT * (attempt + 1))


def clean(text):
    return re.sub(r"\s+", " ", text).strip()


def parse_programs(soup):
    """청년지원 프로그램 목록. 글마다 있는 고유번호(bizSid)로 구분한다."""
    items = {}
    for a in soup.select('a[href*="bizSid="]'):
        url = urljoin(PROGRAM_URL, a["href"])
        key = parse_qs(urlparse(url).query).get("bizSid", [""])[0]
        title = clean(a.get_text(" "))
        # 같은 글에 링크가 여러 개면 글자가 가장 많은 것을 쓴다.
        if key and len(title) > len(items.get(key, {}).get("title", "")):
            items[key] = {"title": title, "url": url}
    return items


def parse_notices(soup):
    """공지사항 표. 글 주소가 따로 없어서 날짜와 제목으로 구분한다."""
    items = {}
    for row in soup.select("tr"):
        cells = [clean(c.get_text(" ")) for c in row.find_all("td")]
        date = next((m.group() for c in cells if (m := DATE.search(c))), None)
        titles = [c for c in cells if c and not DATE.fullmatch(c) and not c.isdigit()]
        if date and titles:
            title = max(titles, key=len)
            items[f"{date} {title}"] = {"title": f"{title} ({date})", "url": NOTICE_URL}
    return items


def parse_period(soup):
    """정책 페이지에서 신청 일정이 적힌 부분을 최대 3개까지 찾는다."""
    text = clean(soup.get_text(" "))
    found = [m.group().strip() for m in PERIOD.finditer(text)]
    return " / ".join(found[:3]) or None


# ---------- 2. 비교 ----------
def find_new(items, seen_keys):
    return [item for key, item in items.items() if key not in seen_keys]


def my_district():
    """MY_PROFILE에서 내 구 이름만 읽는다. 잘못됐으면 온통청년 쪽에서 알린다."""
    try:
        return json.loads(os.environ.get("MY_PROFILE", ""))["district"]
    except (ValueError, KeyError, TypeError):
        return None


def is_relevant(title, district):
    """제목에 다른 구 이름이나 나와 관계없는 대상이 있으면 False"""
    if TITLE_EXCLUDE.search(title):
        return False
    if not district or district in title:
        return True
    # '강서구'에는 '서구'가, '부산진구' 등에는 다른 이름이 섞일 수 있어 긴 이름부터 찾는다.
    names = sorted(DISTRICT, key=len, reverse=True)
    return not re.search("|".join(names), title)


def remember(seen_keys, items):
    """새 글을 기억 목록 뒤에 붙이고, 너무 길면 오래된 것부터 지운다."""
    added = [key for key in items if key not in seen_keys]
    return (list(seen_keys) + added)[-MAX_SEEN:]


def check_list(label, url, parser, seen, key, news, errors):
    try:
        items = parser(fetch(url))
    except requests.RequestException as e:
        errors.append(f"{label}: 접속 실패 ({type(e).__name__})")
        return
    if not items:
        errors.append(f"{label}: 글을 찾지 못함 (사이트 구조 확인 필요)")
        return
    if key not in seen:  # 첫 실행은 알림 폭탄을 막기 위해 기록만 한다.
        first = next(iter(items.values()))["title"]
        news.append(f"📌 {label} {len(items)}건 기록 완료\n   예: {first[:80]}")
    else:
        district = my_district()
        for item in find_new(items, seen[key]):
            if not is_relevant(item["title"], district):
                continue
            news.append(f"🆕 [{label}] {item['title'][:200]}\n<{item['url']}>")
    seen[key] = remember(seen.get(key, []), items)


def check_period(name, url, seen, news, errors):
    try:
        now = parse_period(fetch(url))
    except requests.RequestException as e:
        errors.append(f"{name}: 접속 실패 ({type(e).__name__})")
        return
    if now is None:
        errors.append(f"{name}: 신청기간을 찾지 못함")
        return
    periods = seen.setdefault("periods", {})
    before = periods.get(name)
    if before is None:
        news.append(f"📌 {name} 신청기간 기록: {now}")
    elif before != now:
        news.append(f"🔔 [{name}] 신청기간이 바뀌었어요\n이전: {before}\n현재: {now}\n<{url}>")
    periods[name] = now


# ---------- 3. 알림 ----------
def split_messages(lines):
    """디스코드 글자 수 제한에 맞춰 메시지를 나눈다."""
    chunks, current = [], ""
    for line in lines:
        if current and len(current) + len(line) + 2 > MAX_MESSAGE:
            chunks.append(current)
            current = ""
        # 목록 줄(- )끼리는 붙이고, 나머지는 한 줄 띄운다.
        gap = "\n" if line.startswith("- ") else "\n\n"
        current += (gap if current else "") + line
    return chunks + [current] if current else chunks


def send_discord(message):
    webhook = os.environ.get("DISCORD_WEBHOOK")
    if not webhook:
        print("DISCORD_WEBHOOK Secret이 없습니다.")
        return False
    # allowed_mentions: 공고 제목에 @everyone이 있어도 호출되지 않게 한다.
    body = {"content": message, "allowed_mentions": {"parse": []}}
    try:
        requests.post(webhook, json=body, timeout=20).raise_for_status()
    except requests.RequestException as e:
        # 오류 내용에 웹훅 주소가 들어 있을 수 있어 종류만 출력한다.
        print(f"디스코드 전송 실패 ({type(e).__name__})")
        return False
    time.sleep(1)  # 연속 전송 제한을 피한다.
    return True


# ---------- 실행 ----------
def main():
    seen = json.loads(SEEN_FILE.read_text("utf-8")) if SEEN_FILE.exists() else {}
    news, errors = [], []

    # 1) 온통청년 API: 전국·부산 정책을 내 조건으로 거른다.
    try:
        show_all = os.environ.get("SHOW_ALL") == "true"
        news += check_policies(seen, datetime.now(KST).date(), show_all)
    except PolicyError as e:
        errors.append(f"온통청년: {e}")

    # 2) 청년G대: 온통청년보다 먼저 올라올 수 있는 공지와 신청기간을 본다.
    site_errors = []
    jobs = [
        ("청년지원 프로그램", lambda: check_list(
            "청년지원 프로그램", PROGRAM_URL, parse_programs, seen, "programs", news, site_errors)),
        ("공지사항", lambda: check_list(
            "공지사항", NOTICE_URL, parse_notices, seen, "notices", news, site_errors)),
    ]
    for name, url in WATCH_PAGES.items():
        jobs.append((name, lambda name=name, url=url: check_period(name, url, seen, news, site_errors)))

    for number, (name, job) in enumerate(jobs, 1):
        print(f"[{number}/{len(jobs)}] {name} 확인 중", flush=True)
        job()
        # 첫 페이지부터 접속이 안 되면 사이트 전체 문제로 보고 바로 멈춘다.
        if number == 1 and site_errors and "접속 실패" in site_errors[0]:
            site_errors[:] = ["청년G대에 접속하지 못해 이번 확인을 건너뛰었어요. 다음 실행 때 다시 확인할게요."]
            break
        time.sleep(PAGE_WAIT)
    errors += site_errors

    # 공개 로그이므로 내게 맞는 정책이 무엇인지는 출력하지 않는다.
    print(f"확인 실패 {len(errors)}건")
    for error in errors:
        print("-", error)

    lines = list(news)
    if errors:
        lines.append("⚠️ 확인 실패\n" + "\n".join(f"- {e}" for e in errors))
    if lines:
        lines.insert(0, "**부산 청년정책 알리미**")
    # 전송에 실패하면 기록하지 않아서 다음 실행 때 다시 알린다.
    if not all(send_discord(m) for m in split_messages(lines)):
        return 1

    SEEN_FILE.parent.mkdir(exist_ok=True)
    SEEN_FILE.write_text(json.dumps(seen, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

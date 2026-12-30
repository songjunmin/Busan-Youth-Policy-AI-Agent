"""온통청년 청년정책 API에서 정책을 받아 내 조건에 맞는 것만 고른다."""
import hashlib
import json
import os
import re
import time
from datetime import date, datetime

import requests

import ai_judge

API_URL = "https://www.youthcenter.go.kr/go/ythip/getPlcy"
DETAIL_URL = "https://www.youthcenter.go.kr/youthPolicy/ythPlcyTotalSearch/ythPlcyDetail/"
PAGE_SIZE = 1000
TIMEOUT = (10, 90)
RETRY_WAIT = 5

# 내 조건의 글자를 API 코드로 바꾸는 표
DISTRICT = {
    "중구": "26110", "서구": "26140", "동구": "26170", "영도구": "26200",
    "부산진구": "26230", "동래구": "26260", "남구": "26290", "북구": "26320",
    "해운대구": "26350", "사하구": "26380", "금정구": "26410", "강서구": "26440",
    "연제구": "26470", "수영구": "26500", "사상구": "26530", "기장군": "26710",
}
JOB = {"재직": "0013001", "자영업": "0013002", "미취업": "0013003", "프리랜서": "0013004"}
EDUCATION = {"고교 졸업": "0049004", "대학 재학": "0049005", "대학 졸업 예정": "0049006",
             "대학 졸업": "0049007", "석박사": "0049008"}
MAJOR = {"인문": "0011001", "사회": "0011002", "상경": "0011003", "이학": "0011004",
         "공학": "0011005", "예체능": "0011006", "농산업": "0011007"}
MARRIED, SINGLE = "0055001", "0055002"
# '제한없음'과 '기타'. 기타는 조건이 글로만 적혀 있어서 빼지 않고 확인 표시를 한다.
ANY_CODES = {"0013010", "0049010", "0011009", "0055003", "0014010"}
ETC_CODES = {"0013009", "0049009", "0011008", "0014008", "0014009"}

# 주관기관이 다른 시·도청이면 뺀다. '서울대학교'처럼 이름에 지역이 든 기관은 빼지 않는다.
OTHER_REGIONS = re.compile(
    r"^(?:서울|대구|인천|광주|대전|울산|세종|경기|강원|충청|전라|전북|전남|경상|제주)\S*?(?:시|도)(?:\s|$)")
# 코드로는 걸러지지 않는 대상을 제목으로 거른다.
TITLE_EXCLUDE = re.compile(
    r"신혼|임산부|출산|난임|다자녀|한부모|영농|귀농|농업인|어업인|재직자|근로자|고등학생|창업"
    r"|대학생|대학원|예술인|경계선|고립|은둔|가족돌봄|돌봄필요|자립준비|보호종료|장애인|북한이탈|다문화"
    r"|사업주|일자리도약장려금|사업장|우수\s*기업|기업\s*환경|모니터링"
    r"|전세피해|자살|고독사|퇴소청소년|신생아|직업계고|연구소|호남|어촌|농지|창작자")
# AI가 판단하지 못했을 때 쓰는 예비 기준: 제목에 이 말이 있으면 혜택으로 본다.
WANTED = re.compile(
    r"월세|주거비|보증료|이사비|패스|적금|저축|통장|자산형성|응시료|자격증|면접|정장|취업성공"
    r"|건강|심리상담|마음건강|검진|바우처|할인|교통비|생활비|식비|수당|지원금|장려금|축하금|정착금")
# 위 말이 있어도 빼는 것: 빚, 공공임대 입주자용, 부산 밖에 사는 사람용
UNWANTED = re.compile(r"대출|융자|임대주택|평생함께|생활인구")
# 소득이 있어야 받을 수 있는 것. 취업하면(job_status를 바꾸면) 다시 알린다.
WORKERS_ONLY = re.compile(r"이사비|기쁨두배|청약통장")
# 혜택이 아니라 정부가 하는 일을 적은 제목. 신청 방법이 없을 때만 뺀다.
ADMIN_TITLE = re.compile(
    r"(?:추진|확대|강화|조성|근절|구축|개선|활성화|완화|설치|적용|점검|실시|개발|운영|정비|마련)(?:\s*사업)?$")
# 목록에서 보여줄 분야 순서
CATEGORIES = [("주거", "🏠 주거"), ("금융", "💰 금융·복지·문화"), ("복지", "💰 금융·복지·문화"),
              ("일자리", "💼 일자리"), ("교육", "📚 교육")]
# 싸피 지원금이나 교육과 겹칠 수 있는 말. '디딤돌 대출'은 관계없으므로 카드만 찾는다.
OVERLAP = re.compile(
    r"구직\s*활동\s*(?:비|지원금)|구직촉진\s*수당|국민취업지원|훈련\s*(?:장려금|수당)|참여\s*수당|청년수당"
    r"|직업\s*훈련|도전지원|디딤돌\s*카드|부트캠프|K-?디지털")


class PolicyError(Exception):
    """사용자에게 보여줘도 되는 오류"""


# ---------- 내 조건 ----------
def load_profile():
    raw = os.environ.get("MY_PROFILE", "").strip()
    if not raw:
        raise PolicyError("MY_PROFILE Secret이 없음")
    try:
        profile = json.loads(raw)
        return {
            "birth_year": int(profile["birth_year"]),
            "district": DISTRICT[profile["district"]],
            "job": JOB[profile["job_status"]],
            "job_name": profile["job_status"],
            "education": EDUCATION[profile["education"]],
            "education_name": profile["education"],
            "major": MAJOR[profile["major"]],
            "married": bool(profile["married"]),
            "income": int(profile["annual_income_manwon"]),
            "training": bool(profile.get("training")),
        }
    except json.JSONDecodeError:
        raise PolicyError("MY_PROFILE 형식이 잘못됨 (따옴표나 쉼표 확인)") from None
    except (KeyError, TypeError, ValueError):
        # 내 조건이 공개 로그에 남지 않도록 어떤 값인지는 쓰지 않는다.
        raise PolicyError("MY_PROFILE에 빠졌거나 잘못된 항목이 있음") from None


# ---------- 수집 ----------
def fetch_page(key, page):
    params = {"apiKeyNm": key, "pageNum": page, "pageSize": PAGE_SIZE, "rtnType": "json"}
    for attempt in range(3):
        try:
            res = requests.get(API_URL, params=params, timeout=TIMEOUT)
            res.raise_for_status()
            result = res.json()["result"]
            return result["youthPolicyList"] or [], int(result["pagging"]["totCount"])
        except (requests.RequestException, ValueError, KeyError, TypeError) as e:
            if attempt == 2:
                # 오류 내용에 인증키가 든 주소가 있을 수 있어 종류만 남긴다.
                raise PolicyError(f"API 응답 오류 ({type(e).__name__})") from None
            time.sleep(RETRY_WAIT * (attempt + 1))


def fetch_policies():
    """전체 정책을 {정책번호: 정책}으로 돌려준다."""
    key = os.environ.get("YOUTH_API_KEY", "").strip()
    if not key:
        raise PolicyError("YOUTH_API_KEY Secret이 없음")
    policies, page, total = {}, 1, 1
    while (page - 1) * PAGE_SIZE < total:
        items, total = fetch_page(key, page)
        policies.update({p["plcyNo"]: p for p in items})
        page += 1
    # 일부만 받은 채로 비교하면 새 정책을 놓칠 수 있어 실패로 본다.
    if len(policies) < total * 0.95:
        raise PolicyError(f"정책을 일부만 받음 ({len(policies)}/{total})")
    return policies


# ---------- 조건 비교 ----------
def codes(policy, field):
    return {c.strip() for c in str(policy.get(field) or "").split(",") if c.strip()}


def number(value):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def parse_periods(policy):
    """'20260101 ~ 20260131' 모양의 신청기간을 모두 찾는다. 회차가 여러 개일 수 있다."""
    periods = []
    for begin, end in re.findall(r"(\d{8})\s*~\s*(\d{8})", str(policy.get("aplyYmd") or "")):
        try:
            periods.append((datetime.strptime(begin, "%Y%m%d").date(),
                            datetime.strptime(end, "%Y%m%d").date()))
        except ValueError:
            continue
    return sorted(periods)


def current_period(policy, today):
    """아직 끝나지 않은 신청기간 중 가장 빠른 것"""
    return next((p for p in parse_periods(policy) if p[1] >= today), None)


def is_open(policy, today):
    kind = policy.get("aplyPrdSeCd")
    if kind == "0057003":  # 마감
        return False
    if parse_periods(policy):
        return current_period(policy, today) is not None
    business_end = re.sub(r"\D", "", str(policy.get("bizPrdEndYmd") or ""))
    return not (len(business_end) == 8 and business_end < today.strftime("%Y%m%d"))


def matches(policy, me, today):
    """내가 신청할 수 있어 보이면 True"""
    if not is_open(policy, today):
        return False

    # 지역: 내 구가 들어 있어야 한다. 전국·부산 전체 정책에는 내 구도 들어 있다.
    if me["district"] not in codes(policy, "zipCd"):
        return False
    if OTHER_REGIONS.search(clean(policy.get("sprvsnInstCdNm"))):
        return False

    # 나이: 생일을 모르므로 만 나이 두 가지 중 하나만 맞아도 통과시킨다.
    if policy.get("sprtTrgtAgeLmtYn") != "Y":
        age = today.year - me["birth_year"]
        low, high = number(policy.get("sprtTrgtMinAge")), number(policy.get("sprtTrgtMaxAge"))
        if low > age or (high and high < age - 1):
            return False

    mine = {
        "jobCd": me["job"], "schoolCd": me["education"], "plcyMajorCd": me["major"],
        "mrgSttsCd": MARRIED if me["married"] else SINGLE, "sbizCd": None,
    }
    for field, my_code in mine.items():
        allowed = codes(policy, field)
        if allowed and not allowed & (ANY_CODES | ETC_CODES | {my_code}):
            return False

    if policy.get("earnCndSeCd") == "0043002":
        limit = number(policy.get("earnMaxAmt"))
        if limit and me["income"] > limit:
            return False

    # 위원회, 행사, 청년공간 운영처럼 신청해서 받는 혜택이 아닌 분야는 뺀다.
    if str(policy.get("lclsfNm") or "").startswith("참여"):
        return False
    title = clean(policy.get("plcyNm"))
    can_apply = clean(policy.get("plcyAplyMthdCn")) or clean(policy.get("aplyUrlAddr"))
    if ADMIN_TITLE.search(title) and not can_apply:
        return False
    return not TITLE_EXCLUDE.search(title)


def may_overlap(policy, me):
    """싸피와 동시에 받을 수 없을지도 모르는 정책이면 True"""
    text = f"{policy.get('plcyNm') or ''} {policy.get('plcySprtCn') or ''}"
    return me["training"] and bool(OVERLAP.search(text))


def conditions(policy):
    """공고에서 따로 확인할 조건. 흔해서 경고가 아니라 참고로만 보여준다."""
    notes = []
    if policy.get("earnCndSeCd") in ("0043002", "0043003"):
        notes.append("소득")
    if any(codes(policy, f) & ETC_CODES for f in ("jobCd", "schoolCd", "plcyMajorCd", "sbizCd")):
        notes.append("추가 자격")
    return notes


def is_useful(policy, me):
    """AI 대신 쓰는 예비 판단. 제목의 키워드로 혜택인지 정한다."""
    title = clean(policy.get("plcyNm"))
    if not WANTED.search(title) or UNWANTED.search(title) or may_overlap(policy, me):
        return False
    return me["job"] == JOB["재직"] or not WORKERS_ONLY.search(title)


# ---------- 알림 문장 ----------
def clean(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def period_text(policy, today):
    period = current_period(policy, today)
    if not period:
        return "상시" if policy.get("aplyPrdSeCd") == "0057002" else "신청기간 확인 필요"
    begin, end = period
    if begin > today:
        return f"{begin:%Y.%m.%d}부터 ~ {end:%Y.%m.%d}"
    return f"~ {end:%Y.%m.%d} (D-{(end - today).days})"


def describe(policy, me, today, icon, reason=""):
    lines = [f"{icon} **{clean(policy['plcyNm'])[:100]}**",
             f"신청: {period_text(policy, today)} | {clean(policy.get('sprvsnInstCdNm'))[:40]}",
             f"👉 {reason}" if reason else clean(policy.get("plcySprtCn"))[:150]]
    if conditions(policy):
        lines.append(f"확인할 조건: {', '.join(conditions(policy))}")
    if may_overlap(policy, me):
        lines.append("⚠️ 싸피와 중복 가능한지 확인")
    return "\n".join(line for line in lines + [f"<{DETAIL_URL}{policy['plcyNo']}>"] if line)


def describe_short(policy, me, today, reason=""):
    mark = " ⚠️" if may_overlap(policy, me) else ""
    place = "[부산] " if is_busan_only(policy) else ""
    line = (f"- {place}[{clean(policy['plcyNm'])[:60].replace('[', '(').replace(']', ')')}]"
            f"(<{DETAIL_URL}{policy['plcyNo']}>) {period_text(policy, today)}{mark}")
    return f"{line}\n  👉 {reason}" if reason else line


def is_busan_only(policy):
    """부산 시군구 코드(26으로 시작)만 적힌 정책"""
    region = codes(policy, "zipCd")
    return bool(region) and all(c.startswith("26") for c in region)


def sort_key(policy, today):
    """부산 전용 정책을 먼저, 그다음 마감이 빠른 순서"""
    period = current_period(policy, today)
    return not is_busan_only(policy), period[1] if period else date.max


def category(policy):
    name = str(policy.get("lclsfNm") or "")
    return next((label for word, label in CATEGORIES if name.startswith(word)), "📌 기타")


def group_lines(policies, me, today, reasons):
    """분야별로 제목을 붙인 목록"""
    lines = []
    for label in dict.fromkeys([label for _, label in CATEGORIES] + ["📌 기타"]):
        group = [p for p in policies if category(p) == label]
        if group:
            lines.append(f"**{label} {len(group)}건**")
            lines += [describe_short(p, me, today, reasons.get(p["plcyNo"], "")) for p in group]
    return lines


# ---------- 새 정책 찾기 ----------
def fingerprint(policy):
    """신청기간이 바뀌었는지 알아보기 위한 짧은 값"""
    text = f"{policy.get('aplyPrdSeCd')}|{clean(policy.get('aplyYmd'))}"
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def check_policies(seen, today, show_all=False, max_items=100):
    """알릴 문장 목록을 돌려주고 seen을 갱신한다."""
    me = load_profile()
    policies = fetch_policies()
    print(f"온통청년 정책 {len(policies)}건 확인", flush=True)

    before = seen.get("policies")
    # 공개 저장소에서 내 조건을 짐작할 수 없도록, 해당 여부와 관계없이 전부 기록한다.
    seen["policies"] = {no: fingerprint(p) for no, p in sorted(policies.items())}

    mine = sorted((p for p in policies.values() if matches(p, me, today)),
                  key=lambda p: sort_key(p, today))
    full_list = before is None or show_all
    if not full_list:
        mine = [p for p in mine if before.get(p["plcyNo"]) != fingerprint(p)]

    # AI가 내용을 읽고 고른다. 판단하지 못한 정책만 제목 키워드로 정한다.
    verdicts, ai_error = ai_judge.judge(mine, me) if mine else ({}, None)
    useful = [p for p in mine if (verdicts[p["plcyNo"]][0] if p["plcyNo"] in verdicts
                                  else is_useful(p, me))]
    reasons = {no: clean(reason) for no, (_, reason) in verdicts.items()}
    others = len(mine) - len(useful)

    if full_list:
        lines = [f"📋 **살펴볼 만한 혜택 {len(useful)}건**\n실제 자격은 공고에서 확인하세요."]
        lines += group_lines(useful[:max_items], me, today, reasons)
    else:
        lines = [describe(p, me, today, "🔔 신청기간 변경:" if p["plcyNo"] in before else "🆕",
                          reasons.get(p["plcyNo"], ""))
                 for p in useful[:max_items]]
    if len(useful) > max_items:
        lines.append(f"…외 {len(useful) - max_items}건")
    # 조용히 버리지 않고 몇 건을 뺐는지 알린다. 새 혜택이 있을 때만 덧붙인다.
    if others and lines:
        lines.append(f"대출·임대주택·교육·인턴처럼 해당하지 않는 {others}건은 뺐어요.")
    if ai_error:
        lines.append(f"ℹ️ AI 판단을 못 한 정책은 제목으로 골랐어요. ({ai_error})")
    return lines

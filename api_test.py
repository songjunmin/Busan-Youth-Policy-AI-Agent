"""온통청년 청년정책 API가 열리는지, 데이터가 어떤 모양인지 확인한다."""
import os
import sys
import time
from collections import Counter

import requests

URL = "https://www.youthcenter.go.kr/go/ythip/getPlcy"
CODE_FIELDS = ["aplyPrdSeCd", "jobCd", "schoolCd", "plcyMajorCd", "mrgSttsCd",
               "sbizCd", "earnCndSeCd", "sprtTrgtAgeLmtYn", "lclsfNm"]


def main():
    key = os.environ.get("YOUTH_API_KEY", "").strip()
    if not key:
        print("실패: YOUTH_API_KEY Secret이 없습니다.")
        return 1

    params = {"apiKeyNm": key, "pageNum": 1, "pageSize": 1000, "rtnType": "json"}
    start = time.time()
    try:
        res = requests.get(URL, params=params, timeout=(10, 90))
    except requests.RequestException as e:
        # 오류 내용에 인증키가 든 주소가 있을 수 있어 종류만 출력한다.
        print(f"실패: 접속 오류 ({type(e).__name__})")
        return 1
    print(f"응답 코드 {res.status_code}, {time.time() - start:.1f}초, {len(res.content):,}바이트")

    try:
        data = res.json()
    except ValueError:
        print("실패: JSON이 아닙니다.", res.headers.get("Content-Type"))
        return 1
    result = data.get("result") or {}
    policies = result.get("youthPolicyList") or []
    print("결과:", data.get("resultCode"), data.get("resultMessage"))
    print("페이지 정보:", result.get("pagging"))
    print("받은 정책 수:", len(policies))
    if not policies:
        print("실패: 정책 목록이 비어 있습니다. 항목:", list(data), list(result))
        return 1

    print("\n[항목 이름]\n" + ", ".join(policies[0]))
    print("\n[코드별 개수]")
    for field in CODE_FIELDS:
        print(f"{field}: {Counter(str(p.get(field)) for p in policies).most_common(12)}")

    # 부산 시군구 코드는 26으로 시작한다. 전국 정책은 빼고 부산만 적힌 것을 고른다.
    busan = [p for p in policies if (codes := str(p.get("zipCd") or "").split(","))
             and all(c.strip().startswith("26") for c in codes)]
    print(f"\n[부산 전용 정책] {len(busan)}건 중 2건")
    for p in busan[:2]:
        print("-" * 40)
        for name, value in p.items():
            text = " ".join(str(value or "").split())
            if text:
                print(f"{name}: {text[:120]}")
    print("\n성공")
    return 0


if __name__ == "__main__":
    sys.exit(main())

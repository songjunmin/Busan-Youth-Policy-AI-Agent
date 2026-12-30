"""조건 필터 테스트. 실행: python -m unittest"""
import json
import os
import unittest
from datetime import date
from unittest.mock import patch

import ai_judge
import main
import policy_api as api

TODAY = date(2026, 12, 30)
# 테스트용 가짜 조건
PROFILE = {"birth_year": 2000, "district": "해운대구", "education": "대학 졸업", "major": "공학",
           "job_status": "미취업", "training": "SSAFY", "married": False, "annual_income_manwon": 0}


def policy(**changes):
    base = {
        "plcyNo": "1", "plcyNm": "청년 월세 지원", "lclsfNm": "주거", "aplyPrdSeCd": "0057001",
        "aplyYmd": "20261201 ~ 20270131", "zipCd": "26350,26440", "sprtTrgtAgeLmtYn": "N",
        "sprtTrgtMinAge": "18", "sprtTrgtMaxAge": "39", "jobCd": "0013010",
        "schoolCd": "0049010", "plcyMajorCd": "0011009", "mrgSttsCd": "0055003",
        "sbizCd": "0014010", "earnCndSeCd": "0043001", "sprvsnInstCdNm": "부산광역시", "aplyUrlAddr": "https://example.com",
    }
    return {**base, **changes}


class FilterTest(unittest.TestCase):
    def setUp(self):
        patch.dict(os.environ, {"MY_PROFILE": json.dumps(PROFILE), "YOUTH_API_KEY": "k"}).start()
        self.addCleanup(patch.stopall)
        self.me = api.load_profile()
        # 테스트에서는 실제 Claude를 부르지 않고 키워드 방식으로 판단하게 한다.
        self.ai = patch.object(ai_judge, "judge", return_value=({}, None)).start()

    def check(self, expected, **changes):
        self.assertEqual(api.matches(policy(**changes), self.me, TODAY), expected, changes)

    def test_period(self):
        self.check(True)
        self.check(False, aplyYmd="20260101 ~ 20261229")
        self.check(True, aplyYmd="20260101 ~ 20260131\\N20270201 ~ 20270210")
        self.check(False, aplyPrdSeCd="0057003")
        self.check(True, aplyPrdSeCd="0057002", aplyYmd="")
        self.check(False, aplyPrdSeCd="0057002", aplyYmd="", bizPrdEndYmd="20251231")

    def test_region(self):
        self.check(False, zipCd="26440")
        self.check(False, sprvsnInstCdNm="경상남도")
        self.check(False, sprvsnInstCdNm="서울특별시 마포구")
        self.check(False, sprvsnInstCdNm="전북특별자치도")
        self.check(True, sprvsnInstCdNm="국토교통부")
        self.check(True, sprvsnInstCdNm="서울대학교병원")

    def test_administrative_task(self):
        self.check(False, plcyNm="공공기관 채용비위 근절 추진", aplyUrlAddr="")
        self.check(True, plcyNm="햇살론유스 운영", aplyUrlAddr="", plcyAplyMthdCn="앱에서 신청")
        self.check(True, plcyNm="K-패스", aplyUrlAddr="")

    def test_busan_first(self):
        busan, nation = policy(zipCd="26350,26440"), policy(zipCd="11110,26350")
        self.assertLess(api.sort_key(busan, TODAY), api.sort_key(nation, TODAY))

    def test_age(self):
        self.check(False, sprtTrgtMaxAge="24")
        self.check(True, sprtTrgtMaxAge="25")
        self.check(False, sprtTrgtMinAge="27")
        self.check(True, sprtTrgtAgeLmtYn="Y", sprtTrgtMinAge="0", sprtTrgtMaxAge="0")

    def test_codes(self):
        self.check(False, jobCd="0013001")
        self.check(True, jobCd="0013001,0013003")
        self.check(False, schoolCd="0049005,0049006")
        self.check(False, mrgSttsCd="0055001")
        self.check(False, sbizCd="0014005")
        self.check(True, sbizCd="0014009")
        self.check(False, plcyNm="신혼부부 전세자금")
        self.check(False, plcyNm="대학생 천원의 아침밥 지원 확대")
        self.check(False, plcyNm="신생아 특례 구입·전세대출")
        self.check(True, plcyNm="부산 청년 맞춤형 임대주택(매입임대)")
        self.check(True, plcyNm="모두의 AI 경진대회")
        self.check(False, lclsfNm="참여･기반")

    def test_overlap_is_marked_not_removed(self):
        item = policy(plcySprtCn="구직활동비 월 30만원")
        self.assertTrue(api.matches(item, self.me, TODAY))
        self.assertTrue(api.may_overlap(item, self.me))
        self.assertIn("⚠️", api.describe(item, self.me, TODAY, "🆕"))

    def test_common_conditions_are_not_warnings(self):
        item = policy(plcyNm="청년 주택드림 디딤돌 대출", earnCndSeCd="0043003", sbizCd="0014009")
        self.assertFalse(api.may_overlap(item, self.me))
        self.assertNotIn("⚠️", api.describe_short(item, self.me, TODAY))
        self.assertIn("확인할 조건: 소득, 추가 자격", api.describe(item, self.me, TODAY, "🆕"))

    def test_new_and_changed(self):
        first = {str(i): policy(plcyNo=str(i)) for i in range(3)}
        seen = {}
        with patch.object(api, "fetch_policies", return_value=first):
            self.assertIn("3건", api.check_policies(seen, TODAY)[0])
            self.assertEqual(api.check_policies(seen, TODAY), [])
            self.assertEqual(len(api.check_policies(seen, TODAY, show_all=True)), 5)
        second = {**first, "1": policy(plcyNo="1", aplyYmd="20270201 ~ 20270228"),
                  "9": policy(plcyNo="9"), "8": policy(plcyNo="8", zipCd="26440")}
        with patch.object(api, "fetch_policies", return_value=second):
            news = "\n".join(api.check_policies(seen, TODAY))
        self.assertEqual((news.count("🆕"), news.count("🔔")), (1, 1))
        self.assertIn("8", seen["policies"])  # 해당 없는 정책도 기록한다

    def test_only_useful_benefits(self):
        for title, expected in {
            "청년월세 지원": True, "청년문화패스": True, "청년미래적금": True, "K-패스": True,
            "청년 국가기술자격 응시료 지원 사업": True, "부산 면접정장 대여서비스(드림옷장)": True,
            "주거안정월세대출": False, "바이오전문인력양성": False, "청년도전지원사업": False,
            "부산 청년 중개보수 및 이사비 지원": False, "공공기관 청년인턴 운영": False,
        }.items():
            self.assertEqual(api.is_useful(policy(plcyNm=title), self.me), expected, title)
        worker = {**self.me, "job": api.JOB["재직"]}
        self.assertTrue(api.is_useful(policy(plcyNm="부산 청년 중개보수 및 이사비 지원"), worker))

    def test_ai_verdict_comes_first(self):
        movie = policy(plcyNo="1", plcyNm="청년 문화생활 프로젝트")
        rent = policy(plcyNo="2", plcyNm="청년 월세 지원")
        self.ai.return_value = ({"1": (True, "영화 관람권 2장"), "2": (False, "신혼부부용")}, None)
        with patch.object(api, "fetch_policies", return_value={"1": movie, "2": rent}):
            text = "\n".join(api.check_policies({"policies": {}}, TODAY))
        self.assertIn("👉 영화 관람권 2장", text)
        self.assertNotIn("청년 월세 지원", text)

    def test_ai_failure_falls_back_to_title(self):
        self.ai.return_value = ({}, "Claude 사용 한도에 도달함")
        with patch.object(api, "fetch_policies", return_value={"1": policy(plcyNm="청년 월세 지원")}):
            text = "\n".join(api.check_policies({"policies": {}}, TODAY))
        self.assertIn("청년 월세 지원", text)
        self.assertIn("Claude 사용 한도에 도달함", text)

    def test_incomplete_download_fails(self):
        with patch.object(api, "fetch_page", return_value=([policy()], 100)):
            with self.assertRaises(api.PolicyError):
                api.fetch_policies()

    def test_bad_profile_hides_value(self):
        with patch.dict(os.environ, {"MY_PROFILE": json.dumps({**PROFILE, "district": "비밀구"})}):
            with self.assertRaises(api.PolicyError) as caught:
                api.load_profile()
        self.assertNotIn("비밀구", str(caught.exception))

    def test_site_title(self):
        self.assertTrue(main.is_relevant("강서구 청년 모집", "강서구"))
        self.assertFalse(main.is_relevant("서구 청년 모집", "강서구"))
        self.assertFalse(main.is_relevant("남구청년창조발전소 드로잉", "강서구"))
        self.assertTrue(main.is_relevant("2027년 머물자리론 안내", "강서구"))


if __name__ == "__main__":
    unittest.main()

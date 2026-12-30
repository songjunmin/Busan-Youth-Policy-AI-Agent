"""AI 판단 테스트. 실제 Claude는 부르지 않는다."""
import os
import subprocess
import unittest
from unittest.mock import patch

import ai_judge

ME = {"birth_year": 2000, "district": "26350", "job_name": "미취업", "education_name": "대학 졸업",
      "married": False, "training": True, "income": 1234}


def reply(result, error=False, code=0):
    import json
    return subprocess.CompletedProcess([], code, json.dumps({"result": result, "is_error": error}), "")


class JudgeTest(unittest.TestCase):
    def setUp(self):
        patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "t", "DISCORD_WEBHOOK": "비밀"}).start()
        self.run_claude = patch.object(ai_judge.subprocess, "run").start()
        self.addCleanup(patch.stopall)

    def test_reads_answer(self):
        self.run_claude.return_value = reply(
            '```json\n[{"id": 1, "useful": true, "reason": "관람권 2장"}, {"id": 2, "useful": false, "reason": "대출"}]\n```')
        verdicts, error = ai_judge.judge([{"plcyNo": "a"}, {"plcyNo": "b"}], ME)
        self.assertEqual((verdicts, error), ({"a": (True, "관람권 2장"), "b": (False, "대출")}, None))

    def test_ignores_malformed_rows(self):
        rows = '[{"id": 9, "useful": true}, {"id": 1, "useful": "yes"}, 3, {"id": true, "useful": true}]'
        self.assertEqual(ai_judge.parse_answer(rows, 2), {})

    def test_errors_are_explained(self):
        for answer, message in [(reply("You've hit your limit", True, 1), "한도"),
                                (reply("Invalid authentication", True, 1), "토큰"),
                                (reply("모르겠어요"), "읽지 못함")]:
            self.run_claude.return_value = answer
            self.assertIn(message, ai_judge.judge([{"plcyNo": "a"}], ME)[1])

    def test_keeps_earlier_batches_on_error(self):
        good = "[" + ",".join(f'{{"id": {i}, "useful": true}}' for i in range(1, 16)) + "]"
        self.run_claude.side_effect = [reply(good), reply("limit", True, 1)]
        verdicts, error = ai_judge.judge([{"plcyNo": str(i)} for i in range(20)], ME)
        self.assertEqual(len(verdicts), 15)
        self.assertTrue(error)

    def test_does_not_share_private_values(self):
        self.run_claude.return_value = reply("[]")
        ai_judge.judge([{"plcyNo": "a", "plcyNm": "정책"}], ME)
        call = self.run_claude.call_args
        for secret in ("2000", "26350", "1234"):
            self.assertNotIn(secret, call.kwargs["input"])
        self.assertNotIn("DISCORD_WEBHOOK", call.kwargs["env"])


if __name__ == "__main__":
    unittest.main()

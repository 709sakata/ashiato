"""
usecase/segment_evidence.py の純粋関数（LLM不要）のユニットテスト
"""
import os
import tempfile

import pytest

from ashiato.usecase.segment_evidence import (
    build_full_transcript,
    build_transcript_per_child,
    get_children,
    load_meta_txt,
    validate_evidence,
)


# ---------------------------------------------------------------------------
# get_children
# ---------------------------------------------------------------------------

class TestGetChildren:
    def test_excludes_supporter(self):
        rows = [
            {"speaker": "山田", "text": "今日は虫採りだよ"},
            {"speaker": "太郎", "text": "やった！"},
            {"speaker": "花子", "text": "たのしい"},
        ]
        assert get_children(rows, "山田") == ["太郎", "花子"]

    def test_excludes_special_speakers(self):
        rows = [
            {"speaker": "山田", "text": "説明します"},
            {"speaker": "全員", "text": "はーい"},
            {"speaker": "不明", "text": "..."},
            {"speaker": "[不明]", "text": "（聞き取り不明）"},
            {"speaker": "", "text": ""},
            {"speaker": "太郎", "text": "面白い"},
        ]
        result = get_children(rows, "山田")
        assert result == ["太郎"]

    def test_returns_sorted(self):
        rows = [
            {"speaker": "山田", "text": ""},
            {"speaker": "花子", "text": ""},
            {"speaker": "太郎", "text": ""},
        ]
        result = get_children(rows, "山田")
        assert result == sorted(result)

    def test_empty_rows(self):
        assert get_children([], "山田") == []


# ---------------------------------------------------------------------------
# build_transcript_per_child
# ---------------------------------------------------------------------------

class TestBuildTranscriptPerChild:
    def _rows(self):
        return [
            {"speaker": "山田", "text": "カブトムシを探してみよう"},
            {"speaker": "太郎", "text": "どこにいるの？"},
            {"speaker": "山田", "text": "クヌギの木の近くかな"},
            {"speaker": "太郎", "text": "あ、いた！"},
            {"speaker": "花子", "text": "私も見せて"},
        ]

    def test_includes_child_utterances(self):
        result = build_transcript_per_child(self._rows(), "太郎", "山田")
        assert "太郎: どこにいるの？" in result
        assert "太郎: あ、いた！" in result

    def test_includes_all_supporter_lines(self):
        result = build_transcript_per_child(self._rows(), "太郎", "山田")
        assert "支援者: カブトムシを探してみよう" in result
        assert "支援者: クヌギの木の近くかな" in result

    def test_excludes_other_child(self):
        result = build_transcript_per_child(self._rows(), "太郎", "山田")
        assert "花子" not in result

    def test_no_child_utterances_still_includes_supporter(self):
        """児童の発言がなくても支援者の発言は含まれる（支援者音声のみ録音ケース対応）"""
        rows = [{"speaker": "山田", "text": "説明します"}]
        result = build_transcript_per_child(rows, "太郎", "山田")
        assert "支援者: 説明します" in result

    def test_no_supporter_arg_excludes_other_speakers(self):
        """supporter引数なしの場合、支援者も他の児童も含まれない"""
        result = build_transcript_per_child(self._rows(), "太郎")
        assert "太郎: どこにいるの？" in result
        assert "支援者" not in result
        assert "花子" not in result


# ---------------------------------------------------------------------------
# build_full_transcript
# ---------------------------------------------------------------------------

class TestBuildFullTranscript:
    def test_includes_normal_utterances(self):
        rows = [
            {"start": "00:01", "speaker": "山田", "text": "始めます"},
            {"start": "00:02", "speaker": "太郎", "text": "はい"},
        ]
        result = build_full_transcript(rows)
        assert "[00:01] 山田: 始めます" in result
        assert "[00:02] 太郎: はい" in result

    def test_excludes_unclear_utterances(self):
        rows = [
            {"start": "00:01", "speaker": "山田", "text": "[聞き取り不明]"},
            {"start": "00:02", "speaker": "太郎", "text": "面白い"},
        ]
        result = build_full_transcript(rows)
        assert "聞き取り不明" not in result
        assert "面白い" in result

    def test_excludes_empty_text(self):
        rows = [
            {"start": "00:01", "speaker": "山田", "text": ""},
            {"start": "00:02", "speaker": "太郎", "text": "やった"},
        ]
        result = build_full_transcript(rows)
        assert "山田" not in result


# ---------------------------------------------------------------------------
# load_meta_txt
# ---------------------------------------------------------------------------

class TestLoadMetaTxt:
    def test_reads_all_fields(self):
        content = (
            "活動日: 2026年10月18日\n"
            "場所: 太子遊び冒険の森ASOBO\n"
            "活動内容: 虫採り・火起こし\n"
            "学校種別: 小学校\n"
        )
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", encoding="utf-8", delete=False) as f:
            f.write(content)
            path = f.name

        try:
            result = load_meta_txt(path)
            assert result["date"] == "2026年10月18日"
            assert result["location"] == "太子遊び冒険の森ASOBO"
            assert result["activity"] == "虫採り・火起こし"
            assert result["school_type"] == "小学校"
        finally:
            os.unlink(path)

    def test_missing_fields_not_in_result(self):
        content = "活動日: 2026年10月18日\n"
        with tempfile.NamedTemporaryFile(mode="w", suffix=".txt", encoding="utf-8", delete=False) as f:
            f.write(content)
            path = f.name

        try:
            result = load_meta_txt(path)
            assert "date" in result
            assert "location" not in result
        finally:
            os.unlink(path)


# ---------------------------------------------------------------------------
# validate_evidence
# ---------------------------------------------------------------------------

class TestValidateEvidence:
    def _rows(self):
        return [
            {"speaker": "山田", "text": "カブトムシを探してみよう"},
            {"speaker": "太郎", "text": "どこにいるの？"},
            {"speaker": "山田", "text": "クヌギの木の近くかな"},
            {"speaker": "太郎", "text": "あ、いた！"},
            {"speaker": "山田", "text": "火起こし、できたね！"},
        ]

    def test_no_warnings_when_all_utterances_exist(self):
        evidence = {
            "知識・技能": [],
            "思考・判断・表現": ["どこにいるの？"],
            "主体的に学習に取り組む態度": [],
        }
        warnings = validate_evidence("太郎", evidence, self._rows(), "山田")
        assert warnings == []

    def test_warning_when_utterance_not_in_csv(self):
        """CSVに存在しない発言（例示文の混入など）は警告を出す"""
        evidence = {
            "知識・技能": [],
            "思考・判断・表現": ["なんでこっちの葉っぱだけ虫に食われてるんだろう"],
            "主体的に学習に取り組む態度": [],
        }
        warnings = validate_evidence("太郎", evidence, self._rows(), "山田")
        assert len(warnings) == 1
        assert "CSVに存在しない発言" in warnings[0]
        assert "なんでこっちの葉っぱだけ" in warnings[0]

    def test_supporter_observation_prefix_stripped_for_matching(self):
        """（支援者の観察）プレフィックス付きはプレフィックスを除いてCSV照合する"""
        evidence = {
            "知識・技能": ["（支援者の観察）火起こし、できたね！"],
            "思考・判断・表現": [],
            "主体的に学習に取り組む態度": [],
        }
        warnings = validate_evidence("太郎", evidence, self._rows(), "山田")
        assert warnings == []

    def test_supporter_utterances_included_in_actual_texts(self):
        """支援者の発言もCSV照合対象に含まれる"""
        evidence = {
            "知識・技能": ["クヌギの木の近くかな"],
            "思考・判断・表現": [],
            "主体的に学習に取り組む態度": [],
        }
        # 支援者発言を根拠として使う場合（（支援者の観察）なし）は警告なし
        warnings = validate_evidence("太郎", evidence, self._rows(), "山田")
        assert warnings == []

    def test_multiple_warnings_for_multiple_missing_utterances(self):
        """複数の存在しない発言はそれぞれ警告を出す"""
        evidence = {
            "知識・技能": ["架空の発言1"],
            "思考・判断・表現": ["架空の発言2"],
            "主体的に学習に取り組む態度": [],
        }
        warnings = validate_evidence("太郎", evidence, self._rows(), "山田")
        assert len(warnings) == 2

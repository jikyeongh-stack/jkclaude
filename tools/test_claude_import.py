#!/usr/bin/env python3
"""claude_import.py 테스트. 표준 unittest 만 사용합니다.

    python3 tools/test_claude_import.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import claude_import as ci  # noqa: E402


PROJECTS = [
    {
        "uuid": "proj-1",
        "name": "구로조은",
        "description": "구로 지역 장애인 지원 사업",
        "prompt_template": "항상 한국어로 답하고 공문 형식을 지켜라.",
        "created_at": "2026-07-01T09:00:00.000000Z",
        "docs": [
            {
                "uuid": "doc-1",
                "filename": "사업계획서.docx",
                "content": "2026년 사업 목표는 ...",
                "created_at": "2026-07-01T09:05:00.000000Z",
            },
            {
                "uuid": "doc-2",
                "filename": "사업계획서.docx",  # 같은 이름 — 충돌 처리 확인용
                "content": "개정판 내용",
                "created_at": "2026-07-02T09:05:00.000000Z",
            },
        ],
    }
]

CONVERSATIONS = [
    {
        "uuid": "conv-1",
        "name": "구로조은 과거 프로젝트 지침 정리",
        "project_uuid": "proj-1",
        "created_at": "2026-08-05T01:00:00.000000Z",
        "updated_at": "2026-08-05T02:00:00.000000Z",
        "chat_messages": [
            {
                "uuid": "m-2",  # 일부러 시간 역순 — 정렬 확인용
                "sender": "assistant",
                "created_at": "2026-08-05T01:01:00.000000Z",
                "text": "",
                "content": [
                    {"type": "thinking", "thinking": "사용자 의도를 파악한다"},
                    {"type": "text", "text": "지침을 정리해 드리겠습니다."},
                ],
            },
            {
                "uuid": "m-1",
                "sender": "human",
                "created_at": "2026-08-05T01:00:00.000000Z",
                "text": "지침 정리해줘",
                "content": [{"type": "text", "text": "지침 정리해줘"}],
                "attachments": [
                    {
                        "file_name": "이전지침.pdf",
                        "file_size": 20480,
                        "extracted_content": "1조. 목적 ...",
                    },
                    {"file_name": "표.xlsx", "file_size": 4096},
                ],
                "files": [{"file_name": "사진.png"}],
            },
        ],
    },
    {
        "uuid": "conv-2",
        "name": "홍지경 프로필 색상 수정",  # 프로젝트 없음
        "created_at": "2026-08-01T05:00:00.000000Z",
        "updated_at": "2026-08-01T05:30:00.000000Z",
        "chat_messages": [
            {
                "uuid": "m-3",
                "sender": "human",
                "created_at": "2026-08-01T05:00:00.000000Z",
                "text": "색상 바꿔줘",
            },
            {
                "uuid": "m-4",
                "sender": "assistant",
                "created_at": "2026-08-01T05:01:00.000000Z",
                "content": [
                    {"type": "tool_use", "name": "Edit", "input": {"path": "a.css"}},
                    {"type": "tool_result", "content": "ok"},
                    {"type": "brand_new_type", "mystery": 42},
                ],
                "text": "수정했습니다.",  # content 에 텍스트 블록 없음 → fallback 확인
            },
        ],
    },
    {
        "uuid": "conv-3",
        "name": "",  # 제목 없음
        "chat_messages": [],
    },
]


def build_zip(path: Path) -> None:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("data/conversations.json", json.dumps(CONVERSATIONS, ensure_ascii=False))
        zf.writestr("data/projects.json", json.dumps(PROJECTS, ensure_ascii=False))
        zf.writestr("data/users.json", json.dumps([{"uuid": "u-1"}]))


class ConvertFromZip(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        cls.zip_path = root / "export.zip"
        build_zip(cls.zip_path)
        cls.out = root / "vault"
        cls.stats = ci.convert(cls.zip_path, cls.out)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_stats(self):
        self.assertEqual(self.stats["conversations"], 3)
        self.assertEqual(self.stats["projects"], 1)
        self.assertEqual(self.stats["docs"], 2)
        self.assertEqual(self.stats["messages"], 4)

    def test_index_lists_every_conversation(self):
        index = (self.out / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("구로조은 과거 프로젝트 지침 정리", index)
        self.assertIn("홍지경 프로필 색상 수정", index)
        self.assertIn("(제목 없음)", index)
        # 프로젝트 링크
        self.assertIn("projects/구로조은/README.md", index)

    def test_index_rows_ordered_by_created_desc(self):
        index = (self.out / "INDEX.md").read_text(encoding="utf-8")
        rows = [
            ln
            for ln in index.splitlines()
            if ln.startswith("|") and ("](" in ln)
        ]
        self.assertEqual(len(rows), 3)
        self.assertIn("구로조은", rows[0])  # created 2026-08-05
        self.assertIn("홍지경", rows[1])  # created 2026-08-01
        self.assertIn("(제목 없음)", rows[2])  # 타임스탬프 없음 → 맨 아래
        self.assertIn("| 날짜 | 제목 | 메시지 |", index)

    def test_index_explains_updated_at_is_unreliable(self):
        index = (self.out / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("updated_at", index)

    def test_sorting_ignores_updated_at(self):
        """updated_at 이 전부 같아도 created_at 순서가 유지되어야 합니다."""
        convs = [
            {
                "uuid": "old",
                "name": "예전 대화",
                "created_at": "2026-04-03T00:00:00Z",
                "updated_at": "2026-08-08T11:32:00Z",
                "chat_messages": [],
            },
            {
                "uuid": "new",
                "name": "최근 대화",
                "created_at": "2026-08-05T00:00:00Z",
                "updated_at": "2026-08-08T11:32:00Z",
                "chat_messages": [],
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "conversations.json"
            src.write_text(json.dumps(convs, ensure_ascii=False), encoding="utf-8")
            out = root / "out"
            ci.convert(src, out)
            records = [
                json.loads(ln)
                for ln in (out / "search.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual([r["title"] for r in records], ["최근 대화", "예전 대화"])

    def test_nameless_attachment_gets_readable_fallback(self):
        """실제 내보내기에는 file_name 이 빈 문자열인 첨부가 있습니다."""
        msg = {
            "sender": "human",
            "text": "붙여넣기",
            "attachments": [
                {
                    "file_name": "",
                    "file_type": "txt",
                    "file_size": 10938,
                    "extracted_content": "긴 텍스트 내용",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            notes = ci.write_attachments(msg, root / "att", root, set())
            self.assertEqual(len(notes), 1)
            self.assertIn("이름 없는 첨부", notes[0])
            self.assertIn("txt", notes[0])
            self.assertIn("10.7 KB", notes[0])
            written = list((root / "att").iterdir())
            self.assertEqual([p.name for p in written], ["attachment.txt"])
            self.assertEqual(written[0].read_text(encoding="utf-8"), "긴 텍스트 내용")

    def test_project_conversation_nested_under_project(self):
        path = (
            self.out
            / "projects"
            / "구로조은"
            / "conversations"
            / "2026-08-05--구로조은-과거-프로젝트-지침-정리.md"
        )
        self.assertTrue(path.exists(), f"없음: {path}")
        body = path.read_text(encoding="utf-8")
        self.assertIn('project: "구로조은"', body)

    def test_unprojected_conversation_at_top_level(self):
        path = self.out / "conversations" / "2026-08-01--홍지경-프로필-색상-수정.md"
        self.assertTrue(path.exists(), f"없음: {path}")

    def test_messages_sorted_chronologically(self):
        body = (
            self.out
            / "projects"
            / "구로조은"
            / "conversations"
            / "2026-08-05--구로조은-과거-프로젝트-지침-정리.md"
        ).read_text(encoding="utf-8")
        human_at = body.index("지침 정리해줘")
        claude_at = body.index("지침을 정리해 드리겠습니다.")
        self.assertLess(human_at, claude_at, "사용자 메시지가 먼저 와야 합니다")
        self.assertIn("## 1 · 👤 나", body)
        self.assertIn("## 2 · 🤖 Claude", body)

    def test_thinking_block_preserved_and_collapsed(self):
        body = (
            self.out
            / "projects"
            / "구로조은"
            / "conversations"
            / "2026-08-05--구로조은-과거-프로젝트-지침-정리.md"
        ).read_text(encoding="utf-8")
        self.assertIn("사고 과정", body)
        self.assertIn("사용자 의도를 파악한다", body)

    def test_attachment_text_written_and_linked(self):
        conv_dir = self.out / "projects" / "구로조은" / "conversations"
        att = (
            conv_dir
            / "attachments"
            / "2026-08-05--구로조은-과거-프로젝트-지침-정리"
            / "이전지침.txt"
        )
        self.assertTrue(att.exists(), f"없음: {att}")
        self.assertIn("1조. 목적", att.read_text(encoding="utf-8"))

        body = (conv_dir / "2026-08-05--구로조은-과거-프로젝트-지침-정리.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("이전지침.pdf", body)
        # 본문 없는 첨부와 이미지는 '포함되지 않았습니다' 로 표시
        self.assertIn("표.xlsx", body)
        self.assertIn("사진.png", body)
        self.assertIn("포함되지 않", body)

    def test_text_fallback_when_content_has_no_text_block(self):
        body = (
            self.out / "conversations" / "2026-08-01--홍지경-프로필-색상-수정.md"
        ).read_text(encoding="utf-8")
        self.assertIn("수정했습니다.", body)
        self.assertIn("도구 호출", body)
        self.assertIn("📤 결과", body)

    def test_unknown_block_type_is_not_lost(self):
        body = (
            self.out / "conversations" / "2026-08-01--홍지경-프로필-색상-수정.md"
        ).read_text(encoding="utf-8")
        self.assertIn("brand_new_type", body)
        self.assertIn("42", body)

    def test_project_readme_has_instructions_and_docs(self):
        body = (self.out / "projects" / "구로조은" / "README.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("사용자 지침", body)
        self.assertIn("공문 형식을 지켜라", body)
        self.assertIn("구로 지역 장애인 지원 사업", body)
        self.assertIn("사업계획서.docx", body)

    def test_duplicate_doc_filenames_do_not_overwrite(self):
        knowledge = self.out / "projects" / "구로조은" / "knowledge"
        files = sorted(p.name for p in knowledge.iterdir())
        self.assertEqual(files, ["사업계획서-2.md", "사업계획서.md"])
        joined = "\n".join(p.read_text(encoding="utf-8") for p in knowledge.iterdir())
        self.assertIn("2026년 사업 목표", joined)
        self.assertIn("개정판 내용", joined)

    def test_empty_conversation_still_written(self):
        hits = list((self.out / "conversations").glob("*제목-없음*.md"))
        self.assertEqual(len(hits), 1, f"찾은 파일: {hits}")
        self.assertIn("메시지가 없습니다", hits[0].read_text(encoding="utf-8"))

    def test_search_jsonl_is_valid_and_complete(self):
        lines = (self.out / "search.jsonl").read_text(encoding="utf-8").strip().split("\n")
        self.assertEqual(len(lines), 3)
        records = [json.loads(line) for line in lines]
        titles = {r["title"] for r in records}
        self.assertIn("구로조은 과거 프로젝트 지침 정리", titles)
        # 최근 순 정렬
        self.assertEqual(records[0]["title"], "구로조은 과거 프로젝트 지침 정리")
        # 본문이 검색 가능한 형태로 들어있어야 합니다
        first = next(r for r in records if r["uuid"] == "conv-1")
        self.assertIn("지침 정리해줘", first["text"])


class ConvertFromOtherSources(unittest.TestCase):
    def test_bare_conversations_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "conversations.json"
            src.write_text(json.dumps(CONVERSATIONS, ensure_ascii=False), encoding="utf-8")
            stats = ci.convert(src, root / "out")
            self.assertEqual(stats["conversations"], 3)
            self.assertEqual(stats["projects"], 0)
            # 프로젝트 정보가 없으면 모두 최상위로
            self.assertTrue((root / "out" / "conversations").is_dir())

    def test_unpacked_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "unpacked" / "nested"
            src.mkdir(parents=True)
            (src / "conversations.json").write_text(
                json.dumps(CONVERSATIONS, ensure_ascii=False), encoding="utf-8"
            )
            (src / "projects.json").write_text(
                json.dumps(PROJECTS, ensure_ascii=False), encoding="utf-8"
            )
            stats = ci.convert(root / "unpacked", root / "out")
            self.assertEqual(stats["conversations"], 3)
            self.assertEqual(stats["projects"], 1)

    def test_rerun_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zip_path = root / "export.zip"
            build_zip(zip_path)
            out = root / "vault"
            ci.convert(zip_path, out)
            first = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
            ci.convert(zip_path, out)
            second = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
            self.assertEqual(first, second, "재실행이 파일을 중복 생성했습니다")

    def test_missing_source_errors_clearly(self):
        with self.assertRaises(SystemExit):
            ci.convert(Path("/nonexistent/nope.json"), Path("/tmp/whatever"))

    def test_zip_without_conversations_errors_clearly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad = root / "bad.zip"
            with zipfile.ZipFile(bad, "w") as zf:
                zf.writestr("readme.txt", "not an export")
            with self.assertRaises(SystemExit):
                ci.convert(bad, root / "out")


class RealExportShape(unittest.TestCase):
    """실제 claude.ai 내보내기에서 확인된 구조들."""

    def test_projects_as_per_uuid_files(self):
        """실제 내보내기는 projects.json 대신 projects/<uuid>.json 을 씁니다."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            zip_path = root / "export.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr(
                    "conversations.json", json.dumps(CONVERSATIONS, ensure_ascii=False)
                )
                # 단일 프로젝트 객체 하나당 파일 하나
                for p in PROJECTS:
                    zf.writestr(
                        f"projects/{p['uuid']}.json", json.dumps(p, ensure_ascii=False)
                    )
                zf.writestr(
                    "projects/019fe125-abc.json",
                    json.dumps(
                        {"uuid": "proj-2", "name": "글로벌인재개발센터", "docs": []},
                        ensure_ascii=False,
                    ),
                )
                zf.writestr("login_history.json", json.dumps([{"ip": "1.2.3.4"}]))
                zf.writestr("users.json", json.dumps([{"uuid": "u-1"}]))
            out = root / "vault"
            stats = ci.convert(zip_path, out)
            self.assertEqual(stats["projects"], 2)
            index = (out / "INDEX.md").read_text(encoding="utf-8")
            self.assertIn("구로조은", index)
            self.assertIn("글로벌인재개발센터", index)
            self.assertTrue((out / "projects" / "글로벌인재개발센터" / "README.md").exists())

    def test_docless_project_still_gets_readme(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "d"
            (src / "projects").mkdir(parents=True)
            (src / "conversations.json").write_text("[]", encoding="utf-8")
            (src / "projects" / "p.json").write_text(
                json.dumps(
                    {"uuid": "p", "name": "구로조은", "description": "", "docs": []},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            ci.convert(src, root / "out")
            body = (root / "out" / "projects" / "구로조은" / "README.md").read_text(
                encoding="utf-8"
            )
            self.assertIn("구로조은", body)
            self.assertFalse((root / "out" / "projects" / "구로조은" / "knowledge").exists())

    def test_token_budget_block_is_skipped(self):
        msg = {
            "sender": "assistant",
            "content": [
                {"type": "token_budget", "remaining": None, "flags": None},
                {"type": "text", "text": "답변입니다"},
            ],
            "text": "",
        }
        md, plain = ci.render_message_body(msg)
        self.assertIn("답변입니다", md)
        self.assertNotIn("token_budget", md)
        self.assertNotIn("미지원 블록", md)
        self.assertEqual(plain, "답변입니다")

    def test_tool_result_content_list_is_flattened(self):
        msg = {
            "sender": "assistant",
            "content": [
                {
                    "type": "tool_result",
                    "name": "bash",
                    "content": [{"type": "text", "text": '{"returncode":0}'}],
                }
            ],
            "text": "",
        }
        md, _ = ci.render_message_body(msg)
        self.assertIn('{"returncode":0}', md)
        self.assertIn("bash", md)
        # 리스트가 통째로 JSON 덤프되지 않아야 합니다
        self.assertNotIn('"type": "text"', md)

    def test_tool_result_error_is_marked(self):
        msg = {
            "sender": "assistant",
            "content": [
                {"type": "tool_result", "name": "bash", "content": "boom", "is_error": True}
            ],
            "text": "",
        }
        md, _ = ci.render_message_body(msg)
        self.assertIn("오류", md)
        self.assertIn("boom", md)

    def test_flatten_content_variants(self):
        self.assertEqual(ci.flatten_content("hi"), "hi")
        self.assertEqual(ci.flatten_content(None), "")
        self.assertEqual(
            ci.flatten_content([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]),
            "a\nb",
        )
        self.assertIn("k", ci.flatten_content({"k": 1}))

    def test_summary_field_rendered(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "conversations.json"
            src.write_text(
                json.dumps(
                    [
                        {
                            "uuid": "c",
                            "name": "요약 있는 대화",
                            "summary": "핵심만 정리한 요약",
                            "created_at": "2026-08-01T00:00:00Z",
                            "chat_messages": [],
                        }
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            ci.convert(src, root / "out")
            body = next((root / "out" / "conversations").glob("*.md")).read_text(
                encoding="utf-8"
            )
            self.assertIn("핵심만 정리한 요약", body)

    def test_files_without_content_are_flagged_not_dropped(self):
        """실제 내보내기의 files 항목은 file_uuid/file_name 뿐, 본문이 없습니다."""
        msg = {
            "sender": "human",
            "text": "이 파일 봐줘",
            "files": [{"file_uuid": "f-1", "file_name": "발표자료.pptx"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            notes = ci.write_attachments(msg, Path(tmp) / "att", Path(tmp), set())
        self.assertEqual(len(notes), 1)
        self.assertIn("발표자료.pptx", notes[0])
        self.assertIn("포함되지 않", notes[0])


class Helpers(unittest.TestCase):
    def test_slugify_keeps_hangul_and_strips_unsafe(self):
        self.assertEqual(ci.slugify("구로조은 과거/지침: 정리"), "구로조은-과거지침-정리")
        self.assertEqual(ci.slugify("   "), "untitled")
        self.assertEqual(ci.slugify("a" * 200), "a" * ci.MAX_SLUG_LEN)

    def test_slugify_never_returns_path_traversal(self):
        for hostile in ("..", "../..", "./.", "/", "\\"):
            self.assertNotIn("/", ci.slugify(hostile))
            self.assertNotIn("\\", ci.slugify(hostile))
            self.assertNotEqual(ci.slugify(hostile).strip("."), "..")

    def test_unique_name_keeps_extension_last(self):
        taken: set[str] = set()
        self.assertEqual(ci.unique_name("a.md", taken), "a.md")
        self.assertEqual(ci.unique_name("a.md", taken), "a-2.md")
        self.assertEqual(ci.unique_name("A.md", taken), "A-3.md")  # 대소문자 무시
        self.assertEqual(ci.unique_name("noext", taken), "noext")
        self.assertEqual(ci.unique_name("noext", taken), "noext-2")

    def test_recency_key_puts_missing_last(self):
        self.assertEqual(ci.recency_key(None), float("-inf"))
        self.assertGreater(ci.recency_key("2026-08-05T00:00:00Z"), ci.recency_key(None))

    def test_parse_ts_variants(self):
        self.assertIsNotNone(ci.parse_ts("2026-08-05T01:00:00.000000Z"))
        self.assertIsNotNone(ci.parse_ts("2026-08-05T01:00:00+09:00"))
        self.assertIsNone(ci.parse_ts("not a date"))
        self.assertIsNone(ci.parse_ts(None))
        self.assertIsNone(ci.parse_ts(12345))

    def test_missing_timestamps_do_not_crash(self):
        self.assertEqual(ci.fmt_date(None), "0000-00-00")
        self.assertEqual(ci.fmt_ts(None), "")
        self.assertEqual(ci.sort_key(None), float("inf"))

    def test_yaml_str_escapes_quotes(self):
        self.assertEqual(ci.yaml_str('he said "hi"'), '"he said \\"hi\\""')
        self.assertEqual(ci.yaml_str("line1\nline2"), '"line1 line2"')

    def test_as_list_accepts_wrapped_payload(self):
        self.assertEqual(len(ci.as_list({"conversations": CONVERSATIONS})), 3)
        self.assertEqual(ci.as_list(None), [])
        self.assertEqual(ci.as_list([1, 2, {"a": 1}]), [{"a": 1}])

    def test_project_key_schema_variants(self):
        self.assertEqual(ci.project_key({"project_uuid": "p"}), "p")
        self.assertEqual(ci.project_key({"project_id": "p"}), "p")
        self.assertEqual(ci.project_key({"project": {"uuid": "p"}}), "p")
        self.assertEqual(ci.project_key({"project": "p"}), "p")
        self.assertIsNone(ci.project_key({}))
        self.assertIsNone(ci.project_key({"project_uuid": ""}))

    def test_human_size(self):
        self.assertEqual(ci.human_size(500), "500 B")
        self.assertEqual(ci.human_size(20480), "20.0 KB")
        self.assertEqual(ci.human_size(None), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)

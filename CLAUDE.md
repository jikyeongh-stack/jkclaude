# 이 저장소에서 작업할 때

claude.ai에서 내보낸 대화 기록을 로컬 Markdown 보관소로 변환해 두는 저장소입니다.

## 구성

- `tools/claude_import.py` — 변환기. 표준 라이브러리만 사용합니다. 의존성을 추가하지 마세요.
- `tools/test_claude_import.py` — `python3 tools/test_claude_import.py` 로 실행합니다.
  변환기를 수정하면 반드시 함께 돌리세요.
- `export/` — 내보낸 원본 zip. git에서 제외됩니다.
- `vault/` — 변환 결과. **생성물이므로 직접 수정하지 마세요.** git에서 제외됩니다.
  고칠 것이 있으면 변환기를 고치고 다시 생성합니다.

## 보관소 내용을 참고할 때

사용자의 과거 작업을 찾아야 하면 `vault/` 를 검색하세요. 대화 내용은 한국어입니다.

- 무엇이 있는지 훑기: `vault/INDEX.md`
- 키워드 검색: `rg '키워드' vault/`
- 전문 검색용 구조화 데이터: `vault/search.jsonl` (대화 1개 = JSON 1줄, `text` 필드에 본문)

`vault/` 가 비어 있으면 아직 변환하지 않은 것입니다. `README.md` 의 1~2단계를 안내하세요.

## 변환기를 수정할 때

실제 claude.ai 내보내기에서 확인된 사실들입니다. 추측으로 되돌리지 마세요.

- 프로젝트는 `projects.json` 하나가 아니라 `projects/<uuid>.json` 파일 여러 개로 옵니다.
  각 파일은 단일 프로젝트 객체입니다. (두 형태 모두 지원해야 합니다.)
- 대화에는 프로젝트를 가리키는 필드가 **없습니다**. 대화 키는 `uuid`, `name`, `summary`,
  `created_at`, `updated_at`, `account`, `chat_messages` 뿐입니다.
- `updated_at` 은 내보내기 시점으로 모두 덮어써지므로 정렬에 쓸 수 없습니다. `created_at` 을 씁니다.
- 메시지 `content` 블록 타입: `text`, `thinking`, `tool_use`, `tool_result`, `token_budget`.
  `token_budget` 은 값이 모두 null인 메타데이터라 건너뜁니다.
- `tool_result` 의 `content` 는 문자열이 아니라 블록 **리스트**입니다.
- `content` 에 텍스트 블록이 없어도 메시지의 `text` 필드에 본문이 있을 수 있습니다(fallback 필요).
- 첨부의 `file_name` 이 빈 문자열인 경우가 있습니다. 표시용 이름과 디스크 파일명을 분리해서 씁니다.
- `files` 항목에는 `file_uuid`, `file_name` 만 있고 내용은 없습니다.
- 모르는 블록 타입은 버리지 말고 `<details>` 안에 JSON으로 보존합니다.

파일명은 한글을 그대로 살리고, 파일 시스템에서 위험한 문자만 제거합니다.

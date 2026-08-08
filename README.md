# jkclaude — claude.ai 작업을 로컬로 옮기기

claude.ai(웹/데스크톱)에서 했던 대화와 프로젝트를 내려받아, 로컬에서 검색하고 재활용할 수 있는
Markdown 보관소로 바꾸는 도구입니다. 파이썬 표준 라이브러리만 쓰므로 설치할 것이 없습니다.

## 1. claude.ai에서 데이터 내보내기

웹 앱 또는 데스크톱 앱에서 **설정 → 개인정보 보호(Privacy) → 데이터 내보내기**를 실행합니다.
(iOS·안드로이드 앱에서는 내보내기를 할 수 없습니다. Team/Enterprise 요금제라면 조직의
Primary Owner만 내보낼 수 있습니다.)

잠시 뒤 계정 이메일로 다운로드 링크가 도착합니다. 받은 zip 파일을 그대로 쓰면 됩니다.

## 2. 변환

```bash
python3 tools/claude_import.py <내보낸_파일.zip> -o vault
```

`-o` 를 생략하면 `vault/` 에 씁니다. 입력으로는 아래 셋 중 아무거나 줄 수 있습니다.

- 내보내기 zip 파일
- zip을 풀어놓은 디렉터리
- `conversations.json` 파일 하나

같은 명령을 다시 실행하면 기존 결과를 덮어씁니다(파일이 중복 생성되지 않습니다).
새 내보내기를 받았을 때 그냥 다시 돌리면 됩니다.

## 3. 결과물 구조

```
vault/
├── INDEX.md                 ← 여기서 시작. 전체 목차(최근 순) + 프로젝트 목록
├── search.jsonl             ← 대화 1개 = 1줄. grep/rg 로 전문 검색
├── conversations/
│   ├── 2026-08-05--구로구공익활동지원센터-사업-성과-및-전략-평가.md
│   ├── …
│   └── attachments/         ← 첨부에서 추출된 텍스트
└── projects/
    └── <프로젝트명>/
        ├── README.md        ← 프로젝트 설명 + 사용자 지침(custom instructions)
        └── knowledge/       ← 프로젝트 지식 문서
```

각 대화 파일은 YAML frontmatter(제목, uuid, 날짜, 메시지 수)와 시간순 정리된 본문으로
구성됩니다. Claude의 사고 과정, 도구 호출, 도구 결과는 `<details>` 블록으로 접혀 있어
본문 읽기를 방해하지 않으면서도 내용이 보존됩니다.

## 4. 활용

`INDEX.md` 를 열어 훑거나, 저장소 안에서 Claude Code로 바로 물어보세요.

```
근로지원인 직업윤리 관련해서 예전에 만든 자료 찾아서 지침으로 정리해줘
```

터미널에서 직접 검색할 수도 있습니다.

```bash
rg -l '근로지원인' vault/                  # 파일 찾기
rg -C3 '개인예산제' vault/conversations/    # 문맥과 함께 보기
python3 -c "
import json
for line in open('vault/search.jsonl', encoding='utf-8'):
    r = json.loads(line)
    if '봉사활동' in r['text']:
        print(r['created'], r['title'])
"
```

## 5. 내보내기에 들어있지 않은 것

내보내기 자체의 한계이며, 변환 도구가 채울 수 없는 부분입니다.

- **업로드한 파일의 원본** — 이미지, PPTX, DOCX, XLSX 등 바이너리는 포함되지 않습니다.
  파일 이름만 기록되어 있어, 변환 결과에도 이름과 함께 "포함되지 않았습니다"로 표시됩니다.
  텍스트가 추출된 첨부만 `attachments/` 에 저장됩니다.
- **대화–프로젝트 연결 정보** — `conversations.json` 에는 각 대화가 어느 프로젝트에
  속했는지 알려주는 필드가 없습니다. 그래서 대화는 프로젝트 폴더로 자동 분류되지 않고
  `conversations/` 에 모두 모입니다.
- **Claude가 만들어 준 산출물 파일** — 대화 중 생성된 PPT/문서 파일은 대화 본문에만
  텍스트로 남아 있고 파일 자체는 들어오지 않습니다.
- **믿을 수 없는 `updated_at`** — 프로젝트에 대화를 추가하거나 내보내기를 실행하는 것만으로도
  갱신되므로, 정렬 기준으로 쓰지 않습니다. 목차의 날짜는 대화를 **시작한** 시각입니다.

## 6. 개인정보

내보낸 데이터에는 대화 전문이 그대로 들어 있습니다. 업무 문서, 개인 이름, 자기소개서 같은
민감한 내용이 포함될 수 있으므로 `.gitignore` 가 기본적으로 `export/` 와 `vault/` 를
제외합니다. 원격 저장소에 올리기 전에 저장소가 비공개인지, 무엇이 올라가는지 확인하세요.

## 7. 테스트

```bash
python3 tools/test_claude_import.py
```

## 참고

- [Claude 데이터 내보내기 안내](https://support.anthropic.com/en/articles/9450526-how-can-i-export-my-claude-ai-data)

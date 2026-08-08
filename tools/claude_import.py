#!/usr/bin/env python3
"""claude.ai 데이터 내보내기(export)를 로컬에서 쓸 수 있는 Markdown 보관소로 변환합니다.

사용법:
    python3 tools/claude_import.py <경로> [-o vault]

<경로>에는 다음 중 아무거나 줄 수 있습니다:
    - claude.ai에서 받은 zip 파일           (예: data-2026-08-08.zip)
    - 그 zip을 풀어놓은 디렉터리
    - conversations.json 파일 하나

표준 라이브러리만 사용합니다. 설치할 것 없음.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# 내보내기 안에서 찾는 단일 파일들. 값은 결과 dict의 키.
# 프로젝트는 projects.json 하나로 오거나 projects/<uuid>.json 여러 개로 오므로 따로 처리합니다.
KNOWN_FILES = {
    "conversations.json": "conversations",
    "users.json": "users",
    "memories.json": "memories",
}

# 사용자 눈에 보이는 내용이 없는 순수 메타데이터 블록. 조용히 건너뜁니다.
METADATA_BLOCKS = {"token_budget"}

SENDER_LABEL = {
    "human": "👤 나",
    "user": "👤 나",
    "assistant": "🤖 Claude",
    "system": "⚙️ 시스템",
}

# Windows/macOS/Linux 모두에서 안전하지 않은 문자. 한글은 그대로 살립니다.
_UNSAFE_CHARS = re.compile(r'[\x00-\x1f\x7f<>:"/\\|?*]')
_WHITESPACE = re.compile(r"\s+")
_REPEAT_DASH = re.compile(r"-{2,}")

MAX_SLUG_LEN = 80


# --------------------------------------------------------------------------- #
# 유틸
# --------------------------------------------------------------------------- #

def slugify(text: str, fallback: str = "untitled") -> str:
    """파일/디렉터리 이름으로 쓸 수 있게 정리. 한글은 보존합니다."""
    text = (text or "").strip()
    text = _UNSAFE_CHARS.sub("", text)
    text = _WHITESPACE.sub("-", text)
    text = _REPEAT_DASH.sub("-", text).strip("-. ")
    if len(text) > MAX_SLUG_LEN:
        text = text[:MAX_SLUG_LEN].rstrip("-. ")
    return text or fallback


def unique_name(name: str, taken: set[str]) -> str:
    """같은 이름이 이미 쓰였으면 -2, -3 … 을 붙입니다. 확장자는 뒤에 유지합니다."""
    if name.casefold() not in taken:
        taken.add(name.casefold())
        return name
    stem, dot, ext = name.rpartition(".")
    if not dot:  # 확장자 없음
        stem, ext = name, ""
    suffix = f".{ext}" if dot else ""
    n = 2
    while f"{stem}-{n}{suffix}".casefold() in taken:
        n += 1
    result = f"{stem}-{n}{suffix}"
    taken.add(result.casefold())
    return result


def parse_ts(value: Any) -> datetime | None:
    """내보내기의 ISO-8601 타임스탬프를 파싱. 실패하면 None."""
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def fmt_ts(value: Any, default: str = "") -> str:
    dt = parse_ts(value)
    return dt.strftime("%Y-%m-%d %H:%M UTC") if dt else default


def fmt_date(value: Any, default: str = "0000-00-00") -> str:
    dt = parse_ts(value)
    return dt.strftime("%Y-%m-%d") if dt else default


def sort_key(value: Any) -> float:
    """오름차순 정렬용. 타임스탬프가 없으면 맨 뒤로."""
    dt = parse_ts(value)
    return dt.timestamp() if dt else float("inf")


def recency_key(value: Any) -> float:
    """내림차순(최근 순) 정렬용. 타임스탬프가 없으면 맨 뒤로."""
    dt = parse_ts(value)
    return dt.timestamp() if dt else float("-inf")


def human_size(n: Any) -> str:
    if not isinstance(n, (int, float)) or n < 0:
        return ""
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return ""


def yaml_str(value: Any) -> str:
    """YAML frontmatter용 문자열. 한글/특수문자 때문에 항상 인용부호로 감쌉니다."""
    s = "" if value is None else str(value)
    s = s.replace("\\", "\\\\").replace('"', '\\"')
    s = s.replace("\n", " ").replace("\r", " ")
    return f'"{s}"'


def rel(target: Path, start: Path) -> str:
    """Markdown 링크용 상대 경로 (항상 / 구분자)."""
    return os.path.relpath(target, start).replace(os.sep, "/")


# --------------------------------------------------------------------------- #
# 내보내기 파일 읽기
# --------------------------------------------------------------------------- #

def _decode(raw: bytes, origin: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"오류: {origin} 을(를) JSON으로 읽을 수 없습니다 — {exc}")


def _as_projects(payload: Any) -> list[dict[str, Any]]:
    """projects.json(리스트)과 projects/<uuid>.json(단일 객체)을 모두 받아줍니다."""
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    if isinstance(payload, dict):
        if "uuid" in payload or "name" in payload:
            return [payload]
        return as_list(payload)
    return []


def _is_project_member(member: str) -> bool:
    path = Path(member)
    return path.suffix == ".json" and (
        path.name == "projects.json" or path.parent.name == "projects"
    )


def load_export(src: Path) -> dict[str, Any]:
    """zip / 디렉터리 / 단일 json 중 무엇이 와도 같은 모양의 dict을 돌려줍니다."""
    if not src.exists():
        raise SystemExit(f"오류: 경로를 찾을 수 없습니다 — {src}")

    data: dict[str, Any] = {}
    projects: list[dict[str, Any]] = []

    if zipfile.is_zipfile(src):
        with zipfile.ZipFile(src) as zf:
            for member in sorted(zf.namelist()):
                if member.endswith("/"):
                    continue
                origin = f"{src.name}:{member}"
                if _is_project_member(member):
                    projects.extend(_as_projects(_decode(zf.read(member), origin)))
                    continue
                key = KNOWN_FILES.get(Path(member).name)
                if key and key not in data:
                    data[key] = _decode(zf.read(member), origin)
        if projects:
            data["projects"] = projects
        if not data:
            raise SystemExit(
                f"오류: {src.name} 안에서 conversations.json 을 찾지 못했습니다.\n"
                "       claude.ai 설정 > 개인정보 보호에서 받은 zip 파일인지 확인해 주세요."
            )
        return data

    if src.is_dir():
        for base, key in KNOWN_FILES.items():
            hit = next(iter(sorted(src.rglob(base))), None)
            if hit:
                data[key] = _decode(hit.read_bytes(), str(hit))
        for hit in sorted(src.rglob("*.json")):
            if _is_project_member(str(hit)):
                projects.extend(_as_projects(_decode(hit.read_bytes(), str(hit))))
        if projects:
            data["projects"] = projects
        if not data:
            raise SystemExit(f"오류: {src} 안에 conversations.json 이 없습니다.")
        return data

    # 단일 파일: 파일명으로 먼저 판단, 안 되면 내용 모양으로 추측.
    payload = _decode(src.read_bytes(), str(src))
    key = KNOWN_FILES.get(src.name)
    if key is None:
        key = "conversations" if isinstance(payload, list) else "unknown"
    return {key: payload}


def as_list(value: Any) -> list[dict[str, Any]]:
    """내보내기는 보통 최상위가 리스트지만, {"conversations": [...]} 형태도 받아줍니다."""
    if isinstance(value, list):
        return [x for x in value if isinstance(x, dict)]
    if isinstance(value, dict):
        for candidate in value.values():
            if isinstance(candidate, list):
                return [x for x in candidate if isinstance(x, dict)]
    return []


# --------------------------------------------------------------------------- #
# 메시지 본문 렌더링
# --------------------------------------------------------------------------- #

def flatten_content(payload: Any) -> str:
    """tool_result 의 content 는 문자열일 수도, 블록 리스트일 수도 있습니다."""
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload
    if isinstance(payload, list):
        chunks: list[str] = []
        for item in payload:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                chunks.append(item["text"])
            elif isinstance(item, str):
                chunks.append(item)
            else:
                chunks.append(json.dumps(item, ensure_ascii=False, indent=2))
        return "\n".join(chunks)
    return json.dumps(payload, ensure_ascii=False, indent=2)


def render_message_body(msg: dict[str, Any]) -> tuple[str, str]:
    """(markdown, 검색용 평문) 을 돌려줍니다."""
    md_parts: list[str] = []
    plain_parts: list[str] = []
    saw_text = False

    blocks = msg.get("content")
    if isinstance(blocks, list):
        for block in blocks:
            if not isinstance(block, dict):
                if str(block).strip():
                    md_parts.append(str(block).strip())
                continue

            btype = block.get("type")

            if btype == "text":
                text = (block.get("text") or "").strip()
                if text:
                    md_parts.append(text)
                    plain_parts.append(text)
                    saw_text = True

            elif btype == "thinking":
                think = (block.get("thinking") or block.get("text") or "").strip()
                if think:
                    md_parts.append(
                        "<details>\n<summary>💭 사고 과정</summary>\n\n"
                        f"{think}\n\n</details>"
                    )

            elif btype == "tool_use":
                name = block.get("name") or "tool"
                payload = block.get("input")
                body = (
                    json.dumps(payload, ensure_ascii=False, indent=2)
                    if payload is not None
                    else ""
                )
                md_parts.append(
                    f"<details>\n<summary>🔧 도구 호출 — <code>{name}</code></summary>\n\n"
                    f"```json\n{body}\n```\n\n</details>"
                )

            elif btype == "tool_result":
                name = block.get("name") or "tool"
                body = flatten_content(block.get("content", block.get("output")))
                mark = "⚠️ 오류" if block.get("is_error") else "📤 결과"
                md_parts.append(
                    f"<details>\n<summary>{mark} — <code>{name}</code></summary>\n\n"
                    f"```\n{body}\n```\n\n</details>"
                )

            elif btype in METADATA_BLOCKS:
                continue

            else:
                # 앞으로 새 블록 타입이 생겨도 내용을 잃지 않도록 그대로 보존합니다.
                dump = json.dumps(block, ensure_ascii=False, indent=2)
                md_parts.append(
                    f"<details>\n<summary>ℹ️ 미지원 블록 — <code>{btype}</code></summary>\n\n"
                    f"```json\n{dump}\n```\n\n</details>"
                )

    # content 에 텍스트 블록이 없었다면 평문 text 필드를 씁니다.
    fallback = (msg.get("text") or "").strip()
    if fallback and not saw_text:
        md_parts.append(fallback)
        plain_parts.append(fallback)

    return "\n\n".join(md_parts), "\n\n".join(plain_parts)


def write_attachments(
    msg: dict[str, Any],
    att_dir: Path,
    link_from: Path,
    taken: set[str],
) -> list[str]:
    """첨부의 추출 텍스트를 파일로 떨어뜨리고, Markdown 각주 줄들을 돌려줍니다."""
    notes: list[str] = []

    for att in msg.get("attachments") or []:
        if not isinstance(att, dict):
            continue
        raw_name = att.get("file_name") or att.get("filename") or ""
        # 표시용 이름과 디스크 파일명은 따로 씁니다. 실제 내보내기에는
        # file_name 이 빈 문자열인 첨부가 있어서 표시용 대체 문구가
        # 파일명으로 새어 나가면 안 됩니다.
        name = raw_name or "(이름 없는 첨부)"
        disk_stem = slugify(Path(raw_name).stem, "attachment") if raw_name else "attachment"
        size = human_size(att.get("file_size"))
        ftype = (att.get("file_type") or "").strip()
        if ftype:
            size = f"{size} · {ftype}" if size else ftype
        content = att.get("extracted_content") or att.get("content")

        if isinstance(content, str) and content.strip():
            out_name = unique_name(f"{disk_stem}.txt", taken)
            att_dir.mkdir(parents=True, exist_ok=True)
            target = att_dir / out_name
            target.write_text(content, encoding="utf-8")
            link = rel(target, link_from)
            suffix = f" · {size}" if size else ""
            notes.append(f"📎 **첨부** `{name}`{suffix} → [추출 텍스트]({link})")
        else:
            suffix = f" · {size}" if size else ""
            notes.append(
                f"📎 **첨부** `{name}`{suffix} — *내보내기에 본문이 포함되지 않았습니다*"
            )

    for f in msg.get("files") or []:
        if not isinstance(f, dict):
            continue
        name = f.get("file_name") or f.get("filename") or "file"
        notes.append(
            f"🖼️ **파일** `{name}` — *이미지/바이너리는 내보내기에 포함되지 않습니다*"
        )

    return notes


# --------------------------------------------------------------------------- #
# 쓰기
# --------------------------------------------------------------------------- #

def write_conversation(
    conv: dict[str, Any],
    md_path: Path,
    att_dir: Path,
    project_name: str | None,
) -> dict[str, Any]:
    """대화 하나를 Markdown 으로 씁니다. 인덱스/검색용 메타데이터를 돌려줍니다."""
    title = (conv.get("name") or "").strip() or "(제목 없음)"
    messages = [m for m in (conv.get("chat_messages") or []) if isinstance(m, dict)]
    messages.sort(key=lambda m: sort_key(m.get("created_at")))

    created = conv.get("created_at")
    updated = conv.get("updated_at")

    lines = [
        "---",
        f"title: {yaml_str(title)}",
        f"uuid: {yaml_str(conv.get('uuid', ''))}",
        f"project: {yaml_str(project_name or '')}",
        f"created: {yaml_str(fmt_ts(created))}",
        f"updated: {yaml_str(fmt_ts(updated))}",
        f"messages: {len(messages)}",
        "source: claude.ai-export",
        "---",
        "",
        f"# {title}",
        "",
    ]

    meta_bits = []
    if project_name:
        meta_bits.append(f"프로젝트: **{project_name}**")
    if fmt_ts(created):
        meta_bits.append(f"시작: {fmt_ts(created)}")
    if fmt_ts(updated) and fmt_ts(updated) != fmt_ts(created):
        meta_bits.append(f"마지막: {fmt_ts(updated)}")
    meta_bits.append(f"메시지 {len(messages)}개")
    lines.append("> " + " · ".join(meta_bits))
    lines.append("")

    summary = (conv.get("summary") or "").strip()
    if summary:
        lines.extend([f"**요약:** {summary}", ""])

    if not messages:
        lines.append("*이 대화에는 메시지가 없습니다.*")

    plain_chunks: list[str] = [title]
    att_taken: set[str] = set()

    for i, msg in enumerate(messages, start=1):
        sender = (msg.get("sender") or msg.get("role") or "unknown").lower()
        label = SENDER_LABEL.get(sender, f"❔ {sender}")
        stamp = fmt_ts(msg.get("created_at"))
        heading = f"## {i} · {label}"
        if stamp:
            heading += f" — {stamp}"

        body, plain = render_message_body(msg)
        notes = write_attachments(msg, att_dir, md_path.parent, att_taken)

        lines.extend(["", "---", "", heading, ""])
        lines.append(body if body.strip() else "*(빈 메시지)*")
        if notes:
            lines.append("")
            lines.extend(notes)

        if plain.strip():
            plain_chunks.append(plain)

    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    return {
        "title": title,
        "uuid": conv.get("uuid", ""),
        "project": project_name or "",
        "created": fmt_ts(created),
        "updated": fmt_ts(updated),
        "date": fmt_date(created),
        "last_date": fmt_date(updated) if parse_ts(updated) else fmt_date(created),
        "messages": len(messages),
        "path": md_path,
        "text": "\n\n".join(plain_chunks),
        # created_at 으로 정렬합니다. 내보내기는 프로젝트 추가/내보내기 같은
        # 작업만으로도 updated_at 을 모두 같은 시각으로 덮어쓰기 때문에
        # updated_at 은 "언제 작업했는지"의 신호가 되지 못합니다.
        "_sort": recency_key(created),
    }


def write_project_knowledge(project: dict[str, Any], proj_dir: Path) -> int:
    """프로젝트 설명/사용자 지침/지식 문서를 파일로 씁니다. 지식 문서 개수를 돌려줍니다."""
    name = (project.get("name") or "").strip() or "(이름 없는 프로젝트)"
    description = (project.get("description") or "").strip()
    instructions = (
        project.get("prompt_template")
        or project.get("custom_instructions")
        or project.get("instructions")
        or ""
    ).strip()

    lines = [
        "---",
        f"title: {yaml_str(name)}",
        f"uuid: {yaml_str(project.get('uuid', ''))}",
        f"created: {yaml_str(fmt_ts(project.get('created_at')))}",
        "source: claude.ai-export",
        "---",
        "",
        f"# 프로젝트: {name}",
        "",
    ]
    if description:
        lines.extend(["## 설명", "", description, ""])
    if instructions:
        lines.extend(
            ["## 사용자 지침 (Custom instructions)", "", instructions, ""]
        )

    docs = [d for d in (project.get("docs") or []) if isinstance(d, dict)]
    knowledge_dir = proj_dir / "knowledge"
    taken: set[str] = set()

    if docs:
        lines.extend(["## 프로젝트 지식", ""])

    for doc in docs:
        raw_name = (
            doc.get("filename")
            or doc.get("file_name")
            or doc.get("name")
            or "document"
        )
        content = doc.get("content") or doc.get("text") or ""
        stem = slugify(Path(str(raw_name)).stem, "document")
        out_name = unique_name(f"{stem}.md", taken)
        knowledge_dir.mkdir(parents=True, exist_ok=True)
        target = knowledge_dir / out_name

        doc_lines = [
            "---",
            f"title: {yaml_str(raw_name)}",
            f"project: {yaml_str(name)}",
            f"created: {yaml_str(fmt_ts(doc.get('created_at')))}",
            "source: claude.ai-export",
            "---",
            "",
            f"# {raw_name}",
            "",
            content if str(content).strip() else "*(빈 문서)*",
        ]
        target.write_text("\n".join(doc_lines).rstrip() + "\n", encoding="utf-8")
        lines.append(f"- [{raw_name}]({rel(target, proj_dir)})")

    if docs:
        lines.append("")

    proj_dir.mkdir(parents=True, exist_ok=True)
    (proj_dir / "README.md").write_text(
        "\n".join(lines).rstrip() + "\n", encoding="utf-8"
    )
    return len(docs)


def write_index(out: Path, entries: list[dict[str, Any]], projects_seen: dict[str, Path]) -> None:
    entries = sorted(entries, key=lambda e: e["_sort"], reverse=True)

    lines = [
        "# claude.ai 작업 보관소",
        "",
        f"대화 {len(entries)}개 · 프로젝트 {len(projects_seen)}개 · "
        f"생성 {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "`tools/claude_import.py` 가 claude.ai 내보내기에서 자동 생성한 파일입니다. "
        "직접 고치면 다음 변환 때 덮어써집니다.",
        "",
    ]

    if projects_seen:
        lines.extend(["## 프로젝트", ""])
        for name in sorted(projects_seen):
            readme = projects_seen[name] / "README.md"
            lines.append(f"- [{name}]({rel(readme, out)})")
        lines.extend(
            [
                "",
                "> ℹ️ claude.ai 내보내기의 `conversations.json` 에는 각 대화가 어느 프로젝트에 "
                "속했는지 알려주는 필드가 없습니다. 그래서 대화가 프로젝트 폴더 아래로 "
                "자동 분류되지 않고 `conversations/` 에 모두 모입니다.",
                "",
            ]
        )

    lines.extend(
        [
            "## 대화 (최근 순)",
            "",
            "| 날짜 | 제목 | 메시지 |",
            "| --- | --- | --- |",
        ]
    )
    for e in entries:
        title = e["title"].replace("|", "\\|")
        lines.append(
            f"| {e['date']} | [{title}]({rel(e['path'], out)}) | {e['messages']} |"
        )
    lines.extend(
        [
            "",
            "> ℹ️ 날짜는 대화를 **시작한** 시각입니다. 내보내기의 `updated_at` 은 "
            "프로젝트에 대화를 추가하거나 내보내기를 실행하는 것만으로도 갱신되어 "
            "이 파일들에서는 전부 같은 시각으로 찍혀 있어, 정렬 기준으로 쓰지 않았습니다.",
            "",
        ]
    )

    (out / "INDEX.md").write_text("\n".join(lines), encoding="utf-8")


def write_jsonl(out: Path, entries: list[dict[str, Any]]) -> None:
    """전문 검색용 한 줄 = 한 대화. grep / rg 로 바로 훑을 수 있습니다."""
    with (out / "search.jsonl").open("w", encoding="utf-8") as fh:
        for e in sorted(entries, key=lambda x: x["_sort"], reverse=True):
            fh.write(
                json.dumps(
                    {
                        "title": e["title"],
                        "uuid": e["uuid"],
                        "project": e["project"],
                        "created": e["created"],
                        "updated": e["updated"],
                        "messages": e["messages"],
                        "path": rel(e["path"], out),
                        "text": e["text"],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def project_key(conv: dict[str, Any]) -> str | None:
    """대화에 붙은 프로젝트 uuid 를 찾습니다. 스키마 변형을 넉넉하게 받아줍니다."""
    for field in ("project_uuid", "project_id"):
        value = conv.get(field)
        if isinstance(value, str) and value:
            return value
    project = conv.get("project")
    if isinstance(project, dict):
        value = project.get("uuid") or project.get("id")
        if isinstance(value, str) and value:
            return value
    if isinstance(project, str) and project:
        return project
    return None


def convert(src: Path, out: Path) -> dict[str, int]:
    data = load_export(src)
    conversations = as_list(data.get("conversations"))
    projects = as_list(data.get("projects"))

    if not conversations and not projects:
        raise SystemExit("오류: 내보내기에서 대화나 프로젝트를 찾지 못했습니다.")

    out.mkdir(parents=True, exist_ok=True)

    # 프로젝트 uuid -> (이름, 디렉터리)
    proj_dirs: dict[str, tuple[str, Path]] = {}
    projects_seen: dict[str, Path] = {}
    doc_count = 0
    dir_taken: set[str] = set()

    for project in projects:
        name = (project.get("name") or "").strip() or "(이름 없는 프로젝트)"
        dir_name = unique_name(slugify(name, "project"), dir_taken)
        proj_dir = out / "projects" / dir_name
        doc_count += write_project_knowledge(project, proj_dir)
        uuid = project.get("uuid") or project.get("id")
        if isinstance(uuid, str) and uuid:
            proj_dirs[uuid] = (name, proj_dir)
        projects_seen[name] = proj_dir

    entries: list[dict[str, Any]] = []
    # 대화 파일명 충돌은 디렉터리별로 따로 관리합니다.
    file_taken: dict[Path, set[str]] = defaultdict(set)

    for conv in conversations:
        key = project_key(conv)
        if key and key in proj_dirs:
            proj_name, proj_dir = proj_dirs[key]
            conv_dir = proj_dir / "conversations"
        else:
            proj_name, conv_dir = None, out / "conversations"

        title = (conv.get("name") or "").strip() or "(제목 없음)"
        stem = f"{fmt_date(conv.get('created_at'))}--{slugify(title, 'conversation')}"
        file_name = unique_name(f"{stem}.md", file_taken[conv_dir])
        md_path = conv_dir / file_name
        att_dir = conv_dir / "attachments" / Path(file_name).stem

        entries.append(write_conversation(conv, md_path, att_dir, proj_name))

    write_index(out, entries, projects_seen)
    write_jsonl(out, entries)

    return {
        "conversations": len(entries),
        "projects": len(projects),
        "docs": doc_count,
        "messages": sum(e["messages"] for e in entries),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="claude.ai 내보내기를 로컬 Markdown 보관소로 변환합니다.",
    )
    parser.add_argument(
        "source",
        type=Path,
        help="내보내기 zip 파일, 압축을 푼 디렉터리, 또는 conversations.json",
    )
    parser.add_argument(
        "-o",
        "--out",
        type=Path,
        default=Path("vault"),
        help="출력 디렉터리 (기본값: vault)",
    )
    args = parser.parse_args(argv)

    stats = convert(args.source, args.out)

    print(f"✅ 변환 완료 → {args.out}/")
    print(f"   대화        {stats['conversations']:>5}개")
    print(f"   메시지      {stats['messages']:>5}개")
    print(f"   프로젝트    {stats['projects']:>5}개")
    print(f"   지식 문서   {stats['docs']:>5}개")
    print()
    print(f"   목차:   {args.out}/INDEX.md")
    print(f"   검색:   rg '검색어' {args.out}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())

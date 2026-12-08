#!/usr/bin/env python3
"""방송심의 93건 데이터의 재현 가능한 기술 분석.

기본 입력은 저장소의 index.html 안에 들어 있는 v9 JSON 데이터(const D=...)다.
선택 입력인 회차별 웹 연결 JSON을 주면 방송 회차 단위 원본 확보 상태도 함께 집계한다.
외부 사이트를 크롤링하거나 원자료를 변경하지 않는다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PIPELINE_VERSION = "1.0.0"
NO_OPINION = {"미확인", "미참여", "재임 기간 외", "재임 정보 충돌", "미기재"}
LEGAL_SANCTIONS = {"징계", "관계자 징계", "경고", "주의", "과징금"}
REGULATION_RE = re.compile(
    r"제\s*(\d+)\s*조(?:\s*\([^)]*\))?(?:\s*제\s*(\d+)\s*항)?(?:\s*제\s*(\d+)\s*호)?"
)


def text(value: Any, missing: str = "미기재") -> str:
    """문자열의 앞뒤·연속 공백만 정리한다. 결측값을 0으로 채우지 않는다."""
    if value is None:
        return missing
    if isinstance(value, (dict, list)):
        return missing
    value = re.sub(r"\s+", " ", str(value)).strip()
    return value if value else missing


def read_json_or_html(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
    else:
        marker = re.search(r"\bconst\s+D\s*=\s*", raw)
        if not marker:
            raise ValueError(f"{path}에서 const D= 데이터 블록을 찾지 못했습니다")
        data, _ = json.JSONDecoder().raw_decode(raw[marker.end():])
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValueError("입력 데이터는 cases 배열을 가진 JSON 객체여야 합니다")
    return data, raw


def read_web_data(
    path: Path | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any], int, int, int]:
    if path is None:
        return {}, {}, 0, 0, 0
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise ValueError("회차별 웹 연결 입력에는 cases 배열이 있어야 합니다")
    keyed: dict[str, dict[str, Any]] = {}
    duplicate_count = 0
    missing_id_count = 0
    ambiguous_ids: set[str] = set()
    for record in data["cases"]:
        decision_no = text(record.get("decision_no"), "")
        if not decision_no:
            missing_id_count += 1
            continue
        if decision_no in ambiguous_ids:
            duplicate_count += 1
            continue
        if decision_no in keyed:
            duplicate_count += 1
            keyed.pop(decision_no)
            ambiguous_ids.add(decision_no)
            continue
        keyed[decision_no] = record
    return keyed, data, len(data["cases"]), duplicate_count, missing_id_count


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_date(value: Any) -> str:
    value = text(value, "")
    if not value:
        return ""
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").date().isoformat()
    except ValueError:
        return ""


def extract_regulations(value: Any) -> list[str]:
    source = text(value, "")
    found: list[str] = []
    for article, paragraph, item in REGULATION_RE.findall(source):
        label = f"제{article}조"
        if paragraph:
            label += f" 제{paragraph}항"
        if item:
            label += f" 제{item}호"
        if label not in found:
            found.append(label)
    return found


def split_issue_tags(value: Any) -> list[str]:
    source = text(value, "")
    if not source:
        return []
    parts = re.split(r"[,，;；、|/]+", source)
    result: list[str] = []
    for part in parts:
        tag = re.sub(r"\s+", " ", part).strip(" .·")
        if tag and tag not in result:
            result.append(tag)
    return result


def write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def frequency(rows: list[dict[str, Any]], field: str) -> list[dict[str, Any]]:
    counts = Counter(text(row.get(field)) for row in rows)
    denominator = len(rows)
    return [
        {
            "field": field,
            "value": value,
            "count": count,
            "denominator": denominator,
            "share_percent": round(count * 100 / denominator, 2) if denominator else "",
        }
        for value, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]


def add_check(
    checks: list[dict[str, Any]], code: str, observed: Any, expected: Any,
    status: str, note: str,
) -> None:
    checks.append({
        "check": code,
        "status": status,
        "observed": observed,
        "expected": expected,
        "note": note,
    })


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(
        description="방송심의 사례 JSON/HTML을 읽어 빈도·교차표·추세·관계망 결과를 만듭니다."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=repo_root / "index.html",
        help="const D= 데이터가 든 HTML 또는 cases 배열이 든 JSON",
    )
    parser.add_argument(
        "--web-data",
        type=Path,
        default=None,
        help="선택 사항: 방심위_93건_웹연결데이터.json",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "output",
        help="CSV와 요약 JSON을 저장할 폴더",
    )
    args = parser.parse_args()

    if not args.input.is_file():
        parser.error(f"입력 파일을 찾을 수 없습니다: {args.input}")
    if args.web_data is not None and not args.web_data.is_file():
        parser.error(f"회차별 웹 연결 파일을 찾을 수 없습니다: {args.web_data}")

    try:
        data, _ = read_json_or_html(args.input)
        (
            web_by_id, web_data, web_record_count,
            web_duplicate_count, web_missing_id_count,
        ) = read_web_data(args.web_data)
    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"입력 오류: {error}", file=sys.stderr)
        return 2

    raw_cases = data["cases"]
    case_rows: list[dict[str, Any]] = []
    member_rows: list[dict[str, Any]] = []
    episode_rows: list[dict[str, Any]] = []
    source_link_rows: list[dict[str, Any]] = []
    search_rows: list[dict[str, Any]] = []
    issue_rows: list[dict[str, Any]] = []
    rule_rows: list[dict[str, Any]] = []
    network_nodes: dict[str, dict[str, str]] = {}
    network_edges: dict[tuple[str, str, str, str], dict[str, str]] = {}
    checks: list[dict[str, Any]] = []

    def add_node(node_id: str, node_type: str, label: str) -> None:
        network_nodes.setdefault(
            node_id, {"node_id": node_id, "node_type": node_type, "label": label}
        )

    def add_edge(
        source: str, target: str, relation: str, value: str,
        source_field: str, record_id: str,
    ) -> None:
        add_node(source, source.split(":", 1)[0], source.split(":", 1)[-1])
        add_node(target, target.split(":", 1)[0], target.split(":", 1)[-1])
        key = (source, target, relation, value)
        network_edges.setdefault(key, {
            "source_id": source,
            "target_id": target,
            "relation": relation,
            "value": value,
            "source_field": source_field,
            "record_id": record_id,
        })

    seen_ids: list[str] = []
    source_status_mismatches = 0

    for raw in raw_cases:
        base = raw.get("b") or raw.get("initial_record_and_case_data") or {}
        decision_no = text(raw.get("id") or base.get("의결번호"), "")
        seen_ids.append(decision_no)
        web_case = web_by_id.get(decision_no, {})

        decision_date = parse_date(base.get("의결일"))
        institution = text(base.get("심의기관"))
        broadcaster = text(base.get("방송사"))
        program = text(base.get("프로그램"))
        original_sanction = text(base.get("최초 제재"))
        latest_result = text(base.get("최신 확인 심의 결과"))
        scope_class = text(base.get("취소 목록 구분"))
        source_status = text(
            (web_case.get("overall_source_status") or raw.get("status"))
            if web_case else raw.get("status")
        )
        if web_case and text(raw.get("status")) != source_status:
            source_status_mismatches += 1

        court = raw.get("court") or {}
        court_case_no = text(base.get("법원 사건번호") or court.get("case_number"), "")
        court_reason = text(base.get("대표 취소 사유") or court.get("baseline_reason"), "")
        regulations = extract_regulations(base.get("적용 심의규정"))
        issue_tags = split_issue_tags(base.get("실질 쟁점"))
        decision_month = decision_date[:7] if decision_date else ""

        web_episodes = web_case.get("broadcast_items", []) if web_case else []
        if web_case:
            episode_count = len(web_episodes)
        else:
            episode_count = len(raw.get("media") or [])

        case_rows.append({
            "decision_no": decision_no,
            "decision_date": decision_date,
            "decision_month": decision_month,
            "institution": institution,
            "broadcaster": broadcaster,
            "program": program,
            "original_sanction": original_sanction,
            "latest_confirmed_result": latest_result,
            "cancellation_list_class": scope_class,
            "court_case_no": court_case_no,
            "court_reason": court_reason,
            "case_source_status": source_status,
            "audit8_status": text(raw.get("audit8_status")),
            "broadcast_episode_count": episode_count,
            "regulations": " | ".join(regulations),
            "issue_tags": " | ".join(issue_tags),
        })

        case_node = f"case:{decision_no}"
        add_node(case_node, "case", decision_no)
        for node_type, value, relation, source_field in [
            ("institution", institution, "reviewed_by", "b.심의기관"),
            ("broadcaster", broadcaster, "broadcast_by", "b.방송사"),
            ("program", program, "in_program", "b.프로그램"),
            ("sanction", original_sanction, "initial_sanction", "b.최초 제재"),
            ("result", latest_result, "latest_confirmed_result", "b.최신 확인 심의 결과"),
        ]:
            if value and value != "미기재":
                add_edge(
                    case_node, f"{node_type}:{value}", relation, value,
                    source_field, decision_no,
                )
        if court_case_no:
            add_edge(
                case_node, f"court_case:{court_case_no}", "linked_court_case",
                court_reason, "b.법원 사건번호/court.case_number", decision_no,
            )
        if court_reason and scope_class == "취소 목록":
            add_edge(
                case_node, f"court_reason:{court_reason}", "recorded_court_reason",
                court_reason, "b.대표 취소 사유", decision_no,
            )

        for rule in regulations:
            rule_rows.append({"decision_no": decision_no, "regulation": rule})
            add_edge(
                case_node, f"regulation:{rule}", "applies_regulation",
                rule, "b.적용 심의규정", decision_no,
            )
        for tag in issue_tags:
            issue_rows.append({"decision_no": decision_no, "issue_tag": tag})
            add_edge(
                case_node, f"issue:{tag}", "classified_issue",
                tag, "b.실질 쟁점", decision_no,
            )

        # member_status는 재임 여부·불참·확인 상태를 포함한다.
        # 실제 의견만 의견 비율의 분모와 위원 의견망에 포함한다.
        vote_record = raw.get("vote") or {}
        statuses = raw.get("member_status") or vote_record.get("votes", {})
        vote_source = text(vote_record.get("source"))
        vote_page = text(vote_record.get("page"))
        for member, opinion in statuses.items():
            member_name = text(member)
            opinion = text(opinion)
            recorded = opinion not in NO_OPINION
            member_rows.append({
                "decision_no": decision_no,
                "institution": institution,
                "member": member_name,
                "status": opinion,
                "opinion_recorded": recorded,
                "legal_sanction": opinion in LEGAL_SANCTIONS,
                "evidence_source": vote_source,
                "evidence_page": vote_page,
            })
            if recorded:
                add_edge(
                    case_node, f"member:{member_name}", "recorded_member_opinion",
                    opinion, "member_status/vote.votes", decision_no,
                )

        if web_case:
            for fallback_index, episode in enumerate(web_episodes, 1):
                index = text(episode.get("episode_index"), str(fallback_index))
                episode_id = f"episode:{decision_no}:{index}"
                episode_status = text(
                    episode.get("source_status") or episode.get("status")
                )
                episode_rows.append({
                    "decision_no": decision_no,
                    "episode_index": index,
                    "broadcast_date": parse_date(episode.get("broadcast_date")),
                    "program": text(episode.get("program") or program),
                    "broadcast_title": text(episode.get("broadcast_title")),
                    "episode_source_status": episode_status,
                })
                add_node(episode_id, "episode", f"{decision_no} / {index}")
                add_edge(
                    case_node, episode_id, "has_broadcast_episode",
                    episode_status, "web_data.broadcast_items", decision_no,
                )
                for source_field, classification in [
                    ("target_broadcast_sources", "대상 방송 원본"),
                    ("related_non_target_sources", "비대상 관련 자료"),
                    ("unverified_candidates", "미검증 후보"),
                ]:
                    sources = episode.get(source_field) or []
                    if not isinstance(sources, list):
                        sources = [sources]
                    for source in sources:
                        source = source if isinstance(source, dict) else {"title": source}
                        source_link_rows.append({
                            "decision_no": decision_no,
                            "episode_index": index,
                            "classification": classification,
                            "source_field": source_field,
                            "title": text(source.get("title")),
                            "url": text(source.get("url")),
                            "kind": text(source.get("kind")),
                            "source_status": text(source.get("source_status")),
                            "verification": text(source.get("verification")),
                            "seek_seconds": text(source.get("seek_seconds")),
                            "timestamp_url": text(source.get("timestamp_url")),
                        })
                for search in episode.get("search_history") or []:
                    search_rows.append({
                        "decision_no": decision_no,
                        "scope": "방송 회차",
                        "episode_index": index,
                        "round": text(search.get("round")),
                        "query": text(search.get("query")),
                        "result_count": text(search.get("result_count")),
                        "hit_count": len(search.get("hits") or []),
                        "tool_error": text(search.get("tool_error"), ""),
                    })
            for search in web_case.get("case_search_history") or []:
                search_rows.append({
                    "decision_no": decision_no,
                    "scope": "의결번호",
                    "episode_index": "",
                    "round": text(search.get("round")),
                    "query": text(search.get("query")),
                    "result_count": text(search.get("result_count")),
                    "hit_count": len(search.get("hits") or []),
                    "tool_error": text(search.get("tool_error"), ""),
                })

    # 유일 ID를 자동 삭제하지 않고 중복 건수만 기록한다.
    duplicate_count = len(seen_ids) - len(set(seen_ids))
    missing_id_count = sum(not value for value in seen_ids)
    invalid_date_count = sum(not row["decision_date"] for row in case_rows)
    cancellation_rows = [row for row in case_rows if row["cancellation_list_class"] == "취소 목록"]
    cancellation_missing_reason = sum(
        not row["court_reason"] or row["court_reason"] == "미기재"
        for row in cancellation_rows
    )

    add_check(
        checks, "relation_case_count", len(raw_cases), "기준 사례 수 93",
        "확인" if len(raw_cases) == 93 else "검토",
        "입력 HTML/JSON의 cases 배열 행 수",
    )
    add_check(
        checks, "duplicate_decision_no", duplicate_count, 0,
        "통과" if duplicate_count == 0 else "검토",
        "중복 행은 임의 삭제하지 않고 원본 확인 대상으로 남김",
    )
    add_check(
        checks, "missing_decision_no", missing_id_count, 0,
        "통과" if missing_id_count == 0 else "검토",
        "사례 식별자 누락 건수",
    )
    add_check(
        checks, "invalid_decision_date", invalid_date_count, 0,
        "통과" if invalid_date_count == 0 else "검토",
        "의결일을 YYYY-MM-DD로 읽지 못한 건수",
    )
    for field in [
        "institution", "broadcaster", "program", "original_sanction",
        "latest_confirmed_result",
    ]:
        missing_count = sum(row[field] == "미기재" for row in case_rows)
        add_check(
            checks, f"missing_{field}", missing_count, 0,
            "통과" if missing_count == 0 else "검토",
            "핵심 분석 열의 결측 건수",
        )
    add_check(
        checks, "cancellation_list_count", len(cancellation_rows), "원자료 표시값",
        "정보", "취소 목록 구분 열의 행 수이며 판결문 내용의 자동 재판정이 아님",
    )
    add_check(
        checks, "cancellation_reason_missing", cancellation_missing_reason, 0,
        "정보" if cancellation_missing_reason == 0 else "검토",
        "취소 목록으로 분류된 사례 중 대표 취소 사유가 비어 있는 행",
    )

    if args.web_data is not None:
        web_ids = list(web_by_id)
        overlap = set(seen_ids) & set(web_ids)
        add_check(
            checks, "web_data_case_count", web_record_count, len(raw_cases),
            "확인" if web_record_count == len(raw_cases) else "검토",
            "회차별 웹 연결 파일의 원본 행 수",
        )
        add_check(
            checks, "web_duplicate_decision_no", web_duplicate_count, 0,
            "통과" if web_duplicate_count == 0 else "검토",
            "중복 의결번호는 대조에서 제외하고 자동 병합하지 않음",
        )
        add_check(
            checks, "web_missing_decision_no", web_missing_id_count, 0,
            "통과" if web_missing_id_count == 0 else "검토",
            "회차별 웹 연결 자료의 식별자 누락 행",
        )
        add_check(
            checks, "cross_file_id_overlap", len(overlap), len(set(seen_ids)),
            "통과" if len(overlap) == len(set(seen_ids)) else "검토",
            "두 입력 파일에서 일치한 의결번호 수",
        )
        add_check(
            checks, "relation_only_decision_no", len(set(seen_ids) - set(web_ids)), 0,
            "통과" if set(seen_ids) <= set(web_ids) else "검토",
            "관계망 입력에만 존재하는 의결번호 수",
        )
        add_check(
            checks, "case_source_status_mismatch", source_status_mismatches, 0,
            "정보" if source_status_mismatches == 0 else "검토",
            "HTML과 웹 연결 파일의 사례 단위 원본 확보 상태 차이",
        )
        add_check(
            checks, "web_only_decision_no", len(set(web_ids) - set(seen_ids)), 0,
            "통과" if set(web_ids) <= set(seen_ids) else "검토",
            "웹 연결 입력에만 존재하는 의결번호 수",
        )

    categorical_fields = [
        "institution", "broadcaster", "original_sanction",
        "latest_confirmed_result", "cancellation_list_class",
        "court_reason", "case_source_status",
    ]
    summary_frequency: list[dict[str, Any]] = []
    for field in categorical_fields:
        summary_frequency.extend(frequency(case_rows, field))

    crosstab_rows: list[dict[str, Any]] = []
    for row_field, col_field in [
        ("institution", "original_sanction"),
        ("institution", "latest_confirmed_result"),
        ("institution", "case_source_status"),
    ]:
        grouped: dict[tuple[str, str], int] = Counter(
            (text(row.get(row_field)), text(row.get(col_field)))
            for row in case_rows
        )
        row_totals = Counter(text(row.get(row_field)) for row in case_rows)
        for (row_value, col_value), count in sorted(grouped.items()):
            crosstab_rows.append({
                "row_field": row_field,
                "row_value": row_value,
                "column_field": col_field,
                "column_value": col_value,
                "count": count,
                "row_denominator": row_totals[row_value],
                "row_percent": round(count * 100 / row_totals[row_value], 2) if row_totals[row_value] else "",
            })

    monthly: dict[tuple[str, str], int] = Counter(
        (row["decision_month"], row["institution"])
        for row in case_rows if row["decision_month"]
    )
    month_totals = Counter()
    for (month, _), count in monthly.items():
        month_totals[month] += count
    timeline_rows = [
        {"decision_month": month, "institution": institution, "case_count": count}
        for (month, institution), count in sorted(monthly.items())
    ]
    for row in timeline_rows:
        row["all_institutions_month_total"] = month_totals[row["decision_month"]]

    rule_counts = Counter(row["regulation"] for row in rule_rows)
    rule_frequency = [
        {
            "regulation": rule,
            "case_count": count,
            "case_denominator": len(case_rows),
            "case_share_percent": round(count * 100 / len(case_rows), 2) if case_rows else "",
        }
        for rule, count in sorted(rule_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    tag_counts = Counter(row["issue_tag"] for row in issue_rows)
    tag_frequency = [
        {
            "issue_tag": tag,
            "case_count": count,
            "case_denominator": len(case_rows),
            "case_share_percent": round(count * 100 / len(case_rows), 2) if case_rows else "",
        }
        for tag, count in sorted(tag_counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    case_tags: dict[str, list[str]] = defaultdict(list)
    for row in issue_rows:
        case_tags[row["decision_no"]].append(row["issue_tag"])
    tag_pairs: Counter[tuple[str, str]] = Counter()
    for tags in case_tags.values():
        tag_pairs.update(itertools.combinations(sorted(set(tags)), 2))
    tag_cooccurrence = [
        {"issue_tag_a": pair[0], "issue_tag_b": pair[1], "shared_case_count": count}
        for pair, count in sorted(tag_pairs.items(), key=lambda item: (-item[1], item[0]))
    ]

    member_counts: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    for row in member_rows:
        member_counts[(row["institution"], row["member"])][row["status"]] += 1
    member_summary = []
    for (institution, member), counts in sorted(member_counts.items()):
        opinion_count = sum(count for status, count in counts.items() if status not in NO_OPINION)
        legal_count = sum(count for status, count in counts.items() if status in LEGAL_SANCTIONS)
        member_summary.append({
            "institution": institution,
            "member": member,
            "confirmed_opinion_count": opinion_count,
            "legal_sanction_opinion_count": legal_count,
            "legal_sanction_share_percent": round(legal_count * 100 / opinion_count, 2) if opinion_count else "",
            "no_participation_count": counts["미참여"],
            "unconfirmed_count": counts["미확인"] + counts["미기재"],
            "outside_term_count": counts["재임 기간 외"],
            "term_conflict_count": counts["재임 정보 충돌"],
        })

    edge_rows = list(network_edges.values())
    degree_in: Counter[str] = Counter()
    degree_out: Counter[str] = Counter()
    for edge in edge_rows:
        degree_out[edge["source_id"]] += 1
        degree_in[edge["target_id"]] += 1
    node_rows = []
    for node_id, node in sorted(network_nodes.items()):
        node_rows.append({
            **node,
            "in_degree": degree_in[node_id],
            "out_degree": degree_out[node_id],
            "degree": degree_in[node_id] + degree_out[node_id],
        })

    output = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "case_level.csv", case_rows, [
        "decision_no", "decision_date", "decision_month", "institution",
        "broadcaster", "program", "original_sanction",
        "latest_confirmed_result", "cancellation_list_class", "court_case_no",
        "court_reason", "case_source_status", "audit8_status",
        "broadcast_episode_count", "regulations", "issue_tags",
    ])
    write_csv(output / "frequency_summary.csv", summary_frequency, [
        "field", "value", "count", "denominator", "share_percent",
    ])
    write_csv(output / "crosstab_institution.csv", crosstab_rows, [
        "row_field", "row_value", "column_field", "column_value",
        "count", "row_denominator", "row_percent",
    ])
    write_csv(output / "decision_monthly_trend.csv", timeline_rows, [
        "decision_month", "institution", "case_count", "all_institutions_month_total",
    ])
    write_csv(output / "regulation_frequency.csv", rule_frequency, [
        "regulation", "case_count", "case_denominator", "case_share_percent",
    ])
    write_csv(output / "issue_tag_frequency.csv", tag_frequency, [
        "issue_tag", "case_count", "case_denominator", "case_share_percent",
    ])
    write_csv(output / "issue_tag_cooccurrence.csv", tag_cooccurrence, [
        "issue_tag_a", "issue_tag_b", "shared_case_count",
    ])
    write_csv(output / "member_opinions.csv", member_rows, [
        "decision_no", "institution", "member", "status", "opinion_recorded",
        "legal_sanction", "evidence_source", "evidence_page",
    ])
    write_csv(output / "member_summary.csv", member_summary, [
        "institution", "member", "confirmed_opinion_count", "legal_sanction_opinion_count",
        "legal_sanction_share_percent", "no_participation_count",
        "unconfirmed_count", "outside_term_count", "term_conflict_count",
    ])
    write_csv(output / "network_nodes.csv", node_rows, [
        "node_id", "node_type", "label", "in_degree", "out_degree", "degree",
    ])
    write_csv(output / "network_edges.csv", edge_rows, [
        "source_id", "target_id", "relation", "value", "source_field", "record_id",
    ])
    write_csv(output / "data_quality_checks.csv", checks, [
        "check", "status", "observed", "expected", "note",
    ])
    if args.web_data is not None:
        write_csv(output / "episode_source_status.csv", episode_rows, [
            "decision_no", "episode_index", "broadcast_date", "program",
            "broadcast_title", "episode_source_status",
        ])
        write_csv(output / "broadcast_sources.csv", source_link_rows, [
            "decision_no", "episode_index", "classification", "source_field",
            "title", "url", "kind", "source_status", "verification",
            "seek_seconds", "timestamp_url",
        ])
        write_csv(output / "web_search_history.csv", search_rows, [
            "decision_no", "scope", "episode_index", "round", "query",
            "result_count", "hit_count", "tool_error",
        ])
        research_process = {
            "generated_on": web_data.get("generated_on"),
            "scope": web_data.get("scope"),
            "search_execution": web_data.get("search_execution"),
            "episode_status_counts_as_supplied": web_data.get("episode_status_counts"),
            "case_status_counts_as_supplied": web_data.get("case_status_counts"),
            "limitations": web_data.get("limitations"),
            "audit_correction": web_data.get("audit_correction"),
            "case_search_log_rows": sum(
                len(case.get("case_search_history") or [])
                for case in web_data.get("cases", [])
            ),
            "episode_search_log_rows": sum(
                len(episode.get("search_history") or [])
                for case in web_data.get("cases", [])
                for episode in case.get("broadcast_items", [])
            ),
            "source_link_rows": len(source_link_rows),
        }
        (output / "web_research_process.json").write_text(
            json.dumps(research_process, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    manifest = {
        "pipeline_version": PIPELINE_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "primary_input": {
            "path": str(args.input),
            "sha256": sha256(args.input),
            "embedded_data_version": data.get("version"),
        },
        "web_data_input": (
            {"path": str(args.web_data), "sha256": sha256(args.web_data)}
            if args.web_data is not None else None
        ),
        "case_count": len(case_rows),
        "episode_count": len(episode_rows) if args.web_data is not None else None,
        "methods": [
            "데이터 정제 및 결측·중복 점검",
            "빈도분석 및 그룹별 집계",
            "심의기관별 교차표",
            "의결 월별 추세 집계",
            "규정 조항 및 실질 쟁점 태그 빈도",
            "사례-기관-방송사-프로그램-위원-법원-규정 이종 관계망과 차수 집계",
            "회차별 출처 후보 분류와 검색 이력 보존(웹 연결 파일 입력 시)",
            "두 입력 자료의 의결번호·원본 상태 교차검증(웹 연결 파일 입력 시)",
        ],
        "limitations": [
            "분석은 입력된 93건 사례 범위의 기술 통계이며 전체 방송심의 모집단을 대표한다고 보지 않음",
            "결측값은 대체하지 않음",
            "관계망 차수는 연결 빈도이며 영향력이나 인과관계로 해석하지 않음",
            "취소 목록·대표 취소 사유는 원자료 입력값을 집계하며 판결문을 자동 재판정하지 않음",
        ],
    }
    (output / "run_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    institution_counts = Counter(row["institution"] for row in case_rows)
    status_counts = Counter(row["case_source_status"] for row in case_rows)
    print(f"사례 {len(case_rows)}건 분석 완료")
    print("심의기관:", " / ".join(f"{k} {v}건" for k, v in sorted(institution_counts.items())))
    print("사례별 원본 상태:", " / ".join(f"{k} {v}건" for k, v in sorted(status_counts.items())))
    if args.web_data is not None:
        episode_counts = Counter(row["episode_source_status"] for row in episode_rows)
        print(f"방송 회차 {len(episode_rows)}건:", " / ".join(
            f"{k} {v}건" for k, v in sorted(episode_counts.items())
        ))
    print(f"결과 저장 위치: {output.resolve()}")
    print("원자료를 변경하거나 외부 사이트를 호출하지 않았습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

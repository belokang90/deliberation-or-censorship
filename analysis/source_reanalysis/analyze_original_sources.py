#!/usr/bin/env python3
"""Reanalyze the 93-case scope from original PDF sources only.

This script never reads the old v9 HTML, embedded JSON, or transfer/*.txt chunks.
"""
from __future__ import annotations

import argparse
import csv
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import fitz

CASE_RE = re.compile(r"20\d{2}-(?:총선-)?\d{2}-\d{4}")
COURT_RE = re.compile(r"20\d{2}(?:구합|누)\d+")
RULE_RE = re.compile(r"선거방송심의에관한특별규정|방송심의에관한규정")
ARTICLE_RE = re.compile(r"제(\d{1,2})조(?:\(([^)]{1,60})\))?(?:제?(\d{1,2})항)?")
RESULTS = [
    ("관계자에대한징계", "관계자 징계"),
    ("과징금", "과징금"),
    ("경고", "경고"),
    ("주의", "주의"),
]
ELECTION_RESULTS = [
    "관계자에대한징계", "경고", "주의", "권고", "의견제시", "문제없음", "행정지도"
]

# These joins were confirmed by matching the judgment's program and broadcast date
# to the official deliberation record. Docket numbers are not deliberation IDs.
CONFIRMED_CROSSWALK = {
    "2024구합60473": ("2023-총선-02-0005", "MBC 뉴스하이킥; 2023-12-13 방송"),
    "2024구합56269": ("2023-23-0187", "JTBC 뉴스룸; 2022-02-21·2022-02-28 방송"),
    "2024구합56245": ("2023-23-0183", "MBC PD수첩; 2022-03-08 방송"),
    "2024구합56276": ("2023-23-0188", "JTBC 뉴스룸; 2022-03-07 방송"),
    "2024구합56870": ("2023-23-0189", "YTN 뉴스가 있는 저녁; 2022-03-07 방송"),
    "2024구합70401": ("2024-05-0019", "MBC 뉴스데스크; 2023-10-03 방송"),
    "2024구합56283": ("2023-23-0182", "MBC 뉴스데스크; 2022-03-07 방송"),
    "2024구합72711": ("2024-총선-12-0091", "대전MBC 뉴스데스크; 2024-01-31·2024-02-01 방송"),
}

CATEGORY_INFO = {
    "회의록": ("방심위 전체회의 발언 기록", "위원·담당자의 발언과 전체회의 안건 논의 흐름"),
    "회의록_소위": ("방송심의소위원회 발언 기록", "전체회의 전 단계에서 방송 안건을 검토한 소위원회 발언"),
    "의결서_전체회의": ("방심위 전체회의 심의의결서", "일반 방송심의 안건의 공식 의결 결과와 의결일"),
    "의결서_종편": ("종합편성·보도채널 의결 자료", "프로그램별 방송 내용·관련 조항·의결 결과"),
    "의결서_지상파": ("지상파 방송 의결 자료", "프로그램별 방송 내용·관련 조항·의결 결과"),
    "판결_30건": ("법원 판결문", "제재처분 취소 소송의 법원 사건번호·선고일·판결 내용"),
    "총선_회순": ("선거방송심의위원회 회순", "선거방송 안건의 회의 순서와 상정 맥락"),
    "총선_회의록": ("선거방송심의위원회 회의록", "선거방송 심의위원의 발언과 논의 경과"),
    "총선_의결자료": ("선거방송심의위원회 의결 자료", "의결사례 요약, 제재조치 의결서, 재심 의결서"),
}

KIND_INFO = {
    "plenary_minutes": ("방심위 전체회의 발언 기록", "위원·담당자의 발언과 전체회의 안건 논의 흐름"),
    "subcommittee_minutes": ("방송심의소위원회 발언 기록", "전체회의 전 단계에서 방송 안건을 검토한 소위원회 발언"),
    "plenary_resolution": ("방심위 전체회의 심의의결서", "일반 방송심의 안건의 공식 의결 결과와 의결일"),
    "regular_detail": ("지상파·종편 월별/개별 의결 자료", "프로그램별 방송 내용·관련 조항·의결 결과"),
    "judgment": ("법원 판결문", "제재처분 취소 소송의 법원 사건번호·선고일·판결 내용"),
    "election_agenda": ("선거방송심의위원회 회순", "선거방송 안건의 회의 순서와 상정 맥락"),
    "election_minutes": ("선거방송심의위원회 회의록", "선거방송 안건에 대한 위원 논의 경과"),
    "election_digest": ("선거방송심의위원회 심의의결 사례집", "표본 사건의 의결 결과·의결일·관련 조항"),
    "election_material": ("선거방송심의위원회 의결 자료", "의결 현황, 제재조치 의결서, 재심 의결서"),
    "unclassified": ("분류 확인이 필요한 PDF", "폴더명과 파일명을 확인해 문서 종류를 지정해야 함"),
}

FOLDER_KIND = {
    "회의록": "plenary_minutes",
    "회의록_소위": "subcommittee_minutes",
    "의결서_전체회의": "plenary_resolution",
    "의결서_지상파": "regular_detail",
    "의결서_종편": "regular_detail",
    "판결_30건": "judgment",
    "총선_회순": "election_agenda",
    "총선_회의록": "election_minutes",
    "총선_의결자료": "election_material",
}


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFC", value)
    value = value.replace("\x02", "-")
    value = re.sub(r"\s+", "", value)
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "-", value)
    value = re.sub(r"-+", "-", value)
    return value.replace("ㆍ", "·").replace("ᆞ", "·")


def classify_pdf(path: Path) -> str:
    joined = "/".join(path.parts)
    stem = path.stem
    for folder, kind in FOLDER_KIND.items():
        if folder in joined:
            if folder == "총선_의결자료":
                if "붙임2" in stem or "심의의결사례" in stem:
                    return "election_digest"
                return "election_material"
            return kind
    if "붙임2" in stem or "심의의결사례" in stem:
        return "election_digest"
    if "판결" in stem or COURT_RE.search(stem):
        return "judgment"
    if "소위" in stem or "소위원회" in stem:
        return "subcommittee_minutes"
    if "회순" in stem:
        return "election_agenda"
    if "총선" in stem and "회의록" in stem:
        return "election_minutes"
    if "발언내용" in stem or "전체회의" in stem and "발언" in stem:
        return "plenary_minutes"
    if "개별 심의의결서" in stem or "부문 의결서" in stem or "월별" in stem or "심의의결 현황" in stem:
        return "regular_detail"
    if "전체회의 심의의결" in stem:
        return "plenary_resolution"
    return "unclassified"


def read_pdf(path: Path) -> tuple[str, str]:
    try:
        with fitz.open(path) as pdf:
            raw = "\n".join(page.get_text("text") for page in pdf)
        return raw, ""
    except Exception as exc:
        return "", "PDF 읽기 실패: " + str(exc)


def read_scope(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows or "case_id" not in rows[0]:
        raise ValueError("scope CSV에 case_id 열이 필요합니다.")
    return rows


def csv_write(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def case_match(case_id: str, normalized: str) -> str:
    if case_id in normalized:
        return "정확일치"
    match = re.fullmatch(r"(20\d{2}-(?:총선-)?\d{2}-)(\d{4})", case_id)
    if not match:
        return ""
    prefix, number = match.group(1), int(match.group(2))
    expression = re.compile(
        re.escape(prefix) + r"(\d{4})호?(?:~|～|–|—|부터|에서)"
        + r"(?:" + re.escape(prefix) + r")?(\d{4})호?"
    )
    for item in expression.finditer(normalized):
        if int(item.group(1)) <= number <= int(item.group(2)):
            return "범위포함"
    return ""


def outcome_candidates(case_id: str, normalized: str) -> list[dict]:
    match = re.fullmatch(r"(20\d{2}-(?:총선-)?\d{2}-)(\d{4})", case_id)
    if not match:
        return []
    prefix, number = match.group(1), int(match.group(2))
    candidates = []
    position = normalized.find(case_id)
    while position >= 0:
        window = normalized[position:position + 700]
        found = [(window.find(term), label) for term, label in RESULTS if window.find(term) >= 0]
        if found:
            candidates.append({"position": position, "span": 0, "kind": "정확번호", "result": min(found)[1]})
        position = normalized.find(case_id, position + 1)

    expression = re.compile(
        re.escape(prefix) + r"(\d{4})호?(?:~|～|–|—|부터|에서)"
        + r"(?:" + re.escape(prefix) + r")?(\d{4})호?"
    )
    for item in expression.finditer(normalized):
        first, last = int(item.group(1)), int(item.group(2))
        if not first <= number <= last:
            continue
        window = normalized[item.start():item.start() + 700]
        found = [(window.find(term), label) for term, label in RESULTS if window.find(term) >= 0]
        if found:
            candidates.append({
                "position": item.start(), "span": last - first,
                "kind": "번호범위", "result": min(found)[1]
            })
    return sorted(candidates, key=lambda row: (row["span"], row["position"]))


def filename_date(path: Path) -> str:
    match = re.search(r"\((\d{6})\)", path.name)
    if not match:
        return ""
    value = match.group(1)
    year = "20" + value[:2]
    return "{}-{}-{}".format(year, value[2:4], value[4:6])


def record_chunk(case_id: str, normalized: str, election: bool = False) -> str:
    start = normalized.find(case_id)
    if start < 0:
        return ""
    expression = CASE_RE if election else CASE_RE
    following = expression.search(normalized, start + len(case_id))
    return normalized[start:following.start() if following else len(normalized)]


def extract_regulations(text: str) -> list[dict[str, str]]:
    markers = list(RULE_RE.finditer(text))
    found = {}
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else min(len(text), marker.end() + 1000)
        segment = text[marker.end():end]
        rule = "선거방송심의 특별규정" if marker.group(0).startswith("선거") else "방송심의 규정"
        for article in ARTICLE_RE.finditer(segment):
            number, title, paragraph = article.groups()
            key = (rule, number, paragraph or "")
            display = "제{}조{}".format(number, "({})".format(title) if title else "")
            if paragraph:
                display += " 제{}항".format(paragraph)
            found[key] = {"rule_name": rule, "provision": display, "key": "|".join(key)}
    return list(found.values())


def dump_analysis(source_dir: Path, scope_path: Path, out_dir: Path) -> None:
    scope = read_scope(scope_path)
    case_ids = [row["case_id"].strip() for row in scope]
    if len(case_ids) != len(set(case_ids)):
        raise ValueError("scope CSV의 case_id가 중복됩니다.")

    documents = []
    for path in sorted(source_dir.rglob("*.pdf")):
        raw, error = read_pdf(path)
        documents.append({
            "path": path,
            "title": path.name,
            "kind": classify_pdf(path),
            "raw": raw,
            "norm": normalize_text(raw),
            "error": error,
        })

    by_kind = defaultdict(list)
    for document in documents:
        by_kind[document["kind"]].append(document)

    inventory = []
    for document in documents:
        matched = []
        exact = ranges = 0
        for case_id in case_ids:
            hit = case_match(case_id, document["norm"])
            if hit:
                matched.append(case_id)
                exact += hit == "정확일치"
                ranges += hit == "범위포함"
        docket_match = COURT_RE.search(document["norm"])
        docket = docket_match.group(0) if docket_match else ""
        inventory.append({
            "file_title": document["title"],
            "document_group": KIND_INFO.get(document["kind"], (document["kind"], ""))[0],
            "source_category": document["kind"],
            "what_it_is": KIND_INFO.get(document["kind"], ("", "원자료 PDF"))[1],
            "scope_case_ids_matched": len(matched),
            "exact_id_matches": exact,
            "range_matches": ranges,
            "court_docket_number": docket,
            "pdf_text_extraction": "완료" if document["norm"] else "텍스트 없음/추출 확인 필요",
        })

    resolution_rows = []
    for case in scope:
        case_id = case["case_id"].strip()
        group = case.get("case_group", "")
        if "총선" in case_id:
            digest = next(iter(by_kind["election_digest"]), None)
            chunk = record_chunk(case_id, digest["norm"], election=True) if digest else ""
            dates = re.findall(r"20\d{2}-\d{2}-\d{2}", chunk)
            result_hits = []
            for term in ELECTION_RESULTS:
                result_hits.extend((match.start(), term) for match in re.finditer(re.escape(term), chunk))
            result_hits.sort()
            result = result_hits[-1][1] if result_hits else ""
            resolution_rows.append({
                "case_id": case_id, "case_group": group or "선거방송심의",
                "decision_date": dates[0] if dates else "",
                "disposition": "관계자 징계" if result == "관계자에대한징계" else result,
                "evidence_source": digest["title"] if digest else "",
                "match_type": "사건번호 직접" if chunk else "미확인",
                "source_method": "선거 심의의결 사례집",
            })
            continue

        candidates = []
        for document in by_kind["plenary_resolution"]:
            for candidate in outcome_candidates(case_id, document["norm"]):
                candidates.append((candidate, document))
        candidates.sort(key=lambda pair: (pair[0]["span"], pair[0]["position"]))
        selected = candidates[0] if candidates else None
        result = selected[0]["result"] if selected else ""
        source = selected[1] if selected else None
        resolution_rows.append({
            "case_id": case_id, "case_group": group or "일반 방송심의",
            "decision_date": filename_date(source["path"]) if source else "",
            "disposition": result,
            "evidence_source": source["title"] if source else "",
            "match_type": selected[0]["kind"] if selected else "미확인",
            "source_method": "전체회의 의결서",
        })

    coverage_rows = []
    for case in scope:
        case_id = case["case_id"].strip()
        is_election = "총선" in case_id
        matched = {}
        for kind in ("plenary_resolution", "plenary_minutes", "subcommittee_minutes",
                     "regular_detail", "election_digest", "election_minutes", "election_agenda"):
            hits = [case_match(case_id, doc["norm"]) for doc in by_kind[kind]]
            hits = [hit for hit in hits if hit]
            matched[kind] = "정확일치" if "정확일치" in hits else ("범위포함" if hits else "미확인")

        resolution_doc = next((doc for doc in by_kind["plenary_resolution"]
                               if case_match(case_id, doc["norm"])), None)
        meeting_date = filename_date(resolution_doc["path"]) if resolution_doc else ""
        same_session = bool(meeting_date and any(
            meeting_date in doc["title"] for doc in by_kind["plenary_minutes"]
        ))
        linked = CONFIRMED_CROSSWALK
        docket = next((number for number, data in linked.items() if data[0] == case_id), "")
        coverage_rows.append({
            "case_id": case_id,
            "case_group": case.get("case_group", ""),
            "full_meeting_resolution_match": "해당없음" if is_election else matched["plenary_resolution"],
            "full_meeting_minutes_case_number_match": "해당없음" if is_election else matched["plenary_minutes"],
            "full_meeting_minutes_same_session_link": "해당없음" if is_election else ("확인" if same_session else "미확인"),
            "subcommittee_minutes_case_number_match": matched["subcommittee_minutes"],
            "detailed_regular_decision_match": "해당없음" if is_election else matched["regular_detail"],
            "election_case_digest_match": matched["election_digest"] if is_election else "해당없음",
            "election_minutes_case_number_match": matched["election_minutes"] if is_election else "해당없음",
            "election_agenda_case_number_match": matched["election_agenda"] if is_election else "해당없음",
            "judgment_crosswalk_status": "확인된 방송일·프로그램명 일치" if docket else "미연결",
            "judgment_docket_number": docket,
        })

    regulation_by_case = {}
    for case in scope:
        case_id = case["case_id"].strip()
        candidates = []
        if "총선" in case_id:
            for document in by_kind["election_digest"]:
                chunk = record_chunk(case_id, document["norm"], election=True)
                refs = extract_regulations(chunk)
                if refs:
                    candidates.append((len(refs), document, refs))
        else:
            for document in by_kind["regular_detail"]:
                if document["kind"] != "regular_detail" or "월별" not in document["title"] and "심의의결 현황" not in document["title"]:
                    continue
                chunk = record_chunk(case_id, document["norm"])
                refs = extract_regulations(chunk)
                if refs:
                    candidates.append((len(refs), document, refs))
        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            regulation_by_case[case_id] = candidates[0][2]

    regulation_counts = Counter()
    regulation_cases = defaultdict(list)
    for case_id, refs in regulation_by_case.items():
        for ref in refs:
            regulation_counts[(ref["rule_name"], ref["provision"])] += 1
            regulation_cases[(ref["rule_name"], ref["provision"])].append(case_id)
    regulation_rows = []
    denominator = len(regulation_by_case)
    for (rule, provision), count in sorted(regulation_counts.items(), key=lambda item: (-item[1], item[0])):
        regulation_rows.append({
            "rule_name": rule, "provision": provision, "cases_citing": count,
            "share_of_cases_with_regulation_data": round(100 * count / denominator, 1) if denominator else "",
            "case_ids": ";".join(sorted(regulation_cases[(rule, provision)])),
            "counting_basis": "원문 관련 조항 표기; 사건별 중복 제거; 위반 확정 수가 아님",
        })

    counts = Counter((row["case_group"], row["disposition"]) for row in resolution_rows)
    group_sizes = Counter(row["case_group"] for row in resolution_rows)
    frequency_rows = []
    for group in sorted(group_sizes):
        for _, label in RESULTS:
            n = counts[(group, label)]
            frequency_rows.append({
                "case_group": group, "disposition": label, "count": n,
                "percent_of_group": round(100 * n / group_sizes[group], 1) if group_sizes[group] else 0,
                "denominator": group_sizes[group],
            })

    monthly = defaultdict(Counter)
    for row in resolution_rows:
        month = row["decision_date"][:7]
        if month:
            monthly[(month, row["case_group"])][row["disposition"]] += 1
            monthly[(month, row["case_group"])]["total_cases"] += 1
    monthly_rows = []
    for (month, group), values in sorted(monthly.items()):
        monthly_rows.append({
            "month": month, "case_group": group,
            "total_cases": values["total_cases"],
            "과징금": values["과징금"], "관계자 징계": values["관계자 징계"],
            "경고": values["경고"], "주의": values["주의"],
        })

    judgment_rows = []
    for document in by_kind["judgment"]:
        docket_match = COURT_RE.search(document["norm"])
        docket = docket_match.group(0) if docket_match else ""
        date_match = re.search(r"판결선고(\d{4})\.(\d{1,2})\.(\d{1,2})", document["norm"])
        if not date_match:
            date_match = re.search(r"(\d{4})\.(\d{1,2})\.(\d{1,2})\.?선고", document["norm"])
        date = "{}-{:02d}-{:02d}".format(
            int(date_match.group(1)), int(date_match.group(2)), int(date_match.group(3))
        ) if date_match else ""
        crosswalk = CONFIRMED_CROSSWALK.get(docket)
        judgment_rows.append({
            "docket_number": docket, "judgment_date": date,
            "source_title": document["title"],
            "crosswalk_case_id": crosswalk[0] if crosswalk else "",
            "crosswalk_status": "확인된 연결" if crosswalk else "사건번호만으로 연결 불가",
        })

    crosswalk_rows = []
    for docket, (case_id, basis) in CONFIRMED_CROSSWALK.items():
        if any(row["docket_number"] == docket for row in judgment_rows):
            crosswalk_rows.append({
                "docket_number": docket, "case_id": case_id,
                "match_basis": basis, "link_status": "확인",
            })

    result_by_id = {row["case_id"]: row for row in resolution_rows}
    court_linked = len(crosswalk_rows)
    quality_rows = [
        {"check": "표본 사건 수", "result": "통과", "observed": "{}건".format(len(scope)), "meaning": "범위 CSV 기준"},
        {"check": "의결 결과·의결일 결측", "result": "통과" if all(row["disposition"] and row["decision_date"] for row in resolution_rows) else "재확인 필요",
         "observed": "{}건 중 {}건 완비".format(len(resolution_rows), sum(bool(row["disposition"] and row["decision_date"]) for row in resolution_rows)),
         "meaning": "공식 의결서 또는 선거 심의사례집에서 확인"},
        {"check": "판결문 고유 사건 수", "result": "확인", "observed": "{}개 PDF, {}개 고유 법원 사건번호".format(len(judgment_rows), len(set(row["docket_number"] for row in judgment_rows))),
         "meaning": "폴더명에 적힌 30건과 실제 고유 사건번호를 구분"},
        {"check": "판결문 교차연결", "result": "부분 확인", "observed": "{}건 확인 연결, {}건 미연결".format(court_linked, max(0, len(judgment_rows) - court_linked)),
         "meaning": "방송일·프로그램명으로 확인; 사건번호 문자열 자동 조인 금지"},
        {"check": "텍스트 추출 실패", "result": "확인 필요" if any(doc["error"] or not doc["norm"] for doc in documents) else "통과",
         "observed": "{}건".format(sum(bool(doc["error"] or not doc["norm"]) for doc in documents)),
         "meaning": "이미지 PDF는 OCR 없이 비어 있을 수 있음"},
    ]

    csv_write(out_dir / "source_inventory.csv", inventory, list(inventory[0]) if inventory else [])
    csv_write(out_dir / "scope_case_ids.csv", scope, ["case_id", "case_group"])
    csv_write(out_dir / "case_disposition_results.csv", resolution_rows,
              ["case_id", "case_group", "decision_date", "disposition", "evidence_source", "match_type", "source_method"])
    csv_write(out_dir / "case_source_coverage.csv", coverage_rows, list(coverage_rows[0]) if coverage_rows else [])
    csv_write(out_dir / "outcome_frequency.csv", frequency_rows,
              ["case_group", "disposition", "count", "percent_of_group", "denominator"])
    csv_write(out_dir / "monthly_decision_counts.csv", monthly_rows,
              ["month", "case_group", "total_cases", "과징금", "관계자 징계", "경고", "주의"])
    csv_write(out_dir / "regulation_frequency.csv", regulation_rows,
              ["rule_name", "provision", "cases_citing", "share_of_cases_with_regulation_data", "case_ids", "counting_basis"])
    csv_write(out_dir / "judgment_inventory.csv", judgment_rows,
              ["docket_number", "judgment_date", "source_title", "crosswalk_case_id", "crosswalk_status"])
    csv_write(out_dir / "judgment_case_crosswalk.csv", crosswalk_rows,
              ["docket_number", "case_id", "match_basis", "link_status"])
    csv_write(out_dir / "data_quality_checks.csv", quality_rows,
              ["check", "result", "observed", "meaning"])

    print("원본 PDF: {}건".format(len(documents)))
    print("분석 범위: {}건".format(len(scope)))
    print("결과 파일: {}".format(out_dir.resolve()))


def main() -> None:
    parser = argparse.ArgumentParser(description="방심위 원본 PDF 기반 93건 재분석")
    parser.add_argument("--source-dir", required=True, type=Path, help="분류 폴더가 들어 있는 원본 PDF 폴더")
    parser.add_argument("--scope-csv", required=True, type=Path, help="case_id,case_group 열이 있는 표본 목록")
    parser.add_argument("--out-dir", required=True, type=Path, help="분석 결과를 저장할 폴더")
    args = parser.parse_args()
    dump_analysis(args.source_dir, args.scope_csv, args.out_dir)


if __name__ == "__main__":
    main()

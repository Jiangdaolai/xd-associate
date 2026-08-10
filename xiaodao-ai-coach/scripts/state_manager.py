#!/usr/bin/env python3
"""小道人工智能学习教练的本地状态管理器。"""

from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")


SCHEMA_VERSION = 1
LEARNER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PROFILE_TRACKS = {"通识工具", "内容创作", "编程自动化", "机器学习"}
PLAN_TRACKS = PROFILE_TRACKS | {"公共基础"}
COGNITIVE_LEVELS = {"记忆", "理解", "应用", "分析", "评价", "创造"}
ENGAGEMENT_LEVELS = {"建构", "互动"}
NODE_STATUSES = {"锁定", "可学习", "学习中", "补救中", "已完成"}
CHAPTER_STATUSES = {"锁定", "进行中", "补救中", "已掌握"}
REVIEW_OFFSETS = (1, 3, 7, 14, 30)


class StateError(Exception):
    """表示输入、状态或安全约束不满足。"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today_iso() -> str:
    return date.today().isoformat()


def parse_date(value: str, field: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise StateError(f"{field} 必须是 YYYY-MM-DD 格式日期") from exc


def require_dict(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise StateError(f"{field} 必须是对象")
    return value


def require_list(value: Any, field: str, *, nonempty: bool = False) -> list[Any]:
    if not isinstance(value, list):
        raise StateError(f"{field} 必须是数组")
    if nonempty and not value:
        raise StateError(f"{field} 不能为空")
    return value


def require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StateError(f"{field} 必须是非空文本")
    return value.strip()


def require_number(
    value: Any, field: str, minimum: float, maximum: float
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StateError(f"{field} 必须是数字")
    if value < minimum or value > maximum:
        raise StateError(f"{field} 必须在 {minimum} 到 {maximum} 之间")
    return float(value)


def require_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise StateError(f"{field} 必须是布尔值")
    return value


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise StateError(f"找不到输入文件：{path}")
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            value = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise StateError(f"无法读取结构化数据：{path}：{exc}") from exc
    return require_dict(value, str(path))


def atomic_write_text(path: Path, text: str, *, backup: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = path.with_name(path.name + ".bak")
    if backup and path.exists():
        shutil.copy2(path, backup_path)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, value: dict[str, Any], *, backup: bool = True) -> None:
    payload = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
    atomic_write_text(path, payload, backup=backup)


@contextmanager
def profile_lock(profile_root: Path, timeout_seconds: float = 5.0) -> Iterable[None]:
    profile_root.mkdir(parents=True, exist_ok=True)
    lock_path = profile_root / ".state.lock"
    deadline = time.monotonic() + timeout_seconds
    descriptor: int | None = None

    while descriptor is None:
        try:
            descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, f"{os.getpid()} {now_iso()}".encode("utf-8"))
        except FileExistsError:
            try:
                age = time.time() - lock_path.stat().st_mtime
                if age > 120:
                    lock_path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise StateError("同一学习者的状态正在被其他进程更新，请稍后重试")
            time.sleep(0.1)

    try:
        yield
    finally:
        if descriptor is not None:
            os.close(descriptor)
        lock_path.unlink(missing_ok=True)


def validate_learner_id(learner_id: str) -> None:
    if not LEARNER_ID_RE.fullmatch(learner_id):
        raise StateError("学习者标识只允许小写字母、数字、下划线和连字符，长度不超过64")


def profile_paths(workspace: Path, learner_id: str) -> dict[str, Path]:
    validate_learner_id(learner_id)
    workspace = workspace.resolve()
    if workspace.exists() and not workspace.is_dir():
        raise StateError(f"工作区不是目录：{workspace}")
    root = workspace / ".xiaodao-learning" / "profiles" / learner_id
    return {
        "workspace": workspace,
        "root": root,
        "profile": root / "profile.json",
        "plan": root / "plan.json",
        "state": root / "state.json",
        "progress": root / "progress.md",
        "logs": root / "logs",
    }


def validate_profile(profile: dict[str, Any], learner_id: str) -> dict[str, Any]:
    profile = copy.deepcopy(profile)
    if profile.get("learner_id") != learner_id:
        raise StateError("档案中的 learner_id 必须与命令参数一致")
    require_text(profile.get("display_name"), "profile.display_name")
    require_text(profile.get("goal"), "profile.goal")
    require_text(profile.get("final_artifact"), "profile.final_artifact")
    evidence = require_list(
        profile.get("acceptance_evidence"), "profile.acceptance_evidence", nonempty=True
    )
    for index, item in enumerate(evidence):
        require_text(item, f"profile.acceptance_evidence[{index}]")

    require_dict(profile.get("baseline"), "profile.baseline")
    constraints = require_dict(profile.get("constraints"), "profile.constraints")
    minutes = constraints.get("minutes_per_day", 35)
    days = constraints.get("days_per_week", 5)
    require_number(minutes, "profile.constraints.minutes_per_day", 10, 180)
    require_number(days, "profile.constraints.days_per_week", 1, 7)
    if int(days) != days:
        raise StateError("profile.constraints.days_per_week 必须是整数")
    days = int(days)
    constraints["days_per_week"] = days
    study_weekdays = constraints.setdefault("study_weekdays", list(range(1, days + 1)))
    study_weekdays = require_list(
        study_weekdays, "profile.constraints.study_weekdays", nonempty=True
    )
    if len(study_weekdays) != days or len(set(study_weekdays)) != len(study_weekdays):
        raise StateError("study_weekdays 必须包含与每周天数相同的唯一星期编号")
    for weekday in study_weekdays:
        if isinstance(weekday, bool) or not isinstance(weekday, int) or weekday not in range(1, 8):
            raise StateError("study_weekdays 使用1至7表示周一至周日")
    deadline = constraints.get("deadline")
    if deadline is not None:
        parse_date(deadline, "profile.constraints.deadline")
    start_date = constraints.get("start_date")
    if start_date is not None:
        parse_date(start_date, "profile.constraints.start_date")
    for key in ("devices", "tools", "limitations"):
        if key in constraints:
            require_list(constraints[key], f"profile.constraints.{key}")

    tracks = require_dict(profile.get("tracks"), "profile.tracks")
    primary = tracks.get("primary")
    secondary = tracks.get("secondary")
    if primary not in PROFILE_TRACKS:
        raise StateError(f"主路线必须是：{sorted(PROFILE_TRACKS)}")
    if secondary is not None and secondary not in PROFILE_TRACKS:
        raise StateError(f"副路线必须为空或是：{sorted(PROFILE_TRACKS)}")
    if secondary == primary:
        raise StateError("主路线和副路线不能相同")

    profile["schema_version"] = SCHEMA_VERSION
    profile.setdefault("created_at", now_iso())
    profile["updated_at"] = now_iso()
    return profile


def validate_concept(concept: dict[str, Any], field: str) -> None:
    for key in ("professional", "plain", "example", "misconception", "check_question"):
        require_text(concept.get(key), f"{field}.{key}")


def ensure_acyclic(graph: dict[str, list[str]], field: str) -> None:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str) -> None:
        if node in visiting:
            raise StateError(f"{field} 存在循环依赖，涉及：{node}")
        if node in visited:
            return
        visiting.add(node)
        for dependency in graph.get(node, []):
            visit(dependency)
        visiting.remove(node)
        visited.add(node)

    for node in graph:
        visit(node)


def validate_plan(plan: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    plan = copy.deepcopy(plan)
    require_text(plan.get("title"), "plan.title")
    chapters = require_list(plan.get("chapters"), "plan.chapters", nonempty=True)

    chapter_ids: set[str] = set()
    node_ids: set[str] = set()
    chapter_graph: dict[str, list[str]] = {}
    node_graph: dict[str, list[str]] = {}
    chapter_tracks: set[str] = set()

    for chapter_index, raw_chapter in enumerate(chapters):
        chapter = require_dict(raw_chapter, f"plan.chapters[{chapter_index}]")
        chapter_id = require_text(chapter.get("id"), f"plan.chapters[{chapter_index}].id")
        if chapter_id in chapter_ids:
            raise StateError(f"章节标识重复：{chapter_id}")
        chapter_ids.add(chapter_id)
        require_text(chapter.get("title"), f"chapter {chapter_id}.title")
        track = chapter.get("track")
        if track not in PLAN_TRACKS:
            raise StateError(f"章节 {chapter_id} 的路线无效")
        chapter_tracks.add(track)
        order = chapter.get("order", chapter_index + 1)
        require_number(order, f"chapter {chapter_id}.order", 1, 1000)
        prerequisites = require_list(
            chapter.get("prerequisites", []), f"chapter {chapter_id}.prerequisites"
        )
        chapter_graph[chapter_id] = prerequisites
        outcomes = require_list(
            chapter.get("outcomes"), f"chapter {chapter_id}.outcomes", nonempty=True
        )
        for outcome_index, outcome in enumerate(outcomes):
            require_text(outcome, f"chapter {chapter_id}.outcomes[{outcome_index}]")

        capstone = require_dict(chapter.get("capstone"), f"chapter {chapter_id}.capstone")
        require_text(capstone.get("title"), f"chapter {chapter_id}.capstone.title")
        for key in ("evidence", "acceptance"):
            items = require_list(
                capstone.get(key), f"chapter {chapter_id}.capstone.{key}", nonempty=True
            )
            for item_index, item in enumerate(items):
                require_text(item, f"chapter {chapter_id}.capstone.{key}[{item_index}]")
        required_transfer = capstone.get("required_transfer_level", 2)
        require_number(
            required_transfer,
            f"chapter {chapter_id}.capstone.required_transfer_level",
            2,
            3,
        )

        nodes = require_list(chapter.get("nodes"), f"chapter {chapter_id}.nodes", nonempty=True)
        for node_index, raw_node in enumerate(nodes):
            node = require_dict(raw_node, f"chapter {chapter_id}.nodes[{node_index}]")
            node_id = require_text(node.get("id"), f"chapter {chapter_id}.node.id")
            if node_id in node_ids:
                raise StateError(f"节点标识重复：{node_id}")
            node_ids.add(node_id)
            require_text(node.get("title"), f"node {node_id}.title")
            require_number(
                node.get("estimated_minutes"), f"node {node_id}.estimated_minutes", 10, 60
            )
            require_number(node.get("weight"), f"node {node_id}.weight", 1, 10000)
            node_prerequisites = require_list(
                node.get("prerequisites", []), f"node {node_id}.prerequisites"
            )
            node_graph[node_id] = node_prerequisites
            if node.get("cognitive_level") not in COGNITIVE_LEVELS:
                raise StateError(f"节点 {node_id} 的认知层级无效")
            if node.get("engagement_level") not in ENGAGEMENT_LEVELS:
                raise StateError(f"节点 {node_id} 必须使用建构或互动参与层级")
            concepts = require_list(node.get("concepts", []), f"node {node_id}.concepts")
            if len(concepts) > 2:
                raise StateError(f"节点 {node_id} 最多包含两个新概念")
            for concept_index, raw_concept in enumerate(concepts):
                concept = require_dict(raw_concept, f"node {node_id}.concepts[{concept_index}]")
                validate_concept(concept, f"node {node_id}.concepts[{concept_index}]")
            require_text(node.get("task"), f"node {node_id}.task")
            node_evidence = require_list(
                node.get("evidence_required"), f"node {node_id}.evidence_required", nonempty=True
            )
            for evidence_index, item in enumerate(node_evidence):
                require_text(item, f"node {node_id}.evidence_required[{evidence_index}]")
            require_number(node.get("transfer_target", 1), f"node {node_id}.transfer_target", 1, 3)
            if node.get("due_date") is not None:
                parse_date(node["due_date"], f"node {node_id}.due_date")

    for chapter_id, dependencies in chapter_graph.items():
        for dependency in dependencies:
            if dependency not in chapter_ids:
                raise StateError(f"章节 {chapter_id} 引用了不存在的前置章节：{dependency}")
    for node_id, dependencies in node_graph.items():
        for dependency in dependencies:
            if dependency not in node_ids:
                raise StateError(f"节点 {node_id} 引用了不存在的前置节点：{dependency}")

    ensure_acyclic(chapter_graph, "章节依赖")
    ensure_acyclic(node_graph, "节点依赖")

    if "公共基础" not in chapter_tracks:
        raise StateError("计划必须包含公共基础章节")
    primary = profile["tracks"]["primary"]
    secondary = profile["tracks"].get("secondary")
    allowed_tracks = {"公共基础", primary}
    if secondary:
        allowed_tracks.add(secondary)
    unsupported = chapter_tracks - allowed_tracks
    if unsupported:
        raise StateError(f"计划包含未选择的路线：{sorted(unsupported)}")
    if primary not in chapter_tracks:
        raise StateError("计划必须包含学习者选择的主路线")
    if secondary and secondary not in chapter_tracks:
        raise StateError("选择副路线后，计划必须包含该副路线")

    public_ids = {
        chapter["id"] for chapter in chapters if chapter.get("track") == "公共基础"
    }

    def has_public_ancestor(chapter_id: str, seen: set[str] | None = None) -> bool:
        if chapter_id in public_ids:
            return True
        seen = set() if seen is None else seen
        if chapter_id in seen:
            return False
        seen.add(chapter_id)
        return any(has_public_ancestor(dep, seen) for dep in chapter_graph[chapter_id])

    for chapter in chapters:
        if chapter["track"] != "公共基础" and not has_public_ancestor(chapter["id"]):
            raise StateError(f"路线章节 {chapter['id']} 必须依赖公共基础")

    plan["schema_version"] = SCHEMA_VERSION
    plan.setdefault("generated_at", now_iso())
    plan["updated_at"] = now_iso()
    return plan


def assign_missing_due_dates(plan: dict[str, Any], profile: dict[str, Any]) -> None:
    constraints = profile["constraints"]
    days_per_week = int(constraints.get("days_per_week", 5))
    allowed_weekdays = set(
        constraints.get("study_weekdays", list(range(1, days_per_week + 1)))
    )
    cursor = parse_date(
        constraints.get("start_date") or today_iso(), "profile.constraints.start_date"
    )

    def advance_to_study_day(candidate: date) -> date:
        while candidate.isoweekday() not in allowed_weekdays:
            candidate += timedelta(days=1)
        return candidate

    cursor = advance_to_study_day(cursor)
    for _, node in flatten_nodes(plan):
        existing = node.get("due_date")
        if existing:
            existing_date = parse_date(existing, f"node {node['id']}.due_date")
            cursor = max(cursor, existing_date + timedelta(days=1))
            cursor = advance_to_study_day(cursor)
            continue
        cursor = advance_to_study_day(cursor)
        node["due_date"] = cursor.isoformat()
        cursor = advance_to_study_day(cursor + timedelta(days=1))


def flatten_nodes(plan: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    result: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for chapter in sorted(plan["chapters"], key=lambda item: item.get("order", 0)):
        for node in chapter["nodes"]:
            result.append((chapter, node))
    return result


def default_chapter_state() -> dict[str, Any]:
    return {
        "status": "锁定",
        "latest_score": None,
        "attempts": 0,
        "transfer_level": 0,
    }


def default_node_state() -> dict[str, Any]:
    return {
        "status": "锁定",
        "latest_score": None,
        "latest_confidence": None,
        "calibration_gap": None,
        "attempts": 0,
        "transfer_level": 0,
        "hint_level_used": 0,
        "last_attempt_at": None,
        "evidence_paths": [],
        "remediation_tasks": [],
    }


def reconcile_state_to_plan(state: dict[str, Any], plan: dict[str, Any]) -> None:
    state.setdefault("nodes", {})
    state.setdefault("chapters", {})
    state.setdefault("archived_nodes", [])
    planned_node_ids = {node["id"] for _, node in flatten_nodes(plan)}
    planned_chapter_ids = {chapter["id"] for chapter in plan["chapters"]}

    for removed_id in sorted(set(state["nodes"]) - planned_node_ids):
        state["archived_nodes"].append(
            {
                "node_id": removed_id,
                "archived_at": now_iso(),
                "state": state["nodes"][removed_id],
            }
        )
        del state["nodes"][removed_id]
    for removed_chapter_id in set(state["chapters"]) - planned_chapter_ids:
        del state["chapters"][removed_chapter_id]

    for chapter in plan["chapters"]:
        state["chapters"].setdefault(chapter["id"], default_chapter_state())
        for node in chapter["nodes"]:
            state["nodes"].setdefault(node["id"], default_node_state())


def build_initial_state(plan: dict[str, Any]) -> dict[str, Any]:
    state: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "revision": 0,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "nodes": {},
        "chapters": {},
        "reviews": [],
        "misconceptions": [],
        "assessments": [],
        "session_history": [],
        "calibration_samples": [],
        "archived_nodes": [],
        "plan_revisions": [],
        "next_action": None,
    }
    for chapter in plan["chapters"]:
        state["chapters"][chapter["id"]] = default_chapter_state()
        for node in chapter["nodes"]:
            state["nodes"][node["id"]] = default_node_state()
    recompute_unlocks(plan, state)
    return state


def recompute_unlocks(plan: dict[str, Any], state: dict[str, Any]) -> None:
    chapters_by_id = {chapter["id"]: chapter for chapter in plan["chapters"]}

    for chapter in sorted(plan["chapters"], key=lambda item: item.get("order", 0)):
        chapter_state = state["chapters"].setdefault(
            chapter["id"], default_chapter_state()
        )
        if chapter_state["status"] == "已掌握":
            continue
        dependencies_met = all(
            state["chapters"].get(dep, {}).get("status") == "已掌握"
            for dep in chapter.get("prerequisites", [])
        )
        if dependencies_met:
            if chapter_state["status"] != "补救中":
                chapter_state["status"] = "进行中"
        else:
            chapter_state["status"] = "锁定"

    for chapter, node in flatten_nodes(plan):
        node_state = state["nodes"].setdefault(
            node["id"], default_node_state()
        )
        if node_state["status"] in {"已完成", "补救中", "学习中"}:
            continue
        chapter_status = state["chapters"][chapter["id"]]["status"]
        prerequisites_met = all(
            state["nodes"].get(dep, {}).get("status") == "已完成"
            for dep in node.get("prerequisites", [])
        )
        node_state["status"] = (
            "可学习" if chapter_status in {"进行中", "补救中"} and prerequisites_met else "锁定"
        )

    state["next_action"] = choose_next_action(plan, state)


def choose_next_action(plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    today = date.today()
    due_reviews = sorted(
        (
            review
            for review in state.get("reviews", [])
            if review.get("status") == "待复习"
            and parse_date(review["due_date"], "review.due_date") <= today
        ),
        key=lambda item: item["due_date"],
    )
    if due_reviews:
        review = due_reviews[0]
        return {
            "type": "review",
            "node_id": review["node_id"],
            "due_date": review["due_date"],
        }

    for _, node in flatten_nodes(plan):
        status = state["nodes"][node["id"]]["status"]
        if status == "补救中":
            return {
                "type": "remediation",
                "node_id": node["id"],
                "tasks": state["nodes"][node["id"]].get("remediation_tasks", []),
            }
    available_nodes = []
    for _, node in flatten_nodes(plan):
        status = state["nodes"][node["id"]]["status"]
        if status in {"学习中", "可学习"}:
            available_nodes.append(node)
    if available_nodes:
        node = min(available_nodes, key=lambda item: item.get("due_date") or "9999-12-31")
        due_date = node.get("due_date")
        action_type = (
            "daily_node"
            if due_date is None or parse_date(due_date, f"node {node['id']}.due_date") <= today
            else "scheduled_node"
        )
        return {"type": action_type, "node_id": node["id"], "due_date": due_date}

    for chapter in sorted(plan["chapters"], key=lambda item: item.get("order", 0)):
        chapter_state = state["chapters"][chapter["id"]]
        all_nodes_done = all(
            state["nodes"][node["id"]]["status"] == "已完成"
            for node in chapter["nodes"]
        )
        if chapter_state["status"] == "补救中" and all_nodes_done:
            return {
                "type": "chapter_remediation",
                "chapter_id": chapter["id"],
                "tasks": chapter_state.get("remediation_tasks", []),
            }
        if chapter_state["status"] in {"进行中", "补救中"} and all_nodes_done:
            return {"type": "chapter_assessment", "chapter_id": chapter["id"]}

    if all(item["status"] == "已掌握" for item in state["chapters"].values()):
        return {"type": "complete"}
    return {"type": "blocked", "reason": "没有可解锁节点，请检查依赖或计划"}


def load_profile_set(paths: dict[str, Path]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    for key in ("profile", "plan", "state"):
        if not paths[key].is_file():
            raise StateError(f"学习档案不完整，缺少：{paths[key]}")
    profile = load_json(paths["profile"])
    plan = load_json(paths["plan"])
    state = load_json(paths["state"])
    if state.get("schema_version") != SCHEMA_VERSION:
        raise StateError("状态结构版本不受支持，需要先迁移")
    return profile, plan, state


def add_calibration_sample(state: dict[str, Any], confidence: float, score: float, source: str) -> None:
    state.setdefault("calibration_samples", []).append(
        {
            "at": now_iso(),
            "source": source,
            "confidence": round(confidence, 2),
            "score": round(score, 2),
            "gap": round(abs(confidence - score), 2),
        }
    )


def add_misconception_if_needed(
    state: dict[str, Any], source_id: str, confidence: float, score: float, notes: str
) -> None:
    if confidence - score >= 20 and score < 80:
        state.setdefault("misconceptions", []).append(
            {
                "at": now_iso(),
                "source_id": source_id,
                "confidence": confidence,
                "score": score,
                "gap": round(confidence - score, 2),
                "notes": notes.strip(),
                "status": "待纠正",
            }
        )


def schedule_reviews(state: dict[str, Any], node_id: str, base_date: date) -> None:
    existing = {
        (item.get("node_id"), item.get("due_date")) for item in state.get("reviews", [])
    }
    for offset in REVIEW_OFFSETS:
        due_date = (base_date + timedelta(days=offset)).isoformat()
        key = (node_id, due_date)
        if key not in existing:
            state.setdefault("reviews", []).append(
                {"node_id": node_id, "due_date": due_date, "status": "待复习", "score": None}
            )
            existing.add(key)


def validate_remediation(event: dict[str, Any], *, required: bool) -> list[str]:
    tasks = require_list(event.get("remediation_tasks", []), "remediation_tasks")
    if required and not 1 <= len(tasks) <= 3:
        raise StateError("未通过时必须提供1至3项补救任务")
    if len(tasks) > 3:
        raise StateError("补救任务最多三项")
    return [require_text(item, f"remediation_tasks[{index}]") for index, item in enumerate(tasks)]


def log_event(paths: dict[str, Path], kind: str, title: str, sections: list[tuple[str, str]]) -> None:
    timestamp = datetime.now().astimezone()
    filename = timestamp.strftime("%Y-%m-%dT%H%M%S-%f") + f"-{kind}.md"
    lines = [f"# {title}", "", f"记录时间：{timestamp.isoformat(timespec='seconds')}", ""]
    for heading, body in sections:
        lines.extend([f"## {heading}", "", body.strip() or "无", ""])
    atomic_write_text(paths["logs"] / filename, "\n".join(lines), backup=False)


def progress_metrics(plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    total_weight = 0.0
    completed_weight = 0.0
    mastery_numerator = 0.0
    mastery_weight = 0.0
    transfer_level = 0

    for _, node in flatten_nodes(plan):
        weight = float(node["weight"])
        total_weight += weight
        node_state = state["nodes"][node["id"]]
        if node_state["status"] == "已完成":
            completed_weight += weight
        if node_state.get("latest_score") is not None:
            mastery_numerator += float(node_state["latest_score"]) * weight
            mastery_weight += weight
        transfer_level = max(transfer_level, int(node_state.get("transfer_level", 0)))

    for chapter_state in state.get("chapters", {}).values():
        transfer_level = max(transfer_level, int(chapter_state.get("transfer_level", 0)))

    samples = state.get("calibration_samples", [])
    calibration_gap = (
        sum(float(sample["gap"]) for sample in samples) / len(samples) if samples else None
    )
    return {
        "completion": round(100 * completed_weight / total_weight, 1) if total_weight else 0.0,
        "mastery": round(mastery_numerator / mastery_weight, 1) if mastery_weight else None,
        "calibration_gap": round(calibration_gap, 1) if calibration_gap is not None else None,
        "transfer_level": transfer_level,
    }


def bar(value: float | None, width: int = 20) -> str:
    if value is None:
        return "[--------------------] 未评估"
    filled = max(0, min(width, round(width * value / 100)))
    return "[" + "#" * filled + "-" * (width - filled) + f"] {value:.1f}%"


def render_progress(profile: dict[str, Any], plan: dict[str, Any], state: dict[str, Any]) -> str:
    metrics = progress_metrics(plan, state)
    lines = [
        "# 小道人工智能学习进度",
        "",
        f"学习者：{profile['display_name']}",
        f"目标：{profile['goal']}",
        f"主路线：{profile['tracks']['primary']}",
        f"更新时间：{state.get('updated_at', now_iso())}",
        "",
        "## 总览",
        "",
        f"完成度：{bar(metrics['completion'])}",
        f"掌握度：{bar(metrics['mastery'])}",
        "校准偏差："
        + (
            f"{metrics['calibration_gap']:.1f} 分"
            if metrics["calibration_gap"] is not None
            else "未评估"
        ),
        f"迁移等级：{metrics['transfer_level']} 级",
        "",
        "## 章节",
        "",
        "| 章节 | 路线 | 状态 | 最新成绩 | 迁移等级 |",
        "|---|---|---:|---:|---:|",
    ]
    for chapter in sorted(plan["chapters"], key=lambda item: item.get("order", 0)):
        chapter_state = state["chapters"][chapter["id"]]
        score = chapter_state.get("latest_score")
        score_text = "未评估" if score is None else f"{score:.1f}"
        lines.append(
            f"| {chapter['title']} | {chapter['track']} | {chapter_state['status']} | "
            f"{score_text} | {chapter_state.get('transfer_level', 0)} |"
        )

    lines.extend(
        [
            "",
            "## 技能树节点",
            "",
            "| 节点 | 章节 | 日期 | 状态 | 成绩 | 认知层级 | 前置节点 | 迁移等级 |",
            "|---|---|---:|---:|---:|---:|---|---:|",
        ]
    )
    for chapter, node in flatten_nodes(plan):
        node_state = state["nodes"][node["id"]]
        score = node_state.get("latest_score")
        score_text = "未评估" if score is None else f"{score:.1f}"
        prerequisites = "、".join(node.get("prerequisites", [])) or "无"
        lines.append(
            f"| {node['title']} | {chapter['title']} | {node.get('due_date') or '未排期'} | "
            f"{node_state['status']} | {score_text} | {node['cognitive_level']} | "
            f"{prerequisites} | {node_state.get('transfer_level', 0)} |"
        )

    pending_reviews = sorted(
        [item for item in state.get("reviews", []) if item.get("status") == "待复习"],
        key=lambda item: item["due_date"],
    )
    lines.extend(["", "## 待复习", ""])
    if pending_reviews:
        for review in pending_reviews[:10]:
            lines.append(f"- {review['due_date']}：{review['node_id']}")
    else:
        lines.append("- 当前没有待复习项目。")

    open_misconceptions = [
        item for item in state.get("misconceptions", []) if item.get("status") == "待纠正"
    ]
    lines.extend(["", "## 高信心误区", ""])
    if open_misconceptions:
        for item in open_misconceptions[-10:]:
            lines.append(
                f"- {item['source_id']}：信心 {item['confidence']:.1f}，"
                f"成绩 {item['score']:.1f}，偏差 {item['gap']:.1f}。"
            )
    else:
        lines.append("- 当前没有记录。")

    lines.extend(
        [
            "",
            "## 下一行动",
            "",
            "```json",
            json.dumps(state.get("next_action"), ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def save_state_and_progress(
    paths: dict[str, Path], profile: dict[str, Any], plan: dict[str, Any], state: dict[str, Any]
) -> None:
    state["schema_version"] = SCHEMA_VERSION
    state["revision"] = int(state.get("revision", 0)) + 1
    state["updated_at"] = now_iso()
    recompute_unlocks(plan, state)
    atomic_write_json(paths["state"], state)
    atomic_write_text(paths["progress"], render_progress(profile, plan, state))


def assert_revision_unchanged(paths: dict[str, Path], state: dict[str, Any]) -> None:
    latest = load_json(paths["state"])
    expected = int(state.get("revision", 0))
    actual = int(latest.get("revision", 0))
    if actual != expected:
        raise StateError("状态已被其他进程更新，请重新读取后再提交")


def command_init(args: argparse.Namespace) -> None:
    paths = profile_paths(Path(args.workspace), args.learner_id)
    payload = load_json(Path(args.input))
    profile = validate_profile(
        require_dict(payload.get("profile"), "input.profile"), args.learner_id
    )
    plan = validate_plan(require_dict(payload.get("plan"), "input.plan"), profile)
    assign_missing_due_dates(plan, profile)

    with profile_lock(paths["root"]):
        if any(paths[key].exists() for key in ("profile", "plan", "state")):
            raise StateError("学习档案已存在；请使用状态、替换计划或恢复命令")
        paths["logs"].mkdir(parents=True, exist_ok=True)
        state = build_initial_state(plan)
        atomic_write_json(paths["profile"], profile, backup=False)
        atomic_write_json(paths["plan"], plan, backup=False)
        atomic_write_json(paths["state"], state, backup=False)
        atomic_write_text(
            paths["progress"], render_progress(profile, plan, state), backup=False
        )
    print(f"已初始化学习档案：{paths['root']}")


def command_status(args: argparse.Namespace) -> None:
    paths = profile_paths(Path(args.workspace), args.learner_id)
    with profile_lock(paths["root"]):
        profile, plan, state = load_profile_set(paths)
        save_state_and_progress(paths, profile, plan, state)
        report = render_progress(profile, plan, state)
    if args.json:
        print(
            json.dumps(
                {
                    "metrics": progress_metrics(plan, state),
                    "next_action": state.get("next_action"),
                    "profile_root": str(paths["root"]),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(report)


def command_record_session(args: argparse.Namespace) -> None:
    paths = profile_paths(Path(args.workspace), args.learner_id)
    event = load_json(Path(args.input))
    profile, plan, state = load_profile_set(paths)
    node_id = require_text(event.get("node_id"), "node_id")
    if node_id not in state["nodes"]:
        raise StateError(f"不存在的节点：{node_id}")
    node_state = state["nodes"][node_id]
    if node_state["status"] == "锁定":
        raise StateError(f"节点尚未解锁：{node_id}")

    event_date = parse_date(event.get("date", today_iso()), "date")
    score = require_number(event.get("score"), "score", 0, 100)
    confidence = require_number(event.get("confidence"), "confidence", 0, 100)
    productive_output = require_bool(event.get("productive_output"), "productive_output")
    feynman_summary = require_text(event.get("feynman_summary"), "feynman_summary")
    transfer_level = int(
        require_number(event.get("transfer_level", 0), "transfer_level", 0, 3)
    )
    hint_level = int(require_number(event.get("hint_level_used", 0), "hint_level_used", 0, 4))
    evidence_paths = require_list(event.get("evidence_paths", []), "evidence_paths")
    critical_errors = require_list(event.get("critical_errors", []), "critical_errors")
    notes = str(event.get("notes", "")).strip()
    passed = score >= 70 and productive_output and not critical_errors
    remediation_tasks = validate_remediation(event, required=not passed)
    rollback_ids = require_list(event.get("rollback_node_ids", []), "rollback_node_ids")
    if score < 60 and not rollback_ids:
        raise StateError("低于60分时必须提供需要回退的节点标识")
    for rollback_id in rollback_ids:
        if rollback_id not in state["nodes"]:
            raise StateError(f"回退节点不存在：{rollback_id}")

    with profile_lock(paths["root"]):
        assert_revision_unchanged(paths, state)
        node_state["attempts"] += 1
        node_state["latest_score"] = round(score, 2)
        node_state["latest_confidence"] = round(confidence, 2)
        node_state["calibration_gap"] = round(abs(confidence - score), 2)
        node_state["transfer_level"] = max(node_state.get("transfer_level", 0), transfer_level)
        node_state["hint_level_used"] = hint_level
        node_state["last_attempt_at"] = event_date.isoformat()
        node_state["evidence_paths"] = [str(item) for item in evidence_paths]
        node_state["remediation_tasks"] = remediation_tasks
        node_state["status"] = "已完成" if passed else "补救中"
        for rollback_id in rollback_ids:
            state["nodes"][rollback_id]["status"] = "补救中"
        if passed:
            schedule_reviews(state, node_id, event_date)

        add_calibration_sample(state, confidence, score, f"节点:{node_id}")
        add_misconception_if_needed(state, node_id, confidence, score, notes)
        state["session_history"].append(
            {
                "at": now_iso(),
                "node_id": node_id,
                "score": round(score, 2),
                "confidence": round(confidence, 2),
                "passed": passed,
                "productive_output": productive_output,
                "transfer_level": transfer_level,
                "hint_level_used": hint_level,
            }
        )
        save_state_and_progress(paths, profile, plan, state)
        log_event(
            paths,
            "session",
            f"每日学习：{node_id}",
            [
                ("结果", f"成绩：{score:.1f}\n\n信心：{confidence:.1f}\n\n状态：{'通过' if passed else '补救'}"),
                ("费曼讲述", feynman_summary),
                ("证据", "\n".join(f"- {item}" for item in evidence_paths) or "无"),
                ("补救任务", "\n".join(f"- {item}" for item in remediation_tasks) or "无"),
                ("备注", notes),
            ],
        )
    print(json.dumps({"node_id": node_id, "passed": passed, "next_action": state["next_action"]}, ensure_ascii=False, indent=2))


def command_record_review(args: argparse.Namespace) -> None:
    paths = profile_paths(Path(args.workspace), args.learner_id)
    event = load_json(Path(args.input))
    profile, plan, state = load_profile_set(paths)
    node_id = require_text(event.get("node_id"), "node_id")
    if node_id not in state["nodes"]:
        raise StateError(f"不存在的节点：{node_id}")
    event_date = parse_date(event.get("date", today_iso()), "date")
    score = require_number(event.get("score"), "score", 0, 100)
    confidence = require_number(event.get("confidence"), "confidence", 0, 100)
    notes = str(event.get("notes", "")).strip()
    remediation_tasks = validate_remediation(event, required=score < 70)

    with profile_lock(paths["root"]):
        assert_revision_unchanged(paths, state)
        candidates = sorted(
            [
                item
                for item in state.get("reviews", [])
                if item.get("node_id") == node_id
                and item.get("status") == "待复习"
                and parse_date(item["due_date"], "review.due_date") <= event_date
            ],
            key=lambda item: item["due_date"],
        )
        if candidates:
            candidates[0]["status"] = "已复习"
            candidates[0]["score"] = round(score, 2)
            candidates[0]["completed_at"] = event_date.isoformat()
        if score < 80:
            retry_date = (event_date + timedelta(days=1)).isoformat()
            if not any(
                item.get("node_id") == node_id
                and item.get("due_date") == retry_date
                and item.get("status") == "待复习"
                for item in state.get("reviews", [])
            ):
                state["reviews"].append(
                    {"node_id": node_id, "due_date": retry_date, "status": "待复习", "score": None}
                )
        node_state = state["nodes"][node_id]
        node_state["latest_score"] = round(score, 2)
        node_state["latest_confidence"] = round(confidence, 2)
        node_state["calibration_gap"] = round(abs(confidence - score), 2)
        node_state["last_attempt_at"] = event_date.isoformat()
        node_state["remediation_tasks"] = remediation_tasks
        if score < 70:
            node_state["status"] = "补救中"
        elif node_state["status"] == "补救中":
            node_state["status"] = "已完成"
        add_calibration_sample(state, confidence, score, f"复习:{node_id}")
        add_misconception_if_needed(state, node_id, confidence, score, notes)
        save_state_and_progress(paths, profile, plan, state)
        log_event(
            paths,
            "review",
            f"间隔复习：{node_id}",
            [
                ("结果", f"成绩：{score:.1f}\n\n信心：{confidence:.1f}"),
                ("补救任务", "\n".join(f"- {item}" for item in remediation_tasks) or "无"),
                ("备注", notes),
            ],
        )
    print(json.dumps({"node_id": node_id, "score": score, "next_action": state["next_action"]}, ensure_ascii=False, indent=2))


def command_record_assessment(args: argparse.Namespace) -> None:
    paths = profile_paths(Path(args.workspace), args.learner_id)
    event = load_json(Path(args.input))
    profile, plan, state = load_profile_set(paths)
    chapter_id = require_text(event.get("chapter_id"), "chapter_id")
    chapters = {chapter["id"]: chapter for chapter in plan["chapters"]}
    if chapter_id not in chapters:
        raise StateError(f"不存在的章节：{chapter_id}")
    chapter = chapters[chapter_id]
    if not all(state["nodes"][node["id"]]["status"] == "已完成" for node in chapter["nodes"]):
        raise StateError("章节内仍有未完成节点，不能开始考核")

    event_date = parse_date(event.get("date", today_iso()), "date")
    scores = require_dict(event.get("scores"), "scores")
    score_limits = {"accuracy": 30, "application": 30, "feynman": 20, "verification": 20}
    normalized_scores: dict[str, float] = {}
    for key, maximum in score_limits.items():
        normalized_scores[key] = require_number(scores.get(key), f"scores.{key}", 0, maximum)
    total = round(sum(normalized_scores.values()), 2)
    confidence = require_number(event.get("confidence"), "confidence", 0, 100)
    transfer_level = int(require_number(event.get("transfer_level"), "transfer_level", 0, 3))
    decision_rationale = require_text(event.get("decision_rationale"), "decision_rationale")
    evidence_paths = require_list(event.get("evidence_paths"), "evidence_paths", nonempty=True)
    critical_errors = require_list(event.get("critical_errors", []), "critical_errors")
    required_transfer = int(chapter["capstone"].get("required_transfer_level", 2))
    passed = total >= 80 and not critical_errors and transfer_level >= required_transfer
    remediation_tasks = validate_remediation(event, required=not passed)
    rollback_ids = require_list(event.get("rollback_node_ids", []), "rollback_node_ids")
    if total < 60 and not rollback_ids:
        raise StateError("章节考核低于60分时必须提供需要回退的节点标识")
    chapter_node_ids = {node["id"] for node in chapter["nodes"]}
    for rollback_id in rollback_ids:
        if rollback_id not in chapter_node_ids:
            raise StateError(f"只能回退当前章节内的节点：{rollback_id}")
    notes = str(event.get("notes", "")).strip()

    with profile_lock(paths["root"]):
        assert_revision_unchanged(paths, state)
        chapter_state = state["chapters"][chapter_id]
        chapter_state["attempts"] += 1
        chapter_state["latest_score"] = total
        chapter_state["transfer_level"] = max(
            chapter_state.get("transfer_level", 0), transfer_level
        )
        chapter_state["remediation_tasks"] = remediation_tasks
        chapter_state["status"] = "已掌握" if passed else "补救中"
        for rollback_id in rollback_ids:
            state["nodes"][rollback_id]["status"] = "补救中"
        state["assessments"].append(
            {
                "at": now_iso(),
                "date": event_date.isoformat(),
                "chapter_id": chapter_id,
                "scores": normalized_scores,
                "total": total,
                "confidence": round(confidence, 2),
                "transfer_level": transfer_level,
                "passed": passed,
                "critical_errors": critical_errors,
                "decision_rationale": decision_rationale,
                "evidence_paths": [str(item) for item in evidence_paths],
                "remediation_tasks": remediation_tasks,
            }
        )
        add_calibration_sample(state, confidence, total, f"章节:{chapter_id}")
        add_misconception_if_needed(state, chapter_id, confidence, total, notes)
        save_state_and_progress(paths, profile, plan, state)
        log_event(
            paths,
            "assessment",
            f"章节考核：{chapter['title']}",
            [
                ("结果", f"总分：{total:.1f}\n\n信心：{confidence:.1f}\n\n状态：{'通过' if passed else '补救'}"),
                ("分项", "\n".join(f"- {key}：{value:.1f}" for key, value in normalized_scores.items())),
                ("决策理由", decision_rationale),
                ("证据", "\n".join(f"- {item}" for item in evidence_paths)),
                ("严重错误", "\n".join(f"- {item}" for item in critical_errors) or "无"),
                ("补救任务", "\n".join(f"- {item}" for item in remediation_tasks) or "无"),
                ("备注", notes),
            ],
        )
    print(json.dumps({"chapter_id": chapter_id, "total": total, "passed": passed, "next_action": state["next_action"]}, ensure_ascii=False, indent=2))


def command_replace_plan(args: argparse.Namespace) -> None:
    paths = profile_paths(Path(args.workspace), args.learner_id)
    profile, old_plan, state = load_profile_set(paths)
    new_plan = validate_plan(load_json(Path(args.input)), profile)
    assign_missing_due_dates(new_plan, profile)
    with profile_lock(paths["root"]):
        assert_revision_unchanged(paths, state)
        reconcile_state_to_plan(state, new_plan)
        state.setdefault("plan_revisions", []).append(
            {
                "at": now_iso(),
                "old_title": old_plan.get("title"),
                "new_title": new_plan.get("title"),
                "reason": str(new_plan.get("revision_reason", "重新诊断")),
            }
        )
        atomic_write_json(paths["plan"], new_plan)
        save_state_and_progress(paths, profile, new_plan, state)
    print(f"已替换计划并保留相同标识节点的历史：{paths['plan']}")


def shift_date_string(value: str | None, from_date: date, days: int) -> str | None:
    if value is None:
        return None
    parsed = parse_date(value, "日期")
    return (parsed + timedelta(days=days)).isoformat() if parsed >= from_date else value


def command_reschedule(args: argparse.Namespace) -> None:
    paths = profile_paths(Path(args.workspace), args.learner_id)
    profile, plan, state = load_profile_set(paths)
    from_date = parse_date(args.from_date, "from-date")
    days = int(args.days)
    if days == 0 or days < -365 or days > 365:
        raise StateError("顺延天数必须在 -365 到 365 之间且不能为0")

    with profile_lock(paths["root"]):
        assert_revision_unchanged(paths, state)
        for _, node in flatten_nodes(plan):
            if state["nodes"][node["id"]]["status"] != "已完成":
                node["due_date"] = shift_date_string(node.get("due_date"), from_date, days)
        for review in state.get("reviews", []):
            if review.get("status") == "待复习":
                review["due_date"] = shift_date_string(review.get("due_date"), from_date, days)
        plan["updated_at"] = now_iso()
        atomic_write_json(paths["plan"], plan)
        save_state_and_progress(paths, profile, plan, state)
    print(f"已将 {from_date.isoformat()} 起的未完成任务移动 {days} 天")


def command_restore(args: argparse.Namespace) -> None:
    paths = profile_paths(Path(args.workspace), args.learner_id)
    key_map = {"profile": "profile", "plan": "plan", "state": "state"}
    key = key_map[args.file]
    target = paths[key]
    backup = target.with_name(target.name + ".bak")
    if not backup.is_file():
        raise StateError(f"没有可恢复的上一版本：{backup}")
    restored = load_json(backup)
    current_profile, current_plan, current_state = load_profile_set(paths)
    if key == "profile":
        restored = validate_profile(restored, args.learner_id)
        validate_plan(current_plan, restored)
    elif key == "plan":
        restored = validate_plan(restored, current_profile)
    elif restored.get("schema_version") != SCHEMA_VERSION:
        raise StateError("备份状态结构版本不受支持")

    with profile_lock(paths["root"]):
        assert_revision_unchanged(paths, current_state)
        profile = restored if key == "profile" else current_profile
        plan = restored if key == "plan" else current_plan
        state = restored if key == "state" else current_state
        reconcile_state_to_plan(state, plan)
        recompute_unlocks(plan, state)
        if key in {"plan", "state"}:
            state["revision"] = int(current_state.get("revision", 0)) + 1
            state["updated_at"] = now_iso()
        atomic_write_json(target, restored if key != "state" else state)
        if key == "plan":
            atomic_write_json(paths["state"], state)
        atomic_write_text(paths["progress"], render_progress(profile, plan, state))
    print(f"已恢复上一版本：{target}")


def template_init(learner_id: str) -> dict[str, Any]:
    return {
        "profile": {
            "learner_id": learner_id,
            "display_name": "学习者",
            "goal": "独立完成一个真实的人工智能辅助工作流",
            "final_artifact": "可运行或可复用的个人项目",
            "acceptance_evidence": ["作品符合预先确认的验收标准", "能够解释关键决策并处理变式追问"],
            "baseline": {"人工智能通识": 0, "内容创作": 0, "编程": 0, "数学": 0},
            "constraints": {
                "minutes_per_day": 35,
                "days_per_week": 5,
                "study_weekdays": [1, 2, 3, 4, 5],
                "start_date": None,
                "deadline": None,
                "devices": [],
                "tools": [],
                "limitations": [],
            },
            "tracks": {"primary": "通识工具", "secondary": None},
        },
        "plan": {
            "title": "个性化人工智能入门计划",
            "chapters": [
                {
                    "id": "core-foundation",
                    "title": "人工智能边界与验证",
                    "track": "公共基础",
                    "order": 1,
                    "prerequisites": [],
                    "outcomes": ["解释人工智能能力边界并核验输出"],
                    "capstone": {
                        "title": "核验一份人工智能答案",
                        "evidence": ["核验记录", "修订结果", "风险说明"],
                        "acceptance": ["事实可追溯", "能解释关键判断"],
                        "required_transfer_level": 2,
                    },
                    "nodes": [
                        {
                            "id": "core-boundaries",
                            "title": "认识能力边界",
                            "estimated_minutes": 35,
                            "weight": 35,
                            "prerequisites": [],
                            "cognitive_level": "理解",
                            "engagement_level": "建构",
                            "concepts": [
                                {
                                    "professional": "生成式模型根据上下文预测输出。",
                                    "plain": "它是在算接下来最像什么，不是在保证事实正确。",
                                    "example": "让模型起草结构，再由人核验数据。",
                                    "misconception": "表达流畅就代表内容可靠。",
                                    "check_question": "为什么流畅答案仍可能错误？",
                                }
                            ],
                            "task": "分析一个任务中哪些部分可以委托，哪些必须人工负责。",
                            "evidence_required": ["任务划分及理由"],
                            "transfer_target": 1,
                            "due_date": None,
                        }
                    ],
                },
                {
                    "id": "primary-workflow",
                    "title": "个人工作流",
                    "track": "通识工具",
                    "order": 2,
                    "prerequisites": ["core-foundation"],
                    "outcomes": ["构建一个可复用、可核验的个人工作流"],
                    "capstone": {
                        "title": "提交个人工作流",
                        "evidence": ["输入模板", "输出样例", "核验清单"],
                        "acceptance": ["可以重复执行", "知道人工负责边界"],
                        "required_transfer_level": 3,
                    },
                    "nodes": [
                        {
                            "id": "workflow-design",
                            "title": "设计真实工作流",
                            "estimated_minutes": 40,
                            "weight": 40,
                            "prerequisites": ["core-boundaries"],
                            "cognitive_level": "创造",
                            "engagement_level": "互动",
                            "concepts": [],
                            "task": "为个人真实任务设计输入、处理、输出和核验步骤。",
                            "evidence_required": ["工作流草案", "决策理由"],
                            "transfer_target": 3,
                            "due_date": None,
                        }
                    ],
                },
            ],
        },
    }


def command_template(args: argparse.Namespace) -> None:
    learner_id = args.learner_id
    templates: dict[str, dict[str, Any]] = {
        "init": template_init(learner_id),
        "session": {
            "node_id": "core-boundaries",
            "date": today_iso(),
            "score": 75,
            "confidence": 70,
            "productive_output": True,
            "feynman_summary": "用自己的话写出的脱稿讲述。",
            "transfer_level": 1,
            "hint_level_used": 1,
            "evidence_paths": [],
            "critical_errors": [],
            "remediation_tasks": [],
            "rollback_node_ids": [],
            "notes": "",
        },
        "review": {
            "node_id": "core-boundaries",
            "date": today_iso(),
            "score": 85,
            "confidence": 80,
            "remediation_tasks": [],
            "notes": "",
        },
        "assessment": {
            "chapter_id": "core-foundation",
            "date": today_iso(),
            "scores": {"accuracy": 24, "application": 24, "feynman": 16, "verification": 16},
            "confidence": 80,
            "transfer_level": 2,
            "decision_rationale": "说明作品中的关键选择和原因。",
            "evidence_paths": ["作品路径"],
            "critical_errors": [],
            "remediation_tasks": [],
            "rollback_node_ids": [],
            "notes": "",
        },
    }
    print(json.dumps(templates[args.kind], ensure_ascii=False, indent=2))


def command_list(args: argparse.Namespace) -> None:
    workspace = Path(args.workspace).resolve()
    profiles_root = workspace / ".xiaodao-learning" / "profiles"
    if not profiles_root.is_dir():
        print("当前工作区没有学习档案")
        return
    profiles = []
    for child in sorted(profiles_root.iterdir()):
        profile_file = child / "profile.json"
        if child.is_dir() and profile_file.is_file():
            try:
                profile = load_json(profile_file)
                profiles.append(
                    {"learner_id": child.name, "display_name": profile.get("display_name", "未命名")}
                )
            except StateError:
                profiles.append({"learner_id": child.name, "display_name": "档案损坏"})
    print(json.dumps(profiles, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="小道人工智能学习教练状态管理器")
    parser.add_argument("--workspace", default=".", help="学习项目工作区")
    parser.add_argument("--learner-id", help="学习者标识")
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list", help="列出当前工作区的学习者")
    list_parser.set_defaults(func=command_list, learner_required=False)

    template_parser = subparsers.add_parser("template", help="输出输入模板")
    template_parser.add_argument(
        "--kind", choices=("init", "session", "review", "assessment"), required=True
    )
    template_parser.set_defaults(func=command_template, learner_required=True)

    init_parser = subparsers.add_parser("init", help="初始化学习档案")
    init_parser.add_argument("--input", required=True)
    init_parser.set_defaults(func=command_init, learner_required=True)

    status_parser = subparsers.add_parser("status", help="查看并刷新进度")
    status_parser.add_argument("--json", action="store_true")
    status_parser.set_defaults(func=command_status, learner_required=True)

    session_parser = subparsers.add_parser("record-session", help="记录每日学习")
    session_parser.add_argument("--input", required=True)
    session_parser.set_defaults(func=command_record_session, learner_required=True)

    review_parser = subparsers.add_parser("record-review", help="记录间隔复习")
    review_parser.add_argument("--input", required=True)
    review_parser.set_defaults(func=command_record_review, learner_required=True)

    assessment_parser = subparsers.add_parser("record-assessment", help="记录章节考核")
    assessment_parser.add_argument("--input", required=True)
    assessment_parser.set_defaults(func=command_record_assessment, learner_required=True)

    replace_parser = subparsers.add_parser("replace-plan", help="替换自适应计划")
    replace_parser.add_argument("--input", required=True)
    replace_parser.set_defaults(func=command_replace_plan, learner_required=True)

    reschedule_parser = subparsers.add_parser("reschedule", help="移动未完成任务日期")
    reschedule_parser.add_argument("--from-date", required=True)
    reschedule_parser.add_argument("--days", required=True, type=int)
    reschedule_parser.set_defaults(func=command_reschedule, learner_required=True)

    restore_parser = subparsers.add_parser("restore", help="恢复上一版本")
    restore_parser.add_argument("--file", choices=("profile", "plan", "state"), required=True)
    restore_parser.set_defaults(func=command_restore, learner_required=True)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if getattr(args, "learner_required", False) and not args.learner_id:
        parser.error("此命令需要 --learner-id")
    try:
        args.func(args)
        return 0
    except StateError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"文件系统错误：{exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())

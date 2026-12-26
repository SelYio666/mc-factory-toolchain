"""toolchain_plan.py - MC-Factory TOOL-ALL-01 P0 离线执行计划与持久化状态机。

仅用 Python 3.11+ 标准库。本模块:
- 不发送网络请求, 不启动进程, 不自动重试, 不切换线路(路由在计划里固定, 指纹覆盖路由);
- 只提供人工交接包和外部编号登记接口;
- 外部线路(kiro/antigravity/dsh_codearts)同时占用硬上限 2 单, 预留在 BEGIN IMMEDIATE 事务内完成;
- 只存脱敏预览和摘要哈希, 不存工单原文。
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import re
import sqlite3
import sys
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterator

SCHEMA_VERSION = 1
ROUTES = frozenset({"script", "kiro", "antigravity", "dsh_codearts", "human"})
EXTERNAL_ROUTES = frozenset({"kiro", "antigravity", "dsh_codearts"})
MAX_EXTERNAL_HARD = 2
FORBIDDEN_REVIEWERS = frozenset({"auto", "script", "system", "bot", "ci", "runner"})
MAX_SUMMARY = 2000
PREVIEW_LEN = 160
HANDOFF_NOTICE = "仅供人工复制交接; 本模块不发送网络请求、不启动进程、不自动重试或换线。"

ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}")
EXT_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:\-]{0,127}")
DIGEST_RE = re.compile(r"[0-9a-f]{64}")
ACTOR_RE = re.compile(r"[\w.@\-]{1,64}")

PENDING, RESERVED, DISPATCHED, UNCERTAIN = "pending", "reserved", "dispatched", "uncertain"
REVIEW, ACCEPTED, FAILED, ABANDONED = "review", "accepted", "failed", "abandoned"
ALL_STATES = (PENDING, RESERVED, DISPATCHED, UNCERTAIN, REVIEW, ACCEPTED, FAILED, ABANDONED)
EXTERNAL_SLOT_STATES = (RESERVED, DISPATCHED, UNCERTAIN)


class PlanError(ValueError):
    """输入或计划内容非法。"""


class StateError(RuntimeError):
    """状态机拒绝该操作。"""


_REDACTIONS = [
    (re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|cookie|authorization)\b\s*[:=]\s*\S+"),
     r"\1=<redacted>"),
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+"), "Bearer <redacted>"),
    (re.compile(r"\b(?:sk|ak|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_\-]{10,}"), "<key>"),
    (re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+"), "<email>"),
    (re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s\"'<>|]*"), "<path>"),
    (re.compile(r"(?<![\w<])/(?:home|Users|root|mnt)/[^\s\"'<>|]*"), "<path>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<ip>"),
    (re.compile(r"\b[A-Za-z0-9+/_\-]{32,}={0,2}"), "<blob>"),
]


def redact(text: str, limit: int = PREVIEW_LEN) -> str:
    """脱敏并截断, 用于预览、交接和事件备注。"""
    out = str(text).replace("\r", " ").replace("\n", " ")
    for pat, rep in _REDACTIONS:
        out = pat.sub(rep, out)
    out = re.sub(r"\s+", " ", out).strip()
    if len(out) > limit:
        out = out[: limit - 1] + "…"
    return out


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Ticket:
    id: str
    deps: tuple[str, ...]
    route: str
    summary_sha256: str
    preview: str


def topo_order(tickets: list[Ticket]) -> list[str]:
    indeg = {t.id: len(t.deps) for t in tickets}
    children: dict[str, list[str]] = {t.id: [] for t in tickets}
    for t in tickets:
        for d in t.deps:
            children[d].append(t.id)
    heap = [k for k, v in indeg.items() if v == 0]
    heapq.heapify(heap)
    order: list[str] = []
    while heap:
        cur = heapq.heappop(heap)
        order.append(cur)
        for ch in children[cur]:
            indeg[ch] -= 1
            if indeg[ch] == 0:
                heapq.heappush(heap, ch)
    if len(order) != len(indeg):
        raise PlanError(f"存在循环依赖: {sorted(k for k, v in indeg.items() if v > 0)}")
    return order


def parse_tickets(raw: Any) -> list[Ticket]:
    """校验 JSON 兼容列表, 返回确定性拓扑序工单。"""
    if not isinstance(raw, list) or not raw:
        raise PlanError("工单必须是非空列表")
    seen: dict[str, Ticket] = {}
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise PlanError(f"第{i}项不是对象")
        extra = set(item) - {"id", "deps", "route", "summary"}
        if extra:
            raise PlanError(f"第{i}项含未知字段 {sorted(extra)}")
        tid = item.get("id")
        if not isinstance(tid, str) or not ID_RE.fullmatch(tid):
            raise PlanError(f"第{i}项编号非法")
        if tid in seen:
            raise PlanError(f"重复编号 {tid}")
        deps = item.get("deps", [])
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise PlanError(f"{tid} 的 deps 必须是字符串列表")
        if len(set(deps)) != len(deps):
            raise PlanError(f"{tid} 依赖重复")
        if tid in deps:
            raise PlanError(f"{tid} 依赖自身")
        route = item.get("route")
        if route not in ROUTES:
            raise PlanError(f"{tid} 路由非法: {route!r}")
        summary = item.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > MAX_SUMMARY:
            raise PlanError(f"{tid} 摘要为空或超过 {MAX_SUMMARY} 字")
        seen[tid] = Ticket(tid, tuple(sorted(deps)), route, _sha256(summary), redact(summary))
    for t in seen.values():
        for d in t.deps:
            if d not in seen:
                raise PlanError(f"{t.id} 依赖未知工单 {d}")
    return [seen[k] for k in topo_order(list(seen.values()))]


def plan_fingerprint(tickets: list[Ticket]) -> str:
    """确定性审批指纹: 与输入顺序、依赖顺序无关; 摘要、路由、依赖任一变化都会改变。"""
    payload = {
        "schema": SCHEMA_VERSION,
        "tickets": [{"id": t.id, "deps": list(t.deps), "route": t.route, "summary_sha256": t.summary_sha256}
                    for t in sorted(tickets, key=lambda x: x.id)],
    }
    canon = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return _sha256(canon)


_PIPELINE = (
    ("role", (), "kiro", "角色设定: 按角色 schema 产出 JSON, 跑模型比例校验"),
    ("weapon", ("role",), "script", "武器: 从10个武器模板实例化, 跑双手握点与轨迹校验"),
    ("motion", ("role",), "antigravity", "动作: 产出动画报告, 跑骨架IK与轨迹校验"),
    ("skill", ("weapon", "motion"), "kiro", "技能: 按技能 schema 绑定武器与动作帧"),
    ("vfx", ("skill",), "script", "特效: 从17个特效预设选取并参数化"),
    ("verify", ("vfx",), "script", "验收: validate+test+静态预览, 产出报告摘要"),
    ("review", ("verify",), "human", "真人复核: 看报告与预览, 正反例签字"),
    ("candidate", ("review",), "human", "隔离候选: 人工批准后进隔离实机, 不进主包"),
)
_HUMAN_ONLY_STAGES = frozenset({"review", "candidate"})


def character_pipeline_template(char_id: str, routes: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """统一角色生产 DAG: 角色 -> 武器/动作 -> 技能 -> 特效 -> 验收 -> 复核 -> 隔离候选。"""
    if not isinstance(char_id, str) or len(char_id) > 40 or not ID_RE.fullmatch(char_id):
        raise PlanError("角色编号非法")
    routes = dict(routes or {})
    stages = {s[0] for s in _PIPELINE}
    for stage, route in routes.items():
        if stage not in stages:
            raise PlanError(f"未知阶段 {stage}")
        if route not in ROUTES:
            raise PlanError(f"阶段 {stage} 路由非法")
        if stage in _HUMAN_ONLY_STAGES and route != "human":
            raise PlanError(f"阶段 {stage} 只能由真人执行")
    return [{"id": f"{char_id}.{name}", "deps": [f"{char_id}.{d}" for d in deps],
             "route": routes.get(name, route), "summary": f"[{char_id}] {text}"}
            for name, deps, route, text in _PIPELINE]


def _check_actor(name: Any) -> str:
    if not isinstance(name, str) or not ACTOR_RE.fullmatch(name):
        raise StateError("操作人标识无效")
    return name


def _check_human(name: Any) -> str:
    name = _check_actor(name)
    if name.lower() in FORBIDDEN_REVIEWERS:
        raise StateError("必须由真人审批或复核")
    return name


_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS tickets(
        id TEXT PRIMARY KEY, seq INTEGER NOT NULL UNIQUE, route TEXT NOT NULL,
        deps_json TEXT NOT NULL, summary_sha256 TEXT NOT NULL, preview TEXT NOT NULL,
        state TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0, token TEXT,
        lease_until REAL, external_id TEXT UNIQUE, result_digest TEXT,
        reserved_by TEXT, submitted_by TEXT, updated REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS external_refs(
        external_id TEXT PRIMARY KEY, ticket_id TEXT NOT NULL,
        attempt INTEGER NOT NULL, registered REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS events(
        n INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, ticket_id TEXT,
        from_state TEXT, to_state TEXT, actor TEXT NOT NULL, note TEXT NOT NULL)""",
)


class PlanStore:
    """一个库文件 = 一个计划版本。新版本用新库文件, 旧文件即回退点。"""

    def __init__(self, path: str, *, clock: Callable[[], float] = time.time,
                 max_external: int = MAX_EXTERNAL_HARD) -> None:
        if isinstance(max_external, bool) or not isinstance(max_external, int) \
                or not 1 <= max_external <= MAX_EXTERNAL_HARD:
            raise PlanError(f"外部并发只能是 1..{MAX_EXTERNAL_HARD}")
        self._clock = clock
        self._max_external = max_external
        self._db: sqlite3.Connection | None = sqlite3.connect(path, isolation_level=None, timeout=10.0)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.execute("PRAGMA busy_timeout=10000")
        for stmt in _SCHEMA:
            self._db.execute(stmt)
        row = self._db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()
        if row is not None and row[0] != str(SCHEMA_VERSION):
            self.close()
            raise PlanError(f"库结构版本 {row[0]} 与本模块 {SCHEMA_VERSION} 不符")

    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        if self._db is None:
            raise StateError("库已关闭")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield self._db
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        else:
            self._db.execute("COMMIT")

    @staticmethod
    def _meta(c: sqlite3.Connection, key: str) -> str | None:
        row = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    @staticmethod
    def _row(c: sqlite3.Connection, tid: str) -> sqlite3.Row:
        row = c.execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
        if row is None:
            raise StateError(f"未知工单 {tid!r}")
        return row

    def _event(self, c: sqlite3.Connection, tid: str | None, frm: str | None, to: str | None,
               actor: str, note: str = "") -> None:
        c.execute("INSERT INTO events(ts,ticket_id,from_state,to_state,actor,note) VALUES(?,?,?,?,?,?)",
                  (self._clock(), tid, frm, to, actor, redact(note, 200)))

    def _set(self, c: sqlite3.Connection, r: sqlite3.Row, to: str, actor: str, note: str = "", **cols: Any) -> None:
        cols["state"] = to
        cols["updated"] = self._clock()
        assign = ", ".join(f"{k}=?" for k in cols)
        c.execute(f"UPDATE tickets SET {assign} WHERE id=?", (*cols.values(), r["id"]))
        self._event(c, r["id"], r["state"], to, actor, note)

    _CLEAR = {"token": None, "lease_until": None, "external_id": None, "result_digest": None,
              "reserved_by": None, "submitted_by": None}

    # ---- 计划与审批 ----
    def load_plan(self, raw: Any) -> str:
        tickets = parse_tickets(raw)
        fp = plan_fingerprint(tickets)
        now = self._clock()
        with self._tx() as c:
            old = self._meta(c, "fingerprint")
            if old is not None:
                if old != fp:
                    raise PlanError("库中已有不同指纹的计划, 拒绝覆盖; 新版本请用新库文件")
                return fp
            c.execute("INSERT INTO meta VALUES('schema',?)", (str(SCHEMA_VERSION),))
            c.execute("INSERT INTO meta VALUES('fingerprint',?)", (fp,))
            for seq, t in enumerate(tickets):
                c.execute("INSERT INTO tickets(id,seq,route,deps_json,summary_sha256,preview,state,attempt,updated)"
                          " VALUES(?,?,?,?,?,?,?,0,?)",
                          (t.id, seq, t.route, json.dumps(list(t.deps)), t.summary_sha256, t.preview, PENDING, now))
                self._event(c, t.id, None, PENDING, "load")
        return fp

    def approve_plan(self, fingerprint: str, approver: str) -> None:
        who = _check_human(approver)
        with self._tx() as c:
            fp = self._meta(c, "fingerprint")
            if fp is None:
                raise StateError("尚未载入计划")
            if fingerprint != fp:
                raise StateError("审批指纹不匹配, 计划内容已变化")
            if self._meta(c, "approved_by"):
                return
            c.execute("INSERT INTO meta VALUES('approved_by',?)", (who,))
            c.execute("INSERT INTO meta VALUES('approved_at',?)", (repr(self._clock()),))
            self._event(c, None, None, None, who, "approve plan " + fp[:12])

    # ---- 预留与交接 ----
    def reserve_next(self, actor: str, *, lease_sec: float = 900.0,
                     ticket_id: str | None = None) -> dict[str, Any] | None:
        actor = _check_actor(actor)
        if isinstance(lease_sec, bool) or not isinstance(lease_sec, (int, float)) or not 0 < lease_sec <= 86400:
            raise PlanError("租约秒数须在 (0, 86400]")
        now = self._clock()
        with self._tx() as c:
            if not self._meta(c, "approved_by"):
                raise StateError("计划未经人工审批")
            rows = c.execute("SELECT * FROM tickets ORDER BY seq").fetchall()
            state = {r["id"]: r["state"] for r in rows}
            active = sum(1 for r in rows if r["route"] in EXTERNAL_ROUTES and r["state"] in EXTERNAL_SLOT_STATES)
            for r in rows:
                if ticket_id is not None and r["id"] != ticket_id:
                    continue
                if r["state"] != PENDING:
                    continue
                if any(state[d] != ACCEPTED for d in json.loads(r["deps_json"])):
                    continue
                if r["route"] in EXTERNAL_ROUTES and active >= self._max_external:
                    continue
                self._set(c, r, RESERVED, actor, "reserve", token=uuid.uuid4().hex,
                          attempt=r["attempt"] + 1, lease_until=now + lease_sec, reserved_by=actor)
                return self._packet(c, r["id"])
        return None

    def _packet(self, c: sqlite3.Connection, tid: str) -> dict[str, Any]:
        r = self._row(c, tid)
        deps = [{"id": d, "result_digest": self._row(c, d)["result_digest"]} for d in json.loads(r["deps_json"])]
        return {"plan_fingerprint": self._meta(c, "fingerprint"), "ticket_id": tid, "route": r["route"],
                "external": r["route"] in EXTERNAL_ROUTES, "attempt": r["attempt"], "token": r["token"],
                "summary_preview": r["preview"], "summary_sha256": r["summary_sha256"], "deps": deps,
                "external_id": r["external_id"], "notice": HANDOFF_NOTICE}

    def handoff_packet(self, ticket_id: str) -> dict[str, Any]:
        with self._tx() as c:
            if self._row(c, ticket_id)["state"] not in (RESERVED, DISPATCHED):
                raise StateError("只有已预留或已派出的工单有交接包")
            return self._packet(c, ticket_id)

    # ---- 外部编号 ----
    def _bind_external(self, c: sqlite3.Connection, r: sqlite3.Row, ext: str, actor: str) -> None:
        if c.execute("SELECT 1 FROM external_refs WHERE external_id=?", (ext,)).fetchone():
            raise StateError("外部编号已登记过, 不能复用")
        c.execute("INSERT INTO external_refs VALUES(?,?,?,?)", (ext, r["id"], r["attempt"], self._clock()))
        self._set(c, r, DISPATCHED, actor, "bind external id", external_id=ext, lease_until=None)

    def register_external_id(self, ticket_id: str, token: str, external_id: str, actor: str) -> None:
        actor = _check_actor(actor)
        if not isinstance(external_id, str) or not EXT_ID_RE.fullmatch(external_id):
            raise PlanError("外部编号格式非法")
        with self._tx() as c:
            r = self._row(c, ticket_id)
            if r["route"] not in EXTERNAL_ROUTES:
                raise StateError("非外部线路没有外部编号")
            if r["state"] == DISPATCHED and r["external_id"] == external_id and r["token"] == token:
                return  # 幂等: 崩溃后重登同一编号
            if r["state"] != RESERVED or r["token"] != token:
                raise StateError("工单不在本次预留状态或令牌不符")
            self._bind_external(c, r, external_id, actor)

    # ---- 结果、失败、复核 ----
    def submit_result(self, ticket_id: str, token: str, digest: str, actor: str) -> None:
        actor = _check_actor(actor)
        if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
            raise PlanError("结果摘要须为64位小写sha256")
        with self._tx() as c:
            r = self._row(c, ticket_id)
            if r["token"] != token:
                raise StateError("令牌不符")
            if r["state"] == REVIEW and r["result_digest"] == digest:
                return
            ok = r["state"] == DISPATCHED or (r["state"] == RESERVED and r["route"] not in EXTERNAL_ROUTES)
            if not ok:
                raise StateError("当前状态不能提交结果(外部单须先登记编号)")
            self._set(c, r, REVIEW, actor, "submit", result_digest=digest, submitted_by=actor, lease_until=None)

    def mark_failed(self, ticket_id: str, token: str, actor: str, note: str = "") -> None:
        actor = _check_actor(actor)
        with self._tx() as c:
            r = self._row(c, ticket_id)
            if r["state"] not in (RESERVED, DISPATCHED) or r["token"] != token:
                raise StateError("当前状态不能标记失败或令牌不符")
            self._set(c, r, FAILED, actor, note, lease_until=None)

    def review(self, ticket_id: str, reviewer: str, accept: bool, note: str = "") -> None:
        """唯一能进入 accepted 的入口: 真人、且不是本单预留人或提交人。"""
        who = _check_human(reviewer)
        if not isinstance(accept, bool):
            raise PlanError("accept 必须是布尔值")
        with self._tx() as c:
            r = self._row(c, ticket_id)
            if r["state"] != REVIEW:
                raise StateError("工单不在待复核状态")
            if who in (r["submitted_by"], r["reserved_by"]):
                raise StateError("复核人不能是执行人或提交人")
            self._set(c, r, ACCEPTED if accept else FAILED, who, note)

    def resolve_failure(self, ticket_id: str, reviewer: str, action: str, note: str = "") -> None:
        who = _check_human(reviewer)
        if action not in ("requeue", "abandon"):
            raise PlanError("action 只能是 requeue 或 abandon")
        with self._tx() as c:
            r = self._row(c, ticket_id)
            if r["state"] != FAILED:
                raise StateError("工单未失败")
            if action == "requeue":
                self._set(c, r, PENDING, who, note, **self._CLEAR)
            else:
                self._set(c, r, ABANDONED, who, note)

    # ---- 恢复 ----
    def recover(self, actor: str = "recover") -> list[str]:
        """租约过期的预留单改为 uncertain(可能已人工发出); 绝不重派。"""
        actor = _check_actor(actor)
        now = self._clock()
        with self._tx() as c:
            rows = c.execute("SELECT * FROM tickets WHERE state=? AND lease_until IS NOT NULL AND lease_until<?"
                             " ORDER BY seq", (RESERVED, now)).fetchall()
            for r in rows:
                self._set(c, r, UNCERTAIN, actor, "lease expired", token=None, lease_until=None)
            return [r["id"] for r in rows]

    def resolve_uncertain(self, ticket_id: str, reviewer: str, external_id: str | None = None) -> None:
        """真人裁定: 给出外部编号表示已发出; 不给表示确认未发出, 回到 pending。"""
        who = _check_human(reviewer)
        with self._tx() as c:
            r = self._row(c, ticket_id)
            if r["state"] != UNCERTAIN:
                raise StateError("工单不在歧义状态")
            if external_id is None:
                self._set(c, r, PENDING, who, "confirmed not sent", **self._CLEAR)
                return
            if r["route"] not in EXTERNAL_ROUTES:
                raise StateError("非外部线路没有外部编号")
            if not isinstance(external_id, str) or not EXT_ID_RE.fullmatch(external_id):
                raise PlanError("外部编号格式非法")
            self._bind_external(c, r, external_id, who)

    # ---- 只读 ----
    def status(self) -> dict[str, Any]:
        with self._tx() as c:
            rows = c.execute("SELECT * FROM tickets ORDER BY seq").fetchall()
            fp, approved = self._meta(c, "fingerprint"), self._meta(c, "approved_by")
        counts = {s: 0 for s in ALL_STATES}
        st = {r["id"]: r["state"] for r in rows}
        blocked: set[str] = set()
        tickets = []
        for r in rows:
            counts[r["state"]] += 1
            deps = json.loads(r["deps_json"])
            if any(st[d] == ABANDONED or d in blocked for d in deps):
                blocked.add(r["id"])
            tickets.append({"id": r["id"], "route": r["route"], "state": r["state"], "attempt": r["attempt"],
                            "external_id": r["external_id"], "blocked": r["id"] in blocked})
        return {"execution": "offline-plan-only", "fingerprint": fp, "approved": bool(approved),
                "counts": counts, "external_limit": self._max_external,
                "external_active": sum(1 for r in rows if r["route"] in EXTERNAL_ROUTES
                                       and r["state"] in EXTERNAL_SLOT_STATES),
                "tickets": tickets}

    def events(self, ticket_id: str | None = None) -> list[dict[str, Any]]:
        with self._tx() as c:
            q = "SELECT * FROM events" + (" WHERE ticket_id=?" if ticket_id else "") + " ORDER BY n"
            return [dict(r) for r in c.execute(q, (ticket_id,) if ticket_id else ())]


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="toolchain_plan", description="MC-Factory P0 离线计划(不联网、不启进程)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate").add_argument("tickets")
    sub.add_parser("template").add_argument("char_id")
    s = sub.add_parser("init"); s.add_argument("db"); s.add_argument("tickets")
    s = sub.add_parser("approve"); s.add_argument("db"); s.add_argument("fingerprint"); s.add_argument("approver")
    s = sub.add_parser("next"); s.add_argument("db"); s.add_argument("actor")
    s = sub.add_parser("register")
    for a in ("db", "ticket", "token", "external_id", "actor"):
        s.add_argument(a)
    sub.add_parser("recover").add_argument("db")
    sub.add_parser("status").add_argument("db")
    a = p.parse_args(argv)
    try:
        if a.cmd == "validate":
            ts = parse_tickets(_load_json(a.tickets))
            out: Any = {"fingerprint": plan_fingerprint(ts), "order": [t.id for t in ts],
                        "external_tickets": sum(t.route in EXTERNAL_ROUTES for t in ts)}
        elif a.cmd == "template":
            out = character_pipeline_template(a.char_id)
        else:
            store = PlanStore(a.db)
            try:
                if a.cmd == "init":
                    out = {"fingerprint": store.load_plan(_load_json(a.tickets)), "next": "需真人 approve"}
                elif a.cmd == "approve":
                    store.approve_plan(a.fingerprint, a.approver); out = {"approved": True}
                elif a.cmd == "next":
                    out = store.reserve_next(a.actor)
                elif a.cmd == "register":
                    store.register_external_id(a.ticket, a.token, a.external_id, a.actor); out = {"registered": True}
                elif a.cmd == "recover":
                    out = {"uncertain": store.recover()}
                else:
                    out = store.status()
            finally:
                store.close()
    except (PlanError, StateError, OSError, json.JSONDecodeError, sqlite3.Error) as e:
        print(f"错误: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    sys.exit(main())

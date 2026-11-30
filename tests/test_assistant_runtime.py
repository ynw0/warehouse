# -*- coding: utf-8 -*-
"""物料小助手运行时：记忆隔离、确认单、压缩、思考参数和工具范围。"""


def _login(client, username, password):
    resp = client.post("/api/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_json()["user"]


def _user(db, username):
    cursor = db.cursor()
    cursor.execute("SELECT * FROM users WHERE username = ?", (username,))
    user = dict(cursor.fetchone())
    cursor.execute(
        """
        SELECT r.code
        FROM roles r
        JOIN user_roles ur ON ur.role_id = r.id
        WHERE ur.user_id = ?
        """,
        (user["id"],),
    )
    user["role_codes"] = [row["code"] for row in cursor.fetchall()]
    return user


def test_memory_is_isolated_by_user(client):
    _login(client, "admin", "admin")
    resp = client.put("/api/ai/assistant/memory", json={"body": "管理员记得蓝色货架"})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["memory"] == "管理员记得蓝色货架"

    _login(client, "testuser", "test")
    resp = client.get("/api/ai/assistant/memory")
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()["memory"] == ""

    _login(client, "admin", "admin")
    resp = client.get("/api/ai/assistant/memory")
    assert resp.get_json()["memory"] == "管理员记得蓝色货架"


def test_delete_material_only_creates_confirmation(client, db):
    _login(client, "admin", "admin")
    resp = client.post(
        "/api/material-master",
        json={"material_code": "10200100018881", "name": "确认单物料", "unit": "个"},
    )
    assert resp.status_code == 200, resp.get_data(as_text=True)
    material_id = resp.get_json()["material"]["id"]
    from warehouse_suit.assistant.tools import execute_tool

    result = execute_tool(
        "delete_material",
        {"material_id": material_id},
        {
            "conn": db,
            "user": _user(db, "admin"),
            "ip": "",
            "optional_active_user_id": None,
            "allowed": ["delete_material"],
            "depth": 0,
        },
    )
    assert result["ok"] is True
    assert result["confirmations"][0]["action"] == "delete_material"
    cursor = db.cursor()
    cursor.execute("SELECT COUNT(*) AS n FROM materials WHERE id = ?", (material_id,))
    assert int(cursor.fetchone()["n"]) == 1
    cursor.execute(
        "SELECT status FROM assistant_confirmations WHERE action = 'delete_material'"
    )
    assert cursor.fetchone()["status"] == "pending"


def test_compact_keeps_tool_pair_and_respects_limit():
    from warehouse_suit.assistant.compact import keep_tail, needs_compact

    rows = [
        {"role": "user", "id": 1, "content": "a"},
        {"role": "assistant", "id": 2, "content": "b"},
        {"role": "tool", "id": 3, "content": "c"},
        {"role": "user", "id": 4, "content": "d"},
        {"role": "assistant", "id": 5, "content": "e"},
        {"role": "tool", "id": 6, "content": "f"},
    ]
    older, kept = keep_tail(rows, 4)
    assert [row["id"] for row in older] == [1]
    assert kept[0]["role"] == "assistant"
    profile = {"context_tokens": 32768, "max_output_tokens": 4096}
    assert needs_compact(rows, profile) is False
    huge = [dict(row) for row in rows]
    huge[0]["content"] = "字" * 60000
    assert needs_compact(huge, profile) is True


def test_thinking_fields_follow_level_and_style():
    from warehouse_suit.assistant.profile import thinking_fields

    profile = {
        "capabilities": {"reasoning": True},
        "thinking_levels": ["off", "low", "medium", "high"],
        "thinking_style": "reasoning_effort",
    }
    assert thinking_fields(profile, "off") == {}
    assert thinking_fields(profile, "high") == {"reasoning_effort": "high"}
    enabled = dict(profile)
    enabled["thinking_style"] = "enable_thinking"
    assert thinking_fields(enabled, "high") == {"enable_thinking": True, "reasoning_effort": "high"}
    disabled = dict(profile)
    disabled["capabilities"] = {"reasoning": False}
    assert thinking_fields(disabled, "high") == {}


def test_child_tools_cannot_delete_or_spawn(db):
    from warehouse_suit.assistant.tools import execute_tool, tool_names

    assert "delete_material" not in tool_names("coding")
    assert "task" not in tool_names("coding")
    assert "delete_material" not in tool_names("lookup")
    assert "task" not in tool_names("lookup")
    assert "delete_material" in tool_names("parent")
    assert "task" in tool_names("parent")
    denied = execute_tool("delete_material", {}, {"allowed": tool_names("lookup"), "conn": db})
    assert denied["ok"] is False


def test_attachment_stays_with_its_owner(db, tmp_path, monkeypatch):
    monkeypatch.setattr("warehouse_suit.assistant.files.DATA_DIR", tmp_path)
    from warehouse_suit.assistant.files import _resolve_relative, load_files, save_upload

    saved = save_upload(db, 1, "note.txt", "只要这个用户能读".encode("utf-8"))
    assert str(saved["id"])
    loaded = load_files(db.cursor(), 1, [saved["id"]])
    assert loaded[0]["original_name"] == "note.txt"
    try:
        load_files(db.cursor(), 2, [saved["id"]])
    except ValueError as exc:
        assert "附件不存在" in str(exc)
    else:
        raise AssertionError("其他用户不该读到这份附件")
    try:
        _resolve_relative("../secret.txt")
    except ValueError as exc:
        assert "附件路径无效" in str(exc)
    else:
        raise AssertionError("附件路径不能跳出数据目录")


def test_chat_sends_thinking_only_when_enabled(db):
    from warehouse_suit.assistant.loop import iter_chat

    user = _user(db, "admin")
    calls = []

    def complete_events(payload):
        calls.append(payload)
        if len(calls) == 1:
            return [{
                "type": "_message",
                "message": {
                    "content": "",
                    "reasoning": "先看记忆",
                    "tool_calls": [{"id": "call_1", "name": "memory_get", "arguments": "{}"}],
                    "usage": {"input": 10, "output": 2, "reasoning": 1},
                },
            }]
        return [{
            "type": "_message",
            "message": {
                "content": "记得你喜欢蓝色货架",
                "reasoning": "",
                "tool_calls": [],
                "usage": {"input": 12, "output": 4, "reasoning": 0},
            },
        }]

    def quiet(payload):
        raise AssertionError("这轮不该再请求模型")

    events = list(iter_chat(
        db,
        user,
        question="我有什么偏好",
        session_id=None,
        file_ids=[],
        thinking_level="high",
        model="test-model",
        client_ip="",
        optional_active_user_id=None,
        complete_events=complete_events,
        complete_quiet=quiet,
    ))
    assert calls[0]["reasoning_effort"] == "high"
    assert any(event.get("type") == "text" and "蓝色货架" in event.get("text", "") for event in events)

    calls.clear()
    list(iter_chat(
        db,
        user,
        question="再问一次",
        session_id=None,
        file_ids=[],
        thinking_level="off",
        model="test-model",
        client_ip="",
        optional_active_user_id=None,
        complete_events=complete_events,
        complete_quiet=quiet,
    ))
    assert "reasoning_effort" not in calls[0]
    assert "enable_thinking" not in calls[0]


def test_custom_thinking_levels_send_configured_payload(client, db):
    from warehouse_suit.assistant.profile import load_profile, thinking_fields

    _login(client, "admin", "admin")
    response = client.post("/api/ai/config", json={"ai_model_profile": {
        "context_tokens": 32768,
        "max_output_tokens": 4096,
        "capabilities": {"reasoning": True, "tools": True, "vision": False},
        "thinking_options": [
            {"id": "off", "label": "关闭", "enabled": True, "fields": {"chat_template_kwargs": {"enable_thinking": False}}},
            {"id": "deep", "label": "深度", "enabled": True, "fields": {"reasoning_effort": "xhigh"}},
            {"id": "disabled", "label": "停用", "enabled": False, "fields": {}},
        ],
        "default_thinking": "deep",
        "request_parameters": {"temperature": 0.6, "top_p": 0.9},
    }})
    assert response.status_code == 200, response.get_data(as_text=True)
    profile = load_profile(db.cursor())
    assert profile["thinking_levels"] == ["off", "deep"]
    assert thinking_fields(profile, "off") == {"chat_template_kwargs": {"enable_thinking": False}}
    assert thinking_fields(profile, "deep") == {"reasoning_effort": "xhigh"}
    session = client.get("/api/ai/assistant/session").get_json()
    assert session["profile"]["thinking_options"][1]["label"] == "深度"

    from warehouse_suit.assistant.loop import iter_chat
    calls = []
    def complete(payload):
        calls.append(payload)
        return [{"type": "_message", "message": {"content": "收到", "tool_calls": [], "usage": {}}}]
    list(iter_chat(
        db, _user(db, "admin"), question="你好", session_id=None, file_ids=[],
        thinking_level="deep", model="test-model", client_ip="", optional_active_user_id=None,
        complete_events=complete, complete_quiet=lambda payload: "",
    ))
    assert calls[0]["temperature"] == 0.6
    assert calls[0]["top_p"] == 0.9
    assert calls[0]["reasoning_effort"] == "xhigh"


def test_detect_thinking_rejects_ignored_parameters(client, monkeypatch):
    from warehouse_suit.assistant import model_probe

    _login(client, "admin", "admin")
    monkeypatch.setattr(model_probe, "openai_model_list", lambda *args: [{"id": "test-model"}])
    monkeypatch.setattr(model_probe, "_chat", lambda *args: {"status": "accepted", "reasoning": False})
    response = client.post("/api/ai/model-detect", json={
        "ai_base_url": "http://model.test/v1", "model": "test-model",
    })
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_json()
    assert [item["id"] for item in data["thinking_options"]] == ["off"]
    assert "未提供可验证" in data["method"]


def test_detect_thinking_uses_service_validated_levels(client, monkeypatch):
    from warehouse_suit.assistant import model_probe

    _login(client, "admin", "admin")
    monkeypatch.setattr(model_probe, "openai_model_list", lambda *args: [{"id": "test-model"}])
    def probe(base_url, key, model, fields):
        effort = fields.get("reasoning_effort")
        return {"status": "accepted" if effort in {"low", "high"} else "rejected", "reasoning": False}
    monkeypatch.setattr(model_probe, "_chat", probe)
    response = client.post("/api/ai/model-detect", json={
        "ai_base_url": "http://model.test/v1", "model": "test-model",
    })
    assert response.status_code == 200
    assert [item["id"] for item in response.get_json()["thinking_options"]] == ["off", "low", "high"]


def test_claim_confirmation_uses_existing_code_and_office_project(client, db):
    import json
    from warehouse_suit.assistant.tools import execute_tool

    user = _login(client, "warehouse", "test")
    material = client.post("/api/material-master", json={
        "material_code": "10103901010060", "name": "电池", "brand_model": "南孚",
        "spec": "7号电池", "unit": "粒",
    })
    assert material.status_code == 200, material.get_data(as_text=True)
    material_id = material.get_json()["material"]["id"]
    inbound = client.post("/api/stock/in", json={
        "material_id": material_id, "quantity": 22, "total_amount": 22, "purchase_project": "办公",
    })
    assert inbound.status_code == 200, inbound.get_data(as_text=True)
    before = db.execute("SELECT COUNT(*) FROM workflow_forms").fetchone()[0]
    result = execute_tool("create_workflow", {
        "form_type": "claim", "project_code": "办公",
        "items": [{"material_code": "10103901010060", "material_name": "电池",
                   "brand_model": "南孚", "spec": "7号电池", "request_quantity": 2}],
    }, {
        "conn": db, "user": _user(db, "warehouse"), "ip": "",
        "optional_active_user_id": None, "allowed": ["create_workflow"], "depth": 0,
    })
    assert result["ok"] is True, result
    confirmation = result["confirmations"][0]
    assert confirmation["action"] == "create_workflow"
    assert "10103901010060" in confirmation["summary"]
    assert db.execute("SELECT COUNT(*) FROM workflow_forms").fetchone()[0] == before
    stored = db.execute("SELECT payload_json FROM assistant_confirmations WHERE id = ?", (confirmation["id"],)).fetchone()
    payload = json.loads(stored["payload_json"])
    assert payload["items"][0]["material_id"] == material_id
    assert payload["items"][0]["purchase_project"] == "办公"
    assert confirmation["preview"] == payload
    pending = client.get("/api/ai/assistant/confirmations").get_json()["items"]
    restored = next(item for item in pending if item["id"] == confirmation["id"])
    assert restored["preview"] == payload
    confirmed = client.post(f"/api/ai/assistant/confirmations/{confirmation['id']}/confirm", json={})
    assert confirmed.status_code == 200, confirmed.get_data(as_text=True)
    form = db.execute("SELECT id FROM workflow_forms WHERE form_type = 'claim' ORDER BY id DESC").fetchone()
    line = db.execute("SELECT material_code, request_quantity, purchase_project FROM workflow_items WHERE form_id = ?", (form["id"],)).fetchone()
    assert tuple(line) == ("10103901010060", 2, "办公")


def test_claim_confirmation_rejects_incorrect_material_code(client, db):
    from warehouse_suit.assistant.tools import execute_tool

    _login(client, "admin", "admin")
    result = execute_tool("create_workflow", {
        "form_type": "claim", "project_code": "办公",
        "items": [{"material_code": "10103901010080", "material_name": "电池", "request_quantity": 2}],
    }, {
        "conn": db, "user": _user(db, "admin"), "ip": "",
        "optional_active_user_id": None, "allowed": ["create_workflow"], "depth": 0,
    })
    assert result["ok"] is False
    assert "不存在" in result["text"]


def test_existing_material_code_is_not_rewritten_in_chat(db):
    from warehouse_suit.assistant.loop import iter_chat

    cursor = db.cursor()
    cursor.execute(
        "INSERT INTO materials (material_code, name, unit, created_at, updated_at) VALUES (?, ?, ?, datetime('now'), datetime('now'))",
        ("10103901010060", "电池", "粒"),
    )
    db.commit()
    def complete(payload):
        return [{"type": "_message", "message": {
            "content": "7号电池编码为 10103901010060", "tool_calls": [], "usage": {},
        }}]
    def quiet(payload):
        raise AssertionError("现有物料编码不应被改写")
    events = list(iter_chat(
        db, _user(db, "admin"), question="查询7号电池", session_id=None, file_ids=[],
        thinking_level="off", model="test-model", client_ip="", optional_active_user_id=None,
        complete_events=complete, complete_quiet=quiet,
    ))
    assert any(event.get("text") == "7号电池编码为 10103901010060" for event in events)


def test_session_restore_only_shows_requested_workflow_detail_links():
    import json
    from warehouse_suit.assistant.session_store import present_messages

    rows = [
        {"id": 1, "role": "assistant", "content": "", "tool_calls": [{"name": "list_workflows"}]},
        {"id": 2, "role": "tool", "content": json.dumps({"data": {"items": [
            {"id": 42, "form_no": "YS2026110501", "status": "completed"},
        ]}}), "tool_calls": {"name": "list_workflows"}},
    ]
    assert "workflows" not in present_messages(rows)[0]
    rows.append({
        "id": 3, "role": "tool", "tool_calls": {"name": "get_workflow"},
        "content": json.dumps({
            "show_workflow_link": True,
            "data": {"id": 43, "form_no": "YS2026110502", "status": "acceptance"},
        }),
    })
    assert [item["id"] for item in present_messages(rows)[0]["workflows"]] == [43]


def test_list_my_todos_returns_only_current_user_and_paginates(client, db):
    import json
    from warehouse_suit.assistant.tools import execute_tool, tool_names
    from warehouse_suit.todo_service import pending_tasks_for_user

    admin = _login(client, "admin", "admin")
    warehouse_id = db.execute("SELECT id FROM users WHERE username = 'warehouse'").fetchone()[0]
    for number, assignee, status, step in [
        ("YS2026110501", admin["id"], "pending", "acceptance"),
        ("YS2026110502", warehouse_id, "pending", "acceptance"),
        ("YS2026110503", admin["id"], "completed", "acceptance"),
    ]:
        form_id = db.execute(
            "INSERT INTO workflow_forms (form_no, form_type, status, current_step) VALUES (?, 'acceptance', 'acceptance', 'acceptance')",
            (number,),
        ).lastrowid
        db.execute(
            "INSERT INTO workflow_tasks (form_id, step_code, assignee_id, status) VALUES (?, ?, ?, ?)",
            (form_id, step, assignee, status),
        )
    db.execute(
        "INSERT INTO stocktake_forms (form_no, status, supervisor_id) VALUES ('PD2026110501', 'supervisor', ?)",
        (admin["id"],),
    )
    db.execute(
        "INSERT INTO stocktake_forms (form_no, status, supervisor_id) VALUES ('PD2026110502', 'supervisor', ?)",
        (warehouse_id,),
    )
    db.commit()
    user = _user(db, "admin")
    context = {"conn": db, "user": user, "allowed": tool_names("parent"), "depth": 0}
    result = execute_tool("list_my_todos", {"limit": 1}, context)
    assert result["ok"] is True
    first = json.loads(result["text"])
    assert first["has_more"] is True
    second = json.loads(execute_tool("list_my_todos", {"limit": 1, "offset": 1}, context)["text"])
    assert second["has_more"] is False
    assert {first["items"][0]["form_no"], second["items"][0]["form_no"]} == {"YS2026110501", "PD2026110501"}
    # 原有管理员待办页面继续展示其可处理的全部事项。
    assert len(pending_tasks_for_user(db.cursor(), user, 20)) == 4
    assert "list_my_todos" in tool_names("lookup")
    assert "list_my_todos" not in tool_names("coding")


def test_assistant_answers_personal_todos_with_dedicated_tool(db):
    import json
    from warehouse_suit.assistant.loop import iter_chat

    user = _user(db, "warehouse")
    form_id = db.execute(
        "INSERT INTO workflow_forms (form_no, form_type, status, current_step) VALUES ('YS2026110509', 'acceptance', 'acceptance', 'acceptance')"
    ).lastrowid
    db.execute(
        "INSERT INTO workflow_tasks (form_id, step_code, assignee_id, status) VALUES (?, 'acceptance', ?, 'pending')",
        (form_id, user["id"]),
    )
    db.commit()
    requests = []
    def complete(payload):
        requests.append(payload)
        if len(requests) == 1:
            return [{"type": "_message", "message": {
                "content": "", "tool_calls": [{"id": "call_todo", "name": "list_my_todos", "arguments": "{}"}],
                "usage": {},
            }}]
        tool_result = next(message for message in payload["messages"] if message["role"] == "tool")
        assert json.loads(tool_result["content"])["items"][0]["form_no"] == "YS2026110509"
        return [{"type": "_message", "message": {"content": "你有待办 YS2026110509", "tool_calls": [], "usage": {}}}]
    events = list(iter_chat(
        db, user, question="我的账号有哪些待办", session_id=None, file_ids=[],
        thinking_level="off", model="test-model", client_ip="", optional_active_user_id=None,
        complete_events=complete, complete_quiet=lambda payload: "",
    ))
    assert len(requests) == 2
    assert any(event.get("type") == "text" and "YS2026110509" in event.get("text", "") for event in events)


def test_automatic_memory_tool_persists_preferences_across_sessions_and_users(db):
    import json
    from warehouse_suit.assistant.loop import iter_chat
    from warehouse_suit.assistant.memory import get_memory, save_memory

    user = _user(db, "admin")
    other = _user(db, "warehouse")
    save_memory(db, user["id"], "我负责办公物料。")
    calls = []
    def complete(payload):
        calls.append(payload)
        prompt = payload["messages"][0]["content"]
        assert "即使没有说记住" in prompt
        assert "我负责办公物料。" in prompt
        if len(calls) == 1:
            return [{"type": "_message", "message": {
                "content": "", "tool_calls": [{
                    "id": "memory_auto", "name": "memory_save",
                    "arguments": json.dumps({"body": "我负责办公物料。\n回复先给结论，数量保留两位小数。"}, ensure_ascii=False),
                }], "usage": {},
            }}]
        return [{"type": "_message", "message": {"content": "收到。", "tool_calls": [], "usage": {}}}]

    def quiet(payload):
        raise AssertionError("记忆维护应使用本轮工具调用")

    args = dict(file_ids=[], thinking_level="off", model="test-model", client_ip="",
                optional_active_user_id=None, complete_events=complete, complete_quiet=quiet)
    list(iter_chat(db, user, question="我平时喜欢先看结论，数量统一保留两位小数。", session_id=None, **args))
    assert get_memory(db.cursor(), user["id"]) == "我负责办公物料。\n回复先给结论，数量保留两位小数。"
    assert get_memory(db.cursor(), other["id"]) == ""
    list(iter_chat(db, user, question="你好", session_id=None, **args))
    assert "数量保留两位小数" in calls[-1]["messages"][0]["content"]


def test_assistant_can_continue_beyond_six_tool_rounds_and_reports_exhaustion():
    import time
    import pytest
    from warehouse_suit.assistant.loop import run_loop
    from warehouse_suit.assistant.limits import MAX_ROUNDS

    count = 0
    def complete(payload):
        nonlocal count
        count += 1
        calls = [{"id": f"call_{count}", "name": "memory_get", "arguments": "{}"}] if count <= 7 else []
        return [{"type": "_message", "message": {"content": "" if calls else "分类已完成", "tool_calls": calls}}]

    args = dict(messages=[], profile={"max_output_tokens": 256, "capabilities": {"reasoning": False}},
                thinking_level="off", model="test", tool_defs=[{"type": "function"}],
                execute=lambda *_: {"ok": True, "text": "{}"}, complete_events=complete,
                record=lambda *_: 1, deadline=time.monotonic() + 600)
    events = list(run_loop(**args, max_rounds=MAX_ROUNDS))
    assert count == 8
    assert events[-1]["result"]["content"] == "分类已完成"

    count = 0
    args["messages"] = []
    with pytest.raises(RuntimeError, match="2 轮上限"):
        list(run_loop(**args, max_rounds=2))


def test_assistant_shared_deadline_allows_long_classification(monkeypatch):
    import pytest
    from warehouse_suit.assistant.limits import check_deadline

    monkeypatch.setattr("warehouse_suit.assistant.limits.time.monotonic", lambda: 180)
    check_deadline(600)
    with pytest.raises(TimeoutError, match="600 秒"):
        check_deadline(179)


def test_acceptance_reminder_confirms_actual_assignees_and_skips_changed_tasks(client, db):
    import json

    from flask import session

    from warehouse_suit.assistant.tools import execute_tool, tool_names

    _login(client, "admin", "admin")
    admin = _user(db, "admin")
    assignee = _user(db, "warehouse")
    applicant = _user(db, "testuser")
    cursor = db.cursor()
    cursor.execute("""
        INSERT INTO workflow_forms (form_no, form_type, title, status, current_step, applicant_id)
        VALUES ('YS-REMIND', 'acceptance', '催办验收', 'acceptance', 'acceptance', ?)
    """, (applicant["id"],))
    form_id = cursor.lastrowid
    task_ids = []
    for user in (assignee, admin):
        cursor.execute("""
            INSERT INTO workflow_tasks (form_id, step_code, assignee_id, created_at, updated_at)
            VALUES (?, 'acceptance', ?, '2020-01-01 08:00:00', '2020-01-01 08:00:00')
        """, (form_id, user["id"]))
        task_ids.append(cursor.lastrowid)
    db.commit()
    ctx = {"conn": db, "user": admin, "allowed": tool_names("main")}
    lookup = execute_tool("list_overdue_acceptance_tasks", {}, ctx)
    items = json.loads(lookup["text"])["data"]["items"]
    assert {item["task_id"]: item["assignee_id"] for item in items} == dict(
        zip(task_ids, (assignee["id"], admin["id"]))
    )
    listed = execute_tool("list_workflows", {"q": "YS-REMIND"}, ctx)
    assert not listed["events"]
    with client.application.test_request_context():
        session["user_id"] = admin["id"]
        detail = execute_tool("get_workflow", {"form_id": form_id, "show_link": True}, ctx)
    assert detail["events"][0]["items"][0]["id"] == form_id

    payload = {"task_ids": task_ids}
    denied = execute_tool("send_acceptance_reminders", payload, {**ctx, "user": applicant})
    assert not denied["ok"]
    request = execute_tool("send_acceptance_reminders", payload, ctx)
    card = request["confirmations"][0]
    assert {task["task_id"] for task in card["preview"]["tasks"]} == set(task_ids)
    assert db.execute("SELECT COUNT(*) FROM notifications WHERE title = '验收催办'").fetchone()[0] == 0

    cursor.execute("UPDATE workflow_tasks SET assignee_id = ? WHERE id = ?", (applicant["id"], task_ids[1]))
    db.commit()
    endpoint = f"/api/ai/assistant/confirmations/{card['id']}/confirm"
    confirmed = client.post(endpoint, json={})
    assert confirmed.status_code == 200, confirmed.get_json()
    assert confirmed.get_json()["data"] == {"sent": 1, "recipients": 1, "skipped": 1}
    assert client.post(endpoint, json={}).status_code != 200
    notices = db.execute("SELECT user_id FROM notifications WHERE title = '验收催办'").fetchall()
    assert [row["user_id"] for row in notices] == [assignee["id"]]


def test_ask_user_pauses_before_other_tool_calls_and_restores_card():
    from warehouse_suit.assistant.loop import run_loop
    from warehouse_suit.assistant.session_store import present_messages
    from warehouse_suit.assistant.tools import execute_tool
    import time

    model_calls = []
    rows = []
    question = {"title": "确认物料本体", "question": "采购的是型材还是装配件？", "options": ["型材", "装配件"]}

    def complete(request):
        yield {"type": "_message", "message": {"tool_calls": [
            {"name": "memory_save", "arguments": {"body": "不能写入"}},
            {"name": "ask_user", "arguments": question},
        ]}}

    def execute(name, arguments):
        model_calls.append(name)
        return execute_tool(name, arguments, {"allowed": ["ask_user"]})

    def record(role, content, reasoning, tool_meta, usage):
        rows.append({"id": len(rows) + 1, "role": role, "content": content, "tool_calls": tool_meta})
        return rows[-1]["id"]

    events = list(run_loop(
        messages=[], profile={"max_output_tokens": 1024, "capabilities": {"reasoning": False}},
        thinking_level="off", model="stub", tool_defs=[{}], execute=execute,
        complete_events=complete, record=record, deadline=time.monotonic() + 5, max_rounds=2,
    ))
    assert model_calls == ["ask_user"]
    assert any(event["type"] == "ask_user" and event["question"] == question for event in events)
    assert events[-1]["type"] == "_result"
    assert present_messages(rows)[0]["question"] == question

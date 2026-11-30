"""校验采购赋码和聊天共用的用户提问。"""


def user_question(payload):
    if not isinstance(payload, dict):
        raise ValueError("提问参数必须是对象")
    title = str(payload.get("title") or "").strip()
    question = str(payload.get("question") or "").strip()
    options = payload.get("options", [])
    if not 1 <= len(title) <= 100 or not 1 <= len(question) <= 2000:
        raise ValueError("请提供简短的标题和明确的问题")
    if not isinstance(options, list) or len(options) > 8 or any(
        not isinstance(option, str) or not 1 <= len(option.strip()) <= 200 for option in options
    ):
        raise ValueError("最多可提供八个非空选项")
    options = [option.strip() for option in options]
    if len(set(options)) != len(options):
        raise ValueError("提问选项不能重复")
    return {"title": title, "question": question, "options": options}

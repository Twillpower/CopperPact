"""Data-only input and provider contract. No process, package data or host dependencies."""

import hashlib
import json
import re


KINDS = ("function", "interface", "supply", "must", "preference", "preserve", "condition")
REQUEST = "copperpact.request.v2"
PLAN = "copperpact.plan.v1"
INTENT = "copperpact.intent.v2"


def canonical(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))


def digest(data):
    return hashlib.sha256(canonical(data).encode("utf8")).hexdigest()


def decode(text):
    def unique(pairs):
        result = {}
        for k, value in pairs:
            if k in result:
                raise ValueError("JSON 有重复字段")
            result[k] = value
        return result

    def invalid(_):
        raise ValueError("不允许非有限数字")

    try:
        value = json.loads(text, object_pairs_hook=unique, parse_constant=invalid)
    except (RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("无效 JSON") from exc
    if type(value) is not dict:
        raise ValueError("需要 JSON 对象")
    return value


def fields(value, expected):
    if type(value) is not dict or set(value) != set(expected):
        raise ValueError("字段缺失或包含未知字段")


def string(value, size=500):
    if (type(value) is not str or not value.strip() or len(value) > size
            or any(not (ch.isprintable() or ch in "\n\t\r") for ch in value)):
        raise ValueError(f"需要非空文本，最多 {size} 字符")


def strings(values, count=16, size=500):
    if type(values) is not list or len(values) > count:
        raise ValueError(f"需要至多 {count} 条文本")
    for value in values:
        string(value, size)


def validate_turns(turns):
    strings(turns, 8, 2000)
    if not turns:
        raise ValueError("需要用户原话")


def validate_proposal(proposal, turns):
    fields(proposal, ("facts", "questions"))
    strings(proposal["questions"])
    facts = proposal["facts"]
    if type(facts) is not list or len(facts) > 32:
        raise ValueError("最多 32 条事实")
    for fact in facts:
        fields(fact, ("kind", "quote", "source_turn"))
        n = fact["source_turn"]
        string(fact["quote"])
        if (type(n) is not int or not 1 <= n <= len(turns)
                or fact["kind"] not in KINDS or fact["quote"] not in turns[n-1]):
            raise ValueError("提案类别、原文或轮次无法核对")


def validate_request(data):
    fields(data, ("schema", "project_id", "name", "turns", "proposal", "origin", "provider"))
    if data["schema"] != REQUEST:
        raise ValueError("不支持的需求版本")
    string(data["project_id"], 80)
    if not re.fullmatch(r"[\w-]+", data["project_id"]):
        raise ValueError("项目 ID 只能含文字、数字、下划线或短横线")
    string(data["name"], 128)
    validate_turns(data["turns"])
    if data["proposal"] is not None:
        validate_proposal(data["proposal"], data["turns"])
    if data["provider"] is not None:
        if data["proposal"] is None:
            raise ValueError("缺少模型提案")
        fields(data["provider"], ("kind", "provider", "model", "cli", "prompt_sha256"))
        for item in data["provider"].values():
            string(item, 128)
    origin = data["origin"]
    if origin is not None:
        fields(origin, ("sha256", "parser", "questions"))
        strings(origin["questions"], 20)
        if (origin["parser"] != "v1" or not isinstance(origin["sha256"], str)
                or not re.fullmatch("[0-9a-f]{64}", origin["sha256"])):
            raise ValueError("旧档来源无效")

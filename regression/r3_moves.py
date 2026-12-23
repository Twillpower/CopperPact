"""Authorized integration control. Emulate a user's local move in a disposable project."""
import argparse
import json
import unittest
from unittest.mock import patch
from pathlib import Path
from copperpact.revision import revise, snapshot


def change(key, point, locked):
    return dict(schema="copperpact.moves.v1", project_id="bus-link", allow=[key],
                locked=locked, moves={key:point}, attempt=1)


def confirm(preview):
    print(json.dumps(preview, ensure_ascii=False, indent=2), flush=True)
    token = input("确认在新副本执行本次移动，请输入本次完整 approval，回车停止：").strip()
    if not token or token != preview["approval"]:
        raise ValueError("未确认当前预览")
    return token


class ConfirmationTests(unittest.TestCase):
    def test_requires_fresh_input(self):
        with patch("builtins.print"), patch("builtins.input", side_effect=["", "old", "current"]):
            for _ in range(2):
                with self.assertRaises(ValueError):
                    confirm({"approval": "current"})
            self.assertEqual(confirm({"approval": "current"}), "current")


def trial(base, user=None):
    job, _, _, start = snapshot(base)
    def up(key):
        x,y = job["parts"][key]["at"]
        return [x,y+5]
    edit = change("field",up("field"),["upstream"])
    target = change("line.bypass",up("line.bypass"),["upstream","bridge"])
    stale = revise(base,base,target)["approval"]
    if user is None:
        token = confirm(revise(base,base,edit))
        first = revise(base,base,edit,token)
        if not first["consistent"]:
            raise AssertionError("first edit failed verification")
        user = first["folder"]
    print("user",Path(user).name,flush=True)
    before = snapshot(user)[-1]
    fresh = revise(base,user,target)
    if stale == fresh["approval"] or fresh["preserved"] != {"J2": up("field")} or len(fresh["moves"]) != 1:
        raise AssertionError("preview was not refreshed or edit was not preserved")
    final = revise(base,user,target,confirm(fresh))
    if not final["consistent"] or snapshot(user)[-1] != before or snapshot(base)[-1] != start:
        raise AssertionError("move failed verification or modified a source")
    print("result", Path(final["folder"]).name,final["project_sha256"],"original unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("--user")
    parser.add_argument("--real-eda",action="store_true",required=True)
    args = parser.parse_args()
    trial(args.base,args.user)

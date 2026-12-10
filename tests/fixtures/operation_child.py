#!/usr/bin/env python3
"""只读取合成场景，记录启动、退出及收到的中断；不访问平台。"""
import json
import os
from pathlib import Path
import signal
import sys
import time


def main() -> int:
	directory = Path(os.environ["BOSS_TEST_OPERATION_DIR"])
	scenario = json.loads((directory / "scenario.json").read_text(encoding="utf-8"))
	mode = scenario["mode"]
	record = json.dumps({"pid": os.getpid(), "argv": sys.argv[1:]})
	if mode == "fixed":
		with (directory / "started.jsonl").open("a", encoding="utf-8") as file:
			print(record, file=file)
		payload = scenario["payload"]
		code = int(not payload["ok"])
		print(json.dumps(payload), flush=True)
		(directory / "finished.json").write_text(json.dumps({"exit": code}), encoding="utf-8")
		return code

	def interrupted(number, _frame):
		(directory / "stopped.json").write_text(json.dumps({"signal": number}), encoding="utf-8")
		if mode in ("old-risk", "new-risk"):
			old = mode == "old-risk"
			payload = {
				"schema_version": "1.0" if old else "2.0",
				"command": "legacy-risk" if old else "wizard.resume",
				"ok": False, "data": None, "pagination": None,
				"error": {"code": "ACCOUNT_RISK", "message": "synthetic stop", "recoverable": False,
					"recovery_action": "no retry", "details": {"checkpoint": "synthetic"}},
				"hints": {"operator_actions": ["stop"]},
			}
		else:
			payload = {"data": {"run_id": "synthetic-child-checkpoint"}}
		print(json.dumps(payload), flush=True)
		raise SystemExit(1)

	signal.signal(signal.SIGINT, interrupted)
	(directory / "started.json").write_text(record, encoding="utf-8")
	while True:
		time.sleep(1)


if __name__ == "__main__":
	raise SystemExit(main())

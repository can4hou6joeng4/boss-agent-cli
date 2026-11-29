"""Issue #3363：search/recommend 的 securityId / lid 不能把类型漂移变成伪身份。"""

from __future__ import annotations

from boss_agent_cli.api.models import JobDetail, JobItem


def test_job_item_security_id_rejects_bool_float_and_blank() -> None:
	for value in (True, False, 4.5, "   ", {"id": 1}, [1]):
		item = JobItem.from_api({"encryptJobId": "abc123", "securityId": value})
		assert item.to_dict()["security_id"] == "", value


def test_job_item_lid_rejects_bool_float_and_blank() -> None:
	for value in (True, False, 4.5, "   ", {"id": 1}, [1]):
		item = JobItem.from_api({"encryptJobId": "abc123", "lid": value})
		assert item.to_dict()["lid"] == "", value


def test_job_item_keeps_usable_identifiers() -> None:
	item = JobItem.from_api({"encryptJobId": "abc123", "securityId": " sec-1 ", "lid": 7})
	assert item.to_dict()["security_id"] == "sec-1"
	assert item.to_dict()["lid"] == "7"


def test_job_item_zero_identifiers_are_missing() -> None:
	item = JobItem.from_api({"encryptJobId": "abc123", "securityId": 0, "lid": 0})
	assert item.to_dict()["security_id"] == ""
	assert item.to_dict()["lid"] == ""


def test_job_detail_security_id_rejects_bool_and_blank() -> None:
	for value in (True, False, 4.5, "   "):
		detail = JobDetail.from_api({"jobInfo": {"securityId": value}})
		assert detail.to_dict()["security_id"] == "", value

	assert JobDetail.from_api({"jobInfo": {"securityId": " sec-1 "}}).to_dict()["security_id"] == "sec-1"

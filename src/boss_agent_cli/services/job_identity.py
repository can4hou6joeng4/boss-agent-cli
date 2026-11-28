"""同一次候选人结果中的职位去重；不建立跨账号或历史记录的身份映射。"""

from typing import Any

from boss_agent_cli.api.models import usable_job_id


def deduplicate_job_result(
	items: list[dict[str, Any]], *, seen_job_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
	"""在单次结果/分页 workflow 中按非空职位 ID 保留首条完整列表项。

	job_id/encryptJobId 是职位标识，security_id/securityId 与 lid 是访问上下文。
	去重不合并字段，不从缺失 ID、招聘者或标题推断职位；无 ID 条目原样保留。
	seen_job_ids 只能在同一次 workflow 内共享，不能由历史缓存或其他账号填充。
	"""
	seen = seen_job_ids if seen_job_ids is not None else set()
	unique = []
	for item in items:
		if not isinstance(item, dict):
			continue
		# 真值但不可用的 job_id（bool / 0 / dict / list / 纯空白串）不能遮蔽
		# 合法的 encryptJobId：纯空白 job_id 会让不同职位共用同一个去重键而被
		# 合并，带空白的真实 ID 又会与干净值分裂（Issue #1879、#2140）。
		# ``job_id`` 是信封字段（命令层生成，正常总是字符串），类型漂移的整数
		# 按缺失处理，保留 #1878 的回退语义；``encryptJobId`` 是平台原始字段，
		# 非零整数是可用 ID（#3185 / #3202），两处共用同一个归一器（Issue #3211）。
		job_id = _usable_id(item.get("job_id")) or usable_job_id(item.get("encryptJobId"))
		if job_id:
			if job_id in seen:
				continue
			seen.add(job_id)
		unique.append(item)
	return unique


def _usable_id(value: Any) -> str:
	"""信封字段 ``job_id`` 只认 strip 后非空的字符串；其他类型按缺失处理。"""
	return value.strip() if isinstance(value, str) else ""

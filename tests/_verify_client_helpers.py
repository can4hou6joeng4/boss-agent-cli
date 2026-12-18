"""Shared test doubles for ``AuthManager._verify_cookie`` 的 httpx.Client 调用。"""

from __future__ import annotations

from unittest.mock import MagicMock


def install_verify_client(mock_client_cls: MagicMock, *, response=None, side_effect=None) -> MagicMock:
	"""让 ``with httpx.Client(...) as client:`` 命中测试替身并返回给定响应。"""
	client = MagicMock()
	client.__enter__.return_value = client
	client.__exit__.return_value = False
	if side_effect is not None:
		client.get.side_effect = side_effect
	else:
		client.get.return_value = response
	mock_client_cls.return_value = client
	return client

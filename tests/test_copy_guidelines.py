"""文案原则文档的守卫：锚点、词汇分层表与入口链接不得漂移。

`docs/copy-guidelines.md` 是面向用户文案的唯一约定处，宿主 Agent 与维护者都按
它改写信封文案。它此前没有任何测试：删掉词汇分层表、改掉机器可读锚点，或让
`docs/agent-quickstart.md` 丢掉指引链接，都不会有任何信号。这里按
`tests/test_agent_docs.py` 的既有写法，用文档头部的锚点注释与表头做最小断言，
不复述正文措辞——正文可以润色，锚点与表结构不能悄悄消失。
"""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

ZH_DOC = "docs/copy-guidelines.md"
EN_DOC = "docs/copy-guidelines.en.md"

#: 机器可读锚点：文档头部版本号与各节标记。守卫只认这些锚点，不认正文措辞，
#: 因此改写正文不需要同步改测试，而删锚点一定会被发现。
ANCHORS = (
	"<!-- copy-guidelines:v1 -->",
	"<!-- copy-guidelines:section principle -->",
	"<!-- copy-guidelines:section vocabulary -->",
	"<!-- copy-guidelines:section envelope -->",
	"<!-- copy-guidelines:section examples -->",
)

#: 词汇分层表头：这张表是本文的核心产物（实现级词 → 用户可见层替代表述），
#: 中英两侧都必须存在，否则「词汇分层」这一节会退化成无约束的建议。
VOCABULARY_TABLE_HEADERS = {
	ZH_DOC: "| 实现级词（下沉） | 用户可见层替代表述 | 说明 |",
	EN_DOC: "| Implementation-level word (move down) | User-visible wording | Notes |",
}

#: 词汇分层表必须覆盖的实现级词。这些都是仓库真实文案里出现过的泄漏点，
#: 从表里删掉任何一个都等于把它重新变回「可以甩给用户」的词。
REQUIRED_IMPLEMENTATION_WORDS = ("patchright", "DrissionPage", "CDP", "SQLite")


def _read(path: str) -> str:
	return (ROOT / path).read_text(encoding="utf-8")


def test_copy_guidelines_docs_exist_with_anchors():
	"""两份文案原则文档必须存在，且保留机器可读锚点。"""
	for path in (ZH_DOC, EN_DOC):
		assert (ROOT / path).exists(), f"{path} 应存在"
		content = _read(path)
		for anchor in ANCHORS:
			assert anchor in content, f"{path} 缺少锚点 {anchor}"


def test_copy_guidelines_have_vocabulary_tier_table():
	"""中英都要有词汇分层表，且覆盖已知的实现级泄漏点。"""
	for path, header in VOCABULARY_TABLE_HEADERS.items():
		content = _read(path)
		assert header in content, f"{path} 缺少词汇分层表头：{header}"
		section = content[content.index("<!-- copy-guidelines:section vocabulary -->") :]
		missing = [word for word in REQUIRED_IMPLEMENTATION_WORDS if word not in section]
		assert not missing, f"{path} 词汇分层表缺少实现级词条目：{missing}"


def test_copy_guidelines_are_linked_from_quickstart():
	"""文案原则必须能从 Agent 快速上手到达，否则宿主 Agent 读不到它。"""
	for quickstart, target in (
		("docs/agent-quickstart.md", "copy-guidelines.md"),
		("docs/agent-quickstart.en.md", "copy-guidelines.en.md"),
	):
		content = _read(quickstart)
		assert f"]({target})" in content, f"{quickstart} 缺少指向 {target} 的指引链接"

	# 反向链接：从文案原则回到快速上手，读者才找得到宿主接入方式。
	for path in (ZH_DOC, EN_DOC):
		assert "](agent-quickstart" in _read(path), f"{path} 缺少指向 agent-quickstart 的反向链接"

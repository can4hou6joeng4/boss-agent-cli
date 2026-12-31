"""Recruiter-side API endpoint constants — loaded from recruiter.yaml.

Endpoints sourced from newboss/boss-cli project; maintained in recruiter.yaml as local endpoint specifications.
"""

from boss_agent_cli.api.endpoints_loader import get_recruiter_spec

_spec = get_recruiter_spec()

BASE_URL = _spec.base_url

# Web page URLs (for Referer headers)
WEB_BOSS_CHAT = _spec.web_pages.get("boss_chat", f"{BASE_URL}/web/chat/index")
WEB_BOSS_RECOMMEND = _spec.web_pages.get("boss_recommend", f"{BASE_URL}/web/chat/recommend")
WEB_BOSS_SEARCH = _spec.web_pages.get("boss_search", f"{BASE_URL}/web/chat/search")


def _url(name: str) -> str:
    return _spec.endpoints[name].url


# ── 候选人列表与筛选 ────────────────────────────────
BOSS_FRIEND_LIST_URL = _url("boss_friend_list")
BOSS_FRIEND_DETAIL_URL = _url("boss_friend_detail")
BOSS_FRIEND_LABELS_URL = _url("boss_friend_labels")
BOSS_FRIEND_NOTE_URL = _url("boss_friend_note")

# ── 消息 / 聊天 ────────────────────────────────────
BOSS_LAST_MESSAGES_URL = _url("boss_last_messages")
BOSS_CHAT_HISTORY_URL = _url("boss_chat_history")
BOSS_SEND_MESSAGE_URL = _url("boss_send_message")
BOSS_SESSION_ENTER_URL = _url("boss_session_enter")
BOSS_SEND_JOB_LOCATION_URL = _url("boss_send_job_location")

# ── 打招呼 / 新招呼 ────────────────────────────────
BOSS_GREET_LIST_URL = _url("boss_greet_list")
BOSS_GREET_REC_LIST_URL = _url("boss_greet_rec_list")
BOSS_GREET_NEW_LIST_URL = _url("boss_greet_new_list")
BOSS_RECOMMEND_GEEK_LIST_URL = _url("boss_recommend_geek_list")
BOSS_CHAT_START_URL = _url("boss_chat_start")

# ── 候选人搜索与简历查看 ────────────────────────────
BOSS_SEARCH_GEEK_URL = _url("boss_search_geek")
BOSS_VIEW_GEEK_URL = _url("boss_view_geek")
BOSS_CHAT_GEEK_INFO_URL = _url("boss_chat_geek_info")

# ── 职位管理 ────────────────────────────────────────
BOSS_JOB_LIST_URL = _url("boss_job_list")
BOSS_JOB_OFFLINE_URL = _url("boss_job_offline")
BOSS_JOB_ONLINE_URL = _url("boss_job_online")
BOSS_JOB_EDIT_URL = _url("boss_job_edit")

# ── 交换联系方式 ────────────────────────────────────
BOSS_EXCHANGE_TEST_URL = _url("boss_exchange_test")
BOSS_EXCHANGE_REQUEST_URL = _url("boss_exchange_request")
BOSS_EXCHANGE_ACCEPT_URL = _url("boss_exchange_accept")
BOSS_RESUME_PREVIEW_CHECK_URL = _url("boss_resume_preview_check")
BOSS_RESUME_DOWNLOAD_URL = _url("boss_resume_download")
BOSS_EXCHANGE_CONTENT_URL = _url("boss_exchange_content")
BOSS_CHAT_REPLY_BLOCK_URL = f"{BASE_URL}/wapi/zpblock/chat/reply/block/v2"

# ── 面试 ────────────────────────────────────────────
BOSS_INTERVIEW_LIST_URL = _url("boss_interview_list")
BOSS_INTERVIEW_INVITE_URL = _url("boss_interview_invite")
BOSS_INTERVIEW_DETAIL_URL = _url("boss_interview_detail")

# ── 候选人操作 ──────────────────────────────────────
BOSS_USER_MARK_ADD_URL = _url("boss_user_mark_add")
BOSS_MARK_UNSUITABLE_URL = _url("boss_mark_unsuitable")
BOSS_ADD_FRIEND_URL = _url("boss_add_friend")

# ── Response codes ──────────────────────────────────
CODE_SUCCESS = _spec.response_codes.get("success", 0)
CODE_IP_RESTRICTED = _spec.response_codes.get("ip_restricted", 31)
CODE_ACCOUNT_RESTRICTED = _spec.response_codes.get("account_restricted", 32)
CODE_STOKEN_EXPIRED = _spec.response_codes.get("stoken_expired", 37)
CODE_RATE_LIMITED = _spec.response_codes.get("rate_limited", 9)
CODE_ACCOUNT_RISK = _spec.response_codes.get("account_risk", 36)

# ── Headers + Referer ───────────────────────────────
DEFAULT_HEADERS = dict(_spec.default_headers)
REFERER_MAP = {ep.url: ep.referer for ep in _spec.endpoints.values()}

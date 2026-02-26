"""
Token utilities for Open Notebook.
Handles token counting and cost calculations for language models.
"""
import os
import logging

# === 关键：仅通过环境变量配置 tiktoken，不调用任何函数 ===
from open_notebook.config import TIKTOKEN_CACHE_DIR

# 1. 强制设置缓存目录（必须在 import tiktoken 之前！）
os.environ["TIKTOKEN_CACHE_DIR"] = TIKTOKEN_CACHE_DIR
# 2. 彻底禁止网络下载（离线必需）
os.environ["TIKTOKEN_NO_DOWNLOAD"] = "1"
# 3. 提前创建目录（避免权限问题）
os.makedirs(TIKTOKEN_CACHE_DIR, exist_ok=True, mode=0o777)

# 4. 现在才安全地 import tiktoken
import tiktoken

logger = logging.getLogger(__name__)

# 全局预加载编码
_encoding = None
try:
    _encoding = tiktoken.get_encoding("o200k_base")
except Exception as e:
    logger.warning(f"预加载编码失败，使用运行时加载: {str(e)}")

def token_count(input_string: str) -> int:
    if not input_string or input_string.strip() == "":
        return 0

    global _encoding
    try:
        if _encoding:
            return len(_encoding.encode(input_string))
        encoding = tiktoken.get_encoding("o200k_base")
        return len(encoding.encode(input_string))
    except Exception as e:
        logger.error(f"Token计数失败，启用离线兜底方案: {str(e)}")
        return int(len(input_string) / 4)

def token_cost(token_count: int, cost_per_million: float = 0.150) -> float:
    return cost_per_million * (token_count / 1_000_000)
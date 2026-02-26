import os

# ROOT DATA FOLDER
DATA_FOLDER = "./data"

# LANGGRAPH CHECKPOINT FILE
sqlite_folder = f"{DATA_FOLDER}/sqlite-db"
os.makedirs(sqlite_folder, exist_ok=True)
LANGGRAPH_CHECKPOINT_FILE = f"{sqlite_folder}/checkpoints.sqlite"

# UPLOADS FOLDER
UPLOADS_FOLDER = f"{DATA_FOLDER}/uploads"
os.makedirs(UPLOADS_FOLDER, exist_ok=True)

# TIKTOKEN CACHE FOLDER
TIKTOKEN_CACHE_DIR = f"{DATA_FOLDER}/tiktoken-cache"
os.makedirs(TIKTOKEN_CACHE_DIR, exist_ok=True)

import json

# TTS提供商（配置化切换：openai/iflytek）
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "openai")

# 讯飞TTS配置（变量名匹配docker.env的IFLYTEK_XXX）
IFLYTEK_TTS_CONFIG = {
    "url": os.getenv("IFLYTEK_TTS_URL", "http://172.21.21.25:8084/tts"),
    "appid": os.getenv("IFLYTEK_APPID", "test1234"),
    "private_key": os.getenv("IFLYTEK_PRIVATE_KEY", "c20151fbc6d83d1eaf038ff47e6b39d1"),
    "samplerate": int(os.getenv("IFLYTEK_SAMPLERATE", 16000)),
    "extend_params": json.loads(os.getenv("IFLYTEK_TTS_EXTEND_PARAMS", '{"params":"token=appid123,ability=ab_tts"}')),
    "temp_dir": os.getenv("IFLYTEK_TTS_TEMP_DIR", "./data/tts_temp"),  # 改为DATA_FOLDER统一目录
    "output_dir": os.getenv("IFLYTEK_TTS_OUTPUT_DIR", "./data/podcasts"),
    "default_voice_id": os.getenv("IFLYTEK_TTS_DEFAULT_VOICE_ID", "62420")
}

# 讯飞音色映射（panting→62420、jingjing→62360）
VOICE_ID_MAPPING = {
    "panting": "62420",
    "jingjing": "62360",
    "jingjing1": "62360",
    # 兼容原有speaker_profile的voice_id（nova/alloy→默认62420）
    "nova": "62420",
    "alloy": "62360",
    "echo": "62420",
    "shimmer": "62360",
    "ash": "62420"
}

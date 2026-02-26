# 文件路径：open_notebook/tts/iflytek_tts.py
import os
import json
import base64
import time
import wave
import asyncio
from pathlib import Path
from loguru import logger
import httpx

# 导入项目统一配置
from open_notebook.config import IFLYTEK_TTS_CONFIG, VOICE_ID_MAPPING

# 讯飞TTS全局配置（从config.py读取）
IFLYTEK_CONFIG = {
    "url": IFLYTEK_TTS_CONFIG["url"],
    "appid": IFLYTEK_TTS_CONFIG["appid"],
    "private_key": IFLYTEK_TTS_CONFIG["private_key"],
    "samplerate": IFLYTEK_TTS_CONFIG["samplerate"],
    "cookie": "",
    "sync_id": 0
}


class IflytekTTSClient:
    def __init__(self, speaker_profile: dict):
        """
        初始化讯飞TTS客户端
        :param speaker_profile: 从数据库读取的speaker_profile字典
        """
        self.speaker_profile = speaker_profile
        self.sid = ""  # 讯飞TTS会话ID
        self.samplerate = IFLYTEK_CONFIG["samplerate"]
        self.vid = self._get_vid()  # 讯飞音色ID（62420/62360）
        self.client = httpx.AsyncClient(timeout=30.0)  # 异步HTTP客户端

    def _get_vid(self) -> str:
        """从speaker_profile解析讯飞音色ID"""
        # 1. 优先使用speaker_profile的tts_model（直接配置62420/62360）
        if self.speaker_profile.get("tts_model") in ["62420", "62360"]:
            return self.speaker_profile["tts_model"]

        # 2. 从speaker的voice_id映射（panting/jingjing/nova/alloy等）
        first_speaker = self.speaker_profile.get("speakers", [{}])[0]
        voice_id = first_speaker.get("voice_id", "panting")
        return VOICE_ID_MAPPING.get(voice_id, IFLYTEK_TTS_CONFIG["default_voice_id"])

    def _get_sync_id(self) -> str:
        """生成讯飞TTS请求的同步ID"""
        IFLYTEK_CONFIG["sync_id"] += 1
        return str(IFLYTEK_CONFIG["sync_id"])

    async def _send_request(self, params: dict) -> dict:
        """发送JSON-RPC请求到讯飞TTS接口"""
        headers = {
            "Content-type": "application/json-rpc; charset=utf-8",
            "Accept": "application/json-rpc"
        }
        # 携带cookie（讯飞TTS会话保持）
        if IFLYTEK_CONFIG["cookie"]:
            headers["Cookie"] = IFLYTEK_CONFIG["cookie"]

        # 构建请求体
        request_body = {
            "jsonrpc": "2.0",
            "method": "deal_request",
            "params": params,
            "id": 1
        }

        try:
            response = await self.client.post(
                IFLYTEK_CONFIG["url"],
                json=request_body,
                headers=headers
            )
            response.raise_for_status()  # 抛出HTTP错误

            # 缓存cookie
            if "Set-Cookie" in response.headers and not IFLYTEK_CONFIG["cookie"]:
                IFLYTEK_CONFIG["cookie"] = response.headers["Set-Cookie"].split(";")[0]

            # 解码Base64响应（讯飞返回的是Base64编码的JSON）
            decoded_data = base64.b64decode(response.text).decode("utf-8")
            return json.loads(decoded_data)
        except Exception as e:
            logger.error(f"讯飞TTS请求失败：{str(e)}")
            raise

    async def session_begin(self):
        """讯飞TTS会话开始（对应Java Demo的SessionBegin）"""
        params = {
            "appid": IFLYTEK_CONFIG["appid"],
            "aue": "raw",  # 音频格式：raw（PCM）
            "cmd": "ssb",
            "extend_params": json.dumps(IFLYTEK_TTS_CONFIG["extend_params"]),
            "private_key": IFLYTEK_CONFIG["private_key"],
            "svc": "tts",
            "auf": "3" if self.samplerate == 8000 else "4",  # 采样率：4=16000Hz
            "syncid": self._get_sync_id()
        }
        result = await self._send_request(params)
        self.sid = result["result"]["sid"]
        logger.info(f"讯飞TTS会话启动成功，SID：{self.sid}")

    async def set_param(self):
        """设置讯飞TTS音色参数（对应Java Demo的SetParam）"""
        if not self.sid:
            raise ValueError("讯飞TTS会话未初始化，请先调用session_begin")

        params = {
            "Tparams": f"vid={self.vid}",
            "appid": IFLYTEK_CONFIG["appid"],
            "cmd": "Tparam",
            "extend_params": json.dumps(IFLYTEK_TTS_CONFIG["extend_params"]),
            "flag": "set_param",
            "sid": self.sid,
            "svc": "tts",
            "auf": "3" if self.samplerate == 8000 else "4",
            "syncid": self._get_sync_id()
        }
        await self._send_request(params)
        logger.info(f"讯飞TTS音色参数设置成功，VID：{self.vid}")

    async def text_put(self, text: str):
        """发送文本到讯飞TTS（对应Java Demo的TextPut）"""
        if not self.sid:
            raise ValueError("讯飞TTS会话未初始化，请先调用session_begin")

        # 文本Base64编码（讯飞要求文本字段Base64）
        text_base64 = base64.b64encode(text.encode("utf-8")).decode("utf-8")
        params = {
            "appid": IFLYTEK_CONFIG["appid"],
            "cmd": "txtw",
            "data": text_base64,
            "extend_params": json.dumps(IFLYTEK_TTS_CONFIG["extend_params"]),
            "sid": self.sid,
            "svc": "tts",
            "auf": "3" if self.samplerate == 8000 else "4",
            "syncid": self._get_sync_id()
        }
        await self._send_request(params)
        logger.info(f"讯飞TTS文本发送成功，文本长度：{len(text)}字符")

    async def get_audio(self, output_dir: Path, episode_name: str) -> Path:
        """拉取讯飞TTS音频并转换为WAV（对应Java Demo的GetAudio）"""
        if not self.sid:
            raise ValueError("讯飞TTS会话未初始化，请先调用session_begin")

        # 创建临时目录
        temp_dir = Path(IFLYTEK_TTS_CONFIG["temp_dir"])
        temp_dir.mkdir(parents=True, exist_ok=True)

        # 临时PCM文件路径
        pcm_path = output_dir / f"{episode_name}_iflytek.pcm"
        # 最终WAV文件路径
        wav_path = output_dir / f"{episode_name}_iflytek.wav"

        # 拉取音频数据到PCM文件
        with open(pcm_path, "wb") as f:
            is_finish = False
            while not is_finish:
                params = {
                    "appid": IFLYTEK_CONFIG["appid"],
                    "cmd": "grs",
                    "extend_params": json.dumps(IFLYTEK_TTS_CONFIG["extend_params"]),
                    "sid": self.sid,
                    "svc": "tts",
                    "auf": "3" if self.samplerate == 8000 else "4",
                    "syncid": self._get_sync_id()
                }
                result = await self._send_request(params)
                result_data = result.get("result", {})

                # 写入音频数据
                audio_data = result_data.get("data")
                if audio_data:
                    f.write(base64.b64decode(audio_data))

                # 判断是否拉取完成
                tts_status = result_data.get("ttsStatus", 1)
                ret = result_data.get("ret", 1)
                if tts_status == 0 or ret != 0:
                    is_finish = True
                await asyncio.sleep(0.1)  # 避免请求过快

        # PCM转WAV（16bit/单声道/16000采样率）
        self._pcm_to_wav(pcm_path, wav_path, self.samplerate)
        # 删除临时PCM文件
        pcm_path.unlink(missing_ok=True)

        logger.info(f"讯飞TTS音频生成完成，路径：{wav_path}")
        return wav_path

    def _pcm_to_wav(self, pcm_path: Path, wav_path: Path, samplerate: int):
        """将讯飞返回的PCM(raw)音频转换为WAV格式"""
        with open(pcm_path, "rb") as pcm_file:
            pcm_data = pcm_file.read()

        with wave.open(str(wav_path), "wb") as wav_file:
            wav_file.setnchannels(1)  # 单声道
            wav_file.setsampwidth(2)  # 16bit
            wav_file.setframerate(samplerate)
            wav_file.writeframes(pcm_data)

    async def session_end(self):
        """讯飞TTS会话结束（对应Java Demo的SessionEnd）"""
        if not self.sid:
            return

        params = {
            "appid": IFLYTEK_CONFIG["appid"],
            "cmd": "sse",
            "extend_params": json.dumps(IFLYTEK_TTS_CONFIG["extend_params"]),
            "sid": self.sid,
            "svc": "tts",
            "auf": "3" if self.samplerate == 8000 else "4",
            "syncid": self._get_sync_id()
        }
        await self._send_request(params)
        logger.info(f"讯飞TTS会话结束，SID：{self.sid}")
        await self.client.aclose()  # 关闭HTTP客户端

    async def generate_audio(self, content: str, output_dir: Path, episode_name: str) -> Path:
        """对外暴露的核心方法：生成讯飞TTS音频"""
        try:
            await self.session_begin()
            await self.set_param()
            await self.text_put(content)
            audio_path = await self.get_audio(output_dir, episode_name)
            await self.session_end()
            return audio_path
        except Exception as e:
            # 异常时确保会话关闭
            await self.session_end()
            logger.error(f"讯飞TTS音频生成失败：{str(e)}")
            raise
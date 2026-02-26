import json
import base64
import time
import os
import random
import struct
from pathlib import Path
import requests
from threading import Thread, Event
from typing import Optional
from loguru import logger
from threading import Lock

# 从环境变量读取核心配置（仅保留固定参数）
TTS_URL = os.getenv("IFLYTEK_TTS_URL", "http://172.21.21.25:8084/tts")
APPID = os.getenv("IFLYTEK_APPID", "test1234")
PRIVATE_KEY = os.getenv("IFLYTEK_PRIVATE_KEY", "c20151fbc6d83d1eaf038ff47e6b39d1")
SAMPLERATE = int(os.getenv("IFLYTEK_SAMPLERATE", 16000))
EXTEND_PARAMS = os.getenv("IFLYTEK_TTS_EXTEND_PARAMS", '{"params":"token=appid123,ability=ab_tts"}')
VID = os.getenv("IFLYTEK_TTS_DEFAULT_VOICE_ID", "62420")


# 原子整数模拟（对齐Java的AtomicInteger）
class AtomicInteger:
    def __init__(self, initial_value=0):
        self._value = initial_value
        self._lock = Lock()

    def get_and_increment(self):
        with self._lock:
            current = self._value
            self._value += 1
            return current

    def get(self):
        with self._lock:
            return self._value


# 全局控制变量（对齐Java）
syncid = AtomicInteger(0)
should_execute_grs = Event()
txts_completed = Event()


class WaveHeader:
    """完全复刻Java的WaveHeader类（字节写入逻辑1:1对齐）"""

    def __init__(self, pcm_size: int, samplerate: int = 16000):
        self.fileID = [b'R', b'I', b'F', b'F']
        self.fileLength = pcm_size + (44 - 8)
        self.wavTag = [b'W', b'A', b'V', b'E']
        self.FmtHdrID = [b'f', b'm', b't', b' ']
        self.FmtHdrLeth = 16
        self.FormatTag = 0x0001
        self.Channels = 1
        self.SamplesPerSec = samplerate
        self.BitsPerSample = 16
        self.BlockAlign = self.Channels * self.BitsPerSample // 8
        self.AvgBytesPerSec = self.BlockAlign * self.SamplesPerSec
        self.DataHdrID = [b'd', b'a', b't', b'a']
        self.DataHdrLeth = pcm_size

    def get_header(self) -> bytes:
        """完全复刻Java的WriteChar/WriteInt/WriteShort逻辑"""
        header = bytearray()

        # Write fileID (RIFF)
        for c in self.fileID:
            header.extend(c)

        # Write fileLength (int)
        header.extend(struct.pack('<I', self.fileLength))

        # Write wavTag (WAVE)
        for c in self.wavTag:
            header.extend(c)

        # Write FmtHdrID (fmt )
        for c in self.FmtHdrID:
            header.extend(c)

        # Write FmtHdrLeth (int)
        header.extend(struct.pack('<I', self.FmtHdrLeth))

        # Write FormatTag (short)
        header.extend(struct.pack('<H', self.FormatTag))

        # Write Channels (short)
        header.extend(struct.pack('<H', self.Channels))

        # Write SamplesPerSec (int)
        header.extend(struct.pack('<I', self.SamplesPerSec))

        # Write AvgBytesPerSec (int)
        header.extend(struct.pack('<I', self.AvgBytesPerSec))

        # Write BlockAlign (short)
        header.extend(struct.pack('<H', self.BlockAlign))

        # Write BitsPerSample (short)
        header.extend(struct.pack('<H', self.BitsPerSample))

        # Write DataHdrID (data)
        for c in self.DataHdrID:
            header.extend(c)

        # Write DataHdrLeth (int)
        header.extend(struct.pack('<I', self.DataHdrLeth))

        return bytes(header)


class ShellUtils:
    """完全复刻Java的ShellUtils.tranPcmToWavFile方法"""

    @staticmethod
    def tran_pcm_to_wav_file(pcm_path: str, samplerate: int):
        pcm_file = Path(pcm_path)
        wav_file = pcm_file.with_suffix('.wav')

        # 读取PCM文件大小
        pcm_size = os.path.getsize(pcm_path)

        # 生成WAV头部
        wave_header = WaveHeader(pcm_size, samplerate)
        header = wave_header.get_header()

        # 写入WAV文件
        with open(wav_file, 'wb') as wav_f, open(pcm_path, 'rb') as pcm_f:
            # 写入头部
            wav_f.write(header)
            # 写入PCM数据
            chunk = 1024 * 4
            while True:
                data = pcm_f.read(chunk)
                if not data:
                    break
                wav_f.write(data)

        logger.info(f"PCM转WAV完成：{wav_file}")
        return str(wav_file)


class IflytekTTSService:
    """讯飞TTS服务客户端（1:1复刻Java Demo逻辑）"""

    def __init__(self):
        self.sid = ""
        self.cookie = ""
        self.samplerate = SAMPLERATE
        self.auf = "3" if self.samplerate == 8000 else "4"
        # 重置全局控制变量
        global syncid, should_execute_grs, txts_completed
        syncid = AtomicInteger(0)
        should_execute_grs.clear()
        txts_completed.clear()

    def _send_json_post(self, json_body: dict) -> dict:
        """复刻Java的sendJsonHttpPost方法"""
        headers = {
            "Content-type": "application/json-rpc; charset=utf-8",
            "Accept": "application/json-rpc"
        }
        if self.cookie:
            headers["Cookie"] = self.cookie

        try:
            response = requests.post(
                TTS_URL,
                json=json_body,
                headers=headers,
                timeout=30
            )
            # 处理Cookie（和Java逻辑一致）
            if not self.cookie and "Set-Cookie" in response.headers:
                cookies = response.headers.get("Set-Cookie", "").split(";")
                if len(cookies) >= 1:
                    self.cookie = cookies[0]
                logger.info(f"获取Cookie: {self.cookie}")

            # 解码响应（Base64）
            response_body = base64.b64decode(response.text).decode("utf-8")
            return json.loads(response_body)
        except Exception as e:
            raise Exception(f"请求讯飞TTS失败: {str(e)}")

    def session_begin(self) -> None:
        """复刻Java的SessionBegin方法"""
        params = {
            "appid": APPID,
            "aue": "raw",
            "cmd": "ssb",
            "extend_params": EXTEND_PARAMS,
            "private_key": PRIVATE_KEY,
            "svc": "tts",
            "auf": self.auf,
            "syncid": str(syncid.get_and_increment())
        }

        json_body = {
            "jsonrpc": "2.0",
            "method": "deal_request",
            "params": params,
            "id": 1
        }

        result = self._send_json_post(json_body)
        logger.info(f"SessionBegin成功: {json.dumps(result, ensure_ascii=False)}")
        if "result" in result and "sid" in result["result"]:
            self.sid = result["result"]["sid"]
        else:
            raise Exception(f"SessionBegin失败: {result}")

    def get_param(self) -> None:
        """复刻Java的GetParam方法"""
        params = {
            "Tparams": "voicelist",
            "appid": APPID,
            "cmd": "Tparam",
            "extend_params": EXTEND_PARAMS,
            "flag": "get_param",
            "sid": self.sid,
            "svc": "tts",
            "auf": self.auf,
            "syncid": str(syncid.get_and_increment())
        }

        json_body = {
            "jsonrpc": "2.0",
            "method": "deal_request",
            "params": params,
            "id": 1
        }

        result = self._send_json_post(json_body)
        logger.info(f"GetParam成功: {json.dumps(result, ensure_ascii=False)}")
        if "result" in result and "sid" in result["result"]:
            self.sid = result["result"]["sid"]
        else:
            raise Exception(f"GetParam失败: {result}")

    def set_param(self) -> None:
        """复刻Java的SetParam方法（设置音色VID）"""
        params = {
            "Tparams": f"vid={VID}",
            "appid": APPID,
            "cmd": "Tparam",
            "extend_params": EXTEND_PARAMS,
            "flag": "set_param",
            "sid": self.sid,
            "svc": "tts",
            "auf": self.auf,
            "syncid": str(syncid.get_and_increment())
        }

        json_body = {
            "jsonrpc": "2.0",
            "method": "deal_request",
            "params": params,
            "id": 1
        }

        result = self._send_json_post(json_body)
        logger.info(f"SetParam成功(VID={VID}): {json.dumps(result, ensure_ascii=False)}")
        if "result" in result and "sid" in result["result"]:
            self.sid = result["result"]["sid"]
        else:
            raise Exception(f"SetParam失败: {result}")

    def text_put(self, text: str) -> None:
        """复刻Java的TextPut方法（非流式）"""
        # 文本Base64编码（和Java一致）
        text_bytes = text.encode("utf-8")
        data = base64.b64encode(text_bytes).decode("utf-8")

        params = {
            "appid": APPID,
            "cmd": "txtw",
            "data": data,
            "extend_params": EXTEND_PARAMS,
            "sid": self.sid,
            "svc": "tts",
            "auf": self.auf,
            "syncid": str(syncid.get_and_increment())
        }

        json_body = {
            "jsonrpc": "2.0",
            "method": "deal_request",
            "params": params,
            "id": 2
        }

        result = self._send_json_post(json_body)
        logger.info(f"TextPut成功: {json.dumps(result, ensure_ascii=False)}")

    def text_stream(self, text: str) -> None:
        """复刻Java的TextStream方法（流式，修复分片逻辑）"""
        global should_execute_grs, txts_completed
        split_count = random.randint(1, 10)  # 1-10随机分片
        text_len = len(text)
        start = 0
        grs_flag = True

        try:
            while start < text_len:
                end = min(start + split_count, text_len)
                text_tmp = text[start:end]
                text_bytes = text_tmp.encode("utf-8")
                data = base64.b64encode(text_bytes).decode("utf-8")

                params = {
                    "appid": APPID,
                    "cmd": "txts",
                    "data": data,
                    "extend_params": EXTEND_PARAMS,
                    "sid": self.sid,
                    "svc": "tts",
                    "auf": self.auf,
                    "syncid": str(syncid.get_and_increment()),
                    "end_flag": "true" if end == text_len else "false"
                }

                json_body = {
                    "jsonrpc": "2.0",
                    "method": "deal_request",
                    "params": params,
                    "id": 2
                }

                result = self._send_json_post(json_body)
                logger.info(f"TextStream[{start}-{end}]: {json.dumps(result, ensure_ascii=False)}")

                ret = result.get("result", {}).get("ret")
                if ret is None or (ret != 0 and ret != 1):
                    logger.error(f"讯飞接口返回错误码 ret={ret}，终止文本发送")
                    break

                # 触发音频拉取（和Java逻辑一致）
                if grs_flag and ret == 0:
                    grs_flag = False
                    should_execute_grs.set()
                    logger.info("txts获取到第一个ret=0，设置grs执行标志 ✔️")

                start = end
        finally:
            txts_completed.set()
            logger.info("txts线程执行完成")

    def get_audio(self, output_dir: str, episode_name: str, is_text_stream: bool = False) -> str:
        """复刻Java的GetAudio方法（拉取音频+PCM转WAV）"""
        global should_execute_grs, txts_completed

        # 等待流式文本准备就绪（和Java一致）
        if is_text_stream:
            while not should_execute_grs.is_set() and not txts_completed.is_set():
                time.sleep(0.01)
            if not should_execute_grs.is_set():
                logger.warning("未获取到音频拉取权限，跳过音频生成")
                return ""

        # 创建输出目录（和Java一致的自动创建逻辑）
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        pcm_file = output_path / f"{episode_name}.pcm"
        wav_file = output_path / f"{episode_name}.wav"

        # 删除已存在的文件
        if pcm_file.exists():
            pcm_file.unlink()
        if wav_file.exists():
            wav_file.unlink()

        # 拉取音频（复刻Java的循环拉取逻辑）
        logger.info(f"开始拉取音频，pcm文件路径：{pcm_file}")
        with open(pcm_file, "wb") as f:
            is_finish = False
            while not is_finish:
                params = {
                    "appid": APPID,
                    "cmd": "grs",
                    "extend_params": EXTEND_PARAMS,
                    "sid": self.sid,
                    "svc": "tts",
                    "auf": self.auf,
                    "syncid": str(syncid.get_and_increment())
                }

                json_body = {
                    "jsonrpc": "2.0",
                    "method": "deal_request",
                    "params": params,
                    "id": 3
                }

                result = self._send_json_post(json_body)
                logger.info(f"GetAudio: {json.dumps(result, ensure_ascii=False)}")

                # 写入音频数据（和Java一致）
                audio_data = result.get("result", {}).get("data")
                if audio_data:
                    f.write(base64.b64decode(audio_data))

                # 判断结束条件（和Java一致）
                tts_status = result.get("result", {}).get("ttsStatus", 1)
                ret = result.get("result", {}).get("ret", 1)
                if tts_status == 0 or ret != 0:
                    is_finish = True

        # PCM转WAV（复刻Java的tranPcmToWavFile）
        logger.info("音频拉取完成！开始转换PCM→WAV")
        wav_path = ShellUtils.tran_pcm_to_wav_file(str(pcm_file), self.samplerate)
        logger.info(f"WAV音频生成成功！文件路径：{wav_path}")

        return wav_path

    def session_end(self) -> None:
        """复刻Java的SessionEnd方法"""
        params = {
            "appid": APPID,
            "cmd": "sse",
            "extend_params": EXTEND_PARAMS,
            "sid": self.sid,
            "svc": "tts",
            "auf": self.auf,
            "syncid": str(syncid.get_and_increment())
        }

        json_body = {
            "jsonrpc": "2.0",
            "method": "deal_request",
            "params": params,
            "id": 4
        }

        result = self._send_json_post(json_body)
        logger.info(f"SessionEnd成功: {json.dumps(result, ensure_ascii=False)}")

    def generate_audio(self, text: str, output_dir: str, episode_name: str, is_text_stream: bool = False) -> str:
        """完整的TTS生成流程（1:1复刻Java Demo的main方法逻辑）"""
        try:
            # 1. 开始会话
            self.session_begin()
            # 2. 获取参数
            self.get_param()
            # 3. 设置参数（音色）
            self.set_param()
            # 4. 发送文本
            if is_text_stream:
                # 流式发送（线程执行）
                stream_thread = Thread(target=self.text_stream, args=(text,))
                stream_thread.start()
            else:
                # 非流式发送
                self.text_put(text)
            # 5. 拉取音频
            audio_path = self.get_audio(output_dir, episode_name, is_text_stream)
            return audio_path
        finally:
            # 6. 结束会话
            if self.sid:
                self.session_end()
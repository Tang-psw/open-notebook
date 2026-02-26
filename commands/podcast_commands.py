import time
import os
from pathlib import Path
from typing import Optional, Dict, Any, List

from loguru import logger
from pydantic import BaseModel
from surreal_commands import CommandInput, CommandOutput, command

from open_notebook.config import DATA_FOLDER
from open_notebook.database.repository import ensure_record_id, repo_query
from open_notebook.podcasts.models import EpisodeProfile, PodcastEpisode, SpeakerProfile

# 讯飞TTS客户端（项目已有组件）
from api.iflytek_tts_client import IflytekTTSService

# 仅导入podcast_creator中存在的函数
try:
    from podcast_creator.nodes import generate_outline_node, generate_transcript_node
    from podcast_creator import configure
except ImportError as e:
    logger.warning(f"podcast_creator import warning: {e}")
    generate_outline_node = None
    generate_transcript_node = None
    configure = lambda key, value: None


def full_model_dump(model):
    """通用模型转字典函数（复用项目已有逻辑）"""
    if isinstance(model, BaseModel):
        return model.model_dump()
    elif isinstance(model, dict):
        return {k: full_model_dump(v) for k, v in model.items()}
    elif isinstance(model, list):
        return [full_model_dump(item) for item in model]
    else:
        return model


# ====== 关键修复：动态创建兼容的 SpeakerProfile 包装类 ======
class CompatibleSpeakerProfile:
    """
    一个包装类，用于将 open_notebook 的 SpeakerProfile 转换为 podcast_creator 所期望的格式。
    它代理所有属性，并提供缺失的 get_speaker_names 方法。
    """

    def __init__(self, original_profile: SpeakerProfile):
        self._original = original_profile

    def __getattr__(self, name):
        # 代理所有对原始 Pydantic 模型的属性访问
        return getattr(self._original, name)

    def get_speaker_names(self) -> List[str]:
        """
        提供 podcast_creator 所需的方法。
        从 speakers 列表中提取每个 speaker 的 'name' 字段。
        """
        return [speaker.get("name") for speaker in self._original.speakers]


async def get_full_speaker_profile(profile_name: str) -> SpeakerProfile:
    """
    通过名称获取完整的SpeakerProfile对象（Pydantic模型）
    """
    try:
        speaker_profiles = await repo_query("SELECT * FROM speaker_profile")
        for profile in speaker_profiles:
            if profile.get("name") == profile_name:
                # 确保兼容性
                profile.setdefault("tts_provider", "openai")
                profile.setdefault("tts_model", "gpt-4o-mini-tts")
                return SpeakerProfile(**profile)
        raise ValueError(f"Speaker profile '{profile_name}' not found in database")
    except Exception as e:
        logger.error(f"Failed to get full speaker profile: {e}")
        raise


async def get_full_episode_profile(profile_name: str) -> EpisodeProfile:
    """获取完整的EpisodeProfile对象（Pydantic模型）"""
    try:
        episode_profiles = await repo_query("SELECT * FROM episode_profile")
        for profile in episode_profiles:
            if profile.get("name") == profile_name:
                return EpisodeProfile(**profile)
        raise ValueError(f"Episode profile '{profile_name}' not found in database")
    except Exception as e:
        logger.error(f"Failed to get full episode profile: {e}")
        raise


# 命令入参模型
class PodcastGenerationInput(CommandInput):
    episode_profile: str
    speaker_profile: str
    episode_name: str
    content: str
    briefing_suffix: Optional[str] = None


# 命令出参模型
class PodcastGenerationOutput(CommandOutput):
    success: bool
    episode_id: Optional[str] = None
    audio_file_path: Optional[str] = None
    transcript: Optional[dict] = None
    outline: Optional[dict] = None
    processing_time: float
    error_message: Optional[str] = None


def _extract_segments(data):
    """
    安全提取 segments 列表。
    如果 data 有 .segments 属性，返回它；否则假设 data 本身就是列表。
    """
    if hasattr(data, 'segments'):
        return data.segments
    else:
        return data  # 假设已经是列表


async def generate_podcast_content_only(
        content: str,
        briefing: str,
        episode_name: str,
        speaker_profile: SpeakerProfile,
        episode_profile: EpisodeProfile,
        num_segments: int = 5
) -> Dict[str, Any]:
    """
    生成播客大纲和剧本
    修复：使用 CompatibleSpeakerProfile 包装原始模型，以满足 podcast_creator 的接口要求。
    """
    # ⚠️ 关键修复：包装 speaker_profile
    wrapped_speaker_profile = CompatibleSpeakerProfile(speaker_profile)
    # episode_profile 可能不需要特殊方法，保持原样即可
    episode_profile_dict = full_model_dump(episode_profile)

    config = {
        "metadata": {
            "outline_provider": episode_profile_dict.get("outline_provider", "openai"),
            "outline_model": episode_profile_dict.get("outline_model", "gpt-4o-mini"),
            "transcript_provider": episode_profile_dict.get("transcript_provider", "openai"),
            "transcript_model": episode_profile_dict.get("transcript_model", "gpt-4o-mini"),
            "speaker_config": full_model_dump(speaker_profile),
            "episode_profile": episode_profile_dict,
            "generate_audio": False,
            "tts_enabled": False,
            "audio_generation_enabled": False
        },
        "configurable": {
            "thread_id": f"podcast-{episode_name}-{int(time.time())}",
            "max_tokens": 4096
        }
    }

    outline_state = {
        "content": content,
        "briefing": briefing,
        "episode_name": episode_name,
        "num_segments": num_segments,
        # 传入包装后的对象，它既有 .speakers 属性，也有 .get_speaker_names() 方法
        "speaker_profile": wrapped_speaker_profile,
        "episode_profile": episode_profile_dict,
        "generate_audio": False
    }

    if generate_outline_node is None:
        raise RuntimeError("podcast_creator nodes are not properly initialized")

    logger.info(f"Generating podcast outline with {num_segments} segments...")
    outline_result = await generate_outline_node(outline_state, config)

    outline = outline_result.get("outline")
    # ✅ 修复：安全提取 segments
    outline_segments = _extract_segments(outline)
    logger.info(f"Generated outline with {len(outline_segments)} segments")

    transcript_state = {
        **outline_state,
        "outline": outline,
        "generate_audio": False
    }
    logger.info("Generating podcast transcript from outline...")
    transcript_result = await generate_transcript_node(transcript_state, config)
    transcript = transcript_result.get("transcript")
    # ✅ 修复：安全提取 segments
    transcript_segments = _extract_segments(transcript)
    logger.info(f"Generated transcript with {len(transcript_segments)} dialogue segments")

    return {
        "outline": outline,
        "transcript": transcript,
        "content": content,
        "episode_name": episode_name
    }


@command("generate_podcast", app="open_notebook")
async def generate_podcast_command(
        input_data: PodcastGenerationInput,
) -> PodcastGenerationOutput:
    """
    官方规范的播客生成命令
    功能：生成大纲+剧本+讯飞TTS音频，禁用内置TTS
    """
    start_time = time.time()
    episode = None
    audio_path = None

    try:
        logger.info(f"Starting podcast generation for episode: {input_data.episode_name}")
        logger.info(f"Using episode profile: {input_data.episode_profile}")

        # 获取完整的 profile 对象（用于后续的 model_dump）
        full_episode_profile = await get_full_episode_profile(input_data.episode_profile)
        full_speaker_profile = await get_full_speaker_profile(input_data.speaker_profile)

        logger.info(f"Loaded full episode profile: {full_episode_profile.name}")
        logger.info(f"Loaded full speaker profile: {full_speaker_profile.name}")

        # 配置全局设置（使用字典形式）
        configure("speakers_config", {"profiles": {full_speaker_profile.name: full_model_dump(full_speaker_profile)}})
        configure("episode_config", {"profiles": {full_episode_profile.name: full_model_dump(full_episode_profile)}})
        configure("default_num_segments", 5)
        configure("speaker_config", full_model_dump(full_speaker_profile))
        configure("active_episode_profile", full_model_dump(full_episode_profile))
        configure("generate_audio", False)

        # 构造 briefing
        briefing = full_episode_profile.default_briefing
        briefing += "\n\nIMPORTANT: ONLY generate text content (outline and transcript) in Chinese. "
        briefing += "DO NOT generate any audio files or call TTS APIs. Audio will be handled separately."
        if input_data.briefing_suffix:
            briefing += f"\n\nAdditional instructions: {input_data.briefing_suffix}"

        # 创建数据库记录
        episode = PodcastEpisode(
            name=input_data.episode_name,
            episode_profile=full_model_dump(full_episode_profile),
            speaker_profile=full_model_dump(full_speaker_profile),
            command=ensure_record_id(input_data.execution_context.command_id) if input_data.execution_context else None,
            briefing=briefing,
            content=input_data.content,
            audio_file=None,
            transcript=None,
            outline=None,
        )
        await episode.save()
        logger.info(f"Generated briefing (length: {len(briefing)} chars)")

        # 创建输出目录
        output_dir = Path(f"{DATA_FOLDER}/podcasts/episodes/{input_data.episode_name}")
        output_dir.mkdir(parents=True, exist_ok=True)
        logger.info(f"Created output directory: {output_dir}")

        # 生成内容
        logger.info("Generating podcast content (outline + transcript only)...")
        result = await generate_podcast_content_only(
            content=input_data.content,
            briefing=briefing,
            episode_name=input_data.episode_name,
            speaker_profile=full_speaker_profile,
            episode_profile=full_episode_profile,
            num_segments=5
        )

        # ===== 新增：构建 speaker 到中文代称的映射 =====
        speaker_list = full_speaker_profile.speakers  # 来自 SpeakerProfile 的 speakers 列表
        speaker_name_to_alias = {}
        aliases = ["甲", "乙", "丙", "丁", "戊", "己", "庚", "辛", "壬", "癸"]
        for i, spk in enumerate(speaker_list):
            original_name = spk.get("name", f"Speaker_{i}")
            alias = aliases[i] if i < len(aliases) else f"嘉宾{i+1}"
            speaker_name_to_alias[original_name] = alias

        logger.info(f"Speaker alias mapping: {speaker_name_to_alias}")

        # ===== 提取并预处理 transcript segments =====
        transcript_data = result["transcript"]
        transcript_segments = _extract_segments(transcript_data)
        dialogue_text = ""

        # 同时准备用于存储的 cleaned transcript（带中文别名）
        cleaned_transcript_for_db = []

        for seg in transcript_segments:
            original_speaker = getattr(seg, "speaker", "主持人")
            dialogue = getattr(seg, "dialogue", getattr(seg, "text", "")).strip()

            if not dialogue:
                continue

            # 替换为中文代称（用于存储和显示）
            alias = speaker_name_to_alias.get(original_speaker, "未知")
            cleaned_transcript_for_db.append({
                "speaker": alias,
                "dialogue": dialogue
            })

            # ✅ 关键：TTS 只读 dialogue 内容，不读人名！
            dialogue_text += dialogue + "\n\n"

        if not dialogue_text.strip():
            dialogue_text = input_data.content

        if not dialogue_text.strip():
            raise ValueError("No valid transcript content to generate audio")

        # 讯飞TTS生成音频（只传纯对话文本）
        logger.info("Starting Iflytek TTS audio generation...")
        tts_client = IflytekTTSService()
        audio_path = tts_client.generate_audio(
            text=dialogue_text,
            output_dir=str(output_dir),
            episode_name=input_data.episode_name,
            is_text_stream=False
        )

        if not audio_path or not Path(audio_path).exists():
            raise ValueError(f"Iflytek TTS failed to generate audio file: {audio_path}")
        logger.info(f"Iflytek TTS audio generated: {audio_path}")

        # 更新数据库记录（使用中文别名版本的 transcript）
        episode.audio_file = audio_path
        episode.transcript = {"transcript": cleaned_transcript_for_db}
        episode.outline = full_model_dump(result["outline"])
        await episode.save()

        processing_time = time.time() - start_time
        logger.success(f"Podcast generated successfully! Time: {processing_time:.2f}s, Episode ID: {episode.id}")

        return PodcastGenerationOutput(
            success=True,
            episode_id=str(episode.id),
            audio_file_path=audio_path,
            transcript={"transcript": cleaned_transcript_for_db},
            outline=full_model_dump(result["outline"]),
            processing_time=processing_time,
            error_message=None
        )

    except Exception as e:
        processing_time = time.time() - start_time
        error_msg = str(e)
        logger.error(f"Podcast generation failed: {error_msg}")
        logger.exception(e)

        # 友好的错误提示分类
        if "speakers" in error_msg:
            error_msg = "Speaker配置错误：缺少speakers属性，请检查speaker_profile数据"
        elif "KeyError" in error_msg:
            error_msg = f"参数缺失：{error_msg}，请检查profile配置完整性"
        elif "TTS" in error_msg:
            error_msg = f"讯飞TTS错误：{error_msg}，请检查TTS配置和API密钥"
        elif "gpt-5" in error_msg:
            error_msg = "模型错误：建议使用gpt-4o-mini替代gpt-5-mini以提高稳定性"
        elif "get_speaker_names" in error_msg:
            error_msg = "内部组件错误：SpeakerProfile数据格式不匹配，请确保配置正确。"

        return PodcastGenerationOutput(
            success=False,
            episode_id=str(episode.id) if episode else None,
            audio_file_path=audio_path,
            transcript=None,
            outline=None,
            processing_time=processing_time,
            error_message=error_msg
        )
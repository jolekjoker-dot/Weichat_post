import json
import os
import re
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from paperflow.agents.llm_utils import call_llm


logger = logging.getLogger("translator")


def load_config(config_path=None):
    if config_path is None:
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def is_english(text):
    if not text or text.strip() == "暂无描述":
        return False
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    total_chars = len(text)
    if total_chars == 0:
        return False
    return (ascii_chars / total_chars) > 0.5


def _get_api_key(cfg):
    return os.getenv("OPENAI_API_KEY") or os.getenv("TRANSLATE_API_KEY") or cfg.get("api_key", "")


def _translate_one_text(text, config):
    """翻译单段文本，内置重试"""
    if not text or not is_english(text):
        return text

    api_key = _get_api_key(config.get("config", {}))
    if not api_key:
        logger.warning("未设置有效的API Key，跳过翻译")
        return text

    prompt_cfg = config.get("prompt", {})
    role = prompt_cfg.get("role", "你是一个专业的技术文档翻译助手")

    messages = [
        {"role": "system", "content": role},
        {"role": "user", "content": f"请将以下英文翻译为中文，只输出翻译结果，不要添加任何解释：\n\n{text}"},
    ]

    try:
        config_with_key = json.loads(json.dumps(config))
        config_with_key["config"]["api_key"] = api_key
        return call_llm(messages, config_with_key, logger)
    except Exception as e:
        logger.error("翻译失败: %s: %s", type(e).__name__, e)
        return text


def _translate_one_project(project, config):
    """翻译单个项目的描述"""
    translated_project = project.copy()
    original_desc = project.get("description", "")
    existing_cn = project.get("description_cn", "")

    if existing_cn and existing_cn != original_desc and not is_english(existing_cn):
        logger.info("已有翻译，跳过: %s", project.get("name", ""))
    elif is_english(original_desc):
        translated_project["description_cn"] = _translate_one_text(original_desc, config)
    else:
        translated_project["description_cn"] = original_desc

    return translated_project


def translate_projects(projects, config=None):
    if config is None:
        config = load_config()

    cfg = config.get("config", {})
    max_workers = cfg.get("max_workers", 4)
    total = len(projects)

    if total <= 1:
        return [_translate_one_project(p, config) for p in projects]

    translated = [None] * total
    with ThreadPoolExecutor(max_workers=min(max_workers, total)) as pool:
        future_to_idx = {
            pool.submit(_translate_one_project, p, config): i
            for i, p in enumerate(projects)
        }
        for future in as_completed(future_to_idx):
            idx = future_to_idx[future]
            try:
                translated[idx] = future.result()
                logger.info("翻译进度: %s/%s", sum(1 for t in translated if t is not None), total)
            except Exception as e:
                logger.error("翻译项目异常: %s: %s", type(e).__name__, e)
                translated[idx] = projects[idx]  # fallback

    return translated


def run(projects_list, config=None):
    if config is None:
        config = load_config()

    logger.info("开始翻译项目描述... (共 %s 个项目)", len(projects_list))
    translated = translate_projects(projects_list, config)
    logger.info("翻译完成")
    return translated


if __name__ == "__main__":
    import sys as _sys
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".env"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-5s] %(name)s: %(message)s")
    if len(_sys.argv) > 1:
        input_path = _sys.argv[1]
    else:
        input_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "github_scraper", "scraped_data.json")

    with open(input_path, "r", encoding="utf-8") as f:
        scraped_data = json.load(f)

    all_projects = scraped_data.get("most_starred", []) + scraped_data.get("newest", [])
    result = run(all_projects)

    output_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "output")
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, "translated_data.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    logger.info("翻译结果已保存到: %s", output_path)

import json
import os
import re
import time
import datetime
import html as html_module
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

from paperflow.agents.llm_utils import call_llm


logger = logging.getLogger("wechat_rewriter")


def load_config(config_path=None):
    if config_path is None:
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _get_api_key(cfg):
    return os.getenv("OPENAI_API_KEY") or cfg.get("api_key", "")


def parse_analysis_sections(md_content):
    projects = []
    lines = md_content.split('\n')

    current_name = None
    current_category = None
    current_lines = []

    for line in lines:
        proj_match = re.match(r'^### \d+\.\s+(.+?)(（(?:最多星|最新)\s+TOP\s+\d+）)\s*$', line)
        if proj_match:
            if current_name and current_lines:
                projects.append({
                    "name": current_name,
                    "category": current_category,
                    "content": "\n".join(current_lines).strip(),
                })

            current_name = proj_match.group(1).strip()
            tag = proj_match.group(2)
            current_category = "最多星" if "最多星" in tag else "最新"
            current_lines = [line]
        elif current_name is not None:
            current_lines.append(line)

    if current_name and current_lines:
        projects.append({
            "name": current_name,
            "category": current_category,
            "content": "\n".join(current_lines).strip(),
        })

    if not projects:
        projects.append({
            "name": "完整分析",
            "category": "全部",
            "content": md_content,
        })

    return projects


def _rewrite_one(project_content, project_name, project_index, config):
    """改写单个项目（供并发调用）"""
    cfg = config.get("config", {})
    api_key = _get_api_key(cfg)

    if not api_key:
        return "未设置有效的API Key，无法进行改写"

    prompt_cfg = config.get("prompt", {})
    role = prompt_cfg.get("role", "")
    tasks = prompt_cfg.get("tasks", [])
    constraints = prompt_cfg.get("constraints", [])

    output_structure = prompt_cfg.get("output_structure", "")
    system_prompt = f"""{role}

你正在改写的是关于 **{project_name}** 的技术分析报告。

必须严格按以下三段式输出：

{output_structure}

你的任务："""
    for i, task in enumerate(tasks, 1):
        system_prompt += f"\n{i}. {task}"
    system_prompt += "\n\n注意："
    for c in constraints:
        system_prompt += f"\n- {c}"

    user_prompt = f"""请将以下关于 **{project_name}** 的技术分析报告，改写为微信公众号快报风格。

输出格式：
1. ### 项目名（英文原名）
2. 一段话总结（150-200字，口语化，把\"是什么 + 为什么牛 + 适合谁\"串成一段自然的话）
3. **📌 要点**（2-3条bullet，每条不超过25字）

不要输出代码片段，不要用 #### 子标题，不要用**加粗**的分类标题。
直接输出Markdown，不要加额外说明。

原始分析内容：

{project_content}"""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    config_with_key = json.loads(json.dumps(config))
    config_with_key["config"]["api_key"] = api_key

    try:
        return call_llm(messages, config_with_key, logger)
    except Exception as e:
        logger.error("改写异常: %s: %s", type(e).__name__, e)
        return f"改写失败: {type(e).__name__}"


def generate_article_header(timestamp, category):
    date_display = datetime.datetime.strptime(timestamp, "%Y-%m-%d").strftime("%Y年%m月%d日")

    if category == "最多星":
        title = f"# AI Agent 开源速览 · 一段话看懂最受关注的项目 · {date_display}"
        subtitle = "> 本期精选 GitHub 上星标数最高的 AI Agent 项目，一段话看懂它们的亮点，看看大家都在关注什么。"
    else:
        title = f"# AI Agent 开源速览 · 一段话看懂最新涌现的项目 · {date_display}"
        subtitle = "> 本期精选 GitHub 上最新涌现的 AI Agent 项目，一段话看懂新秀们带来了什么新玩法。"

    md = []
    md.append(title)
    md.append("")
    md.append(subtitle)
    md.append("")
    md.append("---")
    md.append("")
    return "\n".join(md)


def generate_article_footer(category):
    md = []
    md.append("---")
    md.append("")

    md.append("> 本文由 AI Agent GitHub 项目抓取系统自动生成，每周更新最受关注和最新发布的 AI Agent 开源项目。")
    md.append("> ")
    md.append("> 觉得有用的话，**转发给同样关注 AI Agent 的朋友**。下期见 👋")
    md.append("")
    return "\n".join(md)


def md_to_html(md_text, date_display):
    title_match = re.search(r'^# (.+)$', md_text, re.MULTILINE)
    title = title_match.group(1) if title_match else "AI Agent 开源项目精选"
    title_escaped = html_module.escape(title)

    lines = md_text.split('\n')
    html_lines = []
    in_blockquote = False
    in_code_block = False
    in_list = False
    code_buffer = []

    def close_open_context():
        nonlocal in_blockquote, in_list
        if in_list:
            html_lines.append('</ul>')
            in_list = False
        if in_blockquote:
            html_lines.append('</blockquote>')
            in_blockquote = False

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('```'):
            if in_code_block:
                code_text = html_module.escape('\n'.join(code_buffer))
                code_lines = code_text.split('\n')
                code_inner = ''.join(f'<span style="display:block;">{cl if cl.strip() else "&nbsp;"}</span>' for cl in code_lines)
                html_lines.append(
                    f'<section style="background:#f6f8fa;border-radius:8px;padding:16px;margin:12px 0;font-size:14px;line-height:1.8;color:#24292e;font-family:Consolas,\'Courier New\',monospace;white-space:pre-wrap;word-wrap:break-word;overflow-x:auto;">'
                    f'{code_inner}</section>'
                )
                code_buffer = []
                in_code_block = False
            else:
                close_open_context()
                in_code_block = True
            continue

        if in_code_block:
            code_buffer.append(line)
            continue

        if in_blockquote and not line.startswith('>'):
            html_lines.append('</blockquote>')
            in_blockquote = False

        if in_list and not re.match(r'^\s*[\*\-]\s+', line) and line.strip() != '':
            html_lines.append('</ul>')
            in_list = False

        if line.startswith('# '):
            html_lines.append(f'<h1 style="font-size:22px;color:#1a1a1a;font-weight:bold;text-align:center;margin:24px 0 8px;line-height:1.4;">{process_inline(line[2:])}</h1>')
        elif line.startswith('## '):
            html_lines.append(f'<h2 style="font-size:19px;color:#07689f;font-weight:bold;margin:28px 0 12px;padding-bottom:8px;border-bottom:2px solid #07689f;">{process_inline(line[3:])}</h2>')
        elif line.startswith('### '):
            html_lines.append(f'<h3 style="font-size:17px;color:#e64c4c;font-weight:bold;margin:20px 0 10px;">{process_inline(line[4:])}</h3>')
        elif line.startswith('#### '):
            html_lines.append(f'<h4 style="font-size:15px;color:#2c3e50;font-weight:bold;margin:16px 0 8px;">{process_inline(line[5:])}</h4>')
        elif line.startswith('> '):
            if not in_blockquote:
                html_lines.append('<blockquote style="border-left:4px solid #07689f;padding:8px 16px;margin:12px 0;background:#f0f7ff;color:#555;font-size:14px;">')
                in_blockquote = True
            html_lines.append(f'<p style="margin:4px 0;">{process_inline(line[2:])}</p>')
        elif re.match(r'^\s*[\*\-]\s+', line):
            if not in_list:
                html_lines.append('<ul style="padding-left:20px;margin:8px 0;">')
                in_list = True
            content = re.sub(r'^\s*[\*\-]\s+', '', line)
            html_lines.append(f'<li style="margin:4px 0;line-height:1.8;color:#333;font-size:15px;">{process_inline(content)}</li>')
        elif line.startswith('---'):
            html_lines.append('<hr style="border:none;border-top:1px solid #e0e0e0;margin:20px 0;">')
        elif line.strip() == '':
            if in_list:
                html_lines.append('</ul>')
                in_list = False
            html_lines.append('')
        else:
            html_lines.append(f'<p style="margin:8px 0;line-height:1.8;color:#333;font-size:15px;">{process_inline(line)}</p>')

    if in_blockquote:
        html_lines.append('</blockquote>')
    if in_list:
        html_lines.append('</ul>')
    if in_code_block and code_buffer:
        code_text = html_module.escape('\n'.join(code_buffer))
        code_lines = code_text.split('\n')
        code_inner = ''.join(f'<span style="display:block;">{cl if cl.strip() else "&nbsp;"}</span>' for cl in code_lines)
        html_lines.append(
            f'<section style="background:#f6f8fa;border-radius:8px;padding:16px;margin:12px 0;font-size:14px;line-height:1.8;color:#24292e;font-family:Consolas,\'Courier New\',monospace;white-space:pre-wrap;word-wrap:break-word;overflow-x:auto;">'
            f'{code_inner}</section>'
        )

    body = '\n'.join(html_lines)

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title_escaped}</title>
</head>
<body style="margin:0;padding:0;background:#f5f5f5;">
<div style="max-width:640px;margin:0 auto;background:#fff;padding:20px 24px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;">
{body}
</div>
</body>
</html>"""


def process_inline(text):
    text = re.sub(r'\*\*(.+?)\*\*', r'<strong style="color:#1a1a1a;">\1</strong>', text)
    text = re.sub(r'\*(.+?)\*', r'<em>\1</em>', text)
    text = re.sub(r'`([^`]+)`', r'<code style="background:#f0f0f0;padding:2px 6px;border-radius:4px;font-size:13px;color:#e64c4c;">\1</code>', text)
    text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2" style="color:#07689f;text-decoration:none;">\1</a>', text)
    return text


def build_article(projects, rewritten_projects, category, timestamp):
    article = []
    article.append(generate_article_header(timestamp, category))

    for i, (project, rewritten) in enumerate(zip(projects, rewritten_projects), 1):
        name_clean = re.sub(r'[（(].*?[）)]', '', project["name"]).strip()
        if category == "最多星":
            icon = "⭐"
        else:
            icon = "🆕"
        section_title = f"## {icon} {name_clean}"

        article.append(section_title)
        article.append("")
        article.append(rewritten)
        article.append("")

    article.append(generate_article_footer(category))
    return "\n".join(article)


def save_article(md_text, timestamp, category, articles_dir):
    date_display = datetime.datetime.strptime(timestamp, "%Y-%m-%d").strftime("%Y年%m月%d日")

    md_filename = f"{timestamp}_{category}_wechat_article.md"
    md_path = os.path.join(articles_dir, md_filename)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_text)
    logger.info("Markdown已生成: articles/%s/%s", timestamp, md_filename)

    html_text = md_to_html(md_text, date_display)
    html_filename = f"{timestamp}_{category}_wechat_article.html"
    html_path = os.path.join(articles_dir, html_filename)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_text)
    logger.info("HTML已生成: articles/%s/%s", timestamp, html_filename)

    return md_path, html_path


def run(analysis_md_path, config=None, timestamp=None):
    if config is None:
        config = load_config()

    if timestamp is None:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d")

    logger.info("步骤1/3: 解析分析报告...")

    with open(analysis_md_path, "r", encoding="utf-8") as f:
        md_content = f.read()

    projects = parse_analysis_sections(md_content)
    logger.info("共解析到 %s 个独立项目", len(projects))

    starred = [p for p in projects if p["category"] == "最多星"]
    newest = [p for p in projects if p["category"] == "最新"]

    logger.info("最多星: %s 个, 最新: %s 个", len(starred), len(newest))

    # 步骤2：并发改写
    logger.info("步骤2/3: 逐个项目改写为推文风格（并发）...")
    all_projects = starred + newest
    cfg = config.get("config", {})
    max_workers = cfg.get("max_workers", 4)

    rewritten = {}
    if len(all_projects) <= 1:
        for i, project in enumerate(all_projects, 1):
            logger.info("[%s/%s] 正在改写: %s ...", i, len(all_projects), project["name"])
            rewritten[project["name"]] = _rewrite_one(
                project["content"], project["name"], i, config
            )
            logger.info("[%s/%s] 改写完成: %s", i, len(all_projects), project["name"])
    else:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(all_projects))) as pool:
            future_to_name = {}
            for project in all_projects:
                f = pool.submit(
                    _rewrite_one, project["content"], project["name"], 0, config
                )
                future_to_name[f] = project["name"]

            completed = 0
            for future in as_completed(future_to_name):
                name = future_to_name[future]
                completed += 1
                try:
                    rewritten[name] = future.result()
                    logger.info("[%s/%s] 改写完成: %s", completed, len(all_projects), name)
                except Exception as e:
                    logger.error("[%s/%s] 改写异常: %s: %s", completed, len(all_projects), type(e).__name__, e)
                    rewritten[name] = f"改写失败: {type(e).__name__}"

    # 步骤3：组装推文
    logger.info("步骤3/3: 组装两篇独立推文...")

    base_dir = os.path.dirname(os.path.abspath(__file__))
    articles_dir = os.path.normpath(os.path.join(base_dir, "..", "..", "..", "articles", timestamp))
    os.makedirs(articles_dir, exist_ok=True)

    output_paths = []

    if starred:
        logger.info("生成最多星推文...")
        starred_rewritten = [rewritten[p["name"]] for p in starred]
        starred_md = build_article(starred, starred_rewritten, "最多星", timestamp)
        starred_paths = save_article(starred_md, timestamp, "most_starred", articles_dir)
        output_paths.append(starred_paths)

    if newest:
        logger.info("生成最新项目推文...")
        newest_rewritten = [rewritten[p["name"]] for p in newest]
        newest_md = build_article(newest, newest_rewritten, "最新", timestamp)
        newest_paths = save_article(newest_md, timestamp, "newest", articles_dir)
        output_paths.append(newest_paths)

    all_md_paths = [p[0] for p in output_paths]
    all_html_paths = [p[1] for p in output_paths]

    return all_md_paths, all_html_paths


if __name__ == "__main__":
    import sys as _sys
    import glob as _glob
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".env"))

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-5s] %(name)s: %(message)s")

    base_dir = os.path.dirname(os.path.abspath(__file__))
    analysis_dir = os.path.normpath(os.path.join(base_dir, "..", "..", "..", "analysis"))

    if not os.path.exists(analysis_dir):
        logger.error("analysis目录不存在，请先运行分析流程")
        _sys.exit(1)

    md_files = _glob.glob(os.path.join(analysis_dir, "**", "*.md"), recursive=True)
    if not md_files:
        logger.error("analysis目录中没有找到.md文件")
        _sys.exit(1)

    latest_file = max(md_files, key=os.path.getmtime)
    logger.info("使用最新的分析报告: %s", os.path.basename(latest_file))

    output_md_paths, output_html_paths = run(latest_file)
    logger.info("共生成 %s 篇推文:", len(output_md_paths))
    for md_path, html_path in zip(output_md_paths, output_html_paths):
        logger.info("  Markdown: %s", md_path)
        logger.info("  HTML:     %s", html_path)

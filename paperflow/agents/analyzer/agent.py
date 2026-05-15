import json
import os
import re
import time
import datetime
import zipfile

import shutil
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from paperflow.agents.llm_utils import call_llm


logger = logging.getLogger("analyzer")


def load_config(config_path=None):
    if config_path is None:
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def _get_api_key(cfg):
    return os.getenv("OPENAI_API_KEY") or cfg.get("api_key", "")


def safe_move(src, dst):
    """跨平台安全移动目录，支持Windows长路径"""
    src = os.path.normpath(src)
    dst = os.path.normpath(dst)
    if os.name == "nt":
        src = "\\\\?\\" + os.path.abspath(src)
        dst = "\\\\?\\" + os.path.abspath(dst)
    shutil.move(src, dst)


def clone_repo(url, target_dir):
    """下载源码zip并解压到目标目录"""
    owner = ""
    repo = ""
    parts = url.rstrip("/").split("/")
    if len(parts) >= 5:
        owner = parts[3]
        repo = parts[4]
    if not owner or not repo:
        logger.error("无法解析URL: %s", url)
        return False

    zip_urls = [
        f"https://ghfast.top/https://github.com/{owner}/{repo}/archive/refs/heads/main.zip",
        f"https://ghfast.top/https://github.com/{owner}/{repo}/archive/refs/heads/master.zip",
        f"https://github.com/{owner}/{repo}/archive/refs/heads/main.zip",
        f"https://github.com/{owner}/{repo}/archive/refs/heads/master.zip",
    ]

    parent_dir = os.path.dirname(os.path.normpath(target_dir))
    os.makedirs(parent_dir, exist_ok=True)
    zip_path = os.path.join(parent_dir, f"{repo}.zip")

    try:
        for zip_url in zip_urls:
            try:
                logger.info("下载: %s (%s)", zip_url.split("/")[-1], zip_url.split("/")[2])
                resp = requests.get(zip_url, timeout=180, stream=True)
                if resp.status_code != 200:
                    continue
                with open(zip_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        f.write(chunk)
                logger.info("下载完成，解压到 repos/ ...")
                break
            except requests.RequestException:
                continue
        else:
            logger.error("下载失败，所有源均不可用: %s/%s", owner, repo)
            return False

        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                try:
                    zf.extract(member, parent_dir)
                except (OSError, IOError) as e:
                    logger.warning("跳过无法解压的文件: %s (%s)", member.filename, e)

        # zip 内顶层目录名，如 "project-main"
        inner_name = zf.namelist()[0].split("/")[0]
        inner_dir = os.path.join(parent_dir, inner_name)
        target_dir = os.path.normpath(target_dir)

        if os.path.isdir(inner_dir):
            safe_move(inner_dir, target_dir)
        else:
            os.makedirs(target_dir, exist_ok=True)

        with open(os.path.join(target_dir, ".download_done"), "w") as f:
            f.write("ok")
        logger.info("解压完成: %s/%s -> repos/", owner, repo)
        return True
    except Exception as e:
        logger.error("处理异常: %s: %s", type(e).__name__, e)
        if target_dir and os.path.isdir(target_dir):
            shutil.rmtree(target_dir, ignore_errors=True)
        return False
    finally:
        if os.path.exists(zip_path):
            os.remove(zip_path)


def download_projects(projects, repos_dir):
    """下载项目到本地（保持串行，避免 GitHub 限流）"""
    downloaded = []

    for i, project in enumerate(projects, 1):
        category = project.get("category", "most_starred")
        repo_name = project.get("repo") or project.get("full_name", "").split("/")[-1] or project.get("name", f"repo_{i}")
        project["repo"] = repo_name

        category_dir = os.path.normpath(os.path.join(repos_dir, category))
        os.makedirs(category_dir, exist_ok=True)
        target = os.path.normpath(os.path.join(category_dir, repo_name))

        if os.path.exists(os.path.join(target, ".download_done")):
            logger.info("[%s/%s] 已下载，跳过: %s", i, len(projects), repo_name)
            project["local_path"] = target
            downloaded.append(project)
            continue

        url = project.get("url", "")
        if not url:
            logger.warning("[%s/%s] 无URL，跳过: %s", i, len(projects), repo_name)
            continue

        logger.info("[%s/%s] 下载: %s ...", i, len(projects), repo_name)
        if clone_repo(url, target):
            project["local_path"] = target
            downloaded.append(project)

    return downloaded


def scan_local_repo(repo_path, config):
    """扫描本地仓库，获取目录结构和关键文件内容"""
    cfg = config.get("config", {})
    max_depth = cfg.get("scan_max_depth", 2)
    max_files = cfg.get("scan_max_files", 30)
    readme_max_chars = cfg.get("readme_max_chars", 6000)
    key_file_max_chars = cfg.get("key_file_max_chars", 3000)

    ignore_dirs = {
        ".git", "node_modules", "__pycache__", ".venv", "venv",
        "dist", "build", ".next", ".nuxt", "target", "vendor",
    }
    ignore_exts = {
        ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".woff",
        ".woff2", ".ttf", ".eot", ".map", ".lock", ".min.js", ".min.css",
    }
    key_files = {
        "README.md", "readme.md", "README.rst",
        "setup.py", "setup.cfg", "pyproject.toml",
        "package.json", "Cargo.toml", "go.mod",
        "Dockerfile", "docker-compose.yml", "docker-compose.yaml",
        "Makefile", "Pipfile", "requirements.txt",
        "CLAUDE.md", "AGENTS.md",
    }
    source_exts = {
        ".py", ".ts", ".js", ".tsx", ".jsx", ".go", ".rs", ".java",
    }

    tree_lines = []
    readme_content = ""
    key_file_contents = []
    source_file_contents = []
    source_file_count = 0
    max_source_files = 10

    def scan(path, depth=0, prefix=""):
        nonlocal source_file_count
        if depth > max_depth:
            return
        try:
            entries = sorted(os.listdir(path))
        except (PermissionError, FileNotFoundError, OSError):
            return

        file_count = 0
        dir_count = 0
        total_entries = len(entries)

        for entry in entries:
            if file_count + dir_count >= max_files:
                tree_lines.append(f"{prefix}  ... (还有 {total_entries - file_count - dir_count} 项)")
                break

            full_path = os.path.join(path, entry)
            rel_path = os.path.relpath(full_path, repo_path)

            if os.path.isdir(full_path):
                if entry in ignore_dirs:
                    continue
                tree_lines.append(f"{prefix}📁 {entry}/")
                scan(full_path, depth + 1, prefix + "  ")
                dir_count += 1
            else:
                if any(entry.endswith(ext) for ext in ignore_exts):
                    continue
                tree_lines.append(f"{prefix}📄 {entry}")
                file_count += 1

                if entry in key_files:
                    content = read_file_safe(full_path, key_file_max_chars)
                    if content:
                        key_file_contents.append(f"--- 文件: {rel_path} ---\n{content}")
                elif source_file_count < max_source_files:
                    _, ext = os.path.splitext(entry)
                    if ext in source_exts:
                        content = read_file_safe(full_path, 2000)
                        if content and len(content.strip()) > 50:
                            source_file_contents.append(f"--- 源码文件: {rel_path} ---\n{content}")
                            source_file_count += 1

    scan(repo_path)

    readme_path = None
    for name in ["README.md", "readme.md", "README.rst", "README"]:
        p = os.path.join(repo_path, name)
        if os.path.exists(p):
            readme_path = p
            break
    if readme_path:
        readme_content = read_file_safe(readme_path, readme_max_chars)

    return {
        "tree": "\n".join(tree_lines),
        "readme": readme_content,
        "key_files": "\n\n".join(key_file_contents),
        "source_files": "\n\n".join(source_file_contents),
    }


def read_file_safe(file_path, max_chars=3000):
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read(max_chars)
        return content
    except Exception:
        return ""


def _analyze_one(project_info, scan_result, category, config):
    """分析单个项目（供并发调用）"""
    cfg = config.get("config", {})
    api_key = _get_api_key(cfg)

    if not api_key:
        return "未设置有效的API Key，无法进行分析"

    prompt_cfg = config.get("prompt", {})
    role = prompt_cfg.get("role", "")
    tasks = prompt_cfg.get("tasks", [])
    constraints = prompt_cfg.get("constraints", [])

    category_label = "最多星项目" if category == "most_starred" else "最新项目"

    system_prompt = f"{role}\n\n任务：\n"
    for i, task in enumerate(tasks, 1):
        system_prompt += f"{i}. {task}\n"
    system_prompt += "\n约束：\n"
    for constraint in constraints:
        system_prompt += f"- {constraint}\n"

    user_prompt = f"""请分析以下GitHub项目（{category_label}）：

项目名称：{project_info.get('name', '')}
仓库全名：{project_info.get('full_name', '')}
项目链接：{project_info.get('url', '')}
项目描述：{project_info.get('description', '')}
中文描述：{project_info.get('description_cn', '')}

本地仓库目录结构：
{scan_result.get('tree', '无')}

README内容：
{scan_result.get('readme', '无')}

关键配置/代码文件内容：
{scan_result.get('key_files', '无')}

核心源码文件内容：
{scan_result.get('source_files', '无')}

请按照任务要求进行深度分析。重点从代码层面分析创新点，引用具体文件路径和代码片段来说明项目的独特实现、设计模式和技术亮点。"""

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    config_with_key = json.loads(json.dumps(config))
    config_with_key["config"]["api_key"] = api_key

    try:
        return call_llm(messages, config_with_key, logger)
    except Exception as e:
        logger.error("LLM分析异常: %s: %s", type(e).__name__, e)
        return f"分析失败: {type(e).__name__}"


def generate_analysis_markdown(analyses, timestamp):
    """生成最终的深度分析报告"""
    now_display = datetime.datetime.strptime(timestamp, "%Y-%m-%d").strftime("%Y年%m月%d日")

    md = []
    md.append("# AI Agent 项目深度分析报告")
    md.append("")
    md.append("---")
    md.append("")
    md.append("## 报告信息")
    md.append("")
    md.append(f"- **生成时间**: {now_display}")
    md.append(f"- **分析项目数**: {len(analyses)}")
    md.append("")
    md.append("---")
    md.append("")

    starred = [a for a in analyses if a["project"].get("category") == "most_starred"]
    newest = [a for a in analyses if a["project"].get("category") == "newest"]
    section_num = 1

    if starred:
        md.append("## 一、最多星项目深度分析")
        md.append("")
        for i, item in enumerate(starred, 1):
            project = item["project"]
            analysis = item["analysis"]
            md.append(f"### {section_num}. {project.get('name', '未知项目')}（最多星 TOP {i}）")
            md.append("")
            md.append(f"**仓库链接**: [{project.get('full_name', '')}]({project.get('url', '')})")
            md.append("")
            desc = project.get('description_cn') or project.get('description', '暂无描述')
            md.append(f"**项目描述**: {desc}")
            md.append("")
            md.append(analysis)
            md.append("")
            md.append("---")
            md.append("")
            section_num += 1

    if newest:
        md.append("## 二、最新项目深度分析")
        md.append("")
        for i, item in enumerate(newest, 1):
            project = item["project"]
            analysis = item["analysis"]
            md.append(f"### {section_num}. {project.get('name', '未知项目')}（最新 TOP {i}）")
            md.append("")
            md.append(f"**仓库链接**: [{project.get('full_name', '')}]({project.get('url', '')})")
            md.append("")
            desc = project.get('description_cn') or project.get('description', '暂无描述')
            md.append(f"**项目描述**: {desc}")
            md.append("")
            md.append(analysis)
            md.append("")
            md.append("---")
            md.append("")
            section_num += 1

    md.append("*报告由 AI Agent 项目深度分析系统自动生成（基于本地仓库分析）*")

    return "\n".join(md)


def run(projects, config=None, timestamp=None):
    if config is None:
        config = load_config()

    if timestamp is None:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d")

    # 步骤1：下载（串行，避免 GitHub 限流 + 磁盘 I/O 竞争）
    logger.info("步骤1/3: 下载 %s 个仓库...", len(projects))
    base_dir = os.path.dirname(os.path.abspath(__file__))
    repos_dir = os.path.normpath(os.path.join(base_dir, "..", "..", "..", "repos"))
    downloaded = download_projects(projects, repos_dir)

    # 步骤2：扫描 + LLM 分析（并发）
    logger.info("步骤2/3: 扫描并分析本地仓库（并发）...")
    cfg = config.get("config", {})
    max_workers = cfg.get("max_workers", 4)
    analyses = []

    # 先串行扫描（磁盘 I/O，文件系统操作不宜并发）
    scan_results = {}
    for i, project in enumerate(downloaded, 1):
        local_path = project.get("local_path", "")
        if not local_path or not os.path.exists(local_path):
            logger.warning("跳过（本地路径不存在）: %s", project.get("name", ""))
            continue
        category_label = "最多星" if project.get("category") == "most_starred" else "最新"
        logger.info("[%s %s/%s] 扫描: %s", category_label, i, len(downloaded), project.get("name", ""))
        scan_results[project.get("full_name", "")] = (
            project,
            scan_local_repo(local_path, config),
        )

    # 再并发调用 LLM 分析
    items = list(scan_results.values())
    if len(items) <= 1:
        for project, scan_result in items:
            category_label = "最多星" if project.get("category") == "most_starred" else "最新"
            logger.info("[%s] 调用LLM分析...", category_label)
            analysis = _analyze_one(project, scan_result, project.get("category", "most_starred"), config)
            analyses.append({"project": project, "analysis": analysis})
            time.sleep(1)
    else:
        analyses_map = {}
        with ThreadPoolExecutor(max_workers=min(max_workers, len(items))) as pool:
            future_to_name = {}
            for project, scan_result in items:
                f = pool.submit(_analyze_one, project, scan_result, project.get("category", "most_starred"), config)
                future_to_name[f] = project.get("full_name", "")

            completed = 0
            for future in as_completed(future_to_name):
                fqn = future_to_name[future]
                completed += 1
                try:
                    analysis = future.result()
                    analyses_map[fqn] = analysis
                    logger.info("[%s/%s] 分析完成", completed, len(items))
                except Exception as e:
                    logger.error("[%s/%s] 分析异常: %s: %s", completed, len(items), type(e).__name__, e)
                    analyses_map[fqn] = f"分析失败: {type(e).__name__}"

        for project, scan_result in items:
            fqn = project.get("full_name", "")
            analyses.append({"project": project, "analysis": analyses_map.get(fqn, "分析失败")})

    # 步骤3：生成报告
    logger.info("步骤3/3: 生成分析报告...")
    filename = f"{timestamp}_project_analysis.md"
    markdown_content = generate_analysis_markdown(analyses, timestamp)

    output_dir = os.path.normpath(os.path.join(base_dir, "..", "..", "..", "analysis", timestamp))
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, filename)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(markdown_content)

    logger.info("分析报告已生成: analysis/%s/%s", timestamp, filename)
    return output_path, analyses


if __name__ == "__main__":
    import sys as _sys
    import glob as _glob
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".env"))

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-5s] %(name)s: %(message)s")

    base_dir = os.path.dirname(os.path.abspath(__file__))
    output_dir = os.path.join(base_dir, "..", "..", "..", "output")

    if not os.path.exists(output_dir):
        logger.error("output目录不存在，请先运行抓取和翻译流程")
        _sys.exit(1)

    db_path = os.path.join(output_dir, "project_database.json")
    if not os.path.exists(db_path):
        logger.error("数据库不存在，请先运行 main.py")
        _sys.exit(1)

    with open(db_path, "r", encoding="utf-8") as f:
        db = json.load(f)

    candidates = [p for p in db.get("most_starred", []) + db.get("newest", []) if not p.get("analyzed")]
    if not candidates:
        logger.info("所有项目均已分析完毕")
        _sys.exit(0)

    test_projects = candidates[:2]
    logger.info("测试分析 %s 个项目", len(test_projects))

    output_path, analyses = run(test_projects)
    logger.info("分析报告保存到: %s", output_path)

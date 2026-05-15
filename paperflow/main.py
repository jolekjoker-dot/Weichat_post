"""AI Agent GitHub 项目抓取系统 — 主入口。

用法:
    python -m paperflow.main                      # 完整流程
    python -m paperflow.main --reuse              # 复用上次分析报告
    python -m paperflow.main --resume             # 从断点继续
    python -m paperflow.main --check              # 前置检查
    python -m paperflow.main --status             # 查看上次运行状态
    python -m paperflow.main --graph              # 打印 DAG 流程图
    python -m paperflow.main --dry-run            # 预览执行计划（不真正执行）
    python -m paperflow.main --retry-step STEP    # 重试单个失败步骤
"""

import sys
import os
import json
import glob
import datetime
import logging
from logging.handlers import RotatingFileHandler
import argparse

from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from paperflow.agents.github_scraper.agent import run as run_scraper
from paperflow.agents.translator.agent import run as run_translator
from paperflow.agents.analyzer.agent import run as run_analyzer
from paperflow.agents.wechat_rewriter.agent import run as run_rewriter
from paperflow.agents.cover_generator.agent import run as run_cover_generator
from paperflow.agents.cover_generator.agent import find_existing_covers
from paperflow.agents.cover_generator.agent import check_images_status
from paperflow.agents.wechat_publisher.agent import run as run_publisher

from paperflow.state import WorkflowState
from paperflow.engine import WorkflowEngine
from paperflow.preflight import check as preflight_check, print_report as print_preflight


PAPERFLOW_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(PAPERFLOW_DIR)
DB_PATH = os.path.normpath(os.path.join(PROJECT_ROOT, "output", "project_database.json"))
LOG_PATH = os.path.normpath(os.path.join(PROJECT_ROOT, "output", "pipeline.log"))
STATE_PATH = os.path.normpath(os.path.join(PROJECT_ROOT, "output", "workflow_state.json"))
PIPELINE_PATH = os.path.normpath(os.path.join(PROJECT_ROOT, "pipeline.yaml"))


# ============================================================
# 日志
# ============================================================

def _setup_logging():
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)-5s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            RotatingFileHandler(LOG_PATH, encoding="utf-8", maxBytes=10*1024*1024, backupCount=3),
            logging.StreamHandler(),
        ],
    )


def _get_logger(name):
    return logging.getLogger(name)


# ============================================================
# 工具函数
# ============================================================

def load_agent_config(agent_name):
    config_path = os.path.join(PAPERFLOW_DIR, "agents", agent_name, "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def format_date(date_str):
    if not date_str:
        return "未知时间"
    try:
        dt = datetime.datetime.strptime(date_str, "%Y-%m-%dT%H:%M:%SZ")
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except:
        return date_str


def load_database():
    if os.path.exists(DB_PATH):
        with open(DB_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"most_starred": [], "newest": [], "metadata": {"created": None, "last_updated": None}}


def save_database(db):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db.setdefault("metadata", {})["last_updated"] = datetime.datetime.now().strftime("%Y-%m-%d")
    if not db["metadata"].get("created"):
        db["metadata"]["created"] = db["metadata"]["last_updated"]
    with open(DB_PATH, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)


def merge_projects(existing_list, new_list, category):
    existing_map = {p["full_name"]: p for p in existing_list}

    for rank, project in enumerate(new_list, 1):
        fqn = project["full_name"]
        project["category"] = category
        project["rank"] = rank
        if fqn in existing_map:
            old = existing_map[fqn]
            old["rank"] = rank
            old["stars"] = project.get("stars", old.get("stars", 0))
            old["forks"] = project.get("forks", old.get("forks", 0))
            old["updated_at"] = project.get("updated_at", old.get("updated_at", ""))
            if "analyzed" not in old:
                old["analyzed"] = False
                old["analyzed_date"] = None
            if "downloaded" not in old:
                old["downloaded"] = False
        else:
            project["analyzed"] = False
            project["analyzed_date"] = None
            project["downloaded"] = False
            existing_map[fqn] = project

    merged = sorted(existing_map.values(), key=lambda x: x.get("rank", 999))
    return merged


def select_today_projects(db, count_per_category=2):
    log = _get_logger("select")
    result = []
    for category in ["most_starred", "newest"]:
        projects = db.get(category, [])
        candidates = [p for p in projects if not p.get("analyzed", False)]
        selected = candidates[:count_per_category]
        for p in selected:
            log.info("  %s 待分析: %s (rank #%s)", category, p["name"], p.get("rank", "?"))
        result.extend(selected)
    return result


def update_analyzed_status(db, analyzed_projects, today):
    for ap in analyzed_projects:
        project = ap["project"]
        fqn = project["full_name"]
        category = project.get("category", "most_starred")
        for p in db.get(category, []):
            if p["full_name"] == fqn:
                p["analyzed"] = True
                p["analyzed_date"] = today
                break


def find_latest_analysis_file():
    analysis_dir = os.path.normpath(os.path.join(PROJECT_ROOT, "analysis"))
    if not os.path.isdir(analysis_dir):
        return None
    md_files = glob.glob(os.path.join(analysis_dir, "**", "*.md"), recursive=True)
    if not md_files:
        return None
    return max(md_files, key=os.path.getmtime)


def generate_enhanced_markdown(db, timestamp):
    filename = f"{timestamp}_ai_agent_projects.md"
    now_display = datetime.datetime.strptime(timestamp, "%Y-%m-%d").strftime("%Y年%m月%d日")

    keyword = db.get("metadata", {}).get("keyword", "AI agent")
    most_starred = db.get("most_starred", [])
    newest = db.get("newest", [])

    analyzed_starred = [p for p in most_starred if p.get("analyzed")]
    analyzed_newest = [p for p in newest if p.get("analyzed")]

    md = []
    md.append("# AI Agent GitHub 项目抓取报告")
    md.append("")
    md.append("---")
    md.append("")
    md.append("## 报告信息")
    md.append("")
    md.append(f"- **抓取时间**: {now_display}")
    md.append(f"- **搜索关键词**: `{keyword}`")
    md.append(f"- **最多星项目总数**: {len(most_starred)} (已分析: {len(analyzed_starred)})")
    md.append(f"- **最新项目总数**: {len(newest)} (已分析: {len(analyzed_newest)})")
    md.append("")
    md.append("---")
    md.append("")

    md.append("## 一、最多星的 AI Agent 项目（按星标数排序）")
    md.append("")
    for i, project in enumerate(most_starred, 1):
        status = "✅" if project.get("analyzed") else ""
        md.append(f"### {i}. [{project.get('name', '')}]({project.get('url', '')}) {status}")
        md.append("")
        md.append(f"**仓库全名**: `{project.get('full_name', '')}`")
        md.append("")
        md.append("**项目描述**:")
        md.append("")
        md.append(f"> {project.get('description', '暂无描述')}")
        desc_cn = project.get("description_cn", "")
        if desc_cn and desc_cn != project.get("description", ""):
            md.append(">")
            md.append(f"> {desc_cn}")
        md.append("")
        md.append(f"| 指标 | 值 |")
        md.append(f"|------|-----|")
        md.append(f"| ⭐ 星标数 | {project.get('stars', 0):,} |")
        md.append(f"| 🍴 Fork数 | {project.get('forks', 0):,} |")
        md.append(f"| 💻 主要语言 | {project.get('language', '未知')} |")
        md.append(f"| 📜 开源协议 | {project.get('license', '未指定')} |")
        md.append(f"| 📅 创建时间 | {format_date(project.get('created_at', ''))} |")
        md.append(f"| 🔄 更新时间 | {format_date(project.get('updated_at', ''))} |")
        md.append("")
        topics = project.get("topics", [])
        if topics:
            md.append(f"**标签**: {' '.join(['`' + t + '`' for t in topics])}")
            md.append("")
        md.append("---")
        md.append("")

    md.append("## 二、最新的 AI Agent 项目（按创建时间排序）")
    md.append("")

    for i, project in enumerate(newest, 1):
        status = "✅" if project.get("analyzed") else ""
        md.append(f"### {i}. [{project.get('name', '')}]({project.get('url', '')}) {status}")
        md.append("")
        md.append(f"**仓库全名**: `{project.get('full_name', '')}`")
        md.append("")
        md.append("**项目描述**:")
        md.append("")
        md.append(f"> {project.get('description', '暂无描述')}")
        desc_cn = project.get("description_cn", "")
        if desc_cn and desc_cn != project.get("description", ""):
            md.append(">")
            md.append(f"> {desc_cn}")
        md.append("")
        md.append(f"| 指标 | 值 |")
        md.append(f"|------|-----|")
        md.append(f"| ⭐ 星标数 | {project.get('stars', 0):,} |")
        md.append(f"| 🍴 Fork数 | {project.get('forks', 0):,} |")
        md.append(f"| 💻 主要语言 | {project.get('language', '未知')} |")
        md.append(f"| 📜 开源协议 | {project.get('license', '未指定')} |")
        md.append(f"| 📅 创建时间 | {format_date(project.get('created_at', ''))} |")
        md.append(f"| 🔄 更新时间 | {format_date(project.get('updated_at', ''))} |")
        md.append("")
        topics = project.get("topics", [])
        if topics:
            md.append(f"**标签**: {' '.join(['`' + t + '`' for t in topics])}")
            md.append("")
        md.append("---")
        md.append("")

    md.append("## 三、统计概览")
    md.append("")
    md.append("### 最多星项目 TOP 5")
    md.append("")
    md.append("| 排名 | 项目名称 | 星标数 | 主要语言 | 状态 |")
    md.append("|------|----------|--------|----------|------|")
    for i, project in enumerate(most_starred[:5], 1):
        status = "✅已分析" if project.get("analyzed") else "⏳待分析"
        md.append(f"| {i} | [{project.get('name', '')}]({project.get('url', '')}) | {project.get('stars', 0):,} | {project.get('language', '未知')} | {status} |")
    md.append("")
    md.append("### 最新项目 TOP 5")
    md.append("")
    md.append("| 排名 | 项目名称 | 创建时间 | 主要语言 | 状态 |")
    md.append("|------|----------|----------|----------|------|")
    for i, project in enumerate(newest[:5], 1):
        status = "✅已分析" if project.get("analyzed") else "⏳待分析"
        md.append(f"| {i} | [{project.get('name', '')}]({project.get('url', '')}) | {format_date(project.get('created_at', ''))} | {project.get('language', '未知')} | {status} |")
    md.append("")
    md.append("---")
    md.append("")
    md.append("*报告由 AI Agent GitHub 项目抓取系统自动生成*")

    return filename, "\n".join(md)


# ============================================================
# Step Handler
# ============================================================

def _step_scrape(state: WorkflowState) -> WorkflowState:
    log = _get_logger("step.scrape")
    config = load_agent_config("github_scraper")
    scraped_data = run_scraper(config)

    db = load_database()
    db.setdefault("metadata", {})["keyword"] = scraped_data.get("keyword", "AI agent")
    db["most_starred"] = merge_projects(db.get("most_starred", []), scraped_data.get("most_starred", []), "most_starred")
    db["newest"] = merge_projects(db.get("newest", []), scraped_data.get("newest", []), "newest")
    save_database(db)
    log.info("数据库已更新: 最多星 %s 个, 最新 %s 个", len(db["most_starred"]), len(db["newest"]))

    state.metadata["db"] = db
    state.metadata["scraped_data"] = scraped_data
    return state


def _step_report(state: WorkflowState) -> WorkflowState:
    log = _get_logger("step.report")
    db = state.metadata.get("db") or load_database()
    filename, markdown_content = generate_enhanced_markdown(db, state.timestamp)

    output_dir = os.path.join(PROJECT_ROOT, "output", state.timestamp)
    os.makedirs(output_dir, exist_ok=True)
    output_path = os.path.join(output_dir, filename)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(markdown_content)
    log.info("报告已生成: output/%s/%s", state.timestamp, filename)

    state.metadata["report_path"] = output_path
    state.metadata["report_filename"] = filename
    return state


def _step_select(state: WorkflowState) -> WorkflowState:
    log = _get_logger("step.select")
    db = state.metadata.get("db") or load_database()
    today_projects = select_today_projects(db, count_per_category=2)

    if not today_projects:
        log.info("所有项目均已分析完毕，无需处理！")
        state.metadata["all_done"] = True
        state.metadata["today_projects"] = []
        return state

    log.info("本次分析 %s 个项目", len(today_projects))
    state.metadata["today_projects"] = today_projects
    state.metadata["all_done"] = False
    return state


def _step_translate(state: WorkflowState) -> WorkflowState:
    if state.metadata.get("all_done"):
        return state
    config = load_agent_config("translator")
    today_projects = state.metadata["today_projects"]
    translated = run_translator(today_projects, config)

    # 回写 description_cn 到数据库
    db = state.metadata.get("db") or load_database()
    for tp in translated:
        fqn = tp.get("full_name", "")
        desc_cn = tp.get("description_cn", "")
        if not desc_cn:
            continue
        for cat in ("most_starred", "newest"):
            for p in db.get(cat, []):
                if p.get("full_name") == fqn and not p.get("description_cn"):
                    p["description_cn"] = desc_cn
    save_database(db)

    state.metadata["translated_projects"] = translated
    return state


def _step_analyze(state: WorkflowState) -> WorkflowState:
    if state.metadata.get("all_done"):
        return state
    config = load_agent_config("analyzer")
    translated_projects = state.metadata["translated_projects"]
    analysis_path, analyses = run_analyzer(translated_projects, config, state.timestamp)

    db = state.metadata.get("db") or load_database()
    update_analyzed_status(db, analyses, state.timestamp)
    save_database(db)

    state.metadata["analysis_path"] = analysis_path
    state.metadata["analyses"] = analyses
    return state


def _step_rewrite(state: WorkflowState) -> WorkflowState:
    if state.metadata.get("all_done"):
        return state
    config = load_agent_config("wechat_rewriter")
    analysis_path = state.metadata["analysis_path"]
    md_paths, html_paths = run_rewriter(analysis_path, config, state.timestamp)
    state.metadata["article_md_paths"] = md_paths
    state.metadata["article_html_paths"] = html_paths
    return state


def _step_cover(state: WorkflowState) -> WorkflowState:
    if state.metadata.get("all_done"):
        return state
    analysis_path = state.metadata["analysis_path"]
    cover_paths = run_cover_generator(analysis_path, state.timestamp)
    state.metadata["cover_paths"] = cover_paths
    return state


def _step_publish(state: WorkflowState) -> WorkflowState:
    """浏览器半自动发布到微信草稿箱（逐篇发布）"""
    log = _get_logger("step.publish")
    if state.metadata.get("all_done"):
        return state
    md_paths = state.metadata.get("article_md_paths", [])
    cover_paths = state.metadata.get("cover_paths", [])
    if not md_paths:
        log.warning("无推文可发布，跳过")
        return state

    for md_path in md_paths:
        # 推断分类
        fname = os.path.basename(md_path).lower()
        if "most_starred" in fname or "starred" in fname:
            category = "最多星"
        else:
            category = "最新"

        # 找对应的 HTML
        html_path = md_path.replace(".md", ".html")
        if not os.path.exists(html_path):
            continue

        # 找对应封面
        if category == "最多星":
            cover_matches = [cp for cp in cover_paths if cp[1] and "starred" in cp[1]]
        else:
            cover_matches = [cp for cp in cover_paths if cp[1] and "newest" in cp[1]]
        cover_path = cover_matches[0][1] if cover_matches else None

        log.info("发布 %s: %s", category, os.path.basename(html_path))
        success = run_publisher(
            article_html_path=html_path,
            cover_png_path=cover_path,
            category=category,
        )
        if success:
            log.info("%s 发布流程完成", category)
        else:
            log.warning("%s 发布流程未完成", category)

    return state


_FULL_HANDLERS = {
    "scrape": _step_scrape,
    "report": _step_report,
    "select": _step_select,
    "translate": _step_translate,
    "analyze": _step_analyze,
    "rewrite": _step_rewrite,
    "cover": _step_cover,
    "publish": _step_publish,
}

# ============================================================
# 输出日志
# ============================================================

def _log_full_result(log, state: WorkflowState):
    db = state.metadata.get("db") or load_database()
    report_filename = state.metadata.get("report_filename", "")
    analysis_path = state.metadata.get("analysis_path", "")
    md_paths = state.metadata.get("article_md_paths", [])
    html_paths = state.metadata.get("article_html_paths", [])
    cover_paths = state.metadata.get("cover_paths", [])

    log.info("=" * 60)
    log.info("全部任务完成!")
    if report_filename:
        log.info("  项目报告: output/%s/%s", state.timestamp, report_filename)
    if analysis_path:
        log.info("  深度分析: analysis/%s/%s", state.timestamp, os.path.basename(analysis_path))
    log.info("  数据库:   output/project_database.json")
    log.info("  已分析项目: %s/%s (最多星)",
             len([p for p in db.get("most_starred", []) if p.get("analyzed")]),
             len(db.get("most_starred", [])))
    log.info("             %s/%s (最新)",
             len([p for p in db.get("newest", []) if p.get("analyzed")]),
             len(db.get("newest", [])))
    for md_p, html_p in zip(md_paths, html_paths):
        log.info("  推文Markdown: articles/%s/%s", state.timestamp, os.path.basename(md_p))
        log.info("  推文HTML:     articles/%s/%s", state.timestamp, os.path.basename(html_p))
    for _html_path, png_path in cover_paths:
        _log_image_path(log, png_path)
    log.info("=" * 60)


def _log_reuse_result(log, state: WorkflowState):
    analysis_path = state.metadata.get("analysis_path", "")
    md_paths = state.metadata.get("article_md_paths", [])
    html_paths = state.metadata.get("article_html_paths", [])
    cover_paths = state.metadata.get("cover_paths", [])

    log.info("=" * 60)
    log.info("复用模式任务完成!")
    if analysis_path:
        log.info("  深度分析: analysis/%s/%s", state.timestamp, os.path.basename(analysis_path))
    for md_p, html_p in zip(md_paths, html_paths):
        log.info("  推文Markdown: articles/%s/%s", state.timestamp, os.path.basename(md_p))
        log.info("  推文HTML:     articles/%s/%s", state.timestamp, os.path.basename(html_p))
    for _html_path, png_path in cover_paths:
        _log_image_path(log, png_path)
    log.info("=" * 60)


def _log_image_path(log, png_path):
    rel_path = os.path.relpath(png_path, os.path.join(PROJECT_ROOT, "covers"))
    basename = os.path.basename(png_path)
    if basename.startswith("cover_"):
        log.info("  封面图:       covers/%s", rel_path)
    elif basename.startswith("highlights_"):
        log.info("  亮点图:       covers/%s", rel_path)
    elif basename.startswith("techstack_"):
        log.info("  技术栈图:     covers/%s", rel_path)
    elif basename.startswith("comparison"):
        log.info("  对比图:       covers/%s", rel_path)
    else:
        log.info("  图片:         covers/%s", rel_path)


# ============================================================
# 复用模式
# ============================================================

def run_reuse_mode(state: WorkflowState) -> WorkflowState:
    log = _get_logger("main")

    rewriter_config = load_agent_config("wechat_rewriter")
    log.info("WeChat Rewriter Agent: %s", rewriter_config.get("agent_name", ""))

    analysis_path = find_latest_analysis_file()
    if not analysis_path:
        log.error("未找到任何分析报告，请先运行一次正常模式！")
        state.add_error("find_analysis", "未找到分析报告")
        return state
    log.info("复用分析报告: analysis/%s", os.path.basename(analysis_path))

    covers_exist, content_exist = check_images_status(analysis_path, state.timestamp)
    if covers_exist and content_exist:
        log.info("封面图和内容图均已存在，跳过生成")
        cover_paths = find_existing_covers(state.timestamp)
    else:
        if not covers_exist:
            log.info("封面图缺失，开始生成...")
        if not content_exist:
            log.info("内容图缺失，开始生成...")
        cover_paths = run_cover_generator(analysis_path, state.timestamp)

    md_paths, html_paths = run_rewriter(analysis_path, rewriter_config, state.timestamp)

    state.metadata["analysis_path"] = analysis_path
    state.metadata["article_md_paths"] = md_paths
    state.metadata["article_html_paths"] = html_paths
    state.metadata["cover_paths"] = cover_paths
    return state


# ============================================================
# 新 CLI 命令处理
# ============================================================

def _cmd_check():
    """python main.py --check"""
    report = preflight_check()
    print_preflight(report)
    return 0 if report.all_ok else 1


def _cmd_graph():
    """python main.py --graph"""
    engine = WorkflowEngine(PIPELINE_PATH)
    print("\n  Pipeline: " + engine.pipeline_name)
    print("  " + "-" * 30)
    print(engine.get_graph())
    print()


def _cmd_status():
    """python main.py --status"""
    saved = WorkflowState.load(STATE_PATH)

    if not saved:
        print("  尚未有过运行记录。")
        print(f"  状态文件: {STATE_PATH}")
        return

    print()
    print(f"  运行ID:     {saved.run_id}")
    print(f"  日期:       {saved.timestamp}")
    print(f"  模式:       {saved.mode}")
    print(f"  开始于:     {saved.started_at[:19]}")
    print(f"  已完成步骤: {len(saved.completed_steps)}")
    print()

    if saved.step_results:
        print("  " + "-" * 45)
        print(f"  {'步骤':12s} {'状态':8s} {'耗时':>10s}")
        print("  " + "-" * 45)
        for sid, sr in saved.step_results.items():
            icon = "[OK]" if sr.status == "success" else "[FAIL]"
            if sr.started_at and sr.finished_at:
                try:
                    start = datetime.datetime.fromisoformat(sr.started_at)
                    end = datetime.datetime.fromisoformat(sr.finished_at)
                    elapsed = f"{(end - start).total_seconds():.1f}s"
                except:
                    elapsed = "-"
            else:
                elapsed = "-"
            print(f"  {sid:12s} {icon:8s} {elapsed:>10s}")
        print("  " + "-" * 45)

    if saved.errors:
        print()
        print(f"  {len(saved.errors)} 个错误:")
        for e in saved.errors:
            print(f"    [{e['step_id']}] {e['message']}")
        print()


def _cmd_dry_run():
    """python main.py --dry-run"""
    engine = WorkflowEngine(PIPELINE_PATH)
    layers = engine._group_into_layers(engine.steps)
    saved = WorkflowState.load(STATE_PATH)

    print()
    print(f"  Pipeline: {engine.pipeline_name} ({len(engine.steps)} 个步骤, {len(layers)} 层)")
    print("  " + "-" * 50)
    for i, layer in enumerate(layers):
        for step in layer:
            sid = step["id"]
            desc = step.get("description", "")
            done = saved and saved.is_step_done(sid)
            marker = " [已完成]" if done else " [待执行]"
            timeout = f" (timeout={step['timeout']}s)" if step.get("timeout") else ""
            print(f"  Layer {i + 1}: {sid:12s} {desc}{timeout}{marker}")
    print()


def _notify_on_failure(state, log):
    """失败通知：如果有关键步骤失败，写入醒目文件和日志"""
    failed = [sid for sid, sr in state.step_results.items() if sr.status == "failed"]
    notify_path = os.path.join(PROJECT_ROOT, "output", "PIPELINE_FAILED.txt")

    if failed:
        lines = [
            "=" * 50,
            "PIPELINE 运行失败！",
            f"运行ID: {state.run_id}",
            f"日期: {state.timestamp}",
            f"失败步骤: {', '.join(failed)}",
        ]
        for fid in failed:
            sr = state.step_results.get(fid)
            if sr and sr.error:
                lines.append(f"  {fid}: {sr.error}")
        lines.append("=" * 50)

        for line in lines:
            log.error(line)

        with open(notify_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    else:
        # 成功后清除旧失败标记
        if os.path.exists(notify_path):
            os.remove(notify_path)


def _reset_analyzed():
    """重置所有项目的分析状态"""
    db = load_database()
    count = 0
    for cat in ("most_starred", "newest"):
        for p in db.get(cat, []):
            if p.get("analyzed"):
                p["analyzed"] = False
                p.pop("analyzed_date", None)
                count += 1
    save_database(db)
    return count


def _cmd_retry_step(step_id: str):
    """python main.py --retry-step <step_id>"""
    log = _get_logger("main")
    saved = WorkflowState.load(STATE_PATH)

    if not saved:
        log.error("未找到状态文件，无法重试。请先运行一次 main.py")
        return 1

    if not saved.step_results.get(step_id):
        log.error("步骤 '%s' 不存在于上次运行中", step_id)
        log.info("可用步骤: %s", ", ".join(saved.step_results.keys()))
        return 1

    sr = saved.step_results[step_id]
    if sr.status == "success":
        log.info("步骤 '%s' 上次已成功，无需重试。", step_id)
        return 0

    if sr.status != "failed":
        log.error("步骤 '%s' 状态为 '%s'，不是 'failed'，无法重试", step_id, sr.status)
        return 1

    log.info("重试步骤: %s (上次错误: %s)", step_id, sr.error or "未知")

    # 移除失败标记，让引擎重新执行
    saved.step_results.pop(step_id, None)
    saved.errors = [e for e in saved.errors if e.get("step_id") != step_id]

    # 重新写入状态文件
    saved.save(STATE_PATH)

    # 运行 pipeline
    engine = WorkflowEngine(PIPELINE_PATH)
    saved.timestamp = datetime.datetime.now().strftime("%Y-%m-%d")
    saved = engine.run(_FULL_HANDLERS, saved)
    saved.save(STATE_PATH)

    log.info("重试完成。步骤 '%s' 状态: %s",
             step_id,
             "success" if saved.is_step_done(step_id) else "failed")
    return 0


# ============================================================
# 主入口
# ============================================================

def main():
    _setup_logging()
    log = _get_logger("main")

    parser = argparse.ArgumentParser(
        description="AI Agent GitHub 项目抓取系统",
        epilog="示例: python main.py | python main.py --resume | python main.py --check",
    )
    parser.add_argument("--reuse", action="store_true",
                        help="复用上次分析报告，跳过抓取→分析步骤")
    parser.add_argument("--resume", action="store_true",
                        help="从上次中断的步骤继续执行")
    parser.add_argument("--check", action="store_true",
                        help="运行前置检查（API Key、目录、依赖等）")
    parser.add_argument("--status", action="store_true",
                        help="查看上次运行状态")
    parser.add_argument("--graph", action="store_true",
                        help="打印 DAG 流程图")
    parser.add_argument("--dry-run", action="store_true",
                        help="预览执行计划（不真正执行）")
    parser.add_argument("--retry-step", metavar="STEP", type=str, default=None,
                        help="重试单个失败步骤（如: --retry-step analyze）")
    parser.add_argument("--fresh", action="store_true",
                        help="重置所有项目为未分析，从第一个项目重新开始")
    args = parser.parse_args()

    # --- 纯查询命令（不需要执行 pipeline） ---
    if args.check:
        return _cmd_check()

    if args.graph:
        _cmd_graph()
        return 0

    if args.status:
        _cmd_status()
        return 0

    if args.dry_run:
        _cmd_dry_run()
        return 0

    if args.retry_step:
        return _cmd_retry_step(args.retry_step)

    # --- 执行命令 ---
    run_timestamp = datetime.datetime.now().strftime("%Y-%m-%d")

    log.info("=" * 60)
    log.info("AI Agent GitHub 项目抓取系统 (日期: %s)", run_timestamp)

    # 全新开始：重置所有分析状态
    if args.fresh:
        count = _reset_analyzed()
        log.info("已重置 %s 个项目为未分析，将从第一个项目开始", count)

    # 复用模式
    if args.reuse:
        log.info("模式: 复用上次项目")
        state = WorkflowState(timestamp=run_timestamp, mode="reuse")
        state = run_reuse_mode(state)
        _log_reuse_result(log, state)
        state.save(STATE_PATH)
        return 0

    # 断点续跑
    if args.resume:
        saved = WorkflowState.load(STATE_PATH)
        if saved:
            log.info("模式: 断点续跑 (上次运行ID: %s)", saved.run_id)
            state = saved
            state.timestamp = run_timestamp
        else:
            log.warning("未找到断点文件，回退到正常模式")
            state = WorkflowState(timestamp=run_timestamp, mode="full")
    else:
        log.info("模式: 分析新项目")
        state = WorkflowState(timestamp=run_timestamp, mode="full")

    # 运行前置检查（非阻塞：仅告警，不阻止运行）
    report = preflight_check()
    if not report.all_ok:
        log.warning("前置检查发现 %s 个问题，继续执行...", len(report.failures))
        for r in report.failures:
            log.warning("  - %s: %s", r.name, r.detail)

    engine = WorkflowEngine(PIPELINE_PATH)
    state = engine.run(_FULL_HANDLERS, state)
    state.save(STATE_PATH)

    # 失败通知
    _notify_on_failure(state, log)

    _log_full_result(log, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())

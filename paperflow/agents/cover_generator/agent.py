import os
import re
import json
import datetime
import logging


logger = logging.getLogger("cover_generator")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.normpath(os.path.join(BASE_DIR, "..", "..", ".."))


def load_config(config_path=None):
    if config_path is None:
        config_path = os.path.join(BASE_DIR, "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def parse_projects_from_analysis(md_path):
    with open(md_path, "r", encoding="utf-8") as f:
        content = f.read()

    starred = []
    newest = []

    for match in re.finditer(r"###\s+\d+\.\s+(.+?)（(最多星|最新)\s+TOP\s+\d+）", content):
        name = match.group(1).strip()
        category = match.group(2)
        if category == "最多星":
            starred.append(name)
        else:
            newest.append(name)

    return starred, newest


def parse_project_sections(md_path):
    """解析分析报告，提取每个项目的结构化数据"""
    with open(md_path, "r", encoding="utf-8") as f:
        content = f.read()

    section_pattern = re.compile(
        r"###\s+(\d+)\.\s+([^\n（]+)（(最多星|最新)\s+TOP\s+(\d+)）\s*\n(.*?)(?=\n###\s+\d+\.\s+[^\n（]+（|\n\*报告由|$)",
        re.DOTALL,
    )

    projects = []
    for m in section_pattern.finditer(content):
        section_num = m.group(1)
        name = m.group(2).strip()
        category = m.group(3)
        top_rank = m.group(4)
        body = m.group(5)

        link_match = re.search(r"\*\*仓库链接\*\*:\s*\[(.+?)\]\((.+?)\)", body)
        full_name = link_match.group(1) if link_match else name
        url = link_match.group(2) if link_match else ""

        desc_match = re.search(r"\*\*项目描述\*\*:\s*(.+?)(?:\n\n|\n\*\*|\n\*\*英文)", body, re.DOTALL)
        description = desc_match.group(1).strip() if desc_match else ""

        type_match = re.search(r"\*\*项目类型[：:]\*?\*?\s*(.+?)(?:\n|$)", body)
        if not type_match:
            type_match = re.search(r"\*\*项目类型[^*]*\*\*\s*(.+?)(?:\n|$)", body)
        project_type = type_match.group(1).strip() if type_match else ""

        tech_stack = []
        tech_match = re.search(r"\*\*技术栈\*\*[：:]?\s*\n((?:[-•]\s+.+\n?)+)", body)
        if tech_match:
            for line in tech_match.group(1).strip().split("\n"):
                line = re.sub(r"^[-•*]\s+\*\*([^*]+)\*\*[：:]?\s*", r"\1: ", line.strip())
                line = re.sub(r"^[-•*]\s+", "", line)
                if line:
                    tech_stack.append(line.strip("- •*").strip())

        highlights = []
        hl_patterns = [
            r"\*\*核心创新点\*\*[：:]?\s*\n((?:\d+\.\s+.+\n?)+)",
            r"\*\*创新点与实用价值分析[：:]?\*\*\s*\n((?:\d+\.\s+.+\n?)+)",
            r"\*\*创新点[：:]?\*\*\s*\n((?:[-•]\s+.+\n?)+)",
            r"\*\*创新点[^*]*\*\*\s*\n((?:\d+\.\s+.+\n?)+)",
            r"\*\*创新点[^*]*\*\*\s*\n+\*\*[^*]*设计思想[^*]*\*\*[：:]?\s*\n((?:\d+\.\s+.+\n?)+)",
            r"\*\*核心设计思想[：:]?\*\*\s*\n((?:\d+\.\s+.+\n?)+)",
            r"\*\*核心设计思想\*\*[：:]?\s*\n((?:\d+\.\s+.+\n?)+)",
        ]
        for pat in hl_patterns:
            hl_match = re.search(pat, body)
            if hl_match:
                break
        if hl_match:
            for line in hl_match.group(1).strip().split("\n"):
                line = re.sub(r"^\d+\.\s+", "", line.strip())
                line = re.sub(r"^[-•*]\s+", "", line)
                line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
                if line and len(line) > 5:
                    highlights.append(line.strip())

        design_ideas = []
        di_patterns = [
            r"\*\*核心设计思想\*\*[：:]?\s*\n((?:###.+?\n.*?(?=###|\Z))+)",
            r"\*\*核心设计思想[：:]?\*\*\s*\n((?:###.+?\n.*?(?=###|\Z))+)",
        ]
        for pat in di_patterns:
            di_match = re.search(pat, body, re.DOTALL)
            if di_match:
                break
        if di_match:
            sub_headers = re.findall(r"###\s+\d+\.\d+\s+(.+?)(?:\n|$)", di_match.group(1))
            design_ideas = [h.strip() for h in sub_headers if h.strip()]
        if not design_ideas:
            cv_match = re.search(r"\*\*核心价值[：:]\*?\*?\s*(.+?)(?:\n\n|\n\*\*)", body, re.DOTALL)
            if cv_match:
                design_ideas.append(cv_match.group(1).strip()[:80])

        projects.append({
            "section_num": section_num,
            "name": name,
            "full_name": full_name,
            "url": url,
            "description": description[:120],
            "category": category,
            "top_rank": top_rank,
            "project_type": project_type,
            "tech_stack": tech_stack[:8],
            "highlights": highlights[:5],
            "design_ideas": design_ideas[:4],
        })

    return projects


def generate_highlights_html(project, config):
    """生成核心亮点卡片HTML"""
    cfg = config.get("config", {})
    bg_color = cfg.get("content_bg_color", "#FFFFFF")
    text_color = cfg.get("content_text_color", "#1a1a2e")
    accent = cfg.get("content_accent_color", "#4361ee")
    accent_light = cfg.get("content_accent_light", "#eef1ff")
    width = cfg.get("content_width", 800)
    font_family = (
        "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', "
        "'Hiragino Sans GB', 'Microsoft YaHei', sans-serif"
    )

    name = project.get("name", "")
    category_label = "最受关注" if project.get("category") == "最多星" else "最新发布"
    project_type = project.get("project_type", "")
    highlights = project.get("highlights", [])

    hl_items = ""
    for i, hl in enumerate(highlights[:5], 1):
        hl_items += f"""
        <div class="hl-item">
            <div class="hl-num">{i}</div>
            <div class="hl-text">{hl}</div>
        </div>"""

    type_badge = f'<span class="type-badge">{project_type}</span>' if project_type else ""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    display: flex; justify-content: center; align-items: center;
    min-height: 100vh; background: {bg_color};
    font-family: {font_family};
}}
.card {{
    width: {width}px; background: {bg_color};
    border-radius: 20px; padding: 48px 52px;
    box-shadow: 0 4px 24px rgba(0,0,0,0.06);
}}
.header {{
    display: flex; align-items: center; gap: 14px;
    margin-bottom: 8px;
}}
.category-tag {{
    display: inline-block; padding: 4px 14px;
    background: {accent}; color: #fff;
    border-radius: 20px; font-size: 13px; font-weight: 600;
    letter-spacing: 1px;
}}
.project-name {{
    font-size: 28px; font-weight: 800; color: {text_color};
    margin-bottom: 6px;
}}
.meta {{
    font-size: 14px; color: #888; margin-bottom: 28px;
    display: flex; gap: 12px; align-items: center;
}}
.section-title {{
    font-size: 18px; font-weight: 700; color: {accent};
    margin-bottom: 20px; display: flex; align-items: center; gap: 8px;
}}
.section-title::before {{
    content: ''; display: inline-block; width: 4px; height: 20px;
    background: {accent}; border-radius: 2px;
}}
.hl-item {{
    display: flex; align-items: flex-start; gap: 16px;
    margin-bottom: 16px; padding: 14px 18px;
    background: {accent_light}; border-radius: 12px;
}}
.hl-num {{
    flex-shrink: 0; width: 28px; height: 28px;
    background: {accent}; color: #fff;
    border-radius: 50%; display: flex;
    align-items: center; justify-content: center;
    font-size: 14px; font-weight: 700;
}}
.hl-text {{
    font-size: 15px; color: {text_color}; line-height: 1.6;
    padding-top: 2px;
}}
.type-badge {{
    display: inline-block; padding: 2px 10px;
    border: 1.5px solid {accent}; color: {accent};
    border-radius: 12px; font-size: 12px;
}}
</style>
</head>
<body>
<div class="card">
    <div class="header">
        <span class="category-tag">{category_label}</span>
        {type_badge}
    </div>
    <div class="project-name">{name}</div>
    <div class="meta">核心创新亮点</div>
    <div class="section-title">亮点解析</div>
    {hl_items}
</div>
</body>
</html>"""
    return html


def generate_tech_stack_html(project, config):
    """生成技术栈标签云HTML"""
    cfg = config.get("config", {})
    bg_color = cfg.get("content_bg_color", "#FFFFFF")
    text_color = cfg.get("content_text_color", "#1a1a2e")
    accent = cfg.get("content_accent_color", "#4361ee")
    width = cfg.get("content_width", 800)
    font_family = (
        "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', "
        "'Hiragino Sans GB', 'Microsoft YaHei', sans-serif"
    )

    name = project.get("name", "")
    category_label = "最受关注" if project.get("category") == "最多星" else "最新发布"
    tech_stack = project.get("tech_stack", [])
    design_ideas = project.get("design_ideas", [])

    tag_colors = [
        ("#4361ee", "#eef1ff"), ("#7209b7", "#f3e8ff"),
        ("#06d6a0", "#e6fff7"), ("#ef476f", "#ffe8ee"),
        ("#f77f00", "#fff3e6"), ("#2b9348", "#e8f8ed"),
        ("#e63946", "#ffecee"), ("#457b9d", "#eaf2f8"),
    ]

    tag_items = ""
    for i, tech in enumerate(tech_stack):
        fg, bg = tag_colors[i % len(tag_colors)]
        display = tech if len(tech) <= 40 else tech[:37] + "..."
        tag_items += f'<span class="tag" style="color:{fg};background:{bg}">{display}</span>\n'

    idea_items = ""
    for idea in design_ideas[:4]:
        idea_items += f'<div class="idea-item">{idea}</div>\n'

    ideas_section = ""
    if design_ideas:
        ideas_section = f"""
    <div class="section-title">设计理念</div>
    <div class="ideas">{idea_items}</div>"""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    display: flex; justify-content: center; align-items: center;
    min-height: 100vh; background: {bg_color};
    font-family: {font_family};
}}
.card {{
    width: {width}px; background: {bg_color};
    border-radius: 20px; padding: 48px 52px;
    box-shadow: 0 4px 24px rgba(0,0,0,0.06);
}}
.header {{
    display: flex; align-items: center; gap: 14px;
    margin-bottom: 8px;
}}
.category-tag {{
    display: inline-block; padding: 4px 14px;
    background: {accent}; color: #fff;
    border-radius: 20px; font-size: 13px; font-weight: 600;
}}
.project-name {{
    font-size: 28px; font-weight: 800; color: {text_color};
    margin-bottom: 28px;
}}
.section-title {{
    font-size: 18px; font-weight: 700; color: {accent};
    margin-bottom: 20px; display: flex; align-items: center; gap: 8px;
}}
.section-title::before {{
    content: ''; display: inline-block; width: 4px; height: 20px;
    background: {accent}; border-radius: 2px;
}}
.tags {{
    display: flex; flex-wrap: wrap; gap: 12px;
    margin-bottom: 32px;
}}
.tag {{
    padding: 8px 18px; border-radius: 24px;
    font-size: 14px; font-weight: 600; letter-spacing: 0.5px;
}}
.ideas {{
    display: flex; flex-direction: column; gap: 10px;
}}
.idea-item {{
    padding: 12px 18px; border-left: 3px solid {accent};
    font-size: 14px; color: {text_color}; line-height: 1.5;
    background: #f8f9fa; border-radius: 0 8px 8px 0;
}}
</style>
</head>
<body>
<div class="card">
    <div class="header"><span class="category-tag">{category_label}</span></div>
    <div class="project-name">{name}</div>
    <div class="section-title">技术栈</div>
    <div class="tags">{tag_items}</div>
    {ideas_section}
</div>
</body>
</html>"""
    return html


def generate_comparison_html(projects, config):
    """生成多项目对比矩阵HTML"""
    cfg = config.get("config", {})
    bg_color = cfg.get("content_bg_color", "#FFFFFF")
    text_color = cfg.get("content_text_color", "#1a1a2e")
    accent = cfg.get("content_accent_color", "#4361ee")
    accent_light = cfg.get("content_accent_light", "#eef1ff")
    width = cfg.get("content_width", 800)
    font_family = (
        "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', "
        "'Hiragino Sans GB', 'Microsoft YaHei', sans-serif"
    )

    rows = ""
    for i, p in enumerate(projects):
        bg = accent_light if i % 2 == 0 else bg_color
        tech_str = " / ".join(p.get("tech_stack", [])[:3]) or "-"
        hl_str = p.get("highlights", [""])[0][:50] + "..." if p.get("highlights") else "-"
        ptype = p.get("project_type", "-")[:20]
        cat = "最受关注" if p.get("category") == "最多星" else "最新发布"
        rows += f"""
        <tr style="background:{bg}">
            <td class="name-cell">{p['name']}</td>
            <td><span class="cat-tag">{cat}</span></td>
            <td>{ptype}</td>
            <td class="tech-cell">{tech_str}</td>
            <td class="hl-cell">{hl_str}</td>
        </tr>"""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    display: flex; justify-content: center; align-items: center;
    min-height: 100vh; background: {bg_color};
    font-family: {font_family};
}}
.card {{
    width: {width}px; background: {bg_color};
    border-radius: 20px; padding: 44px 48px;
    box-shadow: 0 4px 24px rgba(0,0,0,0.06);
}}
.title {{
    font-size: 24px; font-weight: 800; color: {text_color};
    margin-bottom: 28px; text-align: center;
}}
table {{
    width: 100%; border-collapse: collapse;
    border-radius: 12px; overflow: hidden;
}}
th {{
    background: {accent}; color: #fff;
    padding: 14px 16px; font-size: 13px;
    font-weight: 600; text-align: left;
    letter-spacing: 0.5px;
}}
td {{
    padding: 14px 16px; font-size: 13px;
    color: {text_color}; line-height: 1.5;
    border-bottom: 1px solid #f0f0f0;
    vertical-align: top;
}}
.name-cell {{
    font-weight: 700; font-size: 14px; white-space: nowrap;
}}
.cat-tag {{
    display: inline-block; padding: 2px 10px;
    background: {accent_light}; color: {accent};
    border-radius: 10px; font-size: 12px; font-weight: 600;
    white-space: nowrap;
}}
.tech-cell {{
    font-size: 12px; color: #666;
    max-width: 180px; word-break: break-all;
}}
.hl-cell {{
    font-size: 12px; color: #555;
    max-width: 200px;
}}
</style>
</head>
<body>
<div class="card">
    <div class="title">项目对比一览</div>
    <table>
        <thead>
            <tr>
                <th>项目</th>
                <th>分类</th>
                <th>类型</th>
                <th>核心技术栈</th>
                <th>核心亮点</th>
            </tr>
        </thead>
        <tbody>
            {rows}
        </tbody>
    </table>
</div>
</body>
</html>"""
    return html


def _load_db_project(full_name):
    """从 project_database.json 获取项目的 stars/forks/language 等"""
    import json as _json
    db_path = os.path.normpath(os.path.join(PROJECT_ROOT, "output", "project_database.json"))
    if not os.path.exists(db_path):
        return {}
    with open(db_path, "r", encoding="utf-8") as f:
        db = _json.load(f)
    for cat in ("most_starred", "newest"):
        for p in db.get(cat, []):
            if p.get("full_name", "") == full_name:
                return p
    return {}


def _fmt_num(n):
    if n is None:
        return "?"
    if n >= 1000:
        return f"{n/1000:.1f}k"
    return str(n)


def generate_summary_card_html(project, config):
    """科技风摘要卡片 — 暗色主题 + 数据标签 + 关键词分点"""
    cfg = config.get("config", {})
    width = cfg.get("content_width", 800)
    font_family = (
        "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', "
        "'Hiragino Sans GB', 'Microsoft YaHei', sans-serif"
    )

    name = project.get("name", "")
    full_name = project.get("full_name", "")
    category_label = "最受关注" if project.get("category") == "最多星" else "最新发布"
    description = project.get("description", "")[:150]
    project_type = project.get("project_type", "")
    highlights = project.get("highlights", [])
    tech_stack = project.get("tech_stack", [])

    # 从数据库获取元数据
    db_info = _load_db_project(full_name) if full_name else {}
    stars = _fmt_num(db_info.get("stars"))
    forks = _fmt_num(db_info.get("forks"))
    language = db_info.get("language", "?")
    license_name = db_info.get("license", "")

    # 描述已在 parse_project_sections 中优先用中文

    # 数据行
    data_parts = [f'<span class="data-item">⭐ {stars}</span>',
                  f'<span class="data-item">🍴 {forks}</span>']
    if language and language != "?":
        data_parts.append(f'<span class="data-item">🐍 {language}</span>')
    if license_name and license_name != "未指定":
        lic_short = license_name[:15]
        data_parts.append(f'<span class="data-item">📜 {lic_short}</span>')
    data_row = """<span class="data-sep">|</span>""".join(data_parts)

    # 关键词分点
    hl_items = ""
    for hl in highlights[:3]:
        text = hl if len(hl) <= 40 else hl[:37] + "..."
        hl_items += f'<span class="kw-tag">{text}</span>'

    # 技术栈
    tags = ""
    for tech in tech_stack[:4]:
        display = tech if len(tech) <= 16 else tech[:13] + "..."
        tags += f'<span class="tech-tag">{display}</span>'

    type_badge = f'<span class="type-badge">{project_type}</span>' if project_type else ""

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    margin: 0; padding: 0;
    background: #0d1117;
    font-family: {font_family};
}}
.card {{
    width: {width}px;
    background: linear-gradient(145deg, rgba(22,27,39,0.95), rgba(13,17,23,0.98));
    border: 1px solid rgba(0,212,255,0.12);
    border-radius: 12px; padding: 22px 42px 0 42px;
    box-shadow: 0 0 60px rgba(0,180,255,0.06), 0 8px 32px rgba(0,0,0,0.4);
    position: relative; overflow: hidden;
}}
.card::before {{
    content: ''; position: absolute; top: 0; left: 0; right: 0;
    height: 2px;
    background: linear-gradient(90deg, transparent, rgba(0,212,255,0.4), transparent);
}}
.top-row {{ display: flex; align-items: center; gap: 12px; margin-bottom: 10px; }}
.cat-tag {{
    padding: 3px 12px; background: rgba(0,212,255,0.12);
    border: 1px solid rgba(0,212,255,0.25);
    color: #00d4ff; border-radius: 4px;
    font-size: 11px; font-weight: 700; letter-spacing: 1.5px;
    text-transform: uppercase;
}}
.type-badge {{
    padding: 3px 10px; background: rgba(255,255,255,0.04);
    border: 1px solid rgba(255,255,255,0.1);
    color: #8892b0; border-radius: 4px;
    font-size: 11px;
}}
.name {{
    font-size: 26px; font-weight: 800; color: #e6f1ff;
    margin-bottom: 2px; letter-spacing: -0.3px;
}}
.data-row {{
    display: flex; align-items: center; gap: 6px;
    margin-bottom: 10px; font-size: 12px;
}}
.data-item {{ color: #8892b0; }}
.data-sep {{ color: rgba(255,255,255,0.08); margin: 0 2px; }}
.desc {{
    font-size: 14px; color: #a8b2d1; line-height: 1.65;
    margin-bottom: 12px;
}}
.kw-row {{
    display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 8px;
}}
.kw-tag {{
    padding: 5px 12px; background: rgba(0,212,255,0.06);
    border: 1px solid rgba(0,212,255,0.15);
    color: #ccd6f6; border-radius: 4px;
    font-size: 12px; line-height: 1.4;
}}
.tech-row {{ display: flex; flex-wrap: wrap; gap: 6px; }}
.tech-tag {{
    padding: 3px 10px; background: rgba(255,255,255,0.03);
    border: 1px solid rgba(255,255,255,0.06);
    color: #5a6a8a; border-radius: 3px;
    font-size: 11px; font-family: 'SF Mono','Consolas',monospace;
}}
</style>
</head>
<body>
<div class="card">
    <div class="top-row"><span class="cat-tag">{category_label}</span>{type_badge}</div>
    <div class="name">{name}</div>
    <div class="data-row">{data_row}</div>
    <div class="desc">{description}</div>
    <div class="kw-row">{hl_items}</div>
    <div class="tech-row">{tags}</div>
</div>
</body>
</html>"""
    return html


def generate_cover_html(title, project_names, config):
    """科技风封面 — 暗色网格背景 + 发光标题 + 项目列表"""
    cfg = config.get("config", {})
    width = cfg.get("width", 900)
    height = cfg.get("height", 420)

    project_items = ""
    icons = ["◇", "○", "△", "□"]
    for i, name in enumerate(project_names):
        icon = icons[i % len(icons)]
        project_items += f'<div class="proj-item"><span class="proj-icon">{icon}</span>{name}</div>'

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<style>
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
body {{
    display: flex; justify-content: center; align-items: center;
    min-height: {height}px;
    background: #0a0e17;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC',
                 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif;
}}
.cover {{
    width: {width}px; height: {height}px;
    background:
        linear-gradient(rgba(0,212,255,0.03) 1px, transparent 1px),
        linear-gradient(90deg, rgba(0,212,255,0.03) 1px, transparent 1px),
        linear-gradient(135deg, #0a0e17 0%, #141b2d 50%, #0d1117 100%);
    background-size: 40px 40px, 40px 40px, 100% 100%;
    display: flex; flex-direction: column;
    justify-content: center; align-items: center;
    position: relative; overflow: hidden;
}}
/* 顶部光晕 */
.cover::before {{
    content: ''; position: absolute; top: -80px; left: 50%;
    transform: translateX(-50%);
    width: 400px; height: 200px;
    background: radial-gradient(ellipse, rgba(0,180,255,0.08) 0%, transparent 70%);
}}
/* 底部光线 */
.cover::after {{
    content: ''; position: absolute; bottom: 0; left: 0; right: 0;
    height: 1px;
    background: linear-gradient(90deg, transparent, rgba(0,212,255,0.3), transparent);
}}
.logo-block {{ position: relative; z-index: 1; text-align: center; margin-bottom: 24px; }}
.logo-git {{
    font-size: 88px; font-weight: 900; letter-spacing: 8px; line-height: 1;
    color: #e6f1ff;
}}
.logo-hub {{
    font-size: 88px; font-weight: 900; letter-spacing: 8px; line-height: 1;
    color: #00d4ff;
    text-shadow: 0 0 40px rgba(0,212,255,0.3);
}}
.logo-line {{
    width: 80px; height: 2px;
    background: linear-gradient(90deg, transparent, rgba(0,212,255,0.5), transparent);
    margin: 12px auto 0;
}}
.subtitle {{
    margin-top: 14px; font-size: 13px; color: #5a6a8a;
    letter-spacing: 3px; text-transform: uppercase;
}}
.projects {{ position: relative; z-index: 1; text-align: center; }}
.proj-item {{
    font-size: 22px; color: #8892b0; margin: 6px 0;
    letter-spacing: 1px; font-weight: 500;
}}
.proj-icon {{ color: #00d4ff; margin-right: 10px; font-size: 10px; vertical-align: middle; }}
.tag-line {{
    position: absolute; bottom: 28px; z-index: 1;
    font-size: 12px; color: #3a4a6a; letter-spacing: 2px;
}}
</style>
</head>
<body>
<div class="cover">
    <div class="logo-block">
        <span class="logo-git">Git</span><span class="logo-hub">Hub</span>
        <div class="logo-line"></div>
        <div class="subtitle">AI Agent 开源项目精选</div>
    </div>
    <div class="projects">{project_items}</div>
    <div class="tag-line">{title}</div>
</div>
</body>
</html>"""
    return html


def find_chrome_executable():
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expanduser(r"~\AppData\Local\Google\Chrome\Application\chrome.exe"),
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def take_screenshot(html_path, png_path, config, viewport=None):
    cfg = config.get("config", {})
    chrome_path = cfg.get("chrome_executable", "")

    if viewport is None:
        width = cfg.get("width", 900)
        height = cfg.get("height", 383)
    else:
        width = viewport.get("width", 800)
        height = viewport.get("height", 600)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.error("未安装 playwright，请运行: pip install playwright")
        return False

    if not chrome_path or not os.path.exists(chrome_path):
        chrome_path = find_chrome_executable()

    launch_args = {"headless": True}
    if chrome_path:
        launch_args["executable_path"] = chrome_path

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_args)
        page = browser.new_page(viewport={"width": width, "height": height})
        page.goto(f"file:///{html_path}")
        page.wait_for_load_state("networkidle")
        page.screenshot(path=png_path, full_page=True)
        browser.close()

    logger.info("截图已保存: %s", os.path.basename(png_path))
    return True


def _write_and_screenshot(html_content, html_filename, png_filename, output_dir, config, viewport=None):
    html_path = os.path.join(output_dir, html_filename)
    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(html_content)
    png_path = os.path.join(output_dir, png_filename)
    take_screenshot(os.path.normpath(html_path), os.path.normpath(png_path), config, viewport)
    return (html_path, png_path)


def run(analysis_md_path, timestamp=None, config=None):
    if config is None:
        config = load_config()

    if timestamp is None:
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d')

    cfg = config.get('config', {})
    content_viewport = {
        'width': cfg.get('content_width', 800),
        'height': 10,
    }

    logger.info('解析分析报告中的项目名...')
    starred, newest = parse_projects_from_analysis(analysis_md_path)
    logger.info('最多星: %s, 最新: %s', starred, newest)

    if not starred and not newest:
        logger.warning('未找到任何项目名，跳过封面生成')
        return []

    output_dir = os.path.join(PROJECT_ROOT, 'covers', timestamp)
    os.makedirs(output_dir, exist_ok=True)

    results = []

    # === 1. cover images ===
    categories = []
    if starred:
        categories.append(('most_starred', starred, 'AI Agent 开源项目精选 · 最受关注篇'))
    if newest:
        categories.append(('newest', newest, 'AI Agent 开源项目精选 · 最新发布篇'))

    for cat_key, project_names, title in categories:
        logger.info('生成 %s 封面...', cat_key)
        html_content = generate_cover_html(title, project_names, config)
        r = _write_and_screenshot(html_content, f'cover_{cat_key}.html', f'cover_{cat_key}.png', output_dir, config)
        results.append(r)

    # === 2. content images ===
    logger.info('解析项目结构化数据...')
    projects = parse_project_sections(analysis_md_path)
    logger.info('解析到 %s 个项目', len(projects))

    if projects:
        for p in projects:
            safe_name = re.sub(r'[^\w\-]', '_', p['name'])
            logger.info('生成摘要卡片: %s...', p['name'])
            html = generate_summary_card_html(p, config)
            r = _write_and_screenshot(html, f'summary_{safe_name}.html', f'summary_{safe_name}.png', output_dir, config, content_viewport)
            results.append(r)

    logger.info('共生成 %s 张图片', len(results))
    return results


def find_existing_covers(timestamp):
    output_dir = os.path.join(PROJECT_ROOT, 'covers', timestamp)
    if not os.path.isdir(output_dir):
        return []

    results = []
    for cat_key in ['most_starred', 'newest']:
        png_path = os.path.join(output_dir, f'cover_{cat_key}.png')
        html_path = os.path.join(output_dir, f'cover_{cat_key}.html')
        if os.path.exists(png_path) and os.path.exists(html_path):
            results.append((html_path, png_path))

    return results


def check_images_status(analysis_md_path, timestamp):
    """检查封面图和内容图的完整性，返回 (covers_exist, content_images_exist)"""
    output_dir = os.path.join(PROJECT_ROOT, 'covers', timestamp)
    if not os.path.isdir(output_dir):
        return False, False

    covers_exist = all(
        os.path.exists(os.path.join(output_dir, f'cover_{cat}.png'))
        for cat in ['most_starred', 'newest']
    )

    projects = parse_project_sections(analysis_md_path)
    if not projects:
        return covers_exist, True

    content_images_exist = True
    for p in projects:
        safe_name = re.sub(r'[^\w\-]', '_', p['name'])
        if not os.path.exists(os.path.join(output_dir, f'summary_{safe_name}.png')):
            content_images_exist = False
            break

    return covers_exist, content_images_exist


if __name__ == "__main__":
    import glob as _glob

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-5s] %(name)s: %(message)s")

    analysis_dir = os.path.join(PROJECT_ROOT, "analysis")
    md_files = _glob.glob(os.path.join(analysis_dir, "**", "*.md"), recursive=True)
    if not md_files:
        logger.error("analysis目录中没有找到.md文件，请先运行分析流程")
        exit(1)

    latest_file = max(md_files, key=os.path.getmtime)
    logger.info("使用分析报告: %s", os.path.basename(latest_file))

    timestamp_match = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(latest_file))
    timestamp = timestamp_match.group(1) if timestamp_match else datetime.datetime.now().strftime("%Y-%m-%d")

    results = run(latest_file, timestamp)
    for html_path, png_path in results:
        logger.info("  HTML: %s", html_path)
        logger.info("  PNG:  %s", png_path)

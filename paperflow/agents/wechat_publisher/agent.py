"""WeChat Publisher Agent — 浏览器半自动发布。

流程：
  1. 打开微信后台 → 扫码登录（首次）/ 恢复 cookie（后续）
  2. 创建新草稿 → 填标题/作者
  3. 逐段粘贴正文 + 插入卡片图
  4. 上传封面图
  5. 保存草稿

依赖: playwright
"""

from __future__ import annotations

import json
import os
import re
import time
import logging
import datetime
from pathlib import Path

logger = logging.getLogger("wechat_publisher")

# 项目根路径
PAPERFLOW_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT_ROOT = os.path.dirname(PAPERFLOW_DIR)

WECHAT_HOME = "https://mp.weixin.qq.com/"


# ============================================================
# 配置
# ============================================================

def load_config(config_path=None):
    if config_path is None:
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


# ============================================================
# Cookie 管理
# ============================================================

def _cookie_path(config):
    cfg = config.get("config", {})
    cookie_file = cfg.get("cookie_file", "output/wechat_cookies.json")
    return os.path.normpath(os.path.join(PROJECT_ROOT, cookie_file))


def _save_cookies(context, config):
    path = _cookie_path(config)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cookies = context.cookies()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cookies, f, ensure_ascii=False, indent=2)
    logger.info("Cookie 已保存: %s", path)


def _load_cookies():
    path = os.path.normpath(os.path.join(PROJECT_ROOT, "output", "wechat_cookies.json"))
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ============================================================
# 登录
# ============================================================

def _ensure_login(page, config):
    """确保已登录微信后台。首次需扫码，后续用 cookie 恢复。"""
    cfg = config.get("config", {})
    timeout = cfg.get("login_timeout_seconds", 120) * 1000

    cookies = _load_cookies()
    if cookies:
        logger.info("检测到已保存的 Cookie，尝试恢复登录...")
        page.context.add_cookies(cookies)
        page.goto(WECHAT_HOME, wait_until="domcontentloaded")
        time.sleep(2)
        # 检查是否登录成功（看页面是否跳转到后台首页）
        if "token" in page.url or "cgi-bin/home" in page.url or "appmsg" in page.url:
            logger.info("Cookie 有效，已恢复登录")
            _save_cookies(page.context, config)
            return True
        logger.info("Cookie 已过期，需要重新扫码登录")

    logger.info("请在浏览器中扫码登录微信公众号后台...")
    logger.info("等待时间: %s 秒", timeout // 1000)
    page.goto(WECHAT_HOME, wait_until="domcontentloaded")

    # 等待登录成功（URL 跳转到后台首页）
    try:
        page.wait_for_url("**/cgi-bin/**", timeout=timeout)
        logger.info("登录成功")
        _save_cookies(page.context, config)
        return True
    except Exception:
        logger.error("登录超时（%s 秒），请重试", timeout // 1000)
        return False


# ============================================================
# 创建新草稿
# ============================================================

def _create_new_draft(context, page):
    """点击「新的创作」→「文章」，在弹出窗口中创建新草稿。
    返回编辑器 page 对象，失败返回 None。"""
    time.sleep(2)

    # 展开左侧"内容管理"
    content_mgr = page.locator('span:has-text("内容管理")')
    if content_mgr.count() > 0:
        content_mgr.first.click()
        time.sleep(1)

    # 点击"草稿箱"
    draft_link = page.locator('a[href*="type=77&action=list_card"]')
    if draft_link.count() > 0:
        draft_link.first.click()
        logger.info("已进入草稿箱")
        time.sleep(3)

    # 点击"新的创作"
    create_btn = page.locator('button:has-text("新的创作")')
    if create_btn.count() == 0:
        logger.error("未找到「新的创作」按钮")
        return None
    create_btn.first.click()
    time.sleep(1)

    # 点击"文章"并捕获新窗口
    article_li = page.locator('[class*="dropdown"] li:has-text("文章")')
    if article_li.count() == 0:
        logger.error("下拉菜单中未找到「文章」")
        return None

    try:
        with context.expect_page() as new_page_info:
            article_li.first.click()
        editor_page = new_page_info.value
        logger.info("编辑器新窗口已打开: %s", editor_page.url[:80])
        time.sleep(4)
        return editor_page
    except Exception as e:
        logger.error("无法打开编辑器新窗口: %s", e)
        return None


# ============================================================
# 填写标题和作者
# ============================================================

def _dump_title_fields(page) -> None:
    try:
        data = page.evaluate(
            """
            () => {
                const isVisible = (element) => {
                    const rect = element.getBoundingClientRect();
                    const style = getComputedStyle(element);
                    return rect.width > 0 && rect.height > 0 &&
                        style.visibility !== 'hidden' && style.display !== 'none';
                };
                const describeNode = (element) => {
                    const rect = element.getBoundingClientRect();
                    const style = getComputedStyle(element);
                    return {
                        tag: element.tagName.toLowerCase(),
                        id: element.id || '',
                        className: element.className || '',
                        name: element.getAttribute('name') || '',
                        placeholder: element.getAttribute('placeholder') || '',
                        value: element.value || '',
                        text: (element.textContent || '').trim().slice(0, 200),
                        visible: isVisible(element),
                        display: style.display,
                        visibility: style.visibility,
                        rect: {
                            x: Math.round(rect.x),
                            y: Math.round(rect.y),
                            width: Math.round(rect.width),
                            height: Math.round(rect.height),
                        },
                        outerHTML: element.outerHTML.slice(0, 800),
                    };
                };
                const describe = (element) => {
                    const parents = [];
                    let parent = element.parentElement;
                    while (parent && parents.length < 5) {
                        parents.push(describeNode(parent));
                        parent = parent.parentElement;
                    }
                    return {
                        ...describeNode(element),
                        parents,
                    };
                };
                return [...document.querySelectorAll('textarea, input, [contenteditable="true"], #js_title_main, #js_title_main *')]
                    .filter((element) => {
                        if (element.closest('#js_title_main')) {
                            return true;
                        }
                        const text = [
                            element.id,
                            element.className,
                            element.getAttribute('name'),
                            element.getAttribute('placeholder'),
                            element.textContent,
                        ].join(' ');
                        return text.includes('title') || text.includes('标题') || text.includes('请在这里输入标题');
                    })
                    .map(describe);
            }
            """
        )
        output_path = os.path.join(PROJECT_ROOT, "output", "_mp_title_fields_dump.json")
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("标题输入框 DOM 已保存: %s", output_path)
    except Exception as e:
        logger.warning("保存标题输入框 DOM 失败: %s", e)


def _fill_title(page, title):
    """填写文章标题 — #js_title_main 内的 ProseMirror 标题编辑层"""
    editor_selectors = [
        '#js_title_main [contenteditable="true"]',
        '#js_title_main .ProseMirror',
    ]

    for selector in editor_selectors:
        try:
            editor = page.locator(selector).first
            if editor.count() == 0:
                continue
            editor.scroll_into_view_if_needed(timeout=5000)
            editor.click(timeout=5000)
            page.keyboard.press("Control+A")
            page.keyboard.type(title, delay=20)
            time.sleep(0.5)
            result = page.evaluate(
                """
                (title) => {
                    const titleMain = document.querySelector('#js_title_main');
                    const textarea = document.querySelector('textarea#title');
                    return {
                        titleMainText: (titleMain?.textContent || '').trim(),
                        textareaValue: textarea?.value || '',
                        ok: (titleMain?.textContent || '').includes(title) ||
                            (textarea?.value || '').trim() === title,
                    };
                }
                """,
                title,
            )
            if result.get("ok"):
                logger.info("标题已填写: %s", title)
                return True
            logger.warning("标题编辑层未同步成功 %s: %s", selector, result)
        except Exception as e:
            logger.warning("标题编辑层失败 %s: %s", selector, e)

    logger.warning("标题填写失败，请手动填写: %s", title)
    _dump_title_fields(page)
    return False


def _fill_author(page, author):
    """填写作者名 — #author"""
    result = page.evaluate(
        """
        (author) => {
            const inputs = [...document.querySelectorAll('#author')].filter((element) => {
                const rect = element.getBoundingClientRect();
                const style = getComputedStyle(element);
                return rect.width > 0 && rect.height > 0 &&
                    style.visibility !== 'hidden' && style.display !== 'none';
            });
            const input = inputs[inputs.length - 1];
            if (!input) {
                return { ok: false, value: '' };
            }
            input.scrollIntoView({ block: 'center', inline: 'center' });
            input.focus();
            input.value = author;
            input.dispatchEvent(new InputEvent('input', {
                bubbles: true,
                inputType: 'insertText',
                data: author,
            }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
            input.blur();
            return { ok: true, value: input.value || '' };
        }
        """,
        author,
    )
    if result.get("ok") and result.get("value", "").strip() == author:
        logger.info("作者已填写: %s", author)
        return
    logger.warning("作者输入框写入后未通过校验，请手动检查: %s", result.get("value", ""))


# ============================================================
# 内容解析
# ============================================================

def _parse_article_html(html_path):
    """解析推文 HTML，拆分为文本段和图片占位符。

    返回: [(type, content), ...] 其中 type 为 "text" 或 "image"
    """
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()

    segments = []

    # 提取 title
    title_match = re.search(r'<h1[^>]*>(.+?)</h1>', html, re.DOTALL)
    if title_match:
        title_text = re.sub(r'<[^>]+>', '', title_match.group(1)).strip()
        segments.append(("text", title_text + "\n"))

    # 查找所有 <img> 标签和文本段落
    body_match = re.search(r'<body[^>]*>(.*?)</body>', html, re.DOTALL)
    if not body_match:
        body_match = re.search(r'<div[^>]*class="[^"]*content[^"]*"[^>]*>(.*?)</div>', html, re.DOTALL)
    if not body_match:
        # fallback: extract from entire body-like section
        body_match = re.search(r'</h1>(.*?)</body>', html, re.DOTALL)

    if body_match:
        body = body_match.group(1)
        # 按 <img> 标签分割
        parts = re.split(r'(<img[^>]*src="([^"]+)"[^>]*>)', body)
        for part in parts:
            if part.startswith('<img'):
                continue  # full img tag, skip
            if re.match(r'^covers/', part) or re.match(r'^\.\./', part):
                # This is a filename from the split group
                continue
            part = part.strip()
            if not part:
                continue
            if part.startswith('<img'):
                src = re.search(r'src="([^"]+)"', part)
                if src:
                    segments.append(("image", src.group(1)))
            else:
                text = re.sub(r'<[^>]+>', '', part).strip()
                text = re.sub(r'&nbsp;', ' ', text)
                text = re.sub(r'\n{3,}', '\n\n', text)
                if text:
                    segments.append(("text", text))
    else:
        # Simple fallback: whole text
        text = re.sub(r'<[^>]+>', '', html).strip()
        segments.append(("text", text[:5000]))

    # If no segments found, put entire stripped text
    if not segments:
        text = re.sub(r'<[^>]+>', '', html).strip()
        segments.append(("text", text[:5000]))

    return segments


# ============================================================
# 内容粘贴
# ============================================================

def _focus_editor(page):
    """聚焦到编辑器 ProseMirror 内容区域"""
    focused = page.evaluate(
        """
        () => {
            const editors = [...document.querySelectorAll('.ProseMirror')].filter((element) => {
                const rect = element.getBoundingClientRect();
                const style = getComputedStyle(element);
                return rect.width > 0 && rect.height > 0 &&
                    style.visibility !== 'hidden' && style.display !== 'none';
            });
            const editor = editors[editors.length - 1];
            if (!editor) {
                return false;
            }
            editor.scrollIntoView({ block: 'center', inline: 'center' });
            editor.focus();
            const range = document.createRange();
            range.selectNodeContents(editor);
            range.collapse(false);
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
            return true;
        }
        """
    )
    if focused:
        return True
    logger.warning("未找到可见的编辑器 .ProseMirror")
    return False


def _paste_html_content(page, html_path):
    """读取 HTML 文件，直接注入 ProseMirror 编辑器"""
    if not os.path.exists(html_path):
        logger.error("HTML 文件不存在: %s", html_path)
        return

    with open(html_path, "r", encoding="utf-8") as f:
        html_content = f.read()

    body_match = re.search(r'<body[^>]*>(.*?)</body>', html_content, re.DOTALL)
    if body_match:
        body_html = body_match.group(1).strip()
    else:
        body_html = html_content

    logger.info("注入 HTML 内容到编辑器 (%s 字符)", len(body_html))
    injected = page.evaluate(
        """
        (bodyHtml) => {
            if (document.activeElement && document.activeElement.blur) {
                document.activeElement.blur();
            }
            const editors = [...document.querySelectorAll('.ProseMirror')].filter((element) => {
                const rect = element.getBoundingClientRect();
                const style = getComputedStyle(element);
                return rect.width > 0 && rect.height > 0 &&
                    style.visibility !== 'hidden' && style.display !== 'none';
            });
            const editor = editors[editors.length - 1];
            if (!editor) {
                return false;
            }
            editor.scrollIntoView({ block: 'center', inline: 'center' });
            editor.focus();
            editor.innerHTML = bodyHtml;
            editor.dispatchEvent(new Event('input', { bubbles: true }));
            editor.dispatchEvent(new Event('change', { bubbles: true }));
            return true;
        }
        """,
        body_html,
    )
    if not injected:
        logger.warning("未找到可见的编辑器 .ProseMirror，HTML 内容未注入")
        return
    time.sleep(1)
    logger.info("HTML 内容已注入编辑器")


def _insert_image(editor_page, image_path):
    """在编辑器当前位置插入图片（通过文件选择器）"""
    abs_path = os.path.abspath(image_path)
    if not os.path.exists(abs_path):
        logger.warning("图片不存在，跳过: %s", abs_path)
        return

    _focus_editor(editor_page)
    time.sleep(0.3)

    # 点击编辑器工具栏的图片按钮
    img_btn = editor_page.locator('[title="图片"], [aria-label="图片"]').first
    if img_btn.count() > 0:
        img_btn.click()
        time.sleep(0.5)
    else:
        logger.warning("未找到图片按钮，请手动插入: %s", os.path.basename(abs_path))
        return

    # 点击「本地上传」并选文件
    upload = editor_page.locator('span:has-text("本地上传"), li:has-text("本地上传")').first
    if upload.count() > 0:
        with editor_page.expect_file_chooser() as fc:
            upload.click()
        fc.value.set_files([abs_path])
        time.sleep(3)
        logger.info("图片已上传: %s", os.path.basename(abs_path))
    else:
        logger.warning("未找到本地上传按钮")


# ============================================================
# 原创声明
# ============================================================

def _click_visible_confirm_button(page, action_name: str) -> bool:
    confirm_selectors = [
        '.weui-desktop-dialog:visible button:has-text("确认")',
        '.weui-desktop-dialog:visible a:has-text("确认")',
        '.weui-desktop-dialog:visible span:has-text("确认")',
        '.weui-desktop-dialog:visible button:has-text("确定")',
        '.weui-desktop-dialog:visible a:has-text("确定")',
        '.weui-desktop-dialog:visible span:has-text("确定")',
        '.weui-desktop-popover:visible button:has-text("确认")',
        '.weui-desktop-popover:visible a:has-text("确认")',
        '.weui-desktop-popover:visible span:has-text("确认")',
        '.weui-desktop-popover:visible button:has-text("确定")',
        '.weui-desktop-popover:visible a:has-text("确定")',
        '.weui-desktop-popover:visible span:has-text("确定")',
        'button:visible:has-text("确认")',
        'a:visible:has-text("确认")',
        'span:visible:has-text("确认")',
        'button:visible:has-text("确定")',
        'a:visible:has-text("确定")',
        'span:visible:has-text("确定")',
    ]
    for selector in confirm_selectors:
        try:
            confirm_button = page.locator(selector).last
            if confirm_button.count() > 0:
                confirm_button.scroll_into_view_if_needed()
                confirm_button.click(force=True)
                time.sleep(1)
                logger.info("已点击%s确认按钮", action_name)
                return True
        except Exception:
            continue

    clicked = page.evaluate(
        """
        () => {
            const candidates = [...document.querySelectorAll('button, a, span, div')]
                .filter((element) => {
                    const rect = element.getBoundingClientRect();
                    const style = getComputedStyle(element);
                    const text = element.textContent && element.textContent.trim();
                    return rect.width > 0 && rect.height > 0 &&
                        style.visibility !== 'hidden' && style.display !== 'none' &&
                        (text === '确认' || text === '确定');
                })
                .sort((left, right) => right.getBoundingClientRect().top - left.getBoundingClientRect().top);
            const target = candidates[0];
            if (!target) {
                return false;
            }
            target.click();
            return true;
        }
        """
    )
    if clicked:
        time.sleep(1)
        logger.info("已通过页面脚本点击%s确认按钮", action_name)
        return True

    logger.warning("未找到%s确认按钮，请手动点击确认", action_name)
    return False


def _original_agreement_dialog_is_open(page) -> bool:
    try:
        return bool(
            page.evaluate(
                """
                () => document.body.textContent.includes('我已阅读并同意')
                """
            )
        )
    except Exception:
        return False


def _wait_for_original_agreement_dialog(page, timeout_seconds: float = 8) -> bool:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if _original_agreement_dialog_is_open(page):
            return True
        time.sleep(0.5)
    return False


def _dump_original_dialog(page) -> None:
    try:
        data = page.evaluate(
            """
            () => {
                const visible = (element) => {
                    const rect = element.getBoundingClientRect();
                    const style = getComputedStyle(element);
                    return rect.width > 0 && rect.height > 0 &&
                        style.visibility !== 'hidden' && style.display !== 'none';
                };
                const describe = (element) => {
                    if (!element) {
                        return null;
                    }
                    const rect = element.getBoundingClientRect();
                    return {
                        tag: element.tagName.toLowerCase(),
                        id: element.id || '',
                        className: element.className || '',
                        text: (element.textContent || '').trim().slice(0, 200),
                        rect: {
                            x: Math.round(rect.x),
                            y: Math.round(rect.y),
                            width: Math.round(rect.width),
                            height: Math.round(rect.height),
                        },
                        outerHTML: element.outerHTML.slice(0, 1000),
                    };
                };
                const ancestors = (element) => {
                    const result = [];
                    let current = element;
                    while (current && result.length < 8) {
                        result.push(describe(current));
                        current = current.parentElement;
                    }
                    return result;
                };
                const dialogs = [...document.querySelectorAll('.weui-desktop-dialog, .weui-desktop-popover, [role="dialog"], body')]
                    .filter((element) => visible(element) && element.textContent && element.textContent.includes('我已阅读并同意'));
                const root = dialogs[dialogs.length - 1] || document.body;
                const agreementText = [...root.querySelectorAll('label, div, span, p, a')]
                    .find((element) => element.textContent && element.textContent.includes('我已阅读并同意'));
                const icons = [...root.querySelectorAll('i.weui-desktop-icon-checkbox, [class*="checkbox"], [role="checkbox"], input[type="checkbox"]')]
                    .filter((element) => visible(element) || element.tagName.toLowerCase() === 'input')
                    .map(describe);
                return {
                    root: describe(root),
                    agreementText: describe(agreementText),
                    agreementAncestors: ancestors(agreementText),
                    checkboxCandidates: icons,
                };
            }
            """
        )
        output_path = os.path.join(PROJECT_ROOT, "output", "_mp_original_dialog_dump.json")
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        logger.info("原创声明弹窗 DOM 已保存: %s", output_path)
    except Exception as e:
        logger.warning("保存原创声明弹窗 DOM 失败: %s", e)


def _confirm_original_agreement(page) -> bool:
    if not _wait_for_original_agreement_dialog(page):
        _dump_original_dialog(page)
        logger.warning("原创声明协议弹窗未打开，请手动处理")
        return False

    _dump_original_dialog(page)
    clicked = page.evaluate(
        """
        () => {
            const visible = (element) => {
                const rect = element.getBoundingClientRect();
                const style = getComputedStyle(element);
                return rect.width > 0 && rect.height > 0 &&
                    style.visibility !== 'hidden' && style.display !== 'none';
            };
            const dialogs = [...document.querySelectorAll('.weui-desktop-dialog, .weui-desktop-popover, [role="dialog"], body')]
                .filter((element) => visible(element) && element.textContent && element.textContent.includes('我已阅读并同意'));
            const root = dialogs[dialogs.length - 1] || document;
            const agreementText = [...root.querySelectorAll('label, div, span, p, a')]
                .find((element) => element.textContent &&
                    element.textContent.includes('我已阅读并同意'));
            if (agreementText) {
                agreementText.scrollIntoView({ block: 'center', inline: 'center' });
            }

            const agreementContainer = agreementText && agreementText.closest('label, div');
            const scopedRoot = agreementContainer || root;
            const checkboxIcon = [...scopedRoot.querySelectorAll('i.weui-desktop-icon-checkbox')].filter(visible)[0];
            if (checkboxIcon) {
                const clickable = checkboxIcon.closest(
                    'label, .weui-desktop-form__checkbox-wrp, .weui-desktop-form__checkbox, ' +
                    '.weui-desktop-checkbox, [role="checkbox"], div'
                );
                (clickable || checkboxIcon).click();
                return true;
            }

            const checkboxes = [...scopedRoot.querySelectorAll('input[type="checkbox"]')];
            const uncheckedCheckbox = checkboxes.find((checkbox) => !checkbox.checked);
            if (uncheckedCheckbox) {
                uncheckedCheckbox.click();
                uncheckedCheckbox.dispatchEvent(new Event('input', { bubbles: true }));
                uncheckedCheckbox.dispatchEvent(new Event('change', { bubbles: true }));
                return true;
            }

            const checkboxLike = [...scopedRoot.querySelectorAll(
                '.weui-desktop-form__checkbox, .weui-desktop-icon-checkbox, .weui-desktop-checkbox, ' +
                '.checkbox, [class*="checkbox"], [class*="check_box"], [role="checkbox"]'
            )].filter(visible)[0];
            if (checkboxLike) {
                const clickable = checkboxLike.closest('label, .weui-desktop-form__checkbox-wrp, div');
                (clickable || checkboxLike).click();
                return true;
            }

            if (agreementContainer) {
                agreementContainer.click();
                return true;
            }

            return false;
        }
        """
    )
    if clicked:
        time.sleep(0.8)
        logger.info("已勾选原创声明协议")
        return True

    logger.warning("未找到原创声明协议勾选框，请手动勾选")
    return False


def _enable_original(page) -> bool:
    """开启原创声明。"""
    try:
        clicked = page.evaluate(
            """
            () => {
                const visible = (element) => {
                    const rect = element.getBoundingClientRect();
                    const style = getComputedStyle(element);
                    return rect.width > 0 && rect.height > 0 &&
                        style.visibility !== 'hidden' && style.display !== 'none';
                };
                const areas = [...document.querySelectorAll('.js_original_type, .origined__area-new')]
                    .filter(visible);
                const area = areas[areas.length - 1];
                if (!area) {
                    return false;
                }
                area.scrollIntoView({ block: 'center', inline: 'center' });
                const switchElement = area.querySelector('.js_original_apply, .js_edit_ori') || area;
                switchElement.click();
                return true;
            }
            """
        )
        if not clicked:
            logger.warning("未找到可见的原创声明区域，请手动开启")
            return False
        time.sleep(1.5)
    except Exception as e:
        logger.warning("点击原创声明区域失败，请手动开启: %s", e)
        return False

    if not _confirm_original_agreement(page):
        return False
    if not _click_visible_confirm_button(page, "原创声明弹窗"):
        return False

    logger.info("原创声明已开启")
    return True


def _set_creation_source(page, source_text="个人观点，仅供参考"):
    """设置创作来源 — 全 JS 操作，避免 Playwright 视口遮挡"""
    # ① JS 勾选创作来源 checkbox
    _click_via_js(page, '.claim_source_label_wr input[type="checkbox"], .claim_source_label_wr')
    time.sleep(1.5)
    logger.info("已勾选「创作来源」")

    # ② JS 选择「个人观点」
    page.evaluate("""
        const items = document.querySelectorAll('li, span, div');
        for (const el of items) {
            if (el.textContent && el.textContent.includes('个人观点')) {
                el.click();
                break;
            }
        }
    """)
    time.sleep(0.5)
    logger.info("已选择「个人观点」")

    # ③ JS 填入来源说明
    page.evaluate(f"""
        const textareas = document.querySelectorAll('textarea');
        for (const ta of textareas) {{
            const id = ta.id || '';
            if (id.includes('title') || id.includes('digest')) continue;
            ta.value = '{source_text}';
            ta.dispatchEvent(new Event('input', {{ bubbles: true }}));
            break;
        }}
    """)
    logger.info("来源说明已填入: %s", source_text)


def _click_via_js(page, selector):
    """用 JS 点击元素（纯 CSS 选择器，不支持 :has-text()）"""
    page.evaluate(f"""
        const el = document.querySelector('{selector}');
        if (el) el.click();
    """)


def _click_text_via_js(page, text):
    """用 JS 遍历元素找到指定文本并点击"""
    page.evaluate(f"""
        const all = document.querySelectorAll('span, li, button, a, div');
        for (const el of all) {{
            if (el.textContent && el.textContent.trim() === '{text}') {{
                el.click();
                break;
            }}
        }}
    """)


def _add_to_collection(page, collection_name):
    """将文章添加到合集 — 全 JS 操作"""
    if not collection_name:
        return

    # ① JS 勾集合 checkbox
    _click_via_js(page, 'input.js_article_tags')
    time.sleep(1.5)
    logger.info("已勾选「合集」")

    # ② JS 搜索 + 选中合集
    escaped = collection_name.replace("'", "\\'")
    page.evaluate(f"""
        // 找搜索框并填入
        const inputs = document.querySelectorAll('input[type="text"]');
        for (const inp of inputs) {{
            if (inp.offsetParent !== null) {{  // 可见的
                inp.value = '{escaped}';
                inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
                break;
            }}
        }}
    """)
    time.sleep(2)
    logger.info("搜索合集: %s", collection_name)

    # ③ JS 点击匹配结果
    page.evaluate(f"""
        const items = document.querySelectorAll('li, span, div');
        for (const el of items) {{
            if (el.textContent && el.textContent.includes('{escaped}')) {{
                el.click();
                break;
            }}
        }}
    """)
    time.sleep(0.5)
    logger.info("已选择合集: %s", collection_name)


# ============================================================
# 封面图
# ============================================================

def _cover_image_is_set(page) -> bool:
    cover_area = page.locator('#js_cover_area').first
    if cover_area.count() == 0:
        return False

    try:
        return bool(
            cover_area.evaluate(
                """
                (area) => {
                    const image = area.querySelector('img');
                    if (image && image.offsetParent !== null) {
                        return true;
                    }

                    const elements = [area, ...area.querySelectorAll('*')];
                    const hasBackgroundImage = elements.some((element) => {
                        const backgroundImage = getComputedStyle(element).backgroundImage;
                        return backgroundImage && backgroundImage !== 'none';
                    });
                    if (hasBackgroundImage) {
                        return true;
                    }

                    const emptyPrompt = area.querySelector('.js_share_type_none_image');
                    return emptyPrompt && getComputedStyle(emptyPrompt).display === 'none';
                }
                """
            )
        )
    except Exception:
        return False


def _click_cover_confirm_button(page) -> bool:
    return _click_visible_confirm_button(page, "封面弹窗")


def _drag_cover_file_with_cdp(page, drop_target, abs_path: str) -> None:
    box = drop_target.bounding_box()
    if box is None:
        raise RuntimeError("封面拖拽区域不可见")

    x = box["x"] + box["width"] / 2
    y = box["y"] + box["height"] / 2
    drag_data = {
        "items": [],
        "files": [abs_path],
        "dragOperationsMask": 1,
    }
    cdp_session = page.context.new_cdp_session(page)
    for event_type in ("dragEnter", "dragOver", "drop"):
        cdp_session.send(
            "Input.dispatchDragEvent",
            {
                "type": event_type,
                "x": x,
                "y": y,
                "data": drag_data,
            },
        )
        time.sleep(0.3)


def _set_cover_image(page, cover_path) -> bool:
    """设置文章封面图 — 使用封面拖拽区域上传，避免命中正文图片入口。"""
    abs_path = os.path.abspath(cover_path)
    if not os.path.exists(abs_path):
        logger.warning("封面图不存在: %s", abs_path)
        return False

    cover_area = page.locator('#js_cover_area').first
    if cover_area.count() == 0:
        logger.warning("未找到封面选择区域，请手动上传: %s", os.path.basename(abs_path))
        return False

    cover_area.scroll_into_view_if_needed()
    drop_target = page.locator('#js_cover_area .select-cover_outer_drop, #js_cover_area .js_cover_btn_area').first
    if drop_target.count() == 0:
        logger.warning("未找到封面拖拽区域，请手动上传: %s", os.path.basename(abs_path))
        return False

    image_name = os.path.basename(abs_path)
    try:
        _drag_cover_file_with_cdp(page, drop_target, abs_path)
        time.sleep(3)
        if not _click_cover_confirm_button(page):
            return False
        time.sleep(2)
        if _cover_image_is_set(page):
            logger.info("封面图已上传并通过页面校验: %s", image_name)
            return True
        logger.warning("已尝试拖拽封面，但页面未显示封面预览: %s", image_name)
        return False
    except Exception as e:
        logger.warning("封面拖拽上传失败，请手动上传: %s", e)
        return False


# ============================================================
# 保存草稿
# ============================================================

def _save_draft(page):
    """点击保存按钮"""
    selectors = [
        'button:has-text("保存")',
        'a:has-text("保存")',
        'span:has-text("保存")',
        '[id*="save"]',
        '[class*="save"]',
    ]
    for sel in selectors:
        try:
            el = page.locator(sel)
            if el.count() > 0:
                el.first.click()
                logger.info("已点击保存")
                time.sleep(3)
                return True
        except Exception:
            continue
    logger.warning("未找到保存按钮，请手动保存")


# ============================================================
# 主入口
# ============================================================

def run(article_html_path=None, cover_png_path=None, config=None, timestamp=None, category=None):
    """浏览器半自动发布一篇推文到微信草稿箱。

    Args:
        article_html_path: 推文 HTML 文件路径
        cover_png_path: 封面图 PNG 文件路径
        config: 配置字典
        timestamp: 日期字符串
        category: "最多星" 或 "最新"
    """
    if config is None:
        config = load_config()

    if timestamp is None:
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d")

    cfg = config.get("config", {})
    author = cfg.get("author", "小J学agent")
    headless = cfg.get("headless", False)
    use_original = cfg.get("original_enabled", True)
    creation_source = cfg.get("creation_source", "个人看法，仅供参考")
    collections = cfg.get("collections", {})

    # 查找最新的文章和封面（如果未指定）
    if article_html_path is None:
        articles_dir = os.path.join(PROJECT_ROOT, "articles", timestamp)
        html_files = []
        if os.path.isdir(articles_dir):
            html_files = [f for f in os.listdir(articles_dir) if f.endswith(".html")]
            html_files.sort()
        if html_files:
            article_html_path = os.path.join(articles_dir, html_files[0])
            logger.info("自动选择文章: %s", article_html_path)
        else:
            logger.error("未找到 HTML 推文文件，请先运行 rewrite 步骤")
            return False

    # 自动推断分类（从文件名）
    if category is None:
        fname = os.path.basename(article_html_path).lower()
        if "most_starred" in fname or "starred" in fname:
            category = "最多星"
        elif "newest" in fname:
            category = "最新"

    if cover_png_path is None:
        covers_dir = os.path.join(PROJECT_ROOT, "covers", timestamp)
        cover_files = []
        if os.path.isdir(covers_dir):
            for f in os.listdir(covers_dir):
                if f.startswith("cover_") and f.endswith(".png"):
                    cover_files.append(f)
        if cover_files:
            cover_files.sort()
            # 优先匹配同类封面
            if category == "最多星":
                preferred = [c for c in cover_files if "starred" in c]
            else:
                preferred = [c for c in cover_files if "newest" in c]
            chosen = preferred[0] if preferred else cover_files[0]
            cover_png_path = os.path.join(covers_dir, chosen)
            logger.info("自动选择封面: %s", cover_png_path)
        else:
            logger.warning("未找到封面图，将跳过封面设置")

    # 生成标题
    date_display = datetime.datetime.strptime(timestamp, "%Y-%m-%d").strftime("%m月%d日")
    if category == "最多星":
        title = f"每日三分钟之最受关注的项目 {date_display}"
        collection_name = collections.get("最多星", "")
    else:
        title = f"每日三分钟之最新发布的项目 {date_display}"
        collection_name = collections.get("最新", "")

    logger.info("=" * 50)
    logger.info("微信发布器")
    logger.info("  标题: %s", title)
    logger.info("  作者: %s", author)
    logger.info("  分类: %s", category or "未知")
    logger.info("  合集: %s", collection_name or "(无)")
    logger.info("  原创: %s", "是" if use_original else "否")
    logger.info("  来源: %s", creation_source)
    logger.info("  文章: %s", os.path.basename(article_html_path))
    logger.info("  封面: %s", os.path.basename(cover_png_path) if cover_png_path else "(无)")
    logger.info("=" * 50)

    from playwright.sync_api import sync_playwright

    # 尝试找 Chrome
    chrome_paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expanduser(r"~\AppData\Local\Google\Chrome\Application\chrome.exe"),
    ]
    chrome_path = None
    for p in chrome_paths:
        if os.path.exists(p):
            chrome_path = p
            break

    launch_args = {"headless": headless}
    if chrome_path:
        launch_args["executable_path"] = chrome_path

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_args)
        context = browser.new_context(
            viewport={"width": 1280, "height": 900},
            locale="zh-CN",
        )
        page = context.new_page()

        # 1. 登录
        if not _ensure_login(page, config):
            logger.error("登录失败，退出")
            browser.close()
            return False

        # 2. 创建新草稿 → 捕获新窗口
        page.goto(WECHAT_HOME, wait_until="domcontentloaded")
        time.sleep(2)
        editor_page = _create_new_draft(context, page)
        if not editor_page:
            logger.error("创建草稿失败，请手动操作")
            input("请在浏览器中手动创建草稿，完成后按 Enter 继续...")
            editor_page = page  # fallback

        # 3. 填写标题和作者（在编辑器页面）
        time.sleep(2)
        if not _fill_title(editor_page, title):
            input("请在浏览器中手动填写标题后，按 Enter 继续...")
        time.sleep(0.3)
        _fill_author(editor_page, author)

        # 3.5 创作来源 + 合集（暂时跳过原创声明）
        if use_original:
            logger.info("暂时跳过原创声明，先保证标题和封面流程稳定")
        _set_creation_source(editor_page, creation_source)
        if collection_name:
            _add_to_collection(editor_page, collection_name)

        # 4. 粘贴 HTML 内容到编辑器
        time.sleep(1)
        _paste_html_content(editor_page, article_html_path)

        # 5. 设置封面
        if cover_png_path and not _set_cover_image(editor_page, cover_png_path):
            logger.warning("封面未设置成功，已暂停自动保存，请手动上传封面")
            input("请在浏览器中手动设置封面并确认后，按 Enter 继续保存草稿...")
            if not _cover_image_is_set(editor_page):
                logger.error("仍未检测到封面预览，已取消自动保存")
                input("按 Enter 关闭浏览器...")
                browser.close()
                return False

        # 6. 保存
        logger.info("即将保存草稿...")
        _save_draft(editor_page)

        logger.info("=" * 50)
        logger.info("发布流程完成！请在浏览器中检查草稿。")
        logger.info("如果满意，可手动群发；如需修改，在编辑器中调整后保存。")
        logger.info("=" * 50)

        # 保持浏览器打开让用户检查
        input("按 Enter 关闭浏览器...")
        browser.close()
        return True


# ============================================================
# 独立运行
# ============================================================

if __name__ == "__main__":
    import sys as _sys
    from dotenv import load_dotenv as _load_dotenv

    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".env"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-5s] %(name)s: %(message)s")

    kwargs = {}
    args = _sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--article" and i + 1 < len(args):
            kwargs["article_html_path"] = args[i + 1]
            i += 2
        elif args[i] == "--cover" and i + 1 < len(args):
            kwargs["cover_png_path"] = args[i + 1]
            i += 2
        else:
            i += 1

    run(**kwargs)
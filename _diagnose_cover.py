"""微信编辑器 - 封面区域 DOM 诊断"""
import sys, os, json, io
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

from playwright.sync_api import sync_playwright
import time

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
COOKIE_PATH = os.path.join(PROJECT_ROOT, "output", "wechat_cookies.json")

chrome_paths = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expanduser(r"~\AppData\Local\Google\Chrome\Application\chrome.exe"),
]
chrome = next((p for p in chrome_paths if os.path.exists(p)), None)

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False, executable_path=chrome)
    context = browser.new_context(viewport={"width": 1400, "height": 900})
    page = context.new_page()

    if os.path.exists(COOKIE_PATH):
        with open(COOKIE_PATH, "r", encoding="utf-8") as f:
            context.add_cookies(json.load(f))
        print("[1] Cookie loaded")

    page.goto("https://mp.weixin.qq.com/", wait_until="domcontentloaded", timeout=15000)
    time.sleep(4)

    # 展开内容管理 → 草稿箱
    content_mgr = page.locator('span:has-text("内容管理")')
    if content_mgr.count() > 0:
        content_mgr.first.click()
        time.sleep(1)
        print("[2] Expanded 内容管理")

    draft_link = page.locator('a[href*="type=77&action=list_card"]')
    if draft_link.count() > 0:
        draft_link.first.click()
        time.sleep(4)
        print(f"[3] 草稿箱: {page.url[:120]}")

    # 新的创作 → 文章 → 捕获新窗口
    btn = page.locator('button:has-text("新的创作")')
    if btn.count() > 0:
        btn.first.click()
        time.sleep(1)
        print("[4] Clicked 新的创作")

        article_li = page.locator('[class*="dropdown"] li:has-text("文章")')
        if article_li.count() > 0:
            with context.expect_page() as new_page_info:
                article_li.first.click()
            editor_page = new_page_info.value
            time.sleep(5)
            print(f"[5] 编辑器: {editor_page.url[:120]}")

            # 截图
            editor_page.screenshot(path=os.path.join(PROJECT_ROOT, "output", "_mp_cover.png"))
            print("[6] 截图: output/_mp_cover.png")

            # 全面扫描封面相关 DOM
            cover_data = editor_page.evaluate("""
            () => {
                const results = {};

                // 1. 所有包含 cover / thumb / 封面 的元素
                const all = document.querySelectorAll('*');
                const coverEls = [];
                for (const el of all) {
                    const tag = el.tagName.toLowerCase();
                    const id = el.id || '';
                    const cl = (el.className && typeof el.className === 'string') ? el.className : '';
                    const txt = (el.textContent || '').trim().slice(0, 50);
                    const combined = (id + ' ' + cl + ' ' + txt).toLowerCase();
                    if (combined.includes('cover') || combined.includes('thumb') ||
                        combined.includes('封面') || combined.includes('封图') ||
                        combined.includes('图片') || combined.includes('image') ||
                        combined.includes('upload') || combined.includes('上传') ||
                        combined.includes('js_cover') || combined.includes('appmsg_cover')) {
                        const rect = el.getBoundingClientRect();
                        if (rect.width < 10) continue;
                        coverEls.push({
                            tag, id, cl: cl.slice(0, 80),
                            txt: txt.slice(0, 60),
                            rect: {x:Math.round(rect.x), y:Math.round(rect.y), w:Math.round(rect.width), h:Math.round(rect.height)},
                        });
                    }
                }
                results.cover_related = coverEls.slice(0, 30);

                // 2. 页面顶部区域的元素（y < 300，封面通常在这里）
                const topArea = [];
                for (const el of all) {
                    const rect = el.getBoundingClientRect();
                    if (rect.y > 300 || rect.width < 30 || rect.height < 10) continue;
                    const txt = (el.textContent || '').trim().slice(0, 60);
                    if (!txt && el.tagName === 'DIV') continue;
                    topArea.push({
                        tag: el.tagName.toLowerCase(),
                        id: el.id || '',
                        cl: (el.className && typeof el.className === 'string') ? el.className.slice(0, 60) : '',
                        txt,
                        rect: {x:Math.round(rect.x), y:Math.round(rect.y), w:Math.round(rect.width), h:Math.round(rect.height)},
                    });
                }
                results.top_area = topArea.slice(0, 40);

                // 3. 所有 input[type="file"] 或接受文件的元素
                const fileInputs = [];
                document.querySelectorAll('input[type="file"]').forEach(el => {
                    fileInputs.push({id: el.id, name: el.name, cl: el.className.slice(0, 60)});
                });
                results.file_inputs = fileInputs;

                return results;
            }
            """)
            with open(os.path.join(PROJECT_ROOT, "output", "_mp_cover_dump.json"), "w", encoding="utf-8") as f:
                json.dump(cover_data, f, ensure_ascii=False, indent=2)

            print(f"\n[7] 封面相关元素 ({len(cover_data['cover_related'])}):")
            for el in cover_data['cover_related'][:20]:
                print(f"  <{el['tag']}> id='{el['id']}' cl='{el['cl'][:50]}' txt='{el['txt'][:40]}' rect={el['rect']}")

            print(f"\n[8] 顶部区域 ({len(cover_data['top_area'])}):")
            for el in cover_data['top_area'][:20]:
                print(f"  <{el['tag']}> id='{el['id']}' cl='{el['cl'][:40]}' txt='{el['txt'][:40]}' rect={el['rect']}")

            print(f"\n[9] file inputs: {len(cover_data['file_inputs'])}")
            for f in cover_data['file_inputs']:
                print(f"  id='{f['id']}' name='{f['name']}' cl='{f['cl']}'")

        else:
            print("[5] Dropdown '文章' not found")
    else:
        print("[4] '新的创作' not found")

    browser.close()
    print("\n[Done] Check output/_mp_cover_dump.json")
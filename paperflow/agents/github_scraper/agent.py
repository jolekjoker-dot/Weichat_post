import requests
import json
import os
import sys
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed


logger = logging.getLogger("github_scraper")


def load_config(config_path=None):
    if config_path is None:
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def search_github_repos(query, sort_by, order="desc", per_page=10, timeout=30):
    github_token = os.getenv("GITHUB_TOKEN")
    headers = {"Authorization": f"token {github_token}"} if github_token else {}
    url = "https://api.github.com/search/repositories"
    params = {
        "q": query,
        "sort": sort_by,
        "order": order,
        "per_page": per_page,
    }

    try:
        response = requests.get(url, headers=headers, params=params, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        return data.get("items", [])
    except requests.exceptions.RequestException as e:
        logger.error("请求错误: %s", e)
        return []
    except json.JSONDecodeError as e:
        logger.error("JSON解析错误: %s", e)
        return []


def extract_project_info(repo):
    return {
        "name": repo.get("name", ""),
        "full_name": repo.get("full_name", ""),
        "url": repo.get("html_url", ""),
        "description": repo.get("description") or "暂无描述",
        "stars": repo.get("stargazers_count", 0),
        "forks": repo.get("forks_count", 0),
        "created_at": repo.get("created_at", ""),
        "updated_at": repo.get("updated_at", ""),
        "language": repo.get("language") or "未知",
        "topics": repo.get("topics", []),
        "license": (repo.get("license") or {}).get("spdx_id", "未指定"),
    }


def run(config=None):
    if config is None:
        config = load_config()

    search_cfg = config.get("config", {})
    keyword = search_cfg.get("search_keyword", "AI agent")
    max_results = search_cfg.get("max_results_per_category", 10)
    timeout = search_cfg.get("timeout", 30)

    logger.info("开始搜索关键词: %s", keyword)

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_starred = pool.submit(search_github_repos, keyword, "stars", "desc", max_results, timeout)
        future_newest = pool.submit(search_github_repos, keyword, "created", "desc", max_results, timeout)

        starred_repos = future_starred.result()
        newest_repos = future_newest.result()

    starred_list = [extract_project_info(r) for r in starred_repos]
    newest_list = [extract_project_info(r) for r in newest_repos]

    result = {
        "keyword": keyword,
        "most_starred": starred_list,
        "newest": newest_list,
    }

    logger.info("完成: %s 个最多星项目, %s 个最新项目", len(starred_list), len(newest_list))
    return result


if __name__ == "__main__":
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".env"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)-5s] %(name)s: %(message)s")
    result = run()
    output_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scraped_data.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    logger.info("数据已保存到: %s", output_path)

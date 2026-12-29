"""不访问桌面控件的页面读取操作。"""

from __future__ import annotations

from urllib.parse import urlencode

from .api import ApiError


def fetch_catalog(api, filters: dict, page: int, view_id):
    query = urlencode({"kind": filters["kind"], "q": filters["q"]})
    facets = api.get("/api/facets?" + query)
    views = api.get("/api/tag-views")["views"]
    # 切换类型、关键词或移除自定义标签后，失效的条件不能继续影响结果。
    for field, options in (("category_path", "categories"), ("version_family", "versions"),
                           ("product", "products")):
        if filters[field] and not any(x["name"] == filters[field] for x in facets.get(options) or []):
            filters[field] = ""
    if view_id is not None and not any(v["id"] == view_id for v in views):
        filters["tag"] = filters["without_tag"] = ""
    data = api.list_blueprints(page=page, **filters)
    size = data["page_size"]
    total_pages = max(1, (data["total"] + size - 1) // size)
    if page > total_pages:
        page = total_pages
        data = api.list_blueprints(page=page, **filters)
    return facets, views, filters, data, page, total_pages


def fetch_detail(api, bp_id: int):
    bp = api.blueprint(bp_id)
    try:
        local = api.get("/api/local/status")
    except ApiError:
        local = None
    return bp, local


def fetch_profile(api, uid: int, tab: int, filters: dict):
    """只读取当前标签的数据，访问其他作者时仅使用公开资料接口。"""
    if tab == 1:
        following = api.get(f"/api/users/{uid}/following").get("users") or []
        followers = api.get(f"/api/users/{uid}/followers").get("users") or []
        return following, followers
    if tab == 2:
        views = api.get("/api/tag-views").get("views") or []
        facets = api.get("/api/facets?" + urlencode({"kind": filters["kind"], "q": filters["q"]}))
        name = filters.pop("tag_view")
        view = next((v for v in views if v.get("name") == name), None)
        criteria = (view or {}).get("criteria") or {}
        for field in ("tag", "without_tag"):
            filters[field] = criteria.get(field) or ""
        data = api.get("/api/me/uploads?" + urlencode(filters))
        return views, facets, data
    if tab == 3:
        return api.get("/api/my/feedback")
    if tab == 4:
        return api.get("/api/me/subscriptions").get("items") or []
    if tab == 5:
        return api.get("/api/local/status")
    return api.get(f"/api/users/{uid}")

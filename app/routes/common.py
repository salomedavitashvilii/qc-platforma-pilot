# -*- coding: utf-8 -*-
"""გვერდებისთვის საერთო დამხმარეები."""
import json
from urllib.parse import quote, urlencode

from fastapi import Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from .. import domain as D
from ..config import RAW_DIR
from ..services import anon
from ..templating import templates

PER_PAGE = 50
# T-068a: ოქმების ცხრილის „გვერდზე“ არჩევანი — თითო მომხმარებელს (cookie „<user_id>:<n>“; სქემის ცვლილების გარეშე)
PER_COOKIE = "qcp_per"
PER_COOKIE_AGE = 365 * 24 * 3600


def _uid(ctx):
    """cookie-ის იდენტობა — ნამდვილი (ავტორიზებული) ანგარიში: View As-ში ctx.viewer (ctx.user — ნახვადი პირია;
    T-068c, Codex NO-GO 91bae21 P2), სხვაგან ctx.user. ასე ადმინის არჩევანი სხვის სახელზე არ ინახება."""
    u = getattr(ctx, "viewer", None) or getattr(ctx, "user", None)
    return getattr(u, "id", None)


def per_page(request: Request, ctx) -> int:
    """T-068a: ოქმების ცხრილის გვერდის ზომა — ?per= (თუ D.PAGE_SIZE_OPTIONS-შია) → ამ მომხმარებლის cookie → 10.
    სხვა მომხმარებლის cookie (იგივე ბრაუზერი) არ ითვლება."""
    from ..services.listfilter import page_size
    raw = request.query_params.get("per")
    if raw is not None and str(raw).strip():
        return page_size(raw)
    uid, _, n = (request.cookies.get(PER_COOKIE) or "").partition(":")
    if uid and uid == str(_uid(ctx)):
        return page_size(n)
    return D.PAGE_SIZE_DEFAULT


def _remember_per(request: Request, ctx, resp, per: int):
    """?per= მითითებულია → არჩევანი cookie-ში (მხოლოდ შეცვლისას). არასწორი ?per= — 10, და ესეც ინახება."""
    raw = request.query_params.get("per")
    uid = _uid(ctx)
    if raw is None or not str(raw).strip() or uid is None:
        return
    val = f"{uid}:{per}"
    if request.cookies.get(PER_COOKIE) == val:
        return
    from ..config import COOKIE_SECURE
    resp.set_cookie(PER_COOKIE, val, httponly=True, samesite="lax", max_age=PER_COOKIE_AGE,
                    secure=COOKIE_SECURE or request.url.scheme == "https")


def _warm_presence(request):
    """T-053: ადმინის ნავიგაცია (templating.dist_subnav) ცხრილების შემოწმებისას კავშირს არ ხსნის და cache-ს კითხულობს.
    ცივი cache — აქ, დახატვამდე, **მოთხოვნის საკუთარი სესიით** (request.state.db; pool-ის მეორე კავშირი არა).
    შეცდომა გვერდს არ აგდებს (როგორც ნავიგაციაში ადრე) და უარყოფითად არ ინახება."""
    db = getattr(getattr(request, "state", None), "db", None)
    if db is None:
        return
    from ..services import distribution_api as S, pool as P
    try:
        if P.enabled():
            P.present(db)
        S.present(db)
    except Exception:  # noqa: BLE001
        pass


def render(request: Request, ctx, name: str, status_code=200, **kw):
    viewer_role = getattr(ctx, "role", None)
    if viewer_role == D.ADMIN:
        _warm_presence(request)

    def actor_name(user, actor_role=None):
        """შაბლონისთვის: სახელი ან „ხარისხის კონტროლი" — ამ მოთხოვნის მნახველის როლით."""
        return anon.actor_name(viewer_role, user, actor_role)

    context = {"ctx": ctx, "ok": request.query_params.get("ok"),
               "err": request.query_params.get("err"), "data_info": data_info(),
               "actor_name": actor_name}
    context.update(D.labels(viewer_role))      # ველს — ნეიტრალური წარწერები, სხვას — სრული (T-031)
    flt = kw.get("flt")
    per = flt.get("per") if isinstance(flt, dict) else None
    if per is not None:                         # T-068a: ოქმების ცხრილი (ListFilter) — „გვერდზე“ არჩევანი
        context["per_page"] = per
        context["per_page_options"] = list(D.PAGE_SIZE_OPTIONS)
    context.update(kw)
    resp = templates.TemplateResponse(request, name, context, status_code=status_code)
    if per is not None:
        _remember_per(request, ctx, resp, per)
    return resp


def redirect(url: str, ok: str | None = None, err: str | None = None):
    sep = "&" if "?" in url else "?"
    if ok:
        url += f"{sep}ok={quote(ok)}"
    elif err:
        url += f"{sep}err={quote(err)}"
    return RedirectResponse(url, status_code=303)


def paginate(db, stmt, page: int, per_page: int = PER_PAGE):
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    page = max(1, page)
    rows = db.scalars(stmt.limit(per_page).offset((page - 1) * per_page)).all()
    pages = max(1, (total + per_page - 1) // per_page)
    return rows, total, page, pages


def paginate_items(db, stmt, page: int, per_page: int = PER_PAGE, ctx=None):
    """`paginate` ოქმების სიებისთვის (`select(QcItem)…`): ჯერ მხოლოდ id-ები (WHERE / ORDER BY / LIMIT — იგივე), მერე
    სრული სტრიქონები და ჩატვირთვის options მხოლოდ ამ გვერდის ოქმებზე. შედეგი და რიგი იგივეა; ბაზა აღარ ალაგებს
    ათიათასობით სრულ სტრიქონს (ისტორიული ოქმების JSON / ტექსტი) 50-ის საჩვენებლად (წარმადობა, 2026-11-17)."""
    from ..models import QcItem
    ids_q = stmt.with_only_columns(QcItem.id)
    count_q = select(func.count()).select_from(ids_q.order_by(None).subquery())
    if ctx is None:
        total = db.scalar(count_q) or 0
    else:                                               # T-061: ქეში (მხოლოდ „ყველა ოქმის“ როლები, count_cache)
        from ..services import count_cache as CC
        total = CC.scalar(db, ctx, count_q) or 0
    page = max(1, page)
    ids = list(db.scalars(ids_q.limit(per_page).offset((page - 1) * per_page)))
    rows = []
    if ids:
        pos = {i: n for n, i in enumerate(ids)}
        rows = sorted(db.scalars(stmt.where(QcItem.id.in_(ids))).all(), key=lambda r: pos[r.id])
    pages = max(1, (total + per_page - 1) // per_page)
    return rows, total, page, pages


def qs(params: dict, **override) -> str:
    p = {k: v for k, v in params.items() if v not in (None, "")}
    p.update({k: v for k, v in override.items()})
    p = {k: v for k, v in p.items() if v not in (None, "", [], ())}
    return urlencode(p, doseq=True)          # სია (მაგ. state=a&state=b) — ყველა მნიშვნელობა; სტრიქონი — როგორც ადრე


_INFO = {}


def data_info():
    """ქვედა ზოლისთვის — როდის წამოვიდა ცხრილის მონაცემი."""
    if "v" not in _INFO:
        try:
            m = json.loads((RAW_DIR / "control" / "manifest.json").read_text(encoding="utf-8"))
            _INFO["v"] = m.get("fetched_at")
        except (OSError, ValueError):
            _INFO["v"] = None
    return _INFO["v"]

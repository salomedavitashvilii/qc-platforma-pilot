# -*- coding: utf-8 -*-
"""T-058 §1 — ადმინი: PID-ის XLSX იმპორტი (წინასწარი შემოწმება → ცალკე დადასტურება). სერვისი: services/pid_import.
🔐 require(ADMIN) + same_origin; View As-ში POST ცენტრალურად იბლოკება (main.csrf_guard). ფაილი დისკზე არ იწერება;
PID გვერდზე, redirect-ში, ლოგსა და audit-ში არ ჩანს."""
from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool

from .. import domain as D
from ..db import get_db
from ..security import require, same_origin
from ..services import pid_import as PI
from .common import redirect, render

router = APIRouter()
ADMIN = require(D.ADMIN)
URL = "/admin/pid-import"
FILE_ERR = {
    "file_empty": "ფაილი ცარიელია.", "file_too_large": "ფაილი 2 MB-ზე დიდია.",
    "file_invalid": "ფაილი ვერ წაიკითხა — საჭიროა .xlsx.", "sheet_count": "ფაილში ზუსტად ერთი ფურცელი უნდა იყოს.",
    "headers": "პირველ სტრიქონში საჭიროა სვეტი personal_id და user_id ან name (სახელი).",
    "too_many_rows": f"მაქსიმუმ {PI.MAX_ROWS} სტრიქონი.",
    "preview_expired": "წინასწარი შემოწმების ვადა გავიდა ან უკვე გამოყენებულია — ატვირთეთ ფაილი ხელახლა.",
    "preview_other_actor": "წინასწარი შემოწმება სხვა მომხმარებლისაა — ატვირთეთ ფაილი ხელახლა.",
    "stale": "მომხმარებლების მონაცემი შეიცვალა შემოწმების შემდეგ — არაფერი ჩაწერილა. ატვირთეთ ფაილი ხელახლა.",
    "conflicts": "მონიშნულ სტრიქონებში კონფლიქტია — არაფერი ჩაწერილა.",
    "nothing_selected": "არცერთი სტრიქონი არ არის მონიშნული ჩასაწერად.",
    "bad_decision": "მონიშნული სტრიქონი არასწორია — ატვირთეთ ფაილი ხელახლა.",
}


@router.get(URL)
def page(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    return render(request, ctx, "admin/pid_import.html", active="admin", pv=None, token=None)


@router.post(URL + "/preview")
async def preview(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    async with request.form() as form:
        up = form.get("file")
        if up is None or not getattr(up, "filename", ""):
            return redirect(URL, err="აირჩიეთ .xlsx ფაილი.")
        if not up.filename.lower().endswith(".xlsx"):
            return redirect(URL, err="მხოლოდ .xlsx ფაილი მიიღება.")
        content = await up.read(PI.MAX_BYTES + 1)
    try:
        token, p = await run_in_threadpool(PI.preview, db, ctx.user, content)
    except PI.ImportError_ as e:
        return redirect(URL, err=FILE_ERR.get(e.code, "ფაილი ვერ დამუშავდა."))
    finally:
        content = None
    return render(request, ctx, "admin/pid_import.html", active="admin", pv=PI.public(p, db), token=token)


@router.post(URL + "/apply")
async def apply(request: Request, ctx=Depends(ADMIN), db=Depends(get_db, scope="function")):
    same_origin(request)
    form = await request.form()
    # მხოლოდ მონიშნული სტრიქონები: inc_<row>=1 + pick_<row>=<user_id> (ავტომატური შეთავაზება — hidden, არჩევანი — select)
    decisions = {k[4:]: (form.get("pick_" + k[4:]) or "").strip() for k in form.keys()
                 if k.startswith("inc_") and form.get(k) == "1"}
    try:
        res = await run_in_threadpool(PI.apply, db, ctx.user, form.get("token") or "", decisions, request)
    except PI.ImportError_ as e:
        msg = FILE_ERR.get(e.code, "იმპორტი ვერ შესრულდა — არაფერი ჩაწერილა.")
        if e.rows:
            msg += " სტრიქონები: " + ", ".join(str(r) for r in e.rows[:30]) + "."
        return redirect(URL, err=msg + " ატვირთეთ ფაილი ხელახლა.")
    msg = f"პირადი ნომერი დაემატა {res['set']} მომხმარებელს; უცვლელი — {res['same']}."
    if res["linked"]:
        msg += f" ძველ ოქმებში ამზომველი მიება: {res['linked']}."
    return redirect(URL, ok=msg)

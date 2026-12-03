# -*- coding: utf-8 -*-
"""T-068b (სალომე, 2026-12-03): ოქმების სიებში ოქმის ნომერი აღარ ჩანს (მხოლოდ ოქმის გვერდზე) — ტესტი სიის სტრიქონს
item id-ით (`<tr ... data-id="N">`) პოულობს და ოქმის ნომერს ბაზიდან ადგენს. ტესტების აზრი უცვლელია: „ეს ოქმი სიაშია / არ არის“."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import engine
from app.models import QcItem

ROW = re.compile(r'<tr class="clickable[^"]*" data-id="(\d+)"')


def row_ids(html):
    return [int(x) for x in ROW.findall(html)]


def row_protos(html):
    """სიის სტრიქონების ოქმის ნომრები, რიგით (ცხრილის რიგი)."""
    ids = row_ids(html)
    if not ids:
        return []
    with Session(engine) as s:
        m = dict(s.execute(select(QcItem.id, QcItem.protocol_number).where(QcItem.id.in_(ids))).all())
    return [m[i] for i in ids]


def listed(html, proto) -> bool:
    """ოქმი (ნომრით) სიის სტრიქონადაა."""
    return str(proto) in row_protos(html)


def listed_like(html, prefix) -> bool:
    """რომელიმე სტრიქონის ოქმის ნომერი ამ პრეფიქსით იწყება (ძებნის ტესტებისთვის)."""
    return any(p.startswith(str(prefix)) for p in row_protos(html))
